"""Unit tests for polymarket_risk.py -- run: python -m unittest test_polymarket_risk"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone

import polymarket_fair as pf
import polymarket_imm as pm
import polymarket_risk as pr

C = 100
T = datetime(2026, 12, 30, 17, 0, tzinfo=timezone.utc).timestamp()       # Wednesday noon ET
VAIL, VAIL2 = "skistc-vail-2027-01-15-100in", "skistc-vail-2027-01-15-120in"
ASPEN = "skistc-steamboat-2027-01-15-90in"       # Colorado too
KILL = "skistc-killington-2027-01-15-60in"       # the East
DEM, REP = "ewc-usp-party-2028-11-07-dem", "ewc-usp-party-2028-11-07-rep"
TX_D, TX_R = "pvwc-usp-tx-2028-11-07-dem", "pvwc-usp-tx-2028-11-07-rep"
FED = "rdc-usfed-fomc-2027-01-27-"
CPI = "cpic-uscpi-dec-mom-2027-01-13-gt0pt2pct"
CORE = "cpic-uscpicore-dec-mom-2027-01-13-gt0pt3pct"
VANCE, VANCE_NOM = "ewc-usp-2028-11-07-jdvan", "enwc-uspres-nom-rep-2028-jdvan"


class _Base(unittest.TestCase):
    def setUp(self):
        self.lines = []
        self.r = pr.RiskBook(lambda s: "JD Vance" if s.endswith("jdvan") else "", self.lines.append)

    def out(self, slug, now=T):
        return set(self.r.blocked(slug, now))


class TestSweeps(_Base):
    def test_a_ladder_loses_the_hit_side_across_the_event(self):
        self.r.on_fill(VAIL, "bid", 50, 40 * C, True, T)
        self.assertEqual(self.out(VAIL2), {"bid"})
        self.assertEqual(self.out("skistc-vail-2027-01-31-100in"), set())     # another date
        self.assertEqual(self.out(VAIL2, T + 599), {"bid"})
        self.assertEqual(self.out(VAIL2, T + 601), set())
        self.assertEqual(self.out(VAIL, T + 3600), {"bid"})                   # the post-fill pause
        self.assertEqual(self.out(VAIL, T + 3661), set())

    def test_weather_rests_an_hour_and_one_city_s_rain_is_its_own(self):
        rain = "raincli-rain-daily-2026-12-31-"
        self.r.on_fill(rain + "ksea", "bid", 50, 40 * C, True, T)
        self.assertEqual((self.out(rain + "ksea", T + 3600), self.out(rain + "ksea", T + 3661)), ({"bid"}, set()))
        self.assertEqual(self.out(rain + "kmia"), set())
        temp = "tc-temp-nychigh-2026-12-31-"
        self.r.on_fill(temp + "gte42lt43f", "ask", 50, 40 * C, True, T)
        self.assertEqual(self.out(temp + "gte44lt45f"), {"bid", "ask"})       # one of them comes true
        self.assertEqual(self.out(temp + "gte44lt45f", T + 601), set())

    def test_an_exclusive_event_loses_both_sides_elsewhere(self):
        self.r.on_fill(FED + "cut25", "bid", 50, 20 * C, True, T)
        self.assertEqual(self.out(FED + "cut25"), {"bid"})
        self.assertEqual(self.out(FED + "nochng"), {"bid", "ask"})
        self.assertEqual(self.out(FED + "nochng", T + 601), set())
        self.assertEqual(self.out(FED + "cut25", T + 601), set())             # macro has no long pause

    def test_repeats_get_longer_and_a_quiet_half_hour_resets(self):
        r, t = self.r, T
        for hold in (600, 1800, 3600, 3600):
            r.on_fill(CPI, "ask", 50, 40 * C, True, t)
            self.assertEqual(self.out(CPI, t + hold - 1), {"ask"})
            self.assertEqual(self.out(CPI, t + hold + 1), set())
            t += hold + 1700
        t += 200
        r.on_fill(CPI, "ask", 50, 40 * C, True, t)
        self.assertEqual(self.out(CPI, t + 601), set())

    def test_two_fills_of_one_sweep_are_one(self):
        self.r.on_fill(CPI, "bid", 50, 40 * C, True, T)
        self.r.on_fill(CPI, "bid", 50, 39 * C, True, T + 10)
        self.assertEqual(self.r.hits["KXCPI-26DEC"][0], 1)
        self.assertEqual(self.out(CPI, T + 601), set())

    def test_an_event_the_bot_added_pauses_after_any_fill(self):
        self.addCleanup(pf.use_pairs, {}, {})
        ann, bo = "oscw-2027-03-14-a", "oscw-2027-03-14-b"
        pf.use_pairs({s: {"event": "KXOSCARACTO-27", "ticker": "KXOSCARACTO-27-" + s[-1], "me": True, "dir": 1,
                          "bets": ["person:" + s[-1]], "dark": []} for s in (ann, bo)}, {})
        self.r.on_fill(ann, "bid", 2, 40 * C, False, T)
        self.assertEqual((self.out(ann, T + 3500), self.out(ann, T + 3700), self.out(bo)), ({"bid"}, set(), set()))
        self.r.on_fill(ann, "bid", 48, 40 * C, True, T + 4000)
        self.assertEqual(self.out(bo, T + 4001), {"bid", "ask"})      # one winner: every other name is stale

    def test_a_market_on_its_own_price_pauses_after_any_fill(self):
        ship, more, boc = "stsc-suez-week-2027-01-10-gt40", "stsc-suez-week-2027-01-10-gt50", "rdc-boc-2027-03-03-cut25"
        self.r.on_fill(ship, "bid", 2, 40 * C, False, T)
        self.assertEqual((self.out(ship, T + 3600), self.out(ship, T + 3661), self.out(more)), ({"bid"}, set(), set()))
        self.r.on_fill(ship, "bid", 48, 40 * C, True, T + 4000)
        self.assertEqual(self.out(more, T + 4001), {"bid"})           # a ladder: more ships is more ships at every strike
        self.r.on_fill(boc, "bid", 2, 40 * C, False, T)
        self.assertEqual((self.out(boc, T + 3600), self.out(FED + "cut25", T + 3600)), ({"bid"}, set()))

    def test_a_yield_pauses_after_any_fill(self):
        high, more, low = "tenyc-10yr-hi-mth-01-2027-gte5pt30", "tenyc-10yr-hi-mth-01-2027-gte5pt40", "tenyc-10yr-lw-mth-01-2027-lte4pt70"
        self.r.on_fill(high, "bid", 2, 40 * C, False, T)
        self.assertEqual((self.out(high, T + 3600), self.out(high, T + 3661), self.out(more)), ({"bid"}, set(), set()))
        self.r.on_fill(low, "bid", 48, 40 * C, True, T)
        self.assertEqual((self.out(low, T + 1), self.out(more, T + 1)), ({"bid"}, set()))               # another event

    def test_small_partials_add_up_to_a_sweep(self):
        self.r.on_fill(CPI, "bid", 9, 40 * C, False, T)
        self.assertEqual(self.out(CPI), set())
        self.r.on_fill(CPI, "bid", 9, 40 * C, False, T + 40)          # the first is out of the window
        self.assertEqual(self.out(CPI, T + 40), set())
        self.r.on_fill(CPI, "bid", 11, 40 * C, False, T + 45)
        self.assertEqual(self.out(CPI, T + 45), {"bid"})

    def test_a_dust_order_taken_whole_is_no_sweep(self):
        self.r.on_fill(CPI, "bid", 0.4, 40 * C, True, T)
        self.assertEqual(self.out(CPI), set())


class TestSharedBets(_Base):
    def test_two_resorts_of_one_region(self):
        self.r.on_fill(VAIL, "bid", 50, 40 * C, True, T)
        other = "skistc-breckenridge-2027-01-15-90in"
        self.assertEqual(self.out(other), set())
        self.r.on_fill(ASPEN, "bid", 50, 40 * C, True, T + 300)
        self.assertEqual(self.out(other, T + 300), {"bid"})
        self.assertEqual(self.out(other, T + 300 + 1201), set())
        self.assertEqual(self.out(KILL, T + 300), set())

    def test_the_same_event_twice_is_not_two(self):
        self.r.on_fill(VAIL, "bid", 50, 40 * C, True, T)
        self.r.on_fill(VAIL2, "bid", 50, 30 * C, True, T + 100)
        self.assertEqual(self.out(ASPEN, T + 100), set())

    def test_opposite_bets_are_not_one(self):
        self.r.on_fill(VAIL, "bid", 50, 40 * C, True, T)
        self.r.on_fill(ASPEN, "ask", 50, 40 * C, True, T + 100)
        self.assertEqual(self.out("skistc-breckenridge-2027-01-15-90in", T + 100), set())

    def test_selling_republican_is_buying_democrat(self):
        self.r.on_fill(TX_R, "ask", 50, 60 * C, True, T)
        self.r.on_fill("pvwc-usp-pa-2028-11-07-dem", "bid", 50, 60 * C, True, T + 60)
        self.assertEqual(self.out(DEM, T + 60), {"bid"})
        self.assertEqual(self.out(REP, T + 60), {"ask"})

    def test_no_change_belongs_to_neither_side_of_the_fed(self):
        self.assertEqual([pf.direction(FED + x) for x in ("cut25", "hike50", "nochng")], [-1, 1, 0])

    def test_one_person_everywhere(self):
        self.r.on_fill(VANCE, "ask", 50, 10 * C, True, T)               # $45 at risk: 10 min
        self.assertEqual(self.out(VANCE_NOM), {"ask"})
        self.assertEqual(self.out(VANCE_NOM, T + 601), set())
        self.r.on_fill(VANCE, "bid", 200, 60 * C, True, T + 4000)       # $120: 24 min
        self.assertEqual(self.out(VANCE_NOM, T + 4000 + 1439), {"bid"})
        self.assertEqual(self.out(VANCE_NOM, T + 4000 + 1441), set())

    def test_no_asks_on_a_person_we_are_short_until_flat(self):
        g, = self.r.groups(VANCE)
        self.r.on_people({g: 40.0}, 100.0, T)
        self.assertEqual(self.out(VANCE), set())
        self.r.on_people({g: 60.0}, 100.0, T)
        self.assertEqual((self.out(VANCE), self.out(VANCE_NOM), self.out(DEM)), ({"ask"}, {"ask"}, set()))
        self.r.on_people({g: 10.0}, 100.0, T)                           # latched
        self.assertEqual(self.out(VANCE), {"ask"})
        self.r.on_people({}, 100.0, T)
        self.assertEqual(self.out(VANCE), set())


class TestOtherHolds(_Base):
    def test_a_burst_of_trades(self):
        self.r.on_tape(VAIL, 60, T)
        self.assertEqual(self.out(VAIL2), set())
        self.r.on_tape(VAIL2, 45, T + 5)
        self.assertEqual(self.out(VAIL, T + 5), {"bid", "ask"})
        self.assertEqual(self.out(VAIL, T + 66), set())
        self.r.on_tape(VAIL, 60, T + 100)
        self.assertEqual(self.out(VAIL, T + 100), set())

    def test_two_markets_picked_off(self):
        self.r.on_toxic(VAIL, T)
        self.r.on_toxic(VAIL, T + 60)
        self.assertEqual(self.out(VAIL2, T + 60), set())
        self.r.on_toxic(VAIL2, T + 120)
        self.assertEqual(self.out("skistc-vail-2027-01-15-80in", T + 120), {"bid", "ask"})

    def test_bait_and_family_loss_last_until_midnight(self):
        self.r.on_bait(VAIL, "bid", T)
        midnight = datetime(2026, 12, 31, 5, 0, tzinfo=timezone.utc).timestamp()
        self.assertEqual(pr.day_end(T), midnight)
        self.assertEqual((self.out(VAIL, midnight - 1), self.out(VAIL, midnight + 1)), ({"bid"}, set()))
        self.r.on_family_loss("ski", T)
        self.assertEqual((self.out(KILL), self.out(CPI)), ({"bid", "ask"}, set()))
        self.r.on_family_loss("sports", T)
        self.assertEqual(self.out("agpcmlb-mlb-seasongames-2027-12-31-gt1215"), {"bid", "ask"})

    def test_baited(self):
        self.assertTrue(pr.baited(50, 0, 3.0, 50, 10))
        self.assertFalse(pr.baited(50, 0, 300.0, 50, 10))          # others sat there too
        self.assertFalse(pr.baited(50, 0, 3.0, 400, 10))           # part of a bigger trade
        self.assertFalse(pr.baited(20, 30, 3.0, 20, 10))           # only part of ours

    def test_day_end_on_the_long_and_short_days(self):
        for at, end in (((2027, 3, 14, 4, 30), (2027, 3, 14, 5)), ((2027, 3, 14, 15), (2027, 3, 15, 4)),
                        ((2027, 11, 7, 4, 30), (2027, 11, 8, 5))):
            got = pr.day_end(datetime(*at, tzinfo=timezone.utc).timestamp())
            self.assertEqual(datetime.fromtimestamp(got, timezone.utc), datetime(*end, tzinfo=timezone.utc))

    def test_drift_halves_for_five_more_minutes(self):
        hist = [(T - 400, 4000), (T - 310, 4000), (T, 3940)]
        self.assertEqual(pr.drift_sides(hist, T), {"bid"})
        self.assertEqual(pr.drift_sides([(T - 310, 4000), (T, 3950)], T), set())         # exactly 0.5c
        self.assertEqual(pr.drift_sides([(T - 310, 4000), (T, 4200)], T), {"bid", "ask"})
        self.assertEqual(pr.drift_sides([(T - 100, 4000), (T, 3000)], T), set())         # too short a history
        self.assertEqual(self.r.halved(VAIL, hist, T), {"bid"})
        flat = [(T, 3940), (T + 299, 3940)]
        self.assertEqual(self.r.halved(VAIL, flat, T + 299), {"bid"})
        self.assertEqual(self.r.halved(VAIL, flat, T + 301), set())

    def test_holds_survive_a_restart(self):
        self.r.on_fill(VAIL, "bid", 50, 40 * C, True, T)
        self.r.on_people({"person:jd vance": 90.0}, 100.0, T)
        state = json.loads(json.dumps(self.r.dump()))
        again = pr.RiskBook(self.r.title, self.lines.append, state)
        self.assertEqual(set(again.blocked(VAIL2, T + 60)), {"bid"})
        self.assertEqual(set(again.blocked(VANCE, T + 60)), {"ask"})
        again.on_fill(VAIL, "bid", 50, 40 * C, True, T + 700)
        self.assertEqual(again.hits["skistc-vail-2027-01-15"][0], 2)
        again.on_fill(ASPEN, "bid", 50, 40 * C, True, T + 710)
        again.tidy(T + 100000)
        self.assertEqual((again.holds, again.hits), ([], {}))


class TestStops(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.own = os.path.join(self.d, "own_stop.json")
        self.s = pr.Stops(self.own, self.d)
        self.at = T

    def write(self, name, obj):
        with open(os.path.join(self.d, name), "w", encoding="utf-8") as f:
            json.dump(obj, f)
        os.utime(os.path.join(self.d, name), (self.at, self.at))
        self.at += 10
        return self.at

    def test_no_files_nothing_stopped(self):
        self.assertEqual(self.s.why(DEM, "KXPRESPARTY-2028-D", T), "")

    def test_our_own_file_by_the_start_of_the_slug(self):
        now = self.write("own_stop.json", {"tickers": {"skistc-vail-": {"until": "2026-12-31T00:00:00Z"},
                                                       CPI: {"until": "whenever"}}})
        self.assertEqual(self.s.why(VAIL, "", now), "stopped by hand")
        self.assertEqual((self.s.why(KILL, "", now), self.s.why(CPI, "", now)), ("", ""))
        self.assertEqual(self.s.why(VAIL, "", now + 86400), "")

    def test_kalshis_stops_reach_the_market_we_price_off_them(self):
        now = self.write("market_stop.json", {"tickers": {"KXPRESPARTY-2028-D": {"until": "2027-04-15T00:00:00Z"}}})
        self.assertEqual(self.s.why(DEM, "KXPRESPARTY-2028-D", now), "stopped by hand on Kalshi")
        self.assertEqual(self.s.why(REP, "KXPRESPARTY-2028-R", now), "")
        self.assertEqual(self.s.why(REP, "KXPRESPARTY-2028-R,KXPRESPARTY-2028-D", now), "stopped by hand on Kalshi")   # a line through both

    def test_news_pauses(self):
        now = self.write("politics_news_out.json", {"series": {
            "KXPRESPARTY": {"at": "2026-12-30T16:00:00Z"}, "KXPRESSTATE": {"at": "?"},
            "KXCPI": {"at": "2026-12-30T12:00:00Z"}}})
        self.assertIn("news", self.s.why(DEM, "x", now))                       # 3 hours from 16:00
        self.assertEqual(self.s.why(DEM, "x", now + 3 * 3600), "")
        self.assertIn("news", self.s.why(TX_D, "x", now + 9e6))                # no end that reads
        self.assertEqual(self.s.why(CPI, "x", now), "")                        # over
        now = self.write("named_event_news.json", {"events": {"KXFEDDECISION-27JAN": {"until": "2026-12-31T00:00:00Z"}}})
        self.assertIn("news", self.s.why(FED + "cut25", "x", now + pr.CHECK_S))

    def test_a_bad_read_keeps_the_last_good_one(self):
        now = self.write("market_stop.json", {"tickers": {"KXA": {"until": "2027-04-15T00:00:00Z"}}})
        self.assertTrue(self.s.why(DEM, "KXA", now))
        with open(os.path.join(self.d, "market_stop.json"), "w") as f:
            f.write("{")
        self.assertTrue(self.s.why(DEM, "KXA", now + 60))
        os.remove(os.path.join(self.d, "market_stop.json"))
        self.assertEqual(self.s.why(DEM, "KXA", now + 120), "")


class TestKalshiPay(unittest.TestCase):
    """What Kalshi's bot earns where it quotes, for the votes that may rest more here."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, "dashboard", "cache", "day_archive"))
        self.today = datetime(2027, 1, 1).date()

    def day(self, name, rows, fields=("rew", "pnl", "rest")):
        with open(os.path.join(self.d, "dashboard", "cache", "day_archive", name + ".json"), "w") as f:
            json.dump({"f": list(fields), "m": rows}, f)

    def test_per_thousand_by_event_and_who_rested_on_the_newest_day(self):
        self.day("2026-12-30", {"KXA-28NV-X": [2.0, 0, 1000.0], "KXA-28NV-Y": [0.0, 0, 1000.0], "KXB-27-Z": [1.0, 0, 500.0]})
        self.day("2026-12-31", {"KXA-28NV-X": [1.0, 0, 2000.0], "KXA-28NV-Y": [5.0, 0, 0.0], "KXC-27-Q": [0.0, 0, 0.0]})
        self.day("2027-01-01", {"KXB-27-Z": [9.0, 0, 9.0]})                       # today is not a whole day
        quoted, per_1k = pr.kalshi_pay(self.today, self.d)
        self.assertEqual(quoted, {"KXA-28NV-X"})
        self.assertEqual(per_1k, {"KXA-28NV": 1000 * 3.0 / 4000.0, "KXB-27": 2.0})       # pay counts only where it rested

    def test_only_the_newest_days(self):
        self.day("2026-12-30", {"KXA-28NV-X": [9.0, 0, 1000.0]})
        self.day("2026-12-31", {"KXA-28NV-X": [1.0, 0, 1000.0]})
        self.assertEqual(pr.kalshi_pay(self.today, self.d, days=1)[1], {"KXA-28NV": 1.0})

    def test_an_old_or_missing_or_broken_archive_says_nothing(self):
        self.assertEqual(pr.kalshi_pay(self.today, self.d), (set(), {}))
        self.day("2026-12-28", {"KXA-28NV-X": [1.0, 0, 1000.0]})
        self.assertEqual(pr.kalshi_pay(self.today, self.d), (set(), {}))          # three days old
        self.day("2026-12-31", {"KXA-28NV-X": [1.0, 0, 1000.0]}, fields=("rew", "pnl"))
        self.assertEqual(pr.kalshi_pay(self.today, self.d), (set(), {}))
        self.assertEqual(pr.kalshi_pay(self.today, os.path.join(self.d, "nowhere")), (set(), {}))


class TestShared(unittest.TestCase):
    def test_pips(self):
        self.assertEqual(pr.PIPS, pm.PIPS)


if __name__ == "__main__":
    unittest.main()
