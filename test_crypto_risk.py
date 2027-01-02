"""Tests for crypto_risk, the crypto fleet's shared risk gate (Jack
2026-11-30: "$300 per coin, $800 on 10%, $2000 on 20%", raised to "$500 per
coin, $1.2k for all coins" the same day, each coin scaled by
its 90-day beta to BTC). Every file this writes is in a temp dir."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import math
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import crypto_risk as cr

NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)


def _m(ticker, **kw):
    m = {"ticker": ticker, "status": "active", "expected_expiration_time": "2026-12-31T04:59:59Z",
         "close_time": "2026-12-31T04:59:59Z", "open_time": "2026-11-30T05:00:00Z"}
    m.update(kw)
    return m


MIN50 = _m("KXBTCMINMON-BTC-26DEC31-5000000", strike_type="less", cap_strike=50000)
MAX70 = _m("KXBTCMAXMON-BTC-26DEC31-7000000", strike_type="greater", floor_strike=70000)


def _fn(market=MIN50, kind="touch_min", spot=60000.0, sigma=0.03, extreme=None):
    fn, why = cr.leg_fn(market, kind, spot, sigma, NOW, extreme)
    assert why is None, why
    return fn


class ScenarioTests(unittest.TestCase):
    def test_the_limits_and_moves_are_jacks(self):
        self.assertEqual({s: (sc, m, lim) for s, (sc, m, lim) in cr.SCENARIOS.items()},
                         {"coin-10": ("coin", -0.10, 500.0), "coin+10": ("coin", 0.10, 500.0),
                          "all-10": ("all", -0.10, 1200.0), "all+10": ("all", 0.10, 1200.0),
                          "all-20": ("all", -0.20, 2000.0), "all+20": ("all", 0.20, 2000.0)})
        self.assertEqual(cr.coin_move("coin-10", 2.0), -0.10)       # a coin's own move: no beta
        self.assertAlmostEqual(cr.coin_move("all-20", 1.5), -0.30)  # all coins: BTC's move x beta
        self.assertEqual(cr.coin_move("all-20", 9.0), -0.95)        # never below -95%

    def test_a_how_low_short_loses_in_a_crash_and_is_long_the_coin(self):
        fn = _fn()
        pc = cr.per_contract(fn, 60000.0, 1.0)
        self.assertGreater(pc["coin-10"], 0)        # YES on "how low" gains when BTC falls
        self.assertEqual(cr.direction(fn, 60000.0), -1)
        ex = cr.exposure([(fn, -100.0)], 60000.0, 1.0)
        self.assertLess(ex["pnl"]["coin-10"], 0)    # so a short loses...
        self.assertGreater(ex["delta_1pct"], 0)     # ...and is long BTC
        self.assertAlmostEqual(ex["pnl"]["coin-10"], -100.0 * pc["coin-10"])
        self.assertEqual(cr.direction(_fn(MAX70, "touch_max"), 60000.0), 1)

    def test_legs_that_do_not_move_with_spot(self):
        self.assertEqual(cr.leg_fn(dict(MIN50, status="finalized", result="yes"), "touch_min",
                                   60000.0, 0.03, NOW)[1], "settled")
        self.assertEqual(cr.leg_fn(MIN50, "touch_min", 60000.0, 0.03, NOW, extreme=49900.0)[1],
                         "touched")                                  # the month's low crossed 50k
        self.assertEqual(cr.leg_fn(dict(MIN50, expected_expiration_time="2026-11-30T00:00:00Z",
                                        close_time="2026-11-30T00:00:00Z"), "touch_min",
                                   60000.0, 0.03, NOW)[1], "expired")
        self.assertEqual(cr.leg_fn(dict(MAX70, strike_type="between"), "touch_max",
                                   60000.0, 0.03, NOW)[1], "unpriced shape")
        self.assertEqual(cr.leg_fn(MIN50, "touch_min", 60000.0, 0.0, NOW)[1], "no sigma")
        # a scenario move that crosses a strike counts as touched
        fn = _fn(_m("KXBTCMINMON-BTC-26DEC31-5600000", strike_type="less", cap_strike=56000))
        self.assertEqual(fn(60000.0 * 0.9), 1.0)

    def test_above_strikes_and_annual_buckets(self):
        wk = _m("KXBTCD-26DEC0417-T62000", strike_type="greater", floor_strike=62000,
                close_time="2026-12-04T22:00:00Z")
        bk = _m("KXBTCY-27JAN0100-B52500", strike_type="between", floor_strike=50000, cap_strike=55000,
                close_time="2027-01-01T05:00:00Z")
        self.assertEqual(cr.direction(_fn(wk, "updown"), 60000.0), 1)
        self.assertEqual(cr.direction(_fn(bk, "terminal"), 60000.0), -1)   # a bucket below spot

    def test_beta_from_the_daily_candles(self):
        t0 = 1_780_000_000
        btc, coin = [], []
        b = c = 100.0
        for i in range(100):
            r = 0.02 * math.sin(i * 1.7)
            b *= math.exp(r)
            c *= math.exp(2.0 * r)
            btc.append((t0 + i * 86400, b, b, b))
            coin.append((t0 + i * 86400, c, c, c))
        self.assertAlmostEqual(cr.beta_from_candles(coin, btc), 2.0, places=6)
        self.assertIsNone(cr.beta_from_candles(coin[:20], btc[:20]))       # too few days
        self.assertEqual(cr.coin_beta("BTC"), 1.0)


class FleetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dirs = [os.path.join(tmp.name, d) for d in ("monthly", "updown", "annual")]
        for d in self.dirs:
            os.makedirs(d)

    def _write(self, d, name, asset, pnl, at=NOW, risk=True):
        block = {"asset": asset, "at": at.isoformat(), "pnl": pnl} if risk else None
        path = os.path.join(d, f"status_{name}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"market": name, "risk": block}, f)
        return path

    @staticmethod
    def _pnl(**kw):
        p = {s: 0.0 for s in cr.SCENARIOS}
        p.update({k.replace("m", "-").replace("p", "+"): v for k, v in kw.items()})
        return p

    def test_the_view_sums_coins_and_the_fleet_and_counts_stale_bots_at_their_last_numbers(self):
        m, u, a = self.dirs
        own = self._write(m, "BTC-MIN", "BTC", self._pnl(coinm10=-100.0, allm10=-120.0))
        self._write(m, "BTC-MAX", "BTC", self._pnl(coinm10=-50.0, allm10=-50.0))
        self._write(a, "BTC", "BTC", self._pnl(coinm10=-200.0, allm10=-200.0),
                    at=NOW - timedelta(hours=2))                              # stale
        self._write(a, "ETH", "ETH", self._pnl(coinm10=20.0, allm10=-80.0))
        self._write(u, "SOL", "SOL", None, risk=False)                       # old code: no block
        fresh = {"asset": "BTC", "at": NOW.isoformat(), "pnl": self._pnl(coinm10=-130.0, allm10=-150.0)}
        v = cr.fleet_view(self.dirs, NOW, replace=(own, fresh))
        self.assertEqual(v["coin"]["BTC"]["coin-10"], -130.0 - 50.0 - 200.0)  # this cycle's own numbers
        self.assertEqual(v["all"]["all-10"], -150.0 - 50.0 - 200.0 - 80.0)
        self.assertEqual(v["live"], {"BTC": 2, "ETH": 1})
        self.assertEqual([s for s, _age in v["stale"]], ["status_BTC.json"])
        self.assertEqual(v["missing"], ["status_SOL.json"])
        u_ = cr.usage(v)
        self.assertEqual((u_[0]["scen"], u_[0]["asset"], u_[0]["loss"]), ("coin-10", "BTC", 380.0))
        # a file caught mid-write keeps the bot's last good numbers
        eth = os.path.join(a, "status_ETH.json")
        with open(eth, "w", encoding="utf-8") as f:
            f.write('{"market": "ETH", "ri')
        v2 = cr.fleet_view(self.dirs, NOW, replace=(own, fresh))
        self.assertEqual(v2["unreadable"], ["status_ETH.json"])
        self.assertEqual(v2["all"]["all-10"], v["all"]["all-10"])

    def test_the_gate_gives_each_bot_the_whole_room_and_cuts_only_what_adds_loss(self):
        view = {"coin": {"BTC": self._pnl(coinm10=-440.0)}, "all": self._pnl(allm10=-1100.0),
                "live": {"BTC": 4}, "live_total": 20, "stale": [], "missing": []}
        g = cr.Gate("BTC", view, 1.0, gate_mode="on")
        # no split across the 4 BTC bots or the 20 live ones (Jack 2026-11-30:
        # "Yes, match backtest")
        self.assertAlmostEqual(g.rem["coin-10"], 500.0 - 440.0)
        self.assertAlmostEqual(g.rem["all-10"], 1200.0 - 1100.0)
        fn = _fn()
        pc = cr.per_contract(fn, 60000.0, 1.0)
        # selling YES on "how low" loses in a crash: cut to the room left
        r, why = g.room(fn, 60000.0, 0.0, "sell")
        want = min(g.rem[s] / pc[s] for s in cr.SCENARIOS if pc[s] > 1e-9)
        self.assertAlmostEqual(r, want)
        self.assertIn(why, ("coin-10", "all-10", "all-20"))
        # buying YES hedges the crash but loses if BTC rises: only the up
        # moves bound it, and they have the most room left
        r_buy, why_buy = g.room(fn, 60000.0, 0.0, "buy")
        self.assertIn(why_buy, ("coin+10", "all+10", "all+20"))
        self.assertGreater(r_buy, r)
        # a short of 500 may always buy back; a long of 40 may always sell
        self.assertEqual(g.room(fn, 60000.0, 40.0, "sell")[0], max(want, 40.0))
        b, s, notes = g.apply(fn, 60000.0, 0.0, 300.0, 300.0, "T")
        self.assertEqual((round(b, 6), round(s, 6)), (round(min(300.0, r_buy), 6), round(want, 6)))
        self.assertEqual([n.split(" room")[0] for n in notes],
                         (["risk gate buy"] if r_buy < 300.0 else []) + ["risk gate sell"])
        self.assertEqual(g.apply(fn, 60000.0, 0.0, 10.0, 10.0, "T")[:2], (10.0, 10.0))  # under the room
        g.commit(fn, 60000.0, "sell", want)               # spends the room
        self.assertLess(g.room(fn, 60000.0, 0.0, "sell")[0], 1e-6)

    def test_dry_and_off_leave_the_rooms(self):
        view = {"coin": {"BTC": self._pnl(coinm10=-600.0)}, "all": self._pnl(), "live": {"BTC": 1},
                "live_total": 1, "stale": [], "missing": []}
        fn = _fn()
        b, s, notes = cr.Gate("BTC", view, 1.0, gate_mode="dry").apply(fn, 60000.0, 0.0, 50.0, 50.0, "T")
        self.assertEqual((b, s), (50.0, 50.0))
        self.assertIn("risk gate (dry) sell room 50 -> 0 (coin-10)", notes[0])
        self.assertEqual(cr.Gate("BTC", view, 1.0, gate_mode="off").apply(fn, 60000.0, 0.0, 50.0, 50.0),
                         (50.0, 50.0, []))
        line = cr.Gate("BTC", view, 1.0, gate_mode="dry").summary(view)
        self.assertIn("BTC coin-10 loses $600 of $500", line)

    def test_limit_mult_scales_this_gate_only(self):
        # Jack 2026-12-01 "raise these commensurately by 2.5x": a monthly touch
        # bot in a reward program gates against 2.5x the limits
        view = {"coin": {"BTC": self._pnl(coinm10=-600.0)}, "all": self._pnl(), "live": {"BTC": 1},
                "live_total": 1, "stale": [], "missing": []}
        one = cr.Gate("BTC", view, 1.0, gate_mode="on")
        k = cr.Gate("BTC", view, 1.0, gate_mode="on", limit_mult=2.5)
        self.assertAlmostEqual(one.rem["coin-10"], 500.0 - 600.0)
        self.assertAlmostEqual(k.rem["coin-10"], 1250.0 - 600.0)
        self.assertAlmostEqual(k.rem["all-20"], 2.5 * cr.LIMIT_ALL_20)
        fn = _fn()
        self.assertEqual(one.room(fn, 60000.0, 0.0, "sell")[0], 0.0)    # 1x: over the coin limit
        self.assertGreater(k.room(fn, 60000.0, 0.0, "sell")[0], 0.0)    # 2.5x: $650 left
        self.assertIsNone(k.summary(view))                              # 600 of 1,250 < 80%
        self.assertIn("BTC coin-10 loses $600 of $500", one.summary(view))
        view["coin"]["BTC"] = self._pnl(coinm10=-1100.0)
        self.assertIn("limits x2.5): BTC coin-10 loses $1,100 of $1,250",
                      cr.Gate("BTC", view, 1.0, gate_mode="on", limit_mult=2.5).summary(view))

    def test_the_reward_time_coin_limit_moves_the_coin_scenarios_only(self):
        # Jack 2027-01-02, of the $500 a coin: "Increases it to 1000", "Only when there are rewards"
        view = {"coin": {"BTC": self._pnl(coinm10=-600.0)}, "all": self._pnl(), "live": {"BTC": 1},
                "live_total": 1, "stale": [], "missing": []}
        g = cr.Gate("BTC", view, 1.0, gate_mode="on", coin_limit=1000.0)
        self.assertEqual((g.rem["coin-10"], g.rem["coin+10"]), (400.0, 1000.0))
        self.assertEqual((g.rem["all-10"], g.rem["all-20"]), (cr.LIMIT_ALL_10, cr.LIMIT_ALL_20))
        self.assertGreater(g.room(_fn(), 60000.0, 0.0, "sell")[0], 0.0)
        self.assertIsNone(g.summary(view))                              # 600 of 1,000 < 80%
        view["coin"]["BTC"] = self._pnl(coinm10=-1000.0)
        g = cr.Gate("BTC", view, 1.0, gate_mode="on", coin_limit=1000.0)
        self.assertEqual(g.room(_fn(), 60000.0, 0.0, "sell")[0], 0.0)   # at it: only reduces
        self.assertIn("BTC coin-10 loses $1,000 of $1,000", g.summary(view))
        # it never lowers a limit: not the normal one, not the x2.5 ladder's 1,250
        for kw, want in ((dict(coin_limit=100.0), 500.0), (dict(coin_limit=1000.0, limit_mult=2.5), 1250.0)):
            self.assertEqual(cr.Gate("BTC", view, 1.0, gate_mode="on", **kw).limits["coin-10"], want)

    def test_a_bot_publishes_the_reward_time_limit_it_is_on(self):
        ex = cr.exposure([(_fn(), -10.0)], 60000.0, 1.0)
        on = cr.publish_block("BTC", "annual", 60000.0, 1.0, ex, 1, [], NOW, 1000.0)
        off = cr.publish_block("BTC", "annual", 60000.0, 1.0, ex, 1, [], NOW)
        self.assertEqual(on["coin_limit"], 1000.0)
        self.assertNotIn("coin_limit", off)
        self.assertEqual([cr.coin_limit_of(b, NOW) for b in (on, off, None, {})], [1000.0, 500.0, 500.0, 500.0])
        from datetime import timedelta
        late = NOW + timedelta(seconds=cr.STALE_SECS + 1)
        self.assertEqual(cr.coin_limit_of(on, late), 500.0)             # a dead bot's word lapses

    def test_the_publish_block_and_mode(self):
        fn = _fn()
        ex = cr.exposure([(fn, -10.0)], 60000.0, 1.3)
        blk = cr.publish_block("BTC", "monthly", 60000.0, 1.3, ex, 1, ["unpriced shape"], NOW)
        self.assertEqual((blk["asset"], blk["fleet"], blk["legs"], blk["at"]),
                         ("BTC", "monthly", 1, "2026-12-01T12:00:00+00:00"))
        self.assertEqual(set(blk["pnl"]), set(cr.SCENARIOS))
        old = os.environ.get("CRYPTO_RISK_GATE")
        try:
            os.environ["CRYPTO_RISK_GATE"] = "ON"
            self.assertEqual(cr.mode(), "on")
            os.environ["CRYPTO_RISK_GATE"] = "nonsense"
            self.assertEqual(cr.mode(), "dry")
        finally:
            if old is None:
                os.environ.pop("CRYPTO_RISK_GATE", None)
            else:
                os.environ["CRYPTO_RISK_GATE"] = old


if __name__ == "__main__":
    unittest.main()
