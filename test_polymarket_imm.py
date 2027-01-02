"""Unit tests for polymarket_imm.py + polymarket_us_client.py
-- run: python -m unittest test_polymarket_imm"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import base64
import json
import os
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives import serialization

import polymarket_fair as pf
import polymarket_imm as pm
from polymarket_us_client import PolymarketUSClient, PolymarketUSError

C = 100   # one cent in pips


def cfg(**kw):
    c = pm.Config()
    for k, v in kw.items():
        setattr(c, k, v)
    return c


class TestSideScore(unittest.TestCase):
    def test_docs_example_discount_by_ticks(self):
        # liquidity.md: DF 0.30, 1,000 at best and at 1/2/3 ticks -> best earns 1000/1417
        levels = [(50 * C, 1000.0), (49 * C, 1000.0), (48 * C, 1000.0), (47 * C, 1000.0)]
        s = pm.side_score(levels, {50 * C: 1000.0}, 4000, 0.30, C)
        self.assertTrue(s.qualifies)
        self.assertAlmostEqual(s.total, 1417.0)
        self.assertAlmostEqual(s.ours / s.total, 1000 / 1417)
        self.assertEqual(s.sa_price, 47 * C)

    def test_target_reached_at_best_zeroes_deeper_levels(self):
        # liquidity.md: target 20,000 with 25,000 at the best -> second-best scores zero
        levels = [(50 * C, 25000.0), (49 * C, 5000.0)]
        s = pm.side_score(levels, {49 * C: 5000.0}, 20000, 0.30, C)
        self.assertTrue(s.qualifies)
        self.assertEqual(s.ours, 0.0)
        self.assertEqual(s.sa_price, 50 * C)

    def test_crossing_level_scores_whole(self):
        levels = [(50 * C, 1000.0), (49 * C, 1000.0), (48 * C, 1000.0)]
        s = pm.side_score(levels, {49 * C: 1000.0}, 1500, 0.5, C)
        self.assertAlmostEqual(s.total, 1000 + 500)       # 48c is past the walk
        self.assertAlmostEqual(s.ours, 500)
        self.assertEqual(s.sa_price, 49 * C)

    def test_thin_side_pays_nobody(self):
        s = pm.side_score([(50 * C, 100.0)], {50 * C: 100.0}, 1000, 0.3, C)
        self.assertFalse(s.qualifies)

    def test_ticks_use_the_market_tick(self):
        # 0.5c tick: 1c away is two ticks
        levels = [(5000, 100.0), (4900, 100.0)]
        s = pm.side_score(levels, {}, 200, 0.5, 50)
        self.assertAlmostEqual(s.total, 100 + 100 * 0.25)

    def test_offers_walk_upward(self):
        levels = [(51 * C, 100.0), (52 * C, 100.0)]
        s = pm.side_score(levels, {52 * C: 100.0}, 200, 0.5, C)
        self.assertAlmostEqual(s.ours / s.total, 50 / 150)


class TestMaxSpread(unittest.TestCase):
    def sides(self, bid_px, ask_px):
        b = pm.side_score([(bid_px, 1000.0)], {}, 1000, 0.3, C)
        a = pm.side_score([(ask_px, 1000.0)], {}, 1000, 0.3, C)
        return b, a

    def test_docs_examples(self):
        ms = 350   # 3.5c
        self.assertEqual(pm.second_pays(*self.sides(49 * C, 51 * C), ms), (True, True))
        self.assertEqual(pm.second_pays(*self.sides(49 * C, 57 * C), ms), (False, False))
        self.assertEqual(pm.second_pays(*self.sides(47 * C, 54 * C), ms), (True, True))  # on the limit

    def test_one_side_short_of_target_forfeits_both(self):
        b = pm.side_score([(49 * C, 1000.0)], {}, 1000, 0.3, C)
        a = pm.side_score([(51 * C, 10.0)], {}, 1000, 0.3, C)
        self.assertEqual(pm.second_pays(b, a, 350), (False, False))
        self.assertEqual(pm.second_pays(b, a, None), (True, False))


class TestEstimateShare(unittest.TestCase):
    def test_joining_the_touch_adds_to_the_level(self):
        bids = [(40 * C, 150.0)]
        offers = [(42 * C, 600.0)]
        est = pm.estimate_share(bids, offers, {40 * C: 50.0}, {42 * C: 200.0}, 100, 0.3, C, None)
        self.assertAlmostEqual(est.bid, 50 / 200)
        self.assertAlmostEqual(est.ask, 200 / 800)
        self.assertAlmostEqual(est.mean, (0.25 + 0.25) / 2)

    def test_unqualified_side_is_worth_nothing(self):
        est = pm.estimate_share([(40 * C, 10.0)], [(42 * C, 500.0)], {40 * C: 10.0}, {}, 100, 0.3, C, None)
        self.assertFalse(est.bid_pays)
        self.assertEqual(est.mean, 0.0)


WX = "tc-temp-nychigh-2026-10-05-gte42lt43f"


class TestUniverse(unittest.TestCase):
    NOW = datetime(2026, 10, 4, 18, 0, tzinfo=timezone.utc)

    def test_event_key(self):
        self.assertEqual(pm.event_key("asc-nfl-ari-nyg-2026-10-04-neg-3pt5"), "asc-nfl-ari-nyg-2026-10-04")
        self.assertEqual(pm.event_key("aec-itfme-adrarc-jaytzi-2026-10-05"), "aec-itfme-adrarc-jaytzi-2026-10-05")
        self.assertEqual(pm.event_key("nphc-scotus-ailcan"), "nphc-scotus")
        self.assertEqual(pm.event_key("paccc-balpow-2026-11-03-dhou-rsen"), "paccc-balpow-2026-11-03")

    def test_cluster_key_joins_deadlines_and_lines(self):
        self.assertEqual(pm.cluster_key("aimc-anthropic-claude-6-2027-03-31"),
                         pm.cluster_key("aimc-anthropic-claude-6-2027-06-30"))
        self.assertEqual(pm.cluster_key("asc-nfl-ari-nyg-2026-10-04-neg-3pt5"), "asc-nfl-ari-nyg")
        self.assertEqual(pm.cluster_key("nphc-scotus-ailcan"), "nphc-scotus-ailcan")
        self.assertEqual(pm.cluster_key("cpc-btc-100k-10-31-2026"), "cpc-btc-100k")
        self.assertEqual(pm.cluster_key("cpc-btc-100k-12-31-2026"), "cpc-btc-100k")

    def test_period_windows(self):
        ev = self.NOW + timedelta(hours=2)
        s, e, n = pm.period_window("day_of", {}, ev, self.NOW)
        self.assertEqual((e - s, n), (timedelta(hours=6), 6 * 3600.0))
        s, e, n = pm.period_window("early", {"start": "2026-10-01T00:00:00Z"}, ev, self.NOW)
        self.assertEqual(e, ev - timedelta(hours=6))
        s, e, n = pm.period_window("daily_event", {}, None, self.NOW)
        self.assertEqual(n, 86400.0)
        self.assertEqual(s.astimezone(pm.ET).hour, 0)
        # 2026-11-01 is the fall-back day: 25 hours long in ET
        fall = datetime(2026, 11, 1, 15, 0, tzinfo=timezone.utc)
        self.assertEqual(pm.period_window("daily", {}, None, fall)[2], 25 * 3600.0)

    def prog(self, slug, period="daily_event", pool=100.0, pid="p1", ev=None, **tp):
        t = {"programId": pid, "programType": "liquidityProgram", "status": "active",
             "period": period, "rewardPool": pool, "targetSize": 500, "discountFactor": 0.3,
             "start": "2026-10-01T00:00:00Z"}
        t.update(tp)
        return {"marketSlug": slug, "instrumentState": "INSTRUMENT_STATE_OPEN",
                "category": "FIN", "eventStartTime": ev, "timePeriods": [t]}

    def test_pool_is_split_across_the_events_markets(self):
        progs = [self.prog("x-2026-12-31-a"), self.prog("x-2026-12-31-b"), self.prog("y-2026-12-31")]
        u = pm.build_universe(progs, cfg(), self.NOW)
        self.assertAlmostEqual(u["x-2026-12-31-a"].rate_s * 86400, 50.0)
        self.assertAlmostEqual(u["y-2026-12-31"].rate_s * 86400, 100.0)
        self.assertEqual(u["x-2026-12-31-a"].slices[0].group_n, 2)

    def test_a_daily_program_pays_nothing_after_its_end(self):
        end = lambda h: (self.NOW + timedelta(hours=h)).isoformat()
        progs = [self.prog("x-2026-12-31-a", end=end(-0.01)), self.prog("x-2026-12-31-b", end=end(1)), self.prog("y-2026-12-31", period="daily")]
        u = pm.build_universe(progs, cfg(), self.NOW)
        self.assertEqual({s: c.slices[0].end for s, c in u.items()},
                         {"x-2026-12-31-b": self.NOW + timedelta(hours=1), "y-2026-12-31": None})
        self.assertIsNone(u["x-2026-12-31-b"].stop)                  # its last hours are ranked as a whole day

    GAME_DAY = ("early", "day_of", "daily_event", "daily")

    def test_defaults_are_daily_pools_only(self):
        ev = (self.NOW + timedelta(hours=1)).isoformat()
        progs = [self.prog("f-2026-12-31"), self.prog("h-2026-10-04", period="day_of", ev=ev)]
        self.assertEqual(set(pm.build_universe(progs, cfg(), self.NOW)), {"f-2026-12-31"})

    def test_sports_futures_out_of_daily_pools_by_default(self):
        spr = self.prog("tec-mlb-nlds-sd-mil-2026-10-09-w-sd")
        spr["category"] = "SPR"
        progs = [spr, self.prog("ipcc-openai-2027-06-30")]
        self.assertEqual(set(pm.build_universe(progs, cfg(), self.NOW)), {"ipcc-openai-2027-06-30"})
        u = pm.build_universe(progs, cfg(daily_exclude_categories=()), self.NOW)
        self.assertEqual(len(u), 2)

    def test_the_fair_test_has_the_season_long_sport_kalshis_bot_quotes(self):
        season = self.prog("agpcmlb-mlb-seasongames-2027-12-31-gt1215")
        season["category"] = spr = "SPR"
        game = {**self.prog("tec-mlb-nlds-sd-mil-2026-10-09-w-sd"), "category": spr}
        self.assertEqual(set(pm.build_universe([season, game], cfg(fair_gate=True), self.NOW)), {season["marketSlug"]})
        self.assertEqual(pm.build_universe([season, game], cfg(), self.NOW), {})

    def test_live_excluded_and_window_filter(self):
        ev = (self.NOW + timedelta(hours=1)).isoformat()
        past = (self.NOW - timedelta(hours=1)).isoformat()
        progs = [self.prog("g-2026-10-04", period="live", ev=past),
                 self.prog("h-2026-10-04", period="day_of", ev=ev),
                 self.prog("k-2026-10-09", period="day_of",
                           ev=(self.NOW + timedelta(days=5)).isoformat())]
        u = pm.build_universe(progs, cfg(periods=self.GAME_DAY), self.NOW)
        self.assertEqual(set(u), {"h-2026-10-04"})
        stop = u["h-2026-10-04"].stop
        self.assertEqual(stop, self.NOW + timedelta(hours=1) - timedelta(minutes=15))

    def test_day_of_pools_only_of_the_programs_named(self):
        c = cfg(day_of_programs="^weather_daily_", standdown_min=0.0)
        ev = (self.NOW + timedelta(minutes=10)).isoformat()
        nyc, game, far, wind = WX, "h-2026-10-04", "tc-temp-nychigh-2026-10-06-gte42lt43f", "tc-temp-nychigh-2026-10-05-gte44lt45f"
        progs = [self.prog(nyc, period="day_of", ev=ev, pid="weather_daily_high_temperature_1", pool=75.0),
                 self.prog(wind, period="live", ev=ev, pid="weather_daily_high_temperature_1", pool=75.0),
                 self.prog(far, period="day_of", ev=(self.NOW + timedelta(days=2)).isoformat(), pid="weather_daily_high_temperature_1"),
                 self.prog(game, period="day_of", ev=ev, pid="nfl_1"), self.prog("f-2026-12-31")]
        u = pm.build_universe(progs, c, self.NOW)
        self.assertEqual(set(u), {nyc, "f-2026-12-31"})
        self.assertEqual(u[nyc].stop, self.NOW + timedelta(minutes=10))              # to the last minute
        # the evening's pool is over six hours, and that is what a day of it pays
        self.assertAlmostEqual(u[nyc].rate_s * u[nyc].pay_s, 75.0)
        self.assertEqual((u[nyc].pay_s, u["f-2026-12-31"].pay_s), (6 * 3600.0, 86400.0))
        self.assertEqual(set(pm.build_universe(progs, cfg(), self.NOW)), {"f-2026-12-31"})

    def test_standdown_drops_a_game_about_to_start(self):
        ev = (self.NOW + timedelta(minutes=10)).isoformat()
        u = pm.build_universe([self.prog("h-2026-10-04", period="day_of", ev=ev)],
                              cfg(periods=self.GAME_DAY), self.NOW)
        self.assertEqual(u, {})


class TestQuotes(unittest.TestCase):
    BIDS = [(40 * C, 300.0), (39 * C, 300.0)]
    OFFERS = [(42 * C, 300.0), (43 * C, 300.0)]

    def q(self, bids=None, offers=None, pos=0.0, levels=((0, 50.0),), target=100, **kw):
        return pm.build_quotes(bids if bids is not None else self.BIDS,
                               offers if offers is not None else self.OFFERS,
                               C, 1.0, levels, target, pos, cfg(**kw))

    def test_joins_both_touches(self):
        self.assertEqual(self.q(), [pm.Quote("bid", 40 * C, 50.0), pm.Quote("ask", 42 * C, 50.0)])

    def test_one_sided_or_crossed_book_stands_down(self):
        self.assertEqual(self.q(offers=[]), [])
        self.assertEqual(self.q(offers=[(40 * C, 10.0)]), [])

    def test_mid_band(self):
        self.assertEqual(self.q(bids=[(2 * C, 500.0)], offers=[(3 * C, 500.0)]), [])

    def test_a_band_of_its_own(self):
        """Jack 2027-01-01: "bots price band should be extended for elections, just like kalshi"."""
        low = {"bids": [(2 * C, 500.0)], "offers": [(3 * C, 500.0)]}
        q = lambda band: pm.build_quotes(low["bids"], low["offers"], C, 1.0, ((0, 50.0),), 100, 0.0, cfg(), band=band)
        self.assertEqual(q((0.01, 0.99)), [pm.Quote("bid", 2 * C, 50.0), pm.Quote("ask", 3 * C, 25.0)])     # the long shot's ask at half
        self.assertEqual((q((0.03, 0.97)), q(None)), ([], []))
        c = cfg(bands={"election": (0.01, 0.99)})
        self.assertEqual((c.band_for(DEM), c.band_for(FED + "cut25"), cfg().band_for(DEM)), ((0.01, 0.99), (0.05, 0.95), (0.05, 0.95)))

    def test_a_vote_under_one_cent(self):
        """Jack 2027-01-01: "Ok to be under 1c". Down there a book is in tenths of a cent."""
        tenth = C // 10
        q = lambda band, bids: pm.build_quotes(bids, [(5 * tenth, 500.0)], tenth, 1.0, ((0, 100.0),), 100, 0.0, cfg(), band=band)
        self.assertEqual(q((0.0, 1.0), [(4 * tenth, 500.0)]), [pm.Quote("bid", 4 * tenth, 100.0), pm.Quote("ask", 5 * tenth, 50.0)])
        self.assertEqual(q((0.01, 0.99), [(4 * tenth, 500.0)]), [])
        self.assertEqual(q((0.0, 1.0), []), [])                                   # a book with one side is still not quoted

    def test_long_shot_side_is_halved(self):
        out = self.q(bids=[(15 * C, 500.0)], offers=[(16 * C, 500.0)])
        self.assertEqual(out, [pm.Quote("bid", 15 * C, 50.0), pm.Quote("ask", 16 * C, 25.0)])

    def test_inventory_skew(self):
        out = self.q(pos=60.0)    # past cap/2 on the long side: bids halve
        self.assertEqual(out[0], pm.Quote("bid", 40 * C, 25.0))
        out = self.q(pos=100.0)   # at cap: no bids
        self.assertEqual([x.side for x in out], ["ask"])
        out = self.q(pos=90.0)    # room 10 left on the bid
        self.assertEqual(out[0], pm.Quote("bid", 40 * C, 10.0))

    def test_rungs_outside_the_walk_are_dropped(self):
        # target 200 is reached at the touch (300) -> a 1-tick rung can't score
        out = self.q(levels=((0, 50.0), (1, 50.0)), target=200)
        self.assertEqual({x.price for x in out}, {40 * C, 42 * C})
        out = self.q(levels=((0, 50.0), (1, 50.0)), target=500)
        self.assertEqual({x.price for x in out}, {40 * C, 39 * C, 42 * C, 43 * C})

    def test_side_that_cannot_reach_target_is_dropped(self):
        out = self.q(target=1000)
        self.assertEqual(out, [])

    def test_never_crosses(self):
        out = self.q(levels=((0, 50.0),), bids=[(41 * C, 300.0)], offers=[(42 * C, 300.0)])
        for x in out:
            self.assertTrue(x.price <= 41 * C if x.side == "bid" else x.price >= 42 * C)

    def test_halted_side(self):
        out = pm.build_quotes(self.BIDS, self.OFFERS, C, 1.0, ((0, 50.0),), 100, 0.0, cfg(),
                              frozenset(("bid",)))
        self.assertEqual([x.side for x in out], ["ask"])

    def test_dust_at_the_touch_is_not_joined(self):
        # live 10/4: 3.01 / 0.21-contract orders flickering at the touch
        bids = [(63 * C, 3.01), (62 * C, 40.0), (61 * C, 400.0)]
        offers = [(64 * C, 0.21), (65 * C, 45.0), (66 * C, 400.0)]
        out = self.q(bids=bids, offers=offers)
        self.assertEqual(out, [pm.Quote("bid", 62 * C, 50.0), pm.Quote("ask", 65 * C, 50.0)])
        self.assertEqual(self.q(bids=bids, offers=offers, min_join=0.1),
                         [pm.Quote("bid", 63 * C, 50.0), pm.Quote("ask", 64 * C, 50.0)])

    def test_side_with_only_dust_is_skipped(self):
        out = self.q(bids=[(40 * C, 2.0), (39 * C, 3.0)], target=1)
        self.assertEqual([x.side for x in out], ["ask"])

    def test_reserve_is_the_riskier_side(self):
        r = pm.reserve_dollars([pm.Quote("bid", 40 * C, 50.0), pm.Quote("ask", 42 * C, 50.0)])
        self.assertAlmostEqual(r, max(0.40 * 50, 0.58 * 50))


class TestGuards(unittest.TestCase):
    def test_off_anchor(self):
        # live 10/4: touch 0.86/0.88 while the market last traded at 0.30
        self.assertTrue(pm.off_anchor(87 * C, 30 * C, 0.15))
        self.assertFalse(pm.off_anchor(34 * C, 35 * C, 0.15))
        self.assertFalse(pm.off_anchor(87 * C, None, 0.15))     # never traded: no anchor

    def test_real_mark_ignores_dust(self):
        # live 10/4 after the bait was pulled: 1-contract bid at 0.80 over real bids at 0.29
        bids = [(80 * C, 1.01), (29 * C, 193.49)]
        offers = [(81 * C, 25.01), (88 * C, 199.0)]
        self.assertEqual(pm.real_mark(bids, offers, 10.0), 55 * C)
        self.assertTrue(pm.off_anchor(pm.real_mark(bids, offers, 10.0), 86 * C, 0.15))
        self.assertEqual(pm.real_mark([(80 * C, 1.0)], [(81 * C, 2.0)], 10.0), 8050)  # all dust: raw mid

    def test_halts_survive_a_restart(self):
        import tempfile
        root = tempfile.mkdtemp()
        bot = pm.PolymarketIMM(cfg(status_root=root), live=False, client=_FakeClient())
        bot.halt_market("m", 3600, "toxic")
        again = pm.PolymarketIMM(cfg(status_root=root), live=False, client=_FakeClient())
        self.assertIn("m", again.market_halt)
        self.assertEqual(again._halted_sides("m"), frozenset(("bid", "ask")))

    def test_day_anchor_survives_a_restart(self):
        import tempfile
        root = tempfile.mkdtemp()
        bot = pm.PolymarketIMM(cfg(status_root=root), live=True, client=_FakeClient())
        self.assertEqual(bot.day_anchor("2026-10-04", 300.0), 300.0)
        again = pm.PolymarketIMM(cfg(status_root=root), live=True, client=_FakeClient())
        self.assertEqual(again.day_anchor("2026-10-04", 280.0), 300.0)   # keeps the opening
        self.assertEqual(again.day_anchor("2026-10-05", 280.0), 280.0)    # new day re-anchors

    def test_far_first_real_level_skips_the_side(self):
        # live 10/4 NATO: only dust above a 5,291-lot bid at 0.01
        bids = [(30 * C, 5.0), (29 * C, 8.0), (26 * C, 3.65), (1 * C, 5291.0)]
        offers = [(31 * C, 300.0), (32 * C, 300.0)]
        out = pm.build_quotes(bids, offers, C, 1.0, ((0, 50.0),), 100, 0.0, cfg())
        self.assertEqual([x.side for x in out], ["ask"])

    def test_short_risk_is_to_the_top(self):
        self.assertAlmostEqual(pm.position_risk(-25, 15 * C), 21.25)
        self.assertAlmostEqual(pm.position_risk(50, 31 * C), 15.5)

    def test_accumulation_against_the_mark_stops_that_side(self):
        # live 10/5 BTC-100k: bids 50 @ 0.16, 50 @ 0.14 while the mark slid to 0.14
        hist = []
        self.assertIsNone(pm.accumulating_side(hist, 0.0, "bid", 50, 16 * C, 15 * C, 75, 3600))
        self.assertEqual(pm.accumulating_side(hist, 480.0, "bid", 50, 14 * C, 14 * C, 75, 3600), "bid")
        # same run but the mark recovered above the first fill: no stop
        hist = []
        pm.accumulating_side(hist, 0.0, "bid", 50, 14 * C, 14 * C, 75, 3600)
        self.assertIsNone(pm.accumulating_side(hist, 60.0, "bid", 50, 14 * C, 15 * C, 75, 3600))
        # fills older than the window drop out
        hist = []
        pm.accumulating_side(hist, 0.0, "bid", 50, 16 * C, 14 * C, 75, 3600)
        self.assertIsNone(pm.accumulating_side(hist, 4000.0, "bid", 50, 14 * C, 13 * C, 75, 3600))

    def test_mid_range_trims_to_window(self):
        hist = [(0.0, 93 * C), (200.0, 62 * C), (700.0, 75 * C), (705.0, 87 * C)]
        self.assertEqual(pm.mid_range(hist, 705.0, 600.0), 25 * C)   # 0.62 .. 0.87
        self.assertEqual(len(hist), 3)
        self.assertEqual(pm.mid_range([(0.0, 34 * C), (10.0, 35 * C)], 10.0, 600.0), C)


class TestSubtractOwn(unittest.TestCase):
    def test_own_order_in_the_read(self):
        self.assertEqual(pm.subtract_own([(73 * C, 92.0)], {73 * C: 50.0}), [(73 * C, 42.0)])

    def test_alone_at_the_level(self):
        self.assertEqual(pm.subtract_own([(73 * C, 50.0), (46 * C, 456.0)], {73 * C: 50.0}),
                         [(46 * C, 456.0)])

    def test_read_older_than_our_order(self):
        # live 10/4: the read 3s after placing 50 still showed only the 42 others
        self.assertEqual(pm.subtract_own([(73 * C, 42.0)], {73 * C: 50.0}), [(73 * C, 42.0)])


class TestOrders(unittest.TestCase):
    def test_diff_orders(self):
        live = [pm.LiveOrder("a", "m", "bid", 40 * C, 50.0, 1000.0),
                pm.LiveOrder("b", "m", "ask", 43 * C, 50.0, 1000.0)]
        want = [pm.Quote("bid", 40 * C, 50.0), pm.Quote("ask", 42 * C, 50.0)]
        cancel, place = pm.diff_orders(want, live, 1100.0, 900.0, 10.0)
        self.assertEqual([o.order_id for o in cancel], ["b"])
        self.assertEqual(place, [pm.Quote("ask", 42 * C, 50.0)])

    def test_diff_renews_an_order_at_its_own_share_of_its_time(self):
        for life, renewed in ((1.0, 0), (0.6, 1)):
            live = [pm.LiveOrder("a", "m", "bid", 40 * C, 50.0, 1000.0, life=life)]
            cancel, place = pm.diff_orders([pm.Quote("bid", 40 * C, 50.0)], live, 1000.0 + 600, 900.0, 20.0)
            self.assertEqual((len(cancel), len(place)), (renewed, renewed))

    def test_diff_cancels_oversized_and_expiring(self):
        live = [pm.LiveOrder("a", "m", "bid", 40 * C, 50.0, 1000.0)]
        cancel, place = pm.diff_orders([pm.Quote("bid", 40 * C, 25.0)], live, 1001.0, 900.0, 10.0)
        self.assertEqual(len(cancel), 1)
        cancel, place = pm.diff_orders([pm.Quote("bid", 40 * C, 50.0)], live, 1000.0 + 880, 900.0, 10.0)
        self.assertEqual(len(cancel), 1)
        self.assertEqual(len(place), 1)

    def test_an_old_order_the_pass_has_no_room_for_stays_up(self):
        live = [pm.LiveOrder("a", "m", "bid", 40 * C, 50.0, 1000.0), pm.LiveOrder("b", "m", "ask", 43 * C, 50.0, 1000.0)]
        want = [pm.Quote("bid", 40 * C, 50.0), pm.Quote("ask", 43 * C, 50.0)]
        old = 1000.0 + 880
        for renew, gone in ((None, ["a", "b"]), ({"a", "b"}, ["a", "b"]), ({"b"}, ["b"]), (set(), [])):
            cancel, place = pm.diff_orders(want, live, old, 900.0, 10.0, renew)
            self.assertEqual(([o.order_id for o in cancel], len(place)), (gone, len(gone)), renew)

    def test_an_old_order_at_an_unwanted_price_or_size_goes_whatever_the_room(self):
        live = [pm.LiveOrder("a", "m", "bid", 40 * C, 50.0, 1000.0), pm.LiveOrder("b", "m", "ask", 43 * C, 50.0, 1000.0)]
        want = [pm.Quote("bid", 40 * C, 25.0), pm.Quote("ask", 42 * C, 50.0)]
        cancel, place = pm.diff_orders(want, live, 1000.0 + 880, 900.0, 10.0, set())
        self.assertEqual(([o.order_id for o in cancel], place), (["a", "b"], want))

    def test_the_orders_nearest_their_end_are_renewed_first(self):
        live = [pm.LiveOrder(f"o{i}", "m", "bid", 40 * C, 50.0, 1000.0 + i, life=0.6) for i in range(5)]
        live.append(pm.LiveOrder("young", "m", "bid", 40 * C, 50.0, 1600.0, life=0.6))
        now = 1000.0 + 600                                                   # 0.6 of its time is 516 s
        self.assertEqual(pm.renew_first(live, now, 900.0, 10.0, 2), {"o0", "o1"})
        self.assertEqual(pm.renew_first(live, now, 900.0, 10.0, 60), {f"o{i}" for i in range(5)})
        self.assertEqual(pm.renew_first(live, now, 900.0, 10.0, 0), set())

    def test_a_buffer_the_pass_has_no_room_for_stays_up(self):
        wall = pm.LiveOrder("w", "m", "bid", 1 * C, 8000.0, 1000.0)
        want = [pm.Quote("bid", 1 * C, 8000.0)]
        for renew, gone in ((None, 1), ({"w"}, 1), (set(), 0)):
            cancel, place = pm.diff_buffers(want, [wall], 1000.0 + 880, 900.0, 10.0, renew)
            self.assertEqual((len(cancel), len(place)), (gone, gone), renew)

    def test_intents(self):
        self.assertEqual(pm.order_intent("bid", 0, 50), "ORDER_INTENT_BUY_LONG")
        self.assertEqual(pm.order_intent("bid", -50, 50), "ORDER_INTENT_SELL_SHORT")
        self.assertEqual(pm.order_intent("ask", 0, 50), "ORDER_INTENT_BUY_SHORT")
        self.assertEqual(pm.order_intent("ask", 80, 50), "ORDER_INTENT_SELL_LONG")
        self.assertEqual(pm.side_of_order({"intent": "ORDER_INTENT_BUY_SHORT"}), "ask")


def tape(ts, shares, dollars, last, bid=40, ask=42):
    return pm.Tape(ts, shares, dollars, last * C, bid * C, ask * C)


class TestPaperFills(unittest.TestCase):
    """Paper fills keep our place in line (2026-12-28). October's rule filled the whole order
    or none of it, and never when the level survived."""
    BIDS, ASKS = [(40 * C, 100.0)], [(42 * C, 100.0)]

    def order(self, side="bid", px=40, ahead=100.0):
        return pm.LiveOrder("a", "m", side, px * C, 50.0, 0.0, ahead)

    def fill(self, o, prev, cur, bids=None, asks=None):
        return pm.paper_fill(o, bids or self.BIDS, asks or self.ASKS, prev, cur)

    def test_the_size_ahead_trades_first(self):
        o = self.order()
        self.assertEqual(self.fill(o, tape(0, 0, 0, 40), tape(20, 70, 28.0, 40)), 0)    # 70 sold at 40
        self.assertAlmostEqual(o.ahead, 30.0)
        self.assertAlmostEqual(self.fill(o, tape(20, 70, 28.0, 40), tape(40, 120, 48.0, 40)), 20.0)
        self.assertEqual(o.ahead, 0.0)

    def test_cancels_ahead_move_us_up(self):
        o = self.order()
        self.fill(o, tape(0, 0, 0, 40), tape(20, 0, 0, 40), bids=[(40 * C, 15.0)])
        self.assertEqual(o.ahead, 15.0)

    def test_buys_do_not_fill_a_bid(self):
        o = self.order(ahead=0.0)
        self.assertEqual(self.fill(o, tape(0, 0, 0, 42), tape(20, 80, 80 * 0.42, 42)), 0)
        a = self.order("ask", 42, ahead=0.0)
        self.assertAlmostEqual(self.fill(a, tape(0, 0, 0, 42), tape(20, 30, 30 * 0.42, 42)), 30.0)

    def test_a_mix_is_split_by_its_average_price(self):
        o = self.order(ahead=0.0)                        # 40 sold at 40, 40 bought at 42: average 41
        self.assertAlmostEqual(self.fill(o, tape(0, 0, 0, 42), tape(20, 80, 80 * 0.41, 42)), 40.0)

    def test_a_trade_through_our_price_fills_all(self):
        o = self.order()
        self.assertEqual(self.fill(o, tape(0, 0, 0, 40), tape(20, 5, 5 * 0.39, 39)), 50.0)
        a = self.order("ask", 42)
        self.assertEqual(self.fill(a, tape(0, 0, 0, 42), tape(20, 5, 5 * 0.43, 43)), 50.0)

    def test_the_other_side_at_our_price_fills_all(self):
        self.assertEqual(self.fill(self.order(), None, tape(0, 0, 0, 40), asks=[(40 * C, 5.0)]), 50.0)
        self.assertEqual(self.fill(self.order("ask", 42), None, tape(0, 0, 0, 40), bids=[(42 * C, 5.0)]), 50.0)

    def test_cancels_alone_never_fill(self):
        o = self.order(ahead=0.0)
        self.assertEqual(self.fill(o, tape(0, 9, 3.6, 40), tape(20, 9, 3.6, 40), bids=[(39 * C, 10.0)]), 0)

    def test_without_dollars_the_last_price_decides(self):
        prev, cur = pm.Tape(0, 0, None, 40 * C, 40 * C, 42 * C), pm.Tape(20, 30, None, 40 * C, 40 * C, 42 * C)
        self.assertEqual(self.fill(self.order(ahead=0.0), prev, cur), 30.0)
        self.assertEqual(self.fill(self.order("ask", 42, 0.0), prev, cur), 0.0)

    def test_an_old_read_says_nothing(self):
        o = self.order(ahead=0.0)
        self.assertEqual(self.fill(o, tape(0, 0, 0, 40), tape(5000, 900, 360.0, 40)), 0)

    def test_read_tape(self):
        md = {"stats": {"sharesTraded": "120", "notionalTraded": {"value": "48.5"},
                        "lastTradePx": {"value": "0.40"}}}
        self.assertEqual(pm.read_tape(md, self.BIDS, self.ASKS, 7.0),
                         pm.Tape(7.0, 120.0, 48.5, 40 * C, 40 * C, 42 * C))
        self.assertIsNone(pm.read_tape({}, [], [], 7.0).notional)
        md["stats"]["lastTradeSetTime"] = "2026-12-31T21:58:03Z"
        self.assertEqual(pm.read_tape(md, self.BIDS, self.ASKS, 7.0).traded_at, "2026-12-31T21:58:03Z")

    def test_a_count_restated_without_a_trade_is_none(self):
        """5:30 PM ET, every market: 5,000 more contracts and the same last trade."""
        was, cur = tape(0, 70, 28.0, 40), tape(20, 5070, 2028.0, 40)
        at = lambda t, when: pm.replace(t, traded_at=when)       # noqa: E731
        for a, b, want in ((None, None, 5000.0), ("t1", "t2", 5000.0), (None, "t1", 5000.0), ("t1", "t1", 0.0)):
            self.assertEqual(pm.traded_since(at(was, a), at(cur, b)), want)
            self.assertEqual(self.fill(self.order(ahead=0.0), at(was, a), at(cur, b)), min(want, 50.0))
        self.assertEqual((pm.traded_since(None, cur), pm.traded_since(tape(0, None, 0, 40), cur)), (0.0, 0.0))


class TestPosition(unittest.TestCase):
    @mock.patch.object(pm, "MAKER_REBATE_THETA", 0.0125)
    def test_round_trip_and_flip(self):
        p = pm.Position()
        p.apply_fill("bid", 50, 40 * C)
        p.apply_fill("bid", 50, 42 * C)
        self.assertEqual(p.pos, 100)
        self.assertAlmostEqual(p.avg, 41 * C)
        rebates = pm.MAKER_REBATE_THETA * 50 * (0.40 * 0.60 + 0.42 * 0.58)
        self.assertAlmostEqual(p.realized, rebates)
        p.apply_fill("ask", 150, 45 * C)    # sell 100 to flat (+$4), 50 more short at 45c
        self.assertEqual(p.pos, -50)
        self.assertEqual(p.avg, 45 * C)
        self.assertAlmostEqual(p.realized, rebates + 4.0 + pm.MAKER_REBATE_THETA * 150 * 0.45 * 0.55)
        self.assertAlmostEqual(p.mtm(44 * C), 0.5)

    def test_settlement(self):
        p = pm.Position(50.0, 40.0 * C, 1.0)
        p.settle(1.0)
        self.assertEqual((p.pos, p.avg), (0.0, 0.0))
        self.assertAlmostEqual(p.realized, 1.0 + 50 * 0.60)
        p = pm.Position(-50.0, 40.0 * C, 0.0)
        p.settle(1.0)
        self.assertAlmostEqual(p.realized, -30.0)

    def test_resolved_yes(self):
        m = {"status": "MARKET_STATUS_RESOLVED", "marketSides": [{"long": False, "price": "1"},
                                                                 {"long": True, "price": "0"}]}
        self.assertEqual(pm.resolved_yes(m), 0.0)
        self.assertIsNone(pm.resolved_yes({**m, "status": "MARKET_STATUS_ACTIVE"}))


class _FakeClient:
    """A small account (made-up cash): long 50 at 0.38, short 25 at 0.15."""
    def balances(self):
        return [{"currentBalance": 325.0, "buyingPower": 300.0, "marginRequirement": 25}]

    def positions(self):
        return {"sd": {"netPositionDecimal": "50.0000", "avgPx": {"value": "0.3800"}},
                "btc": {"netPositionDecimal": "-25.0000", "avgPx": {"value": "0.8500"}}}

    def open_orders(self):
        return []

    def balance_changes(self, limit=50):
        return []

    def book(self, slug):
        px = {"sd": ("0.3100", "0.3200"), "btc": ("0.1500", "0.1600")}[slug]
        return {"bids": [{"px": {"value": px[0]}, "qty": "100"}],
                "offers": [{"px": {"value": px[1]}, "qty": "100"}]}


class TestLiveAccounting(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.bot = pm.PolymarketIMM(cfg(status_root=tempfile.mkdtemp()), live=True,
                                    client=_FakeClient())

    def test_short_avg_is_the_yes_price(self):
        self.bot.sync_account()
        self.assertEqual(self.bot.positions["btc"].pos, -25.0)
        self.assertAlmostEqual(self.bot.positions["btc"].avg, 15 * C)
        self.assertAlmostEqual(self.bot.positions["sd"].avg, 38 * C)

    def test_equity_does_not_count_short_margin_twice(self):
        self.bot.sync_account()
        self.bot.update_equity()
        # buying power + long 50 at mid 0.315 + short 25 valued as NO at 1 - 0.155
        self.assertAlmostEqual(self.bot.equity, 300.0 + 50 * 0.315 + 25 * 0.845, places=4)


def _flow(kind, amount, status, ts):
    return {"type": f"ACTIVITY_TYPE_{kind}",
            "accountBalanceChange": {"status": f"ACCOUNT_BALANCE_CHANGE_STATUS_{status}",
                                     "amount": {"value": str(amount)}, "createTime": ts}}


class TestDeposits(unittest.TestCase):
    def test_net_flows(self):
        since = datetime(2026, 10, 4, 22, 5, tzinfo=timezone.utc)
        acts = [_flow("ACCOUNT_DEPOSIT", 700, "PENDING", "2026-10-04T23:42:44.450581083Z"),
                _flow("ACCOUNT_DEPOSIT", 900, "PENDING", "2026-10-04T19:46:11.113539953Z"),
                _flow("ACCOUNT_DEPOSIT", 1000, "REJECTED", "2026-10-04T23:45:00Z"),
                _flow("ACCOUNT_WITHDRAWAL", 100, "COMPLETED", "2026-10-04T23:50:00Z")]
        self.assertEqual(pm.net_flows(acts, since), 600.0)

    def test_a_deposit_is_not_pnl(self):
        # live 10/4: a deposit read as a gain
        import json, os, tempfile

        class Client(_FakeClient):
            def balances(self):
                return [{"currentBalance": 985.0, "marginRequirement": 0}]

            def positions(self):
                return {}

            def balance_changes(self, limit=50):
                return [_flow("ACCOUNT_DEPOSIT", 700, "PENDING", "2026-10-04T23:42:44.450581083Z")]

        bot = pm.PolymarketIMM(cfg(status_root=tempfile.mkdtemp()), live=True, client=Client())
        with open(os.path.join(bot.dir, "day_anchor.json"), "w") as f:
            json.dump({"day": bot._et_day(), "anchor": 300.0, "ts": "2026-10-04T22:05:00+00:00"}, f)
        bot.update_equity()
        self.assertAlmostEqual(bot.day_pnl(), 985.0 - 300.0 - 700)


def fair(p, band=0.03, event="E"):
    return pf.Fair(p, band, "twin", event, time.time())


class TestFairQuotes(unittest.TestCase):
    BIDS = [(40 * C, 900.0), (39 * C, 900.0), (38 * C, 900.0)]
    ASKS = [(43 * C, 900.0), (44 * C, 900.0), (45 * C, 900.0)]

    def quotes(self, f, **kw):
        c = cfg(fair_gate=True, levels=((0, 50.0),), **kw)
        q = pm.build_quotes(self.BIDS, self.ASKS, C, 1.0, c.levels, 1500, 0.0, c, fair=f)
        return {x.side: x.price // C for x in q}

    def test_no_fair_no_quote(self):
        self.assertEqual(self.quotes(None), {})

    def test_a_fair_inside_the_book_joins_both_sides(self):
        self.assertEqual(self.quotes(fair(0.415)), {"bid": 40, "ask": 43})

    def test_a_book_far_from_the_fair_is_left_alone(self):
        self.assertEqual(self.quotes(fair(0.45)), {})             # middle 41.5, band 3c
        self.assertEqual(self.quotes(fair(0.45, band=0.04)), {"bid": 40})

    def test_where_they_disagree_only_the_better_side(self):
        def at(f, edge=0.10, halted=frozenset(), pos=0.0, times=1):       # middle 41.5
            c = cfg(fair_gate=True, levels=((0, 50.0),))
            q = pm.build_quotes(self.BIDS, self.ASKS, C, 1.0, c.levels, 1500, pos, c, halted, f, times=times, edge_max=edge)
            return {x.side: (x.price // C, x.size) for x in q}
        self.assertEqual(at(fair(0.36)), {"ask": (43, 50.0)})                   # 5.5c over the fair: sell
        self.assertEqual(at(fair(0.47)), {"bid": (40, 50.0)})                   # 5.5c under it: buy
        self.assertEqual((at(fair(0.316)), at(fair(0.514))), ({"ask": (43, 50.0)}, {"bid": (40, 50.0)}))       # 9.9c
        self.assertEqual((at(fair(0.31)), at(fair(0.52))), ({}, {}))            # 10.5c: nobody
        self.assertEqual((at(fair(0.47), edge=0.0), at(fair(0.47), edge=0.05)), ({}, {}))
        self.assertEqual(at(fair(0.40)), {"bid": (40, 50.0), "ask": (43, 50.0)})         # in the band, as before
        self.assertEqual(at(fair(0.47), halted=frozenset({"bid"})), {})         # a hold on that side holds
        self.assertEqual(at(fair(0.36), pos=-100.0), {})                        # and so does the position cap
        self.assertEqual(at(fair(0.36), pos=50.0), {"ask": (43, 50.0)})         # what is held goes out that way
        self.assertEqual(at(fair(0.36), times=3), {"ask": (43, 50.0)})          # the day's size overnight
        self.assertEqual(at(fair(0.40), times=3), {"bid": (40, 150.0), "ask": (43, 150.0)})
        self.assertEqual(at(replace(fair(0.36), source="book")), {})            # its own price: no second opinion

    def test_a_limit_one_way_rests_that_side_alone_and_needs_no_other_side_in_the_book(self):
        """A coin strike past the end of Kalshi's ladder (Jack 2027-01-02: "theze should quote"): "$28,000
        or above" has bids at 97c and no offer anywhere under a dollar."""
        floor = replace(fair(0.98), slack=-0.01, min_ask=1.0)           # worth at least 98c
        top = replace(fair(0.01), slack=-0.01, max_bid=0.0)             # worth at most 1c
        self.assertEqual((floor.one_way, top.one_way, fair(0.5).one_way, replace(top, source="book").one_way), ("bid", "ask", "", ""))

        def at(f, bids, asks, **kw):
            c = cfg(fair_gate=True, levels=((0, 100.0),), **kw)
            return [(x.side, x.price // C, x.size) for x in pm.build_quotes(bids, asks, C, 1.0, c.levels, 1500, 0.0, c, fair=f)]
        bids, asks = [(98 * C, 0.03), (97 * C, 5000.0)], [(2 * C, 0.03), (3 * C, 5000.0)]
        self.assertEqual(at(floor, bids, []), [("bid", 97, 50.0)])                  # past the dust; half size, the long-shot side
        self.assertEqual(at(floor, bids, [(99 * C, 7000.0)]), [("bid", 97, 50.0)])  # an offer there is not joined
        self.assertEqual(at(top, [], asks), [("ask", 3, 50.0)])
        self.assertEqual(at(top, [(1 * C, 6000.0)], asks), [("ask", 3, 50.0)])
        self.assertEqual((at(floor, [], asks), at(top, bids, [])), ([], []))        # its own side has to be there
        self.assertEqual(at(replace(floor, p=0.96), bids, []), [])                  # Kalshi's bidders pay 96c: no bid at 97c
        self.assertEqual(at(replace(top, p=0.03), [], asks), [])                    # ... and offered at 3c there: no ask at 3c
        self.assertEqual(at(replace(top, p=0.02), [], asks), [("ask", 3, 50.0)])
        self.assertEqual(at(fair(0.98), bids, []), [])                              # any other fair: a one-sided book is left alone
        self.assertEqual(at(None, bids, []), [])

    def test_no_bid_above_the_fair_and_no_ask_below_it(self):
        self.assertEqual(self.quotes(fair(0.395)), {"bid": 39, "ask": 43})      # one tick back
        self.assertEqual(self.quotes(fair(0.385)), {"ask": 43})                 # two is too far
        self.assertEqual(self.quotes(fair(0.435)), {"bid": 40, "ask": 44})
        self.assertEqual(pm.fair_side("bid", 40 * C, C, 0.385, 2), 38 * C)
        self.assertEqual(pm.fair_side("bid", 40 * C, C, 0.40, 1), 40 * C)       # at the fair is fine

    def test_slack_lets_a_side_past_the_fair_by_that_much(self):
        def at(p, slack=0.01, tick=10):          # 40.0c / 41.5c, 0.1c ticks
            c = cfg(fair_gate=True, levels=((0, 50.0),))
            f = pf.Fair(p, 0.03, "twin", "E", time.time(), slack)
            bids, asks = [(4000, 900.0), (3990, 900.0)], [(4150, 900.0), (4160, 900.0)]
            q = pm.build_quotes(bids, asks, tick, 1.0, c.levels, 1500, 0.0, c, fair=f)
            return {x.side: x.price for x in q}
        self.assertEqual(at(0.395), {"bid": 4000, "ask": 4150})             # 0.5c past, both sides stay
        self.assertEqual(at(0.395, slack=0.0), {"ask": 4150})
        self.assertEqual(at(0.390), {"bid": 4000, "ask": 4150})             # 1c past is the limit
        self.assertEqual(at(0.389), {"bid": 3990, "ask": 4150})             # one tick back from it
        self.assertEqual(at(0.388), {"ask": 4150})
        self.assertEqual(at(0.425), {"bid": 4000, "ask": 4150})             # the ask the same way
        self.assertEqual(at(0.4275), {"bid": 4000})
        self.assertEqual(at(0.375), {})                                     # the 3c band has no slack
        self.assertEqual(at(0.41, slack=-0.01), {"bid": 4000})              # below zero a side stays 1c inside it
        self.assertEqual(at(0.409, slack=-0.01), {"bid": 3990})
        self.assertEqual(at(0.405, slack=-0.01), {"ask": 4150})

    def test_octobers_bot_ignores_fairs(self):
        c = cfg(levels=((0, 50.0),))
        q = pm.build_quotes(self.BIDS, self.ASKS, C, 1.0, c.levels, 1500, 0.0, c, fair=fair(0.9))
        self.assertEqual(len(q), 2)


DEM, REP = "ewc-usp-party-2028-11-07-dem", "ewc-usp-party-2028-11-07-rep"
FED = "rdc-usfed-fomc-2098-01-27-"


class _Fairs:
    """A FairBook with the answers written in."""
    stream = None

    def __init__(self, p):
        self.p, self.changes, self.titles, self.passes, self.offered, self.had = dict(p), 0, {}, 0, [], {}
        self.own, self.alone, self.books = pm.pf.po.OwnBook(), set(), []

    def offer(self, slugs):
        self.offered = sorted(slugs)

    def board(self, rows, sports):
        self.listed = sorted(r["marketSlug"] for r in rows), sports

    def get(self, slug, now=None):
        return fair(self.p[slug]) if slug in self.p else None

    def lately(self, slug, now=None, young=False):
        return self.get(slug) or (fair(self.had[slug]) if slug in self.had else None)

    def follows(self, slug, now=None):
        return slug in self.alone

    def saw(self, slug, bids, offers, now):
        self.books.append(slug)

    def aside(self, slug):
        return None

    def set_markets(self, titles, questions=None):
        self.titles = dict(titles)

    def refresh(self):
        self.passes += 1

    def tick(self, own=dict, quoted=()):
        self.ours, self.quoted = own(), quoted

    def summary(self):
        return {"with_fair": {"twin": len(self.p)}, "without": {}}

    def dump(self):
        return {"p": self.p}

    def load(self, was):
        self.p = was["p"]

    def stop(self):
        pass


class _Exchange:
    """A paper exchange: every market has the same 40/42 book unless told otherwise."""
    def __init__(self, slugs, question=None):
        self.rows = [{"marketSlug": s, "category": "POL", "timePeriods": [{
            "programId": "p", "period": "daily_event", "programType": "liquidityProgram", "status": "active",
            "rewardPool": 100.0, "targetSize": 1000, "discountFactor": 0.3}]} for s in slugs]
        self.question = question or {}
        self.books, self.markets, self.fail = {}, {}, None
        self.reads = []

    def incentives(self, keep=None, symbols=None):
        return [r for r in self.rows if (keep is None or keep(r)) and (symbols is None or r["marketSlug"] in symbols)]

    def market(self, slug):
        return self.markets.get(slug) or {
            "orderPriceMinTickSize": "0.01", "minimumTradeQty": "1",
            "question": self.question.get(slug, slug), "title": "Someone " + slug[-3:]}

    def book(self, slug):
        self.reads.append(slug)
        if self.fail:
            raise PolymarketUSError(self.fail, "down", "GET", slug)
        return self.books.get(slug) or book(40, 42)


def book(bid, ask, shares=0, dollars=0.0, last=None, state="MARKET_STATE_OPEN"):
    md = {"state": state, "bids": [{"px": {"value": f"{(bid - i) / 100:.2f}"}, "qty": "900"} for i in range(3)],
          "offers": [{"px": {"value": f"{(ask + i) / 100:.2f}"}, "qty": "900"} for i in range(3)],
          "stats": {"sharesTraded": str(shares), "notionalTraded": {"value": str(dollars)}}}
    if last is not None:
        md["stats"]["lastTradePx"] = {"value": f"{last / 100:.2f}"}
    return md


class TestFairRun(unittest.TestCase):
    """The fair test's bot against a fake exchange, one cycle at a time."""

    def setUp(self):
        quiet = mock.patch.object(pm, "log")
        quiet.start()
        self.addCleanup(quiet.stop)

    def bot(self, slugs, p=None, root=None, question=None, **kw):
        c = cfg(status_root=root or tempfile.mkdtemp(), name="fair-test", fair_gate=True, keep_state=True,
                levels=((0, 50.0),), max_per_event=12, max_markets=100, budget=1000.0, daily_loss=50.0,
                min_period_income=0.0, book_threads=4, row_s=300.0, **kw)
        self.x = _Exchange(slugs, question)
        self.f = _Fairs(p if p is not None else {s: 0.41 for s in slugs})
        return pm.PolymarketIMM(c, live=False, client=self.x, fairs=self.f)

    def rows(self, bot, name):
        out = []
        for f in sorted(os.listdir(bot.dir)):
            if f.startswith(name + "_"):
                with open(os.path.join(bot.dir, f), encoding="utf-8") as fh:
                    out += [json.loads(x) for x in fh]
        return out

    def test_only_markets_with_a_fair_are_read_and_quoted(self):
        other = "cbbc-duke-unc"
        bot = self.bot([DEM, REP, other], {DEM: 0.41, other: 0.41})
        bot.cycle()
        self.assertEqual(list(bot.selected), [DEM])
        self.assertEqual(set(self.x.reads), {DEM})
        self.assertEqual(set(self.f.titles), {DEM, REP})           # both are worth a fair
        self.assertIn(other, self.f.offered)                       # the matcher may find it one
        self.assertEqual({(o.side, o.price) for o in bot.orders.values()}, {("bid", 40 * C), ("ask", 42 * C)})
        self.assertEqual({o.ahead for o in bot.orders.values()}, {900.0})
        self.assertTrue(bot.dir.endswith(os.path.join("fair-test", "paper")))
        # the fair goes away: so do the orders
        del self.f.p[DEM]
        bot.cycle()
        self.assertEqual(self.f.quoted, [DEM])                     # what is quoted is read before it is quoted again
        self.assertEqual(bot.orders, {})

    def test_a_fair_missing_for_a_moment_does_not_cost_a_place(self):
        bot = self.bot([DEM, REP], {DEM: 0.41})
        self.f.had = {REP: 0.41}
        bot.cycle()
        self.assertEqual(set(bot.selected), {DEM, REP})
        self.assertEqual({o.slug for o in bot.orders.values()}, {DEM})           # picked, not quoted
        self.f.p[REP] = 0.41
        bot.cycle()
        self.assertEqual({o.slug for o in bot.orders.values()}, {DEM, REP})      # at the first pass that has it

    def test_the_board_gets_every_market_outside_sport(self):
        kpi, game, over = "kpic-googl-fy27capexg-2099-03-01-above-275b", "cbbc-duke-unc", "cpc-btc-1h"
        bot = self.bot([DEM, kpi, game, over], {DEM: 0.41})
        for r in self.x.rows:
            r["category"] = {kpi: "FIN", game: "SPR", over: ""}.get(r["marketSlug"], "POL")
        bot.cycle()
        self.assertEqual(self.f.listed, ([DEM, kpi], 1))
        self.assertEqual((list(bot.selected), set(self.x.reads)), ([DEM], {DEM}))     # listing one does not read or quote it

    def test_a_season_is_quoted_and_its_pool_split_over_the_event(self):
        """In sport the question is the player's name, so it does not say who shares a pool."""
        goals = [f"aachc-nhl-plrgoals40-2099-04-10-{x}" for x in ("artpan", "adrkem", "conmcd")]
        points = "aachc-nhl-plrpts100-2099-04-10-artpan"
        bot = self.bot([*goals, points, "tec-nhl-cup-2099-06-30-fla"], dict.fromkeys(goals, 0.41), question={s: s for s in goals})
        for r in self.x.rows:
            r["category"] = "SPR"
        bot.cycle()
        self.assertEqual(set(bot.selected), set(goals))
        self.assertEqual({s: c.slices[0].group_n for s, c in bot.universe.items()}, {**dict.fromkeys(goals, 3), points: 1})
        self.assertEqual(self.f.listed[1], 1)                       # the cup alone is left out

    def test_the_pool_is_split_over_the_markets_sharing_a_question(self):
        slugs = [FED + x for x in ("cut25", "cut50", "nochng")]
        bot = self.bot(slugs, question={slugs[0]: "a", slugs[1]: "a", slugs[2]: "b"})
        bot.cycle()
        n = {s: bot.universe[s].slices[0].group_n for s in slugs}
        self.assertEqual(n, {slugs[0]: 2, slugs[1]: 2, slugs[2]: 1})

    def test_a_new_event_is_quoted_and_its_pool_split_over_all_its_markets(self):
        ann, bo, cy = (f"oscw-2099-03-14-{x}" for x in "abc")
        q = "Oscar Winner: Best Actor"
        bot = self.bot([DEM, ann, bo, cy], question={ann: q, bo: q, cy: q})
        bot.cycle()
        self.assertEqual((list(bot.selected), self.f.passes), ([DEM], 1))
        self.assertEqual(self.f.offered, [DEM, ann, bo, cy])        # FairBook.offer drops what a rule covers
        self.addCleanup(pf.use_pairs, {}, {})
        found = lambda x: {"event": "KXOSCARACTO-99", "ticker": "KXOSCARACTO-99-" + x, "me": True, "dir": 1,     # noqa: E731
                           "bets": ["person:" + x], "question": q, "dark": []}
        pf.use_pairs({ann: found("A"), bo: found("B")}, {cy: q})
        self.f.changes = 1
        bot.cycle()
        bot._refresher.join(10)
        bot.cycle()
        self.assertEqual(set(bot.selected), {DEM, ann, bo})
        self.assertEqual({s: c.slices[0].group_n for s, c in bot.universe.items()}, {DEM: 1, ann: 3, bo: 3})
        self.assertNotIn(cy, self.x.reads)                          # counted, never read
        self.assertEqual(self.f.passes, 2)                          # their Kalshi prices came with the ranking
        self.assertEqual({o.slug for o in bot.orders.values()}, {DEM, ann, bo})

    def test_a_kind_rests_its_own_size(self):
        fed, sizes_100 = FED + "cut25", {"election": 100.0}
        sizes = lambda b: {(o.slug, o.side): o.remaining for o in b.orders.values()}     # noqa: E731
        bot = self.bot([DEM, fed], sizes=sizes_100)
        bot.cycle()
        self.assertEqual(sizes(bot), {(DEM, "bid"): 100.0, (DEM, "ask"): 100.0, (fed, "bid"): 50.0, (fed, "ask"): 50.0})
        for held, bid in ((30.0, 70.0), (60.0, 40.0), (100.0, None)):       # never past pos_cap
            bot = self.bot([DEM], sizes=sizes_100)
            bot.positions[DEM] = pm.Position(held, 40.0 * C)
            bot.cycle()
            self.assertEqual((sizes(bot).get((DEM, "bid")), sizes(bot)[DEM, "ask"]), (bid, 100.0), held)
        bot = self.bot([DEM], p={DEM: 0.15}, sizes=sizes_100)               # a long shot's ask is half
        self.x.books[DEM] = book(14, 16)
        bot.cycle()
        self.assertEqual(sizes(bot), {(DEM, "bid"): 100.0, (DEM, "ask"): 50.0})
        bot = self.bot([DEM, fed], sizes={"us_data": 100.0})
        bot.cycle()
        self.assertEqual(sizes(bot), {(DEM, "bid"): 50.0, (DEM, "ask"): 50.0, (fed, "bid"): 100.0, (fed, "ask"): 100.0})
        bot = self.bot([DEM])
        bot.cycle()
        self.assertEqual(set(sizes(bot).values()), {50.0})

    def night_bot(self, slugs, **kw):
        kw = {"rest_share": 0.1, "pos_cap": 100.0, "night_hours": (0, 24), "night_times": (3, 3), **kw}
        return self.bot(slugs, **kw)

    def test_overnight_a_market_rests_and_holds_more(self):
        sizes = lambda b: tuple(sum(o.remaining for o in b.orders.values() if o.side == s) for s in ("bid", "ask"))  # noqa: E731
        for held, want, by_day in ((0.0, (150.0, 150.0), (50.0, 50.0)), (120.0, (150.0, 150.0), (0, 50.0)),
                                   (160.0, (75.0, 150.0), (0, 50.0)), (300.0, (0, 150.0), (0, 50.0))):
            bot = self.night_bot([DEM])
            bot.positions[DEM] = pm.Position(held, 40.0 * C)
            bot.cycle()
            self.assertEqual((sizes(bot), bot.selected[DEM].times), (want, 3), held)
            self.assertEqual((bot._risk_status(0)["night"], bot._market_status(DEM, 0)["times"]), (3, 3))
            bot.cfg.night_hours = (0, 0)                 # 9:00: back to the day's size, before the new ranking
            bot.cycle()
            self.assertEqual((sizes(bot), bot._market_status(DEM, 0)["times"]), (by_day, 1), held)

    def test_overnight_the_best_next_dollar_goes_first(self):
        fed = FED + "cut25"
        times = lambda b: {s: x.times for s, x in b.compute_selection(datetime.now(timezone.utc))[1].items()}   # noqa: E731
        # each day's size reserves $29 (50 asks at 42c); DEM's book is thinner, so the next 50 earn more there
        for budget, want in ((1000.0, (3, 3)), (100.0, (2, 1)), (125.0, (3, 1)), (60.0, (1, 1))):
            bot = self.night_bot([DEM, fed])
            bot.cfg.budget = budget
            self.x.books[DEM] = book(40, 42)
            for side in ("bids", "offers"):
                self.x.books[DEM][side][0]["qty"] = "300"
            self.assertEqual(times(bot), dict(zip((DEM, fed), want)), budget)
        bot = self.night_bot([DEM, fed], night_budget=1000.0)
        bot.cfg.budget = 60.0
        self.assertEqual(times(bot), {DEM: 3, fed: 3})
        self.assertEqual((bot.cfg.budget_at(3), bot.cfg.budget_at(1)), (1000.0, 60.0))
        # a full fill of the bigger order has to fit the shared limit: 2 x $29 of $65, not 3 x
        bot = self.night_bot([DEM, fed], group_caps={"release": 65.0})
        self.assertEqual(times(bot), {DEM: 3, fed: 2})

    def test_overnight_a_limit_that_fills_up_leaves_the_day_s_size(self):
        cut, hike = FED + "cut25", FED + "hike50"
        bot = self.night_bot([cut], group_caps={"release": 100.0})
        bot.cycle()
        self.assertEqual({o.remaining for o in bot.orders.values()}, {150.0})
        bot.positions[hike] = pm.Position(100.0, 50.0 * C)            # $50 of the $100, held in the same release
        bot.cycle()
        self.assertEqual({o.remaining for o in bot.orders.values()}, {50.0})
        self.assertEqual(len(bot.orders), 2)

    def test_overnight_weather_keeps_its_evening_size(self):
        bot = self.night_bot([DEM, WX])
        bot.cycle()
        self.assertEqual({s: x.times for s, x in bot.selected.items()}, {DEM: 3, WX: 1})
        self.assertEqual({o.remaining for o in bot.orders.values() if o.slug == WX}, {50.0})

    def test_overnight_coins_keep_their_days_size(self):
        coin = "cpc-btc-above-wk-2099-01-09-50000"
        bot = self.night_bot([DEM, coin])
        bot.cycle()
        self.assertEqual({s: x.times for s, x in bot.selected.items()}, {DEM: 3, coin: 1})

    def own_bot(self, slugs, make=None, **kw):
        """The real FairBook, for markets on Polymarket's own price; Kalshi lists nothing."""
        bot = (make or self.bot)(slugs, p={}, **kw)
        bot.fairs = pf.FairBook(tempfile.mkdtemp(), lambda s: None, kalshi=lambda path, params: {"markets": [], "orderbooks": []},
                                spawn=lambda *a, **k: mock.Mock(poll=lambda: None))
        return bot

    def followed(self, bot, *slugs):
        now = time.time()
        bot.fairs.own.rows.update({s: [0.41, now - 1800, now - 60, True, None] for s in slugs})

    def rank(self, bot):
        self.x.reads.clear()
        picks = bot.compute_selection(datetime.now(timezone.utc))[1]
        return sorted(picks), sorted(self.x.reads)

    def test_a_market_on_its_own_price_is_followed_before_it_is_quoted(self):
        ship, kpi, wide = "stsc-suez-week-2099-01-10-gt40", "kpic-googl-fy27capexg-2099-03-01-above-275b", "stsc-suez-week-2099-01-10-gt50"
        bot = self.own_bot([ship, kpi, wide])
        self.x.books[wide] = book(30, 45)
        bot.cycle()
        self.assertEqual((dict(bot.selected), bot.orders, sorted(self.x.reads)), ({}, {}, [ship, wide]))       # guidance is not read
        self.assertEqual((list(bot.fairs.own.rows), list(bot.fairs.own.dull)), ([ship], [wide]))
        self.assertEqual(self.rank(bot), ([], [ship]))            # half an hour on: the wide book is left alone for two
        bot.fairs.own.rows[ship][1] -= 1800
        self.assertEqual(self.rank(bot), ([ship], [ship]))
        bot.fairs.own.dull[wide] -= pm.pf.po.DULL_S
        self.assertEqual(self.rank(bot), ([ship], [ship, wide]))
        self.x.books[ship] = book(50, 52)                         # it jumped: out until it has stood there two hours
        for later in (0, 1800, 1800, 1700):                       # ... and read all the while, as it would pay
            bot.fairs.own.rows[ship][2] -= later
            if later:
                was, since = bot.fairs.own.rows[ship][4]
                bot.fairs.own.rows[ship][4] = (was, since - later)
            self.assertEqual((self.rank(bot), ship in bot.fairs.own.dull), (([], [ship]), False), later)
        bot.fairs.calm_off = True                                 # without that rule it is left alone, as the wide one is
        self.assertEqual((self.rank(bot), ship in bot.fairs.own.dull), (([], [ship]), True))
        bot.fairs.calm_off = False
        bot.fairs.own.dull.clear()
        was, since = bot.fairs.own.rows[ship][4]
        bot.fairs.own.rows[ship][4] = (was, since - 2300)
        self.assertEqual(self.rank(bot)[0], [ship])
        self.assertAlmostEqual(bot.fairs.get(ship).p, 0.51)

    def test_a_market_on_its_own_price_rests_fifty_a_side_day_and_night(self):
        ship, ski, dem = "stsc-suez-week-2099-01-10-gt40", "skistc-vail-2099-01-15-100in", "ussewc-mn-2099-11-02-dem"
        bot = self.own_bot([ship, ski, dem], self.night_bot, sizes={"election": 100.0, "snow": 100.0})
        now = datetime.now(timezone.utc)
        pf.write_json(os.path.join(bot.fairs.root, "ski.json"), {"generated_at": now.isoformat(), "markets": {}, "out": {"skistc-vail-2099-01-15": "gauge report is late"}})
        self.followed(bot, ship, ski, dem)
        bot.cycle()
        self.assertEqual({(s, x.times) for s, x in bot.selected.items()}, {(ship, 1), (ski, 1), (dem, 1)})
        self.assertEqual({(o.slug, o.side, o.price, o.remaining) for o in bot.orders.values()},
                         {(s, side, px * C, 50.0) for s in (ship, ski, dem) for side, px in (("bid", 40), ("ask", 42))})
        self.assertEqual({s: tuple(bot._market_status(s, 0)[k] for k in ("fair", "source", "family")) for s in bot.selected},
                         {ship: (0.41, "book", "ships"), ski: (0.41, "book", "ski"), dem: (0.41, "book", "elections")})
        self.x.books[ship] = book(46, 48)                         # 6c up between two passes: gone at once
        bot.cycle()
        self.assertEqual({o.slug for o in bot.orders.values()}, {ski, dem})
        bot.book_fill(dem, "bid", 5.0, 40 * C, "test")
        self.assertEqual([(r["fair"], r["fair_from"]) for r in self.rows(bot, "fills") if r["slug"] == dem], [(0.41, "book")])
        with mock.patch.object(bot.fairs, "get", return_value=None), \
                mock.patch.object(bot.fairs, "lately", return_value=pf.Fair(0.4, 0.03, "twin", "e", 0.0)):
            bot.book_fill(dem, "bid", 5.0, 40 * C, "test 2")      # the trade made Kalshi's book too thin a moment ago
        self.assertEqual([(r["fair"], r["fair_from"]) for r in self.rows(bot, "fills") if r["slug"] == dem][1:], [(0.4, "twin")])

    def test_a_yield_rests_fifty_a_side_day_and_night(self):
        y10, dem = "tenyc-10yr-day-01-09-2099-gte5pt00", "ussewc-mn-2099-11-02-dem"
        bot = self.own_bot([y10, dem], self.night_bot, sizes={"us_data": 100.0, "election": 100.0}, edge_max=0.10)
        self.followed(bot, dem)
        p = 0.43
        bot.fairs.yields = mock.Mock(price=lambda slug, now, steady=False: (p, now.timestamp(), ""))
        rests = lambda: {(o.side, o.price, o.remaining) for o in bot.orders.values() if o.slug == y10}  # noqa: E731
        bot.cycle()
        self.assertEqual((bot.selected[y10].times, rests()), (1, {("bid", 40 * C, 50.0), ("ask", 43 * C, 50.0)}))
        self.assertEqual(tuple(bot._market_status(y10, 0)[k] for k in ("fair", "source", "family")), (0.43, "yield", "yields"))
        for p, want in ((0.47, {("bid", 40 * C, 50.0)}), (0.55, set()), (0.34, {("ask", 42 * C, 50.0)})):         # the book: 40 / 42
            bot.cycle()
            self.assertEqual(rests(), want, p)

    def test_the_switches_of_the_fairs(self):
        c = cfg(status_root=tempfile.mkdtemp(), name="fair-test", fair_gate=True)
        fairs = pm.PolymarketIMM(c, live=False, client=_Exchange([DEM], None)).fairs
        for part, name in (("yields", "treasury_off.txt"), ("homes", "zillow_off.txt"), ("crypto", "crypto_off.txt"), ("figures", "figures_off.txt"), ("coins", "coin_each_off.txt"), ("ends", "coin_ends_off.txt")):
            self.assertEqual(getattr(fairs, part + "_off_file"), os.path.join(c.status_root, c.name, name))

    def test_who_runs_in_2028_is_not_quoted(self):
        """Jack 2027-01-01: "Don't quote single person markets eg "newsom will announce a presidential run""."""
        run, by, ship = "cranc-uspres28-12-31-2098-marrub", "cranc-uspres28-marrub-2099-03-31", "stsc-suez-week-2099-01-10-gt40"
        bot = self.own_bot([run, by, ship])
        self.followed(bot, run, by, ship)
        bot.cycle()
        self.assertEqual({(o.slug, o.side) for o in bot.orders.values()}, {(ship, "bid"), (ship, "ask")})

    def test_a_night_market_is_read_before_its_hours_and_rests_in_them(self):
        eps, wide = "kpic-nvda-q4eps-2099-02-24-above-2pt1", "kpic-nvda-q4eps-2099-02-24-above-2pt5"
        bot = self.own_bot([eps, wide])
        self.x.books[wide] = book(30, 45)
        hours = lambda h: mock.patch.multiple(pm.pf.po, NIGHTS_UNTIL=date(2099, 1, 1), NIGHT_END_H=h)       # noqa: E731
        with hours(0), mock.patch.object(pm.pf.po, "FOLLOW_AHEAD", timedelta(0)):      # by day
            self.assertEqual(self.rank(bot), ([], []))
        with hours(0), mock.patch.object(bot.fairs, "follows", return_value=True):     # the hour before
            self.assertEqual(self.rank(bot), ([], [eps, wide]))
            self.assertEqual((list(bot.fairs.own.rows), bot.fairs.own.dull), ([eps], {}))        # not quoted yet says nothing about its pay
        bot.fairs.own.rows[eps][1] -= 1800
        with hours(24):
            self.assertEqual(self.rank(bot), ([eps], [eps, wide]))
            self.assertEqual(list(bot.fairs.own.dull), [wide])

    def test_a_ranking_reads_so_many_markets_on_their_own_price(self):
        ships = [f"stsc-suez-week-2099-01-10-gt{n}" for n in (10, 20, 30, 40, 50)]
        bot = self.own_bot(ships)
        for r, pool in zip(self.x.rows, (10, 20, 30, 40, 50)):
            r["timePeriods"][0]["rewardPool"] = float(pool)
        with mock.patch.object(pm, "FOLLOW_BOOKS", 2):
            self.assertEqual(self.rank(bot)[1], ships[3:])        # the best paid first
            self.assertEqual(self.rank(bot)[1], ships[1:])        # ... those again, and two more
            for s in ships[1:]:
                self.x.books[s] = book(20, 60)
            self.assertEqual(self.rank(bot)[1], ships)            # nothing to rest at four of them now
            self.assertEqual(self.rank(bot)[1], ships[:1])
            for s, t in zip(ships[1:], (4, 3, 2, 1)):
                bot.fairs.own.dull[s] -= pm.pf.po.DULL_S + t
            self.assertEqual(self.rank(bot)[1], ships[:3])        # two whose last look is the longest ago

    def test_with_no_limit_a_ranking_reads_every_one_every_time(self):
        """Jack 2027-01-01, of what a ranking left unread: "fix"."""
        ships = [f"stsc-suez-week-2099-01-10-gt{n}" for n in (10, 20, 30, 40, 50)]
        bot = self.own_bot(ships)
        bot.cfg.follow_books, bot.cfg.dull_s = pm.NO_LIMIT, 0.0
        with mock.patch.object(pm, "FOLLOW_BOOKS", 2):
            self.assertEqual(self.rank(bot)[1], ships)            # not the two best paid only
            for s in ships[1:]:
                self.x.books[s] = book(20, 60)
            self.assertEqual(self.rank(bot)[1], ships)
            self.assertEqual(sorted(bot.fairs.own.dull), ships[1:])
            self.assertEqual(self.rank(bot)[1], ships)            # nothing to rest there, and read again all the same
        c = pm.Config.fair_test()
        self.assertEqual((c.candidate_books, c.follow_books, c.dull_s), (pm.NO_LIMIT, pm.NO_LIMIT, 0.0))

    def test_an_evening_s_pool_counts_for_its_six_hours(self):
        bot = self.bot([DEM, WX], day_of_programs="^weather_daily_", standdown_min=0.0)
        tp = self.x.rows[1]["timePeriods"][0]
        tp.update(programId="weather_daily_high_temperature_1", period="day_of")
        self.x.rows[1]["eventStartTime"] = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        bot.cycle()
        rate = dict(bot.est_rates)
        self.assertAlmostEqual(rate[WX], 4 * rate[DEM], places=9)                   # the same $100, in a quarter of the day
        bot.write_status()
        st = pf.read_json(os.path.join(bot.dir, "status.json"))
        self.assertAlmostEqual(st["est_rate_day"], 2 * rate[DEM] * 86400, places=2)
        self.assertEqual([m["est_day"] for m in st["markets"]], [round(rate[DEM] * 86400, 3)] * 2)
        self.assertEqual(len({r["est_day"] for r in self.rows(bot, "selection")[-1]["chosen"]}), 1)

    def test_a_weather_evening_starts_and_ends_with_a_ranking(self):
        bot = self.bot([DEM])
        bot.cycle()
        for paying in (frozenset({1}), frozenset({1, 2}), frozenset()):
            with mock.patch.object(pf, "weather_paying", lambda slugs, now, p=paying: p):
                bot.cycle()
                self.assertIsNotNone(bot._refresher)
                bot._refresher.join(10)
                bot.cycle()
                bot._refresher = None
                bot.cycle()
                self.assertIsNone(bot._refresher)

    def test_the_night_starts_and_ends_with_a_ranking(self):
        bot = self.night_bot([DEM], night_hours=(0, 0))
        bot.cycle()
        bot.cycle()
        self.assertIsNone(bot._refresher)
        for hours, times in (((0, 24), 3), ((0, 0), 1)):
            bot.cfg.night_hours = hours
            bot.cycle()
            bot._refresher.join(10)
            bot.cycle()
            self.assertEqual(bot.selected[DEM].times, times)
            bot._refresher = None
            bot.cycle()
            self.assertIsNone(bot._refresher)

    def test_group_caps_count_what_is_held_too(self):
        slugs = [FED + x for x in ("cut25", "cut50", "nochng")]
        # each market reserves $29 (50 asks at 42c)
        bot = self.bot(slugs, group_caps={"release": 60.0})
        self.assertEqual(len(bot.compute_selection(datetime.now(timezone.utc))[1]), 2)
        bot = self.bot(slugs, group_caps={"release": 60.0})
        bot.positions[FED + "hike50"] = pm.Position(100.0, 35.0 * C)
        self.assertEqual(len(bot.compute_selection(datetime.now(timezone.utc))[1]), 0)
        bot = self.bot(slugs, group_caps={"person": 10.0})
        self.assertEqual(len(bot.compute_selection(datetime.now(timezone.utc))[1]), 3)
        # states share one, whichever state or party
        states = [f"pvwc-usp-{x}-2028-11-07-{p}" for x in ("pa", "tx") for p in ("dem", "rep")]
        bot = self.bot(states, group_caps={"party": 60.0, "person": 10.0})
        self.assertEqual(len(bot.compute_selection(datetime.now(timezone.utc))[1]), 2)

    def test_the_better_side_and_its_switch(self):
        bot = self.bot([DEM, REP], {DEM: 0.41, REP: 0.35}, edge_max=0.10)         # both books: 40 / 42
        sides = lambda: {(o.slug, o.side) for o in bot.orders.values()}          # noqa: E731
        bot.cycle()
        self.assertEqual(sides(), {(DEM, "bid"), (DEM, "ask"), (REP, "ask")})
        off = os.path.join(bot.cfg.status_root, bot.cfg.name, pm.EDGE_OFF)
        open(off, "w").close()
        bot.cycle()
        self.assertEqual(sides(), {(DEM, "bid"), (DEM, "ask")})
        os.remove(off)
        bot.cycle()
        self.assertEqual(sides(), {(DEM, "bid"), (DEM, "ask"), (REP, "ask")})
        self.f.p[REP] = 0.41                                                     # the prices meet: both sides
        bot.cycle()
        self.assertEqual(len(sides()), 4)
        self.f.p[REP] = 0.46
        bot.cycle()
        self.assertEqual(sides(), {(DEM, "bid"), (DEM, "ask"), (REP, "bid")})
        self.f.p[REP] = 0.55
        bot.cycle()
        self.assertEqual(sides(), {(DEM, "bid"), (DEM, "ask")})

    def test_each_party_s_side_has_the_whole_limit(self):
        def ranked(slugs, off=False, **caps):                    # a market's bids need $20, its asks $29
            bot = self.bot(slugs, group_caps=caps)
            if off:
                os.makedirs(os.path.join(bot.cfg.status_root, bot.cfg.name), exist_ok=True)
                open(os.path.join(bot.cfg.status_root, bot.cfg.name, pm.LEAN_OFF), "w").close()
            bot.measure()
            return len(bot.compute_selection(datetime.now(timezone.utc))[1])
        dem, dem2, rep = "pvwc-usp-pa-2028-11-07-dem", "pvwc-usp-tx-2028-11-07-dem", "pvwc-usp-az-2028-11-07-rep"
        self.assertEqual(ranked([dem, rep], party=52.0), 2)      # one's bids and the other's asks: $49 each way
        self.assertEqual(ranked([dem, rep], off=True, party=52.0), 1)
        self.assertEqual(ranked([dem, dem2], party=52.0), 1)     # the same way twice: $58
        self.assertEqual(ranked([dem, dem2], **{"party": 52.0, "party:2028": 62.0}), 2)
        self.assertEqual(ranked([dem, dem2], **{"party": 52.0, "party:2028:rep": 62.0}), 2)
        self.assertEqual(ranked([dem, dem2], **{"party": 52.0, "party:2028:dem": 62.0}), 1)

    def test_a_shared_bet_may_have_a_limit_of_its_own(self):
        slugs = [FED + x for x in ("cut25", "cut50", "nochng")]                    # $29 each
        n = lambda **caps: len(self.bot(slugs, group_caps={k.replace("_", ":"): v for k, v in caps.items()})   # noqa: E731
                               .compute_selection(datetime.now(timezone.utc))[1])
        own = "release_2098-01-27"
        self.assertEqual([n(release=30.0), n(release=30.0, **{own: 60.0}), n(release=90.0, **{own: 30.0}), n(**{own: 30.0}),
                          n(release=30.0, **{"release_2098-01-28": 90.0})], [1, 2, 1, 1, 1])

    def test_a_new_ski_pass_reranks(self):
        bot = self.bot([DEM])
        bot.cycle()
        bot.cycle()
        self.assertIsNone(bot._refresher)
        self.f.changes = 1
        bot.cycle()
        self.assertIsNotNone(bot._refresher)
        bot._refresher.join(10)
        bot.cycle()
        self.assertEqual(list(bot.selected), [DEM])

    def test_partial_fill_then_restart(self):
        bot = self.bot([DEM])
        bot.cycle()
        for o in bot.orders.values():
            o.ahead = 0.0
        self.x.books[DEM] = book(40, 42, shares=20, dollars=8.0, last=40)
        bot.cycle()
        self.assertEqual(bot.positions[DEM].pos, 20.0)
        self.assertEqual([f["qty"] for f in self.rows(bot, "fills")], [20.0])
        self.assertEqual(bot.day_fills, 1)
        again = self.bot([DEM], root=bot.cfg.status_root)
        self.assertEqual((again.positions[DEM].pos, again.day_fills, again.marks[DEM]), (20.0, 1, 41 * C))
        self.assertEqual(again.info_cache[DEM].question, DEM)
        again.cycle()
        bot.update_equity()
        self.assertAlmostEqual(again.day_pnl(), bot.day_pnl(), places=6)       # no new day anchor

    def test_a_restart_after_midnight_still_writes_the_day(self):
        bot = self.bot([DEM])
        bot.cycle()
        bot.accrued_day, bot.day, bot.equity_anchor = 12.5, "2026-12-01", bot.equity + 4.0
        bot.fam_accrued = {"elections": 12.5}
        bot._save_state()
        again = self.bot([DEM], root=bot.cfg.status_root)
        again.cycle()
        row, = self.rows(again, "daily")
        self.assertEqual((row["day"], row["est_rewards"], row["trading_pnl"]), ("2026-12-01", 12.5, -4.0))
        self.assertEqual(row["rewards_by_family"], {"elections": 12.5})
        self.assertLess(again.accrued_day, 1.0)
        self.assertEqual(again.day, again._et_day())

    def test_what_we_hold_is_marked_and_settled(self):
        bot = self.bot([DEM])
        bot.cycle()
        bot.positions[REP] = pm.Position(50.0, 40.0 * C)
        self.x.books[REP] = book(30, 32)
        bot._held_ts = 0
        bot.cycle()
        self.assertEqual(bot.marks[REP], 31 * C)
        self.x.books[REP] = book(30, 32, state="MARKET_STATE_CLOSED")
        self.x.markets[REP] = {"status": "MARKET_STATUS_RESOLVED", "marketSides": [{"long": True, "price": "1"}]}
        bot._held_ts = 0
        bot.cycle()
        self.assertEqual((bot.positions[REP].pos, bot.positions[REP].realized), (0.0, 30.0))
        self.assertEqual(self.rows(bot, "settled")[0]["yes"], 1.0)

    def test_the_loss_stop_marks_the_day(self):
        bot = self.bot([DEM])
        bot.cycle()
        bot.positions[DEM] = pm.Position(400.0, 60.0 * C)
        bot.cycle()
        self.assertTrue(bot.day_halted)
        self.assertEqual(bot.orders, {})
        self.assertTrue(bot.day_row()["halted"])
        self.x.books[DEM] = book(20, 22)               # still marked while it sits out
        bot._held_ts = 0
        bot.cycle()
        self.assertEqual(bot.marks[DEM], 21 * C)

    def test_maintenance_is_not_uptime(self):
        bot = self.bot([DEM])
        bot.last_cycle_ts -= 10
        bot.cycle()
        up = bot.up_s
        self.assertGreater(up, 9.0)
        self.x.fail = 503
        bot.last_cycle_ts -= 10
        with self.assertRaises(PolymarketUSError):
            bot.cycle()
        self.assertEqual(bot.up_s, up)

    def test_rows_are_averaged(self):
        bot = self.bot([DEM])
        self.assertIsNone(bot._cycle_row(DEM, 1.0, 20.0, 1000.0))
        self.assertIsNone(bot._cycle_row(DEM, 1.0, 20.0, 1020.0))
        self.assertAlmostEqual(bot._cycle_row(DEM, 4.0, 20.0, 1300.0), 2.0)
        bot.cfg.row_s = 0.0
        self.assertEqual(bot._cycle_row(DEM, 4.0, 20.0, 1301.0), 4.0)

    def test_day_row_length(self):
        bot = self.bot([DEM])
        for day, hours in (("2026-12-29", 24), ("2027-03-14", 23), ("2027-11-07", 25)):
            bot.day, bot.up_s = day, hours * 3600.0 / 2
            self.assertEqual(bot.day_row()["up_share"], 0.5)


class TestFairTestProfile(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        env = mock.patch.dict(os.environ, {"PMIMM_STATUS_DIR": self.root})
        env.start()
        self.addCleanup(env.stop)

    def write(self, **kw):
        os.makedirs(os.path.join(self.root, "fair-test"), exist_ok=True)
        pf.write_json(os.path.join(self.root, "fair-test", "test.json"), kw)

    def test_dollars_come_from_the_private_file(self):
        c = pm.Config.fair_test()
        self.assertEqual((c.budget, c.fair_gate, c.name), (pm.Config().budget, True, "fair-test"))
        self.assertEqual((c.rest_share, c.levels, c.pos_cap), (1.0, ((0, 50.0),), 100.0))
        self.assertEqual(c.sizes, {"election": 100.0, "ski": 100.0, "us_data": 100.0, "awards": 100.0, "crypto": 100.0,
                                   "election_other": 150.0, "central_bank": 100.0, "sports": 100.0})
        self.assertEqual((c.bands, c.mid_band), ({"election": (0.0, 1.0)}, (0.05, 0.95)))      # votes at any price with a book of two sides
        self.assertEqual((c.min_period_income, c.up), (0.0, 5))       # no 10c-a-day floor; 500 a side where Kalshi's bot quotes and this pays more
        self.write(budget=700, daily_loss=20, group_caps={"resort": 60}, rest_share=0.25, max_markets=9)
        c = pm.Config.fair_test()
        self.assertEqual((c.budget, c.daily_loss, c.group_caps, c.rest_share), (700.0, 20.0, {"resort": 60.0}, 0.25))
        self.assertEqual((c.max_markets, c.max_per_event, c.edge_max), (pm.NO_LIMIT, pm.NO_LIMIT, 0.10))          # only the dollars
        self.assertEqual((c.day_of_programs, c.standdown_min, c.sizes.get(pf.size_kind(WX))), ("^weather_daily_", 0.0, None))

    def test_the_kalshi_bots_overnight_step(self):
        self.write(budget=700)
        c = pm.Config.fair_test()
        at = lambda d, h, m=0: c.night(datetime(2027, 1, d, h, m, tzinfo=pm.ET))          # noqa: E731
        self.assertEqual([at(7, h) for h in range(24)], [3] * 9 + [1] * 15)                # a Thursday
        self.assertEqual((at(9, 0), at(9, 8, 59), at(9, 9), at(10, 0), at(8, 23, 59)), (4, 4, 1, 3, 1))
        self.assertEqual(c.night(datetime(2027, 1, 7, 13, 59, tzinfo=timezone.utc)), 3)    # 8:59 in New York
        self.assertEqual((c.budget_at(3), c.budget_at(1)), (700.0, 700.0))
        self.write(budget=700, night_budget=900)
        n = pm.Config.fair_test()
        self.assertEqual((n.budget_at(3), n.budget_at(1)), (900.0, 700.0))
        open(os.path.join(self.root, "fair-test", pm.NIGHT_OFF), "w").close()
        self.assertEqual((at(7, 0), at(9, 0)), (1, 1))
        self.assertEqual(pm.Config().night(datetime(2027, 1, 7, 3, tzinfo=pm.ET)), 1)      # October's bot: never

    def test_live_needs_jacks_word_in_the_file(self):
        self.write(budget=700)
        with mock.patch.object(pm, "PolymarketIMM", side_effect=AssertionError("no bot")), \
                mock.patch("builtins.print"):
            self.assertEqual(pm.main(["--fair-test", "--live", "--once"]), 2)

    def test_one_process_at_a_time(self):
        paper = os.path.join(self.root, "fair-test", "paper")
        lock, _ = pm.imm_single_instance.acquire(paper, "pmfair", "first", wait=0.0)
        self.addCleanup(lock.release)
        with mock.patch.object(pm, "PolymarketIMM", side_effect=AssertionError("no bot")), \
                mock.patch("builtins.print"):
            self.assertEqual(pm.main(["--fair-test", "--once"]), 0)


class TestIncentivePages(unittest.TestCase):
    def test_keep_filters_page_by_page(self):
        c = PolymarketUSClient.__new__(PolymarketUSClient)
        pages = [{"programs": [{"marketSlug": "a"}, {"marketSlug": "b"}], "nextPageToken": "x"},
                 {"programs": [{"marketSlug": "a"}]}]
        with mock.patch.object(PolymarketUSClient, "_get", side_effect=lambda *a, **k: pages.pop(0)),                 mock.patch("time.sleep"):
            rows = c.incentives(keep=lambda p: p["marketSlug"] == "a")
        self.assertEqual(rows, [{"marketSlug": "a"}] * 2)

    def test_markets_are_asked_for_by_name_200_at_a_time(self):
        c = PolymarketUSClient.__new__(PolymarketUSClient)
        get = mock.Mock(side_effect=lambda path, params: {"programs": [{"marketSlug": s} for s in params["symbols"]]})
        with mock.patch.object(PolymarketUSClient, "_get", get), mock.patch("time.sleep"):
            rows = c.incentives(symbols=[str(i) for i in range(401)])
            self.assertEqual(c.incentives(symbols=[]), [])
        self.assertEqual([len(k.kwargs["params"]["symbols"]) for k in get.mock_calls], [200, 200, 1])
        self.assertEqual([r["marketSlug"] for r in rows], [str(i) for i in range(401)])
        self.assertEqual(get.mock_calls[0].kwargs["params"]["statuses"], ["active"])


class TestClientSigning(unittest.TestCase):
    def test_signature_covers_ts_method_bare_path(self):
        key = ed25519.Ed25519PrivateKey.generate()
        seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                 serialization.NoEncryption())
        pub = key.public_key()
        secret = base64.b64encode(seed + pub.public_bytes(serialization.Encoding.Raw,
                                                         serialization.PublicFormat.Raw)).decode()
        c = PolymarketUSClient(key_id="kid", secret_key=secret)
        h = c.sign_headers("GET", "/v1/orders/open", ts_ms=1700000000000)
        self.assertEqual(h["X-PM-Access-Key"], "kid")
        self.assertEqual(h["X-PM-Timestamp"], "1700000000000")
        pub.verify(base64.b64decode(h["X-PM-Signature"]), b"1700000000000GET/v1/orders/open")


if __name__ == "__main__":
    unittest.main()
