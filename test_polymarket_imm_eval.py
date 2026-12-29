"""Tests for polymarket_imm_eval.py's fair-test pass check. No network."""
from __future__ import annotations

import imm_test_sandbox  # never the live run-logs, however the tests run (test_imm_test_sandbox, red since a8959f4)
imm_test_sandbox.install()
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import polymarket_imm as pm
import polymarket_imm_eval as ev

BAR = {"days": 3, "min_rewards": 10.0, "min_fills": 20}


def day(n, rewards=12.0, pnl=-2.0, fills=10, up=0.95, halted=False):
    return {"day": f"2027-01-{n:02d}", "est_rewards": rewards, "trading_pnl": pnl, "fills": fills,
            "up_share": up, "halted": halted, "rewards_by_family": {"ski": rewards}}


class TestVerdict(unittest.TestCase):
    def verdict(self, days, **bar):
        return ev.fair_verdict(days, {**BAR, **bar})[0]

    def test_pass(self):
        self.assertEqual(self.verdict([day(1), day(2), day(3)]), "PASS")

    def test_running_until_there_are_enough_full_days_and_fills(self):
        self.assertEqual(self.verdict([]), "RUNNING")
        self.assertEqual(self.verdict([day(1), day(2)]), "RUNNING")
        self.assertEqual(self.verdict([day(1), day(2), day(3, up=0.5)]), "RUNNING")
        self.assertEqual(self.verdict([day(n, fills=2) for n in (1, 2, 3)]), "RUNNING")

    def test_low_rewards_fail(self):
        self.assertEqual(self.verdict([day(n, rewards=9.0) for n in (1, 2, 3)]), "FAIL")

    def test_trading_loss_past_half_of_rewards_fails(self):
        self.assertEqual(self.verdict([day(n, pnl=-6.0) for n in (1, 2, 3)]), "PASS")
        self.assertEqual(self.verdict([day(n, pnl=-6.1) for n in (1, 2, 3)]), "FAIL")

    def test_a_short_days_loss_still_counts(self):
        good = [day(1), day(2), day(3)]
        self.assertEqual(self.verdict(good + [day(4, rewards=1.0, pnl=-30.0, up=0.3)]), "FAIL")

    def test_one_loss_stop_fails_at_once(self):
        verdict, lines = ev.fair_verdict([day(1, halted=True, up=0.4)], BAR)
        self.assertEqual(verdict, "FAIL")
        self.assertIn("MISS   loss stop hit on 2027-01-01", lines)

    def test_before_the_first_full_day_rewards_are_not_a_miss(self):
        for days in ([], [day(1, rewards=0.5, pnl=0.0, up=0.1)]):
            verdict, lines = ev.fair_verdict(days, BAR)
            self.assertEqual(verdict, "RUNNING")
            self.assertFalse([x for x in lines if x.startswith("MISS")])

    def test_live_waits_for_the_pay_and_holds_it_against_the_model(self):
        days = [day(1), day(2), day(3)]
        verdict, lines = ev.fair_verdict(days, BAR, {})
        self.assertEqual(verdict, "RUNNING")
        self.assertIn("short  days Polymarket has paid 0 of 3", lines)
        paid = {f"2027-01-{n:02d}": 6.0 for n in (1, 2, 3)}
        self.assertEqual(ev.fair_verdict(days, BAR, paid)[0], "PASS")
        verdict, lines = ev.fair_verdict(days, BAR, {**paid, "2027-01-03": 5.0})
        self.assertEqual(verdict, "FAIL")
        self.assertIn("MISS   paid $17.00 where the model said $36.00: 47%, bar 50%", lines)
        # the loss is held against what was paid
        self.assertEqual(ev.fair_verdict([day(n, pnl=-3.5) for n in (1, 2, 3)], BAR, paid)[0], "FAIL")

    def test_a_day_with_no_equity_reading(self):
        self.assertEqual(self.verdict([day(1), day(2), day(3, pnl=None)]), "PASS")


class TestReport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = pm.Config(status_root=tmp.name, name="fair-test")
        self.run_dir = os.path.join(tmp.name, "fair-test", "paper")
        os.makedirs(self.run_dir)
        self.now = datetime(2027, 1, 4, 15, 0, tzinfo=timezone.utc)

    def write(self, days, test=None, status_age_min=1):
        for d in days:
            with open(os.path.join(self.run_dir, f"daily_{d['day']}.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": d["day"] + "T05:00:00+00:00", **d}) + "\n")
        if test is not None:
            ev_path = os.path.join(self.cfg.status_root, "fair-test", "test.json")
            with open(ev_path, "w", encoding="utf-8") as f:
                json.dump(test, f)
        if status_age_min is not None:
            with open(os.path.join(self.run_dir, "status.json"), "w", encoding="utf-8") as f:
                json.dump({"updated_at": (self.now - timedelta(minutes=status_age_min)).isoformat(),
                           "today": day(4), "markets": [{}, {}], "fairs": {"with_fair": {"ski": 5}}}, f)

    def report(self):
        return ev.fair_test_report(self.cfg, now=self.now)

    def test_reads_the_days_and_the_bar(self):
        self.write([day(1), day(2), day(3)], {"pass": BAR})
        text = self.report()
        self.assertIn("paper: PASS", text)
        self.assertIn("2027-01-02", text)
        self.assertIn("ski 12.00", text)
        self.assertIn("2 markets", text)
        self.assertNotIn("NOT RUNNING", text)

    def test_scored_from_restarts_the_count(self):
        self.write([day(1, halted=True), day(2), day(3)], {"pass": BAR, "scored_from": "2027-01-02"})
        text = self.report()
        self.assertIn("paper: RUNNING", text)
        self.assertNotIn("2027-01-01", text)

    def test_a_dead_bot_is_named(self):
        self.write([day(1)], {"pass": BAR}, status_age_min=90)
        self.assertIn("NOT RUNNING: the last status is 90 minutes old", self.report())

    def test_nothing_yet(self):
        self.write([], None, status_age_min=None)
        text = self.report()
        self.assertIn("paper: RUNNING", text)
        self.assertIn("no pass bar in test.json", text)
        self.assertIn("the bot has not run", text)


class TestYesValue(unittest.TestCase):
    def test_settled_then_mid(self):
        client = mock.Mock()
        client.market.return_value = {"status": "MARKET_STATUS_RESOLVED", "marketSides": [
            {"long": True, "price": "1"}, {"long": False, "price": "0"}]}
        self.assertEqual(ev.yes_value(client, "x"), (1.0, "settled"))
        client.market.return_value = {"status": "MARKET_STATUS_OPEN", "marketSides": []}
        client.book.return_value = {"bids": [{"px": {"value": "0.40"}, "qty": "50"}],
                                    "offers": [{"px": {"value": "0.42"}, "qty": "50"}]}
        value, how = ev.yes_value(client, "x")
        self.assertEqual(how, "mid")
        self.assertAlmostEqual(value, 0.41)


if __name__ == "__main__":
    unittest.main()
