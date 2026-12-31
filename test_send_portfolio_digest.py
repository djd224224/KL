"""Tests for the portfolio digest's "biggest movers" section (Jack
2026-09-22: "include the position families that moved the most (even if
unrealized) since the last daily update") and the family grouping it leans on.

Rows are what build_portfolio() emits per event: day == realized + value_d."""
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta

import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import send_portfolio_digest as pf

# families must not depend on the live bot's state file
pf._SERIES_CATS = {}


def _row(event, realized=0.0, value_d=0.0, value_now=0.0, note=""):
    return {"event": event, "day": round(realized + value_d, 2),
            "realized": realized, "value_d": value_d,
            "value_now": value_now, "note": note}


ROWS = [
    # crypto monthly: a big UNREALIZED loss across two events, nothing settled
    _row("KXBTCMAXMON-BTC-26SEP30", value_d=-300.0, value_now=900.0),
    _row("KXETHMINMON-ETH-26SEP30", realized=11.37, value_d=-144.23, value_now=400.0),
    # high temps: realized loss on settlements, bigger unrealized gain elsewhere
    _row("KXHIGHNY-26SEP21", realized=-91.91, note="settled yes"),
    _row("KXHIGHAUS-26SEP23", value_d=201.24, value_now=350.0),
    # a lone unrecognised series with a pure mark move, and a new event
    _row("KXLARGECUT-26", value_d=60.0, value_now=291.0),
    _row("KXGOOG-26NOVHEAD", value_d=5.0, value_now=50.0, note="new"),
    # two NFL series that should roll up together
    _row("KXNFLTD-26SEP21-A", realized=82.0, note="settled yes"),
    _row("KXNFLSPREAD-26SEP21-B", realized=-48.56, note="settled no"),
]


class FamilyMoversTests(unittest.TestCase):
    def test_ranked_by_size_of_move_with_exact_split(self):
        shown, tot, (hidden_n, hidden_net) = pf.family_movers(ROWS, top_n=10)
        names = [n for n, _ in shown]
        self.assertEqual(names[0], "Crypto")                    # |-432.86| biggest
        self.assertEqual(names[1], "Weather & quakes")          # |+109.33|
        crypto = shown[0][1]
        self.assertAlmostEqual(crypto["day"], -432.86, places=2)
        self.assertAlmostEqual(crypto["realized"], 11.37, places=2)
        self.assertAlmostEqual(crypto["unreal"], -444.23, places=2)
        self.assertAlmostEqual(crypto["value_now"], 1300.0, places=2)
        self.assertEqual(len(crypto["rows"]), 2)
        temps = shown[1][1]
        self.assertAlmostEqual(temps["day"], 109.33, places=2)
        self.assertAlmostEqual(temps["realized"], -91.91, places=2)
        self.assertAlmostEqual(temps["unreal"], 201.24, places=2)
        # per-family split is exact and the whole thing adds up
        for _, g in shown:
            self.assertAlmostEqual(g["day"], g["realized"] + g["unreal"], places=2)
        self.assertAlmostEqual(tot["day"], sum(r["day"] for r in ROWS), places=2)
        self.assertAlmostEqual(tot["day"], tot["realized"] + tot["unreal"], places=2)
        self.assertEqual(tot["n_events"], len(ROWS))
        self.assertEqual(hidden_n, 0)
        self.assertAlmostEqual(hidden_net, 0.0)

    def test_top_events_within_a_family_by_size_of_move(self):
        shown, _, _ = pf.family_movers(ROWS, per_family=1)
        crypto = dict(shown)["Crypto"]
        self.assertEqual([r["event"] for r in crypto["top"]], ["KXBTCMAXMON-BTC-26SEP30"])

    def test_hidden_tail_reconciles_to_the_total(self):
        shown, tot, (hidden_n, hidden_net) = pf.family_movers(ROWS, top_n=2)
        self.assertEqual(len(shown), 2)
        self.assertEqual(hidden_n, tot["n_families"] - 2)
        self.assertAlmostEqual(sum(g["day"] for _, g in shown) + hidden_net,
                               tot["day"], places=2)

    def test_mover_tags(self):
        self.assertEqual(pf._mover_tag(_row("X", value_d=3.0)), "mark")
        self.assertEqual(pf._mover_tag(_row("X", realized=3.0)), "realized")
        self.assertEqual(pf._mover_tag(_row("X", realized=3.0, value_d=-1.0)), "partly realized")
        self.assertEqual(pf._mover_tag(_row("X", realized=3.0, note="settled yes")), "settled yes")
        # a strike settled but the open legs' mark drove the move: say so
        self.assertEqual(pf._mover_tag(_row("X", realized=3.0, value_d=-40.0, note="settled yes")),
                         "mostly mark (settled yes)")
        self.assertEqual(pf._mover_tag(_row("X", value_d=1.0, note="new")), "new")

    def test_default_shows_every_dashboard_family(self):
        # Jack 2026-09-22: "show up to 25 families, not 10"; the dashboard's
        # taxonomy has fewer than that, so every family shows
        shown, tot, (hidden_n, _) = pf.family_movers(ROWS)
        self.assertEqual(len(shown), tot["n_families"])
        self.assertEqual(hidden_n, 0)
        # unknown series share the dashboard's "Other prints" family
        rows = [_row(f"KXSERIES{i:02d}-26DEC31", value_d=float(40 - i)) for i in range(40)]
        shown, tot, _ = pf.family_movers(rows)
        self.assertEqual([n for n, _ in shown], ["Other prints"])
        self.assertEqual(len(shown[0][1]["rows"]), 40)

    def test_empty(self):
        shown, tot, hidden = pf.family_movers([])
        self.assertEqual(shown, [])
        self.assertEqual(tot["n_families"], 0)
        self.assertEqual(hidden, (0, 0.0))


class FamilyRulesTests(unittest.TestCase):
    """Jack 2026-10-03: "mirror the family/event/market in the table in
    imm_dashboard.html#drivers when grouping families in the table in the
    email e.g. AI & tech, Company KPIs, Crypto, Elections"."""

    def test_families_are_the_dashboards(self):
        import imm_dashboard
        for ev in ("KXNFLTD-26SEP21-A", "KXRT-PRI", "KXANFCC-26OCT07", "KXDKNGAPP-26OCT08",
                   "KXNFLXAPP-26OCT08", "KXEARNINGSMENTIONCOST-26SEP24",
                   "KXBTCMAXMON-BTC-26SEP30", "KXCPIYOY-26NOV", "KXVOTEGENERAL-GOVAK-26JKRE",
                   "KXOPENSHARE-26OCT05", "KXHOOD-26NOVFUNDED", "KXLARGECUT-26"):
            series = ev.split("-", 1)[0]
            self.assertEqual(pf.family_and_group(ev), imm_dashboard.family_of(series), ev)
        self.assertEqual(pf.family_for("KXCPIYOY-26NOV"), "Econ & rates")
        self.assertEqual(pf.family_for("KXBTCMAXMON-BTC-26SEP30"), "Crypto")
        self.assertEqual(pf.family_for("KXVOTEGENERAL-GOVAK-26JKRE"), "Elections")
        self.assertEqual(pf.family_for("KXOPENSHARE-26OCT05"), "AI & tech")
        self.assertEqual(pf.family_for("KXHOOD-26NOVFUNDED"), "Company KPIs")
        # Netflix is not football, as on the dashboard
        self.assertEqual(pf.family_for("KXNFLXAPP-26OCT08"), "Carbon Arc consumer")
        self.assertEqual(pf.family_for("KXLARGECUT-26"), "Other prints")

    def test_kalshi_category_places_an_unknown_series(self):
        saved = pf._SERIES_CATS
        try:
            pf._SERIES_CATS = {"KXLARGECUT": "Economics"}
            self.assertEqual(pf.family_for("KXLARGECUT-26"), "Econ & rates")
        finally:
            pf._SERIES_CATS = saved


class BuildEmailTests(unittest.TestCase):
    def _pf(self, first=False):
        return {"today": "2026-09-22", "rows": list(ROWS), "first_run": first,
                "prior": None if first else {"equity_kalshi": 23000.0},
                "equity_kalshi": 22500.0, "cash": 10000.0,
                "kalshi_positions_value": 12500.0, "equity": 22900.0,
                "positions_value": 12900.0}

    def test_section_present_in_text_and_html(self):
        subject, text, html = pf.build_email(self._pf(), [], chart_ok=False)
        self.assertIn("Biggest movers since yesterday, by family / event,", text)
        self.assertIn("Biggest movers since yesterday, by family / event <", html)
        # ranked: crypto first, weather second, in both parts
        self.assertLess(text.index("Crypto"), text.index("Weather & quakes"))
        self.assertLess(html.index("Crypto"), html.index("Weather &amp; quakes"))
        # the split and the total row
        self.assertIn("-444.23", text)
        self.assertIn("ALL FAMILIES", text)
        self.assertIn("ALL FAMILIES", html)
        # tags explain the move
        self.assertIn("mark", text)
        self.assertIn("settled yes", html)
        # the account-value bridge under the table is cut (Jack 2026-10-25:
        # "Cut out"); the "vs yesterday" line keeps the split: -500.00 on
        # Kalshi's valuation vs -225.09 of trading in the table -> -274.91
        self.assertNotIn("account value", text.split("Biggest movers", 1)[1])
        self.assertNotIn("Account value", html.split("Biggest movers", 1)[1])
        self.assertIn("-274.91", text)
        # the settled table is gone (Jack 2026-09-29); settled events stay in
        # the movers table, tagged
        self.assertNotIn("Settled since yesterday", text)
        self.assertNotIn("Settled since yesterday", html)
        self.assertNotIn("ALL SETTLED", html)

    def test_day_change_splits_exactly_with_the_replay(self):
        # trading -225.09 (the table) + reward credits +100.00 + Kalshi's
        # pricing vs mid = the -500.00 move on Kalshi's valuation
        p = self._pf()
        p["no_trade_cash"], p["net_transfers"] = 100.0, 0.0
        subject, text, html = pf.build_email(p, [], chart_ok=False)
        self.assertIn("vs yesterday: -500.00  =  trading (at mid) -225.09  +  "
                      "reward credits +100.00  +  Kalshi's pricing vs mid -374.91", text)
        self.assertIn("(day -$0.5k: trading -$0.2k, rewards +$0.1k)", subject)
        self.assertNotIn("settled", subject)
        self.assertIn("reward credits", html)
        # a deposit is split out of the no-trade cash, and left out of the
        # day change (Jack 2026-10-04: "make the day figure exclude
        # deposits"); the account value's own move still carries it
        p["net_transfers"] = 250.0
        subject, text, html = pf.build_email(p, [], chart_ok=False)
        self.assertIn("vs yesterday: -750.00  =  trading (at mid) -225.09  +  reward credits "
                      "-150.00  +  Kalshi's pricing vs mid -374.91  (excludes "
                      "deposits/withdrawals +250.00)", text)
        self.assertIn("(excludes deposits/withdrawals +250.00)", html)
        self.assertIn("(day -$0.8k: trading -$0.2k, rewards -$0.1k)", subject)
        # transfers unreadable: one lumped line, still exact, and the day
        # figure says what it may hold
        p["net_transfers"] = None
        subject, text, _ = pf.build_email(p, [], chart_ok=False)
        self.assertIn("vs yesterday: -500.00  =  trading (at mid) -225.09  +  reward credits "
                      "& deposits +100.00  +  Kalshi's pricing vs mid -374.91\n", text)
        self.assertIn("(day -$0.5k incl. any deposits: trading -$0.2k, "
                      "rewards & deposits +$0.1k)", subject)

    def test_table_stops_at_family_and_event(self):
        """Jack 2026-10-10: "no need to show market. just family/event so the
        table is more condensed". Events keep the dashboard's group label."""
        p = self._pf()
        cpi = _row("KXCPIYOY-26NOV", realized=-4.2, value_d=-29.62, value_now=50.1)
        one = _row("KXRT-YOUC", value_d=5.0, value_now=9.0)
        p["rows"] = list(ROWS) + [cpi, one]
        _, text, html = pf.build_email(p, [], chart_ok=False)
        self.assertIn("Econ & rates", text)
        self.assertIn("CPI & inflation", text)             # the dashboard's group label
        self.assertIn("  KXCPIYOY-26NOV  CPI & inflation", text)
        self.assertIn("by family / event,", text)
        self.assertIn("FAMILY / EVENT ", text)
        self.assertNotIn("MARKET", text)
        self.assertNotIn("more market", text)
        self.assertIn(">KXCPIYOY-26NOV<", html)
        self.assertIn("Family / event</td>", html)
        self.assertIn("CPI &amp; inflation", html)

    def test_risk_block_sits_under_the_chart(self):
        """Jack 2026-10-03: "move the risk controls section right under the
        chart at the top"; the IMM section hands it over on its own."""
        imm = {"text": "INCENTIVE MM body", "html": "<div>IMM BODY</div>",
               "risk_text": "RISK CONTROLS & CAPACITY ...",
               "risk_html": "<div>RISK BLOCK</div>",
               "ab_text": "LIVE A/B TESTS -- ...", "ab_html": "<div>AB BLOCK</div>"}
        _, text, html = pf.build_email(self._pf(), [], chart_ok=True, imm=imm)
        self.assertLess(html.index("cid:balancechart"), html.index("RISK BLOCK"))
        # the live A/B tests right after the risk controls (Jack 2026-11-05)
        self.assertLess(html.index("RISK BLOCK"), html.index("AB BLOCK"))
        self.assertLess(html.index("AB BLOCK"), html.index("Biggest movers"))
        self.assertLess(html.index("Biggest movers"), html.index("IMM BODY"))
        self.assertEqual(html.count("RISK BLOCK"), 1)
        self.assertEqual(html.count("AB BLOCK"), 1)
        self.assertLess(text.index("RISK CONTROLS"), text.index("LIVE A/B TESTS"))
        self.assertLess(text.index("LIVE A/B TESTS"), text.index("Biggest movers"))
        self.assertLess(text.index("Biggest movers"), text.index("INCENTIVE MM body"))
        # a section from before the block (or with no test running) has none
        del imm["ab_text"], imm["ab_html"]
        _, text, html = pf.build_email(self._pf(), [], chart_ok=True, imm=imm)
        self.assertNotIn("LIVE A/B", text)
        self.assertLess(html.index("RISK BLOCK"), html.index("Biggest movers"))

    def test_first_run_has_no_residual_line(self):
        _, text, html = pf.build_email(self._pf(first=True), [], chart_ok=False)
        self.assertIn("Biggest movers", text)
        self.assertNotIn("account value moved", text)
        self.assertNotIn("Account value moved", html)

    def test_nothing_moved(self):
        p = self._pf()
        p["rows"] = []
        _, text, html = pf.build_email(p, [], chart_ok=False)
        self.assertIn("nothing moved since the prior morning", text)
        self.assertIn("Nothing moved since the prior morning", html)


def _fill(ts, tk, book_side, n, yes_px, fee=0.0):
    return {"ts": ts, "ticker": tk, "book_side": book_side,
            "count_fp": f"{n:.2f}", "yes_price_dollars": f"{yes_px:.4f}",
            "fee_cost": f"{fee:.6f}"}


class ReplayDayTests(unittest.TestCase):
    """Jack 2026-09-29: "double confirm that the 'Biggest movers since
    yesterday, by family' is accurate. i dont trust it". The old event-rollup
    diff double-counted events traded both ways that then settled (9/29: RT
    -256.60 shown, -9.02 real). The replay starts from the prior snapshot's
    positions and marks and books only what happened since."""

    EV = staticmethod(lambda tk: tk.rsplit("-", 1)[0])

    def test_two_way_traded_market_that_settles(self):
        # 10 YES held at a 30c mark (worth 3.00); sold at 40c (+1.00 vs the
        # mark), then 20 NO opened at 65c, 5 of them closed at 80c (+0.75),
        # the last 15 NO pay $1 at a NO settlement (+5.25): +7.00, which is
        # exactly the cash (4 - 13 + 4 + 15 = 10) minus the 3.00 it was worth
        start = {"KXRT-HEA-80": (10.0, 3.0)}
        fills = [_fill(1, "KXRT-HEA-80", "ask", 10, 0.40),
                 _fill(2, "KXRT-HEA-80", "ask", 20, 0.35),
                 _fill(3, "KXRT-HEA-80", "bid", 5, 0.20)]
        setts = [{"ticker": "KXRT-HEA-80", "revenue": 1500, "fee_cost": "0",
                  "market_result": "no", "settled_time": "1970-01-01T00:00:04Z"}]
        evs, cash, mism, settled = pf.replay_day(start, fills, setts, {}, self.EV)
        self.assertAlmostEqual(cash, 10.0)
        self.assertAlmostEqual(evs["KXRT-HEA"]["realized"], 7.0)
        self.assertAlmostEqual(evs["KXRT-HEA"]["value_d"], 0.0)
        self.assertEqual(mism, [])
        self.assertEqual(settled, {"KXRT-HEA": {"no"}})

    def test_held_position_marks_from_its_prior_value(self):
        # 5 NO held at cost 2.50 (no mark), now marked at a 40c YES mid:
        # 5 x 60c = 3.00, so +0.50 unrealized and nothing realized
        evs, cash, mism, _ = pf.replay_day({"KXA-26-T1": (-5.0, 2.5)}, [], [],
                                           {"KXA-26-T1": (-5.0, 3.0)}, self.EV)
        self.assertAlmostEqual(evs["KXA-26"]["realized"], 0.0)
        self.assertAlmostEqual(evs["KXA-26"]["value_d"], 0.5)
        self.assertAlmostEqual(cash, 0.0)
        self.assertEqual(mism, [])

    def test_new_position_with_a_fee(self):
        # 10 YES bought at 50c with a 7c fee, marked at 55c: +0.50 on the
        # mark, -0.07 realized fee, cash -5.07
        evs, cash, _, _ = pf.replay_day(
            {}, [_fill(1, "KXB-26-T2", "bid", 10, 0.50, fee=0.07)], [],
            {"KXB-26-T2": (10.0, 5.5)}, self.EV)
        self.assertAlmostEqual(cash, -5.07)
        self.assertAlmostEqual(evs["KXB-26"]["realized"], -0.07)
        self.assertAlmostEqual(evs["KXB-26"]["value_d"], 0.5)

    def test_yes_bid_against_held_no_nets_pairs_for_a_dollar(self):
        # 20 NO held (basis 5.80); a 20-lot YES bid fill at 71c closes them:
        # cash +20 x 29c = +5.80 (the live 9/28 balance move), realized 0
        evs, cash, mism, _ = pf.replay_day(
            {"KXT-26-IRAN": (-20.0, 5.8)},
            [_fill(1, "KXT-26-IRAN", "bid", 20, 0.71)], [], {}, self.EV)
        self.assertAlmostEqual(cash, 5.8)
        self.assertAlmostEqual(evs["KXT-26"]["realized"], 0.0)
        self.assertEqual(mism, [])

    def test_disagreement_with_the_positions_endpoint_is_reported(self):
        _, _, mism, _ = pf.replay_day({"KXC-26-T3": (5.0, 1.0)}, [], [],
                                      {"KXC-26-T3": (7.0, 1.4)}, self.EV)
        self.assertEqual(mism, ["KXC-26-T3"])

    def test_flows_time_every_cash_move_and_add_up_to_the_cash(self):
        # the dashboard's cash chart (Jack 2026-11-14): 10 YES held; a 25-lot
        # ask at 40c sells the 10 (+4.00, "sell") and opens 15 NO at 60c
        # (-9.00, "buy", carrying the 5c fee); a 3-lot YES bid at 70c then
        # nets 3 NO pairs (+0.90, "sell"); the other 12 NO pay $12 at a NO
        # settlement ("settle")
        flows = []
        start = {"KXF-26-T1": (10.0, 3.0)}
        fills = [dict(_fill(5, "KXF-26-T1", "ask", 25, 0.40, fee=0.05), fill_id="f1"),
                 dict(_fill(6, "KXF-26-T1", "bid", 3, 0.70), fill_id="f2")]
        setts = [{"ticker": "KXF-26-T1", "revenue": 1200, "fee_cost": "0",
                  "market_result": "no", "settled_time": "1970-01-01T00:00:09Z"}]
        _, cash, _, _ = pf.replay_day(start, fills, setts, {}, self.EV, flows=flows)
        self.assertEqual([(f[0], f[2], f[4]) for f in flows],
                         [(5, "sell", "f1"), (5, "buy", "f1"), (6, "sell", "f2"), (9, "settle", None)])
        self.assertAlmostEqual(flows[0][3], 4.0)
        self.assertAlmostEqual(flows[1][3], -9.05)
        self.assertAlmostEqual(flows[2][3], 0.9)
        self.assertAlmostEqual(flows[3][3], 12.0)
        self.assertAlmostEqual(sum(f[3] for f in flows), cash)
        # without the list nothing changes
        self.assertEqual(pf.replay_day(start, fills, setts, {}, self.EV)[1], cash)

    def test_side_value(self):
        self.assertAlmostEqual(pf.side_value(10.0, 0.3, 9.0), 3.0)
        self.assertAlmostEqual(pf.side_value(-10.0, 0.3, 9.0), 7.0)
        self.assertAlmostEqual(pf.side_value(-10.0, None, 9.0), 9.0)


class YesMarkTests(unittest.TestCase):
    """2026-10-01: Kalshi reads an empty YES ask as $1.00, and the morning
    marks took (bid + ask) / 2 whenever both read above 0. A stray bid under
    no offer marked half way to $1. The rule is now incentive_mm.
    bulk_mark_cents's, in dollars."""

    def test_two_sided_book_is_the_mid(self):
        self.assertAlmostEqual(pf.yes_mark(0.30, 0.34, 0.20), 0.32)

    def test_no_offer_marks_the_last_trade_not_halfway_to_a_dollar(self):
        # KXDDCOLDBREW-26OCT02-T4.45 at 00:00 ET 10/1: bid 5c, no offer, last
        # trade 97c, settled YES -- (0.05 + 1.00) / 2 = 0.525 before the fix
        self.assertAlmostEqual(pf.yes_mark(0.05, 1.00, 0.97), 0.97)
        # the last trade under the bid: the bid
        self.assertAlmostEqual(pf.yes_mark(0.32, 1.00, 0.20), 0.32)

    def test_no_bid_marks_the_last_trade_capped_at_the_offer(self):
        self.assertAlmostEqual(pf.yes_mark(0.0, 0.40, 0.55), 0.40)
        self.assertAlmostEqual(pf.yes_mark(0.0, 0.40, 0.30), 0.30)

    def test_empty_book_marks_the_last_trade(self):
        # a closed or settled market reads 0 / 1.00
        self.assertAlmostEqual(pf.yes_mark(0.0, 1.00, 0.82), 0.82)

    def test_no_two_sided_book_and_no_last_trade_has_no_mark(self):
        for bid, ask in ((0.05, 1.00), (0.0, 0.40), (0.0, 1.00), (0.0, 0.0)):
            self.assertIsNone(pf.yes_mark(bid, ask, 0.0), (bid, ask))

    def test_a_real_sub_penny_offer_is_a_side(self):
        # escalators trade in 0.0001 steps: only the $1.00 placeholder is no offer
        self.assertAlmostEqual(pf.yes_mark(0.98, 0.9999, 0.50), 0.98995)
        self.assertTrue(pf.side_live(0.9999))
        self.assertFalse(pf.side_live(1.0))
        self.assertFalse(pf.side_live(0.0))

    def test_a_50c_wide_book_marks_the_last_trade_inside_the_touch(self):
        # Jack 2026-10-01, "Yes, at 50c+". KXDKNGAPP-26OCT08-T185: a 1/70 book
        # under a 1c last trade marked at its 35.5c mid
        self.assertAlmostEqual(pf.yes_mark(0.01, 0.70, 0.01), 0.01)
        self.assertAlmostEqual(pf.yes_mark(0.20, 0.70, 0.90), 0.70)     # clamped to the ask
        self.assertAlmostEqual(pf.yes_mark(0.20, 0.70, 0.05), 0.20)     # ... and the bid
        self.assertAlmostEqual(pf.yes_mark(0.20, 0.69, 0.90), 0.445)    # 49c: still the mid
        self.assertAlmostEqual(pf.yes_mark(0.01, 0.99, 0.0), 0.50)      # never traded: the mid
        # KXCMGFT-26OCT08-T108: 1c bid, 20c last, an offer flickering at 99c
        # no longer flips the mark between 20 and 50
        self.assertAlmostEqual(pf.yes_mark(0.01, 0.99, 0.20), 0.20)
        self.assertAlmostEqual(pf.yes_mark(0.01, 1.00, 0.20), 0.20)

    def test_the_wide_rule_follows_the_bot_s_kill_switch(self):
        self.addCleanup(setattr, pf, "MARK_WIDE_SPREAD_CENTS", pf.MARK_WIDE_SPREAD_CENTS)
        pf.MARK_WIDE_SPREAD_CENTS = 0               # IMM_MARK_WIDE_SPREAD=0
        self.assertAlmostEqual(pf.yes_mark(0.01, 0.70, 0.01), 0.355)
        self.assertAlmostEqual(pf.yes_mark(0.05, 1.00, 0.97), 0.97)     # one-sided unchanged
        pf.MARK_WIDE_SPREAD_CENTS = 30
        self.assertAlmostEqual(pf.yes_mark(0.20, 0.50, 0.90), 0.50)


class MarkPositionsTests(unittest.TestCase):
    INFO = {"KXDDCOLDBREW-26OCT02-T4.45": {"yes_bid": 0.05, "yes_ask": 1.00, "last": 0.97},
            "M": {"yes_bid": 0.30, "yes_ask": 0.34, "last": 0.20},
            "W": {"yes_bid": 0.01, "yes_ask": 0.70, "last": 0.01},
            "E": {"yes_bid": 0.0, "yes_ask": 1.00, "last": 0.82},
            "K": {"yes_bid": 0.05, "yes_ask": 1.00, "last": 0.0},
            "Z": {"yes_bid": 0.0, "yes_ask": 0.40, "last": 0.0}}

    def test_marks_and_sources(self):
        tickers = ["KXDDCOLDBREW-26OCT02-T4.45", "M", "W", "E", "K", "Z", "X"]
        marks, src = pf.mark_positions(tickers, self.INFO, {"K": 0.06, "X": 0.5})
        self.assertAlmostEqual(marks["KXDDCOLDBREW-26OCT02-T4.45"], 0.97)
        self.assertAlmostEqual(marks["M"], 0.32)
        self.assertAlmostEqual(marks["W"], 0.01)
        self.assertAlmostEqual(marks["E"], 0.82)
        self.assertAlmostEqual(marks["K"], 0.06)      # no last trade: yesterday's mark
        self.assertIsNone(marks["Z"])                 # nor that: at cost
        self.assertAlmostEqual(marks["X"], 0.5)       # unread: yesterday's mark
        self.assertEqual(src, {"mid": 1, "wide": 1, "one_sided": 1, "last": 1,
                               "carried": 2, "at_cost": 1})

    def test_the_cold_brew_short_is_valued_off_the_last_trade(self):
        # 58.64 NO (the IMM's short YES at 91.5c, cost 4.98) is worth
        # 58.64 x (1 - 0.97) = 1.76, not the 27.85 that the 52.5c mid said
        marks, _ = pf.mark_positions(["KXDDCOLDBREW-26OCT02-T4.45"], self.INFO, {})
        self.assertAlmostEqual(
            pf.side_value(-58.64, marks["KXDDCOLDBREW-26OCT02-T4.45"], 4.98), 1.7592)


class _FakeMarginClient:
    def __init__(self, fail=False):
        self.fail = fail

    def get(self, path, params=None):
        if self.fail:
            raise RuntimeError("HTTP 503")
        if path == "/margin/balance":
            return {"settled_funds": "99.1490", "subaccount_balances": [
                {"subaccount": 64, "account_equity": "99.8510", "position_value": "251.4120"},
                {"subaccount": 0, "account_equity": "25.0943", "position_value": "0.0000"}]}
        if path == "/margin/positions":
            return {"positions": [{"market_ticker": "KXBTCPERP", "position": "30.00",
                                   "unrealized_pnl": "54.6570"}]}
        raise AssertionError(path)


class PerpsAndRewardsTests(unittest.TestCase):
    """Jack 2026-09-28: "include the value of perps as well in portfolio
    value ... also include an estimated portfolio value after earnings are
    paid out in parenthesis"."""

    def test_perps_value_is_summed_subaccount_equity(self):
        p = pf.fetch_perps(_FakeMarginClient())
        self.assertAlmostEqual(p["equity"], 124.95)
        self.assertEqual(p["positions"], [{"ticker": "KXBTCPERP", "position": 30.0,
                                           "unrealized": 54.66}])

    def test_perps_read_failure_is_none(self):
        self.assertIsNone(pf.fetch_perps(_FakeMarginClient(fail=True)))

    def _pf(self, prior_perps=100.0, unpaid=1829.4, stale=False):
        prior = {"equity_kalshi": 23000.0}
        if prior_perps is not None:
            prior["perps_equity"] = prior_perps
        return {"today": "2026-09-28", "rows": list(ROWS), "first_run": False,
                "prior": prior, "equity_kalshi": 22500.0, "cash": 10000.0,
                "kalshi_positions_value": 12500.0, "equity": 22900.0,
                "positions_value": 12900.0, "perps_equity": 124.95,
                "perps_stale": stale, "account_value": 22624.95,
                "perps": {"equity": 124.95, "positions": [
                    {"ticker": "KXBTCPERP", "position": 30.0, "unrealized": 54.66}]},
                "unpaid": (None if unpaid is None else
                           {"total": unpaid, "raw": 1577.1, "market_periods": 412,
                            "markets": 390, "since": "2026-09-27T04:00:00+00:00"})}

    def test_headline_has_perps_and_the_after_rewards_estimate(self):
        subject, text, html = pf.build_email(self._pf(), [], chart_ok=False)
        self.assertIn("Account value $22,624.95  (est. $24,454.35 after rewards are paid out)", text)
        self.assertIn("(est. $24,454.35 after rewards are paid out)", html)
        self.assertIn("perpetuals $124.95 (KXBTCPERP +30, unrealized +54.66)", text)
        self.assertIn("412 program periods", text)
        # the day change carries the perps move: -500 on event contracts plus
        # +24.95 on perps
        self.assertIn("vs yesterday: -475.05", text)
        self.assertIn("perpetuals +24.95", text)
        self.assertIn("day -$0.5k", subject)
        # the movers residual (event contracts only) was cut 2026-10-25
        self.assertNotIn("account value ex-perpetuals moved", text)

    def test_first_morning_with_perps_keeps_the_day_change_like_for_like(self):
        _, text, _ = pf.build_email(self._pf(prior_perps=None), [], chart_ok=False)
        self.assertIn("vs yesterday: -500.00", text)
        self.assertIn("first counted today, so not in the day change", text)

    def test_stale_perps_are_flagged(self):
        _, text, _ = pf.build_email(self._pf(stale=True), [], chart_ok=False)
        self.assertIn("yesterday's value: today's read failed", text)

    def test_no_estimate_no_parenthesis(self):
        _, text, html = pf.build_email(self._pf(unpaid=None), [], chart_ok=False)
        self.assertNotIn("after rewards are paid out", text)
        self.assertNotIn("after rewards are paid out", html)
        self.assertIn("Account value $22,624.95", text)

    def test_history_round_trips_the_new_columns(self):
        import os
        import tempfile
        rows = pf.upsert_history([], "2026-09-28", 10000.0, 12900.0, 22900.0,
                                 12500.0, 124.95, 1829.4)
        tmp = tempfile.mkdtemp()
        old = (pf.DATA_DIR, pf.HISTORY_CSV)
        pf.DATA_DIR, pf.HISTORY_CSV = tmp, os.path.join(tmp, "h.csv")
        try:
            pf.write_history(rows)
            back = pf.load_history()
        finally:
            pf.DATA_DIR, pf.HISTORY_CSV = old
        self.assertEqual(back[0]["perps_equity"], 124.95)
        self.assertEqual(back[0]["unpaid_rewards_est"], 1829.4)


class _FakeTransfersClient:
    """/portfolio/deposits over two pages and /portfolio/withdrawals, shaped
    as Kalshi returned them on 2026-10-04."""

    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def get(self, path, params=None):
        self.calls.append((path, dict(params or {})))
        if self.fail and path == "/portfolio/withdrawals":
            raise RuntimeError("HTTP 503")
        if path == "/portfolio/deposits":
            if not (params or {}).get("cursor"):
                return {"deposits": [
                    {"amount_cents": 250000, "status": "applied", "type": "debit",
                     "created_ts": 1770584924, "finalized_ts": 1770584924},
                    {"amount_cents": 50000, "status": "pending", "type": "apm",
                     "created_ts": 1791122652, "finalized_ts": 0}],
                    "cursor": "page2"}
            return {"deposits": [
                {"amount_cents": 350000, "status": "applied", "type": "apm",
                 "created_ts": 1791036240, "finalized_ts": 1791036240},
                {"amount_cents": 99900, "status": "failed", "type": "apm",
                 "created_ts": 1791036300, "finalized_ts": 1791036300}]}
        if path == "/portfolio/withdrawals":
            return {"withdrawals": [
                {"amount_cents": 100000, "status": "applied",
                 "created_ts": 1791000000, "finalized_ts": 1791000060}]}
        raise AssertionError(path)


class TotalProfitTests(unittest.TestCase):
    """Jack 2026-10-04: "in my daily portfolio email, at the top also show
    total profit, excluding deposits/withdrawals"."""

    def test_transfers_read_every_page_and_only_what_moved_money(self):
        c = _FakeTransfersClient()
        tr = pf.fetch_transfers(c)
        self.assertEqual(sorted(tr), [(1770584924.0, 2500.0), (1791000060.0, -1000.0),
                                      (1791036240.0, 3500.0)])
        self.assertEqual(c.calls[1], ("/portfolio/deposits", {"limit": 200, "cursor": "page2"}))

    def test_transfer_read_failure_is_none(self):
        self.assertIsNone(pf.fetch_transfers(_FakeTransfersClient(fail=True)))

    def test_sums_all_time_and_in_a_window(self):
        from datetime import datetime, timezone
        tr = pf.fetch_transfers(_FakeTransfersClient())
        now = datetime.fromtimestamp(1791122700, timezone.utc)
        self.assertEqual(pf.sum_transfers(tr, None, now), (6000.0, 1000.0))
        # the day window: only the 10/3 deposit after the prior morning
        t0 = datetime.fromtimestamp(1791000060, timezone.utc)
        self.assertEqual(pf.sum_transfers(tr, t0, now), (3500.0, 0.0))
        self.assertEqual(pf.sum_transfers(tr, None, t0), (2500.0, 1000.0))

    def _pf(self, profit=6624.95, deposited=16000.0, withdrawn=0.0, unpaid=1829.4):
        p = PerpsAndRewardsTests._pf(self, unpaid=unpaid)
        p.update(total_profit=profit, deposited=deposited, withdrawn=withdrawn)
        return p

    def test_headline_has_total_profit_under_the_account_value(self):
        subject, text, html = pf.build_email(self._pf(), [], chart_ok=True)
        self.assertIn("Account value $22,624.95  (est. $24,454.35 after rewards are paid out)\n"
                      "  =  cash $10,000.00", text)
        self.assertIn("Total profit +$6,624.95  (est. +$8,454.35 after rewards are paid out)\n"
                      "  =  account value - $16,000.00 deposited, all time\n", text)
        self.assertLess(text.index("Total profit"), text.index("Biggest movers"))
        self.assertIn(f'Total profit <span style="color:{pf.C_POS}">+$6,624.95</span>', html)
        self.assertIn("(est. +$8,454.35 after rewards are paid out)", html)
        self.assertIn("total profit = account value &minus; $16,000.00 deposited, all time", html)
        # right under the account value, above its cash / positions line and the chart
        self.assertLess(html.index("Account value $22,624.95"), html.index("Total profit"))
        self.assertLess(html.index("Total profit"), html.index("cash <b>"))
        self.assertLess(html.index("Total profit"), html.index("cid:balancechart"))

    def test_subject_is_profit_then_the_day_without_deposits(self):
        # Jack 2026-10-04: "make the day figure exclude deposits. and then
        # shorten like this: portfolio 2026-10-04: profit +$18.2k (day
        # +$1.6k, trading -$0.7K)". A $5,000 deposit morning: the account
        # value is up 4,524.95 (4,500 on event contracts, 24.95 on perps)
        # but the day is -475.05
        p = self._pf()
        p.update(equity_kalshi=27500.0, account_value=27624.95, no_trade_cash=5100.0,
                 net_transfers=5000.0, total_profit=11624.95, deposited=16000.0)
        subject, text, html = pf.build_email(p, [], chart_ok=False)
        self.assertEqual(subject, "portfolio 2026-09-28: profit +$11.6k "
                                  "(day -$0.5k: trading -$0.2k, rewards +$0.1k)")
        self.assertIn("vs yesterday: -475.05  =  trading (at mid) -225.09  +  reward credits "
                      "+100.00  +  Kalshi's pricing vs mid -374.91  +  perpetuals +24.95  "
                      "(excludes deposits/withdrawals +5,000.00)", text)
        self.assertIn(f'day change <span style="color:{pf.C_NEG}">-475.05</span>', html)
        # the IMM's pick-off flag still rides on the end
        subject, _, _ = pf.build_email(p, [], chart_ok=False,
                                       imm={"text": "T", "html": "H",
                                            "subject_flag": " - PICK-OFF WINDOW"})
        self.assertEqual(subject, "portfolio 2026-09-28: profit +$11.6k (day -$0.5k: "
                                  "trading -$0.2k, rewards +$0.1k) - PICK-OFF WINDOW")
        p.update(first_run=True, prior=None)
        subject, _, _ = pf.build_email(p, [], chart_ok=False)
        self.assertEqual(subject, "portfolio 2026-09-28: profit +$11.6k (first baseline)")

    def test_subject_rewards_on_the_10_4_dry_run(self):
        # Jack 2026-10-04: "yes add rewards to the subject", after asking
        # whether day +1.1k and trading -$0.8k meant rewards +1.9k. The live
        # dry run vs the 10/3 snapshot: +1,064.13 = trading -799.67 + reward
        # credits +2,366.16 + Kalshi's pricing vs mid -507.25 + perps +4.89,
        # with $8,500 of deposits left out
        p = {"today": "2026-10-04", "rows": [_row("KXA-26", value_d=-799.67)],
             "first_run": False,
             "prior": {"equity_kalshi": 24409.13, "perps_equity": 127.23},
             "equity_kalshi": 33968.37, "cash": 10379.84,
             "kalshi_positions_value": 23588.53, "equity": 35579.0,
             "positions_value": 25199.16, "perps_equity": 132.12, "perps_stale": False,
             "account_value": 34100.49, "perps": {"equity": 132.12, "positions": []},
             "unpaid": None, "no_trade_cash": 10866.16, "net_transfers": 8500.0,
             "total_profit": 18100.49, "deposited": 16000.0, "withdrawn": 0.0}
        subject, text, _ = pf.build_email(p, [], chart_ok=False)
        self.assertEqual(subject, "portfolio 2026-10-04: profit +$18.1k "
                                  "(day +$1.1k: trading -$0.8k, rewards +$2.4k)")
        self.assertIn("vs yesterday: +1,064.13  =  trading (at mid) -799.67  +  reward "
                      "credits +2,366.16  +  Kalshi's pricing vs mid -507.25  +  perpetuals "
                      "+4.89  (excludes deposits/withdrawals +8,500.00)", text)

    def test_a_loss_and_withdrawals(self):
        _, text, html = pf.build_email(
            self._pf(profit=-1234.5, withdrawn=2500.0, unpaid=None), [], chart_ok=False)
        self.assertIn("Total profit -$1,234.50\n", text)
        self.assertIn("account value - $16,000.00 deposited + $2,500.00 withdrawn, all time",
                      text)
        self.assertIn(f'<span style="color:{pf.C_NEG}">-$1,234.50</span>', html)
        self.assertNotIn("after rewards are paid out", html)

    def test_unreadable_transfers_say_so(self):
        subject, text, html = pf.build_email(self._pf(profit=None, deposited=None), [],
                                             chart_ok=False)
        self.assertEqual(subject, "portfolio 2026-09-28: profit n/a "
                                  "(day -$0.5k incl. any deposits: trading -$0.2k)")
        self.assertIn("Total profit n/a today: Kalshi's deposit / withdrawal history "
                      "did not load", text)
        self.assertIn("Total profit n/a today", html)
        self.assertNotIn("all time", text)
        self.assertNotIn("total profit =", html)

    def test_day_transfers_follow_the_recorded_totals_not_kalshi_s_dates(self):
        # Jack 2026-10-17: "10/16 had profit at $28.6k but only saw -$200 on
        # the day so what explains the $700 drop". The $500 ACH deposit was
        # started 10/10 11:52Z and pending until it cleared overnight 10/15 ->
        # 10/16; once applied, Kalshi dates it 10/10, outside the day window
        from datetime import datetime, timezone
        t0 = datetime(2026, 10, 15, 11, 0, 2, tzinfo=timezone.utc)
        t1 = datetime(2026, 10, 16, 11, 0, 2, tzinfo=timezone.utc)
        tr = [(datetime(2026, 10, 10, 11, 52, 8, tzinfo=timezone.utc).timestamp(), 500.0)]
        self.assertEqual(pf.sum_transfers(tr, t0, t1), (0.0, 0.0))
        prior = {"deposited": 28000.0, "withdrawn": 0}
        self.assertEqual(pf.day_transfers(tr, prior, 28500.0, 0.0, t0, t1), 500.0)
        # a withdrawal counts the same way (net of the deposit)
        self.assertEqual(pf.day_transfers(tr, prior, 28500.0, 1000.0, t0, t1), -500.0)
        # a prior morning that recorded no totals: the transfers dated in the window
        tr2 = tr + [(t0.timestamp() + 60, 2000.0)]
        self.assertEqual(pf.day_transfers(tr2, {"deposited": None, "withdrawn": None},
                                          30500.0, 0.0, t0, t1), 2000.0)
        self.assertEqual(pf.day_transfers(tr2, None, 30500.0, 0.0, t0, t1), 2000.0)
        # today's transfer read failed: unknown, as before
        self.assertIsNone(pf.day_transfers(None, prior, None, None, t0, t1))

    def test_the_10_16_email_with_the_late_ach_deposit(self):
        # The 10/16 email read "day -$0.2k: trading -$1.3k, rewards +$1.2k":
        # -240.68 = trading -1,328.51 + reward credits +1,171.86 + Kalshi's
        # pricing vs mid -87.30 + perps +3.27, with the deposit's $500 inside
        # the credits. With the day's deposits from the recorded totals
        # (+500.00) the credits are the statement's Oct 16 $671.86 and the day
        # is total profit's move, 28,556.11 - 29,296.79 = -740.68
        p = {"today": "2026-10-16", "rows": [_row("KXA-26", value_d=-1328.51)],
             "first_run": False,
             "prior": {"equity_kalshi": 56906.86, "perps_equity": 89.93,
                       "subs_equity": 300.0, "deposited": 28000.0, "withdrawn": 0},
             "equity_kalshi": 56662.91, "cash": 29590.91,
             "kalshi_positions_value": 27072.0, "equity": 61670.37,
             "positions_value": 32079.46, "perps_equity": 93.2, "perps_stale": False,
             "perps": {"equity": 93.2, "positions": []},
             "subs_equity": 300.0, "subs_stale": False,
             "subs": {"accounts": {"1": 300.0}}, "sub_moves": 0.0,
             "account_value": 57056.11, "unpaid": None,
             "no_trade_cash": 1797.95, "collateral_d": 626.09, "net_transfers": 500.0,
             "total_profit": 28556.11, "deposited": 28500.0, "withdrawn": 0.0}
        subject, text, _ = pf.build_email(p, [], chart_ok=False)
        self.assertEqual(subject, "portfolio 2026-10-16: profit +$28.6k "
                                  "(day -$0.7k: trading -$1.3k, rewards +$0.7k)")
        self.assertIn("vs yesterday: -740.68  =  trading (at mid) -1,328.51  +  reward "
                      "credits +671.86  +  Kalshi's pricing vs mid -87.30  +  perpetuals "
                      "+3.27  +  subaccount 1 +0.00  (excludes deposits/withdrawals "
                      "+500.00)", text)

    def test_a_deposit_the_bank_sent_back_leaves_the_totals(self):
        # Jack 2026-11-11: "portfolio 2026-11-11: profit +$35.8k (day -$1.4k:
        # trading -$0.9k, rewards -$0.5k) ^wrong, i had a $1k deposit that was
        # rejected yesterday". The $1,000 ACH deposit started 11/07 17:15Z was
        # applied (the 11/08 email counted it), then went back on 11/10; Kalshi
        # lists it "returned", with no finalized_ts, as on 11/11
        class C:
            def get(self, path, params=None):
                if path == "/portfolio/deposits":
                    return {"deposits": [
                        {"amount_cents": 100000, "status": "returned", "type": "ach",
                         "created_ts": 1794071727, "fee_cents": 0},
                        {"amount_cents": 100000, "status": "applied", "type": "apm",
                         "created_ts": 1794069900, "finalized_ts": 1794069900,
                         "fee_cents": 0},
                        {"amount_cents": 50000, "status": "reversed", "type": "debit",
                         "created_ts": 1794069000, "finalized_ts": 1794069000}]}
                return {"withdrawals": []}
        from datetime import datetime, timezone
        tr = pf.fetch_transfers(C())
        self.assertEqual(tr, [(1794069900.0, 1000.0)])
        t0 = datetime(2026, 11, 10, 12, 0, 3, tzinfo=timezone.utc)
        t1 = datetime(2026, 11, 11, 12, 0, 11, tzinfo=timezone.utc)
        self.assertEqual(pf.sum_transfers(tr, None, t1), (1000.0, 0.0))
        # the first morning that reads it returned: the all-time total is
        # $1,000 under the prior morning's, so the day takes it out like a
        # withdrawal; the morning after, the totals agree again
        self.assertEqual(pf.day_transfers(tr, {"deposited": 38500.0, "withdrawn": 0},
                                          37500.0, 0.0, t0, t1), -1000.0)
        self.assertEqual(pf.day_transfers(tr, {"deposited": 37500.0, "withdrawn": 0},
                                          37500.0, 0.0, t0, t1), 0.0)

    def test_the_11_11_email_with_the_returned_deposit(self):
        # The 11/11 email: -1,361.36 = trading -881.12 + reward credits
        # -478.84 + residual +0.00 + perps -1.31 + subaccounts -0.09, with
        # 38,500 still counted as deposited. Kalshi took the $1,000 back
        # overnight, so the cash with no trade behind it read -357.97; out of
        # the day, the credits are +521.16 (the IMM modelled +572.76 for 11/10)
        # and total profit is 74,288.43 - 37,500 = 36,788.43
        p = {"today": "2026-11-11", "rows": [_row("KXA-26", value_d=-881.12)],
             "first_run": False, "mark_basis": "last",
             "prior": {"equity_kalshi": 75533.74, "perps_equity": 66.89,
                       "subs_equity": 49.16, "deposited": 38500.0, "withdrawn": 0},
             "equity_kalshi": 74173.78, "cash": 12995.29,
             "kalshi_positions_value": 61178.49, "equity": 83958.39,
             "positions_value": 70963.10, "perps_equity": 65.58, "perps_stale": False,
             "perps": {"equity": 65.58, "positions": []},
             "subs_equity": 49.07, "subs_stale": False, "sub_moves": 0.0,
             "account_value": 74288.43, "unpaid": None,
             "no_trade_cash": -357.97, "collateral_d": 120.87, "net_transfers": -1000.0,
             "total_profit": 36788.43, "deposited": 37500.0, "withdrawn": 0.0}
        subject, text, _ = pf.build_email(p, [], chart_ok=False)
        self.assertEqual(subject, "portfolio 2026-11-11: profit +$36.8k "
                                  "(day -$0.4k: trading -$0.9k, rewards +$0.5k)")
        self.assertIn("vs yesterday: -361.36  =  trading (at last trade) -881.12  +  "
                      "reward credits +521.16  +  valuation residual ", text)
        self.assertIn("perpetuals -1.31  +  subaccounts -0.09  (excludes "
                      "deposits/withdrawals -1,000.00)", text)
        self.assertIn("account value - $37,500.00 deposited, all time", text)

    def test_signed_usd(self):
        self.assertEqual(pf._signed_usd(13138.5), "+$13,138.50")
        self.assertEqual(pf._signed_usd(-0.5), "-$0.50")
        self.assertEqual(pf._signed_usd(-0.004), "+$0.00")

    def test_signed_k(self):
        self.assertEqual(pf._signed_k(18159.31), "+$18.2k")
        self.assertEqual(pf._signed_k(-739.74), "-$0.7k")
        self.assertEqual(pf._signed_k(1234567.0), "+$1,234.6k")
        self.assertEqual(pf._signed_k(-40.0), "$0.0k")
        self.assertEqual(pf._signed_k(0.0), "$0.0k")


class _FakeSubaccountClient:
    """The subaccount endpoints, shaped as Kalshi returned them on 10/9."""

    def __init__(self, fail=False):
        self.fail = fail

    def get(self, path, params=None):
        if self.fail:
            raise RuntimeError("HTTP 503")
        if path == "/portfolio/subaccounts/balances":
            return {"subaccount_balances": [
                {"balance": "19859.5966", "exchange_index": 0, "subaccount_number": 0},
                {"balance": "319.2742", "exchange_index": 2, "subaccount_number": 0},
                {"balance": "290.0000", "exchange_index": 0, "subaccount_number": 1},
                {"balance": "40.0000", "exchange_index": 0, "subaccount_number": 2}]}
        if path == "/portfolio/subaccounts/transfers":
            return {"transfers": [
                {"amount_cents": 30000, "created_ts": 1791509617, "from_subaccount": 0,
                 "to_subaccount": 1},
                {"amount_cents": 5000, "created_ts": 1791520000, "from_subaccount": 1,
                 "to_subaccount": 0},
                {"amount_cents": 4000, "created_ts": 1791530000, "from_subaccount": 1,
                 "to_subaccount": 2}]}
        if path == "/portfolio/balance":
            n = (params or {}).get("subaccount")
            return {1: {"balance_dollars": "290.0000", "portfolio_value": 1225},
                    2: {"balance_dollars": "40.0000", "portfolio_value": 0}}[n]
        raise AssertionError(path)


class SubaccountTests(unittest.TestCase):
    """Jack 2026-10-09: "the reward credit is wrong in the email". The $300
    that funded the NFL sniper's subaccount 1 left the primary's cash with no
    trade behind it, so it read as reward credits +53.24 for +353.24, and
    the subaccount's cash was in neither the account value nor the profit."""

    def test_reads_numbered_subaccounts_and_moves_to_and_from_the_primary(self):
        s = pf.fetch_subaccounts(_FakeSubaccountClient())
        self.assertEqual(s["accounts"], {1: 302.25, 2: 40.0})
        self.assertEqual(s["equity"], 342.25)
        # 1 -> 2 never touches the primary
        self.assertEqual(s["moves"], [(1791509617.0, -300.0), (1791520000.0, 50.0)])

    def test_read_failure_is_none(self):
        self.assertIsNone(pf.fetch_subaccounts(_FakeSubaccountClient(fail=True)))

    def _pf(self, prior_subs=None, subs=300.0, moves=-300.0, ntc=53.24, ek=40287.76,
            stale=False):
        prior = {"equity_kalshi": 40174.75, "perps_equity": 120.93}
        if prior_subs is not None:
            prior["subs_equity"] = prior_subs
        acct = round(ek + 120.27 + (subs or 0.0), 2)
        return {"today": "2026-10-09", "rows": [_row("KXA-26", value_d=-551.18)],
                "first_run": False, "prior": prior, "equity_kalshi": ek,
                "cash": 20127.28, "kalshi_positions_value": 20160.48,
                "equity": 43125.0, "positions_value": 22997.7,
                "perps_equity": 120.27, "perps_stale": False,
                "perps": {"equity": 120.27, "positions": []},
                "subs_equity": subs, "subs_stale": stale,
                "subs": None if stale else {"accounts": {1: subs}, "moves": []},
                "sub_moves": moves, "account_value": acct, "unpaid": None,
                "no_trade_cash": ntc, "net_transfers": 0.0,
                "total_profit": round(acct - 16000.0, 2), "deposited": 16000.0,
                "withdrawn": 0.0}

    def test_the_10_9_email(self):
        # the 10/9 7am run: trading -551.18, no-trade cash +53.24 of which
        # -300.00 was the move to subaccount 1, Kalshi's pricing +610.95,
        # perps -0.66; subaccount 1 held its $300 untouched
        subject, text, html = pf.build_email(self._pf(), [], chart_ok=False)
        self.assertEqual(subject, "portfolio 2026-10-09: profit +$24.7k "
                                  "(day +$0.4k: trading -$0.6k, rewards +$0.4k)")
        self.assertIn("Account value $40,708.03  ·  Kalshi app $40,408.03 "
                      "(without the subaccounts)\n", text)
        self.assertIn("perpetuals $120.27  +  subaccount 1 $300.00 (API-only, not in the "
                      "app; first counted today, so not in the day change)", text)
        self.assertIn("Total profit +$24,708.03", text)
        self.assertIn("vs yesterday: +412.35  =  trading (at mid) -551.18  +  reward "
                      "credits +353.24  +  Kalshi's pricing vs mid +610.95  +  perpetuals "
                      "-0.66  (excludes subaccount transfers -300.00)", text)
        self.assertIn("subaccount 1 <b>$300.00</b>", html)
        self.assertIn("(excludes subaccount transfers -300.00)", html)

    def test_next_morning_the_subaccount_is_in_the_day_change(self):
        # the sniper made +12.25; nothing moved
        p = self._pf(prior_subs=300.0, subs=312.25, moves=0.0, ntc=353.24, ek=40587.76)
        subject, text, _ = pf.build_email(p, [], chart_ok=False)
        self.assertIn("vs yesterday: +424.60  =  trading (at mid) -551.18  +  reward "
                      "credits +353.24  +  Kalshi's pricing vs mid +610.95  +  perpetuals "
                      "-0.66  +  subaccount 1 +12.25\n", text)
        self.assertNotIn("first counted today", text)
        self.assertIn("rewards +$0.4k", subject)

    def test_a_move_with_both_mornings_counted_nets_out(self):
        # $200 more funded, the sniper +12.25: the subaccount is up 212.25,
        # the primary's no-trade cash down 200, and neither is the day
        p = self._pf(prior_subs=300.0, subs=512.25, moves=-200.0, ntc=153.24, ek=40387.76)
        _, text, _ = pf.build_email(p, [], chart_ok=False)
        self.assertIn("vs yesterday: +424.60  =  trading (at mid) -551.18  +  reward "
                      "credits +353.24  +  Kalshi's pricing vs mid +610.95  +  perpetuals "
                      "-0.66  +  subaccount 1 +12.25  (excludes subaccount transfers "
                      "-200.00)", text)

    def test_unread_moves_are_lumped_and_said(self):
        p = self._pf(prior_subs=300.0, moves=None, stale=True)
        subject, text, _ = pf.build_email(p, [], chart_ok=False)
        self.assertIn("reward credits & subaccount moves +53.24", text)
        self.assertIn("rewards & subaccount moves +$0.1k", subject)
        self.assertIn("subaccounts $300.00 (API-only, not in the app; yesterday's value: "
                      "today's read failed)", text)

    def test_headline_gives_the_kalshi_apps_figure(self):
        # Jack 2026-10-28: "app shows 58.5k across main account and perps"
        # against the email's $59.6k: the subaccounts are API-only, so the
        # app's figure is the account value less them
        p = self._pf(prior_subs=300.0, subs=312.25, moves=0.0, ntc=353.24, ek=40587.76)
        _, text, html = pf.build_email(p, [], chart_ok=False)
        self.assertIn("Account value $41,020.28  ·  Kalshi app $40,708.03 "
                      "(without the subaccounts)\n", text)
        self.assertIn("subaccount 1 $312.25 (API-only, not in the app)\n", text)
        self.assertIn("Kalshi app $40,708.03 (without the subaccounts)", html)
        self.assertLess(html.index("Account value"), html.index("Kalshi app"))
        self.assertLess(html.index("Kalshi app"), html.index("Total profit"))
        # no subaccounts: the app shows the account value itself
        _, text, html = pf.build_email(PerpsAndRewardsTests._pf(self), [], chart_ok=False)
        self.assertNotIn("Kalshi app", text + html)

    def test_history_and_chart_carry_the_subaccounts(self):
        import os
        import tempfile
        rows = pf.upsert_history([], "2026-10-09", 20127.28, 22997.7, 43125.0,
                                 20160.48, 120.27, 1897.31, 300.0)
        tmp = tempfile.mkdtemp()
        old = (pf.DATA_DIR, pf.HISTORY_CSV)
        pf.DATA_DIR, pf.HISTORY_CSV = tmp, os.path.join(tmp, "h.csv")
        try:
            pf.write_history(rows)
            back = pf.load_history()
        finally:
            pf.DATA_DIR, pf.HISTORY_CSV = old
        self.assertEqual(back[0]["subs_equity"], 300.0)


class ProfitChartTests(unittest.TestCase):
    """Jack 2026-10-10: "instead of chart of account value, show 2 lines:
    Realized profit (+$23,916.81) / Estimated profit (est. +$27,021.04 after
    rewards are paid out)"."""

    def _history(self):
        rows = pf.upsert_history([], "2026-09-28", 10000.0, 12900.0, 22900.0,
                                 12500.0, 124.95)                 # no estimate yet
        rows = pf.upsert_history(rows, "2026-10-09", 20127.28, 22997.7, 43124.98,
                                 20160.48, 120.27, 1897.31, 300.0)
        return pf.upsert_history(rows, "2026-10-10", 10332.79, 33764.43, 44097.22,
                                 31163.03, 120.99, 3104.23, 300.0)

    # 16k in before 9/28; a 2k deposit at 10/9 16:00Z; a 500 withdrawal on
    # 10/9 at 10:59Z, before that morning's 7:00 ET cut
    TRANSFERS = [(1790000000.0, 16000.0), (1791561600.0, 2000.0),
                 (1791543540.0, -500.0)]

    def test_each_morning_nets_the_transfers_made_by_then(self):
        pts = pf.profit_series(self._history(), self.TRANSFERS)
        (d0, p0, e0), (d1, p1, e1), (d2, p2, e2) = pts
        self.assertEqual(str(d0), "2026-09-28")
        self.assertEqual(p0, 6624.95)
        self.assertIsNone(e0)                                     # not recorded then
        self.assertEqual(p1, round(40708.03 - 16000.0 + 500.0, 2))
        self.assertEqual(e1, round(p1 + 1897.31, 2))
        self.assertEqual(p2, round(41916.81 - 18000.0 + 500.0, 2))

    def test_today_is_the_headline_figure(self):
        pts = pf.profit_series(self._history(), self.TRANSFERS,
                               today="2026-10-10", today_profit=23916.81)
        self.assertEqual(pts[-1][1:], (23916.81, 27021.04))

    def test_no_deposit_history_no_chart(self):
        self.assertFalse(pf.render_chart(self._history(), None, "unused.png"))

    def test_renders(self):
        import os
        import tempfile
        out = os.path.join(tempfile.mkdtemp(), "c.png")
        self.assertTrue(pf.render_chart(self._history(), self.TRANSFERS, out,
                                        "2026-10-10", 23916.81))
        self.assertGreater(os.path.getsize(out), 1000)

    def test_past_mornings_net_the_deposits_their_own_run_recorded(self):
        # Jack 2026-10-17: "Fix it" -- the chart plotted 10/11-10/15 $500 low.
        # The $500 ACH started 10/10 11:52Z was pending, cash not credited,
        # until it cleared overnight 10/15 -> 10/16; re-read now, Kalshi dates
        # it 10/10. The points must be the totals those mornings' emails printed
        from datetime import datetime, timezone
        rows = pf.upsert_history([], "2026-10-14", 31066.14, 28431.25, 59497.39,
                                 24678.48, 97.3, 2845.05, 300.0, 28000.0, 0)
        rows = pf.upsert_history(rows, "2026-10-15", 30949.92, 30251.03, 61200.95,
                                 25956.94, 89.93, 3434.79, 300.0, 28000.0, 0)
        rows = pf.upsert_history(rows, "2026-10-16", 29590.91, 32079.46, 61670.37,
                                 27072.0, 93.2, 2606.84, 300.0, 28500.0, 0)
        ach = datetime(2026, 10, 10, 11, 52, 8, tzinfo=timezone.utc).timestamp()
        transfers = [(1790000000.0, 28000.0), (ach, 500.0)]
        pts = pf.profit_series(rows, transfers, today="2026-10-16", today_profit=28556.11)
        self.assertEqual([p for _, p, _ in pts], [28141.92, 29296.79, 28556.11])
        # without recorded totals a morning nets the dated transfers: the old
        # points, $500 low
        for r in rows:
            r["deposited"] = r["withdrawn"] = ""
        pts = pf.profit_series(rows, transfers, today="2026-10-16", today_profit=28556.11)
        self.assertEqual([p for _, p, _ in pts], [27641.92, 28796.79, 28556.11])

    def test_old_history_rows_take_the_totals_from_their_snapshot(self):
        import json
        import os
        import tempfile
        tmp = tempfile.mkdtemp()
        old = (pf.DATA_DIR, pf.HISTORY_CSV)
        pf.DATA_DIR, pf.HISTORY_CSV = tmp, os.path.join(tmp, "h.csv")
        try:
            # a history file from before the columns, and the 10/15 snapshot
            with open(pf.HISTORY_CSV, "w", newline="", encoding="utf-8") as f:
                f.write("date,cash,positions_value,equity,kalshi_positions_value,"
                        "perps_equity,unpaid_rewards_est,subs_equity\n"
                        "2026-10-04,10379.84,25199.16,35579.0,23588.53,132.12,,\n"
                        "2026-10-15,30949.92,30251.03,61200.95,25956.94,89.93,"
                        "3434.79,300.0\n")
            with open(pf.snapshot_path("2026-10-15"), "w", encoding="utf-8") as f:
                json.dump({"date": "2026-10-15", "deposited": 28000.0, "withdrawn": 0}, f)
            back = pf.load_history()
            # 10/4's snapshot predates the totals: still the dated transfers
            self.assertEqual((back[0]["deposited"], back[0]["withdrawn"]), ("", ""))
            self.assertEqual((back[1]["deposited"], back[1]["withdrawn"]), (28000.0, 0.0))
            # written back with the new columns, they no longer need the snapshot
            pf.write_history(back)
            os.remove(pf.snapshot_path("2026-10-15"))
            again = pf.load_history()
            self.assertEqual((again[1]["deposited"], again[1]["withdrawn"]), (28000.0, 0.0))
        finally:
            pf.DATA_DIR, pf.HISTORY_CSV = old


class CollateralTests(unittest.TestCase):
    """Jack 2026-10-09, after the subaccount fix: "still seems wrong. i see
    $700+ of incentive rewards this morning". Kalshi hands back collateral
    on positions across mutually exclusive outcomes and takes it back when
    they change or settle: cash with no fill or settlement behind it, which
    Kalshi's valuation offsets. It read as reward credits."""

    def test_returned_is_markets_exposure_less_events_exposure(self):
        # Quebec 4th place, NO on three parties (80 + 40 + 60): at most one
        # NO loses, so $100 is guaranteed and came back up front
        events = {"KXQUEBEC4TH-26OCT05": {"realized": 0.0, "fees": 0.0, "exposure": 52.0},
                  "KXHIGHNY-26OCT09": {"realized": 0.0, "fees": 0.0, "exposure": 12.5}}
        mkt = {"KXQUEBEC4TH-26OCT05-4-QS": {"pos": -80.0, "cost": 72.0},
               "KXQUEBEC4TH-26OCT05-4-PCQ": {"pos": -40.0, "cost": 30.0},
               "KXQUEBEC4TH-26OCT05-4-CAQ": {"pos": -60.0, "cost": 50.0},
               "KXHIGHNY-26OCT09-B70.5": {"pos": 25.0, "cost": 12.5}}
        self.assertEqual(pf.collateral_returned(events, mkt), 100.0)

    def _pf(self, collateral_d):
        p = SubaccountTests._pf(self)
        p["collateral_d"] = collateral_d
        return p

    def test_a_take_back_leaves_the_reward_credits(self):
        # the 10/9 email with Kalshi taking back $450 of collateral: the
        # credits are the $803.24 that really came in; the -450 had sat in
        # them and +450 in Kalshi's pricing vs mid (its valuation rose as
        # the cash went), so both drop it and the day is unchanged
        subject, text, html = pf.build_email(self._pf(-450.0), [], chart_ok=False)
        self.assertIn("vs yesterday: +412.35  =  trading (at mid) -551.18  +  reward "
                      "credits +803.24  +  Kalshi's pricing vs mid +160.95  +  perpetuals "
                      "-0.66  (excludes subaccount transfers -300.00)", text)
        self.assertIn("rewards +$0.8k", subject)
        # the footnote that explained it is cut (Jack 2026-10-25: "Cut out")
        self.assertNotIn("collateral Kalshi took back", text + html)

    def test_a_release_is_not_a_reward(self):
        _, text, _ = pf.build_email(self._pf(200.0), [], chart_ok=False)
        self.assertIn("reward credits +153.24", text)
        self.assertIn("Kalshi's pricing vs mid +810.95", text)

    def test_unrecorded_prior_lumps_and_says_so(self):
        # the first morning after the change: the prior snapshot has no
        # collateral reading, so the credits still hold its move
        subject, text, html = pf.build_email(self._pf(None), [], chart_ok=False)
        self.assertIn("reward credits & Kalshi collateral +353.24", text)
        self.assertIn("rewards & collateral +$0.4k", subject)
        self.assertIn("reward credits &amp; Kalshi collateral", html)


class EquityColumnRenamedTests(unittest.TestCase):
    """North star C1 (review R-261210-18; Jack 2026-12-11: "do north-star steps"): the
    history's "equity" column (cash + our own marks) counted the collateral Kalshi
    released early twice; it is cash_plus_own_marks now, beside released_collateral and
    account_value (history_account_value: cash + Kalshi's valuation + perps + subs)."""

    OLD_HEADER = ("date,cash,positions_value,equity,kalshi_positions_value,perps_equity,"
                  "unpaid_rewards_est,subs_equity,deposited,withdrawn")

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old = (pf.DATA_DIR, pf.HISTORY_CSV)
        pf.DATA_DIR, pf.HISTORY_CSV = self.tmp, os.path.join(self.tmp, "h.csv")

    def tearDown(self):
        pf.DATA_DIR, pf.HISTORY_CSV = self.old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def header(self):
        with open(pf.HISTORY_CSV, encoding="utf-8") as f:
            return f.readline().strip().split(",")

    def test_a_new_row_round_trips_the_three_columns(self):
        # 12/10's morning: cash 9,538.41, our marks 136,302.03, Kalshi's 114,363.65,
        # collateral returned 21,938.41, subaccounts 49.05
        rows = pf.upsert_history([], "2026-12-10", 9538.41, 136302.03, 145840.44, 114363.65,
                                 0.0, 3288.78, 49.05, 59900.0, 0.0, 21938.41)
        pf.write_history(rows)
        h = self.header()
        self.assertNotIn("equity", h)
        self.assertEqual(h[3], "cash_plus_own_marks")
        self.assertEqual(h[-2:], ["released_collateral", "account_value"])
        back = pf.load_history()[0]
        self.assertEqual(back["cash_plus_own_marks"], 145840.44)
        self.assertEqual(back["released_collateral"], 21938.41)
        self.assertEqual(back["account_value"], round(9538.41 + 114363.65 + 0.0 + 49.05, 2))
        self.assertEqual(back["account_value"], round(pf.history_account_value(back), 2))
        # the old column less the released collateral is cash + Kalshi's valuation here
        self.assertAlmostEqual(back["cash_plus_own_marks"] - back["released_collateral"],
                               9538.41 + 114363.65, delta=0.05)

    def test_a_file_with_the_old_header_still_reads_and_is_rewritten(self):
        with open(pf.HISTORY_CSV, "w", encoding="utf-8", newline="") as f:
            f.write(self.OLD_HEADER + "\n")
            f.write("2026-08-14,10841.96,9444.3,20286.26,8764.04,,,,,\n")
            f.write("2026-08-15,10642.31,9772.33,20414.64,,,,,,\n")              # no Kalshi value
            f.write("2026-12-09,7713.41,134423.21,142136.62,112389.28,20.49,2260.49,49.05,"
                    "56900.0,0.0\n")
        with open(pf.snapshot_path("2026-12-09"), "w", encoding="utf-8") as f:
            json.dump({"collateral_returned": 22033.9}, f)
        rows = pf.load_history()
        self.assertEqual([r["date"] for r in rows], ["2026-08-14", "2026-08-15", "2026-12-09"])
        self.assertEqual(rows[0]["cash_plus_own_marks"], 20286.26)
        self.assertEqual(rows[0]["account_value"], round(10841.96 + 8764.04, 2))
        self.assertEqual(rows[1]["account_value"], 20414.64)       # our marks: no Kalshi value
        self.assertEqual(rows[0]["released_collateral"], "")       # before snapshots record it
        self.assertEqual(rows[2]["released_collateral"], 22033.9)  # from its snapshot
        self.assertEqual(rows[2]["account_value"], round(7713.41 + 112389.28 + 20.49 + 49.05, 2))
        pf.write_history(rows)
        self.assertEqual(self.header(), pf.HISTORY_COLS)
        again = pf.load_history()
        self.assertEqual(again, rows)

    def test_the_morning_passes_the_collateral(self):
        rows = pf.upsert_history([], "2026-12-11", 100.0, 300.0, 400.0, 250.0)
        self.assertEqual((rows[0]["released_collateral"], rows[0]["account_value"]), ("", 350.0))


class ImmSectionTests(unittest.TestCase):
    """Jack 2026-10-02: "cut it as a standalone email and add it into the
    Kalshi portfolio ... email" -- the IMM digest is a section of this one."""

    def _pf(self):
        return BuildEmailTests._pf(self)

    def test_section_follows_the_movers_and_flags_the_subject(self):
        imm = {"text": "INCENTIVE MM body", "html": "<div>IMM-HTML</div>",
               "subject_flag": " - PICK-OFF WINDOW"}
        subject, text, html = pf.build_email(self._pf(), [], chart_ok=False, imm=imm)
        self.assertTrue(subject.endswith("trading -$0.2k) - PICK-OFF WINDOW"), subject)
        self.assertLess(text.index("ALL FAMILIES"), text.index("INCENTIVE MM body"))
        self.assertLess(html.index("ALL FAMILIES"), html.index("<div>IMM-HTML</div>"))
        self.assertTrue(html.endswith("<div>IMM-HTML</div></div>"))

    def test_a_failed_section_is_one_line_not_a_held_email(self):
        subject, text, html = pf.build_email(self._pf(), [], chart_ok=False,
                                             imm={"error": "exit 1, see <log>"})
        self.assertIn("INCENTIVE MM: section unavailable (exit 1, see <log>)", text)
        self.assertIn("Incentive MM section unavailable: exit 1, see &lt;log>", html)
        self.assertNotIn("PICK-OFF", subject)

    def test_no_section_leaves_the_email_as_it_was(self):
        self.assertEqual(pf.build_email(self._pf(), [], chart_ok=False),
                         pf.build_email(self._pf(), [], chart_ok=False, imm=None))

    def test_the_section_is_built_in_a_child_process(self):
        import os
        import tempfile
        d = tempfile.mkdtemp()
        old = (pf.LOG_DIR, pf.IMM_SECTION_LOG)
        pf.LOG_DIR, pf.IMM_SECTION_LOG = d, os.path.join(d, "imm-section.log")

        def script(name, body):
            p = os.path.join(d, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write(body)
            return p
        try:
            # stands in for send_imm_digest.py --section-out PATH; the child
            # writes UTF-8 whatever the task console's code page
            ok = script("ok.py", "import json, os, sys\n"
                                 "assert os.environ['PYTHONIOENCODING'] == 'utf-8'\n"
                                 "print('\\u2014 building')\n"
                                 "with open(sys.argv[2], 'w', encoding='utf-8') as f:\n"
                                 "    json.dump({'text': 'T \\u2014', 'html': 'H',"
                                 " 'subject_flag': ''}, f)\n")
            sec = pf.imm_section("2026-10-02", script=ok, timeout=60)
            self.assertEqual((sec.get("text"), sec.get("html")), ("T \u2014", "H"), sec)
            self.assertTrue(os.path.exists(os.path.join(d, "imm_section_2026-10-02.json")))
            sec = pf.imm_section("2026-10-02", timeout=60,
                                 script=script("bad.py", "print('boom')\nraise SystemExit(3)\n"))
            self.assertIn("exit 3", sec["error"])
            with open(pf.IMM_SECTION_LOG, encoding="utf-8") as f:
                log_text = f.read()
            self.assertIn("boom", log_text)
            self.assertIn("\u2014 building", log_text)
            sec = pf.imm_section("2026-10-02", timeout=1,
                                 script=script("slow.py", "import time\ntime.sleep(30)\n"))
            self.assertIn("timed out", sec["error"])
            sec = pf.imm_section("2026-10-02", timeout=60,
                                 script=script("empty.py", "raise SystemExit(0)\n"))
            self.assertIn("unreadable output", sec["error"])
        finally:
            pf.LOG_DIR, pf.IMM_SECTION_LOG = old
            import shutil
            shutil.rmtree(d, ignore_errors=True)



FIELDS = ["rew", "pnl", "real", "du", "xfer", "fills", "cts", "usd", "mk", "mk_n",
          "mk_cts", "rest", "pos0", "pos1", "mk0", "mk1", "settled", "cr", "cs", "fx"]


def _drow(rew=0.0, pnl=0.0, cr=0.0, cs=0.0, m5=0.0, m4=0.0, settled=0):
    r = [0.0] * len(FIELDS)
    r[FIELDS.index("rew")], r[FIELDS.index("pnl")] = rew, pnl
    r[FIELDS.index("cr")], r[FIELDS.index("cs")] = cr, cs
    r[FIELDS.index("settled")] = settled
    r[FIELDS.index("fx")] = [0.0, 0.0, m5, 0.0, m4, 0.0, 0.0, 0.0] if (m5 or m4) else 0
    return r


def _dash(bad_week=True, generated=None):
    """A dashboard data object over 10/05-10/19 (10/19 = today, still running).
    The prior week every market makes +$50/day. The last 7 full days
    (10/12-10/18), yesterday = 10/18:
      KXBIG (Sports & awards, live): quoting -$25 every day, the price
        trending through the fills (4-hour mark-out) -> PAUSE;
      KXGAS (Gas & diesel, live): quoting -$8 every day, picked off within
        5 minutes -> SHRINK;
      KXONE (Esports, over): -$150 on 10/14 only, +$5 rewards a day -> a
        losing week of one-offs, NO CHANGE;
      KXCA-X (Carbon Arc consumer): quoting +$25/day, held positions
        -$45/day; open losers KXCA-X-1 (little left to lose -> HOLD) and
        KXCA-Y-1 (down $60, $80 still at risk -> TRIM);
      KXTM (TRUMP mentions): +$40/day -> KEEP;
      KXAI (AI & tech): +$40/day, but -$200 of fills on 10/18 that settled
        against us -> one bad day, NO CHANGE."""
    from datetime import date, timedelta
    markets = {
        "KXBIG-1-A": {"fam": "Sports & awards", "ser": "KXBIG", "ev": "KXBIG-1", "sel": True},
        "KXGAS-1-A": {"fam": "Gas & diesel", "ser": "KXGAS", "ev": "KXGAS-1", "sel": True},
        "KXONE-1-A": {"fam": "Esports", "ser": "KXONE", "ev": "KXONE-1", "sel": False},
        "KXCA-X-1": {"fam": "Carbon Arc consumer", "ser": "KXCA", "ev": "KXCA-X", "sel": True,
                     "pos": -50.0, "avg": 40.0, "mark": 99.0, "u": -60.0, "wc": -5.0},
        "KXCA-Y-1": {"fam": "Carbon Arc consumer", "ser": "KXCA", "ev": "KXCA-Y", "sel": True,
                     "pos": 200.0, "avg": 70.0, "mark": 40.0, "u": -60.0, "wc": -80.0},
        "KXTM-1-A": {"fam": "TRUMP mentions", "ser": "KXTM", "ev": "KXTM-1", "sel": True},
        "KXAI-1-A": {"fam": "AI & tech", "ser": "KXAI", "ev": "KXAI-1", "sel": True},
    }
    days = {}
    for k in range(15):
        d = (date(2026, 10, 5) + timedelta(days=k)).isoformat()
        if d < "2026-10-12":
            m = {t: _drow(rew=50.0) for t in markets}
        elif bad_week:
            m = {"KXBIG-1-A": _drow(rew=5.0, pnl=-30.0, m4=-30.0),
                 "KXGAS-1-A": _drow(rew=2.0, pnl=-10.0, m5=-8.0),
                 "KXONE-1-A": _drow(rew=5.0, pnl=-150.0 if d == "2026-10-14" else 0.0),
                 "KXCA-X-1": _drow(rew=30.0, pnl=-50.0, cr=-45.0),
                 "KXTM-1-A": _drow(rew=50.0, pnl=-10.0),
                 "KXAI-1-A": _drow(rew=40.0, pnl=-200.0 if d == "2026-10-18" else 0.0,
                                   settled="settled NO" if d == "2026-10-18" else 0)}
        else:
            m = {"KXTM-1-A": _drow(rew=50.0, pnl=-10.0), "KXAI-1-A": _drow(rew=20.0)}
        days[d] = {"m": m}
    return {"day_fields": FIELDS, "days": days, "markets": markets,
            "fx_keys": ["fe", "fe_cts", "m5", "m5_cts", "m4", "m4_cts", "mt", "mt_cts"],
            "generated": generated if generated is not None
            else pf.ET.localize(pf.datetime(2026, 10, 19, 6, 55)).timestamp()}


LINE_TITLES = {"KXVENUEPERFORM-REDROCKS28JAN01": "Who Will Perform at Red Rocks in 2027?",
               "KXMLBALCSMVP-26": "ALCS MVP Winner",
               "KXHIGHAA-26OCT19": "Highest temperature in Aa on Oct 19, 2026?",
               "KXHIGHBB-26OCT19": "Highest temperature in Bb on Oct 19, 2026?",
               "KXHIGHCC-26OCT19": "Highest temperature in Cc on Oct 19, 2026?",
               "KXTM-9": "What will Trump say at the rally?"}


def _lines_dash():
    """_dash() plus the lines below the family (Jack 2026-10-25: "How about
    mlb, red rocks, etc? ... where to double down ... new
    families/series/events"), all in the 14 full days 10/05-10/18:
      MLB (Sports & awards): the ALCS MVP quoted 10/05-10/15, its fills
        -$40 on 10/13 and 10/14, then decided (not quoted); the World Series
        MVP +$6/day, -$10 held on 10/18; KXMLBSERIESHR new on 10/17.
      Sports & venues: Red Rocks +$3/day rewards, -$1/day fills; Gillette
        held +$20 on 10/10, not quoted.
      Highest temperature in Aa / Bb / Cc: three series new on 10/16, +$4/day
        each -> one new line.
      KXTM-9: a new event of the running KXTM, +$30/day from 10/16.
      KXNFLLADDERREC (Sports ladders): +$100/day to 10/11, +$1 on 10/12,
        then nothing quoted -> IDLE.
      KXFADE (Other prints): +$20/day rewards to 10/11, +$1/day since ->
        rewards faded.
      KXTINY (Other prints): +$0.20/day -> one of the smaller lines."""
    d = _dash()
    mk = d["markets"]
    sp = {"fam": "Sports & awards", "grp": "Sports & venues"}
    mk["KXMLBALCSMVP-26-X"] = dict(sp, ser="KXMLBALCSMVP", ev="KXMLBALCSMVP-26", sel=False)
    mk["KXMLBWSMVP-26-Y"] = dict(sp, ser="KXMLBWSMVP", ev="KXMLBWSMVP-26", sel=True)
    mk["KXMLBSERIESHR-26-P"] = dict(sp, ser="KXMLBSERIESHR", ev="KXMLBSERIESHR-26", sel=True)
    mk["KXVENUEPERFORM-REDROCKS28JAN01-A"] = dict(sp, ser="KXVENUEPERFORM",
                                                  ev="KXVENUEPERFORM-REDROCKS28JAN01", sel=True)
    mk["KXVENUEPERFORM-GILLETTE27JAN01-A"] = dict(sp, ser="KXVENUEPERFORM",
                                                  ev="KXVENUEPERFORM-GILLETTE27JAN01", sel=False)
    for c in ("AA", "BB", "CC"):
        mk[f"KXHIGH{c}-26OCT19-B70"] = {"fam": "Weather & quakes", "grp": f"KXHIGH{c}",
                                        "ser": f"KXHIGH{c}", "ev": f"KXHIGH{c}-26OCT19",
                                        "sel": True}
    mk["KXTM-9-A"] = {"fam": "TRUMP mentions", "ser": "KXTM", "ev": "KXTM-9", "sel": True}
    mk["KXNFLLADDERREC-1-A"] = {"fam": "Sports & awards", "grp": "Sports ladders",
                                "ser": "KXNFLLADDERREC", "ev": "KXNFLLADDERREC-1", "sel": False}
    mk["KXFADE-1-A"] = {"fam": "Other prints", "ser": "KXFADE", "ev": "KXFADE-1", "sel": True}
    mk["KXTINY-1-A"] = {"fam": "Other prints", "ser": "KXTINY", "ev": "KXTINY-1", "sel": True}
    for day, v in d["days"].items():
        if day == "2026-10-19":
            continue
        m = v["m"]
        if day <= "2026-10-15":
            m["KXMLBALCSMVP-26-X"] = _drow(rew=5.0, pnl=-40.0 if day in ("2026-10-13",
                                                                         "2026-10-14") else 0.0)
        m["KXMLBWSMVP-26-Y"] = _drow(rew=6.0, pnl=-10.0 if day == "2026-10-18" else 0.0,
                                     cr=-10.0 if day == "2026-10-18" else 0.0)
        if day >= "2026-10-17":
            m["KXMLBSERIESHR-26-P"] = _drow(rew=2.0, pnl=-5.0 if day == "2026-10-18" else 0.0)
        m["KXVENUEPERFORM-REDROCKS28JAN01-A"] = _drow(rew=3.0, pnl=-1.0)
        if day == "2026-10-10":
            m["KXVENUEPERFORM-GILLETTE27JAN01-A"] = _drow(pnl=20.0, cr=20.0)
        if day >= "2026-10-16":
            for c in ("AA", "BB", "CC"):
                m[f"KXHIGH{c}-26OCT19-B70"] = _drow(rew=4.0)
            m["KXTM-9-A"] = _drow(rew=30.0)
        if day <= "2026-10-12":
            m["KXNFLLADDERREC-1-A"] = _drow(rew=100.0 if day < "2026-10-12" else 1.0)
        m["KXFADE-1-A"] = _drow(rew=20.0 if day < "2026-10-12" else 1.0)
        m["KXTINY-1-A"] = _drow(rew=0.2)
    return d


class AdviceTests(unittest.TestCase):
    """Jack 2026-10-19: "In daily portfolio digest email, share
    recommendations on what I should do based on prior day trading
    performance"; 2026-10-22: "Center it around last day's results (though
    still contextualize with 7D results). Make it more insightful with clear
    recommendations and why"; 2026-10-25: "Make sure daily email suggestions
    comb through both specific events and families"."""

    def setUp(self):
        from unittest import mock
        self.real_titles = pf.load_event_titles     # the real cache reader
        p = mock.patch.object(pf, "load_event_titles", return_value={})
        p.start()
        self.addCleanup(p.stop)

    def test_families_and_specific_events(self):
        d = _dash()
        # a family losing on two series at once -> one family line (its
        # series' own lines folded in); a live event that lost yesterday
        # -> its own line, by its title
        for t, ser in (("KXM1-1-A", "KXM1"), ("KXM2-1-A", "KXM2")):
            d["markets"][t] = {"fam": "Other mentions", "ser": ser, "ev": t[:-2], "sel": True}
        d["markets"]["KXTM-2-A"] = {"fam": "TRUMP mentions", "ser": "KXTM", "ev": "KXTM-2",
                                    "sel": True}
        for k, v in d["days"].items():
            if k >= "2026-10-12":
                v["m"]["KXM1-1-A"] = _drow(pnl=-12.0, m5=-10.0)
                v["m"]["KXM2-1-A"] = _drow(pnl=-12.0, m5=-10.0)
        d["days"]["2026-10-18"]["m"]["KXTM-2-A"] = _drow(rew=5.0, pnl=-45.0, m5=-30.0)
        adv = pf.imm_advice(d, "2026-10-19",
                            titles={"KXTM-2": "What will Trump say on Sunday?"})
        recs = adv["recs"]
        fam = [t for v, t in recs if t.startswith("the Other mentions family")]
        self.assertEqual(len(fam), 1)
        self.assertIn("its quoting lost -$168 over the 7 days", fam[0])
        self.assertIn("losing on 7 of them", fam[0])
        self.assertIn("Its worst series: KXM1 -$84, KXM2 -$84.", fam[0])
        self.assertIn("Still quoted and down yesterday: KXM1-1 -$12, KXM2-1 -$12.", fam[0])
        self.assertFalse([t for v, t in recs if t.startswith(("KXM1 (", "KXM2 ("))])
        ev = [(v, t) for v, t in recs if t.startswith("the event ")]
        self.assertEqual(ev, [("SHRINK", "the event What will Trump say on Sunday? (KXTM-2), "
                                         "TRUMP mentions. Why: its quoting lost -$40 yesterday "
                                         "-- fills -$45 against rewards +$5; most of it within 5 "
                                         "minutes of the fills (picked off: the takers knew "
                                         "first) -- and -$40 over its 7 days, still quoted.")])
        # the series rule still has its own (KXBIG, KXGAS); the families
        # come first, then the series, then the events
        verbs = [v for v, _ in recs]
        self.assertEqual(verbs[:4], ["SHRINK", "PAUSE", "SHRINK", "SHRINK"])
        # one losing series alone is the series rule's, not a family line
        self.assertFalse([t for v, t in recs if t.startswith("the Sports & awards family")])
        # the shrunk event is noted on its line, which keeps its own call and
        # is not doubled while one of its events is cut
        row = [r for f in adv["lines"] for r in f["rows"]
               if r["name"] == "KXTM -- What will Trump say on Sunday?"][0]
        self.assertEqual(row["call"], "KEEP")
        self.assertTrue(row["why"].endswith("; SHRINK the event What will Trump say on Sunday? "
                                            "(see the recommendations)"), row["why"])
        self.assertNotIn("DOUBLE DOWN", verbs)
        # an event up over its week: one bad day, unless its family's own
        # one-bad-day line already says so
        d["days"]["2026-10-17"]["m"]["KXTM-2-A"] = _drow(rew=100.0)
        recs = pf.imm_advice(d, "2026-10-19", titles={})["recs"]
        self.assertIn(("NO CHANGE", "the event KXTM-2, TRUMP mentions. Why: its quoting lost "
                                    "-$40 yesterday -- fills -$45 against rewards +$5; most of it "
                                    "within 5 minutes of the fills (picked off: the takers knew "
                                    "first) -- but it is +$60 over its 7 days: one bad day."),
                      recs)
        self.assertFalse([t for v, t in recs if t.startswith("the event KXAI-1")])

    def test_event_titles(self):
        import json
        import tempfile
        self.assertEqual(pf._ascii("The Mongoose · Rotten Tomatoes score"),
                         "The Mongoose - Rotten Tomatoes score")
        self.assertEqual(pf._ascii("Flávio Bolsonaro – runoff"), "Flavio Bolsonaro - runoff")
        tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(tmp, "cache"))
        with open(os.path.join(tmp, "cache", "event_titles.json"), "w", encoding="utf-8") as f:
            json.dump({"KXA-1": "A · one", "KXB-1": ""}, f)
        with open(os.path.join(tmp, "cache", "pocket_event_titles.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"KXA-1": "ignored", "KXB-1": "Bee"}, f)
        self.assertEqual(self.real_titles(os.path.join(tmp, "imm_dashboard.html")),
                         {"KXA-1": "A - one", "KXB-1": "Bee"})
        self.assertEqual(self.real_titles(os.path.join(tmp, "nowhere", "x.html")), {})
        # the drivers and the position lines carry the titles
        adv = pf.imm_advice(_dash(), "2026-10-19", titles={"KXAI-1": "AI index", "KXCA-X": "Ad spend"})
        self.assertIn("(AI index -$160)", adv["drivers"][0])
        self.assertIn("Biggest: KXCA-X-1 -- Ad spend (50 YES sold at 40c",
                      [t for v, t in adv["recs"] if v == "HOLD"][0])

    def test_yesterday_leads_then_what_moved_it(self):
        adv = pf.imm_advice(_dash(), "2026-10-19")
        self.assertEqual(adv["title"], "What to do -- Sun 10/18")
        # 10/18: rewards 2+5+5+30+50+40, trading -10-30+0-50-10-200
        # the long view (Jack 2026-10-22: "Also include L30D for context") is
        # every full day up to 30 -- 14 on this fixture
        self.assertEqual(adv["headline"],
                         "Yesterday -$168: rewards +$132, trading -$300. Below normal: the "
                         "worst of the last 14 days (median +$191). Last 7 days -$126 "
                         "(-$18/day), vs +$2,450 the 7 before; last 14 days +$2,324 "
                         "(+$166/day: rewards +$3,374, trading -$1,050).")
        self.assertEqual(adv["drivers"], [
            "AI & tech -$160 (7 days +$80, 14 days +$430): fills -$200 against rewards "
            "+$40 -- the fills ended on the wrong side of the settlement (KXAI-1 -$160).",
            "TRUMP mentions +$40 (7 days +$280, 14 days +$630): rewards +$50 against "
            "fills -$10 (KXTM-1 +$40).",
            "Sports & awards -$25 (7 days -$175, 14 days +$175): fills -$30 against "
            "rewards +$5 -- the price trended through the fills over the next hours "
            "(KXBIG-1 -$25)."])

    def test_recommendations_each_with_their_why(self):
        recs = pf.imm_advice(_dash(), "2026-10-19")["recs"]
        self.assertEqual([v for v, _ in recs],
                         ["PAUSE", "SHRINK", "TRIM", "HOLD", "NO CHANGE", "NO CHANGE",
                          "DOUBLE DOWN", "KEEP"])
        txt = dict(enumerate(t for _, t in recs))
        # persistent quoting losses on live series, worst first, with how they
        # lost -- and the month's say: these months paid on rewards that have
        # since faded (+$50/day the week before), so they are no defence
        self.assertEqual(txt[0], "KXBIG (Sports & awards). Why: its quoting lost -$175 over "
                                 "the 7 days -- fills -$210 against rewards +$35 -- losing on 7 "
                                 "of them and again yesterday (-$25); the price trended through "
                                 "the fills over the next hours. Its 14 days paid (+$175 over "
                                 "14, losing on 7 of the 14 days it traded), but on rewards "
                                 "since faded to +$5/day from +$28/day: no defence.")
        self.assertIn("KXGAS (Gas & diesel). Why: its quoting lost -$56 over the 7 days", txt[1])
        self.assertIn("most of it within 5 minutes of the fills (picked off", txt[1])
        self.assertIn("Its 14 days paid (+$294 over 14, losing on 7 of the 14 days it "
                      "traded), but on rewards since faded to +$2/day from +$26/day: no "
                      "defence.", txt[1])
        # inventory: a lot still at risk -> trim; the rest -> hold, why
        self.assertIn("KXCA-Y-1 if you no longer believe it. Why: $80 is still at risk on a "
                      "position already -$60 (200 YES bought at 70c, now 40c: -$60, $80 left "
                      "to lose), in Carbon Arc consumer, whose held positions cost -$315",
                      txt[2])
        self.assertIn("held positions cost -$315 over 7 days (Carbon Arc consumer -$315; "
                      "-$315 over 14) while those families' quoting paid. The 1 still open "
                      "is down -$60 with at most $5 more to lose", txt[3])
        self.assertIn("Biggest: KXCA-X-1 (50 YES sold at 40c, now 99c", txt[3])
        # one bad day; a losing week of one-offs (the series is over)
        self.assertIn("AI & tech. Why: one bad day (-$160: fills -$200", txt[4])
        self.assertIn("inside a +$80 week (14 days +$430).", txt[4])
        self.assertEqual(txt[5], "Esports. Why: -$115 over 7 days (quoting -$115, held "
                                 "positions $0), but no series in it is losing day after "
                                 "day; the biggest: KXONE -$115 (over); 14 days +$235; "
                                 "yesterday +$5.")
        # a line earning every day with light fills: x1.5 by the size study
        # (Jack 2026-10-25: "give suggestions on where to double down")
        self.assertEqual(txt[6], "KXTM, TRUMP mentions: x1.5. Why: its quoting was up on 7 of "
                                 "the 7 days (+$280, net +$280) and on 14 of 14 earning days "
                                 "over the 14 (+$630, net +$630). Its fills and held positions "
                                 "came to -$70 over the 7 days and -$70 over 14, against "
                                 "rewards +$350 and +$700: light enough that x1.5 adds about "
                                 "+$7 a day earning at either pace (the 10/11 size study: "
                                 "rewards +23%, fill losses +44%).")
        self.assertEqual(txt[7], "TRUMP mentions +$280 over 7 days (14 days +$630). Why: "
                                 "their rewards cover their fills.")

    def test_context_and_basis(self):
        adv = pf.imm_advice(_dash(), "2026-10-19")
        self.assertTrue(adv["context"][-2].startswith("Week over week: -$126 vs +$2,450"))
        # a DOUBLE DOWN names the size tests still running...
        self.assertEqual(adv["context"][-1],
                         "Before doubling down: the base-size split test runs half the series "
                         "at x1.5 from 10/26 to 11/08 and will measure x1.5 book-wide; the side "
                         "leans and the long-shot cut report on 11/05.")
        # ... each through its last day
        ctx = pf.imm_advice(_dash(), "2026-11-06")["context"]
        self.assertIn("Before doubling down: the base-size split test runs half the series "
                      "at x1.5 from 10/26 to 11/08 and will measure x1.5 book-wide.", ctx)
        ctx = pf.imm_advice(_dash(), "2026-11-09")["context"]
        self.assertFalse([t for t in ctx if t.startswith("Before doubling down")])
        self.assertIn("7 full ET days 10/12-10/18 and the 14 from 10/05", adv["basis"])
        self.assertNotIn("partial", adv["basis"])
        # yesterday's rewards well under the week's: say where they fell
        d = _dash()
        d["days"]["2026-10-18"]["m"]["KXTM-1-A"] = _drow(rew=0.0)
        ctx = pf.imm_advice(d, "2026-10-19")["context"]
        self.assertTrue(ctx[0].startswith("Rewards +$82 were "), ctx)
        self.assertIn("TRUMP mentions -$", ctx[0])

    def test_renders_as_text_and_html(self):
        adv = pf.imm_advice(_dash(), "2026-10-19")
        lines = pf.advice_text(adv)
        "\n".join(lines).encode("ascii")                  # the task console is cp1252
        self.assertTrue(lines[0].startswith("What to do -- Sun 10/18 (the IMM bot's book"))
        self.assertEqual(lines[2], "  What moved it:")
        self.assertTrue(any(ln.startswith("    1. PAUSE KXBIG (Sports & awards). Why:")
                            for ln in lines))
        html = pf.advice_html(adv)
        self.assertIn(">What to do -- Sun 10/18</div>", html)
        self.assertIn(f'<b style="color:{pf.C_NEG}">PAUSE</b> KXBIG', html)
        self.assertIn(f'<b style="color:{pf.C_POS}">KEEP</b>', html)
        self.assertIn("Sports &amp; awards", html)

    def test_a_quiet_week_says_no_changes(self):
        adv = pf.imm_advice(_dash(bad_week=False), "2026-10-19")
        verbs = [v for v, _ in adv["recs"]]
        # nothing to cut, two lines to double down
        self.assertEqual(verbs, ["NO CUTS", "DOUBLE DOWN", "DOUBLE DOWN", "KEEP"])
        self.assertNotIn("PAUSE", verbs)
        # fills that would grow faster than the rewards: no double down,
        # and the block says the bar was looked at
        d = _dash(bad_week=False)
        for k, v in d["days"].items():
            if k >= "2026-10-12":
                v["m"] = {"KXTM-1-A": _drow(rew=50.0, pnl=-30.0), "KXAI-1-A": _drow(rew=20.0,
                                                                                   pnl=-15.0)}
        adv2 = pf.imm_advice(d, "2026-10-19")
        self.assertEqual([v for v, _ in adv2["recs"]][:1], ["NO CHANGES"])
        self.assertNotIn("DOUBLE DOWN", [v for v, _ in adv2["recs"]])
        self.assertIn("Double down: no line clears the bar today. Size pays only where fills "
                      "stay light next to the rewards (fill losses grow about 0.90 per unit of "
                      "size, rewards 0.51).", adv2["context"])
        # +$60, the lowest of 14 days but a gain: below the median, not an alarm
        self.assertIn("Below the median: 0 of the last 14 days were worse (median +$205)",
                      adv["headline"])
        # every day alike, yesterday included: a normal day
        d = _dash(bad_week=False)
        for k in d["days"]:
            d["days"][k]["m"] = {t: _drow(rew=50.0) for t in d["markets"]}
        self.assertIn("A strong day: none of the last 14 days were better",
                      pf.imm_advice(d, "2026-10-19")["headline"])

    def test_a_dashboard_built_before_midnight_is_flagged(self):
        late = pf.ET.localize(pf.datetime(2026, 10, 18, 23, 40)).timestamp()
        adv = pf.imm_advice(_dash(generated=late), "2026-10-19")
        self.assertIn("last built 10/18 23:40 ET, so yesterday may be partial", adv["basis"])

    def test_too_few_days_raise(self):
        d = _dash()
        d["days"] = {k: v for k, v in d["days"].items() if k >= "2026-10-18"}
        with self.assertRaises(ValueError):
            pf.imm_advice(d, "2026-10-19")

    def test_loads_the_dashboard_data_object(self):
        import json
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "dash.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write("<script>const D = " + json.dumps(_dash()) + ";\n</script>")
        self.assertEqual(sorted(pf.load_imm_dashboard(path)["markets"])[0], "KXAI-1-A")

    def test_the_block_sits_under_the_day_change(self):
        p = BuildEmailTests()._pf()
        adv = pf.imm_advice(_dash(), "2026-10-19")
        _, text, html = pf.build_email(p, [], chart_ok=True, advice=adv)
        self.assertLess(text.index("vs yesterday:"), text.index("What to do -- "))
        self.assertLess(text.index("What to do -- "), text.index("Biggest movers"))
        self.assertLess(html.index(">What to do -- "), html.index("cid:balancechart"))
        _, text, html = pf.build_email(p, [], chart_ok=False, advice={"error": "no file"})
        self.assertIn("What to do: unavailable (no file)", text)
        self.assertIn("What to do: unavailable (no file)", html)
        _, text, html = pf.build_email(p, [], chart_ok=False)
        self.assertNotIn("What to do", text + html)


class AdviceLinesTests(unittest.TestCase):
    """Below the family (Jack 2026-10-25: "How about mlb, red rocks, etc?
    Also give suggestions on where to double down. Also explicitly callout
    performance of any new families/series/events that were added")."""

    def setUp(self):
        from unittest import mock
        p = mock.patch.object(pf, "load_event_titles", return_value={})
        p.start()
        self.addCleanup(p.stop)

    def test_lines_are_leagues_groups_or_series(self):
        fam = dict.fromkeys(("KXMLBALCSMVP", "KXMLBWSMVP", "KXNFLLADDERREC", "KXNFLPASSYDSH2H",
                             "KXVENUEPERFORM", "KXLOLAWARD"), "Sports & awards")
        fam.update(dict.fromkeys(("KXHIGHAA", "KXHIGHBB", "KXHIGHCC", "KXLOWTAA", "KXLOWTBB"),
                                 "Weather & quakes"))
        fam.update({"KXCPI": "Econ & rates", "KXNFLXAPP": "Carbon Arc consumer"})
        grp = {"KXMLBALCSMVP": "Sports & venues", "KXMLBWSMVP": "Sports & venues",
               "KXNFLLADDERREC": "Sports ladders", "KXNFLPASSYDSH2H": "Sports & venues",
               "KXVENUEPERFORM": "Sports & venues", "KXLOLAWARD": "KXLOLAWARD",
               "KXCPI": "CPI & inflation", "KXNFLXAPP": "*APP app charts"}
        title = {f"KXHIGH{c}": f"Highest temperature in {c.title()} on Oct 19, 2026?"
                 for c in ("AA", "BB", "CC")}
        title.update({f"KXLOWT{c}": f"Lowest temperature in {c.title()} on Oct 19, 2026?"
                      for c in ("AA", "BB")})
        out = pf.advice_lines(fam, grp, title)
        sp = "Sports & awards"
        self.assertEqual([out[s] for s in ("KXMLBALCSMVP", "KXMLBWSMVP", "KXNFLPASSYDSH2H",
                                           "KXLOLAWARD", "KXNFLLADDERREC", "KXVENUEPERFORM")],
                         [(sp, "MLB"), (sp, "MLB"), (sp, "NFL"), (sp, "LoL"),
                          (sp, "Sports ladders"), (sp, "Sports & venues")])
        # a league is a Sports & awards one: Netflix app downloads are Carbon Arc's
        self.assertEqual(out["KXNFLXAPP"], ("Carbon Arc consumer", "*APP app charts"))
        self.assertEqual(out["KXCPI"], ("Econ & rates", "CPI & inflation"))
        # three single series whose titles open alike make one line; two do not
        self.assertEqual({out[f"KXHIGH{c}"] for c in ("AA", "BB", "CC")},
                         {("Weather & quakes", "Highest temperature in ...")})
        self.assertEqual(out["KXLOWTAA"], ("Weather & quakes", "KXLOWTAA"))

    def test_common_title(self):
        ct = pf._common_title
        self.assertEqual(ct(["Trump's approval rating on Oct 30, 2026?",
                             "Trump's approval rating on Oct 23, 2026?"]), "Trump's approval rating")
        self.assertEqual(ct(["Trump Truth Social posts this week? (10/18-10/24)",
                             "Trump Truth Social posts this week? (10/11-10/17)"]),
                         "Trump Truth Social posts this week?")
        self.assertEqual(ct(["What will Trump say during his rally in Waco, Texas?",
                             "What will Trump say during his roundtable?"]), "What will Trump say")
        self.assertEqual(ct(["Wicker - Rotten Tomatoes score",
                             "The Mongoose - Rotten Tomatoes score"]), "")
        self.assertEqual(ct(["Will it rain in Ontario?", "Will it snow in Ontario?"]), "")
        self.assertEqual(ct(["ALCS MVP Winner", ""]), "ALCS MVP Winner")
        self.assertEqual(ct([]), "")

    def test_double_down_needs_light_fills_at_both_paces(self):
        dd = [t for v, t in pf.imm_advice(_dash(), "2026-10-19")["recs"] if v == "DOUBLE DOWN"]
        self.assertEqual(len(dd), 1)
        self.assertTrue(dd[0].startswith("KXTM, TRUMP mentions: x1.5."))
        # fills this week heavy enough that x1.5 grows them faster than the
        # rewards: no, though the line is up every day and the month passes
        d = _dash()
        for k in ("2026-10-16", "2026-10-17", "2026-10-18"):
            d["days"][k]["m"]["KXTM-1-A"] = _drow(rew=50.0, pnl=-45.0)
        self.assertNotIn("DOUBLE DOWN", [v for v, _ in pf.imm_advice(d, "2026-10-19")["recs"]])
        # rewards faded this week: last month's pace is no reason
        d = _dash()
        for k, v in d["days"].items():
            if "2026-10-12" <= k <= "2026-10-18":
                v["m"]["KXTM-1-A"] = _drow(rew=8.0)
        self.assertNotIn("DOUBLE DOWN", [v for v, _ in pf.imm_advice(d, "2026-10-19")["recs"]])
        # not quoted now and not earning yesterday: no
        d = _dash()
        d["markets"]["KXTM-1-A"]["sel"] = False
        d["days"]["2026-10-18"]["m"]["KXTM-1-A"] = _drow()
        self.assertNotIn("DOUBLE DOWN", [v for v, _ in pf.imm_advice(d, "2026-10-19")["recs"]])

    def test_new_this_week(self):
        adv = pf.imm_advice(_lines_dash(), "2026-10-19", titles=LINE_TITLES)
        self.assertEqual(adv["new_head"], "4 series first seen Mon 10/12-Sun 10/18 (1 new line): "
                                          "+$35 so far (rewards +$40, fills -$5, held $0).")
        self.assertEqual(adv["new"], [
            "Highest temperature in ... (3 series), Weather & quakes, from Fri 10/16: +$36 so "
            "far -- rewards +$36, fills $0: earning, the rewards cover the fills; yesterday +$12.",
            "the event What will Trump say at the rally? (KXTM-9), TRUMP mentions / KXTM, from "
            "Fri 10/16: +$90 so far -- rewards +$90, fills $0: earning, the rewards cover the "
            "fills.",
            "KXMLBSERIESHR, Sports & awards / MLB, from Sat 10/17: -$1 so far -- rewards +$4, "
            "fills -$5: the fills outrun the rewards."])
        # past the cap: the rest in one line
        from unittest import mock
        with mock.patch.object(pf, "ADVICE_MAX_NEW", 2):
            new = pf.imm_advice(_lines_dash(), "2026-10-19", titles=LINE_TITLES)["new"]
        self.assertEqual(new[2], "1 more, together -$1 (rewards +$4, fills -$5: the fills "
                                 "outrun the rewards).")
        # a series listing events week after week: its new one is routine
        d = _lines_dash()
        for k in range(3):
            d["markets"][f"KXTM-{k + 5}-A"] = {"fam": "TRUMP mentions", "ser": "KXTM",
                                               "ev": f"KXTM-{k + 5}", "sel": False}
            d["days"][f"2026-10-0{k + 5}"]["m"][f"KXTM-{k + 5}-A"] = _drow(rew=1.0)
        new = pf.imm_advice(d, "2026-10-19", titles=LINE_TITLES)["new"]
        self.assertFalse([t for t in new if "KXTM-9" in t])
        # nothing new: no section
        adv = pf.imm_advice(_dash(), "2026-10-19")
        self.assertEqual((adv["new"], adv["new_head"]), ([], ""))
        self.assertNotIn("New this week", "\n".join(pf.advice_text(adv)))

    def test_every_line_has_a_call_and_its_why(self):
        adv = pf.imm_advice(_lines_dash(), "2026-10-19", titles=LINE_TITLES)
        fams = {f["fam"]: f for f in adv["lines"]}
        rows = {r["name"]: r for f in adv["lines"] for r in f["rows"]}
        # MLB: down on the week, but the loss was the ALCS MVP, not quoted now
        mlb = rows["MLB (3 series)"]
        self.assertEqual((mlb["call"], round(mlb["y"]), round(mlb["w"]), round(mlb["l"])),
                         ("WATCH", -7, -29, 48))
        self.assertEqual(mlb["why"], "ALCS MVP Winner (not quoted now) -$60: fills -$80 against "
                                     "rewards +$20; the markets still quoted +$31 (held "
                                     "positions -$10, quoting +$41); still +$48 over 14 days")
        # Red Rocks: its group's line, named by its biggest event
        rr = rows["Sports & venues (KXVENUEPERFORM)"]
        self.assertEqual((rr["call"], rr["why"]),
                         ("KEEP", "rewards +$42 against fills -$14 over 14 days; biggest: Who "
                                  "Will Perform at Red Rocks in 2027? +$14: fills -$7 against "
                                  "rewards +$21"))
        self.assertEqual((rows["Sports ladders (KXNFLLADDERREC)"]["call"],
                          rows["Sports ladders (KXNFLLADDERREC)"]["why"]),
                         ("IDLE", "nothing quoted now, last earned Mon 10/12; fills $0 against "
                                  "rewards +$1"))
        self.assertEqual(rows["KXFADE"]["call"], "WATCH")
        self.assertTrue(rows["KXFADE"]["why"].startswith(
            "rewards faded to +$1/day over the 7 days from +$10/day over 14; "))
        # the recommendations' calls carry over
        self.assertEqual(rows["KXTM -- What will Trump say at the rally?"]["call"], "DOUBLE DOWN")
        self.assertEqual(rows["KXBIG"]["call"], "PAUSE")
        self.assertEqual(rows["Highest temperature in ... (3 series)"]["call"], "NEW")
        # a family's lines add up to it; the small ones in one row
        sports = fams["Sports & awards"]
        self.assertEqual((round(sports["y"]), round(sports["w"]), round(sports["l"])),
                         (-30, -189, 972))
        self.assertEqual(fams["Other prints"]["rest"][0], 1)
        self.assertEqual([f["fam"] for f in adv["lines"]], sorted(fams))

    def test_every_line_renders_last_in_the_email(self):
        adv = pf.imm_advice(_lines_dash(), "2026-10-19", titles=LINE_TITLES)
        txt = pf.advice_lines_text(adv)
        "\n".join(txt).encode("ascii")                    # the task console is cp1252
        self.assertEqual(txt[0], "Every line, yesterday / 7 days / 14 days (the IMM book; "
                                 "What to do's calls):")
        self.assertIn("  Sports & awards: -$30 / -$189 / +$972", txt)
        self.assertIn("    - MLB (3 series): -$7 / -$29 / +$48. WATCH: ALCS MVP Winner (not "
                      "quoted now) -$60: fills -$80 against rewards +$20; the markets still "
                      "quoted +$31 (held positions -$10, quoting +$41); still +$48 over 14 "
                      "days.", txt)
        self.assertIn("    - 1 smaller line: $0 / +$1 / +$3", txt)
        html = pf.advice_lines_html(adv)
        self.assertIn(">Every line</div>", html)
        self.assertIn(f'<b style="color:{pf.C_POS}">DOUBLE DOWN</b>', html)
        self.assertIn("Sports &amp; venues (KXVENUEPERFORM)", html)
        self.assertIn(">14 days</th>", html)
        self.assertEqual(pf.advice_lines_html({"error": "x"}), "")
        self.assertEqual(pf.advice_lines_text(None), [])
        block = pf.advice_html(adv)
        self.assertIn(">New this week</div>", block)
        self.assertIn("Every line (MLB, Red Rocks, ...): at the end of this email.", block)
        # the email ends with it, after the movers
        p = BuildEmailTests()._pf()
        _, text, html = pf.build_email(p, [], chart_ok=True, advice=adv)
        self.assertIn("  New this week: 4 series first seen", text)
        self.assertGreater(text.index("Every line, yesterday"), text.index("Biggest movers"))
        self.assertGreater(html.index(">Every line</div>"), html.index("Biggest movers"))
        self.assertTrue(text.rstrip().endswith("+$12 / +$36 / +$36. NEW: from Fri 10/16: rewards "
                                               "+$36, fills $0: earning, the rewards cover the "
                                               "fills."), text[-300:])


class AdviceResizeTests(unittest.TestCase):
    """Jack 2026-10-29: "i had already 1.5x'ed these. is the daily email
    saying i should double down again?" -- a line just sized up is not
    doubled again on numbers from the old size."""

    def setUp(self):
        from unittest import mock
        p = mock.patch.object(pf, "load_event_titles", return_value={})
        p.start()
        self.addCleanup(p.stop)

    def test_the_history_keeps_the_day_a_size_went_up(self):
        seed = pf.size_history({"KXRT": [3.0, 1.0], "KXAPRPOTUS": [4.0, 1.0],
                                "KXA": [1.5, 1.5]}, {}, "2026-10-30")
        # the 10/25-26 size-ups from before the file, while the size reads the same
        self.assertEqual(seed["KXRT"], {"x": 3.0, "up": "2026-10-26", "was": 2.0})
        self.assertEqual(seed["KXAPRPOTUS"], {"x": 4.0})          # moved since: no seed
        self.assertEqual(seed["KXA"], {"x": 1.0})                 # the size test's part is out
        h = pf.size_history({"KXRT": [3.0, 1.0], "KXA": [3.0, 1.5]}, seed, "2026-11-02")
        self.assertEqual(h["KXRT"], seed["KXRT"])                 # the same size: kept
        self.assertEqual(h["KXA"], {"x": 2.0, "up": "2026-11-02", "was": 1.0})
        self.assertEqual(h["KXAPRPOTUS"], {"x": 4.0})             # not read today: kept
        # the size test's end is no resize; a size cut ends the size-up
        self.assertEqual(pf.size_history({"KXA": [2.0, 1.0]}, h, "2026-11-09")["KXA"], h["KXA"])
        self.assertEqual(pf.size_history({"KXA": [1.0, 1.0]}, h, "2026-11-04")["KXA"],
                         {"x": 1.0})
        # the file round-trips; a missing one reads empty
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "series_sizes.json")
        pf.write_size_history(h, path)
        self.assertEqual(pf.load_size_history(path), h)
        self.assertEqual(pf.load_size_history(path + ".missing"), {})

    def test_no_double_down_on_a_line_just_sized_up(self):
        d = _dash(bad_week=False)                 # KXTM and KXAI both clear the bar
        d["sizes"] = {"KXTM": [3.0, 1.0], "KXAI": [1.0, 1.0]}
        hist = {"KXTM": {"x": 3.0, "up": "2026-10-12", "was": 2.0}, "KXAI": {"x": 1.0}}
        adv = pf.imm_advice(d, "2026-10-19", sizes=hist)
        dd = [t for v, t in adv["recs"] if v == "DOUBLE DOWN"]
        self.assertEqual(len(dd), 1)
        # a DOUBLE DOWN names the size now and after
        self.assertTrue(dd[0].startswith("KXAI, AI & tech: x1.5 (x1 -> x1.5). Why: "), dd[0])
        self.assertIn("Already sized up, so no DOUBLE DOWN yet: KXTM x2 -> x3 on Mon 10/12 "
                      "(judged again from Mon 10/26). A size-up runs 14 days at its new size "
                      "before it is judged again.", adv["context"])
        rows = {r["name"]: r for f in adv["lines"] for r in f["rows"]}
        self.assertEqual(rows["KXTM"]["call"], "KEEP")
        self.assertTrue(rows["KXTM"]["why"].endswith("; sized up x2 -> x3 on Mon 10/12"))
        # 14 days at the new size: judged again, from x3
        hist["KXTM"]["up"] = "2026-10-05"
        dd = [t for v, t in pf.imm_advice(d, "2026-10-19", sizes=hist)["recs"]
              if v == "DOUBLE DOWN"]
        self.assertTrue(any(t.startswith("KXTM, TRUMP mentions: x1.5 (x3 -> x4.5). Why: ")
                            for t in dd), dd)

    def test_no_double_down_in_the_size_tests_half(self):
        d = _dash(bad_week=False)
        d["sizes"] = {"KXTM": [1.5, 1.5], "KXAI": [3.0, 1.5]}
        adv = pf.imm_advice(d, "2026-10-19")      # no history: the dashboard's sizes alone
        self.assertNotIn("DOUBLE DOWN", [v for v, _ in adv["recs"]])
        held = [c for c in adv["context"] if c.startswith("Already sized up")]
        self.assertEqual(held, ["Already sized up, so no DOUBLE DOWN yet: KXTM (in the size "
                                "test's x1.5 half); KXAI (in the size test's x1.5 half)."])
        # the lines cleared the bar, so the block does not say none did
        self.assertFalse([c for c in adv["context"] if c.startswith("Double down: no line")])


def _size_ev(**over):
    """A review's evidence the DOUBLE DOWN gate reads: TRUMP mentions
    proposed, AI & tech waiting, one dated test on KXZZZ."""
    until = pf.ET.localize(datetime(2026, 11, 1)).timestamp()
    q = {"p10": 11.4, "p50": 34.2, "p90": 53.5}
    ev = {"allocation": {
              "families": [{"family": "TRUMP mentions", "add": q}, {"family": "AI & tech", "add": q},
                           {"family": "Esports", "add": {"p10": -20.0, "p50": 9.0, "p90": 30.0}},
                           {"family": "Gas & diesel", "add": {"p10": 0.0, "p50": 0.4, "p90": 1.0}},
                           {"family": "Crypto", "add": q}, {"family": "NFL", "add": None}],
              "proposals": [dict(q, family="TRUMP mentions", kind="add")],
              "waits": [{"family": "AI & tech", "kind": "add",
                         "live": {"low": True, "rest3": 3335.0, "rest30": 70325.0}},
                        {"family": "TRUMP mentions", "kind": "cut", "recent": [{"key": "x"}]},
                        {"family": "Crypto", "kind": "add", "live": None, "recent": [{"key": "x"}]}],
              "holdouts": [], "rules": {"recent_days": 7, "live_days": 3},
              "track": {"adds": {"n": 27, "marginal_per_1k": -0.12, "average_per_1k": 1.13,
                                 "by_family": [{"family": "TRUMP mentions", "n": 3}]}}},
          "tests": {"tests": [
              {"label": "Nights pilot", "status": "live", "until": until, "series": ["KXZZZ"]},
              {"label": "CPI pilot", "status": "live", "until": None, "series": ["KXTM"]},
              {"label": "Toxic-fill pause A/B", "status": "RUNNING", "until": until,
               "book_wide": True},
              {"label": "Old test", "status": "10C WINS", "until": until, "series": ["KXTM"]},
              {"label": "Over", "status": "RUNNING", "until": until - 40 * 86400,
               "series": ["KXTM"]}]}}
    ev.update(over)
    return ev


class SizeGateTests(unittest.TestCase):
    """Jack 2026-12-28 ("Build all"): "only show a size call if the review's
    measured size results support it, no test is running on that line, and it
    clears a minimum dollar gain. Show the record of past calls beside it"."""
    NOW = pf.ET.localize(datetime(2026, 10, 19, 7, 5))

    def setUp(self):
        from unittest import mock
        p = mock.patch.object(pf, "load_event_titles", return_value={})
        p.start()
        self.addCleanup(p.stop)

    def ev(self, trials=None, **over):
        return pf.size_evidence("2026-10-18", _size_ev(**over), self.NOW, trials or {})

    def advice(self, size_ev, calls=None):
        return pf.imm_advice(_dash(bad_week=False), "2026-10-19", size_ev=size_ev, dd_calls=calls)

    @staticmethod
    def dd(adv):
        return [t for v, t in adv["recs"] if v == "DOUBLE DOWN"]

    @staticmethod
    def held(adv):
        return [c for c in adv["context"] if c.startswith("Held back, no size call: ")]

    def test_only_a_backed_line_is_called(self):
        self.assertEqual(len(self.dd(self.advice(None))), 2)       # no gate: KXTM and KXAI
        adv = self.advice(self.ev())
        dd, = self.dd(adv)
        self.assertTrue(dd.startswith("KXTM, TRUMP mentions: x1.5"), dd)
        self.assertTrue(dd.endswith("The review backs it for the family: x1.5 on all of TRUMP "
                                    "mentions is worth +$34 a day (+$11 to +$54), from 3 past "
                                    "size-ups of its own and the other families: the family's "
                                    "result, not this line's own."), dd)
        self.assertEqual(self.held(adv), [
            "Held back, no size call: KXAI: the review holds AI & tech: $3,335 resting a day now "
            "against $70,325 over its 30 days; its +$4.59 a day is under the $5 minimum."])
        self.assertIn("Measured over 27 past size-ups, all families: each extra $1,000 resting "
                      "moved net -0.12 a day, against +1.13 for the $1,000s already there (before "
                      "and after, no control).", adv["context"])

    def test_a_running_test_or_a_small_gain_holds_a_line(self):
        from unittest import mock
        e = self.ev(trials={"KXTM": {"since": "2026-10-15T12:00:00Z", "state": "on"}})
        self.assertEqual(e["tests"], {"KXZZZ": "Nights pilot, to 10/31",
                                      "KXTM": "its QUOTE trial, to 10/28"})
        adv = self.advice(e)
        self.assertEqual(self.dd(adv), [])
        self.assertIn("KXTM: in a test, its QUOTE trial, to 10/28", self.held(adv)[0])
        self.assertFalse([c for c in adv["context"] if c.startswith("Double down: no line")])
        ev = _size_ev()
        ev["tests"]["tests"][0]["series"] = ["KXTM"]
        adv = self.advice(pf.size_evidence("2026-10-18", ev, self.NOW, {}))
        self.assertIn("KXTM: in a test, Nights pilot, to 10/31", self.held(adv)[0])
        with mock.patch.object(pf, "ADVICE_DD_MIN_USD", 8.0):      # KXTM's gain is +$7
            self.assertIn("KXTM: its +$7.08 a day is under the $8 minimum",
                          self.held(self.advice(self.ev()))[0])

    def test_why_a_family_has_no_size_call(self):
        f = {k: v[0] for k, v in self.ev()["families"].items()}
        self.assertIsNone(f["TRUMP mentions"])                     # a cut waiting is no add waiting
        self.assertEqual(f["Esports"], "a step on Esports measures +$9 a day (-$20 to +$30), so it "
                                       "could lose")
        self.assertIn("under the review's bar", f["Gas & diesel"])
        self.assertIn("changed in the last 7 days", f["Crypto"])
        self.assertIn("too little history", f["NFL"])

    def test_no_evidence_no_call_and_the_email_says_why(self):
        ev = _size_ev()
        del ev["tests"]["tests"][0]["series"]                      # evidence from before the field
        for e, why in ((pf.size_evidence(None, None, self.NOW, {}), "no daily review evidence"),
                       (self.ev(allocation={"error": "boom"}), "has no size results (boom)"),
                       (self.ev(tests={"error": "boom"}), "does not list its running tests (boom)"),
                       (self.ev(tests={"tests": [], "pull_error": "x"}), "running tests (x)"),
                       (self.ev(tests={"tests": [], "night_error": "y"}), "running tests (y)"),
                       (self.ev(tests={"tests": [], "far_error": "z"}), "running tests (z)"),
                       (pf.size_evidence("2026-10-18", _size_ev(), self.NOW, None),
                        "the QUOTE trials file will not read"),
                       (pf.size_evidence("2026-10-18", ev, self.NOW, {}),
                        "does not say which series Nights pilot covers")):
            self.assertIn(why, e["error"])
            adv = self.advice(e)
            self.assertEqual(self.dd(adv), [])
            line, = [c for c in adv["context"] if c.startswith("No size calls today: ")]
            self.assertIn(why, line)
            self.assertIn("KXTM", line)

    def test_the_evidence_is_the_newest_and_at_most_two_days_old(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)

        def put(day, txt):
            os.makedirs(os.path.join(d, "daily_review", day))
            with open(os.path.join(d, "daily_review", day, "evidence.json"), "w") as f:
                f.write(txt)
        self.assertEqual(pf.review_evidence("2026-10-19", d), (None, None))
        put("2026-10-16", '{"n": 16}')
        self.assertEqual(pf.review_evidence("2026-10-19", d), (None, None))
        put("2026-10-17", '{"n": 17}')
        put("2026-10-19", '{"n": 19}')                             # today: not a finished day
        self.assertEqual(pf.review_evidence("2026-10-19", d), ("2026-10-17", {"n": 17}))
        put("2026-10-18", '{"n": ')                                # half written
        self.assertEqual(pf.review_evidence("2026-10-19", d), ("2026-10-17", {"n": 17}))
        self.assertIn("error", pf.load_size_evidence("2026-10-19", self.NOW, d))

    def test_past_calls_are_scored_once_and_kept(self):
        calls = [{"family": "TRUMP mentions", "line": "KXTM", "first": "2026-10-12",
                  "last": "2026-10-13", "n": 2},
                 {"family": "Gone", "line": "KXGONE", "first": "2026-08-01", "last": "2026-08-01",
                  "n": 1, "series": ["KXGONE"], "before": 9.0, "since": 1.0, "days": 14}]
        adv = self.advice(self.ev(), calls)
        got = adv["dd_calls"]
        self.assertEqual(got[0], {"family": "TRUMP mentions", "line": "KXTM", "first": "2026-10-12",
                                  "last": "2026-10-19", "n": 3, "series": ["KXTM"],
                                  "before": 50.0, "since": 40.0, "days": 7})
        self.assertEqual(got[1], calls[1])                         # its days have left the dashboard
        self.assertEqual(calls[0]["n"], 2)                         # the input is not changed
        self.assertEqual(self.advice(self.ev(), got)["dd_calls"], got)   # the same morning again
        self.assertEqual(adv["dd_record"]["rows"], [
            {"line": "KXTM", "before": 50.0, "since": 40.0, "days": 7, "sized": "",
             "called": "10/12 to 10/19"}])
        text = "\n".join(pf.advice_text(adv))
        self.assertIn("Past size calls (net a day, 7 days before -> since): 0 of the 1 line called "
                      "earned more a day after the call", text)
        self.assertIn("    - KXTM, called 10/12 to 10/19: +$50 -> +$40 (7 days)", text)
        text.encode("ascii")
        self.assertIn("<td>KXTM</td><td>10/12 to 10/19</td>", pf.advice_html(adv))
        # a new line: its first morning, no score yet, so no row
        new = self.advice(self.ev(), [])
        self.assertEqual((new["dd_calls"][0]["first"], new["dd_calls"][0].get("since")),
                         ("2026-10-19", None))
        self.assertIsNone(new["dd_record"])

    def test_a_score_stops_at_14_days_and_a_later_call_is_a_new_entry(self):
        days = [f"2026-10-{d:02d}" for d in range(1, 31)]
        ser_day = {"KXA": {d: dict(pf._zero(), rew=float(d[-2:])) for d in days}}
        key = ("Fam", "KXA")
        c = [{"family": "Fam", "line": "KXA", "first": "2026-10-08", "last": "2026-10-08", "n": 1}]
        got = pf.score_dd_calls(c, {}, ser_day, days, {key: {"KXA"}}, "2026-10-31")
        self.assertEqual((got[0]["before"], got[0]["since"], got[0]["days"]), (4.0, 14.5, 14))
        # the first days gone from the dashboard: the figures stay
        late = pf.score_dd_calls(got, {key: {"KXA"}}, ser_day, days[10:], {key: {"KXA"}},
                                 "2026-10-31")
        self.assertEqual(late[0], got[0])
        self.assertEqual((len(late), late[1]["first"]), (2, "2026-10-31"))

    def test_the_file_round_trips_and_a_bad_one_raises(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "double_down_calls.json")
        seed = pf.load_dd_calls(path)
        self.assertEqual(len(seed), len(pf.ADVICE_DD_SEED))
        self.assertEqual(sum(c["n"] for c in seed), 32)            # the archived digests' calls
        pf.write_dd_calls(seed, path)
        self.assertEqual(pf.load_dd_calls(path), seed)
        with open(path, "w") as f:
            f.write("{")
        self.assertRaises(ValueError, pf.load_dd_calls, path)


class FitTests(unittest.TestCase):
    """Jack 2026-12-28 ("Build all"): "get it under Gmail's cutoff ... use the
    review's size limit and attach the long tables"."""

    def setUp(self):
        from unittest import mock
        self.mock = mock
        p = mock.patch.object(pf, "log")
        p.start()
        self.addCleanup(p.stop)
        self.rows = [_row(e, value_d=v, value_now=5.0) for e, v in (
            ("KXBTCD-26SEP30", 40.0), ("KXHIGHNY-26SEP22", 30.0), ("KXCPIYOY-26NOV", -20.0),
            ("KXRT-YOUC", 5.0))]
        self.imm = {"text": "IMM", "html": "<table>" + "<tr><td>day</td></tr>" * 7
                    + pf.OLDER_DAYS[0] + "<tr><td>old day</td></tr>" * 23 + pf.OLDER_DAYS[1]
                    + "</table>"}
        self.advice = {"title": "What to do", "basis": "b", "headline": "h", "drivers": [],
                       "recs": [("KEEP", "x")], "context": [], "lines": [
                           {"fam": "FAM ONE", "y": 1.0, "w": 2.0, "l": 3.0, "rest": None,
                            "rows": [{"name": f"LINE {i}", "y": 1.0, "w": 2.0, "l": 3.0,
                                      "call": "KEEP", "why": "it pays " * 9} for i in range(30)]}]}

    def fit(self, budget):
        p = {"today": "2026-09-22", "rows": self.rows, "first_run": False,
             "prior": {"equity_kalshi": 23000.0}, "equity_kalshi": 22500.0, "cash": 10000.0,
             "kalshi_positions_value": 12500.0, "equity": 22900.0, "positions_value": 12900.0}
        return pf.fit_email(p, [], True, self.imm, budget=budget, advice=self.advice)

    def test_the_budget_is_the_reviews(self):
        import send_imm_review
        self.assertEqual(pf.EMAIL_BUDGET, send_imm_review.EMAIL_BUDGET)

    def test_a_page_that_fits_is_whole_with_nothing_attached(self):
        _s, _t, page, full = self.fit(10 ** 6)
        self.assertIsNone(full)
        self.assertIn("LINE 29", page)
        self.assertIn("at the end of this email.", page)
        self.assertNotIn("Shortened", page)

    def test_folds_go_in_order_and_stop_when_it_fits(self):
        whole = self.fit(10 ** 6)[2]
        size = pf.page_bytes(whole)
        _s, text, page, full = self.fit(size - 1)
        self.assertEqual(full, whole)                      # the attached page is the whole one
        self.assertLessEqual(pf.page_bytes(page), size - 1)
        self.assertIn("Shortened to stay under Gmail's size clip: Every line, down to each "
                      "family's totals. The attached full digest has everything.", page)
        self.assertNotIn("LINE 0", page)
        self.assertIn("FAM ONE", page)
        self.assertIn("the lines in the attached full digest.", page)
        self.assertIn("old day", page)                     # the next fold was not needed
        self.assertIn("KXBTCD-26SEP30", page)
        self.assertIn("LINE 29", text)                     # the text part is always whole
        # nothing fits: every fold that saves bytes, and the red line
        page = self.fit(10)[2]
        for gone in ("LINE 0", "FAM ONE", "old day", "KXBTCD-26SEP30"):
            self.assertNotIn(gone, page)
        self.assertIn("+23 earlier days, in the attached full digest", page)
        self.assertIn("Still over the size budget", page)
        self.assertNotIn("past the top 10 families", page)          # it had only a few families
        self.assertIn("ALL FAMILIES", page)
        self.assertIn("What to do", page)

    def test_the_switch_and_a_failing_fold_send_the_page_anyway(self):
        with self.mock.patch.object(pf, "FIT_ENABLED", False):
            self.assertEqual(self.fit(10)[3], None)
            self.assertIn("LINE 29", self.fit(10)[2])
        with self.mock.patch.object(pf, "cut_older_days", side_effect=ValueError("x")):
            _s, _t, page, full = self.fit(10)
        self.assertNotIn("LINE 0", page)                   # the fold before it held
        self.assertIn("old day", page)
        self.assertIn("LINE 0", full)

    def test_the_full_digest_is_attached_with_its_chart_inside(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        png = os.path.join(d, "c.png")
        with open(png, "wb") as f:
            f.write(b"\x89PNG\r\n")
        full = self.fit(10)[3]
        name, body = pf.full_attachment("2026-09-22", full, png)
        self.assertEqual(name, "portfolio-digest-full-2026-09-22.html")
        self.assertIn('src="data:image/png;base64,iVBORw0K"', body)
        self.assertNotIn("cid:", body)
        sent = []

        class Smtp:
            def __init__(self, *a, **k): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def login(self, *a): pass
            def sendmail(self, frm, to, msg): sent.append(msg)
        import email
        env = {"ALERT_EMAIL_FROM": "a@example.com", "ALERT_EMAIL_PASSWORD": "x"}
        with self.mock.patch.dict(os.environ, env), \
                self.mock.patch.object(pf.smtplib, "SMTP_SSL", Smtp):
            self.assertTrue(pf.send_email("s", "t", "<b>h</b>", png, [(name, body)]))
            self.assertTrue(pf.send_email("s", "t", "<b>h</b>", png))
        m, plain = (email.message_from_string(x) for x in sent)
        self.assertEqual((m.get_content_type(), m["Subject"]), ("multipart/mixed", "s"))
        self.assertEqual(m.get_all("From"), ["a@example.com"])
        inner, att = m.get_payload()
        self.assertEqual((inner.get_content_type(), inner["Subject"]), ("multipart/related", None))
        self.assertEqual(att.get_filename(), name)
        self.assertEqual(att.get_payload(decode=True).decode("utf-8"), body)
        self.assertEqual(plain.get_content_type(), "multipart/related")


class PaidTests(unittest.TestCase):
    """Jack 2026-12-28 ("Build all"): "show rewards paid against modelled ... compare them by
    finished program period"."""
    RECENT = {"from": "2026-12-21", "to": "2026-12-27", "days": 7, "paid": 210.0, "est": 200.0, "ratio": 1.05,
              "series": {"KXA": {"paid": 210.0, "est": 180.0}},
              "by_day": {f"2026-12-{d}": {"paid": 30.0, "est": 200.0 / 7} for d in range(21, 28)}}
    HEAD = "Kalshi paid $210 for the program periods that ended Sun 12/20 to Sat 12/26; the model had $200"

    def test_the_bots_calibration_file_is_read_and_a_bad_one_is_empty(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as d, mock.patch.object(pf, "IMM_STATUS_DIR", d), \
                mock.patch.object(pf, "log") as log:
            path = os.path.join(d, "reward_calibration.json")
            for body, want in ((None, {}), ("not json", {}), ("[]", {}), ('{"recent": null}', {}),
                               (json.dumps({"recent": self.RECENT}), self.RECENT)):
                if body is not None:
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(body)
                self.assertEqual(pf.rewards_paid(), want)
            self.assertEqual(log.call_count, 3)            # absent, not json, not a dict

    def test_the_block_sits_before_the_movers_folds_and_can_be_left_out(self):
        p = {"today": "2026-12-28", "rows": [_row("KXRT-A", value_d=1.0, value_now=5.0)], "first_run": False,
             "prior": {"equity_kalshi": 23000.0}, "equity_kalshi": 22500.0, "cash": 10000.0,
             "kalshi_positions_value": 12500.0, "equity": 22900.0, "positions_value": 12900.0}
        _s, text, page = pf.build_email(p, [], True, None, paid=self.RECENT)[:3]
        for body in (text, page):
            self.assertLess(body.index(self.HEAD), body.index("Biggest movers"))
        text[text.index("Rewards paid against"):text.index("Biggest movers")].encode("ascii")
        self.assertIn("Sat 12/26</td>", page)
        brief = pf.build_email(p, [], True, None, paid=self.RECENT, fold=("paid",))[2]
        self.assertIn(self.HEAD, brief)
        self.assertNotIn("Sat 12/26</td>", brief)
        self.assertIn("paid", dict(pf.FOLDS))
        self.assertIn("Not read:", pf.build_email(p, [], True, None, paid={})[2])
        for body in pf.build_email(p, [], True, None)[1:3]:     # PF_PAID=0
            self.assertNotIn("Rewards paid against modelled", body)


class Next7Tests(unittest.TestCase):
    """Jack 2026-12-28 ("Build all"): "add a 'next 7 days' block. Cover settlements with
    dollars at risk, test read dates and program end dates"."""
    NOW = "2026-12-28T12:05:00+00:00"

    def setUp(self):
        from unittest import mock
        self.mock = mock
        for name, kw in (("log", {}), ("load_event_titles", {"return_value": {"KXRT-A": "A film"}}),
                         ("family_and_group", {"side_effect": lambda ev: ("Fam", "Group " + ev[2:4])}),
                         ("review_evidence", {"side_effect": AssertionError("the caller's evidence is used")})):
            p = mock.patch.object(pf, name, **kw)
            p.start()
            self.addCleanup(p.stop)

    def rec(self, ev, day, strike):
        return pf.imm_next7.market_record({
            "event_ticker": ev, "title": "m", "close_time": f"2026-12-{day}T20:00:00Z",
            "strike_type": "greater", "floor_strike": strike})

    def pf_dict(self):
        return {"open_positions": {"KXRT-A-50": {"pos": 100.0, "cost": 40.0}, "KXRT-A-60": {"pos": -100.0, "cost": 30.0},
                                   "KXZZ-B-1": {"pos": 10.0, "cost": 5.0}},
                "settle_inputs": {"now": pf.imm_next7.parse_ts(self.NOW),
                                  "lasts": {"KXRT-A-50": 0.7, "KXRT-A-60": 0.5, "KXZZ-B-1": 0.5},
                                  "refunds": {"KXRT-A": 90.0},
                                  "when": {"KXRT-A-50": self.rec("KXRT-A", 29, 50), "KXRT-A-60": self.rec("KXRT-A", 29, 60),
                                           "KXZZ-B-1": self.rec("KXZZ-B", 30, 1)}}}

    REVIEW = {"next7": {"programs": {"at": 1798462380.0, "on": "2026-12-27", "listed": 3, "last_end": "2026-12-31",
                                     "days": [{"day": "2026-12-31", "markets": 2, "usd": 7.0, "rolling": 0.0,
                                               "families": [["Elections", 7.0]]}]},
                        "dates": [{"day": "2026-12-30", "kind": "test", "id": "ls", "what": "The longshot trial"}]}}

    def block(self, review=("2026-12-27", REVIEW), **kw):
        return pf.next7_block(dict(self.pf_dict(), **kw), "2026-12-28", review=review)

    def test_the_whole_account_less_kalshis_own_refund(self):
        n7 = self.block()
        s = n7["settle"]
        # 100 YES at 70c and 100 NO at 50c are worth $120, $90 of it returned whatever happens
        self.assertEqual([(d["day"], d["worth"], d["risk"]) for d in s["days"]],
                         [("2026-12-29", 30.0, 30.0), ("2026-12-30", 5.0, 5.0)])
        self.assertEqual(s["days"][0]["rows"][0]["top"], "A film")
        text = "\n".join(pf.imm_next7.text(n7) + [pf.next7_source(n7)])
        self.assertIn("$35 at risk on 3 markets that settle by Sun 1/3, of $35 they are worth now.", text)
        self.assertIn("Thu 12/31: the last program of 2 markets that earned a modelled $7 on Sun 12/27", text)
        self.assertIn("Test ends: The longshot trial (ls)", text)
        self.assertIn("Programs and dates: the Sun 12/27 daily review.", text)

    def test_a_part_that_cannot_be_read_says_so_and_leaves_the_others(self):
        text = "\n".join(pf.imm_next7.text(self.block(settle_inputs=None)))
        self.assertIn("Settlements not read: KeyError", text)
        self.assertIn("The longshot trial", text)
        for review, why in ((("2026-12-27", {}), "the 2026-12-27 review did not collect them"),
                            (("2026-12-27", {"next7": {"error": "boom"}}), "boom"),
                            ((None, {}), "no daily review evidence from the last")):
            text = "\n".join(pf.imm_next7.text(self.block(review=review)))
            self.assertIn("Program ends not read: " + why, text)
            self.assertIn("  not read: " + why, text)
            self.assertIn("$35 at risk", text)

    def test_the_block_sits_before_the_movers_and_folds(self):
        p = dict(self.pf_dict(), today="2026-12-28", rows=[_row("KXRT-A", value_d=1.0, value_now=5.0)], first_run=False,
                 prior={"equity_kalshi": 23000.0}, equity_kalshi=22500.0, cash=10000.0,
                 kalshi_positions_value=12500.0, equity=22900.0, positions_value=12900.0)
        n7 = self.block()
        _s, text, page = pf.build_email(p, [], True, None, next7=n7)[:3]
        for body in (text, page):
            self.assertLess(body.index("The next 7 days"), body.index("Biggest movers"))
        self.assertIn("Group RT: A film</td>", page)
        brief = pf.build_email(p, [], True, None, next7=n7, fold=("next7",))[2]
        self.assertIn("mostly Group RT: A film", brief)
        self.assertNotIn("Group RT: A film</td>", brief)
        self.assertNotIn("The next 7 days", pf.build_email(p, [], True, None)[2])
        self.assertIn("next7", [k for k, _w in pf.FOLDS])
        # the settlements fold is one of the budget's (a day long enough for it to save bytes)
        n7["settle"]["days"][0]["rows"] = [dict(n7["settle"]["days"][0]["rows"][0], risk=200.0)] * 4
        full = pf.fit_email(p, [], True, None, budget=10, next7=n7)
        self.assertIn("mostly Group RT: A film", full[2])
        self.assertIn("Group RT: A film</td>", full[3])


class AdviceMonthTests(unittest.TestCase):
    """Jack 2026-10-25: "Make sure shrink/double down decisions are also
    contemplating 30D of data not just 7"."""

    def setUp(self):
        from unittest import mock
        p = mock.patch.object(pf, "load_event_titles", return_value={})
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def _with(d, t, ser, fam, before, week, yesterday=None):
        """A live market `t` of `ser` / `fam` in _dash() `d`: `before` =
        (rew, pnl) a day 10/05-10/11, `week` = (rew, pnl) a day 10/12-10/18,
        `yesterday` = (rew, pnl) on 10/18 when it differs."""
        d["markets"][t] = {"fam": fam, "ser": ser, "ev": t.rsplit("-", 1)[0], "sel": True}
        for day, v in d["days"].items():
            if day == "2026-10-19":
                continue
            rew, pnl = before if day < "2026-10-12" else week
            if day == "2026-10-18" and yesterday:
                rew, pnl = yesterday
            v["m"][t] = _drow(rew=rew, pnl=pnl)

    @staticmethod
    def _lines(recs, start):
        return [(v, t) for v, t in recs if t.startswith(start)]

    def test_a_paying_month_takes_the_cut_a_step_down(self):
        # +$30/day the week before, -$15/day this week, the rewards steady:
        # PAUSE by the week, SHRINK with the month
        d = _dash(bad_week=False)
        self._with(d, "KXPAY-1-A", "KXPAY", "Econ & rates", (30.0, 0.0), (30.0, -45.0))
        (v, t), = self._lines(pf.imm_advice(d, "2026-10-19")["recs"], "KXPAY (")
        self.assertEqual(v, "SHRINK")
        self.assertTrue(t.endswith("But its 14 days still pay (+$105 over 14, losing on 7 of "
                                   "the 14 days it traded), its rewards at their pace: "
                                   "shrink, not pause."), t)
        # a smaller loss: SHRINK by the week, NO CHANGE with the month
        d = _dash(bad_week=False)
        self._with(d, "KXPAY-1-A", "KXPAY", "Econ & rates", (30.0, 0.0), (30.0, -38.0))
        recs = pf.imm_advice(d, "2026-10-19")["recs"]
        (v, t), = self._lines(recs, "KXPAY (")
        self.assertEqual(v, "NO CHANGE")
        self.assertTrue(t.endswith("a bad week in a paying month, no change yet."), t)
        self.assertNotIn("SHRINK", [v for v, _ in recs])

    def test_a_losing_month_agrees(self):
        d = _dash(bad_week=False)
        self._with(d, "KXLOSE-1-A", "KXLOSE", "Econ & rates", (5.0, -10.0), (5.0, -15.0))
        (v, t), = self._lines(pf.imm_advice(d, "2026-10-19")["recs"], "KXLOSE (")
        self.assertEqual(v, "SHRINK")
        self.assertTrue(t.endswith("The 14 days agree: -$105 over 14, losing on 14 of the 14 "
                                   "days it traded."), t)

    def test_a_family_the_month_talks_down_has_its_series_judged_one_by_one(self):
        # two series losing the week in a family whose month pays; KXM2 did
        # not lose yesterday, the family's week stands in for that
        d = _dash(bad_week=False)
        self._with(d, "KXM1-1-A", "KXM1", "Other mentions", (40.0, 0.0), (40.0, -64.0))
        self._with(d, "KXM2-1-A", "KXM2", "Other mentions", (40.0, 0.0), (40.0, -64.0),
                   yesterday=(40.0, 0.0))
        recs = pf.imm_advice(d, "2026-10-19")["recs"]
        self.assertEqual(self._lines(recs, "the Other mentions family"), [(
            "NO CHANGE", "the Other mentions family. Why: its quoting lost -$272 over the 7 "
                         "days -- fills -$832 against rewards +$560 -- losing on 6 of them; "
                         "yesterday +$16. But its 14 days still pay (+$288 over 14, losing on "
                         "6 of the 14 days it traded), its rewards at their pace: a bad week "
                         "in a paying month, no change yet. Its series are judged one by one "
                         "instead.")])
        (v1, t1), = self._lines(recs, "KXM1 (")
        (v2, t2), = self._lines(recs, "KXM2 (")
        self.assertEqual((v1, v2), ("SHRINK", "SHRINK"))
        self.assertIn("losing on 7 of them and again yesterday (-$24).", t1)
        self.assertIn("losing on 6 of them (yesterday +$40), as its family lost the week.", t2)
        self.assertTrue(t2.endswith("shrink, not pause."), t2)
        # the cuts come first, the family's note with the other NO CHANGE lines
        verbs = [v for v, _ in recs]
        self.assertLess(verbs.index("SHRINK"), verbs.index("NO CHANGE"))

    def test_double_down_needs_most_of_the_month_up(self):
        def dd(d):
            return [t for v, t in pf.imm_advice(d, "2026-10-19")["recs"]
                    if v == "DOUBLE DOWN" and t.startswith("KXTM,")]
        # the week before: small losing days -> up on 7 of 14: no
        d = _dash(bad_week=False)
        for day, v in d["days"].items():
            if day < "2026-10-12":
                v["m"]["KXTM-1-A"] = _drow(rew=2.0, pnl=-3.0)
        self.assertEqual(dd(d), [])
        # the same days a dollar up: 14 of 14
        for day, v in d["days"].items():
            if day < "2026-10-12":
                v["m"]["KXTM-1-A"] = _drow(rew=2.0, pnl=-1.0)
        (t,), = [dd(d)]
        self.assertIn("and on 14 of 14 earning days over the 14 (+$287, net +$287)", t)


class DayByBotTests(unittest.TestCase):
    """Jack 2026-10-22: "in the email, clearly show daily only split between
    IMM vs crypto vs weather vs other" -- and, the same morning, "Did
    incentive rewards not pay out yesterday? Didn't see it in the daily
    digest email" (the payout landed after the 7am read: credits +0.00)."""

    IMM = {"KXRAIN-26OCT22", "KXBTCVSGOLD-26"}

    def test_each_event_goes_to_its_bot(self):
        b = pf.bot_of_event
        self.assertEqual(b("KXRAIN-26OCT22", self.IMM), "IMM")
        self.assertEqual(b("KXBTCVSGOLD-26", self.IMM), "IMM")      # the IMM's book wins
        self.assertEqual(b("KXBTCD-26OCT2217", self.IMM), "Crypto")
        self.assertEqual(b("KXSOLD26-26DEC31", self.IMM), "Crypto")
        self.assertEqual(b("KXHIGHNY-26OCT22", self.IMM), "Weather")
        self.assertEqual(b("KXLOWTCHI-26OCT23", self.IMM), "Weather")
        self.assertEqual(b("KXNBAMENTION-26OCT22LAL", self.IMM), "Other")
        self.assertEqual(b("KXRAIN-26OCT22", None), "Other")

    def test_the_imm_book_is_its_positions_and_its_day_rows(self):
        D = {"markets": {"KXRAIN-26OCT22-NYC": {"ev": "KXRAIN-26OCT22", "pos": 0.0},
                         "KXA-26-X": {"ev": "KXA-26", "pos": -5.0},
                         "KXB-26-Y": {"ev": "KXB-26", "pos": 0.0},
                         "KXOLD-26-Z": {"ev": "KXOLD-26", "pos": 0.0}},
             "days": {"2026-10-20": {"m": {"KXOLD-26-Z": []}},
                      "2026-10-21": {"m": {"KXRAIN-26OCT22-NYC": []}},
                      "2026-10-22": {"m": {"KXC-26-W": []}}}}
        self.assertEqual(pf.imm_book_events(D, "2026-10-22"),
                         {"KXRAIN-26OCT22", "KXA-26", "KXC-26"})
        self.assertIsNone(pf.imm_book_events(None, "2026-10-22"))

    def test_the_imm_book_takes_the_rows_event_names(self):
        """2026-11-08: the bot's event_ticker for KXMEDICAIDWORKHOUSE-26NOV is
        the series, the digest's rows name it after the markets endpoint, so
        30 IMM events (-$1,138) fell to Other. pf["ev_map"] fixes the name."""
        D = {"markets": {"KXMEDICAIDWORKHOUSE-26NOV": {"ev": "KXMEDICAIDWORKHOUSE",
                                                       "pos": -1519.0},
                         "KXPRESRUN-28-JVAN": {"ev": "KXPRESRUN", "pos": -10.0}},
             "days": {"2026-11-08": {"m": {"KXIMPEACH-26-X": []}}}}
        ev_map = {"KXMEDICAIDWORKHOUSE-26NOV": "KXMEDICAIDWORKHOUSE-26NOV",
                  "KXPRESRUN-28-JVAN": "KXPRESRUN-28"}
        got = pf.imm_book_events(D, "2026-11-08", ev_map)
        for ev in ("KXMEDICAIDWORKHOUSE-26NOV", "KXPRESRUN-28",
                   "KXIMPEACH-26"):                   # not in the map: replay's fallback
            self.assertEqual(pf.bot_of_event(ev, got), "IMM", ev)
        self.assertEqual(pf.bot_of_event("KXMEDICAIDWORKHOUSE-26NOV",
                                         pf.imm_book_events(D, "2026-11-08")), "Other")
        p = {"rows": [{"event": "KXMEDICAIDWORKHOUSE-26NOV", "day": -516.46},
                      {"event": "KXMVECROSSCATEGORY-S2026X", "day": -80.30}]}
        by = dict((b, t) for b, t, _ in pf.day_by_bot(p, got, ("reward credits", 0.0),
                                                      None, None))
        self.assertEqual((by["IMM"], by["Other"]), (-516.46, -80.3))

    def test_subaccount_moves_are_kept_per_account(self):
        s = pf.fetch_subaccounts(_FakeSubaccountClient())
        self.assertEqual(s["moves_by"], [(1791509617.0, 1, -300.0), (1791520000.0, 1, 50.0),
                                         (1791530000.0, 1, 40.0), (1791530000.0, 2, -40.0)])

    def _pf(self, ntc=700.0, moves_by=None):
        # rows: the IMM's rain -100, a crypto fleet +20, the high-temp bot
        # -30, a cloud mention bot +5; reward credits = ntc; Kalshi's pricing
        # vs mid closes the primary's +500 move; perps -4; subaccount 1 +10,
        # subaccount 2 -4
        rows = [_row("KXRAIN-26OCT22", value_d=-100.0), _row("KXBTCD-26OCT2217", realized=20.0),
                _row("KXHIGHNY-26OCT22", realized=-30.0),
                _row("KXNBAMENTION-26OCT22LAL", value_d=5.0)]
        prior = {"equity_kalshi": 40000.0, "perps_equity": 100.0, "subs_equity": 1204.0,
                 "subs": {"1": 300.0, "2": 904.0}}
        return {"today": "2026-10-22", "rows": rows, "first_run": False, "prior": prior,
                "equity_kalshi": 40500.0, "cash": 20000.0, "kalshi_positions_value": 20500.0,
                "equity": 40500.0, "positions_value": 20500.0,
                "perps_equity": 96.0, "perps_stale": False,
                "perps": {"equity": 96.0, "positions": []},
                "subs_equity": 1210.0, "subs_stale": False,
                "subs": {"accounts": {1: 310.0, 2: 900.0}, "moves": []},
                "sub_moves": 0.0, "sub_moves_by": {} if moves_by is None else moves_by,
                "account_value": 41806.0, "unpaid": None,
                "no_trade_cash": ntc, "net_transfers": 0.0, "collateral_d": 0.0,
                "total_profit": 13306.0, "deposited": 28500.0, "withdrawn": 0.0}

    def test_the_block_splits_the_day_and_adds_up(self):
        p = self._pf()
        _, text, html = pf.build_email(p, [], chart_ok=False, imm_events=self.IMM)
        self.assertIn("vs yesterday: +502.00", text)
        self.assertIn("The day by bot (7am yesterday -> 7am today, at mid):", text)
        self.assertIn("+600.00  =  trading -100.00  +  reward credits +700.00\n", text)
        self.assertIn("+16.00  =  trading +20.00  +  perpetuals -4.00\n", text)
        self.assertIn("-34.00  =  trading -30.00  +  subaccount 2 -4.00\n", text)
        self.assertIn("+15.00  =  trading +5.00  +  subaccount 1 +10.00\n", text)
        self.assertIn("-95.00  =  Kalshi's pricing vs mid", text)
        self.assertIn("= day        +502.00", text)
        # 600 + 16 - 34 + 15 - 95 = 502, the day change
        self.assertLess(text.index("vs yesterday:"), text.index("The day by bot"))
        self.assertIn(">The day by bot <", html)
        self.assertIn(">Weather</td>", html)
        self.assertNotIn(pf.LATE_PAYOUT_NOTE, text)

    def test_no_reward_credits_says_the_payout_was_late(self):
        _, text, html = pf.build_email(self._pf(ntc=0.0), [], chart_ok=False,
                                       imm_events=self.IMM)
        self.assertIn("+  reward credits +0.00  (" + pf.LATE_PAYOUT_NOTE + ")", text)
        self.assertIn(pf.LATE_PAYOUT_NOTE, html)
        # without the dashboard the block is gone but the note stays
        _, text, _ = pf.build_email(self._pf(ntc=0.0), [], chart_ok=False)
        self.assertNotIn("The day by bot", text)
        self.assertIn("(" + pf.LATE_PAYOUT_NOTE + ")", text)

    def test_unknown_per_account_moves_lump_the_subaccounts_into_other(self):
        p = self._pf()
        p["sub_moves_by"] = None
        _, text, _ = pf.build_email(p, [], chart_ok=False, imm_events=self.IMM)
        self.assertIn("+11.00  =  trading +5.00  +  subaccounts +6.00\n", text)
        self.assertIn("-30.00  =  trading -30.00\n", text)

    def test_a_move_out_of_a_subaccount_is_no_loss(self):
        # $50 left subaccount 1 for the primary: it reads 260 not 310, the
        # primary's no-trade cash is +50 more, and neither is the day
        p = self._pf(ntc=750.0, moves_by={1: 50.0})
        p["equity_kalshi"] = 40550.0
        p["subs"]["accounts"][1] = 260.0
        p["subs_equity"] = 1160.0
        p["sub_moves"] = 50.0
        _, text, _ = pf.build_email(p, [], chart_ok=False, imm_events=self.IMM)
        self.assertIn("+15.00  =  trading +5.00  +  subaccount 1 +10.00\n", text)
        self.assertIn("+600.00  =  trading -100.00  +  reward credits +700.00\n", text)


class AccountCardTests(unittest.TestCase):
    """Jack 2026-10-29: "in imm_dashboard.html#health also show a small view
    of total account value, and net from crypto, weather, and other (similar
    to the daily portfolio digest email)" -- the dashboard reads the email's
    own numbers: day_split, account_summary, and each morning's kept day."""

    def _pf(self):
        p = DayByBotTests._pf(self)
        p["prior"]["created_utc"] = "2026-10-22T11:00:02Z"
        p["snapshot"] = {"created_utc": "2026-10-23T11:00:03Z"}
        return p

    def test_the_split_is_the_emails_numbers(self):
        s = pf.day_split(self._pf(), DayByBotTests.IMM)
        self.assertEqual(s["d_day"], 502.0)
        self.assertEqual([(b, tot) for b, tot, _ in s["by_bot"]],
                         [("IMM", 600.0), ("Crypto", 16.0), ("Weather", -34.0), ("Other", 15.0)])
        self.assertEqual(s["pricing"], -95.0)
        self.assertEqual(s["parts"][1], ("reward credits", 700.0))
        self.assertFalse(s["late"])
        # what build_email prints is the same split
        _, text, _ = pf.build_email(self._pf(), [], chart_ok=False, imm_events=DayByBotTests.IMM)
        self.assertIn("vs yesterday: +502.00", text)

    def test_the_summary_is_json_and_adds_up_to_the_day(self):
        p = self._pf()
        a = pf.account_summary(p, pf.day_split(p, DayByBotTests.IMM))
        self.assertEqual(json.loads(json.dumps(a)), a)
        self.assertEqual((a["value"], a["app"], a["profit"]), (41806.0, 40596.0, 13306.0))
        self.assertEqual(a["since"], 1792666802.0)          # 2026-10-22 11:00:02Z
        self.assertEqual(a["until"] - a["since"], 86401.0)
        self.assertAlmostEqual(sum(b[1] for b in a["bots"]) + a["resid"], a["day"], places=6)
        self.assertEqual(a["bots"][1], ["Crypto", 16.0, [["trading", 20.0], ["perpetuals", -4.0]]])

    def test_the_bots_besides_the_imm_come_by_event(self):
        """Jack 2026-12-11: "allow me to see what events are driving
        'Other'": each bot's trading line opens into its events, biggest
        first, and they add up to it."""
        p = self._pf()
        p["rows"] += [_row("KXCHESSWORLDCHAMPION-CHESS26", value_d=-519.47),
                      _row("KXINXPOS-26DEC31H1900", realized=-9.0, note="settled no"),
                      _row("KXHIGHCHI-26OCT22", realized=0.5)]
        a = pf.account_summary(p, pf.day_split(p, DayByBotTests.IMM))
        self.assertEqual(json.loads(json.dumps(a)), a)
        ev = a["evs"]
        self.assertEqual(sorted(ev), ["Crypto", "Other", "Weather"])      # no IMM
        self.assertEqual(ev["Other"], {"n": 3, "top": [
            ["KXCHESSWORLDCHAMPION-CHESS26", -519.47, ""],
            ["KXINXPOS-26DEC31H1900", -9.0, "settled no"],
            ["KXNBAMENTION-26OCT22LAL", 5.0, ""]]})
        self.assertEqual(ev["Weather"]["top"], [["KXHIGHNY-26OCT22", -30.0, ""],
                                                ["KXHIGHCHI-26OCT22", 0.5, ""]])
        for b, _tot, parts in a["bots"]:
            if b in ev:
                self.assertAlmostEqual(sum(x[1] for x in ev[b]["top"]), dict(parts)["trading"],
                                       places=6, msg=b)

    def test_only_the_biggest_events_are_kept(self):
        rows = [_row(f"KXNBAMENTION-26OCT22X{i}", realized=float(i)) for i in range(1, 6)]
        got = pf.bot_events(rows, DayByBotTests.IMM, keep=2)
        self.assertEqual(got["Other"], {"n": 5, "top": [["KXNBAMENTION-26OCT22X5", 5.0, ""],
                                                        ["KXNBAMENTION-26OCT22X4", 4.0, ""]]})
        self.assertEqual(got["Crypto"], {"n": 0, "top": []})
        self.assertIsNone(pf.bot_events(rows, None))          # no IMM book: no split by bot

    def test_a_first_run_has_no_day(self):
        p = self._pf()
        p["first_run"], p["prior"] = True, None
        a = pf.account_summary(p, pf.day_split(p, DayByBotTests.IMM))
        self.assertIsNone(a["day"])
        self.assertEqual(a["bots"], [])
        self.assertIsNone(a["evs"])
        self.assertIsNone(a["since"])

    def test_the_store_keeps_the_newest_mornings(self):
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "day_by_bot.json")
            for i in range(pf.DAY_BY_BOT_KEEP + 2):
                day = (datetime(2026, 9, 1) + timedelta(days=i)).strftime("%Y-%m-%d")
                pf.record_day_by_bot(day, {"day": float(i)}, path=path)
            pf.record_day_by_bot("2026-09-05", {"day": -1.0}, path=path)   # a rerun overwrites
            with open(path, encoding="utf-8") as f:
                store = json.load(f)
            self.assertEqual(len(store), pf.DAY_BY_BOT_KEEP)
            self.assertNotIn("2026-09-02", store)
            self.assertEqual(store["2026-09-05"], {"day": -1.0})
            self.assertEqual(list(store), sorted(store))
        finally:
            shutil.rmtree(d, ignore_errors=True)


class MarkBasisTests(unittest.TestCase):
    """Jack 2026-10-22: "Why not move to last-trade pricing in email, so it's
    consistent with kalshi UI?" -> "Everything last trade"."""

    def test_last_marks_fall_back_to_the_mid_rule(self):
        info = {"A": {"last": 0.62}, "B": {"last": 0.0}, "C": {}}
        self.assertEqual(pf.last_marks(["A", "B", "C"], info, {"A": 0.5, "B": 0.4}),
                         {"A": 0.62, "B": 0.4})

    def test_the_day_needs_the_prior_mornings_last_trades(self):
        self.assertEqual(pf.day_basis(None), "mid")
        self.assertEqual(pf.day_basis({"date": "2026-10-22"}), "mid")   # the switch day
        self.assertEqual(pf.day_basis({"lasts_recorded": True}), "last")
        old = pf.MARK_BASIS
        pf.MARK_BASIS = "mid"
        try:
            self.assertEqual(pf.day_basis({"lasts_recorded": True}), "mid")
        finally:
            pf.MARK_BASIS = old

    def test_start_values_on_each_basis(self):
        prior = {"EV-1": {"EV-1-A": {"pos": 10, "cost": 4.0, "mark": 0.5, "last": 0.6},
                          "EV-1-B": {"pos": -10, "cost": 6.0, "mark": 0.3, "last": None}}}
        start, ev = pf.start_values(prior, "last")
        self.assertEqual(start, {"EV-1-A": (10.0, 6.0), "EV-1-B": (-10.0, 7.0)})
        self.assertEqual(ev, {"EV-1-A": "EV-1", "EV-1-B": "EV-1"})
        start, _ = pf.start_values(prior, "mid")
        self.assertEqual(start, {"EV-1-A": (10.0, 5.0), "EV-1-B": (-10.0, 7.0)})

    def test_the_email_says_last_trade(self):
        p = DayByBotTests()._pf()
        p["mark_basis"] = "last"
        _, text, html = pf.build_email(p, [], chart_ok=False,
                                       imm_events=DayByBotTests.IMM)
        self.assertIn("vs yesterday: +502.00  =  trading (at last trade) -105.00  +  "
                      "reward credits +700.00  +  valuation residual -95.00", text)
        self.assertIn("The day by bot (7am yesterday -> 7am today, at last trade):", text)
        self.assertIn("=  valuation residual (Kalshi's value of the positions vs ours, "
                      "both at last trades", text)
        self.assertIn("settled + unrealized at last trade", text)
        self.assertNotIn("at mid", text + html)


class RefundTests(unittest.TestCase):
    """Jack 2026-10-22: "Make email movers table treat refunds the same as
    kalshi ui" -- Kalshi books the collateral it refunds on mutually
    exclusive positions as cash and shows the positions that much lower."""

    def test_refunds_by_event(self):
        events = {"RACE": {"exposure": 3.0}, "SOLO": {"exposure": 4.0},
                  "DONE": {"realized": 1.0, "fees": 0.0}}
        mkt_pos = {"RACE-A": {"pos": -10, "cost": 2.0}, "RACE-B": {"pos": -10, "cost": 3.0},
                   "RACE-C": {"pos": -10, "cost": 4.0}, "SOLO-X": {"pos": 5, "cost": 4.0}}
        ev_of = lambda tk: tk.split("-")[0]
        # NO on three of a race: 9.00 of market exposure against 3.00 for
        # the event -> 6.00 refunded; no refund on a lone position
        self.assertEqual(pf.event_refunds(events, mkt_pos, ev_of), {"RACE": 6.0})
        self.assertEqual(sum(pf.event_refunds(events, mkt_pos, ev_of).values()),
                         pf.collateral_returned({k: v for k, v in events.items()
                                                 if "exposure" in v}, mkt_pos))

    def test_a_row_books_the_refund_like_kalshi(self):
        # 6.00 refunded since the prior morning (from 2.00): the open value
        # shows net of it, the cash it brought is realized, the day unchanged
        self.assertEqual(pf.net_of_refund(1.0, -3.0, 20.0, 6.0, 2.0), (5.0, -7.0, 14.0))
        # a prior morning without refunds on record: only the open value nets
        self.assertEqual(pf.net_of_refund(1.0, -3.0, 20.0, 6.0, None), (1.0, -3.0, 14.0))
        # settled: Kalshi takes the refund back out of the settlement cash
        self.assertEqual(pf.net_of_refund(10.0, -2.0, 0.0, 0.0, 6.0), (4.0, 4.0, 0.0))

    def test_the_refund_footnote_is_cut(self):
        # Jack 2026-10-25: "Cut out" the "Open now nets out ..." note; the
        # open values themselves stay net of the refunds (above)
        p = DayByBotTests()._pf()
        p["refunds_total"] = 500.0
        _, text, html = pf.build_email(p, [], chart_ok=False)
        self.assertNotIn("Open now nets out", text + html)
        self.assertNotIn("Reward credits = cash that came in", html)


class ShardLadderTests(unittest.TestCase):
    """Jack 2026-11-06: "in daily portfolio email and comma center dash, make
    sure to include how much $ is in each shard and how it ladders to the
    total account value"."""

    # /portfolio/balance at 14:21Z 11/06: the breakdown is member-wide, so its
    # shard 0 holds subaccounts 1 and 2's cash too
    BAL = {"balance_dollars": "17822.0601", "balance_breakdown": [
        {"balance": "14448.9665", "exchange_index": 0},
        {"balance": "173.2756", "exchange_index": 1},
        {"balance": "2784.0973", "exchange_index": 2},
        {"balance": "1507.2751", "exchange_index": 3}]}
    CASH_BY = {0: {0: 13357.4121, 1: 173.2756, 2: 2784.0973, 3: 1507.2751},
               1: {0: 187.5447}, 2: {0: 904.0097}}

    def test_subaccounts_read_gives_cash_by_shard_and_each_accounts_parts(self):
        s = pf.fetch_subaccounts(_FakeSubaccountClient())
        self.assertEqual(s["cash_by"], {0: {0: 19859.5966, 2: 319.2742}, 1: {0: 290.0},
                                        2: {0: 40.0}})
        self.assertEqual(s["parts"], {1: {"cash": 290.0, "positions": 12.25},
                                      2: {"cash": 40.0, "positions": 0.0}})

    def _split(self, kalshi_pv=74.5):
        mkt_pos = {"KXA-1": {"pos": 100.0, "cost": 40.0},      # shard 0, YES at 45c
                   "KXA-2": {"pos": -50.0, "cost": 30.0},      # shard 0, NO at 70c
                   "KXMVECOMBO-1": {"pos": 10.0, "cost": 5.0},  # shard 1
                   "KXBTC-1": {"pos": 20.0, "cost": 10.0}}     # shard 2, no trade: at cost
        info = {"KXA-1": {"event": "KXA", "shard": 0}, "KXA-2": {"event": "KXA", "shard": 0},
                "KXMVECOMBO-1": {"event": "KXMVECOMBO", "shard": 1},
                "KXBTC-1": {"event": "KXBTC", "shard": 2}}
        lasts = {"KXA-1": 0.45, "KXA-2": 0.30, "KXMVECOMBO-1": 0.60}
        return pf.shard_split(self.BAL, 17822.06, kalshi_pv, self.CASH_BY, mkt_pos, info,
                              lasts, {"KXA": 20.0}, lambda tk: info[tk]["event"])

    def test_cash_by_shard_leaves_the_subaccounts_out_and_adds_up(self):
        rows = {r["shard"]: r for r in self._split()["rows"]}
        self.assertEqual([rows[s]["cash"] for s in (0, 1, 2, 3)],
                         [13357.40, 173.28, 2784.10, 1507.28])
        self.assertEqual(round(sum(r["cash"] for r in rows.values()), 2), 17822.06)
        self.assertEqual(rows[3]["name"], "Tennis, baseball, basketball")

    def test_positions_go_to_their_markets_shard_less_the_events_refund(self):
        sp = self._split()
        rows = {r["shard"]: r for r in sp["rows"]}
        # shard 0: 45 + 35 - the event's 20 refund = 60, less Kalshi's -1.50 gap
        self.assertEqual([rows[s]["positions"] for s in (0, 1, 2, 3)], [58.5, 6.0, 10.0, 0.0])
        self.assertEqual(sp["resid"], -1.5)
        self.assertEqual(round(sum(r["positions"] for r in rows.values()), 2), 74.5)
        self.assertEqual(rows[0]["total"], round(13357.40 + 58.5, 2))

    def test_no_breakdown_no_split(self):
        self.assertIsNone(pf.shard_split({"balance_dollars": "1.00"}, 1.0, 0.0, None, {}, {},
                                         {}, {}, lambda tk: tk))

    def _pf(self):
        p = SubaccountTests()._pf(prior_subs=300.0, subs=312.25, moves=0.0, ntc=353.24,
                                  ek=40287.76)
        p["perps"] = {"equity": 120.27, "settled_funds": 99.15, "positions": []}
        p["subs"] = {"accounts": {1: 312.25}, "moves": [],
                     "parts": {1: {"cash": 300.0, "positions": 12.25}},
                     "cash_by": {0: {0: 19808.0, 2: 319.28}, 1: {0: 300.0}}}
        p["shards"] = {"resid": 0.4, "rows": [
            {"shard": 0, "name": "Default", "cash": 19808.0, "positions": 20000.48,
             "total": 39808.48},
            {"shard": 1, "name": "Combos", "cash": 0.0, "positions": 0.0, "total": 0.0},
            {"shard": 2, "name": "Crypto & commodities", "cash": 319.28, "positions": 160.0,
             "total": 479.28},
            {"shard": 3, "name": "Tennis, baseball, basketball", "cash": 0.0,
             "positions": 0.0, "total": 0.0}]}
        return p

    def test_the_ladder_ties_to_the_account_value(self):
        p = self._pf()
        lad = pf.account_ladder(p)
        self.assertEqual([r["k"] for r in lad],
                         ["shard"] * 4 + ["main", "perps", "app", "sub", "value"])
        self.assertEqual(round(sum(r["total"] for r in lad if r["k"] == "shard"), 2),
                         lad[4]["total"])
        self.assertEqual(lad[4], {"k": "main", "lbl": "Main account", "cash": 20127.28,
                                  "pos": 20160.48, "total": 40287.76})
        self.assertEqual(lad[5]["cash"], 99.15)
        self.assertEqual(lad[6]["total"], round(40287.76 + 120.27, 2))
        self.assertEqual(lad[7]["lbl"], "Subaccount 1 · NFL sniper (shard 0)")
        self.assertEqual(lad[8]["total"], p["account_value"])
        self.assertEqual(round(lad[6]["total"] + lad[7]["total"], 2), p["account_value"])
        # the dashboard's card carries it
        self.assertEqual(pf.account_summary(p, pf.day_split(p))["ladder"], lad)

    def test_the_email_shows_the_ladder_under_the_headline(self):
        _, text, html = pf.build_email(self._pf(), [], chart_ok=False)
        self.assertIn("Account value by shard (cash + open positions at Kalshi's valuation):", text)
        self.assertIn("    Shard 2 · Crypto & commodities", text)
        self.assertRegex(text, r"\n  = Main account +20,127\.28 \+ +20,160\.48 = +40,287\.76\n")
        self.assertRegex(text, r"\n  = Account value +40,720\.28\n")
        self.assertLess(text.index("vs yesterday"), text.index("Account value by shard"))
        self.assertLess(text.index("Account value by shard"), text.index("Biggest movers"))
        self.assertIn("Account value by shard", html)
        self.assertIn("= Kalshi app</td>", html.replace("&nbsp;", " "))
        self.assertLess(html.index("Account value by shard"), html.index("Biggest movers"))
        # a $0.40 gap is no note; $5+ is
        self.assertNotIn("not matched to a market", text)
        p = self._pf()
        p["shards"]["resid"] = -12.0
        self.assertIn("Shard 0's positions include -$12.00 of Kalshi's valuation",
                      pf.build_email(p, [], chart_ok=False)[1])

    def test_no_split_no_ladder(self):
        p = self._pf()
        p["shards"] = None
        _, text, html = pf.build_email(p, [], chart_ok=False)
        self.assertNotIn("Account value by shard", text + html)
        self.assertIsNone(pf.account_ladder(p))


if __name__ == "__main__":
    unittest.main()
