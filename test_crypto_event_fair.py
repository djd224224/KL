"""Tests for crypto_event_fair (Jack 2026-11-13: "you can quote both sides on
these, built around fair value"). No network: the feeds are injected."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import math
import unittest

import crypto_event_fair as cef
import crypto_updown_mm as ud

EVENT_RULES = ("If the simple average of CF Benchmarks' Bitcoin Real-Time Index "
               "(BRTI) over the 60 seconds immediately before 3:30pm EST on Dec 9, "
               "2026 is above $78000 per bitcoin, then the market resolves to Yes.")
TOUCH_RULES = ("If a qualifying one-minute average of the CF Bitcoin Real-Time Index "
               "(BRTI) is above $120,000 after issuance at Nov 10, 2026 at 12:00 PM "
               "EST and before Jan 1, 2027 at 12:00 AM EST, then the market resolves to Yes.")
NOW = 1794617729.0                      # 2026-11-14 ~01:00Z
CLOSE = "2026-12-09T20:30:00Z"


def market(ticker="KXBTCEVENT-09DEC261530-T7800000", strike=78000, rules=EVENT_RULES,
           early=None, st="greater", close=CLOSE):
    return {"ticker": ticker, "event_ticker": ticker.rsplit("-", 1)[0],
            "strike_type": st, "floor_strike": strike, "cap_strike": None,
            "rules_primary": rules, "early_close_condition": early,
            "close_time": close}


class TestShapes(unittest.TestCase):
    def test_series_asset(self):
        self.assertEqual(cef.series_asset("KXBTCEVENT"), "BTC")
        self.assertEqual(cef.series_asset("KXHYPEEVENT"), "HYPE")
        self.assertIsNone(cef.series_asset("KXBTCHITBY"))
        self.assertIsNone(cef.series_asset("KXFOOEVENT"))        # no fleet pair

    def test_only_terminal_strikes_price(self):
        self.assertEqual(cef.terminal_shape(market()), ("greater", 78000.0, None))
        # the touch markets: early close, "before Jan 1"
        self.assertEqual(cef.terminal_shape(market(rules=TOUCH_RULES, early="touch")),
                         (None, None, None))
        self.assertEqual(cef.terminal_shape(market(rules=TOUCH_RULES)), (None, None, None))
        self.assertEqual(cef.terminal_shape(market(st="custom")), (None, None, None))
        for rules in (  # the ETH / SOL / HYPE wording (11/14)
                "If the simple average of CF Benchmarks' CME CF Ether-Dollar Real Time Index "
                "(ETHUSD_RTI) over the 60 seconds immediately before 11:00am EST on Dec 1, "
                "2026 is above $2100 per unit of Ethereum (ETH), then the market resolves to Yes.",
                "If the simple average of CF Benchmarks' CF Hyperliquid-Dollar Spot Rate "
                "(HYPEUSD_RTI) over the 60 seconds immediately before 9:30am EST on Nov 17, "
                "2026 is above $70 per unit of HYPE (HYPE), then the market resolves to Yes."):
            self.assertEqual(cef.terminal_shape(market(rules=rules))[0], "greater")
        m = market(st="between")
        m["cap_strike"] = 80000
        self.assertEqual(cef.terminal_shape(m), ("between", 78000.0, 80000.0))

    def test_the_fleets_terminal_model(self):
        for spot, k, sig, t in ((68238.6, 78000, 0.0211, 25.82), (68238.6, 70000, 0.0211, 3.57),
                                (1929.0, 1800, 0.0338, 10.0)):
            self.assertAlmostEqual(cef.terminal_prob(spot, k, sig, t),
                                   ud.terminal_prob(spot, k, sig, t), places=12)
        self.assertEqual(cef.terminal_prob(100, 90, 0.02, 0.0), 1.0)

    def test_the_narrowed_defaults(self):
        # Jack 2026-11-14: "Yes, narrow it"
        self.assertEqual((cef.SPOT_BAND, cef.VOL_LO, cef.VOL_HI), (0.005, 0.9, 1.11))
        p, lo, hi = cef.price_band("greater", 73000.0, None, 68248.7, 0.0211, 17.5)
        p1, lo1, hi1 = cef.price_band("greater", 73000.0, None, 68248.7, 0.0211, 17.5,
                                      0.01, 0.8, 1.25)
        self.assertAlmostEqual(p, p1)
        self.assertGreater(lo, lo1)
        self.assertLess(hi, hi1)

    def test_the_band_holds_the_fair_and_widens_when_the_spot_matters(self):
        p, lo, hi = cef.price_band("greater", 71500.0, None, 68238.6, 0.0211, 25.82)
        self.assertLess(lo, p)
        self.assertLess(p, hi)
        self.assertAlmostEqual(100 * p, 31.2, delta=0.2)          # the 01:00Z read
        p3, lo3, hi3 = cef.price_band("greater", 69000.0, None, 68238.6, 0.0211, 3.57)
        self.assertGreater(hi3 - lo3, hi - lo)                   # 3.6 days: wider
        # a 'between' bucket's grid includes the middle, so its peak is in it
        p, lo, hi = cef.price_band("between", 67000.0, 69000.0, 68000.0, 0.0211, 3.0)
        self.assertLessEqual(lo, p)
        self.assertLessEqual(p, hi)


class TestWatch(unittest.TestCase):
    def _watch(self, prices, markets=None, closes=None):
        calls = []
        prices = list(prices)
        mk = markets if markets is not None else [market(), market(
            "KXBTCHITBY-01JAN270000-12000000-YES", 120000, TOUCH_RULES, "touch")]

        def get_json(path, params):
            calls.append((path, dict(params)))
            if params.get("series_ticker") == "KXBTCEVENT":
                return {"markets": [m for m in mk if m["ticker"].startswith("KXBTCEVENT")]}
            return {"markets": []}

        def price(asset, prev):
            v = prices.pop(0)
            if isinstance(v, Exception):
                raise v
            return v
        cl = closes or [60000 * math.exp(0.02 * math.sin(i)) for i in range(400)]
        w = cef.CryptoEventWatch(get_json, lambda: ["KXBTCEVENT", "KXBTCHITBY"],
                                 fetch_price=price, fetch_closes=lambda a, n: cl)
        return w, calls

    def test_refresh_prices_the_terminal_strikes(self):
        w, calls = self._watch([68238.6])
        snap = w.refresh(NOW)
        self.assertEqual([c[1]["series_ticker"] for c in calls], ["KXBTCEVENT"])   # EVENT only
        e = snap["markets"]["KXBTCEVENT-09DEC261530-T7800000"]
        self.assertEqual((e["asset"], e["kind"], e["spot"]), ("BTC", "greater", 68238.6))
        self.assertLess(e["p_lo"], e["p"])
        self.assertLess(e["p"], e["p_hi"])
        self.assertAlmostEqual(e["t_days"], (1796848200.0 - NOW) / 86400.0, places=3)
        self.assertIsNone(snap["assets"]["BTC"]["hold_until"])
        self.assertEqual(snap["errors"], [])

    def test_a_jump_under_1_5_pct_does_not_hold(self):
        # Jack 2026-12-04: "raise the jump threshold to 1.5% and go dark for 3min" -- a +1.3% 5-min
        # move (BTC's 14:35Z range was 1.32%) held the coin at the old 1%
        self.assertEqual((cef.JUMP_PCT, cef.JUMP_HOLD_SECS), (0.015, 180))
        w, _ = self._watch([68000.0, 68100.0, 68900.0, 68950.0])
        w.refresh(NOW)
        w.refresh(NOW + 30)
        snap = w.refresh(NOW + 60)                    # +1.3% inside 5 min
        self.assertIsNone(snap["assets"]["BTC"]["hold_until"])

    def test_a_jump_holds_the_asset(self):
        w, _ = self._watch([68000.0, 68100.0, 69100.0, 69150.0])
        w.refresh(NOW)
        w.refresh(NOW + 30)
        snap = w.refresh(NOW + 60)                    # +1.6% inside 5 min
        self.assertEqual(snap["assets"]["BTC"]["hold_until"], NOW + 60 + cef.JUMP_HOLD_SECS)
        self.assertEqual(snap["markets"]["KXBTCEVENT-09DEC261530-T7800000"]["hold_until"],
                         NOW + 60 + cef.JUMP_HOLD_SECS)
        snap = w.refresh(NOW + 400)                   # the window has moved on
        self.assertEqual(snap["assets"]["BTC"]["hold_until"], NOW + 60 + cef.JUMP_HOLD_SECS)

    def test_a_failed_spot_ages_and_a_first_one_errs(self):
        w, _ = self._watch([RuntimeError("down")])
        snap = w.refresh(NOW)
        self.assertIn("err", snap["markets"]["KXBTCEVENT-09DEC261530-T7800000"])
        w, _ = self._watch([68000.0, RuntimeError("down")])
        w.refresh(NOW)
        snap = w.refresh(NOW + 30)
        e = snap["markets"]["KXBTCEVENT-09DEC261530-T7800000"]
        self.assertEqual(e["spot_ts"], NOW)           # the gate's TTL ages it out
        self.assertTrue(any("spot" in x for x in snap["errors"]))


class TestSpotOnlyAssets(unittest.TestCase):
    """SPOT-ONLY ASSETS (Jack 2026-12-09, "B, any time"): the IMM's crypto TOUCH near-spot
    holdout reads the spot of coins with no *EVENT series of their own -- the spot and its
    jump hold, no sigma, no markets priced."""

    def _watch(self, prices, spot_assets, vol_calls):
        def get_json(path, params):
            if params.get("series_ticker") == "KXBTCEVENT":
                return {"markets": [market()]}
            return {"markets": []}

        def price(asset, prev):
            v = prices[asset].pop(0)
            if isinstance(v, Exception):
                raise v
            return v

        def closes(asset, n):
            vol_calls.append(asset)
            return [60000 * math.exp(0.02 * math.sin(i)) for i in range(400)]
        return cef.CryptoEventWatch(get_json, lambda: ["KXBTCEVENT"], fetch_price=price,
                                    fetch_closes=closes, spot_assets=spot_assets)

    def test_a_spot_only_coin_reads_its_spot_and_no_sigma(self):
        vol = []
        w = self._watch({"BTC": [68000.0], "XRP": [2.41]}, lambda: ["XRP", "BTC", "NOPE"], vol)
        snap = w.refresh(NOW)
        self.assertEqual(snap["assets"]["XRP"]["spot"], 2.41)
        self.assertEqual(snap["assets"]["XRP"]["spot_ts"], NOW)
        self.assertIsNone(snap["assets"]["XRP"]["sigma"])
        self.assertEqual(vol, ["BTC"])                        # no candles for XRP
        self.assertNotIn("NOPE", snap["assets"])              # no Kraken pair: ignored
        self.assertEqual(snap["assets"]["BTC"]["spot"], 68000.0)   # read once, as before
        self.assertEqual(snap["errors"], [])
        self.assertEqual(set(snap["markets"]), {"KXBTCEVENT-09DEC261530-T7800000"})

    def test_a_spot_only_coin_jumps_and_fails_like_the_rest(self):
        w = self._watch({"BTC": [68000.0] * 3, "XRP": [2.40, 2.45, RuntimeError("down")]},
                        lambda: ["XRP"], [])
        w.refresh(NOW)
        snap = w.refresh(NOW + 30)                            # +2.1% inside 5 min
        self.assertEqual(snap["assets"]["XRP"]["hold_until"], NOW + 30 + cef.JUMP_HOLD_SECS)
        snap = w.refresh(NOW + 60)                            # a failed read: the spot ages
        self.assertEqual(snap["assets"]["XRP"]["spot_ts"], NOW + 30)
        self.assertTrue(any(x.startswith("XRP spot") for x in snap["errors"]))
        w = self._watch({"BTC": [68000.0], "XRP": [RuntimeError("down")]}, lambda: ["XRP"], [])
        snap = w.refresh(NOW)                                 # never read: no spot, an err
        self.assertIsNone(snap["assets"]["XRP"]["spot"])
        self.assertIn("spot", snap["assets"]["XRP"]["err"])

    def test_a_failing_asset_list_costs_only_those_coins(self):
        def boom():
            raise RuntimeError("bad")
        w = self._watch({"BTC": [68000.0]}, boom, [])
        snap = w.refresh(NOW)
        self.assertEqual(set(snap["assets"]), {"BTC"})
        self.assertIn("p", snap["markets"]["KXBTCEVENT-09DEC261530-T7800000"])
        self.assertTrue(any(x.startswith("spot assets") for x in snap["errors"]))
        w = cef.CryptoEventWatch(None, lambda: [], fetch_price=lambda a, p: 1.0,
                                 fetch_closes=lambda a, n: [])
        self.assertIsNone(w.spot_assets_fn)                   # the default: none


# CRYPTO OPEN FAIR (Jack 2026-12-09: "yes build it, all crypto should have fair"): the open
# family's touch, race and terminal markets, with the rules Kalshi wrote for them on 12/09.
PRICE_LESS_RULES = ("If the Bitcoin spot price according to the CF Bitcoin Real-Time Index is "
                    "below $40000 starting Dec 4, 2026 and before Jun 30, 2027 at 11:59 PM ET, "
                    "then the market resolves to Yes.")
PRICE_EARLY = "This market will close and expire early if Bitcoin crosses the specified price threshold."
RACE_RULES = ("If BTC reaches $45,000 before reaching $50,000 between Issuance and 11:59 PM on "
              "Dec 31, 2027, then the market resolves to Yes.")
RACE_RULES2 = ("The market tracks whether the cryptocurrency price reaches the first threshold "
               "before the second threshold. ... If $45,000 is reached first, the market resolves "
               "to Yes. If $50,000 is reached first, the market resolves to No. If neither "
               "threshold is reached by the deadline, the market resolves to No.")
SOL_TERMINAL_RULES = ("If the simple average of the sixty seconds of CF Benchmarks' SOLUSD_RTI is "
                      "above $500.00 at 12 AM EST on Jan 1, 2027, then the market resolves to Yes.")
T0 = 1796817600.0                       # 2026-12-09 12:00Z


def open_row(ticker, st=None, floor=None, cap=None, rules="", rules2="", early=None,
             close="2027-07-01T03:59:00Z", exp=None):
    return {"ticker": ticker, "strike_type": st, "floor_strike": floor, "cap_strike": cap,
            "rules_primary": rules, "rules_secondary": rules2, "early_close_condition": early,
            "close_time": close, "expected_expiration_time": exp or close}


class TestOpenShapes(unittest.TestCase):
    def test_touch_markets(self):
        sh = cef.open_shape(open_row("KXBTCPRICE-40000-27JUN30", "less", cap=40000,
                                     rules=PRICE_LESS_RULES, early=PRICE_EARLY))
        self.assertEqual((sh["kind"], sh["lo"], sh["hi"]), ("touch_min", None, 40000.0))
        self.assertEqual(sh["deadline_ts"], cef._ts_of("2027-07-01T03:59:00Z"))
        sh = cef.open_shape(open_row("KXBTCHITBY-01JAN280000-10000000-YES", "greater",
                                     floor=100000, rules=TOUCH_RULES, early="closes at the first 10 AM"))
        self.assertEqual((sh["kind"], sh["lo"]), ("touch_max", 100000.0))
        # the deadline is the earlier of close and expected expiration: KXSOLABOVEBY closes at
        # 10:00 ET after its midnight deadline; KXBTCPRICE expires a month after its own
        sh = cef.open_shape(open_row("KXSOLABOVEBY-01JAN270000-12500-YES", "greater", floor=125,
                                     early="expiration will be moved earlier",
                                     close="2027-01-01T15:00:00Z", exp="2027-01-01T05:00:00Z"))
        self.assertEqual(sh["deadline_ts"], cef._ts_of("2027-01-01T05:00:00Z"))
        sh = cef.open_shape(open_row("KXBTCPRICE-25000-26DEC13", "less", cap=25000, early=PRICE_EARLY,
                                     close="2026-12-14T04:59:00Z", exp="2027-01-13T04:59:00Z"))
        self.assertEqual(sh["deadline_ts"], cef._ts_of("2026-12-14T04:59:00Z"))
        self.assertIn("err", cef.open_shape(open_row("X", "custom", early=PRICE_EARLY)))
        self.assertIn("err", cef.open_shape(open_row("X", "greater", early=PRICE_EARLY)))  # no strike

    def test_race_markets(self):
        sh = cef.open_shape(open_row("KXBTC45VS50-BTC-27DEC31", rules=RACE_RULES, rules2=RACE_RULES2,
                                     early="close early if either threshold is reached",
                                     close="2028-01-01T04:59:00Z"))
        self.assertEqual((sh["kind"], sh["lo"], sh["hi"], sh["yes_low"]),
                         ("race", 45000.0, 50000.0, True))
        up = RACE_RULES.replace("$45,000 before reaching $50,000", "$100,000 before reaching $25,000")
        sh = cef.open_shape(open_row("KXBTC100VS25-BTC-27DEC31", rules=up, rules2=RACE_RULES2))
        self.assertEqual((sh["lo"], sh["hi"], sh["yes_low"]), (25000.0, 100000.0, False))
        # a race whose rules do not say what neither-by-the-deadline is: no fair
        self.assertIn("err", cef.open_shape(open_row("KXBTC45VS50-X", rules=RACE_RULES)))

    def test_terminal_and_unmodelled(self):
        sh = cef.open_shape(open_row("KXSOL26500-27JAN0100-T500", "greater", floor=500,
                                     rules=SOL_TERMINAL_RULES, close="2027-01-01T05:00:00Z",
                                     exp="2027-01-01T05:05:00Z"))
        self.assertEqual((sh["kind"], sh["lo"], sh["deadline_ts"]),
                         ("greater", 500.0, cef._ts_of("2027-01-01T05:00:00Z")))
        sh = cef.open_shape(market())                          # an *EVENT strike: terminal too
        self.assertEqual((sh["kind"], sh["lo"]), ("greater", 78000.0))
        for row in (open_row("KXFDVOPENSEA-27JAN01-4999999999", "greater", floor=4999999999,
                             rules="If OpenSea's fully diluted valuation is above $5B one day after launch"),
                    open_row("KXAIRDROPMEGA-26", rules="If MegaETH airdrops before Jan 1"),
                    open_row("KXBTCATH-26", rules="If Bitcoin sets a new all-time high")):
            self.assertIn("err", cef.open_shape(row), row["ticker"])

    def test_race_prob_meets_its_limits(self):
        # a far other threshold: the one-touch probability, both ways
        for sp, k, sg, t in ((50000.0, 40000.0, 0.03, 30.0), (100.0, 80.0, 0.05, 200.0)):
            self.assertAlmostEqual(cef.race_prob(sp, k, sp * 50, sg, t, True),
                                   cef.ctm.touch_prob(sp, k, sg, t, "min"), places=6)
            self.assertAlmostEqual(cef.race_prob(sp, sp / 50, sp * 1.25, sg, t, False),
                                   cef.ctm.touch_prob(sp, sp * 1.25, sg, t, "max"), places=6)
        # no deadline to speak of: the martingale's (U - S) / (U - L)
        self.assertAlmostEqual(cef.race_prob(47000.0, 45000.0, 50000.0, 0.03, 5000.0), 0.6, places=6)
        self.assertAlmostEqual(cef.race_prob(47000.0, 45000.0, 50000.0, 0.03, 5000.0, False), 0.4,
                               places=6)
        # a deadline takes from both; more time never takes away
        lo2 = cef.race_prob(47000.0, 45000.0, 50000.0, 0.03, 2.0)
        hi2 = cef.race_prob(47000.0, 45000.0, 50000.0, 0.03, 2.0, False)
        self.assertLess(lo2 + hi2, 1.0)
        self.assertAlmostEqual(lo2, 0.312, places=3)          # Monte Carlo (1-min steps): 0.31
        self.assertAlmostEqual(hi2, 0.140, places=3)          # ... 0.135-0.14
        ps = [cef.race_prob(47000.0, 45000.0, 50000.0, 0.03, t) for t in (0.1, 1.0, 10.0, 100.0)]
        self.assertEqual(ps, sorted(ps))
        # at or past a threshold: decided; nothing left: nothing reached
        self.assertEqual(cef.race_prob(44000.0, 45000.0, 50000.0, 0.03, 2.0), 1.0)
        self.assertEqual(cef.race_prob(51000.0, 45000.0, 50000.0, 0.03, 2.0), 0.0)
        self.assertEqual(cef.race_prob(51000.0, 45000.0, 50000.0, 0.03, 2.0, False), 1.0)
        self.assertEqual(cef.race_prob(47000.0, 45000.0, 50000.0, 0.03, 0.0), 0.0)
        with self.assertRaises(ValueError):
            cef.race_prob(47000.0, 50000.0, 45000.0, 0.03, 2.0)

    def test_open_price_band(self):
        sh = {"kind": "touch_max", "lo": 50000.0, "hi": None}
        p, lo, hi = cef.open_price_band(sh, 48600.0, 0.025, 2.5)
        self.assertAlmostEqual(p, cef.ctm.touch_prob(48600.0, 50000.0, 0.025, 2.5, "max"))
        self.assertLess(lo, p)
        self.assertLess(p, hi)
        sh = {"kind": "touch_min", "lo": None, "hi": 40000.0}
        p, lo, hi = cef.open_price_band(sh, 50600.0, 0.025, 203.0)
        self.assertAlmostEqual(p, cef.ctm.touch_prob(50600.0, 40000.0, 0.025, 203.0, "min"))
        self.assertTrue(lo <= p <= hi)
        sh = {"kind": "race", "lo": 25000.0, "hi": 100000.0, "yes_low": True}
        p, lo, hi = cef.open_price_band(sh, 50600.0, 0.028, 387.0)
        self.assertTrue(0.2 < lo <= p <= hi < 0.4)
        with self.assertRaises(ValueError):
            cef.open_price_band({"kind": "fdv"}, 1.0, 0.02, 1.0)


class TestOpenSigma(unittest.TestCase):
    def test_the_sigma_choice(self):
        self.assertEqual(cef.open_sigma("max", 0.027, 0.041), 0.041)
        self.assertEqual(cef.open_sigma("max", 0.045, 0.041), 0.045)
        self.assertEqual(cef.open_sigma("shrunk", 0.027, 0.041), 0.027)
        self.assertEqual(cef.open_sigma("raw", 0.027, 0.041), 0.041)
        self.assertEqual(cef.open_sigma("max", 0.027, None), 0.027)      # no raw: the shrunk
        self.assertEqual(cef.open_sigma("raw", 0.027, None), 0.027)
        self.assertIsNone(cef.open_sigma("shrunk", None, 0.041))
        self.assertIsNone(cef.open_sigma("max", None, None))


class TestOpenMarketsInTheWatch(unittest.TestCase):
    def _watch(self, opens, prices=None):
        vol = []
        prices = prices or {"BTC": [50600.0] * 4, "ETH": [3100.0] * 4}

        def get_json(path, params):
            return {"markets": [market()]} if params.get("series_ticker") == "KXBTCEVENT" else {"markets": []}

        def price(asset, prev):
            return prices[asset].pop(0)

        def closes(asset, n):
            vol.append(asset)
            return [3000 * math.exp(0.03 * math.sin(i)) for i in range(400)]
        return cef.CryptoEventWatch(get_json, lambda: ["KXBTCEVENT"], fetch_price=price,
                                    fetch_closes=closes, open_markets=opens), vol

    def test_the_watch_prices_the_open_markets(self):
        dl = T0 + 3 * 86400.0
        opens = {"KXBTCPRICE-50000-26DEC12": {"asset": "BTC", "kind": "touch_max", "lo": 50000.0,
                                              "hi": None, "deadline_ts": dl},
                 "KXETHABOVE3000BY-01JAN270000-300000-YES": {
                     "asset": "ETH", "kind": "touch_max", "lo": 3000.0, "hi": None, "deadline_ts": dl},
                 "KXFDVWET-26DEC31-70": {"asset": None, "err": "shape not modelled"},
                 "KXXYZHITBY-1": {"asset": "XYZ", "kind": "touch_max", "lo": 1.0, "deadline_ts": dl}}
        w, vol = self._watch(lambda: opens)
        snap = w.refresh(T0)
        self.assertEqual(sorted(vol), ["BTC", "ETH"])          # ETH: no *EVENT series, a sigma all the same
        e = snap["markets"]["KXBTCPRICE-50000-26DEC12"]
        self.assertEqual((e["family"], e["kind"], e["spot"], e["close_ts"]), ("open", "touch_max", 50600.0, dl))
        self.assertEqual(e["p"], 1.0)                          # spot already through: decided
        e = snap["markets"]["KXETHABOVE3000BY-01JAN270000-300000-YES"]
        self.assertEqual(e["p"], 1.0)
        self.assertAlmostEqual(e["t_days"], 3.0, places=3)
        self.assertIn("not modelled", snap["markets"]["KXFDVWET-26DEC31-70"]["err"])
        self.assertIn("no spot feed", snap["markets"]["KXXYZHITBY-1"]["err"])
        self.assertIn("p", snap["markets"]["KXBTCEVENT-09DEC261530-T7800000"])   # the ladder as before
        self.assertEqual(snap["errors"], [])

    def test_a_far_touch_prices_inside_its_band_and_a_bad_list_errs(self):
        dl = T0 + 30 * 86400.0
        w, _ = self._watch(lambda: {"KXBTCHITBY-X": {"asset": "BTC", "kind": "touch_max",
                                                     "lo": 75000.0, "hi": None, "deadline_ts": dl}})
        snap = w.refresh(T0)
        e = snap["markets"]["KXBTCHITBY-X"]
        self.assertTrue(0.0 < e["p_lo"] < e["p"] < e["p_hi"] < 1.0)
        self.assertIsNone(e["hold_until"])
        # priced on the higher of the shrunk and raw sigma (the default): never under the shrunk
        a = snap["assets"]["BTC"]
        self.assertEqual(e["sigma_kind"], "max")
        self.assertAlmostEqual(e["sigma"], max(a["sigma"], a["sigma_raw"]), places=6)
        w2, _ = self._watch(lambda: {"KXBTCHITBY-X": {"asset": "BTC", "kind": "touch_max",
                                                      "lo": 75000.0, "hi": None, "deadline_ts": dl}})
        w2.open_sigma_kind = "shrunk"
        e2 = w2.refresh(T0)["markets"]["KXBTCHITBY-X"]
        self.assertAlmostEqual(e2["sigma"], a["sigma"], places=6)

        def boom():
            raise RuntimeError("bad")
        w, _ = self._watch(boom)
        snap = w.refresh(T0)
        self.assertTrue(any(x.startswith("open markets") for x in snap["errors"]))
        self.assertIn("p", snap["markets"]["KXBTCEVENT-09DEC261530-T7800000"])


STRK_RULES = ("If the U.S. dollar spot price of STRK - Starknet is above $0.30 at least once from "
              "issuance until, but not including, 12:00 AM ET on January 1, 2027, then the market "
              "resolves to Yes.")
DOGE_DAILY = ("If there is a 60 second average of CF Benchmarks' Dogecoin Real-Time Index "
              "(DOGEUSD_RTI) before 5 PM EST is above 0.1349999 at 5 PM EST on Dec 10, 2026, then "
              "the market resolves to Yes.")
DOGE_MAX = "If the price of Dogecoin is above 0.99999999 before Jun 1, 2027, then the market resolves to Yes."
DOGE_MAX2 = ("The Contract is settled by taking an average of CF Benchmarks' Dogecoin Real-Time Index "
             "(DOGEUSD_RTI) in any sixty second period starting November 21, 2024, and ending Jun 1, 2027.")
BTC_15M = ("If the simple average of the sixty seconds of CF Benchmarks' BRTI before 4:30 PM EST on "
           "Dec 9, 2026 is at least the simple average of the sixty seconds of CF Benchmarks' BRTI "
           "before 4:15 PM EST on December 9, 2026, then the market resolves to Yes.")


class TestOpenCoins(unittest.TestCase):
    """CRYPTO OPEN FAIR for every coin the family quotes (2026-12-09): the non-fleet coins get a
    feed, and a market that is not its coin's USD price gets no fair."""

    def test_the_series_coin(self):
        for s, a in [("KXSTRKMAXY", "STRK"), ("KXSTRKMINY", "STRK"), ("KXSHIBA", "SHIB"),
                     ("KXSHIBAD", "SHIB"), ("KXNEARMINY", "NEAR"), ("KXNEAR15M", "NEAR"),
                     ("KXBTCHITBY", "BTC"), ("KXETHABOVE2500BY", "ETH"), ("KXSOLE", "SOL"),
                     ("KXRIPPLE", "XRP"), ("KXBCHMAXY", "BCH"), ("KXDOGEMAX1", "DOGE"),
                     ("KXTOKENLAUNCH", None), ("KXFDVOPENSEA", None), ("KXCRYPTOLEAD15M", None)]:
            self.assertEqual(cef.open_asset(s), a, s)
        for a in cef.OPEN_PAIRS:
            self.assertNotIn(a, cef.ASSET_PAIRS)                 # the *EVENT ladders keep the fleet's
            self.assertIn(a, cef.FEED_PAIRS)
            self.assertIn(a, cef.COIN_WORDS)

    def test_a_market_on_something_else_gets_no_fair(self):
        for rules in ("If Bitcoin's mining difficulty, expressed in trillions, is strictly above 27",
                      "If Bitcoin halves before May 1, 2028, then the market resolves to Yes.",
                      "If any wallet labeled as belonging to Satoshi Nakamoto shows an Outflow",
                      "If Ripple has the highest return out of BTC (Bitcoin), ETH (Ethereum)",
                      "If CME Group launches a token after Issuance and before Jan 1, 2027"):
            sh = cef.open_shape(open_row("KXBTCX-1", "greater", floor=27, rules=rules, early=PRICE_EARLY), "BTC")
            self.assertIn("not a coin price market", sh["err"], rules)
        # rules that never name the series' coin
        sh = cef.open_shape(open_row("KXNEARMAXY-1", "greater", floor=0.3, rules=STRK_RULES,
                                     early="closes early"), "NEAR")
        self.assertEqual(sh["err"], "rules do not name NEAR")
        sh = cef.open_shape(open_row("KXSTRKMAXY-31DEC26-T0P30", "greater", floor=0.3, rules=STRK_RULES,
                                     early="closes early"), "STRK")
        self.assertEqual((sh["kind"], sh["lo"]), ("touch_max", 0.3))

    def test_custom_strikes_15m_and_an_unflagged_touch(self):
        row = open_row("KXDOGE-26DEC1017-T0.1349999", "custom", rules=DOGE_DAILY,
                       close="2026-12-10T22:00:00Z", exp="2026-12-10T22:05:00Z")
        row["custom_strike"] = {"cap_strike": "", "floor_strike": "0.1349999", "round_digits": "7"}
        sh = cef.open_shape(row, "DOGE")
        self.assertEqual((sh["kind"], sh["lo"], sh["hi"]), ("greater", 0.1349999, None))
        self.assertEqual(sh["deadline_ts"], cef._ts_of("2026-12-10T22:00:00Z"))
        row["custom_strike"] = {"cap_strike": "0.15", "floor_strike": "0.14"}
        row["rules_primary"] = DOGE_DAILY.replace("is above 0.1349999", "is between 0.14 and 0.15")
        self.assertEqual(cef.open_shape(row, "DOGE")["kind"], "between")
        row["custom_strike"] = {"cap_strike": "", "floor_strike": "0.14"}
        row["rules_primary"] = DOGE_DAILY.replace("above", "below")   # a floor the rules call "below"
        self.assertIn("err", cef.open_shape(row, "DOGE"))
        row["custom_strike"] = {"cap_strike": "", "floor_strike": ""}
        self.assertIn("err", cef.open_shape(row, "DOGE"))
        sh = cef.open_shape(open_row("KXBTC15M-26DEC091630-30", "greater_or_equal", floor=50139.97,
                                     rules=BTC_15M, close="2026-12-09T21:30:00Z"), "BTC")
        self.assertEqual((sh["kind"], sh["lo"]), ("greater", 50139.97))
        self.assertIn("err", cef.open_shape(open_row("KXBTC15M-X", "greater_or_equal", rules=BTC_15M), "BTC"))
        # KXDOGEMAX1: a touch with no early-close flag -- read from "in any sixty second period"
        sh = cef.open_shape(open_row("KXDOGEMAX1-27-JUN01-0.99999999", "greater", floor=1, rules=DOGE_MAX,
                                     rules2=DOGE_MAX2, close="2027-06-01T14:00:00Z",
                                     exp="2027-07-01T14:00:00Z"), "DOGE")
        self.assertEqual((sh["kind"], sh["lo"], sh["deadline_ts"]),
                         ("touch_max", 1.0, cef._ts_of("2027-06-01T14:00:00Z")))

    def test_a_new_coin_reads_its_feed_and_prices(self):
        dl = T0 + 22 * 86400.0
        prices = {"STRK": [0.0435] * 4}
        vol = []

        def price(asset, prev):
            return prices[asset].pop(0)

        def closes(asset, n):
            vol.append(asset)
            return [0.05 * math.exp(0.08 * math.sin(i)) for i in range(400)]
        opens = {"KXSTRKMAXY-31DEC26-T0P30": {"asset": "STRK", "kind": "touch_max", "lo": 0.30,
                                              "hi": None, "deadline_ts": dl},
                 "KXSTRKMINY-31DEC26-T0P04": {"asset": "STRK", "kind": "touch_min", "lo": None,
                                              "hi": 0.04, "deadline_ts": dl}}
        w = cef.CryptoEventWatch(None, lambda: [], fetch_price=price, fetch_closes=closes,
                                 open_markets=lambda: opens)
        snap = w.refresh(T0)
        self.assertEqual(vol, ["STRK"])
        hi_, lo_ = snap["markets"]["KXSTRKMAXY-31DEC26-T0P30"], snap["markets"]["KXSTRKMINY-31DEC26-T0P04"]
        self.assertEqual((hi_["asset"], hi_["spot"]), ("STRK", 0.0435))
        self.assertTrue(0.0 <= hi_["p"] < 0.05)                 # 7x the spot in 22 days: a tail
        self.assertTrue(0.5 < lo_["p"] < 1.0)                   # 8% under the spot: likely
        self.assertEqual(snap["errors"], [])


if __name__ == "__main__":
    unittest.main()
