#!/usr/bin/env python3
"""Unit tests for crypto_weekly_size_test.py (no network, no real orders).

Run:  python -m unittest test_crypto_weekly_size_test -v"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import json
import os
import re
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import crypto_weekly_size_test as st

UTC = timezone.utc
MID_WEEK = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)
AFTER = datetime(2027, 2, 27, 15, 0, tzinfo=UTC)


def market(ticker, bid="0.4000", ask="0.5000", last="0.4400", result=""):
    return {"ticker": ticker, "yes_bid_dollars": bid, "yes_ask_dollars": ask,
            "last_price_dollars": last, "result": result,
            "settlement_value_dollars": {"yes": "1.0000", "no": "0.0000"}.get(result)}


def fill(side, n, px, fee="0.000000"):
    return {"book_side": side, "count_fp": f"{n:.2f}", "yes_price_dollars": f"{px:.4f}", "fee_cost": fee}


class FakeClient:
    """Two strikes an event; `fills` by ticker, `settled` = every event is over."""

    def __init__(self, fills=None, settled=False):
        self.fills, self.settled, self.calls = fills or {}, settled, []

    def get(self, path):
        self.calls.append(path)
        path, _, query = path.partition("?")
        q = dict(p.split("=") for p in query.split("&"))
        if path == "/portfolio/fills":
            return {"fills": self.fills.get(q["ticker"], [])}
        event = q["event_ticker"]
        if path == "/markets":
            return {"markets": [market(f"{event}-T{k}", result="no" if self.settled else "")
                                for k in (1, 2)]}
        rows = [{"ticker": t} for t in self.fills if t.startswith(event + "-")]
        held = path == "/portfolio/positions"
        key = "market_positions" if held else "settlements"
        return {key: rows if held != self.settled else []}


class TestDraw(unittest.TestCase):
    def test_the_table_is_the_seeded_draw_and_balanced(self):
        self.assertEqual(st.DRAW, st.draw(st.SEED))
        self.assertEqual([d.isoweekday() for d in st.DRAW], [5] * 8)
        self.assertEqual((min(st.DRAW), max(st.DRAW)), (date(2027, 1, 8), date(2027, 2, 26)))
        for c in st.COINS:
            self.assertEqual(sum(c in p for p in st.DRAW.values()), 4, c)
        self.assertEqual(sorted(len(p) for p in st.DRAW.values()), [2] * 4 + [3] * 4)

    def test_size_is_keyed_by_the_expiry_date_in_new_york(self):
        end = datetime(2027, 1, 8, 22, 0, tzinfo=UTC)
        self.assertEqual(st.drawn_size("SOL", end), 4)
        self.assertEqual(st.drawn_size("XRP", end), 2)
        self.assertIsNone(st.drawn_size("BTC", end))
        self.assertIsNone(st.drawn_size("SOL", end - timedelta(days=7)))
        self.assertIsNone(st.drawn_size("SOL", datetime(2027, 3, 5, 22, 0, tzinfo=UTC)))

    def test_event_tickers_are_kalshis(self):
        self.assertEqual(st.event_ticker("SOL", date(2027, 1, 8)), "KXSOLD-27JAN0817")
        self.assertEqual(st.event_ticker("HYPE", date(2027, 2, 5)), "KXHYPED-27FEB0517")


class TestScore(unittest.TestCase):
    def test_marks(self):
        self.assertAlmostEqual(st.market_value(market("T")), 0.45)
        self.assertEqual(st.market_value(market("T", result="yes")), 1.0)
        self.assertEqual(st.market_value(market("T", result="no")), 0.0)
        self.assertAlmostEqual(st.market_value(market("T", bid="0.0000", ask="0.0500", last="0.0300")), 0.03)
        self.assertAlmostEqual(st.market_value(market("T", bid="0.0000", ask="0.0500", last="0.3000")), 0.05)
        self.assertAlmostEqual(st.market_value(market("T", bid="0.0000", ask="0.0500", last="0.0000")), 0.025)

    def test_fills_pnl_counts_both_sides_and_fees(self):
        pnl, n = st.fills_pnl([fill("bid", 4, 0.30), fill("ask", 2, 0.50, "0.0100")], 0.45)
        self.assertAlmostEqual(pnl, 4 * 0.15 + 2 * 0.05 - 0.01)
        self.assertEqual(n, 6)
        with self.assertRaises(KeyError):          # an unknown side is never guessed
            st.fills_pnl([fill("yes", 1, 0.5)], 0.5)

    def test_only_listed_weeks_and_arms_add_up(self):
        c = FakeClient({"KXSOLD-27JAN0817-T1": [fill("bid", 4, 0.40)],
                        "KXXRPD-27JAN0817-T2": [fill("ask", 2, 0.40)]})
        s = st.score(c, MID_WEEK)
        self.assertEqual({r["expiry"] for r in s["coin_weeks"].values()}, {"2027-01-08"})
        self.assertEqual(s["pnl"], {"2": -0.1, "4": 0.2})
        # the next event is listed from 16:00 ET, a week before it expires
        self.assertFalse(st.listed(date(2027, 1, 15), datetime(2027, 1, 8, 20, 59, tzinfo=UTC)))
        self.assertTrue(st.listed(date(2027, 1, 15), datetime(2027, 1, 8, 21, 0, tzinfo=UTC)))

    def test_settled_weeks_are_read_once(self):
        c = FakeClient({"KXSOLD-27JAN0817-T1": [fill("ask", 4, 0.40)]}, settled=True)
        s = st.score(c, MID_WEEK)
        self.assertEqual(s["coin_weeks"]["KXSOLD-27JAN0817"]["pnl"], 1.6)
        self.assertTrue(s["coin_weeks"]["KXSOLD-27JAN0817"]["final"])
        n = len(c.calls)
        self.assertEqual(st.score(c, MID_WEEK, s)["pnl"], s["pnl"])
        self.assertEqual(len(c.calls), n)

    def test_pages_are_followed(self):
        class Paged:
            def get(self, path):
                return {"fills": [2], "cursor": ""} if "cursor=x" in path else {"fills": [1], "cursor": "x"}
        self.assertEqual(st._pages(Paged(), "/portfolio/fills", "fills", ticker="T"), [1, 2])


class TestCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir, self.sent, self.slept = self.tmp.name, [], []
        few = mock.patch.object(st, "NULL_DRAWS", 20)
        few.start()
        self.addCleanup(few.stop)

    def check(self, client, now=MID_WEEK, ok=True):
        return st.check(client, self.dir, now, lambda s, b: self.sent.append((s, b)) or ok, self.slept.append)

    def path(self, name):
        return os.path.join(self.dir, name)

    def size(self, asset="SOL"):
        return st.rung_size(asset, datetime(2027, 1, 8, 22, tzinfo=UTC), self.dir,
                            os.path.getmtime(self.path(st.STATE_FILE)) + 60)[0]

    def test_a_good_check_arms_the_test(self):
        self.check(FakeClient({"KXSOLD-27JAN0817-T1": [fill("bid", 100, 0.90)]}))     # down $45
        self.assertEqual((self.size(), self.sent, self.slept), (4, [], []))
        with open(self.path(st.STATE_FILE), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["pnl"]["4"], -45.0)

    def test_the_stop_adds_the_drawn_coins_and_puts_all_back(self):
        c = FakeClient({"KXSOLD-27JAN0817-T1": [fill("bid", 120, 0.95)],              # -60
                        "KXDOGED-27JAN0817-T1": [fill("bid", 80, 0.95)]})             # -40
        self.check(c)
        self.assertEqual(self.slept, [60])
        self.assertEqual((self.size(), self.size("DOGE")), (2, 2))
        self.assertEqual(len(self.sent), 1)
        self.check(c)                                   # said once
        self.assertEqual(len(self.sent), 1)

    def test_the_two_contract_coins_never_trip_it(self):
        self.check(FakeClient({"KXXRPD-27JAN0817-T1": [fill("bid", 400, 0.95)]}))
        self.assertEqual((self.size(), self.sent), (4, []))

    def test_one_bad_read_does_not_trip_it(self):
        c = FakeClient({"KXSOLD-27JAN0817-T1": [fill("bid", 400, 0.95)]})
        st.check(c, self.dir, MID_WEEK, lambda s, b: self.sent.append(s), lambda _s: c.fills.clear())
        self.assertEqual((self.size(), self.sent), (4, []))

    def test_a_failed_read_keeps_the_last_state(self):
        self.check(FakeClient())
        before = os.stat(self.path(st.STATE_FILE)).st_mtime_ns

        class Down:
            def get(self, path):
                raise RuntimeError("503")
        with self.assertRaises(RuntimeError):
            self.check(Down())
        self.assertEqual(os.stat(self.path(st.STATE_FILE)).st_mtime_ns, before)

    def finished(self, edge):
        """Every 4-contract coin-week makes `edge` more dollars than a 2-contract one."""
        fills = {}
        for d, picks in st.DRAW.items():
            for c in st.COINS:
                fills[st.event_ticker(c, d) + "-T1"] = [fill("ask", 10, 0.5 + (edge / 10 if c in picks else 0))]
        return FakeClient(fills, settled=True)

    def test_readout_is_sent_once_and_follows_the_rule(self):
        self.check(self.finished(1.0), AFTER, ok=False)            # email down: tried again
        self.check(self.finished(1.0), AFTER)
        self.check(self.finished(1.0), AFTER)
        self.assertEqual(len(self.sent), 2)
        subject, body = self.sent[-1]
        self.assertIn("MOVE ALL FIVE TO 4", subject)
        self.assertIn("drew 4: 20 coin-weeks, $120.00 total, $6.00 a coin-week", body)
        self.assertIn("drew 2: 20 coin-weeks, $100.00 total, $5.00 a coin-week", body)

    def test_readout_stays_at_two_on_a_tie_a_loss_or_a_stop(self):
        for edge, stopped in ((0.0, ""), (-1.0, ""), (1.0, "stop")):
            s = st.score(self.finished(edge), AFTER)
            self.assertIn("STAY AT 2", st.readout(s, stopped)[0], (edge, stopped))

    def test_no_readout_before_the_last_event_settles(self):
        c = self.finished(1.0)
        c.settled = False
        self.check(c, AFTER)
        self.assertEqual(self.sent, [])
        self.assertFalse(os.path.exists(self.path(st.SENT_FILE)))


class TestTask(unittest.TestCase):
    def test_the_task_runs_the_check_every_15_minutes(self):
        here = os.path.dirname(os.path.abspath(st.__file__))
        with open(os.path.join(here, "register_crypto_weekly_size_test.ps1"), encoding="utf-8") as f:
            reg = f.read()
        with open(os.path.join(here, "run_crypto_weekly_size_test_hidden.vbs"), encoding="utf-8") as f:
            vbs = f.read()
        self.assertIn("-Minutes 15", reg)
        self.assertIn("run_crypto_weekly_size_test_hidden.vbs", reg)
        self.assertTrue(re.search(r"crypto_weekly_size_test\.py.*--check", vbs))


if __name__ == "__main__":
    unittest.main()
