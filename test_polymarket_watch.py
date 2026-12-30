"""Unit tests for polymarket_watch.py -- run: python -m unittest test_polymarket_watch"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import tempfile
import time
import unittest
from unittest import mock

import polymarket_imm as pm
import polymarket_watch as pw
import test_polymarket_live as live
from polymarket_us_client import PolymarketUSError

DEM = live.DEM


class TestWatch(live.LiveCase):
    """The watch over a bot's own files, with the exchange it traded on."""

    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(pw, "log"), mock.patch.object(pw.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)
        self.b = self.bot([DEM], group_caps={"party": 200.0})
        self.b.cycle()
        self.b.write_status()
        self.state = {}

    def look(self, later=0.0, **changes):
        path = os.path.join(self.b.dir, "status.json")
        if changes:
            with open(path, encoding="utf-8") as f:
                st = {**json.load(f), **changes}
            with open(path, "w", encoding="utf-8") as f:
                json.dump(st, f)
        new, self.state = pw.check(self.b.cfg, time.time() + later, self.state, self.x)
        return [k for k, _ in new]

    def test_all_well(self):
        self.assertEqual((self.look(), self.look()), ([], []))
        self.assertEqual((self.state["exchange"][0], round(self.state["exchange"][1], 2)), (2, 29.0))

    def test_a_stopped_bot_is_told_once_and_again_after_it_came_back(self):
        self.assertEqual((self.look(later=900), self.look(later=1200)), (["down"], []))
        self.assertEqual((self.look(), self.look(later=900)), ([], ["down"]))

    def test_a_bot_whose_passes_all_fail(self):
        now = time.time()
        self.assertEqual(self.look(last_pass=now - 300), [])
        self.assertEqual(self.look(last_pass=now - 900), ["down"])
        self.assertEqual(self.look(last_pass=now - 900, closed=True), [])          # Thursday morning
        self.assertEqual(self.look(last_pass=now - 4 * 3600, closed=True), ["down"])

    def test_the_bot_says_when_a_pass_last_finished(self):
        with mock.patch.object(self.b, "cycle", side_effect=PolymarketUSError(500, "no", "GET", "/")):
            self.b.run(once=True)
        self.assertEqual(self.b.pass_ts, None)
        self.b.run(once=True)
        self.assertAlmostEqual(self.b.pass_ts, time.time(), delta=5)

    def test_a_pc_that_just_woke_up(self):
        with mock.patch.object(pw, "CONFIRM_S", -900.0):              # the bot wrote in between
            self.assertEqual(self.look(later=900), [])

    def test_loss_stop_with_orders_left(self):
        until = time.time() + 3600
        self.assertEqual(self.look(halted_until=until, day_pnl=-51.0), ["loss"])
        self.assertEqual(self.look(), ["orders"])                     # still there on the second look
        self.assertEqual(self.look(), [])

    def test_family_and_refusals_and_gaps(self):
        self.assertEqual(self.look(holds=[{"key": "family:ski", "why": "the family lost its limit today",
                                           "until": time.time() + 60}], trouble={"placing stopped": 1}),
                         ["family:ski", "placing stopped 1"])
        self.assertEqual(self.look(), [])
        self.assertEqual(self.look(trouble={"placing stopped": 2, "position gaps": 1}),
                         ["placing stopped 2", "position gaps 1"])

    def test_the_bots_own_words(self):
        """The hold the watch looks for is the one the bot writes."""
        self.b.risk.on_family_loss("ski", time.time())
        self.b.write_status()
        self.assertEqual(self.look(), ["family:ski"])

    def test_a_live_feed_down_for_long(self):
        now = time.time()
        feed = lambda s: {"markets": {"down_since": now - s, "drops": 3}, "fills": {"down_since": None, "drops": 0}}
        self.assertEqual(self.look(stream=feed(1200)), [])
        self.assertEqual(self.look(stream=feed(2400), closed=True), [])            # Thursday morning
        self.assertEqual((self.look(closed=False), self.look()), (["stream markets"], []))
        self.assertEqual(self.look(stream=None), [])
        self.assertEqual(self.look(stream={"kalshi": {"down_since": now - 2400, "drops": 0}}), ["stream kalshi"])

    def test_a_limit_of_its_own(self):
        caps = lambda own: {"budget": 1000.0, "group_caps": {"party": 200.0, "party:2028": own}}     # noqa: E731
        self.assertEqual(self.look(use={"party:2028": 210.0}, limits=caps(300.0)), [])
        self.assertEqual((self.look(), self.look(limits=caps(150.0)), self.look()), ([], [], ["over party:2028"]))

    def test_limits(self):
        self.assertEqual(self.look(use={"party:2028": 210.0, "budget": 900.0}), [])
        self.assertEqual(self.look(), ["over party:2028"])
        self.assertEqual(self.look(use={}, limits={"budget": 20.0}), [])
        self.assertEqual(self.look(), ["over exchange"])

    def test_closing_an_order_costs_nothing(self):
        row = self.x.row(DEM, "ask", 0.42, 50)
        n, usd = pw.exchange_use([row], {row["id"]}, {DEM: {"pos": 50.0, "mark": 0.41}})
        self.assertEqual((n, round(usd, 2)), (1, 20.5))

    def test_unreadable_account(self):
        def down(code):
            def f(slugs=None):
                raise PolymarketUSError(code, "", "GET", "/")
            return f
        with mock.patch.object(self.x, "open_orders", down(500)):
            self.assertEqual((self.look(), self.look()), ([], ["account"]))
        with mock.patch.object(self.x, "open_orders", down(503)):     # Thursday 6-8am ET
            self.assertEqual((self.look(), self.look()), ([], []))


class TestMain(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        cfg = pm.Config(status_root=self.root, name="fair-test")
        for p in (mock.patch.object(pw, "log"), mock.patch.object(pm.Config, "fair_test", lambda: cfg)):
            p.start()
            self.addCleanup(p.stop)
        os.makedirs(os.path.join(self.root, "fair-test", "live"))

    def run_it(self, live_on, sent=True, args=()):
        with open(os.path.join(self.root, "fair-test", "test.json"), "w", encoding="utf-8") as f:
            json.dump({"live": live_on}, f)

        def check(cfg, now, st):
            new = [] if "down" in st.get("told", []) else [("down", "The bot has stopped: x.")]
            return new, {"told": ["down"], "exchange": None}
        with mock.patch.object(pw, "check", check), mock.patch.object(pw, "email", return_value=sent) as mail:
            pw.main(list(args))
        return mail.call_count

    def test_off_dry_retry_once(self):
        self.assertEqual(self.run_it(False), 0)
        self.assertEqual(self.run_it(True, args=["--dry"]), 0)
        self.assertEqual(self.run_it(True, sent=False), 1)       # did not go out: again
        self.assertEqual(self.run_it(True), 1)
        self.assertEqual(self.run_it(True), 0)

    def test_subject(self):
        with mock.patch.object(pw.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            self.assertTrue(pw.email([("down", "The bot has stopped: it last looked at 5.")]))
        self.assertEqual(run.call_args[0][0][2], "Polymarket bot: The bot has stopped")


if __name__ == "__main__":
    unittest.main()
