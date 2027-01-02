"""Unit tests for polymarket_fair.py (every read is a fake)
-- run: python -m unittest test_polymarket_fair"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from statistics import NormalDist
from unittest import mock

import polymarket_fair as pf
import polymarket_imm as pm
import test_polymarket_yields as ty
from polymarket_us_client import PolymarketUSError

MON = datetime(2026, 12, 28, 23, 0, tzinfo=timezone.utc)      # a Monday evening in New York
SKI = "skistc-vail-2027-01-15-100in"
NYC, RAIN = "tc-temp-nychigh-2026-12-31-gte42lt43f", "raincli-rain-daily-2026-12-31-ksea"
DSM, GUST, SNOW = "tc-temp-dsmhigh-2026-12-31-gte40lt41f", "windcli-wind-daily-klga-2026-12-31-20to24", "snowcli-snow-daily-2026-12-31-knyc"
OVER = [f"tc-temp-nychigh-2026-12-31-{x}f" for x in ("lt43", "gte43lt44", "gte45lt46", "gte47lt48", "gte49lt50", "gte51")]

ANN, BO, CY = (f"oscw-2027-03-14-{x}" for x in "abc")
GOALS, POINTS = "aachc-nhl-plrgoals40-2027-04-10-artpan", "aachc-nhl-plrpts100-2027-04-10-artpan"
BTC, BTC_RANGE, SOL_RANGE = (f"cpc{x}-wk-2027-01-08-{y}" for x, y in (("-btc-above", "50000"), ("-btc-range", "50000"), ("sol-sol-range", "60")))
OPENING, SEASON = "asscmlb-mlb-openingday-2027-08-31-mar31", "agpcmlb-mlb-seasongames-2027-12-31-gt1215"
HIGH, LOW, FRIDAY, MIAMI = ty.HI, ty.LW, ty.DAY, "hpizlw-miamizhvi-dec-2027-01-16-gt475k"


def pair(ticker="KXOSCARACTO-27-A", **kw):
    """What polymarket_match writes about one market."""
    return {"event": ticker.rsplit("-", 1)[0], "ticker": ticker, "me": True, "dir": 1, "bets": ["person:ann lee"],
            "question": "Oscar Winner: Best Actor", "date": "2027-03-14", "label": "Ann Lee", "since": 1.0,
            "dark": [["2027-01-19", "2027-01-21", "its nominations"], ["2027-03-12", "", "its show"]], **kw}


def kalshi(ticker, bid, ask, size=500, status="active", **kw):
    return {"ticker": ticker, "status": status, "yes_bid_dollars": str(bid), "yes_ask_dollars": str(ask),
            "yes_bid_size_fp": str(size), "yes_ask_size_fp": str(size), **kw}


def order_book(row):
    """The order book behind a row of the market list, as /markets/orderbooks has it."""
    side = lambda px, qty: [["0.0100", "5.00"], [f"{px:.4f}", qty]]
    return {"ticker": row["ticker"], "orderbook_fp": {
        "yes_dollars": side(float(row["yes_bid_dollars"]), row["yes_bid_size_fp"]),
        "no_dollars": side(1 - float(row["yes_ask_dollars"]), row["yes_ask_size_fp"])}}


def highs(mean=46.0, sd=3.0, spread=0.02, size=500):
    """New York's six markets on Kalshi, up to 41 degrees, 42 to 43, ... 50 and up, on a normal day."""
    n, name = NormalDist(mean, sd), "KXHIGHNY-26DEC31-"
    rows, below = [], 0.0
    for t, how in (("T42", {"strike_type": "less", "cap_strike": 42}),
                   *((f"B{a}.5", {"strike_type": "between", "floor_strike": a, "cap_strike": a + 1}) for a in (42, 44, 46, 48)),
                   ("T49", {"strike_type": "greater", "floor_strike": 49})):
        upto = 1.0 if t == "T49" else n.cdf(how["cap_strike"] + (-0.5 if t == "T42" else 0.5))
        mid, below = upto - below, upto
        rows.append(kalshi(name + t, round(mid - spread / 2, 4), round(mid + spread / 2, 4), size, **how))
    return rows


class TestSlugs(unittest.TestCase):
    def test_a_market_added_on_jacks_word_goes_by_its_own_price(self):
        """Jack 2027-01-01: "Add DSA endorsed candidate". Kalshi's nominee event has no such market, and
        matching it there by name left it without a price."""
        dsa = "enwc-uspres-nom-dem-2028-dsa-dsaend"
        self.assertEqual((pf.twin_of(dsa), pf.covers(dsa), pf.family(dsa), pf.size_kind(dsa)), (None, "book", "elections", "election"))
        self.assertEqual((pf.event_of(dsa), pf.exclusive(dsa), pf._ruled(dsa)), ("enwc-uspres-nom-dem-2028-dsa", True, True))
        self.assertEqual(pf.groups(dsa, "DSA-Endorsed Candidate"), ["person:dsa endorsed candidate"])
        self.assertEqual(pf.covers("enwc-uspres-nom-dem-2028-jonoss"), "twin")       # the names Kalshi lists stay on its price

    def test_every_twin_shape(self):
        for slug, event, how, key in [
            ("enwc-uspres-nom-dem-2028-jonoss", "KXPRESNOMD-28", "name", None),
            ("enwc-uspres-nom-rep-2028-jdvan", "KXPRESNOMR-28", "name", None),
            ("ewc-usp-2028-11-07-jdvan", "KXPRESPERSON-28", "name", None),
            ("ewc-pres-fra-2027-04-11-jorbar", "KXFRENCHPRES-27", "name", None),
            ("ewc-usp-party-2028-11-07-dem", "KXPRESPARTY-2028", "ticker", "D"),
            ("pvwc-usp-tx-2028-11-07-dem", "KXPRESSTATE-TX-28", "ticker", "D"),
            ("pvwc-usp-me-2028-11-07-rep", "KXPRESSTATE-ME-28", "ticker", "R"),
            ("pvwc-uspp-sc-2028-01-22-dem-jonoss", "KXDPRESPRIMARY-28SC", "name", None),
            ("pvwc-uspp-sc-2028-01-22-rep-jdvan", "KXRPRESPRIMARY-28SC", "name", None),
            ("pvwc-uspp-ia-2028-11-07-rep-jdvan", "KXRPRESPRIMARY-28IA", "name", None),
            ("pvwc-uspp-nv-2028-02-01-dem-jonoss", "KXDPRESPRIMARY-28NV", "name", None),
            ("rdc-usfed-fomc-2027-01-27-cut50", "KXFEDDECISION-27JAN", "ticker", "C26"),
            ("rdc-usfed-fomc-2027-03-17-nochng", "KXFEDDECISION-27MAR", "ticker", "H0"),
            ("cpic-uscpi-dec-mom-2027-01-13-gt0pt2pct", "KXCPI-26DEC", "strike", 0.2),
            ("cpic-uscpi-dec-mom-2027-01-13-gtneg0pt1pct", "KXCPI-26DEC", "strike", -0.1),
            ("cpic-uscpicore-dec-yoy-2027-01-13-gt2pt9pct", "KXCPICOREYOY-26DEC", "strike", 2.9),
            ("cpic-uscpi-jan-yoy-2027-02-10-gt3pt0pct", "KXCPIYOY-27JAN", "strike", 3.0),
            ("gdpc-us-saa-q4-2027-01-28-gt1pt0", "KXGDP-27JAN28", "strike", 1.0),
            ("nfpc-usnfp-sa-december-2027-01-08-gt25k", "KXPAYROLLS-26DEC", "strike", 25000.0),
            ("nfpc-usnfp-sa-december-2027-01-08-gt0", "KXPAYROLLS-26DEC", "strike", 0.0),
            ("tc-temp-nychigh-2026-12-31-gte42lt43f", "KXHIGHNY-26DEC31", "bucket", (42, 43)),
            ("tc-temp-auslow-2027-01-02-gte50f", "KXLOWTAUS-27JAN02", "bucket", (50, None)),
            ("tc-temp-seahigh-2026-12-31-lt42f", "KXHIGHTSEA-26DEC31", "bucket", (None, 42)),
            ("raincli-rain-daily-2026-12-31-ksea", "KXRAIN-26DEC31", "ticker", "SEA"),
            ("raincli-rain-daily-2026-12-31-kdfw", "KXRAIN-26DEC31", "ticker", "DAL"),
            ("raincli-rain-daily-2026-12-31-kord", "KXRAIN-26DEC31", "ticker", "KORD"),       # its pool counts it
            (GOALS, "KXNHLSEASONGOALS-27C40", "name", None),
            (OPENING, "KXMLBOPENINGDAY-27", "ticker", "27APR01"),
            (SEASON, "KXMLBSEASONGAMES-27", "strike", 1215.0),
            (BTC, "KXBTCD-27JAN0817", "coin", ("above", 50000.0, 0.0101)),
            (BTC_RANGE, "KXBTC-27JAN0817", "coin", ("range", 50000.0, 0.0101)),
            ("cpc-btc-range-wk-2027-01-08-above-69000", "KXBTC-27JAN0817", "coin", None),       # its pool counts the ends
            ("cpc-btc-range-wk-2027-01-08-below-30000", "KXBTC-27JAN0817", "coin", None),
            ("cpcsol-sol-above-wk-2027-10-29-60", "KXSOLD-27OCT2917", "coin", ("above", 60.0, 0.00011)),
            (SOL_RANGE, "KXSOLE-27JAN0817", "coin", ("range", 60.0, 0.0101)),
            ("cpcxrp-xrp-above-wk-2027-01-08-0p75", "KXXRPD-27JAN0817", "coin", ("above", 0.75, 0.00011)),
            # no such bet on Kalshi: the airport, what, and the first and last number that wins
            (DSM, "tc-temp-dsmhigh-2026-12-31", "noaa", ("KDSM", "high", 40, 41)),
            ("tc-temp-dsmhigh-2026-12-31-lt40f", "tc-temp-dsmhigh-2026-12-31", "noaa", ("KDSM", "high", None, 39)),
            ("tc-temp-dsmhigh-2026-12-31-gte48f", "tc-temp-dsmhigh-2026-12-31", "noaa", ("KDSM", "high", 48, None)),
            (GUST, "windcli-wind-daily-klga-2026-12-31", "noaa", ("KLGA", "gust", 20, 24)),
            ("windcli-wind-daily-kmdw-2026-12-31-lte14", "windcli-wind-daily-kmdw-2026-12-31", "noaa", ("KMDW", "gust", None, 14)),
            ("windcli-wind-daily-ksea-2026-12-31-gte35", "windcli-wind-daily-ksea-2026-12-31", "noaa", ("KSEA", "gust", 35, None)),
            (SNOW, SNOW, "noaa", ("KNYC", "snow", None, None)),                # each city's snow an event of its own
        ]:
            with self.subTest(slug):
                tw = pf.twin_of(slug)
                self.assertEqual((tw.event, tw.how), (event, how))
                self.assertEqual(tw.key, key)
                self.assertEqual(pf.covers(slug), "noaa" if how == "noaa" else "twin")

    def test_shapes_without_a_checked_twin_are_not_covered(self):
        for slug in ("kpic-tsla-dlvs-2026-q4-gt400k", "pvwc-usp-tx-2032-11-02-dem", "gdpc-us-qoq-2026-gt2pt0",
                     "tc-temp-nychigh-2026-12-29-gt40", "tc-temp-nychigh-2026-12-29-f", "tc-temp-nychigh-2026-02-30-gte40f",
                     "tc-temp-dsmlow-2026-12-29-gte40f", "raincli-rain-lax-2026-12-gte1in", "windcli-wind-daily-kjfk-2026-12-31-gte30",
                     "windcli-wind-daily-klga-2026-12-31-30", "snowcli-snow-daily-2026-12-31-kden", "snowcli-snow-newyearseve-knyc",
                     "pvwc-uspp-nh-2028-01-22-dem-jonoss", "aachc-nhl-plrassists60-2027-04-10-conmcd", "tec-mlb-nlds-sd-mil-2026-10-09-w-sd",
                     "cpceth-eth-above-wk-2027-01-08-1500", "cpcxrp-xrp-range-wk-2027-01-08-0p75", "cpc-btc-hit-h-w-2027-01-08-52500",
                     "cpc-btc-updown-1d-2027-01-08-2200z", "cpc-btc-above-yr-2027-12-31-50000"):
            self.assertIsNone(pf.covers(slug), slug)
        self.assertEqual(pf.covers(SKI), "ski")

    def test_families(self):
        self.assertEqual(pf.family(SKI), "ski")
        self.assertEqual(pf.family("rdc-usfed-fomc-2027-01-27-cut50"), "macro")
        self.assertEqual(pf.family("ewc-usp-party-2028-11-07-dem"), "elections")
        self.assertEqual(pf.family("pvwc-usp-tx-2028-11-07-dem"), "states")
        self.assertEqual(pf.family("pvwc-uspp-sc-2028-01-22-dem-jonoss"), "elections")
        self.assertEqual({pf.family(s) for s in (NYC, RAIN, DSM, GUST, SNOW)}, {"weather"})
        self.assertEqual({pf.family(s) for s in (GOALS, POINTS, OPENING, SEASON)}, {"sports"})
        self.assertEqual([(pf.family(s), pf.size_kind(s)) for s in (BTC, BTC_RANGE, SOL_RANGE)], [("crypto", "crypto")] * 3)
        self.assertEqual({pf.family(s) for s in ("cbbc-duke-unc", "cpceth-eth-above-wk-2027-01-08-1500")}, {"other"})
        self.assertEqual([(pf.covers(s), pf.family(s)) for s in (HIGH, LOW, FRIDAY, MIAMI)], [("yield", "yields")] * 3 + [("book", "homes")])

    def test_names(self):
        self.assertEqual(pf.norm_name("Donald J. Trump"), pf.norm_name("Donald Trump"))
        self.assertNotEqual(pf.norm_name("Donald Trump Jr."), pf.norm_name("Donald Trump"))
        self.assertNotEqual(pf.norm_name("J.D. Vance"), pf.norm_name("J.B. Vance"))
        self.assertEqual(pf.norm_name("Éric Zemmour"), "eric zemmour")

    def test_groups(self):
        self.assertEqual(pf.groups(SKI), ["resort:vail", "region:colorado"])
        self.assertEqual(pf.groups("skistc-snowbird-2027-01-31-200in")[1], "region:utah")
        self.assertEqual(pf.groups("skistc-mount-snow-2027-01-15-60in"), ["resort:mount-snow", "region:east"])
        self.assertEqual(pf.groups("rdc-usfed-fomc-2027-01-27-cut50"), ["release:2027-01-27"])
        # one person is one bet, whichever office
        self.assertEqual(pf.groups("ewc-usp-2028-11-07-jdvan", "J.D. Vance"),
                         pf.groups("enwc-uspres-nom-rep-2028-jdvan", "JD Vance"))
        # one national swing moves every state and the party market, both sides of each
        for slug, title in (("pvwc-usp-tx-2028-11-07-dem", "Democratic Party"),
                            ("pvwc-usp-pa-2028-11-07-rep", "Republican Party"),
                            ("ewc-usp-party-2028-11-07-dem", "Democratic Party")):
            self.assertEqual(pf.groups(slug, title), ["party:2028"])
        # one evening's forecasts, whatever the city and the kind
        some = (NYC, RAIN, DSM, GUST, SNOW)
        self.assertEqual([pf.groups(s) for s in some], [["weather:2026-12-31"]] * 5)
        self.assertEqual([pf.size_kind(s) for s in some], [pf.size_kind("cbbc-duke-unc")] * 5)
        # a coin's two ladders of a week are one bet; another coin is another (Jack 2027-01-01, of the
        # week's limit: "on each crypto coin")
        self.assertEqual([pf.groups(s, "$50,000 or above") for s in (BTC, BTC_RANGE, SOL_RANGE, "cpcxrp-xrp-above-wk-2027-01-08-0p75")],
                         [["coin:btc:2027-01-08"]] * 2 + [["coin:sol:2027-01-08"], ["coin:xrp:2027-01-08"]])
        self.assertNotEqual(pf.groups(BTC), pf.groups("cpc-btc-above-wk-2027-01-15-50000"))
        self.assertEqual([pm.cap_of({"coin": 400.0}, pf.groups(s)[0]) for s in (BTC, SOL_RANGE)], [400.0, 400.0])
        self.addCleanup(pf._coins_together, False)
        pf._coins_together(True)                 # the file coin_each_off.txt: as before
        self.assertEqual([pf.groups(s) for s in (BTC, BTC_RANGE, SOL_RANGE)], [["coin:2027-01-08"]] * 3)
        pf._coins_together(False)
        # and so do all yields; one file has every city's home value
        self.assertEqual([pf.groups(s, "5.30% or above") for s in (HIGH, LOW, FRIDAY, MIAMI)], [["release:yields"]] * 3 + [["release:zillow-2027-01-16"]])
        # a player's season is one bet, so is the end of baseball's lockout
        self.assertEqual([pf.groups(s, "Artemi Panarin") for s in (GOALS, POINTS)], [["person:artemi panarin"]] * 2)
        self.assertEqual([pf.groups(s, "April 1") for s in (OPENING, SEASON)], [["release:mlb-2027"]] * 2)

    def test_events_and_directions(self):
        self.assertEqual(pf.event_of(SKI), "skistc-vail-2027-01-15")
        self.assertEqual(pf.event_of("pvwc-usp-tx-2028-11-07-rep"), "KXPRESSTATE-TX-28")
        self.assertEqual(pf.event_of("cbbc-duke-unc"), "cbbc-duke-unc")
        self.assertEqual((pf.event_of(NYC), pf.event_of(RAIN)), ("KXHIGHNY-26DEC31", "KXRAIN-26DEC31-SEA"))
        self.assertEqual([pf.event_of(s) for s in (GOALS, POINTS, OPENING)], ["nhl-2027-artpan"] * 2 + ["KXMLBOPENINGDAY-27"])
        self.assertEqual({pf.exclusive(s) for s in (GOALS, POINTS, OPENING, SEASON)}, {False})        # one can win with another
        self.assertEqual([pf.exclusive(s) for s in (SKI, "cpic-uscpi-dec-mom-2027-01-13-gt0pt2pct",
                                                    "rdc-usfed-fomc-2027-01-27-cut50", "ewc-usp-2028-11-07-jdvan",
                                                    "pvwc-usp-tx-2028-11-07-dem", NYC)], [False, False, True, True, True, True])
        self.assertEqual([pf.event_of(s) for s in (BTC, BTC_RANGE, SOL_RANGE)], ["KXBTCD-27JAN0817", "KXBTC-27JAN0817", "KXSOLE-27JAN0817"])
        self.assertEqual([pf.exclusive(s) for s in (BTC, BTC_RANGE, "cpc-btc-range-wk-2027-01-08-above-69000")], [False, True, True])
        self.assertEqual([(pf.event_of(s), pf.exclusive(s), pf.direction(s)) for s in (HIGH, LOW, FRIDAY)],
                         [("tenyc-10yr-hi-mth-01-2027", False, 1), ("tenyc-10yr-lw-mth-01-2027", False, -1), ("tenyc-10yr-day-01-08-2027", False, 1)])
        self.assertEqual([pf.direction(s) for s in (SKI, "pvwc-usp-tx-2028-11-07-rep",
                                                    "ewc-usp-party-2028-11-07-dem")], [1, -1, 1])


class TestClock(unittest.TestCase):
    def test_ski_leaves_before_its_date(self):
        self.assertIsNone(pf.standing_aside("skistc-vail-2026-12-31-60in", MON))
        self.assertIn("2 days", pf.standing_aside("skistc-vail-2026-12-31-60in", MON + timedelta(days=1)))

    def test_a_release_day_is_out_from_midnight(self):
        slug = "cpic-uscpi-dec-mom-2027-01-13-gt0pt2pct"
        self.assertIsNone(pf.standing_aside(slug, datetime(2027, 1, 13, 4, 59, tzinfo=timezone.utc)))
        self.assertIn("today", pf.standing_aside(slug, datetime(2027, 1, 13, 5, 1, tzinfo=timezone.utc)))
        self.assertIn("passed", pf.standing_aside(slug, datetime(2027, 1, 15, tzinfo=timezone.utc)))

    def test_an_election_leaves_a_week_before(self):
        slug = "ewc-pres-fra-2027-04-11-jorbar"
        self.assertIsNone(pf.standing_aside(slug, datetime(2027, 4, 4, 15, tzinfo=timezone.utc)))
        self.assertIn("this week", pf.standing_aside(slug, datetime(2027, 4, 5, 15, tzinfo=timezone.utc)))
        self.assertIsNone(pf.standing_aside("enwc-uspres-nom-dem-2028-jonoss", MON))       # no date in it

    def test_a_season_bet_leaves_on_its_last_day(self):
        at = lambda *a: pf.standing_aside(OPENING, datetime(*a, tzinfo=pf.ET))      # noqa: E731
        self.assertIsNone(at(2027, 3, 30, 23, 59))
        self.assertIn("today", at(2027, 3, 31, 0, 1))
        self.assertEqual(at(2027, 1, 7, 4), pf.CLOSED)

    def test_kalshis_closure_stops_twins_only(self):
        thu = datetime(2026, 12, 31, 9, 0, tzinfo=timezone.utc)         # Thursday 04:00 ET
        self.assertIn("closure", pf.standing_aside("ewc-usp-party-2028-11-07-dem", thu))
        self.assertIsNone(pf.standing_aside(SKI, thu))
        self.assertIsNone(pf.standing_aside("ewc-usp-party-2028-11-07-dem", thu + timedelta(hours=2)))

    def test_weather_is_out_until_its_evening_and_from_its_first_minute(self):
        at = lambda h, m=0, d=30: datetime(2026, 12, d, h, m, tzinfo=pf.ET)      # noqa: E731
        la = "tc-temp-laxhigh-2026-12-31-gte70f"
        self.assertEqual((pf.weather(NYC)[1], pf.weather(la)[1], pf.weather("raincli-rain-daily-2026-12-31-klax")[1]),
                         (at(0, d=31), at(3, d=31), at(0, d=31)))                # rain: midnight Eastern in every city
        self.assertEqual([pf.weather(s)[1] for s in (DSM, GUST, GUST.replace("klga", "ksea"), SNOW, SNOW.replace("knyc", "kmsp"))],
                         [at(1, d=31), at(0, d=31), at(3, d=31), at(0, d=31), at(0, d=31)])                    # snow: too
        for slug, now, why in ((NYC, at(16, 59), "six hours before"), (NYC, at(17), None), (NYC, at(23, 59), None),
                               (NYC, at(0, d=31), "has begun"), (NYC, at(12, d=31), "has begun"),
                               (la, at(19, 59), "six hours before"), (la, at(20), None), (la, at(2, 30, 31), None),
                               (la, at(3, d=31), "has begun")):
            got = pf.standing_aside(slug, now)
            self.assertTrue(got is None if why is None else why in (got or ""), (slug, now, got))
        with mock.patch.object(pf, "kalshi_closed", lambda now: True):
            self.assertIn("closure", pf.standing_aside(la, at(22)))

    def test_a_coin_leaves_twelve_hours_before_its_price(self):
        at = lambda d, h, m=0: pf.standing_aside(BTC, datetime(2027, 1, d, h, m, tzinfo=pf.ET))      # noqa: E731
        self.assertEqual([at(2, 0), at(8, 4, 59), at(8, 5), at(8, 17), at(9, 1)], [None, None] + ["its last 12 hours"] * 3)
        self.assertEqual(at(7, 4), pf.CLOSED)                      # Kalshi's Thursday closure

    def test_the_days_whose_weather_pays_now(self):
        at = lambda h, m=0, d=30: datetime(2026, 12, d, h, m, tzinfo=pf.ET)      # noqa: E731
        slugs = [NYC, RAIN, "tc-temp-laxhigh-2026-12-31-gte70f", "tc-temp-nychigh-2027-01-01-gte42lt43f", SKI]
        ny, la = at(0, d=31), at(3, d=31)
        self.assertEqual([pf.weather_paying(slugs, now) for now in (at(17, 59), at(18), at(21), at(23, 59), ny, la)],
                         [frozenset(), {ny}, {ny, la}, {ny, la}, {la}, frozenset()])


class TestTwins(unittest.TestCase):
    def test_the_book_has_to_be_tight_and_two_sided(self):
        self.assertAlmostEqual(pf.kalshi_mid(kalshi("A", 0.40, 0.42))[0], 0.41)
        for m, why in [(kalshi("A", 0.40, 0.45), "wide"), (kalshi("A", 0, 0.03), "one-sided"),
                       (kalshi("A", 0.40, 0.41, size=3), "thin"),
                       (kalshi("A", 0.40, 0.41, status="finalized"), "finalized")]:
            p, reason = pf.kalshi_mid(m)
            self.assertIsNone(p)
            self.assertIn(why, reason)

    def test_a_temperatures_book_may_be_wide_or_have_no_bid(self):
        for bid, ask, p in ((0.16, 0.22, 0.19), (0.30, 0.50, 0.40), (0, 0.01, 0.005), (0, 0.03, 0.015), (0.98, 1, 0.99), (0.98, 0, 0.99),
                            (0.40, 0.42, 0.41)):
            self.assertAlmostEqual(pf.kalshi_mid(kalshi("A", bid, ask), True)[0], p)
        for m, why in [(kalshi("A", 0.30, 0.51), "wide"), (kalshi("A", 0, 0.04), "one-sided"), (kalshi("A", 0.96, 1), "one-sided"),
                       (kalshi("A", 0, 1), "one-sided"), (kalshi("A", 0, 0), "one-sided"), (kalshi("A", 0.3, 0.3), "one-sided"),
                       (kalshi("A", 0.40, 0.46, size=3), "thin"), (kalshi("A", 0, 0.01, size=3), "thin"),
                       (kalshi("A", 0.40, 0.46, status="closed"), "closed")]:
            self.assertEqual((pf.kalshi_mid(m, True)[0], why in pf.kalshi_mid(m, True)[1]), (None, True), m)

    def test_two_matches_are_no_match(self):
        tw = pf.Twin("KXPRESNOMR-28", "name", None)
        trump = kalshi("KXPRESNOMR-28-DJT", 0.05, 0.06, yes_sub_title="Donald J. Trump")
        jr = kalshi("KXPRESNOMR-28-DJTJR", 0.03, 0.04, yes_sub_title="Donald Trump Jr.")
        self.assertIs(pf.find_twin(tw, "Donald Trump", [trump, jr]), trump)
        self.assertIs(pf.find_twin(tw, "Donald Trump Jr", [trump, jr]), jr)
        self.assertIsNone(pf.find_twin(tw, "Donald Trump", [trump, dict(trump)]))
        self.assertIsNone(pf.find_twin(tw, "", [trump, kalshi("X", 0.1, 0.2, yes_sub_title="")]))

    def test_strike_has_to_be_strictly_above(self):
        tw = pf.twin_of("cpic-uscpi-dec-mom-2027-01-13-gt0pt2pct")
        up = kalshi("KXCPI-26DEC-T0.2", 0.4, 0.41, strike_type="greater", floor_strike=0.2)
        ge = kalshi("KXCPI-26DEC-B0.2", 0.4, 0.41, strike_type="greater_or_equal", floor_strike=0.2)
        self.assertIs(pf.find_twin(tw, "", [ge, up]), up)
        self.assertIsNone(pf.find_twin(tw, "", [ge]))

    def test_a_temperature_is_the_same_whole_degrees(self):
        temp = lambda k, kind, lo=None, hi=None: kalshi(k, 0.3, 0.32, strike_type=kind, floor_strike=lo, cap_strike=hi)   # noqa: E731
        low, mid, high = temp("LOW", "less", hi=42), temp("MID", "between", 42, 43), temp("HIGH", "greater", lo=49)
        ms = [low, mid, high, temp("ODD", "structured"), temp("BARE", "greater")]
        for ends, want in (("lt42f", low), ("gte50f", high), ("gte49f", None), ("lt43f", None), ("gte43lt44f", None)):
            tw = pf.twin_of("tc-temp-nychigh-2026-12-31-" + ends)
            self.assertIs(pf.find_twin(tw, "", ms), want, ends)

    def test_a_coin_is_the_same_strike_or_both_ends_of_a_range(self):
        strike = lambda kind, lo, hi=None: kalshi("KX", 0.3, 0.32, strike_type=kind, floor_strike=lo, cap_strike=hi)   # noqa: E731
        for slug, title, m, same in (
                (BTC, "$50,000 or above", strike("greater", 49999.99), True),
                (BTC, "$50,000 or above", strike("greater", 50000), False),                 # strictly above is another bet
                (BTC, "$50,000 or above", strike("greater", 49499.99), False),
                (BTC, "$50,000 or above", strike("between", 49999.99, 50499.99), False),
                (BTC, "$50,000 or above", strike("greater", None), False),
                ("cpcsol-sol-above-wk-2027-01-08-60", "$60 or above", strike("greater", 59.9999), True),
                ("cpcxrp-xrp-above-wk-2027-01-08-0p7", "$0.70 or above", strike("greater", 0.6999), True),
                ("cpcxrp-xrp-above-wk-2027-01-08-0p75", "$0.75 or above", strike("greater", 0.7399), False),
                (BTC_RANGE, "$50,000 to $50,499.99", strike("between", 50000, 50499.99), True),
                (BTC_RANGE, "$50,000 to $50,999.99", strike("between", 50000, 50499.99), False),       # one of them is wider
                (BTC_RANGE, "$50,000 to $50,499.99", strike("between", 49500, 49999.99), False),
                (BTC_RANGE, "$50,000 to $50,499.99", strike("greater", 50000), False),
                (BTC_RANGE, "", strike("between", 50000, 50499.99), False),
                (SOL_RANGE, "$60 to $60.99", strike("between", 60, 60.9999), True),
                ("cpc-btc-range-wk-2027-01-08-above-69000", "$69,000 or above", strike("greater", 68999.99), False)):
            self.assertEqual(pf.find_twin(pf.twin_of(slug), title, [m]) is m, same, (slug, title, m))

    def test_a_coin_stays_a_cent_inside_its_fair(self):
        book = lambda bid, ask: lambda path, params: {"markets": [       # noqa: E731
            kalshi("KXBTCD-27JAN0817-T49999.99", bid, ask, strike_type="greater", floor_strike=49999.99)]}
        fair = pf.twin_fairs({BTC: "$50,000 or above"}, 1000.0, book(0.50, 0.51))[0][BTC]
        self.assertEqual([round(fair.edge(side), 4) for side in ("bid", "ask")], [0.495, 0.515])
        for bid, ask, why in ((0, 0.01, "one-sided"), (0.50, 0.54, "wide")):                # the temperatures' rule is not theirs
            self.assertIn(why, pf.twin_fairs({BTC: ""}, 1000.0, book(bid, ask))[1][BTC])

    def test_a_coin_strike_past_the_end_of_kalshis_ladder_takes_the_limit_that_end_sets(self):
        """Jack 2027-01-02, of 81 such strikes the alert listed: "theze should quote"."""
        up = lambda k, bid, ask: kalshi(f"KXBTCD-27JAN0817-T{k}", bid, ask, strike_type="greater", floor_strike=k)   # noqa: E731
        ladder = [up(36499.99, 0.98, 0.99), up(36999.99, 0.97, 0.98), up(60499.99, 0, 0.02), up(60999.99, 0, 0.01)]
        low, high, inside = (f"cpc-btc-above-wk-2027-01-08-{k}" for k in (28000, 61500, 50000))
        get = lambda path, params: {"markets": ladder}   # noqa: E731
        fairs, why = pf.twin_fairs({low: "$28,000 or above", high: "$61,500 or above", inside: "$50,000 or above"}, 1000.0, get)
        # likelier than Kalshi's lowest strike: worth its bid at least, so a bid a cent under it and never an ask
        self.assertEqual((fairs[low].p, fairs[low].one_way, fairs[low].ticker), (0.98, "bid", "KXBTCD-27JAN0817-T36499.99"))
        self.assertEqual([round(fairs[low].edge(side), 4) for side in ("bid", "ask")], [0.97, 1.0])
        # a part of Kalshi's highest: worth its ask at most, so an ask a cent over it and never a bid
        self.assertEqual((fairs[high].p, fairs[high].one_way, fairs[high].ticker), (0.01, "ask", "KXBTCD-27JAN0817-T60999.99"))
        self.assertEqual([round(fairs[high].edge(side), 4) for side in ("bid", "ask")], [0.0, 0.02])
        # in a gap of the ladder, with nobody bidding for the strike over it: the strike under it is offered at 98c, and
        # that is all Kalshi says of it (true, and no use: an ask at 99c)
        self.assertEqual((why, fairs[inside].p, fairs[inside].one_way), ({}, 0.98, "ask"))
        # the same off the order books of the markets a pass quotes
        books = lambda path, params: {"markets": ladder, "orderbooks": [order_book(m) for m in ladder[:2]]}   # noqa: E731
        again = pf.known_fairs({low: fairs[low].ticker}, 1000.0, books)[0][low]
        self.assertEqual((again.p, again.one_way), (0.98, "bid"))
        # nobody bids for Kalshi's lowest strike, or it is closed: no limit, no quote
        ladder[0] = up(36499.99, 0, 0.99)
        self.assertEqual(pf.twin_fairs({low: ""}, 1000.0, get), ({}, {low: "Kalshi: no bid at the end of its ladder"}))
        ladder[0] = {**up(36499.99, 0.98, 0.99), "status": "closed"}
        self.assertEqual(pf.twin_fairs({low: ""}, 1000.0, get), ({}, {low: "Kalshi: closed"}))
        ladder[0] = up(36499.99, 0.98, 0.99)
        self.addCleanup(pf._coin_ends, True)
        pf._coin_ends(False)                     # the file coin_ends_off.txt: as before
        self.assertEqual(pf.twin_fairs({low: ""}, 1000.0, get), ({}, {low: "no match in KXBTCD-27JAN0817"}))
        self.assertEqual(pf.known_fairs({low: fairs[low].ticker}, 1000.0, books), ({}, {low: "no match in KXBTCD-27JAN0817"}))

    def test_a_range_inside_the_end_of_kalshis_ranges_is_worth_at_most_that_end(self):
        cut = lambda k, kind, lo, hi, bid, ask: kalshi(f"KXBTC-27JAN0817-{k}", bid, ask, strike_type=kind, floor_strike=lo, cap_strike=hi)   # noqa: E731
        ranges = [cut("T37000", "less", None, 37000, 0.01, 0.03), cut("B37250", "between", 37000, 37499.99, 0, 0.01),
                  cut("T60999.99", "greater", 60999.99, None, 0, 0.01)]
        get = lambda path, params: {"markets": ranges}   # noqa: E731
        slug = "cpc-btc-range-wk-2027-01-08-{}".format
        titles = {slug(28000): "$28,000 to $28,499.99", slug("below-28000"): "$27,999.99 or below", slug(36500): "$36,500 to $36,999.99",
                  slug(61000): "$61,000 to $61,499.99", slug("above-67000"): "$67,000 or above",
                  slug(36800): "$36,800 to $37,299.99", slug(45000): "$45,000 to $45,499.99"}
        fairs, why = pf.twin_fairs(titles, 1000.0, get)
        self.assertEqual({s[-11:]: (f.p, f.one_way, f.ticker[-6:]) for s, f in fairs.items()}, {
            "01-08-28000": (0.03, "ask", "T37000"), "below-28000": (0.03, "ask", "T37000"), "01-08-36500": (0.03, "ask", "T37000"),
            "01-08-61000": (0.01, "ask", "999.99"), "above-67000": (0.01, "ask", "999.99")})
        self.assertEqual(round(fairs[slug(28000)].edge("ask"), 4), 0.04)
        # one that reaches past Kalshi's end, and one Kalshi would have in the middle of its ranges: nothing says what they are worth
        self.assertEqual(why, dict.fromkeys((slug(36800), slug(45000)), "no match in KXBTC-27JAN0817"))

    def test_a_coin_strike_between_two_of_kalshis_is_on_the_line_between_them(self):
        up = lambda k, bid, ask: kalshi(f"KXXRPD-27JAN0817-T{k}", bid, ask, strike_type="greater", floor_strike=k)   # noqa: E731
        xrp = "cpcxrp-xrp-above-wk-2027-01-08-0p75"
        read = lambda *ms: pf.twin_fairs({xrp: "$0.75000 or above"}, 1000.0, lambda path, params: {"markets": list(ms)})   # noqa: E731
        far = [up(0.7199, 0.48, 0.49), up(0.7799, 0.12, 0.13)]            # further off than the two beside it
        fair = read(*far, up(0.7399, 0.33, 0.34), up(0.7599, 0.20, 0.22))[0][xrp]
        self.assertEqual((round(fair.p, 4), fair.one_way, [round(x, 4) for x in fair.mids], fair.width), (0.2719, "", [0.335, 0.21], 0.02))
        self.assertEqual(fair.ticker, "KXXRPD-27JAN0817-T0.7399,KXXRPD-27JAN0817-T0.7599")
        self.assertEqual([round(fair.edge(side), 4) for side in ("bid", "ask")], [0.2619, 0.2819])       # a cent inside, like any coin
        rows = [up(0.7399, 0.33, 0.34), up(0.7599, 0.20, 0.22)]
        books = lambda path, params: {"markets": rows, "orderbooks": [order_book(m) for m in rows]}   # noqa: E731
        self.assertEqual(round(pf.known_fairs({xrp: fair.ticker}, 1000.0, books)[0][xrp].p, 4), 0.2719)
        # only the less likely strike has a bid, its book no fair: that limit alone, from below
        fair = read(up(0.7399, 0.96, 1.0), up(0.7599, 0.96, 1.0))[0][xrp]
        self.assertEqual((fair.p, fair.one_way, fair.ticker), (0.96, "bid", "KXXRPD-27JAN0817-T0.7599"))
        # only the likelier one is offered: from above
        fair = read(up(0.7399, 0, 0.02), up(0.7599, 0, 0.02))[0][xrp]
        self.assertEqual((fair.p, fair.one_way, fair.ticker), (0.02, "ask", "KXXRPD-27JAN0817-T0.7399"))
        # a limit each way and no fair book between them: a guess, not quoted
        self.assertEqual(read(up(0.7399, 0.30, 0.40), up(0.7599, 0.25, 0.35)), ({}, {xrp: "Kalshi: no tight book beside its strike"}))

    def test_rain_is_one_read_and_an_event_for_each_city(self):
        calls = []

        def get(path, params):
            calls.append(params["event_ticker"])
            return {"markets": [kalshi("KXRAIN-26DEC31-SEA", 0.70, 0.72), kalshi("KXRAIN-26DEC31-MIA", 0.10, 0.11)]}
        mia, ord_ = "raincli-rain-daily-2026-12-31-kmia", "raincli-rain-daily-2026-12-31-kord"
        fairs, why = pf.twin_fairs(dict.fromkeys((RAIN, mia, ord_), ""), 1000.0, get)
        self.assertEqual(calls, ["KXRAIN-26DEC31"])
        self.assertEqual({s: (round(f.p, 3), f.event, f.slack) for s, f in fairs.items()},
                         {RAIN: (0.71, "KXRAIN-26DEC31-SEA", 0.0), mia: (0.105, "KXRAIN-26DEC31-MIA", 0.0)})
        self.assertEqual(list(why), [ord_])

    def test_one_read_per_event_and_a_failed_read_says_nothing(self):
        calls = []

        def get(path, params):
            calls.append(params["event_ticker"])
            if params["event_ticker"] == "KXPRESPARTY-2028":
                raise OSError("down")
            return {"markets": [kalshi("KXFEDDECISION-27JAN-H0", 0.90, 0.92),
                                kalshi("KXFEDDECISION-27JAN-C25", 0.05, 0.12)]}
        fairs, why = pf.twin_fairs({
            "rdc-usfed-fomc-2027-01-27-nochng": "", "rdc-usfed-fomc-2027-01-27-cut25": "",
            "rdc-usfed-fomc-2027-01-27-hike50": "", "ewc-usp-party-2028-11-07-dem": ""}, 1000.0, get)
        self.assertEqual(sorted(calls), ["KXFEDDECISION-27JAN", "KXPRESPARTY-2028"])
        self.assertEqual(list(fairs), ["rdc-usfed-fomc-2027-01-27-nochng"])
        self.assertAlmostEqual(fairs["rdc-usfed-fomc-2027-01-27-nochng"].p, 0.91)
        self.assertEqual(sorted(why), ["rdc-usfed-fomc-2027-01-27-cut25", "rdc-usfed-fomc-2027-01-27-hike50"])


    def test_only_the_states_may_sit_past_their_fair(self):
        party = "ewc-usp-party-2028-11-07-dem"
        fairs, _ = pf.twin_fairs({party: ""}, 1000.0,
                                 lambda path, params: {"markets": [kalshi("KXPRESPARTY-2028-D", 0.55, 0.56)]})
        self.assertEqual(fairs[party].slack, 0.0)
        self.assertEqual(pf.Fair(0.4, pf.SKI_BAND, "ski", "E", 0.0).slack, 0.0)

    def test_the_states_are_one_read_of_the_series(self):
        dem, rep, wide, none = (f"pvwc-usp-{x}-2028-11-07-{p}" for x, p in
                                (("tx", "dem"), ("tx", "rep"), ("pa", "dem"), ("dc", "dem")))
        calls = []

        def get(path, params):
            calls.append(params)
            return {"markets": [kalshi("KXPRESSTATE-TX-28-D", 0.45, 0.46), kalshi("KXPRESSTATE-TX-28-R", 0.53, 0.54),
                                kalshi("KXPRESSTATE-PA-28-D", 0.60, 0.70)]}
        fairs, why = pf.twin_fairs(dict.fromkeys((dem, rep, wide, none), "Democratic Party"), 1000.0, get)
        self.assertEqual(calls, [{"series_ticker": "KXPRESSTATE", "limit": 1000}])
        self.assertEqual({s: (round(f.p, 4), f.event, f.slack) for s, f in fairs.items()},
                         {dem: (0.455, "KXPRESSTATE-TX-28", 0.01), rep: (0.535, "KXPRESSTATE-TX-28", 0.01)})
        self.assertEqual(why, {wide: "Kalshi: wide book", none: "no match in KXPRESSTATE-DC-28"})

        def down(path, params):
            raise OSError("down")
        self.assertEqual(pf.twin_fairs({dem: ""}, 1000.0, down), ({}, {}))


def snow(series, k, bid, ask, size=100, day="01APR27", **kw):
    return kalshi(f"{series}-{day}-{k}", bid, ask, size, event_ticker=f"{series}-{day}",
                  strike_type="greater", floor_strike=k, **kw)


class TestPairs(unittest.TestCase):
    """The markets polymarket_match found."""
    def setUp(self):
        self.addCleanup(pf.use_pairs, {}, {})

    def test_a_pair_answers_everything_the_bot_asks(self):
        self.assertIsNone(pf.covers(ANN))
        pf.use_pairs({ANN: pair(), BO: pair("KXU3-26DEC-T3.8", me=False, dir=-1, bets=["release:2027-01-08"])}, {CY: "Oscar Winner: Best Actor"})
        tw = pf.twin_of(ANN)
        self.assertEqual((tw.event, tw.how, tw.key), ("KXOSCARACTO-27", "ticker", "A"))
        self.assertEqual((pf.covers(ANN), pf.family(ANN), pf.event_of(ANN)), ("twin", "auto", "KXOSCARACTO-27"))
        self.assertEqual([(pf.exclusive(s), pf.direction(s), pf.groups(s, "x")) for s in (ANN, BO)],
                         [(True, 1, ["person:ann lee"]), (False, -1, ["release:2027-01-08"])])
        self.assertEqual((pf.covers(CY), pf.siblings()), (None, {CY: "Oscar Winner: Best Actor"}))
        self.assertEqual(pf.twin_of(BO).key, "T3.8")

    def test_which_markets_are_elections(self):
        pf.use_pairs({ANN: pair(cat="Entertainment"), BO: pair("GOVPARTYMS-27-D", cat="Elections"), CY: pair()}, {})
        for slug, want in ((BO, True), ("pvwc-usp-tx-2028-11-07-dem", True), ("ewc-usp-party-2028-11-07-rep", True),
                           ("ewc-pres-fra-2027-04-11-marlep", True), ("pvwc-uspp-sc-2028-01-22-dem-jonoss", True),
                           (ANN, False), (CY, False), (SKI, False), ("rdc-usfed-fomc-2027-01-27-cut50", False),
                           ("nfpc-usnfp-sa-december-2027-01-08-gt0", False), ("cbbc-duke-unc", False)):
            self.assertIs(pf.election(slug), want, slug)       # CY: a pair saved before pairs had a category

    def test_which_size_a_market_rests(self):
        jobs, boj = "urc-usunemp-sa-december-2027-01-08-gt3pt8pct", "rdc-boj-2027-01-22-hike25"
        pf.use_pairs({ANN: pair(cat="Entertainment"), BO: pair("GOVPARTYMS-27-D", cat="Elections"),
                      jobs: pair("KXU3-26DEC-T3.8", cat="Economics"), boj: pair("KXCBDECISIONJAPAN-27JAN21-H25", cat="Economics")}, {})
        for slug, want in ((BO, "election"), ("pvwc-usp-tx-2028-11-07-dem", "election"), (SKI, "ski"), (jobs, "us_data"),
                           ("rdc-usfed-fomc-2027-01-27-cut50", "us_data"), ("nfpc-usnfp-sa-december-2027-01-08-gt0", "us_data"),
                           ("cpic-uscpi-dec-yoy-2027-01-13-gt2pt5pct", "us_data"), ("gdpc-us-saa-q4-2027-01-28-gt1pt0", "us_data"),
                           ("tac-oscars-2027-03-14-bestact-a", "awards"), ("tac-gg-2027-01-10-bestdir-b", "awards"),
                           (boj, ""), (ANN, ""), ("cbbc-duke-unc", "")):
            self.assertEqual(pf.size_kind(slug), want, slug)

    def test_which_markets_jack_sized_by_name(self):
        """Jack 2027-01-01: "Raise other elections to 150 a side. Central banks to 100, season long
        sports to 100." """
        boj, gov, goals = "rdc-boj-2027-01-22-hike25", "usgubewc-ms-2027-11-02-dem", "aachc-nhl-plrgoals40-2027-04-10-artpan"
        pf.use_pairs({ANN: pair(cat="Entertainment"), BO: pair("GOVPARTYMS-27-D", cat="Elections"), CY: pair(),
                      boj: pair("KXCBDECISIONJAPAN-27JAN21-H25", cat="Economics")}, {})
        for slug, want in ((BO, "election_other"), (boj, "central_bank"), ("rdc-ecb-2027-02-04-cut25", "central_bank"),
                           (goals, "sports"), ("rdc-usfed-fomc-2027-01-27-cut50", ""), ("pvwc-usp-tx-2028-11-07-dem", ""),
                           ("enwc-uspres-nom-dem-2028-gavnew", ""), (gov, ""), (ANN, ""), (CY, ""), (SKI, ""),
                           ("cpic-uscpi-dec-yoy-2027-01-13-gt2pt5pct", ""), ("tac-oscars-2027-03-14-bestact-a", ""), ("cbbc-duke-unc", "")):
            self.assertEqual(pf.size_name(slug), want, slug)
        c = pm.Config.fair_test()
        size = lambda slug: (c.levels_for(slug)[0][1], c.levels_own(slug)[0][1])
        plain = c.levels[0][1]
        self.assertEqual([size(s) for s in (BO, boj, goals)], [(150.0, 150.0), (100.0, 100.0), (100.0, 100.0)])
        self.assertEqual([size(s) for s in ("pvwc-usp-tx-2028-11-07-dem", "rdc-usfed-fomc-2027-01-27-cut50", ANN)],
                         [(100.0, plain), (100.0, plain), (plain, plain)])

    def test_a_market_named_by_jack_goes_by_its_own_price_whatever_the_matching_found(self):
        """Jack 2027-01-01: "Quote government shutdown at 50"."""
        gov, = pf.po.NAMED
        self.assertEqual((pf.covers(gov), pf.family(gov), pf._own(gov), pf.election(gov), pf.size_kind(gov), pf.size_name(gov)),
                         ("book", "other", "other", False, "", ""))
        pf.use_pairs({}, {gov: "Government shutdown"})          # Kalshi's event found, and no market of it that is the same
        self.assertEqual((pf.covers(gov), pf._ruled(gov), pf.twin_of(gov)), ("book", True, None))
        c = pm.Config.fair_test()
        self.assertEqual((c.levels_for(gov), c.levels_own(gov)), (c.levels, c.levels))
        self.assertEqual(c.levels[0][1], 50.0)

    def test_a_rule_written_by_hand_wins(self):
        dem = "pvwc-usp-tx-2028-11-07-dem"
        pf.use_pairs({dem: pair("KXOTHER-28-D"), SKI: pair("KXVAILSNOW-27-1")}, {})
        self.assertEqual((pf.twin_of(dem).event, pf.family(dem), pf.covers(SKI)), ("KXPRESSTATE-TX-28", "states", "ski"))

    def test_when_it_stands_aside(self):
        pf.use_pairs({ANN: pair(), BO: pair(off="information risk: hold")}, {})
        noon = lambda *d: datetime(*d, 17, tzinfo=timezone.utc)                      # noqa: E731
        self.assertIsNone(pf.standing_aside(ANN, noon(2027, 1, 18)))
        self.assertIn("nominations", pf.standing_aside(ANN, noon(2027, 1, 20)))
        self.assertIsNone(pf.standing_aside(ANN, noon(2027, 1, 22)))
        self.assertIn("show", pf.standing_aside(ANN, noon(2027, 3, 12)))
        self.assertIn("closure", pf.standing_aside(ANN, datetime(2026, 12, 31, 9, tzinfo=timezone.utc)))
        self.assertEqual(pf.standing_aside(BO, noon(2027, 1, 18)), "information risk: hold")

    def test_pairs_are_read_a_hundred_at_a_time(self):
        n = pf.TICKERS_A_READ + 1
        slugs = [f"oscw-2027-03-14-p{i:03d}" for i in range(n)]
        pf.use_pairs({s: pair(f"KXOSCARACTO-27-P{i}") for i, s in enumerate(slugs)}, {})
        calls = []

        def get(path, params):
            calls.append(params)
            if len(calls) == 2:
                raise OSError("down")
            return {"markets": [kalshi(t, 0.40, 0.41) for t in params["tickers"].split(",") if t != "KXOSCARACTO-27-P0"]}
        fairs, why = pf.twin_fairs(dict.fromkeys(slugs, "x"), 1000.0, get)
        self.assertEqual([len(c["tickers"].split(",")) for c in calls], [pf.TICKERS_A_READ, 1])
        self.assertEqual((len(fairs), fairs[slugs[1]].ticker, fairs[slugs[1]].event), (n - 2, "KXOSCARACTO-27-P1", "KXOSCARACTO-27"))
        self.assertEqual(why, {slugs[0]: "no match in KXOSCARACTO-27"})             # the last one's read failed: it says nothing


class TestCurve(unittest.TestCase):
    """A day's temperature Kalshi cuts at other degrees: read off a line through its whole event."""
    TRUE = [NormalDist(46, 3).cdf(b) - NormalDist(46, 3).cdf(a) for a, b in ((-99, 42.5), (42.5, 44.5), (44.5, 46.5),
                                                                              (46.5, 48.5), (48.5, 50.5), (50.5, 199))]

    def fairs(self, rows, *slugs):
        got = [pf._curve_fair(s, "E", rows, 5.0) for s in slugs or OVER]
        return [f.p if f else why for f, why in got]

    def test_one_degree_over(self):
        ps = self.fairs(highs())
        self.assertAlmostEqual(sum(ps), 1.0)
        for p, true in zip(ps, self.TRUE):
            self.assertAlmostEqual(p, true, delta=0.012)
        f, _ = pf._curve_fair(OVER[1], "E", highs(), 5.0)
        self.assertEqual((f.band, f.source, f.event, f.ts, len(f.mids)), (pf.TWIN_BAND, "twin", "E", 5.0, 6))
        self.assertEqual(f.ticker.split(","), [m["ticker"] for m in highs()])      # by degree, its middles beside it
        self.assertAlmostEqual(f.mids[1], (float(highs()[1]["yes_bid_dollars"]) + float(highs()[1]["yes_ask_dollars"])) / 2)

    def test_at_kalshis_own_degrees_it_is_kalshis_price(self):
        rows = highs()
        mids = [(float(m["yes_bid_dollars"]) + float(m["yes_ask_dollars"])) / 2 for m in rows]
        own = [NYC.replace("gte42lt43f", x) for x in ("lt42f", "gte42lt43f", "gte44lt45f", "gte46lt47f", "gte48lt49f", "gte50f")]
        for p, mid in zip(self.fairs(rows, *own), mids):
            self.assertAlmostEqual(p, mid / sum(mids))
        self.assertEqual(self.fairs(rows[::-1]), self.fairs(rows))

    def test_an_event_that_is_all_but_decided(self):
        rows = [{**m, "yes_bid_dollars": "0.0000", "yes_ask_dollars": "0.0100"} for m in highs()]
        rows[2].update(yes_bid_dollars="0.9900", yes_ask_dollars="1.0000")
        self.assertEqual(set(self.fairs(rows)), {"Kalshi: one range is all but certain"})      # 44 or 45 it does not say
        rows[1]["yes_ask_dollars"] = rows[3]["yes_ask_dollars"] = "0.0400"
        ps = self.fairs(rows)
        self.assertAlmostEqual(sum(ps), 1.0)
        self.assertAlmostEqual(ps[1], ps[2], delta=0.05)

    def test_when_there_is_no_line(self):
        wide, off, shut = highs(), highs(), highs()
        wide[3]["yes_ask_dollars"] = str(float(wide[3]["yes_bid_dollars"]) + 0.06)
        self.assertEqual(pf._curve_fair(OVER[3], "E", wide, 5.0, True)[0].width, 0.06)        # a temperature's may be, to 20
        for m in (wide[3], wide[2]):
            m["yes_ask_dollars"] = str(float(m["yes_bid_dollars"]) + 0.19)
        self.assertEqual({pf._curve_fair(s, "E", wide, 5.0, True)[1] for s in OVER}, {"Kalshi: its event does not add up"})
        for m in (wide[3], wide[2]):
            m["yes_bid_dollars"] = str(float(m["yes_ask_dollars"]) - 0.21)
        self.assertEqual(pf._curve_fair(OVER[3], "E", wide, 5.0, True)[1], "Kalshi: wide book in its event")
        for m in off:
            m["yes_bid_dollars"], m["yes_ask_dollars"] = (str(float(m[k]) + 0.02) for k in ("yes_bid_dollars", "yes_ask_dollars"))
        shut[0]["status"] = "closed"
        for rows, word in ((wide, "wide"), (off, "add up"), (shut, "closed"), (highs()[1:], "no match"), (highs()[:-1], "no match"),
                           (highs()[:2] + highs()[3:], "no match"), (highs() + [kalshi("KXHIGHNY-26DEC31-X", 0.1, 0.12)], "no match")):
            self.assertIn(word, self.fairs(rows)[0])

    def answers(self, rows, extra=None, fail=""):
        """Kalshi with `rows`; `extra`: ticker -> levels its order book has besides."""
        asked = []

        def get(path, params):
            asked.append((path.rsplit("/", 1)[1], params))
            if fail and path.endswith(fail):
                raise OSError("down")
            if path == "/markets/orderbooks":
                books = {m["ticker"]: order_book(m) for m in rows}
                for t, levels in (extra or {}).items():
                    books[t]["orderbook_fp"]["yes_dollars"] += levels
                return {"orderbooks": [books[t] for t in params["tickers"]]}
            return {"markets": rows}
        return get, asked

    def test_a_strike_kalshi_has_is_its_market_and_one_it_lacks_the_line(self):
        get, asked = self.answers(highs())
        fairs, why = pf.twin_fairs(dict.fromkeys([NYC] + OVER, ""), 5.0, get)
        self.assertEqual((sorted(fairs), why), (sorted([NYC] + OVER), {}))
        self.assertEqual((fairs[NYC].ticker, fairs[NYC].mids), ("KXHIGHNY-26DEC31-B42.5", ()))
        self.assertEqual([f for f, _ in asked], ["markets", "markets", "orderbooks"])              # six lines, one read
        self.assertEqual([round(fairs[s].p, 6) for s in OVER], [round(p, 6) for p in self.fairs(highs())])
        again, _ = pf.known_fairs({s: f.ticker for s, f in fairs.items()}, 6.0, get)
        self.assertEqual({s: round(f.p, 6) for s, f in again.items()}, {s: round(f.p, 6) for s, f in fairs.items()})

    def test_a_level_under_ten_contracts_is_not_there(self):
        rows = highs()
        best = float(rows[2]["yes_bid_dollars"])
        get, _ = self.answers(rows, {rows[2]["ticker"]: [[f"{best + 0.01:.4f}", "3.00"]]})
        fairs, _ = pf.twin_fairs(dict.fromkeys(OVER, ""), 5.0, get)
        self.assertEqual([round(fairs[s].p, 6) for s in OVER], [round(p, 6) for p in self.fairs(rows)])
        rows[2]["yes_bid_size_fp"] = "9"                        # nothing deeper in the book but 5 at 1c
        fairs, why = pf.twin_fairs(dict.fromkeys(OVER, ""), 5.0, get)
        self.assertEqual((fairs, set(why.values())), ({}, {"Kalshi: wide book in its event"}))

    def test_a_temperature_behind_a_thin_touch_is_priced_one_level_deeper(self):
        rows = highs()
        bid, ask = (float(rows[1][k]) for k in ("yes_bid_dollars", "yes_ask_dollars"))
        self.assertEqual(rows[1]["ticker"], "KXHIGHNY-26DEC31-B42.5")
        rows[1]["yes_bid_size_fp"] = "9"                        # its bid; the ask holds 500
        for below, p, no in ((0.01, (bid - 0.01 + ask) / 2, None), (0.03, (bid - 0.03 + ask) / 2, None)):
            get, asked = self.answers(rows, {rows[1]["ticker"]: [[f"{bid - below:.4f}", "10.00"]]})
            fairs, why = pf.twin_fairs({NYC: ""}, 5.0, get)
            self.assertEqual([f for f, _ in asked], ["markets", "markets", "orderbooks"])
            self.assertEqual((why.get(NYC), NYC in fairs), (no, p is not None))
            again, _ = pf.known_fairs({NYC: rows[1]["ticker"]}, 5.0, get)                 # what a pass reads
            self.assertEqual(again, fairs)
            if below == 0.03:                                   # and that is a wide book, which has its own switch
                self.assertEqual(pf.twin_fairs({NYC: ""}, 5.0, get, wide=False), ({}, {NYC: pf.WIDE}))
                self.assertEqual(pf.known_fairs({NYC: rows[1]["ticker"]}, 5.0, get, wide=False), ({}, {NYC: pf.WIDE}))
            if p:
                self.assertAlmostEqual(fairs[NYC].p, p)
                self.assertEqual((fairs[NYC].ticker, fairs[NYC].mids, fairs[NYC].band), (rows[1]["ticker"], (), pf.TWIN_BAND))
            asked.clear()                                       # switched off, it has no fair and costs no read
            self.assertEqual(pf.twin_fairs({NYC: ""}, 5.0, get, False), ({}, {NYC: pf.THIN}))
            self.assertEqual(len(asked), 1)
            self.assertEqual(pf.known_fairs({NYC: rows[1]["ticker"]}, 5.0, get, False), ({}, {NYC: pf.THIN}))

    def test_a_temperature_in_a_wide_or_one_sided_book(self):
        rows = highs()
        out = NYC.replace("gte42lt43f", "gte50f")               # Kalshi sells it at 1c and nobody bids
        rows[1].update(yes_bid_dollars="0.0900", yes_ask_dollars="0.1500")
        rows[5].update(yes_bid_dollars="0.0000", yes_ask_dollars="0.0100")
        get, asked = self.answers(rows)
        fairs, why = pf.twin_fairs({NYC: "", out: ""}, 5.0, get)
        self.assertEqual(([f for f, _ in asked], why), (["markets", "markets", "orderbooks"], {}))
        self.assertEqual([(round(fairs[s].p, 4), fairs[s].width, fairs[s].band) for s in (NYC, out)],
                         [(0.12, 0.06, pf.TWIN_BAND), (0.005, 0.01, pf.TWIN_BAND)])
        self.assertEqual(pf.known_fairs({s: f.ticker for s, f in fairs.items()}, 5.0, get)[0], fairs)
        asked.clear()
        self.assertEqual(pf.twin_fairs({NYC: "", out: ""}, 5.0, get, wide=False), ({}, {NYC: pf.WIDE, out: pf.ONE_SIDED}))
        self.assertEqual(len(asked), 1)
        wet = kalshi("KXRAIN-26DEC31-SEA", 0.40, 0.46)          # rain as before
        self.assertEqual(pf.twin_fairs({RAIN: ""}, 5.0, self.answers([wet])[0]), ({}, {RAIN: pf.WIDE}))

    def test_a_full_touch_is_the_price_as_before_and_rain_stays_at_the_touch(self):
        get, asked = self.answers(highs())
        self.assertEqual(pf.twin_fairs({NYC: ""}, 5.0, get), pf.twin_fairs({NYC: ""}, 5.0, get, False))
        self.assertEqual([f for f, _ in asked], ["markets"] * 2)
        some = {NYC: "KXHIGHNY-26DEC31-B42.5"}
        self.assertEqual(pf.known_fairs(some, 5.0, get), pf.known_fairs(some, 5.0, get, False))
        wet = kalshi("KXRAIN-26DEC31-SEA", 0.40, 0.41, size=9)
        get, asked = self.answers([wet], {wet["ticker"]: [["0.3900", "50.00"]]})
        self.assertEqual(pf.twin_fairs({RAIN: ""}, 5.0, get), ({}, {RAIN: pf.THIN}))
        self.assertEqual(len(asked), 1)
        self.assertEqual(pf.known_fairs({RAIN: wet["ticker"]}, 5.0, get), ({}, {RAIN: pf.THIN}))

    def test_a_failed_read_or_a_missing_market_says_nothing(self):
        for fail in ("orderbooks", "markets"):
            get, _ = self.answers(highs(), fail=fail)
            self.assertEqual(pf.twin_fairs(dict.fromkeys(OVER, ""), 5.0, get), ({}, {}), fail)
        get, _ = self.answers(highs()[1:])
        self.assertEqual(pf.known_fairs({OVER[1]: ",".join(m["ticker"] for m in highs()[1:]) + ",GONE"}, 5.0,
                                        lambda path, params: get(path, {"tickers": [t for t in params["tickers"] if t != "GONE"]})
                                        if path.endswith("orderbooks") else get(path, params)), ({}, {}))
        self.assertIn("no match", pf.twin_fairs({OVER[1]: ""}, 5.0, self.answers([])[0])[1][OVER[1]])


class TestSnowDayLimits(unittest.TestCase):
    """0.1 inch of snow is worth no more than what Kalshi sells a trace of it for."""
    def test_kalshis_price_on_a_trace_is_the_highest_bid(self):
        asked, day = [], "KXSNOW-26DEC31-"
        rows = [kalshi(day + "NYC", 0.30, 0.34), kalshi(day + "ORD", 0.30, 0.34, size=3), kalshi(day + "PHL", 0, 0),
                kalshi(day + "MSP", 0.5, 0.6, status="closed")]

        def get(path, params):
            asked.append(params["event_ticker"])
            return {"markets": rows}
        at = lambda s: SNOW.replace("knyc", s)                  # noqa: E731
        got = pf.snow_day_limits([at(s) for s in ("knyc", "kord", "kphl", "kmsp", "kbuf")] + [NYC, SKI], get)
        self.assertEqual((got, asked), ({SNOW: (0.34, None)}, ["KXSNOW-26DEC31"]))

    def test_a_failed_read_says_nothing(self):
        def down(path, params):
            raise OSError("down")
        self.assertEqual(pf.snow_day_limits([SNOW], down), {})


class TestSnowLimits(unittest.TestCase):
    MAR31 = "skistc-stratton-2027-03-31-"

    def limits(self, markets, *slugs):
        calls = []

        def get(path, params):
            calls.append(params["series_ticker"])
            return {"markets": markets}
        return pf.snow_limits(slugs, get), calls

    def test_kalshis_ladder_holds_both_sides_back(self):
        s = "KXSTRATTONSNOW"
        rows = [snow(s, 80, 0.69, 0.86), snow(s, 100, 0.41, 0.49), snow(s, 120, 0.24, 0.34)]
        got, calls = self.limits(rows, self.MAR31 + "100in", self.MAR31 + "110in", self.MAR31 + "60in",
                                 "skistc-stratton-2027-01-31-100in", "skistc-vail-2027-03-31-100in")
        self.assertEqual(calls, [s])                                  # Kalshi has no Vail
        self.assertEqual(got, {self.MAR31 + "100in": (0.49, 0.41), self.MAR31 + "110in": (0.49, 0.24),
                               self.MAR31 + "60in": (None, 0.69)})    # January's date has no match

    def test_thin_empty_and_closed_quotes_are_no_limit(self):
        s = "KXSTRATTONSNOW"
        rows = [snow(s, 100, 0.41, 0.49, size=3), snow(s, 90, 0, 1.0), snow(s, 95, 0.5, 0.52, status="finalized")]
        self.assertEqual(self.limits(rows, self.MAR31 + "100in")[0], {self.MAR31 + "100in": (None, None)})

    def test_a_failed_read_says_nothing(self):
        def down(path, params):
            raise OSError("down")
        self.assertEqual(pf.snow_limits([self.MAR31 + "100in"], down), {})

    def test_the_edge_takes_the_tighter_of_the_two(self):
        f = pf.Fair(0.50, 0.04, "ski", "E", 0.0, 0.0, "", 0.49, 0.41)
        self.assertEqual((f.edge("bid"), f.edge("ask")), (0.49, 0.50))
        f = pf.Fair(0.40, 0.04, "ski", "E", 0.0, 0.0, "", 0.49, 0.41)
        self.assertEqual((f.edge("bid"), f.edge("ask")), (0.40, 0.41))
        f = pf.Fair(0.40, 0.03, "twin", "E", 0.0, 0.01)
        self.assertEqual((round(f.edge("bid"), 9), round(f.edge("ask"), 9)), (0.41, 0.39))


class TestSki(unittest.TestCase):
    def test_events_take_the_strike_just_under_the_number(self):
        ev = pf.ski_events({SKI: (0.40, 0.43), "skistc-vail-2027-01-15-120in": (None, 0.05),
                            "skistc-vail-2026-12-29-80in": (0.5, 0.6)}, MON)
        self.assertEqual(list(ev), ["skistc-vail-2027-01-15"])        # tomorrow's date is out
        row = ev["skistc-vail-2027-01-15"]
        self.assertEqual((row["start"], row["end"]), ("2026-10-01", "2027-01-15"))
        self.assertAlmostEqual(row["strikes"][SKI], 99.95)
        self.assertEqual(row["books"], {SKI: [40, 43]})               # no anchor without both sides

    def test_wet_late_and_failed_resorts_stay_out(self):
        ago = lambda m: (MON - timedelta(minutes=m)).isoformat()
        for st, why in [(None, "no reading"), ({"error": "x", "why": "no gauge", "wet": False}, "no gauge"),
                        ({"error": "x", "wet": True}, "now"), ({"error": "x"}, "no weather"),
                        ({"wet": None}, "no weather"), ({"wet": True}, "now"),
                        ({"wet": False, "last_wet_at": ago(30)}, "last hour"),
                        ({"wet": False, "last_wet_at": "soon"}, "unreadable"),
                        ({"wet": False, "last_wet_at": ago(90), "stale_cli": True}, "late")]:
            self.assertIn(why, pf.ski_out(st, MON) or "")
        self.assertIsNone(pf.ski_out({"wet": False, "last_wet_at": ago(90)}, MON))
        self.assertIsNone(pf.ski_out({"wet": False}, MON))

    def test_child_reads_books_without_our_size_and_writes_both_files(self):
        root = tempfile.mkdtemp()
        day = (datetime.now(pf.ET) + timedelta(days=20)).date().isoformat()
        a, b = f"skistc-vail-{day}-100in", f"skistc-aspen-{day}-90in"
        pf.write_json(os.path.join(root, "ski_in.json"),
                      {"slugs": [a, b], "own": {a: {"bid": {"4100": 50.0}, "ask": {}}}})
        seen = {}

        class Client:
            def book(self, slug):
                return {"bids": [{"px": {"value": "0.41"}, "qty": "50"}, {"px": {"value": "0.40"}, "qty": "90"}],
                        "offers": [{"px": {"value": "0.43"}, "qty": "70"}]}

        def write_fair(path, events):
            seen.update(events)
            pf.write_json(path, {"markets": {a: {"p": 0.4, "event": f"skistc-vail-{day}"},
                                             b: {"p": 0.6, "event": f"skistc-aspen-{day}"}},
                                 "event_state": {f"skistc-vail-{day}": {"wet": False},
                                                 f"skistc-aspen-{day}": {"wet": True}}})
            return 1, 1
        self.assertEqual(pf.ski_child(root, Client(), write_fair), (1, 1))
        self.assertEqual(seen[f"skistc-vail-{day}"]["books"], {a: [40, 43]})     # 41 was all ours
        slim = pf.read_json(os.path.join(root, "ski.json"))
        self.assertEqual(slim["markets"], {a: {"p": 0.4, "event": f"skistc-vail-{day}"}})
        self.assertEqual(slim["out"], {f"skistc-aspen-{day}": "snow or rain now"})

    def test_child_keeps_the_last_file_through_maintenance(self):
        root = tempfile.mkdtemp()
        day = (datetime.now(pf.ET) + timedelta(days=20)).date().isoformat()
        pf.write_json(os.path.join(root, "ski_in.json"), {"slugs": [f"skistc-vail-{day}-100in"], "own": {}})

        class Client:
            def book(self, slug):
                raise PolymarketUSError(503, "maintenance", "GET", "/book")
        with self.assertRaises(PolymarketUSError):
            pf.ski_child(root, Client(), lambda *a, **k: self.fail("no model run"))
        self.assertFalse(os.path.exists(os.path.join(root, "ski.json")))


class _Proc:
    def __init__(self):
        self.code, self.killed = None, False

    def poll(self):
        return self.code

    def kill(self):
        self.killed, self.code = True, -9


class _Book(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.procs, self.args, self.logs = [], [], []

        def spawn(args, **kw):
            self.args.append((args, kw))
            self.procs.append(_Proc())
            return self.procs[-1]
        self.markets = [kalshi("KXPRESPARTY-2028-D", 0.55, 0.56)]
        self.addCleanup(pf.use_pairs, {}, {})
        self.off_file = os.path.join(self.root, "new_events_off.txt")
        self.book = pf.FairBook(self.root, self.logs.append,
                                kalshi=lambda path, params: {"markets": self.markets}, spawn=spawn, off_file=self.off_file)
        self.day = (datetime.now(pf.ET) + timedelta(days=20)).date().isoformat()
        self.ski = f"skistc-vail-{self.day}-100in"
        self.noon = datetime(2026, 12, 28, 17, 0, tzinfo=timezone.utc)

    def write_ski(self, age_s=0.0, p=0.42):
        ts = datetime.now(timezone.utc) - timedelta(seconds=age_s)
        pf.write_json(os.path.join(self.root, "ski.json"), {
            "generated_at": ts.isoformat(), "markets": {self.ski: {"p": p, "event": f"skistc-vail-{self.day}"}},
            "out": {f"skistc-aspen-{self.day}": "snow or rain now"}})


class TestEachPass(_Book):
    """What we quote is read at every pass, the rest every TWIN_S."""
    DEM, REP = "ewc-usp-party-2028-11-07-dem", "ewc-usp-party-2028-11-07-rep"

    def setUp(self):
        super().setUp()
        closed = mock.patch.object(pf, "kalshi_closed", return_value=False)
        closed.start()
        self.addCleanup(closed.stop)
        self.markets.append(kalshi("KXPRESPARTY-2028-R", 0.44, 0.45))
        self.asked, self.hold, self.fail = [], None, ""
        self.books = {}                                         # where an order book is not what the list says

        def get(path, params):
            self.asked.append(params)
            if self.hold:
                self.hold.wait(10)
            if self.fail and path.endswith(self.fail):
                raise RuntimeError("Kalshi is down")
            if path == "/markets/orderbooks":
                rows = {m["ticker"]: m for m in self.markets}
                return {"orderbooks": [order_book({**rows, **self.books}[t]) for t in params["tickers"] if t in rows]}
            return {"markets": self.markets}
        self.book._kalshi = get
        self.book.set_markets({self.DEM: "", self.REP: ""})
        self.tick()                                             # nothing quoted yet: the full read alone
        self.assertEqual([list(p) for p in self.asked], [["event_ticker", "limit"]])
        self.asked.clear()

    def tick(self, *quoted):
        self.book.tick(dict, quoted)
        self.book._twin_thread.join(10)

    def prices(self):
        return [round(self.book._twin[s].p, 4) if s in self.book._twin else None for s in (self.DEM, self.REP)]

    def test_the_pass_that_reads_quotes_on_the_answer(self):
        rep = self.book._twin[self.REP]
        self.markets[:] = [kalshi("KXPRESPARTY-2028-D", 0.56, 0.57), kalshi("KXPRESPARTY-2028-R", 0.43, 0.44)]
        self.book.tick(dict, [self.DEM, self.ski, "cbbc-duke-unc"])
        self.assertEqual(self.prices(), [0.565, 0.445])         # there when tick returns; the other waits its turn
        self.assertIs(self.book._twin[self.REP], rep)
        self.assertEqual(self.asked, [{"tickers": "KXPRESPARTY-2028-D", "limit": 1000}, {"tickers": ["KXPRESPARTY-2028-D"]}])
        self.assertEqual(self.book.get(self.DEM).ticker, "KXPRESPARTY-2028-D")
        said = self.book.summary()["each_pass"]
        self.assertEqual((said["on"], said["late"], said["read_at"]), (True, 0, self.book._twin[self.DEM].ts))
        self.book._twin_at -= pf.TWIN_S
        self.tick(self.DEM)                                     # a minute is up: both reads
        self.assertEqual([list(p)[0] for p in self.asked], ["tickers"] * 4 + ["event_ticker"])
        self.assertEqual(self.prices(), [0.565, 0.435])

    def test_the_order_book_is_the_price_and_the_late_list_leaves_it_alone(self):
        now = kalshi("KXPRESPARTY-2028-D", 0.56, 0.57)
        self.books["KXPRESPARTY-2028-D"] = now                  # the list still has 55/56
        self.book._twin_at -= pf.TWIN_S
        self.tick(self.DEM)                                     # and is read in full right after
        self.assertEqual(self.prices(), [0.565, 0.445])
        self.assertEqual([round(p, 4) for p, _, _ in self.book._mids[self.DEM]], [0.555, 0.565])
        now.update(yes_bid_dollars="0.50", yes_ask_dollars="0.60")
        self.book._twin_at -= pf.TWIN_S
        self.tick(self.DEM)
        self.assertEqual((self.prices(), self.book.why(self.DEM)), ([None, 0.445], "Kalshi: wide book"))
        self.book._read_at[self.DEM] -= pf.LIST_LATE_S          # not quoted for a while: the list will do
        self.book._twin_at -= pf.TWIN_S
        self.tick()
        self.assertEqual((self.prices(), self.book.why(self.DEM)), ([0.555, 0.445], ""))

    def test_a_thin_or_empty_side_of_an_order_book(self):
        self.assertEqual(pf.touch({0.55: 20.0, 0.5: 9.0}, {0.44: 3.0}),
                         {"yes_bid_dollars": 0.55, "yes_ask_dollars": 0.56, "yes_bid_size_fp": 20.0, "yes_ask_size_fp": 3.0})
        self.assertEqual(pf.touch({}, {}), dict.fromkeys(("yes_bid_dollars", "yes_ask_dollars", "yes_bid_size_fp",
                                                          "yes_ask_size_fp"), 0.0))
        for book, why in ((kalshi("KXPRESPARTY-2028-D", 0.55, 0.56, size=pf.TWIN_MIN_SIZE - 1), "thin book"),
                          ({"ticker": "KXPRESPARTY-2028-D", "yes_bid_dollars": "0", "yes_ask_dollars": "1",
                            "yes_bid_size_fp": "0", "yes_ask_size_fp": "0"}, "")):
            self.books["KXPRESPARTY-2028-D"] = book
            self.tick(self.DEM)
            self.assertEqual(self.prices(), [None, 0.445])
            self.assertIn(why, self.book.why(self.DEM))

    def test_what_kalshis_stream_is_told(self):
        said = []

        class Stream:
            watch = staticmethod(lambda tickers, used: said.append((sorted(tickers), used)))
            stop = staticmethod(lambda: said.append("stopped"))
        self.book.stream = Stream
        D, R = "KXPRESPARTY-2028-D", "KXPRESPARTY-2028-R"
        self.books[R] = kalshi(R, 0.40, 0.50)                   # no fair now, still worth an alarm when it is back
        self.tick(self.DEM, self.REP, self.ski)
        self.assertEqual(said.pop(), ([D, R], {D: self.book._twin[self.DEM].p}))
        for name in (pf.STREAM_OFF, pf.EACH_PASS_OFF):
            off = os.path.join(self.root, name)
            open(off, "w").close()
            self.tick(self.DEM)
            self.assertEqual(said.pop(), ([], {}), name)
            os.remove(off)
        pf.kalshi_closed.return_value = True
        self.tick(self.DEM)
        self.assertEqual(said, [([], {})])
        self.book.stop()
        self.assertEqual(said[1:], ["stopped"])

    def test_the_next_run_prices_the_same_markets_before_it_reads(self):
        self.tick(self.DEM)
        self.book._limits[self.ski] = (time.time(), (0.49, None))
        self.book._jump["KXPRESPARTY-2028"] = time.time() + 60
        row = json.loads(json.dumps(self.book.dump()))
        again = pf.FairBook(self.root, self.logs.append, kalshi=self.book._kalshi, spawn=None, off_file=self.off_file)
        again.load(row)
        for k in ("titles", "_ticker", "_twin", "_mids", "_limits", "_jump"):
            self.assertEqual(getattr(again, k), getattr(self.book, k), k)
        self.asked.clear()
        again.tick(dict, [self.DEM])                            # it knows which market to ask for
        self.assertEqual(self.asked[0], {"tickers": "KXPRESPARTY-2028-D", "limit": 1000})
        again._twin_thread.join(10)

    def test_a_ranking_goes_by_the_last_fair_for_a_while(self):
        fair, lately = self.book.get(self.DEM), lambda s=0: self.book.lately(self.DEM, datetime.fromtimestamp(time.time() + s, timezone.utc))
        self.assertIs(lately(), fair)
        self.assertIs(lately(pf.LATELY_S - 60), fair)           # Kalshi has not answered for a while
        self.assertIsNone(lately(pf.LATELY_S + 60))
        self.books["KXPRESPARTY-2028-D"] = kalshi("KXPRESPARTY-2028-D", 0.50, 0.60)
        self.tick(self.DEM)
        self.assertEqual((self.book.get(self.DEM), self.book.why(self.DEM)), (None, "Kalshi: wide book"))
        self.assertIs(lately(), fair)
        self.assertIsNone(lately(pf.LATELY_S + 60))
        again = pf.FairBook(self.root, self.logs.append, kalshi=self.book._kalshi, spawn=None, off_file=self.off_file)
        again.load(json.loads(json.dumps(self.book.dump())))
        self.assertEqual((again.get(self.DEM), again._had[self.DEM]), (None, fair))
        del self.books["KXPRESPARTY-2028-D"]
        self.book._jump["KXPRESPARTY-2028"] = time.time() + 60
        self.tick(self.DEM)
        self.assertEqual((self.book.why(self.DEM), lately()), (pf.JUMPED, self.book._twin[self.DEM]))
        self.book.stops = mock.Mock(why=lambda *a: "stopped by hand")       # that is no matter of the moment
        self.book._jump.clear()
        self.assertIsNone(lately())

    def test_a_ranking_goes_by_the_last_fair_through_the_weekly_closure(self):
        at = lambda h, m: datetime(2026, 12, 31, h, m, tzinfo=pf.ET)         # noqa: E731
        self.book._had[self.DEM] = fair = pf.replace(self.book._twin[self.DEM], ts=at(2, 54).timestamp())
        self.book._twin[self.DEM] = fair
        pf.kalshi_closed.side_effect = lambda now: (2, 55) <= (now.astimezone(pf.ET).hour, now.astimezone(pf.ET).minute) < (5, 10)
        self.assertEqual([self.book.lately(self.DEM, at(*x)) for x in ((2, 56), (4, 59), (5, 11), (5, 38), (5, 45))], [fair] * 4 + [None])
        self.assertEqual([self.book.get(self.DEM, at(*x)) for x in ((2, 56), (5, 11))], [None, None])

    def test_a_book_that_opens_up_goes_and_comes_back(self):
        self.markets[:] = [kalshi("KXPRESPARTY-2028-D", 0.50, 0.60)]
        self.tick(self.DEM)
        self.assertEqual((self.prices(), self.book.why(self.DEM)), ([None, 0.445], "Kalshi: wide book"))
        self.markets[:] = [kalshi("KXPRESPARTY-2028-D", 0.55, 0.56)]
        self.tick(self.DEM)
        self.assertEqual((self.prices(), self.book.why(self.DEM)), ([0.555, 0.445], ""))

    def test_a_failed_or_partial_read_changes_nothing(self):
        was = dict(self.book._twin)
        self.markets[:] = [kalshi("KXPRESPARTY-2028-R", 0.44, 0.45)]
        self.tick(self.DEM)
        for self.fail in ("/orderbooks", "/markets"):
            self.tick(self.DEM, self.REP)
        self.assertEqual((len(self.asked), self.book._twin, self.book._twin_why), (5, was, {}))
        self.assertIsNone(self.book.summary()["each_pass"]["read_at"])

    def test_a_read_that_hangs_holds_no_pass(self):
        self.hold = threading.Event()
        with mock.patch.object(pf, "QUOTED_WAIT_S", 0.05):
            self.book.tick(dict, [self.DEM])
            self.book.tick(dict, [self.DEM])                    # still out: not asked again, not waited for
        self.assertEqual((len(self.asked), self.book._late), (1, 1))
        self.markets[:] = [kalshi("KXPRESPARTY-2028-D", 0.56, 0.57)]
        self.hold.set()
        self.book._quoted_thread.join(10)
        self.assertEqual(self.prices(), [0.565, 0.445])         # late is still an answer

    def test_the_switches(self):
        off = os.path.join(self.root, pf.EACH_PASS_OFF)
        open(off, "w").close()
        self.tick(self.DEM)
        self.assertEqual((self.asked, self.book.summary()["each_pass"]["on"]), ([], False))
        os.remove(off)
        pf.kalshi_closed.return_value = True
        self.tick(self.DEM)
        self.assertEqual(self.asked, [])
        pf.kalshi_closed.return_value = False
        self.tick(self.DEM)
        self.assertEqual(len(self.asked), 2)

    def test_more_than_one_read_holds(self):
        some = {f"s{i}": f"K-{i:03d}" for i in range(150)}
        asked = []

        def get(path, params):
            books = path == "/markets/orderbooks"
            asked.append(params["tickers"] if books else params["tickers"].split(","))
            rows = [kalshi(t, 0.40, 0.42) for t in asked[-1]]
            return {"orderbooks": [order_book(r) for r in rows]} if books else {"markets": rows}
        fairs, why = pf.known_fairs(some, 5.0, get)
        self.assertEqual(([len(x) for x in asked], len(fairs), why), ([100, 100, 50, 50], 150, {}))


class TestFairBook(_Book):
    def test_twins(self):
        dem = "ewc-usp-party-2028-11-07-dem"
        rep = "ewc-usp-party-2028-11-07-rep"
        self.book.set_markets({dem: "", rep: ""})
        self.assertIn("not read yet", self.book.why(dem, self.noon))
        self.book.refresh_twins()
        ts = self.book._twin[dem].ts
        at = datetime.fromtimestamp(ts, timezone.utc)
        if not pf.kalshi_closed(at):
            self.assertAlmostEqual(self.book.get(dem, at).p, 0.555)
            self.assertIsNone(self.book.get(dem, at + timedelta(seconds=pf.TWIN_MAX_AGE_S + 1)))
            self.assertIn("no match", self.book.why(rep, at))
        # Kalshi's book opens up: the old fair goes at once, not when it ages out
        self.markets[:] = [kalshi("KXPRESPARTY-2028-D", 0.50, 0.60)]
        self.book.refresh_twins()
        self.assertNotIn(dem, self.book._twin)

    def test_a_jump_on_kalshi_pauses_the_event(self):
        dem = "ewc-usp-party-2028-11-07-dem"
        self.book.set_markets({dem: ""})
        self.book.refresh_twins()
        self.markets[:] = [kalshi("KXPRESPARTY-2028-D", 0.58, 0.60)]
        self.book.refresh_twins()
        self.assertAlmostEqual(self.book._twin[dem].p, 0.59)
        now = self.book._twin[dem].ts
        noon = lambda s: datetime.fromtimestamp(now + s, timezone.utc)
        if not pf.kalshi_closed(noon(0)):
            self.assertIn("jumped", self.book.why(dem, noon(1)))
            self.book._twin[dem] = pf.Fair(0.59, 0.03, "twin", "KXPRESPARTY-2028", now + 301)
            self.assertIsNotNone(self.book.get(dem, noon(301)))

    def test_a_small_move_or_an_old_read_is_no_jump(self):
        dem = "ewc-usp-party-2028-11-07-dem"
        self.book.set_markets({dem: ""})
        self.book.refresh_twins()
        self.markets[:] = [kalshi("KXPRESPARTY-2028-D", 0.57, 0.58)]
        self.book.refresh_twins()
        self.book._mids[dem] = [(0.30, self.book._mids[dem][-1][1] - pf.TWIN_MAX_AGE_S - 1, 0.01)]
        self.book.refresh_twins()
        self.assertEqual(self.book._jump, {})

    def test_a_jump_in_small_steps(self):
        slug = "ewc-usp-party-2028-11-07-dem"

        def jumps(*reads):
            self.book._mids, self.book._jump, self.logs[:] = {}, {}, []
            for t, p, *width in reads:
                self.book._take({slug: pf.Fair(p, 0.03, "twin", "E", t, 0.0, "T", width=sum(width))}, {}, t, {})
            return len(self.logs), self.book._jump.get("E")
        self.assertEqual(jumps((1000, 0.50), (1020, 0.51), (1040, 0.52), (1060, 0.53)), (1, 1060 + pf.JUMP_PAUSE_S))
        self.assertEqual(jumps((1000, 0.50), (1020, 0.52), (1040, 0.51), (1060, 0.52)), (0, None))
        self.assertEqual(jumps((1000, 0.50), (1040, 0.51), (1080, 0.52), (1120, 0.53)), (0, None))   # over two minutes
        self.assertEqual(jumps((1000, 0.50), (1080, 0.53)), (1, 1080 + pf.JUMP_PAUSE_S))             # two full reads
        self.assertEqual(jumps((1000, 0.50), (1290, 0.53)), (1, 1290 + pf.JUMP_PAUSE_S))             # reads failed between
        self.assertEqual(jumps((1000, 0.50), (1301, 0.53)), (0, None))
        # where it lands is the new start: one pause, one line
        self.assertEqual(jumps((1000, 0.50), (1020, 0.54), (1040, 0.54), (1060, 0.55)), (1, 1020 + pf.JUMP_PAUSE_S))
        self.assertEqual(jumps((1000, 0.50), (1020, 0.54), (1040, 0.51)), (2, 1040 + pf.JUMP_PAUSE_S))
        # 41/50, then 49/50: still inside the book there was, also two reads on; 51/52 is not
        self.assertEqual(jumps((1000, 0.455, 0.09), (1020, 0.495, 0.01), (1040, 0.495, 0.01)), (0, None))
        self.assertEqual(jumps((1000, 0.455, 0.09), (1020, 0.515, 0.01)), (1, 1020 + pf.JUMP_PAUSE_S))
        self.assertEqual(jumps((1000, 0.495, 0.01), (1020, 0.455, 0.09), (1040, 0.44, 0.02)), (1, 1040 + pf.JUMP_PAUSE_S))

    def test_a_stop_takes_the_fair_away(self):
        class Stops:
            def why(self, slug, ticker, now):
                return "stopped by hand on Kalshi" if ticker == "KXPRESPARTY-2028-D" else ""
        dem = "ewc-usp-party-2028-11-07-dem"
        self.book.stops = Stops()
        self.book.set_markets({dem: ""})
        self.book.refresh_twins()
        at = datetime.fromtimestamp(self.book._twin[dem].ts, timezone.utc)
        if not pf.kalshi_closed(at):
            self.assertIn("by hand", self.book.why(dem, at))

    def test_ski_quotes_carry_kalshis_limit_while_it_is_fresh(self):
        slug = "skistc-stratton-2097-03-31-100in"
        self.markets[:] = [snow("KXSTRATTONSNOW", 100, 0.41, 0.49, day="01APR97")]
        self.book.set_markets({slug: ""})
        self.book._ski[slug] = pf.Fair(0.6, 0.04, "ski", "e", datetime.now(timezone.utc).timestamp())
        self.assertIsNone(self.book.get(slug).max_bid)
        self.book.refresh()                     # what the first ranking calls: the limits come with it
        self.assertEqual((self.book.get(slug).max_bid, self.book.get(slug).min_ask), (0.49, 0.41))
        self.book._limits[slug] = (self.book._limits[slug][0] - pf.LIMIT_MAX_AGE_S - 5, (0.49, 0.41))
        self.assertIsNone(self.book.get(slug).max_bid)

    def test_ski_file(self):
        aspen = f"skistc-aspen-{self.day}-90in"
        self.book.set_markets({self.ski: "", aspen: ""})
        self.book.load_ski()
        self.assertEqual((self.book.changes, self.book.why(self.ski)), (0, "no model value"))
        self.write_ski()
        self.book.load_ski()
        self.book.load_ski()
        self.assertEqual(self.book.changes, 1)
        self.assertAlmostEqual(self.book.get(self.ski).p, 0.42)
        self.assertEqual(self.book.why(aspen), "snow or rain now")
        self.assertEqual(self.book.summary(), {
            "with_fair": {"ski": 1}, "without": {"ski: snow or rain now": 1},
            "each_pass": {"on": True, "read_at": None, "late": 0},
            "new_events": {"events": 0, "markets": 0, "off": False, "looked_at": None}})

    def test_a_stopped_source_goes_quiet(self):
        self.write_ski(age_s=pf.SKI_MAX_AGE_S + 5)
        self.book.load_ski()
        self.assertIsNone(self.book.get(self.ski))
        self.assertIn("stale", self.book.why(self.ski))

    def test_half_a_file_is_read_again(self):
        path = os.path.join(self.root, "ski.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("{\"generated_at\": ")
        self.book.load_ski()
        self.assertEqual(self.book.changes, 0)
        self.write_ski()
        self.book.load_ski()
        self.assertEqual(self.book.changes, 1)

    def test_the_child_is_started_replaced_and_stopped(self):
        self.book.set_markets({self.ski: ""})
        self.book.tick(lambda: {self.ski: {"bid": {4100: 50.0}, "ask": {}}})
        self.assertEqual(len(self.procs), 1)
        args, kw = self.args[0]
        self.assertEqual(args[1:], [os.path.join(pf.HERE, "polymarket_fair.py"), "ski", "--dir", self.root])
        self.assertEqual(kw["env"]["RMM_STATE_DIR"], os.path.join(self.root, "ski-cache"))
        with open(os.path.join(self.root, "ski_in.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["own"][self.ski]["bid"], {"4100": 50.0})
        self.book.tick()
        self.assertEqual(len(self.procs), 1)                    # still running
        self.book._ski_started -= pf.SKI_KILL_S + 1
        self.book.tick()
        self.assertTrue(self.procs[0].killed)
        self.book.tick()
        self.assertEqual(len(self.procs), 2)                    # overdue, so the next starts at once
        self.assertTrue(any("exit -9" in x for x in self.logs))
        self.book.stop()
        self.assertTrue(self.procs[1].killed)

    def test_no_ski_markets_no_child(self):
        self.book.set_markets({"rdc-usfed-fomc-2099-01-27-nochng": ""})
        self.book.tick()
        self.assertEqual(self.procs, [])


class TestOwnPrice(_Book):
    """Polymarket's own middle: where nothing outside prices a market, and where the model or
    Kalshi's book has no number for the moment."""
    SHIP, DEM = "stsc-hormuz-week-2027-01-10-gte20lt40", "ewc-usp-party-2028-11-07-dem"

    def setUp(self):
        super().setUp()
        self.t0 = self.noon.timestamp()
        self.book.book_off_file = os.path.join(self.root, "book_fairs_off.txt")
        closed = mock.patch.object(pf, "kalshi_closed", return_value=False)
        closed.start()
        self.addCleanup(closed.stop)

    def at(self, minutes=0.0):
        return datetime.fromtimestamp(self.t0 + minutes * 60, timezone.utc)

    def saw(self, slug, *minutes, bid=0.40, ask=0.43):
        for m in minutes:
            self.book.saw(slug, [(round(bid * pm.PIPS), 90.0)], [(round(ask * pm.PIPS), 90.0)], self.t0 + m * 60)

    def kalshi_says(self, minutes, bid, ask, size=500):
        """One read of Kalshi's market on DEM, at that minute."""
        with mock.patch.object(pf.time, "time", return_value=self.t0 + minutes * 60):
            self.markets[:] = [kalshi("KXPRESPARTY-2028-D", bid, ask, size)]
            self.book.refresh_twins()

    def ski_says(self, minutes, **st):
        """One pass of the model, at that minute, on a resort it has no number for."""
        out, path = pf.ski_out({"wet": False, **st}, self.at(minutes)), os.path.join(self.root, "ski.json")
        pf.write_json(path, {"generated_at": self.at(minutes).isoformat(), "markets": {}, "out": {f"skistc-vail-{self.day}": out}})
        self.book.load_ski()
        self.book._ski_mtime = self.t0 + minutes * 60
        return out

    def test_a_market_nothing_outside_prices(self):
        ship = self.SHIP
        self.assertEqual((pf.covers(ship), pf.family(ship), pf.event_of(ship), pf.exclusive(ship), pf.direction(ship), pf.groups(ship)),
                         ("book", "ships", "stsc-hormuz-week-2027-01-10", False, 1, ["region:hormuz"]))
        self.assertEqual((pf.family("ussewc-mn-2027-11-02-dem"), pf.groups("ussewc-mn-2027-11-02-dem", "Democratic Party")), ("elections", []))
        self.assertEqual(pf.groups("enwc-uspgov-nom-rep-ms-2027-08-03-annlee", "Ann Lee"), ["person:ann lee"])
        self.book.set_markets({ship: ""})
        self.assertEqual((self.book.follows(ship, self.at()), self.book.why(ship, self.at())), (True, "its own price is not read yet"))
        self.saw(ship, 0)
        self.assertIsNone(self.book.lately(ship, self.at()))                              # too young to quote ...
        self.assertAlmostEqual(self.book.lately(ship, self.at(), young=True).p, 0.415)    # ... but it can be ranked
        self.saw(ship, 30)
        f = self.book.get(ship, self.at(30))
        self.assertEqual((round(f.p, 4), f.band, f.source, f.event, f.max_bid, f.min_ask), (0.415, 0.03, "book", "stsc-hormuz-week-2027-01-10", None, None))
        self.assertEqual(self.book.why(ship, datetime(2027, 1, 9, 12, tzinfo=timezone.utc)), "ships are counted live, its last two days")
        self.assertFalse(self.book.follows(ship, datetime(2027, 1, 9, 12, tzinfo=timezone.utc)))

    def test_what_stays_out_stays_out(self):
        for slug in ("kpic-googl-fy27capexg-2027-02-04-above-275b", "cpc-btc-100k-01-31-2027", "apdc-x-2027-01-31"):
            self.saw(slug, 0, 30)
            self.assertEqual((self.book.follows(slug, self.at(30)), self.book.why(slug, self.at(30))), (False, "no source"))
        self.assertEqual(self.book.own.rows, {})

    def test_a_market_kalshi_starts_to_list_goes_over_to_its_price(self):
        slug = "rdc-boc-2027-03-03-cut25"
        self.assertEqual(pf.covers(slug), "book")
        pf.use_pairs({slug: pair("KXCADRATE-27MAR-C25", cat="Economics", bets=[], dark=[])}, {})
        self.assertEqual((pf.covers(slug), pf.family(slug)), ("twin", "auto"))

    def test_a_resort_without_a_number_goes_by_its_own_price(self):
        self.book.set_markets({self.ski: ""})
        self.saw(self.ski, 0, 30)
        self.assertEqual(self.book.why(self.ski, self.at(30)), "no model value")          # the model has not spoken
        for st in ({"error": "x", "why": "no anchor yet"}, {"stale_cli": True}):
            why = self.ski_says(30, **st)
            f = self.book.get(self.ski, self.at(30))
            self.assertEqual((why in pf.SKI_HOLDS, f.source, round(f.p, 4), f.band, f.event), (False, "book", 0.415, 0.03, f"skistc-vail-{self.day}"))
        for read, want in ((0, (None, None)), (20, (0.41, 0.39))):                        # Kalshi's snow prices hold for it, while fresh
            self.book._limits[self.ski] = (self.t0 + read * 60, (0.41, 0.39))
            f = self.book.get(self.ski, self.at(30))
            self.assertEqual((f.max_bid, f.min_ask), want)
        self.saw(self.ski, 85)
        self.assertIsNone(self.book.get(self.ski, self.at(30 + pf.SKI_MAX_AGE_S / 60 + 1)))         # the model stopped: nobody watches the weather

    def test_no_price_of_a_resort_in_the_snow(self):
        self.book.set_markets({self.ski: ""})
        self.saw(self.ski, 0, 30)
        for st in ({"wet": True}, {"wet": None}, {"wet": True, "error": "x"}, {"error": "x", "wet": None},
                   {"last_wet_at": self.at(0).isoformat()}, {"last_wet_at": "soon"}):
            why = self.ski_says(30, **st)
            self.assertIn(why, pf.SKI_HOLDS)
            self.assertEqual((self.book.get(self.ski, self.at(30)), self.book.why(self.ski, self.at(30)), self.book.follows(self.ski, self.at(30))),
                             (None, why, False))

    def test_a_vote_whose_kalshi_book_is_no_price_stays_inside_it(self):
        self.book.set_markets({self.DEM: ""})
        self.saw(self.DEM, 0)
        for m, bid, ask, size, max_bid, min_ask in ((30, 0.38, 0.46, 500, 0.46, 0.38), (31, 0.41, 0.42, 5, 0.42, 0.41), (32, 0, 0.44, 500, 0.44, None)):
            self.saw(self.DEM, m)
            self.kalshi_says(m, bid, ask, size)
            f = self.book.get(self.DEM, self.at(m))
            self.assertEqual((f.source, round(f.p, 4), f.max_bid, f.min_ask, f.ticker), ("book", 0.415, max_bid, min_ask, "KXPRESPARTY-2028-D"))
        self.assertIsNone(self.book.get(self.DEM, self.at(32 + pf.TWIN_MAX_AGE_S / 60 + 1)))        # Kalshi's word is old
        self.kalshi_says(33, 0.41, 0.42)
        self.assertEqual(self.book.get(self.DEM, self.at(33)).source, "twin")             # and its price comes first

    def test_not_right_after_kalshis_price_went_away(self):
        self.book.set_markets({self.DEM: ""})
        self.saw(self.DEM, 0, 29, 31)
        self.kalshi_says(0, 0.41, 0.42)
        for m in (1, 29):
            self.kalshi_says(m, 0.30, 0.42)
            self.assertEqual((self.book.get(self.DEM, self.at(m)), self.book.why(self.DEM, self.at(m)), self.book.follows(self.DEM, self.at(m))), (None, pf.WIDE, False))
        self.kalshi_says(31, 0.30, 0.42)
        self.assertEqual(self.book.get(self.DEM, self.at(31)).source, "book")
        self.book._jump["KXPRESPARTY-2028"] = self.t0 + 32 * 60
        self.assertEqual(self.book.why(self.DEM, self.at(31)), pf.JUMPED)
        self.book._jump.clear()
        self.book.stops = mock.Mock(why=lambda slug, ticker, now: ticker)                 # a stop on Kalshi's market holds here
        self.assertEqual(self.book.why(self.DEM, self.at(31)), "KXPRESPARTY-2028-D")
        self.book.stops = None
        pf.kalshi_closed.return_value = True
        self.assertEqual(self.book.why(self.DEM, self.at(31)), pf.CLOSED)

    def test_which_of_kalshis_markets_may(self):
        for slug, want in ((self.DEM, True), ("pvwc-usp-tx-2028-11-07-dem", True), ("rdc-usfed-fomc-2027-03-17-cut25", True),
                           ("enwc-uspres-nom-dem-2028-jonoss", True), ("cpic-uscpi-dec-mom-2027-01-13-gt0pt2pct", False), (NYC, False), (RAIN, False)):
            self.assertEqual(pf._follows_twin(slug), want, slug)
            self.saw(slug, 0)
            self.assertEqual(slug in self.book.own.rows, want, slug)
        mate, award = "enwc-usp-vp-nom-dem-2028-jonoss", "tac-osc-bestpic-2027-03-14-hamnet"
        pf.use_pairs({mate: pair("KXVPRESNOMD-28-JO", cat="Elections"), ANN: pair(cat="Entertainment"), BO: pair(cat="Elections")}, {})
        self.assertEqual([pf._follows_twin(s) for s in (mate, ANN, BO, award)], [True, False, True, True])

    def test_a_running_mate_whose_kalshi_book_is_no_price(self):
        """Jack 2027-01-01: "Ok if no usable kalshi price, use polymarkets book, as long as there are the
        same risk controls that kalshi says"."""
        mate = "enwc-uspres-vp-nom-dem-2028-jonoss"
        pf.use_pairs({mate: pair("KXPRESPARTY-2028-D", cat="Elections", bets=[], dark=[])}, {})
        self.book.set_markets({mate: ""})
        self.saw(mate, 0, 30)
        self.kalshi_says(30, 0.38, 0.46)
        f = self.book.get(mate, self.at(30))
        self.assertEqual((f.source, round(f.p, 4), f.max_bid, f.min_ask), ("book", 0.415, 0.46, 0.38))      # inside Kalshi's bid and ask
        self.book.vp_off_file = os.path.join(self.root, "vp_own_off.txt")
        with mock.patch.object(self.book, "refresh_twins"):
            open(self.book.vp_off_file, "w").close()
            self.book.tick()
            self.assertEqual((self.book.get(mate, self.at(30)), self.book.why(mate, self.at(30))), (None, pf.WIDE))
            os.remove(self.book.vp_off_file)
            self.book.tick()
            self.assertEqual(self.book.get(mate, self.at(30)).source, "book")

    def test_an_award_whose_kalshi_book_is_no_price(self):
        award = "tac-osc-bestpic-2099-03-14-hamnet"
        pf.use_pairs({award: pair("KXPRESPARTY-2028-D", cat="Entertainment", bets=[], dark=[])}, {})
        self.book.set_markets({award: ""})
        self.saw(award, 0, 30)
        self.kalshi_says(30, 0.38, 0.46)
        f = self.book.get(award, self.at(30))
        self.assertEqual((f.source, round(f.p, 4), f.max_bid, f.min_ask), ("book", 0.415, 0.46, 0.38))
        self.book.awards_off_file = os.path.join(self.root, "awards_own_off.txt")
        with mock.patch.object(self.book, "refresh_twins"):
            open(self.book.awards_off_file, "w").close()
            self.book.tick()
            self.assertEqual((self.book.get(award, self.at(30)), self.book.why(award, self.at(30))), (None, pf.WIDE))
            os.remove(self.book.awards_off_file)
            self.book.tick()
            self.assertEqual(self.book.get(award, self.at(30)).source, "book")

    def test_a_price_that_stood_still_is_taken_but_not_on_ski(self):
        self.book.calm_off_file = os.path.join(self.root, "calm_off.txt")
        self.assertEqual([self.book.settles(s) for s in (self.SHIP, self.DEM, self.ski)], [True, True, False])
        for off, want in ((False, 0.62), (True, 0.43)):
            self.book.own.rows.clear()
            if off:
                open(self.book.calm_off_file, "w").close()
            with mock.patch.object(self.book, "refresh_twins"):
                self.book.tick()
            for slug in (self.SHIP, self.ski):
                self.saw(slug, 0, 30)
                self.saw(slug, *range(60, 181, 30), bid=0.60, ask=0.64)
            self.assertAlmostEqual(self.book.own.rows[self.SHIP][0], want, places=1)
            self.assertLess(self.book.own.rows[self.ski][0], 0.45)
        self.assertFalse(self.book.settles(self.SHIP))

    def test_a_pass_reads_kalshis_prices_of_what_it_quotes_so(self):
        def get(path, params):
            return {"orderbooks": [order_book(m) for m in self.markets]} if "orderbooks" in path else {"markets": self.markets}
        self.book.set_markets({self.DEM: ""})
        self.kalshi_says(0, 0.38, 0.46)
        self.assertEqual(self.book._ticker[self.DEM], "KXPRESPARTY-2028-D")
        self.book._kalshi = get
        for m, bid, ask, near, twin in ((1, 0.39, 0.45, {self.DEM: (self.t0 + 60, (0.45, 0.39, "KXPRESPARTY-2028-D"))}, False), (2, 0.41, 0.42, {}, True)):
            self.markets[:] = [kalshi("KXPRESPARTY-2028-D", bid, ask)]
            with mock.patch.object(pf.time, "time", return_value=self.t0 + m * 60):
                self.book.refresh_quoted([self.DEM])
            self.assertEqual((self.book._near, self.DEM in self.book._twin), (near, twin))

    def test_the_switch(self):
        self.book.set_markets({self.SHIP: ""})
        self.saw(self.SHIP, 0, 30)
        off, now = "markets on Polymarket's own price are switched off", self.at(30)
        with mock.patch.object(self.book, "refresh_twins"):
            open(self.book.book_off_file, "w").close()
            self.book.tick()
            self.assertEqual((self.book.get(self.SHIP, now), self.book.follows(self.SHIP, now), self.book.why(self.SHIP, now)), (None, False, off))
            self.assertIn(off, self.logs)
            changes = self.book.changes
            os.remove(self.book.book_off_file)
            self.book.tick()
            self.assertEqual((self.book.get(self.SHIP, now).source, self.book.changes), ("book", changes + 1))

    def test_a_published_figure_goes_by_polymarkets_own_price_at_the_plain_size(self):
        """Jack 2027-01-01, of "the two bird-flu markets and the government-statistics markets at 50 a side": "Yes"."""
        flu, debt, eggs = "aidcus-hpai-iowa-commercial-2099-02-28", "tpdoc-usdebt-hi-2099-12-31-gte44t", "eggpc-useggs-dec-2099-01-13-gt2pt35"
        c = pm.Config.fair_test()
        for slug in (flu, debt, eggs, "gdpc-cagdp-nov-mom-2099-01-29-gt0pt1pct", "cusdc-ustariff-fy2099-gte250b"):
            self.assertEqual((pf.covers(slug), pf.family(slug), pf.size_kind(slug), pf.size_name(slug), pf.election(slug)), ("book", "figures", "", "", False), slug)
            self.assertEqual((c.levels_for(slug), c.levels_own(slug)), (c.levels, c.levels), slug)
        self.assertEqual(pf.groups(flu), ["release:aidcus-hpai-iowa-commercial"])
        self.assertEqual(pf.groups(eggs), pf.groups("eggpc-useggs-dec-2099-01-13-gt2pt45"))
        self.assertIsNone(pm.BUFFER_CHANCE.get(pf.family(flu)))                  # no wall: nothing measured says how often one is hit
        # Kalshi's own releases keep their kind, and a figure Kalshi lists one day is priced there
        self.assertEqual([pf.family(s) for s in ("gdpc-us-saa-q4-2099-01-28-gt2pt0", "cpic-uscpi-dec-yoy-2099-01-13-gt2pt5pct")], ["macro", "macro"])
        pf.use_pairs({eggs: pair("KXPRESPARTY-2028-D", cat="Economics", bets=[], dark=[])}, {})
        self.assertEqual((pf.covers(eggs), pf.family(eggs)), ("twin", "auto"))
        pf.use_pairs({}, {})
        self.book.set_markets({flu: ""})
        self.saw(flu, 0, 30)
        f = self.book.get(flu, self.at(30))
        self.assertEqual((f.source, round(f.p, 4)), ("book", 0.415))

    def test_the_file_that_puts_every_coin_of_a_week_under_one_limit_again(self):
        btc, sol = "cpc-btc-above-wk-2099-01-08-50000", "cpcsol-sol-range-wk-2099-01-08-60"
        self.addCleanup(pf._coins_together, False)
        self.book.coins_off_file = os.path.join(self.root, "coin_each_off.txt")
        self.assertNotEqual(pf.groups(btc), pf.groups(sol))
        with mock.patch.object(self.book, "refresh_twins"):
            open(self.book.coins_off_file, "w").close()
            self.book.tick()
            self.assertEqual((pf.groups(btc), pf.groups(sol)), (["coin:2099-01-08"], ["coin:2099-01-08"]))
            self.assertIn("a limit for each coin by itself is switched off", self.logs)
            os.remove(self.book.coins_off_file)
            self.book.tick()
            self.assertEqual((pf.groups(btc), pf.groups(sol)), (["coin:btc:2099-01-08"], ["coin:sol:2099-01-08"]))

    def test_the_file_that_takes_coin_strikes_kalshi_does_not_list_out(self):
        self.addCleanup(pf._coin_ends, True)
        self.book.ends_off_file = os.path.join(self.root, "coin_ends_off.txt")
        with mock.patch.object(self.book, "refresh_twins"):
            open(self.book.ends_off_file, "w").close()
            self.book.tick()
            self.assertEqual((pf.COIN_ENDS, self.book.ends_off), (False, True))
            self.assertIn("coin strikes past the end of Kalshi's ladder are switched off", self.logs)
            os.remove(self.book.ends_off_file)
            self.book.tick()
            self.assertEqual((pf.COIN_ENDS, self.book.ends_off), (True, False))

    def test_the_file_that_takes_published_figures_out(self):
        flu = "aidcus-hpai-iowa-commercial-2099-02-28"
        self.book.figures_off_file = os.path.join(self.root, "figures_off.txt")
        self.book.set_markets({flu: "", self.SHIP: ""})
        self.saw(flu, 0, 30)
        self.saw(self.SHIP, 0, 30)
        off, now = "published figures are switched off", self.at(30)
        with mock.patch.object(self.book, "refresh_twins"):
            open(self.book.figures_off_file, "w").close()
            self.book.tick()
            self.assertEqual((self.book.get(flu, now), self.book.why(flu, now)), (None, off))
            self.assertEqual(self.book.get(self.SHIP, now).source, "book")       # the rest of the own-price markets stays
            self.assertIn("published figures on Polymarket's own price are switched off", self.logs)
            os.remove(self.book.figures_off_file)
            self.book.tick()
            self.assertEqual(self.book.get(flu, now).source, "book")

    # Kalshi's bot quotes these kinds, so this one does (Jack 2026-12-31)
    LIST28, RUBIO, FILM = "cranc-uspres28-12-31-2027-marrub", "cranc-uspres28-marrub-2027-03-31", "rotc-t-artifi-2027-01-20-gte75"
    EPS = "kpic-nvda-q4eps-2027-02-24-above-2pt1"

    def test_a_person_and_a_report_are_one_bet_across_events(self):
        for slug, title, family, groups in ((self.LIST28, "Marco Rubio", "politicians", ["person:marco rubio"]), (self.RUBIO, "Marco Rubio", "politicians", ["person:marco rubio"]),
                                            (self.EPS, "", "companies", ["release:nvda-2027-02-24"]), (self.FILM, "75 or more", "shows", [])):
            self.assertEqual((pf.covers(slug), pf.family(slug), pf.groups(slug, title)), ("book", family, groups), slug)

    NO_ONE = mock.patch.object(pf.po, "ONE_PERSON", pf.re.compile(r"^$"))       # as it was before 2027-01-01

    def test_who_runs_in_2028_has_no_price(self):
        """Jack 2027-01-01: "Don't quote single person markets eg "newsom will announce a presidential run""."""
        self.book.set_markets({self.LIST28: "Marco Rubio", self.RUBIO: "Marco Rubio"})
        for slug, max_bid in ((self.LIST28, 0.0), (self.RUBIO, None)):
            self.saw(slug, 0, 30)
            now = self.at(30)
            self.assertEqual((self.book.get(slug, now), self.book.follows(slug, now), self.book.why(slug, now)), (None, False, "one person settles it"), slug)
            with self.NO_ONE:                    # until then: the list of who announces was only sold
                f = self.book.get(slug, now)
                self.assertEqual((round(f.p, 4), f.max_bid, f.min_ask), (0.415, max_bid, None), slug)

    def test_a_night_market_is_followed_from_an_hour_before(self):
        self.book.set_markets({self.EPS: ""})
        et = lambda d, h, m=0: datetime(2027, 1, d, h, m, tzinfo=pf.ET)     # noqa: E731
        self.assertEqual([self.book.follows(self.EPS, et(*at)) for at in ((5, 22, 59), (5, 23), (6, 3), (6, 7), (6, 12))], [False, True, True, False, False])
        self.assertEqual([bool(self.book.why(self.EPS, et(*at)) or "") for at in ((5, 23), (6, 3))], [True, True])        # 3:00: only not read yet
        self.assertIn("midnight", self.book.why(self.EPS, et(5, 23)))
        self.assertIn("not read yet", self.book.why(self.EPS, et(6, 3)))
        self.assertFalse(self.book.follows(self.EPS, datetime(2027, 1, 31, 23, tzinfo=pf.ET)))        # the pilot ends that midnight

    def test_the_hour_ahead_is_for_these_prices_alone(self):
        dem = self.DEM
        with mock.patch.object(self.book, "_aside", side_effect=lambda slug, source, now: "out" if now < self.at(30) else None):
            self.assertEqual((self.book.follows(dem, self.at()), self.book.follows(self.SHIP, self.at())), (False, True))

    def test_the_reviews_come_from_the_kalshi_bots_file(self):
        folder, now = tempfile.mkdtemp(), datetime.now(timezone.utc)
        film = f"rotc-t-artifi-{(now + timedelta(days=30)).date()}-gte75"
        self.book.set_markets({film: "75 or more"}, {film: "Artificial Rotten Tomatoes Score?"})
        pf.write_json(os.path.join(folder, "rt_fair.json"), {"films": {"KXRT-ART": {"n": 4, "read_at": now.isoformat()}}, "open_events": {"KXRT-ART": {"title": "Artificial"}}})
        self.assertIsNone(self.book.aside(film))
        with mock.patch.object(self.book, "refresh_twins"), mock.patch.object(pf.mm, "kalshi_dir", return_value=folder):
            self.book.tick()
        self.assertEqual((self.book.aside(film), self.book.follows(film)), ("only its first 4 reviews are in", True))      # its price is followed on

    def test_the_switch_for_the_kinds_quoted_because_kalshi_does(self):
        self.book.kalshi_off_file = os.path.join(self.root, "kalshi_kinds_off.txt")
        self.book.set_markets({self.SHIP: "", self.RUBIO: "Marco Rubio"})
        self.saw(self.SHIP, 0, 30)
        self.saw(self.RUBIO, 0, 30)
        off, now = "kinds quoted because Kalshi's bot does are switched off", self.at(30)
        with mock.patch.object(self.book, "refresh_twins"), self.NO_ONE:        # the kind stands in for any of them
            open(self.book.kalshi_off_file, "w").close()
            self.book.tick()
            self.assertEqual((self.book.get(self.RUBIO, now), self.book.follows(self.RUBIO, now), self.book.why(self.RUBIO, now)), (None, False, off))
            self.assertEqual(self.book.get(self.SHIP, now).source, "book")                 # the rest goes on
            self.assertIn(off, self.logs)
            os.remove(self.book.kalshi_off_file)
            self.book.tick()
            self.assertEqual(self.book.get(self.RUBIO, now).source, "book")

    # season-long sport: Kalshi's price, Polymarket's own where Kalshi has none, nothing during a game
    def season(self):
        """Two players' 40 goals, a season that is on whenever this runs, and a scoreboard without a game."""
        last = (datetime.now(pf.ET) + timedelta(days=60)).date()
        self.panarin, self.kemp = (f"aachc-nhl-plrgoals40-{last}-{x}" for x in ("artpan", "adrkem"))
        self.event = f"KXNHLSEASONGOALS-{last:%y}C40"
        self.games_on = []
        self.book.games = pf.ps.Games(get=lambda url: {"events": self.games_on}, log=self.logs.append)
        self.book.set_markets({self.panarin: "Artemi Panarin", self.kemp: "Adrian Kempe"})
        self.markets[:] = [kalshi(f"{self.event}-PAN", 0.40, 0.42, yes_sub_title="Artemi Panarin")]

    def scoreboard(self, minutes, *games):
        self.games_on[:] = games
        self.book.games.read("NHL", self.t0 + minutes * 60)

    def game(self, minutes, state="pre"):
        return {"id": "1", "date": self.at(minutes).isoformat(), "status": {"type": {"state": state}}}

    def read_kalshi(self, minutes):
        with mock.patch.object(pf.time, "time", return_value=self.t0 + minutes * 60), mock.patch.object(self.book, "_aside", return_value=None):
            self.book.refresh_twins()

    def test_a_season_goes_by_kalshi_and_by_its_own_price_where_kalshi_lacks_it(self):
        self.season()
        self.scoreboard(0)
        self.read_kalshi(0)
        for m in (0, 30):
            self.book.saw(self.kemp, [(2000, 90.0)], [(2300, 90.0)], self.t0 + m * 60)
        self.read_kalshi(30)
        f, g = self.book.get(self.panarin, self.at(30)), self.book.get(self.kemp, self.at(30))
        self.assertEqual((f.source, round(f.p, 4), f.ticker), ("twin", 0.41, f"{self.event}-PAN"))
        self.assertEqual((g.source, round(g.p, 4), g.max_bid, g.min_ask, g.event), ("book", 0.215, None, None, pf.event_of(self.kemp)))
        self.assertEqual([self.book.follows(s, self.at(30)) for s in (self.panarin, self.kemp)], [False, True])

    def test_a_wide_kalshi_book_on_a_season_is_a_limit(self):
        self.season()
        self.scoreboard(0)
        self.markets[:] = [kalshi(f"{self.event}-PAN", 0.36, 0.45, yes_sub_title="Artemi Panarin")]
        for m in (0, 30):
            self.saw(self.panarin, m)
            self.read_kalshi(m)
        f = self.book.get(self.panarin, self.at(30))
        self.assertEqual((f.source, round(f.p, 4), f.max_bid, f.min_ask, f.ticker), ("book", 0.415, 0.45, 0.36, f"{self.event}-PAN"))

    def test_nothing_of_a_league_during_its_games(self):
        self.season()
        self.assertEqual(self.book.why(self.panarin, self.at()), "no NHL scoreboard to go by")
        self.scoreboard(0, self.game(10))
        self.read_kalshi(9)
        self.assertIsNotNone(self.book.get(self.panarin, self.at(9)))
        for slug in (self.panarin, self.kemp):
            self.assertEqual((self.book.get(slug, self.at(10)), self.book.why(slug, self.at(10)), self.book.follows(slug, self.at(10))),
                             (None, "NHL games are on", False), slug)
        self.assertIsNone(self.book.lately(self.panarin, self.at(10)))                    # not even ranked
        self.assertIsNone(self.book._aside(SEASON, "twin", self.at(10)))                  # no game moves it

    def test_kalshi_is_not_read_for_a_league_that_plays(self):
        self.season()
        now = time.time()
        self.games_on[:] = [{"id": "1", "date": datetime.fromtimestamp(now, timezone.utc).isoformat(), "status": {"type": {"state": "in"}}}]
        self.book.games.read("NHL", now)
        self.assertEqual(self.book._to_read([self.panarin, self.DEM]), [self.DEM])
        self.games_on[:] = []
        self.book.games.read("NHL", now)
        self.assertEqual(self.book._to_read([self.panarin, self.DEM]), [self.panarin, self.DEM])

    def test_a_league_that_comes_back_is_ranked_again_once_kalshi_is_read(self):
        self.season()
        now = time.time()
        none, one = {"NHL": (now, [])}, {"NHL": (now, [("1", now - 60, "in")])}
        with mock.patch.object(self.book.games, "tick") as reads:
            for boards, said, ranked in (({}, "no NHL scoreboard to go by", 0), (none, "no game on", 1), (none, "no game on", 1),
                                         (one, "NHL games are on", 1), (none, "no game on", 2)):
                self.book.games.boards = boards
                before = self.book.changes
                self.book._tick_games(now)
                self.assertEqual((self.book.changes, self.logs[-1]), (before, "NHL: " + said))
                self.book.refresh_twins()
                self.assertEqual((self.book.changes, self.book.get(self.panarin) is not None), (ranked, said == "no game on"))
            self.assertEqual(reads.call_args[0][0], {"NHL"})
            self.book.set_markets({self.SHIP: ""})
            self.book._tick_games(now)
            self.assertEqual(reads.call_args[0][0], set())                                # nobody asks for its games

    def test_the_switch_is_for_sport_too(self):
        self.season()
        self.scoreboard(0)
        self.read_kalshi(0)
        self.book.kalshi_off = True
        self.assertEqual(self.book.why(self.panarin, self.at()), "kinds quoted because Kalshi's bot does are switched off")
        with mock.patch.object(self.book.games, "tick") as reads:
            self.book._tick_games(self.t0)
        self.assertEqual(reads.call_args[0][0], set())

    def test_the_next_run_knows_the_games(self):
        self.season()
        self.scoreboard(0, self.game(10))
        again = pf.FairBook(self.root, self.logs.append, kalshi=self.book._kalshi, spawn=None)
        again.load(json.loads(json.dumps(self.book.dump())))
        self.assertEqual(again.games.boards, self.book.games.boards)
        was = {k: v for k, v in self.book.dump().items() if k != "games"}                 # a file from before them
        again.load(json.loads(json.dumps(was)))
        self.assertEqual(again.games.boards, {})

    def test_the_next_run_has_the_same_price(self):
        self.book.set_markets({self.SHIP: ""})
        now = time.time()
        for s in (now - 1800, now):
            self.book.saw(self.SHIP, [(4000, 90.0)], [(4300, 90.0)], s)
        again = pf.FairBook(self.root, self.logs.append, kalshi=self.book._kalshi, spawn=None)
        again.load(json.loads(json.dumps(self.book.dump())))
        self.assertEqual((len(again.own.rows), again.own.dump()), (1, self.book.own.dump()))
        was = {k: v for k, v in self.book.dump().items() if k != "own"}                   # a file from before this price
        again.load(json.loads(json.dumps(was)))
        self.assertEqual(again.own.rows, {})


class TestBoard(_Book):
    """The bot's side of polymarket_board: one pass for each reading of the reward list."""
    ROWS = [{"marketSlug": "kpic-a", "category": "FIN"}]

    def passes(self):
        return [p for (a, _), p in zip(self.args, self.procs) if a[2] == "board"]

    def test_one_pass_for_each_reading_of_the_list(self):
        self.book.tick()
        self.assertEqual(self.procs, [])                            # no list yet
        self.book.set_markets({"rdc-usfed-fomc-2099-01-27-nochng": ""})
        self.book.board(self.ROWS, 7)
        self.book.tick(quoted=["b", "a"])
        (args, kw), = self.args
        self.assertEqual(args[1:], [os.path.join(pf.HERE, "polymarket_fair.py"), "board", "--dir", self.root])
        self.assertEqual(kw["env"]["POLYMARKET_US_MAX_RPS"], str(pf.BOARD_RPS))
        job = pf.read_json(os.path.join(self.root, "board_in.json"))
        self.assertEqual((job["rows"], job["sports"], job["quoted"], list(job["why"])),
                         (self.ROWS, 7, ["a", "b"], ["rdc-usfed-fomc-2099-01-27-nochng"]))
        self.book.board(self.ROWS, 8)
        self.book.tick()
        self.assertEqual(len(self.procs), 1)                        # still running
        self.procs[0].code = 0
        self.book.tick()
        self.assertEqual(len(self.procs), 2)                        # the list was read again meanwhile
        self.procs[1].code = 1
        self.book.tick()
        self.assertEqual(len(self.procs), 2)                        # a failed pass waits for the next list
        self.assertIn("board pass failed (exit 1); see board.log", self.logs)

    def test_a_hanging_pass_is_stopped_and_so_is_one_at_the_end(self):
        self.book.board(self.ROWS, 0)
        self.book.tick()
        self.book._board_started -= pf.BOARD_KILL_S + 1
        self.book.tick()
        self.assertTrue(self.procs[0].killed)
        self.book.board(self.ROWS, 0)
        self.book.tick()
        self.book.stop()
        self.assertTrue(self.procs[1].killed)

    def test_one_that_cannot_start_does_not_hold_up_the_quotes(self):
        self.book.board(self.ROWS, 0)
        with mock.patch.object(pf, "write_json", side_effect=PermissionError("in use")):
            self.book.tick()
            self.book.tick()
        self.assertEqual(([x for x in self.logs if "board" in x], self.procs), (["board pass not started: in use"], []))

    def test_never_beside_the_other_passes_nor_with_the_off_file(self):
        self.book.board(self.ROWS, 0)
        for name in ("_ski_proc", "_match_proc"):
            setattr(self.book, name, _Proc())
            self.book.tick()
            self.assertEqual(self.passes(), [], name)
            setattr(self.book, name, None)
        off = os.path.join(self.root, pf.BOARD_OFF)
        pf.write_json(off, {})
        self.book.tick()
        self.assertEqual(self.passes(), [])
        os.remove(off)
        self.book.tick()
        self.assertEqual(len(self.passes()), 1)
        with mock.patch.object(pf, "kalshi_closed", lambda now: False):
            self.book.offer([ANN])
            self.book.tick()
            self.assertEqual(len(self.procs), 1)                    # the matcher waits for it too
            self.procs[0].code = 0
            self.book.tick()
            self.book.tick()
        self.assertEqual([a[2] for a, _ in self.args], ["board", "match"])


class TestWeather(_Book):
    """Its hours and its switch, in the book."""
    def setUp(self):
        super().setUp()
        self.reads = []
        self.off_file = os.path.join(self.root, "weather_off.txt")
        self.markets = [kalshi("KXHIGHNY-26DEC31-B42.5", 0.40, 0.42, strike_type="between", floor_strike=42, cap_strike=43)]
        self.book = pf.FairBook(self.root, self.logs.append, spawn=None, weather_off_file=self.off_file,
                                kalshi=lambda path, params: self.reads.append(params) or {"markets": self.markets})
        self.aside = None
        p = mock.patch.object(pf, "standing_aside", lambda slug, now: self.aside)
        p.start()
        self.addCleanup(p.stop)

    def test_the_switch(self):
        self.book.set_markets({NYC: ""})
        self.book.refresh_twins()
        self.assertAlmostEqual(self.book.get(NYC).p, 0.41)
        open(self.off_file, "w").close()
        self.book.tick()
        self.assertEqual((self.book.get(NYC), self.book.why(NYC)), (None, "daily weather is switched off"))
        self.assertEqual((self.book.changes, self.logs), (1, ["daily weather is switched off"]))
        n = len(self.reads)
        self.book.refresh_twins()
        self.assertEqual(len(self.reads), n)
        os.remove(self.off_file)
        self.book.tick()
        self.book.refresh_twins()
        self.assertAlmostEqual(self.book.get(NYC).p, 0.41)
        self.assertEqual((self.book.changes, self.logs[-1]), (2, "daily weather is switched on"))

    def test_the_switch_is_read_at_the_start_too(self):
        open(self.off_file, "w").close()
        self.assertTrue(pf.FairBook(self.root, self.logs.append, weather_off_file=self.off_file).weather_off)

    def test_outside_its_hours_it_is_not_read(self):
        self.aside = "pays only in the six hours before its day"
        self.book.set_markets({NYC: ""})
        self.book.refresh_twins()
        self.assertEqual((self.reads, self.book.why(NYC)), ([], self.aside))


class TestCoins(_Book):
    """Their switch, and a fair that is not kept as long as the others."""
    def setUp(self):
        super().setUp()
        self.reads, self.off_file = [], os.path.join(self.root, "crypto_off.txt")
        self.markets = [kalshi("KXBTCD-27JAN0817-T49999.99", 0.50, 0.52, strike_type="greater", floor_strike=49999.99)]
        self.book = pf.FairBook(self.root, self.logs.append, spawn=None, crypto_off_file=self.off_file,
                                kalshi=lambda path, params: self.reads.append(params) or {"markets": self.markets})
        self.aside = None
        p = mock.patch.object(pf, "standing_aside", lambda slug, now: self.aside)
        p.start()
        self.addCleanup(p.stop)
        self.book.set_markets({BTC: "$50,000 or above"})
        self.book.refresh_twins()

    def test_the_switch(self):
        self.assertAlmostEqual(self.book.get(BTC).p, 0.51)
        open(self.off_file, "w").close()
        self.assertTrue(pf.FairBook(self.root, self.logs.append, crypto_off_file=self.off_file).crypto_off)
        self.book.tick()
        self.assertEqual((self.book.get(BTC), self.book.why(BTC)), (None, "coins are switched off"))
        self.assertEqual((self.book.changes, self.logs), (1, ["coins are switched off"]))
        n = len(self.reads)
        self.book.refresh_twins()
        self.assertEqual(len(self.reads), n)
        os.remove(self.off_file)
        self.book.tick()
        self.book.refresh_twins()
        self.assertAlmostEqual(self.book.get(BTC).p, 0.51)

    def test_out_it_is_not_read(self):
        self.reads.clear()
        self.aside = "its last 12 hours"
        self.book.refresh_twins()
        self.assertEqual((self.reads, self.book.why(BTC)), ([], self.aside))

    def test_it_does_not_wait_long_for_a_read_that_fails(self):
        party, ts = "ewc-usp-party-2028-11-07-dem", self.book._twin[BTC].ts
        self.book._twin[party] = pf.Fair(0.5, 0.03, "twin", "E", ts)
        for later, coin, other in ((100, True, True), (130, False, True), (310, False, False)):
            now = datetime.fromtimestamp(ts + later, timezone.utc)
            self.assertEqual([self.book.get(s, now) is not None for s in (BTC, party)], [coin, other], later)
        self.assertEqual(self.book.why(BTC, now), pf.STALE)


class _BotFiles(_Book):
    """A FairBook beside a folder of the Kalshi bot's files, at a time of our own."""
    def setUp(self):
        super().setUp()
        self.bot, self.n, self.now = tempfile.mkdtemp(), 0, ty.TUE
        self.no_yields, self.no_homes = (os.path.join(self.root, f) for f in ("treasury_off.txt", "zillow_off.txt"))
        for p in (mock.patch.object(pf.mm, "kalshi_dir", return_value=self.bot), mock.patch.object(pf.time, "time", lambda: self.now.timestamp())):
            p.start()
            self.addCleanup(p.stop)
        self.spawn = self.book._spawn
        self.book = self.new()

    def new(self):
        book = pf.FairBook(self.root, self.logs.append, kalshi=lambda path, params: {"markets": self.markets}, spawn=self.spawn,
                           yields_off_file=self.no_yields, homes_off_file=self.no_homes)
        book.refresh = lambda: None                             # no thread: refresh_limits is called by hand
        return book

    def write(self, where, name, obj):
        self.n += 1
        pf.write_json(os.path.join(where, name), obj)
        os.utime(os.path.join(where, name), (self.n, self.n))

    def later(self, **kw):
        self.now += timedelta(**kw)
        self.book.tick()


class TestYields(_BotFiles):
    def setUp(self):
        super().setUp()
        self.book.set_markets(dict.fromkeys((HIGH, LOW, FRIDAY), ""))

    def says(self, **kw):
        self.write(self.bot, pf.py.Yields.STATE, ty.state(self.now, **kw))
        self.book.tick()

    def see(self, slug=HIGH):
        return self.book.get(slug, self.now), self.book.why(slug, self.now)

    def test_a_fair_and_its_switch(self):
        self.assertEqual(self.see(), (None, "no live yield from the Kalshi bot"))
        self.says()
        f, why = self.see()
        self.assertEqual((f.source, f.band, f.event, f.ts, f.slack, why), ("yield", 0.04, "tenyc-10yr-hi-mth-01-2027", ty.TUE.timestamp(), 0.0, ""))
        self.assertAlmostEqual(f.p, pf.py.chance(pf.py.bet(HIGH), 5.20, 5.2, ty.TUE))
        self.assertAlmostEqual(self.new().get(HIGH, self.now).p, f.p)           # at the first pass after a restart
        open(self.no_yields, "w").close()
        self.assertEqual(self.new().why(HIGH, self.now), "Treasury yields are switched off")
        changes = self.book.changes
        self.book.tick()
        self.assertEqual((self.see(), self.book.changes, self.logs), ((None, "Treasury yields are switched off"), changes + 1, ["Treasury yields are switched off"]))
        os.remove(self.no_yields)
        self.book.tick()
        self.assertAlmostEqual(self.see()[0].p, f.p)

    def test_its_clock(self):
        self.says()
        with mock.patch.object(pf, "kalshi_closed", return_value=True):         # Kalshi's books are not its fair
            self.assertTrue(self.see()[0])
        self.assertEqual(pf.standing_aside(FRIDAY, ty.et(2027, 1, 8)), "its last day is today")
        self.assertIsNone(pf.standing_aside(HIGH, ty.et(2027, 1, 8)))

    def test_a_ranking_looks_past_the_minutes_when_data_comes_out(self):
        self.now = ty.et(2027, 1, 5, 8, 30)
        self.says()
        self.assertEqual(self.see(), (None, "data comes out now"))
        self.assertAlmostEqual(self.book.lately(HIGH, self.now).p, pf.py.chance(pf.py.bet(HIGH), 5.20, 5.2, self.now))
        self.assertIsNone(self.book.lately("tenyc-10yr-hi-mth-01-2027-gte6pt00", self.now))         # as good as decided

    def test_kalshis_ladder_holds_it_back(self):
        self.says()
        self.markets = [kalshi("KX10YRDIRHM-27JAN29H-T5.29", 0.50, 0.58, strike_type="greater", floor_strike=5.29)]
        self.book.refresh_limits()
        self.assertEqual([(f.max_bid, f.min_ask) for f, _ in (self.see(), self.see(FRIDAY.replace("5pt00", "5pt10")))], [(0.58, 0.50), (None, None)])
        self.now += timedelta(seconds=pf.LIMIT_MAX_AGE_S + 1)
        self.says()
        f = self.see()[0]
        self.assertEqual((f.max_bid, f.min_ask), (None, None))                  # the last read is too old
        self.book.yields_off, self.book._limits = True, {}
        self.book.refresh_limits()
        self.assertEqual(self.book._limits, {})

    def test_it_is_not_polymarkets_own_price(self):
        for m in (0, 30):
            self.book.saw(HIGH, [(4000, 90.0)], [(4300, 90.0)], self.now.timestamp() + m * 60)
        self.assertEqual((self.book.own.rows, self.book.follows(HIGH, self.now), self.see()[0]), ({}, False, None))

    def test_the_matcher_leaves_it_alone(self):
        self.book.offer([HIGH, MIAMI, ANN])
        self.assertEqual(self.book._offered, [ANN])
        pf.use_pairs({HIGH: pair("KX10YRDIRHM-27JAN29H-T5.29"), MIAMI: pair("KXHOME-MIA")}, {})
        self.assertEqual([pf.covers(s) for s in (HIGH, MIAMI)], ["yield", "book"])


class TestHomes(_BotFiles):
    def setUp(self):
        super().setUp()
        self.now = ty.et(2027, 1, 3, 10, 0)
        self.posted = self.now.timestamp() - 18 * 86400.0
        self.book.set_markets({MIAMI: ""})
        for m in (30, 0):
            self.book.saw(MIAMI, [(4000, 90.0)], [(4300, 90.0)], self.now.timestamp() - m * 60)

    def watch(self, posted=None):
        self.write(self.bot, "home_value_fair.json", {"checked_ts": self.now.timestamp(), "release_ts": posted or self.posted})

    def ours(self, mid=473000, at=None, month=(2026, 12)):
        self.write(self.root, "homes.json", {"generated_at": (at or self.now).isoformat(),
                                             "cities": {"miami": {"month": list(month), "mu": pf.ph.math.log(mid), "sd": 0.008}}})

    def homes(self):
        return [a[0] for a in self.args if a[0][2] == "homes"]

    def test_its_own_price_within_fifteen_cents_of_the_model(self):
        self.watch()
        self.book.tick()
        self.assertEqual(self.book.why(MIAMI, self.now), "no forecast for its city and month")
        changes = self.book.changes
        self.ours()
        self.book.tick()
        f, p = self.book.get(MIAMI, self.now), pf.ph.chance(pf.ph.math.log(473000), 0.008, 475000)
        self.assertEqual((round(f.p, 4), f.source, f.band, round(f.max_bid - p, 9), round(p - f.min_ask, 9)), (0.415, "book", 0.03, 0.15, 0.15))
        self.assertEqual(self.book.changes, changes + 1)                        # a ranking is due
        self.ours(mid=468000)                                                   # the model is at 17: no bid over 32
        self.book.tick()
        self.assertLess(self.book.get(MIAMI, self.now).max_bid, 0.33)
        self.assertEqual(self.book.why(MIAMI, ty.et(2027, 1, 5)), "Zillow's own report may name it from now on")
        self.now += timedelta(seconds=1801)                                     # the Kalshi bot is gone
        self.assertEqual((self.book.get(MIAMI, self.now), self.book.why(MIAMI, self.now)), (None, "nobody watches Zillow's files"))

    def test_its_switch(self):
        self.watch()
        self.ours()
        open(self.no_homes, "w").close()
        self.book.tick()
        self.assertEqual((self.book.get(MIAMI, self.now), self.book.why(MIAMI, self.now), self.logs), (None, "home values are switched off", ["home values are switched off"]))
        os.remove(os.path.join(self.root, "homes.json"))
        self.book.homes = pf.ph.Homes()
        self.book.tick()
        self.assertEqual(self.homes(), [])
        os.remove(self.no_homes)
        self.book.tick()
        self.assertEqual(len(self.homes()), 1)

    def test_the_files_are_read_once_after_each_new_one(self):
        self.book.tick()
        self.assertEqual(self.homes(), [])                      # nobody has said when the last was posted
        self.watch()
        self.book.tick()
        self.assertEqual(self.homes()[0][1:], [os.path.join(pf.HERE, "polymarket_fair.py"), "homes", "--dir", self.root])
        self.later(minutes=2)
        self.ours()
        self.procs[-1].code = 0
        self.later(hours=2)
        self.assertEqual(len(self.homes()), 1)
        self.watch(posted=self.now.timestamp() - 60)
        self.book.tick()
        self.assertEqual(len(self.homes()), 2)
        self.later(seconds=pf.HOMES_KILL_S + 1)
        self.assertTrue(self.procs[-1].killed)
        self.later(seconds=20)
        self.assertEqual((len(self.homes()), self.logs), (2, ["homes pass ran past 20 min: stopped", "homes pass failed (exit -9); see homes.log"]))
        self.later(hours=1)
        self.book.stop()
        self.assertEqual((len(self.homes()), self.procs[-1].killed), (3, True))

    def test_from_the_fifth_nothing_is_read(self):
        self.now = ty.et(2027, 1, 5, 0, 1)
        self.watch()
        self.book.tick()
        self.assertEqual(self.homes(), [])
        self.book.set_markets({MIAMI: "", "hpizlw-miamizhvi-jan-2027-02-16-gt475k": ""})
        self.book.tick()
        self.assertEqual(len(self.homes()), 1)


class TestOurModels(_Book):
    """Daily weather Kalshi lists no same bet on: the line through its event, and NOAA's child."""
    def setUp(self):
        super().setUp()
        self.off, self.no_weather, self.no_deeper, self.no_wide = (os.path.join(self.root, f) for f in (
            "weather_models_off.txt", "weather_off.txt", "weather_deeper_off.txt", "weather_wide_off.txt"))
        self.markets = highs()

        def get(path, params):
            if path == "/markets/orderbooks":
                return {"orderbooks": [order_book(m) for m in self.markets if m["ticker"] in params["tickers"]]}
            if params.get("event_ticker", "").startswith("KXSNOW"):
                return {"markets": [kalshi("KXSNOW-26DEC31-NYC", 0.30, 0.34)]}
            return {"markets": self.markets}
        self.get, self.spawn, self.aside = get, self.book._spawn, None
        self.book = self.new()
        p = mock.patch.object(pf, "standing_aside", lambda slug, now: self.aside)
        p.start()
        self.addCleanup(p.stop)

    def new(self):
        return pf.FairBook(self.root, self.logs.append, kalshi=self.get, spawn=self.spawn,
                           weather_off_file=self.no_weather, models_off_file=self.off, deeper_off_file=self.no_deeper,
                           wide_off_file=self.no_wide)

    def write(self, ps, age_s=0.0, out=None):
        ts = datetime.now(timezone.utc) - timedelta(seconds=age_s)
        path = os.path.join(self.root, "noaa.json")
        pf.write_json(path, {"generated_at": ts.isoformat(), "out": out or {}, "run": "x",
                             "markets": {s: {"p": p, "event": pf.event_of(s)} for s, p in ps.items()}})
        self.at = getattr(self, "at", time.time()) + 5          # two passes never share a file time
        os.utime(path, (self.at, self.at))

    def test_the_line_is_read_again_from_its_six_books(self):
        self.book.set_markets({OVER[1]: "", NYC: ""})
        self.book.refresh_twins()
        was = self.book.get(OVER[1])
        self.assertEqual((was.source, len(was.mids)), ("twin", 6))
        self.markets = highs(mean=46.5)
        self.book.tick(dict, [OVER[1]])
        self.assertLess(self.book.get(OVER[1]).p, was.p - 0.01)
        again = self.new()
        again.load(json.loads(json.dumps(self.book.dump())))
        self.assertEqual((again._twin, again._ticker, again._mids), (self.book._twin, self.book._ticker, self.book._mids))
        before = {**self.book.dump(), "mids": {NYC: [[0.12, 1000.0]]}}                    # as the version before wrote them
        again.load(json.loads(json.dumps(before)))
        self.assertEqual(again._mids, {NYC: [(0.12, 1000.0, 0.0)]})

    def test_the_stream_watches_all_six(self):
        class Stream:
            def watch(self, tickers, mids):
                self.got = tickers, mids
        self.book.set_markets({OVER[1]: "", NYC: ""})
        self.book.refresh_twins()
        self.book.stream = stream = Stream()
        self.book._watch_stream([OVER[1], NYC, GUST])
        f = self.book.get(OVER[1])
        self.assertEqual(sorted(stream.got[0]), sorted([m["ticker"] for m in self.markets] + ["KXHIGHNY-26DEC31-B42.5"]))
        self.assertEqual({t: round(p, 9) for t, p in stream.got[1].items()},
                         {t: round(p, 9) for t, p in zip(f.ticker.split(","), f.mids)})

    def test_a_jump_names_our_market(self):
        self.book.set_markets({OVER[1]: ""})
        self.book.refresh_twins()
        self.markets = highs(mean=48)
        self.book.refresh_twins()
        self.assertTrue(self.logs[0].startswith(f"JUMP {OVER[1]}: "), self.logs)
        self.assertIn("jumped", self.book.why(OVER[1]))

    def test_the_switch_leaves_kalshis_own_bets(self):
        self.book.set_markets(dict.fromkeys((OVER[1], NYC, GUST, SNOW), ""))
        self.book.refresh()
        self.write({GUST: 0.4, SNOW: 0.2})
        self.book.load_noaa()
        self.assertTrue(all(self.book.get(s) for s in (OVER[1], NYC, GUST, SNOW)))
        open(self.off, "w").close()
        self.book.tick()
        self.assertEqual({s: self.book.why(s) for s in (OVER[1], GUST, SNOW)},
                         dict.fromkeys((OVER[1], GUST, SNOW), "our models of daily weather are switched off"))
        self.assertIsNotNone(self.book.get(NYC))
        self.assertEqual((self.logs[-1], self.procs), ("our models of daily weather are switched off", []))
        self.assertTrue(self.new().models_off)
        os.remove(self.off)
        self.book.tick()
        self.assertTrue(all(self.book.get(s) for s in (OVER[1], NYC, GUST, SNOW)))
        open(self.no_weather, "w").close()
        self.book.tick()
        self.assertEqual({self.book.why(s) for s in (OVER[1], NYC, GUST, SNOW)}, {"daily weather is switched off"})

    def test_the_switch_for_a_thin_touch(self):
        books = self.get

        def get(path, params):
            said = books(path, params)
            for b in said.get("orderbooks", ()):
                b["orderbook_fp"]["yes_dollars"].append([f"{bid - 0.01:.4f}", "40.00"])
            return said
        self.get, self.book = get, None
        bid, self.markets[1]["yes_bid_size_fp"] = float(self.markets[1]["yes_bid_dollars"]), "2"
        self.book = self.new()
        self.book.set_markets({NYC: "", OVER[1]: ""})
        self.book.refresh_twins()
        self.assertTrue(self.book.get(NYC) and self.book.get(OVER[1]))
        open(self.no_deeper, "w").close()
        self.book.tick(dict, [NYC, OVER[1]])
        self.assertEqual(self.logs[-1], "temperatures behind a thin Kalshi price are switched off")
        self.assertTrue(self.new().deeper_off)
        self.book.tick(dict, [NYC, OVER[1]])                    # the next pass prices without them
        self.assertEqual((self.book.why(NYC), bool(self.book.get(OVER[1]))), (pf.THIN, True))
        self.assertEqual(self.book.lately(NYC).p, self.book._had[NYC].p)                  # ... a ranking for half an hour more
        os.remove(self.no_deeper)
        self.book.tick()
        self.book.tick(dict, [NYC])
        self.assertTrue(self.book.get(NYC))

    def test_the_switch_for_a_wide_book(self):
        for i in (1, 2):
            self.markets[i]["yes_ask_dollars"] = f"{float(self.markets[i]['yes_bid_dollars']) + 0.06:.4f}"
        self.book.set_markets({NYC: "", OVER[1]: ""})
        self.book.refresh_twins()
        self.assertEqual([self.book.get(s).width for s in (NYC, OVER[1])], [0.06, 0.06])
        open(self.no_wide, "w").close()
        self.assertTrue(self.new().wide_off)
        self.book.tick(dict, [NYC, OVER[1]])
        self.assertEqual(self.logs[-1], "temperatures off a wide Kalshi book are switched off")
        self.book.tick(dict, [NYC, OVER[1]])
        self.assertEqual([self.book.why(s) for s in (NYC, OVER[1])], [pf.WIDE, "Kalshi: wide book in its event"])
        os.remove(self.no_wide)
        self.book.tick()
        self.book.tick(dict, [NYC, OVER[1]])
        self.assertTrue(self.book.get(NYC) and self.book.get(OVER[1]))

    def test_its_child_runs_in_the_hours_it_prices_something(self):
        self.book.set_markets(dict.fromkeys((OVER[1], NYC, GUST, SNOW), ""))
        self.aside = "pays only in the six hours before its day"
        self.book.tick()
        self.assertEqual(self.procs, [])
        self.aside = None
        self.book.tick()
        self.assertEqual(self.args[0][0][1:], [os.path.join(pf.HERE, "polymarket_fair.py"), "noaa", "--dir", self.root])
        with open(os.path.join(self.root, "noaa_in.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"slugs": [SNOW, GUST]})
        self.book.tick()
        self.procs[0].code = 0
        self.book.tick()
        self.assertEqual(len(self.procs), 1)                    # its 20 min are not up
        self.book._noaa_started -= pf.NOAA_S
        self.book.tick()
        self.assertEqual((len(self.procs), self.logs), (2, []))
        self.book._noaa_started -= pf.NOAA_KILL_S + 1
        self.book.tick()
        self.assertTrue(self.procs[1].killed)
        self.book.tick()
        self.assertEqual((len(self.procs), self.logs[-1]), (2, "noaa pass failed (exit -9); see noaa.log"))
        self.book._noaa_started -= pf.NOAA_S
        self.book.tick()
        self.book.stop()
        self.assertEqual((len(self.procs), self.procs[2].killed), (3, True))

    def test_its_file(self):
        burst = GUST.replace("20to24", "gte35")
        self.book.set_markets(dict.fromkeys((GUST, burst, SNOW, DSM), ""))
        self.assertEqual(self.book.why(GUST), "no model value")
        self.write({GUST: 0.436, burst: 0.01}, out={SNOW: "no forecast for that airport"})
        self.book.load_noaa()
        f = self.book.get(GUST)
        self.assertEqual((f.p, f.band, f.source, f.event, f.ticker, f.max_bid), (0.436, pf.NOAA_BAND, "noaa", pf.event_of(GUST), "", None))
        self.assertEqual((self.book.why(SNOW), self.book.why(DSM)), ("no forecast for that airport", "no model value"))
        self.assertEqual(self.book.changes, 1)
        self.write({GUST: 0.436, burst: 0.01})
        self.book.load_noaa()                                   # the same forecast again: nothing to rank for
        self.assertEqual((self.book.changes, self.book.why(SNOW)), (1, "no model value"))
        self.write({GUST: 0.45, burst: 0.01}, age_s=pf.NOAA_MAX_AGE_S + 5)
        self.book.load_noaa()
        self.assertEqual((self.book.changes, self.book.why(GUST)), (2, "noaa source is stale"))

    def test_snow_bids_no_more_than_a_trace_costs(self):
        self.book.set_markets({SNOW: ""})
        self.write({SNOW: 0.5})
        self.book.load_noaa()
        self.book.refresh()
        f = self.book.get(SNOW)
        self.assertEqual((f.edge("bid"), f.edge("ask")), (0.34, 0.5))


class TestNewEvents(_Book):
    """The bot's side of polymarket_match: its child process, its file and its switch."""
    def setUp(self):
        super().setUp()
        self.n = 0
        p = mock.patch.object(pf, "kalshi_closed", lambda now: False)
        p.start()
        self.addCleanup(p.stop)

    def write(self, pairs, others=None, looked=(ANN, BO, CY), at=None):
        path = os.path.join(self.root, "pairs.json")
        pf.write_json(path, {"generated_at": (at or datetime.now(timezone.utc)).isoformat(), "looked": list(looked),
                             "pairs": pairs, "others": others or {}})
        self.n += 1
        os.utime(path, (1e9 + self.n, 1e9 + self.n))              # two writes within one clock tick

    def matches(self):
        return [a for a, _ in self.args if a[2] == "match"]

    def test_the_child_looks_at_what_no_rule_covers(self):
        self.book.tick()
        self.assertEqual(self.procs, [])                            # nothing to look at
        self.book.offer([CY, ANN, SKI, "pvwc-usp-tx-2028-11-07-dem"])
        self.book.tick()
        (args, kw), = self.args
        self.assertEqual(args[1:], [os.path.join(pf.HERE, "polymarket_fair.py"), "match", "--dir", self.root])
        self.assertEqual((kw["env"]["IMM_STATUS_DIR"], kw["env"]["POLYMARKET_US_MAX_RPS"]), (self.root, str(pf.MATCH_RPS)))
        self.assertEqual(pf.read_json(os.path.join(self.root, "match_in.json")), {"slugs": [ANN, CY]})
        self.book.tick()
        self.assertEqual(len(self.procs), 1)                        # still running
        self.write({ANN: pair()}, looked=(ANN, CY))
        self.procs[0].code = 0
        self.book.tick()
        self.assertEqual(len(self.procs), 1)                        # done, nothing new to look at
        self.book.offer([ANN, BO, CY])
        self.book.tick()
        self.assertEqual(len(self.procs), 1)                        # a new market, but it just ran
        self.book._match_started -= pf.MATCH_NEW_S
        self.book.tick()
        self.assertEqual(len(self.procs), 2)
        self.book.stop()
        self.assertTrue(self.procs[1].killed)

    def test_it_looks_again_every_two_hours(self):
        self.write({}, at=datetime.now(timezone.utc) - timedelta(seconds=pf.MATCH_S - 60))
        self.book.offer([ANN])
        self.book.tick()
        self.assertEqual(self.procs, [])
        self.write({}, at=datetime.now(timezone.utc) - timedelta(seconds=pf.MATCH_S + 60))
        self.book.tick()
        self.assertEqual(len(self.matches()), 1)

    def test_a_failed_or_hanging_pass_goes_again_half_an_hour_on(self):
        self.book.offer([ANN])
        self.book.tick()
        self.procs[0].code = 1
        self.book.tick()
        self.assertTrue(any("match pass failed (exit 1)" in x for x in self.logs), self.logs)
        self.assertEqual(len(self.procs), 1)
        self.book._match_started -= pf.MATCH_NEW_S
        self.book.tick()
        self.assertEqual(len(self.procs), 2)
        self.book._match_started -= pf.MATCH_KILL_S + 1
        self.book.tick()
        self.assertTrue(self.procs[1].killed)
        self.assertTrue(any("ran past 30 min" in x for x in self.logs), self.logs)

    def test_never_beside_the_ski_pass_nor_in_kalshis_closure(self):
        self.book.offer([ANN])
        self.book._ski_proc = _Proc()
        self.book.tick()
        self.assertEqual(self.matches(), [])
        self.book._ski_proc.code = 0
        with mock.patch.object(pf, "kalshi_closed", lambda now: True):
            self.book.tick()
            self.assertEqual(self.matches(), [])
        self.book.tick()
        self.assertEqual(len(self.matches()), 1)

    def test_a_new_event_is_in_at_the_next_tick(self):
        self.write({ANN: pair(), BO: pair("KXOSCARACTO-27-B")}, {CY: "Oscar Winner: Best Actor"})
        self.book.tick()
        self.assertEqual((self.book.changes, pf.covers(ANN), list(pf.siblings())), (1, "twin", [CY]))
        self.assertIn("NEW EVENT Oscar Winner: Best Actor: 2 markets on KXOSCARACTO-27", self.logs)
        self.write({ANN: pair(), BO: pair("KXOSCARACTO-27-B")}, {CY: "Oscar Winner: Best Actor"})
        self.book.tick()
        self.assertEqual(self.book.changes, 1)                      # the same answer again
        off = {"off": "the two sites do not price it alike", "off_at": 2.0}
        self.write({ANN: pair(**off), BO: pair("KXOSCARACTO-27-B", **off)})
        self.book.tick()
        self.assertEqual(self.book.changes, 2)
        self.assertIn("EVENT OUT Oscar Winner: Best Actor: 2 markets on KXOSCARACTO-27: the two sites do not price it alike", self.logs)
        self.assertEqual(self.book.why(ANN), off["off"])
        self.assertEqual(self.book.summary()["new_events"]["events"], 0)

    def test_what_was_found_is_there_after_a_restart(self):
        self.write({ANN: pair()})
        again = pf.FairBook(self.root, self.logs.append, kalshi=lambda *a: {"markets": []})
        self.assertEqual((pf.covers(ANN), again.new_off), ("twin", False))
        with open(os.path.join(self.root, "pairs.json"), "w", encoding="utf-8") as f:
            f.write("{")
        again.tick()
        self.assertEqual(pf.covers(ANN), "twin")                    # half a file changes nothing

    def test_the_switch(self):
        self.write({ANN: pair()})
        self.markets[:] = [kalshi("KXOSCARACTO-27-A", 0.40, 0.41)]
        with mock.patch.object(pf, "standing_aside", lambda slug, now: None):
            self.book.tick()
            self.book.set_markets({ANN: "Ann Lee"})
            self.book.refresh()
            self.assertAlmostEqual(self.book.get(ANN).p, 0.405)
            open(self.off_file, "w").close()
            self.book.offer([ANN, "new-2027"])
            self.book._matched_at = self.book._match_started = 0.0
            self.book.tick()
            self.assertEqual((self.book.get(ANN), self.book.why(ANN), self.matches()), (None, "new events are switched off", []))
            self.assertEqual((self.book.changes, self.book.summary()["new_events"]["off"]), (2, True))
            self.assertIn("new events are switched off", self.logs)
            os.remove(self.off_file)
            self.book.tick()
            self.assertAlmostEqual(self.book.get(ANN).p, 0.405)
            self.assertEqual((self.book.changes, len(self.matches())), (3, 1))

    def test_a_pair_that_stands_aside_is_not_read(self):
        reads = []
        self.book._kalshi = lambda path, params: reads.append(params) or {"markets": []}
        self.write({ANN: pair(dark=[["2020-01-01", "", "its show"]])})
        self.book.load_pairs()
        self.book.set_markets({ANN: ""})
        self.book.refresh_twins()
        self.assertEqual(reads, [])

    def test_the_children_the_command_line_knows(self):
        with mock.patch.object(pf.mm, "child", return_value="2 fit") as child, mock.patch("builtins.print"):
            self.assertEqual(pf.main(["match", "--dir", self.root]), 0)
        child.assert_called_once_with(self.root)
        import polymarket_noaa as pn
        with mock.patch.object(pn, "child", return_value="37 markets") as child, mock.patch("builtins.print"):
            self.assertEqual(pf.main(["noaa", "--dir", self.root]), 0)
        child.assert_called_once_with(self.root)
        with mock.patch.object(pf.ph, "child", return_value="8 cities") as child, mock.patch("builtins.print"):
            self.assertEqual(pf.main(["homes", "--dir", self.root]), 0)
        child.assert_called_once_with(self.root)


class TestChildReadsTheBotsParser(unittest.TestCase):
    def test_pips(self):
        self.assertEqual(pm.PIPS, 10_000)       # ski_child divides by it


if __name__ == "__main__":
    unittest.main()
