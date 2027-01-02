"""Unit tests for polymarket_watch.py -- run: python -m unittest test_polymarket_watch"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import tempfile
import time
import unittest
from datetime import datetime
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
        back = self.look()                       # Kalshi's health alert tells both ways; so does this
        self.assertEqual([k.split()[0] for k in back], ["back"])
        self.assertEqual((self.look(), self.look(later=900)), ([], ["down"]))

    def test_a_bot_whose_passes_all_fail(self):
        now = time.time()
        self.assertEqual(self.look(last_pass=now - 300), [])
        self.assertEqual(self.look(last_pass=now - 900), ["down"])
        self.assertEqual(self.look(last_pass=now - 900, closed=True), [])          # Thursday morning
        self.assertEqual(self.look(last_pass=now - 4 * 3600, closed=True), ["down"])
        self.assertEqual(self.look(last_pass=now - 60, closed=True), [])           # no "back" while Polymarket is shut
        self.assertEqual([k.split()[0] for k in self.look(last_pass=now - 60, closed=False)], ["back"])
        self.assertEqual(self.look(last_pass=now - 60), [])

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

    def test_up_with_under_half_its_orders(self):
        orders = [{"slug": DEM, "n": i} for i in range(100)]
        self.assertEqual(self.look(orders=orders, started="2020-01-01T00:00:00+00:00", last_pass=time.time()), [])
        self.assertEqual(self.state["good"], 100.0)
        few = dict(orders=orders[:40], started="2020-01-01T00:00:00+00:00", last_pass=time.time())
        self.assertEqual(self.look(**few), [])           # once is not enough
        self.assertEqual(self.look(**few), ["quiet"])
        self.assertEqual(self.look(**few), [])           # told once
        self.assertEqual(self.state["good"], 100.0)                                                 # and still held to 100
        for why in (dict(halt_file=True), dict(closed=True), dict(halted_until=time.time() + 9e4), dict(unwind_only=True),
                    dict(started=time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()))):
            self.assertIsNone(pw.quiet({**json.load(open(os.path.join(self.b.dir, "status.json"))), **few, **why}, time.time(), 100.0)[0], why)
        thursday = datetime(2026, 12, 31, 3, 10, tzinfo=pw.pd.ET).timestamp()         # Kalshi's weekly maintenance
        self.assertTrue(pw.kalshi_closed(thursday) and not pw.kalshi_closed(thursday + 3 * 3600) and not pw.kalshi_closed(thursday - 86400))
        # a book that shrinks over hours is no alarm: the count it is held to follows it down
        good = 100.0
        for _ in range(30):
            _, good = pw.quiet({**json.load(open(os.path.join(self.b.dir, "status.json"))), "orders": orders[:60],
                                "started": "2020-01-01T00:00:00+00:00", "last_pass": time.time()}, time.time(), good)
        self.assertEqual(good, 60.0)
        open(os.path.join(self.b.cfg.status_root, self.b.cfg.name, "watch_quiet_off.txt"), "w").close()
        self.state = {"good": 100.0}
        self.assertEqual((self.look(**few), self.look(**few)), ([], []))

    def test_cash_under_the_line_is_told_once_until_it_has_been_back_over_it(self):
        acct = lambda cash, age=0.0: {"account": {  # noqa: E731
            "at": datetime.fromtimestamp(time.time() - age, pw.pd.ET).isoformat(), "balance": cash + 6000.0,
            "buying_power": cash, "margin": 6000.0}}
        self.assertEqual((self.look(**acct(1000.0)), self.look(**acct(1000.0))), ([], []))
        self.assertEqual(self.look(**acct(999.99)), [])                 # once is not enough
        self.assertEqual(self.look(**acct(525.0)), ["cash"])
        text = pw.low_cash(acct(525.0), time.time(), 1000.0, False)[0][1]
        self.assertIn("$525.00 is free to trade", text)
        self.assertIn("$6,525.00", text)
        self.assertIn("$6,000.00 of it is held", text)
        self.assertEqual((self.look(**acct(525.0)), self.look(**acct(1050.0)), self.look(**acct(990.0))), ([], [], []))
        self.assertTrue(self.state["cash_low"])                          # at the line is not back over it
        self.assertEqual((self.look(**acct(1100.0)), self.state["cash_low"]), ([], False))
        self.assertEqual((self.look(**acct(900.0)), self.look(**acct(900.0))), ([], ["cash"]))
        # an old reading of the account, or none, says nothing
        self.state = {}
        self.assertEqual((self.look(**acct(10.0, age=3600)), self.look(**acct(10.0, age=3600))), ([], []))
        self.assertEqual((self.look(account={}), self.look(account={})), ([], []))
        # Jack's own line, and the file that turns it off
        with open(os.path.join(self.b.cfg.status_root, self.b.cfg.name, "test.json"), "w") as f:
            json.dump({"cash_alert": 400}, f)
        self.assertEqual((self.look(**acct(525.0)), self.look(**acct(525.0))), ([], []))
        self.assertEqual((self.look(**acct(399.0)), self.look(**acct(399.0))), ([], ["cash"]))
        open(os.path.join(self.b.cfg.status_root, self.b.cfg.name, "watch_cash_off.txt"), "w").close()
        self.state = {}
        self.assertEqual((self.look(**acct(1.0)), self.look(**acct(1.0))), ([], []))

    def fill(self, slug, side, qty, price):
        day = time.strftime("%Y-%m-%d", time.gmtime())
        with open(os.path.join(self.b.dir, f"fills_{day}.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()), "slug": slug, "side": side, "qty": qty, "price": price}) + "\n")

    def test_an_event_picked_off(self):
        market = {"slug": DEM, "label": "Who wins? | Democrats", "bid": 0.29, "ask": 0.31}
        self.fill(DEM, "bid", 100.0, 0.50)
        with mock.patch.object(pw.pd, "day_start", return_value=time.time() - 3600):
            self.assertEqual(self.look(markets=[market]), [])                   # 100 x 20c = $20: under the line
            self.fill(DEM, "bid", 50.0, 0.40)                                   # + 50 x 10c = $25
            new = self.look(markets=[market])
            self.assertEqual(len(new), 1)
            self.assertTrue(new[0].startswith("picked ") and "Who wins?" in dict(pw.picked_off(self.b.dir, {"markets": [market]}, time.time())).popitem()[1])
            text = pw.picked_off(self.b.dir, {"markets": [market]}, time.time())[0][1]
            self.assertIn("Its 2 fills today are $25 down", text)
            self.assertIn("bought 100 at 50c, now 30c", text)
            self.assertEqual(self.look(markets=[market]), [])                   # once
            self.assertEqual(self.look(markets=[{**market, "bid": 0.49, "ask": 0.51}]), [])    # it came back: still once that day
            self.assertEqual(self.look(markets=[market]), [])
            # a sale that the price then ran away from counts the same; a market with no price is left out
            self.assertEqual(pw.picked_off(self.b.dir, {"markets": []}, time.time()), [])
            open(os.path.join(self.b.cfg.status_root, self.b.cfg.name, "watch_picked_off.txt"), "w").close()
            self.state = {}
            self.assertEqual(self.look(markets=[market]), [])

    def board(self, rows):
        os.makedirs(os.path.join(self.b.dir, "fair"), exist_ok=True)
        with open(os.path.join(self.b.dir, "fair", "board.json"), "w", encoding="utf-8") as f:
            json.dump({"markets": rows}, f)

    def test_new_paying_markets_not_quoted(self):
        now = time.time()
        row = lambda since, why, pool=2.0, q="How many widgets in 2027?": {"since": since, "why": why, "pool": pool, "est": 0.25, "q": q, "cat": "MAC"}
        old = now - 5 * 3600
        self.board({"zzwid-us-2027-gt1": row(old, ""), "zzwid-us-2027-gt2": row(old, ""), "zzwid-us-2027-gt3": row(old, ""),
                    "zzone-x-2027-yes": row(old, "one person, company or office decides it, and knows first", 50.0),     # a rule: not asked
                    "zzlate-x-2027-yes": row(now - 3600, "", 50.0),                                                       # too new to judge
                    "zzsmall-x-2027-yes": row(old, "Kalshi does not list this one", 1.0),                                 # under $5 a day
                    DEM: row(old, "", 50.0)})                                                                             # quoted
        new = self.look()
        self.assertEqual([k.split()[0] for k in new], ["new"])
        text = self.state["new"]["text"]
        self.assertIn("New paying markets the bot does not quote: 3 markets, $6 a day", text)
        self.assertIn("3 markets, $6 a day over all traders, about $0.75 a day for us at 50 a side (modeled", text)
        self.assertIn("Why not: no match on Kalshi. How many widgets in 2027?.", text)
        for word in ("company or office", "$50", "does not list", "$1 a day"):
            self.assertNotIn(word, text)
        self.assertEqual(self.look(), [])                                   # it went out: once a kind
        self.assertEqual(self.state["new"], {})
        self.board({"zzwid-us-2028-gt1": row(now - 4 * 3600, "", 9.0, "How many widgets in 2028?")})
        self.state["new_upto"] = now - 86400
        self.assertEqual(self.look(), [])                                   # the same kind and reason: told already
        # the email did not go out: the same text again at the next check, and nothing is lost
        self.state = {}
        self.board({"zzwid-us-2027-gt1": row(old, "no match in KXWID-27", 9.0)})
        first = self.look()
        self.state["told"] = [k for k in self.state["told"] if k not in first]         # what main does when the send fails
        self.assertEqual(self.look(), first)
        self.assertEqual(self.look(), [])
        open(os.path.join(self.b.cfg.status_root, self.b.cfg.name, "watch_new_off.txt"), "w").close()
        self.state = {}
        self.assertEqual(self.look(), [])

    def test_a_kind_is_told_again_after_a_month(self):
        now = time.time()
        rows = {"zzwid-us-2027-gt1": {"since": now - 4 * 3600, "why": "no match in KXWID-27JAN", "pool": 9.0, "est": None, "q": "Widgets?", "cat": "MAC"}}
        text, told = pw.new_unquoted({"markets": rows}, set(), now - 86400, now - 3 * 3600, {}, now)
        self.assertEqual(list(told), ["zzwid|no match in its Kalshi event"])
        self.assertNotIn("for us", text)                                    # its book was not read: no figure of ours
        self.assertEqual(pw.new_unquoted({"markets": rows}, set(), now - 86400, now - 3 * 3600, told, now + 86400)[0], None)
        self.assertTrue(pw.new_unquoted({"markets": rows}, set(), now - 86400, now - 3 * 3600, told, now + 31 * 86400)[0])
        self.assertEqual(pw.new_unquoted({"markets": rows}, {"zzwid-us-2027-gt1"}, now - 86400, now - 3 * 3600, {}, now)[0], None)
        # a kind Jack has said no to is not asked about again
        chart = {"ccrc-spotify-2027-01-a": {**rows["zzwid-us-2027-gt1"], "why": ""}}
        self.assertEqual(pw.new_unquoted({"markets": chart}, set(), now - 86400, now - 3 * 3600, {}, now), (None, {}))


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
        self.assertIn(pw.OFF, run.call_args[0][0][3])
        with mock.patch.object(pw.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            pw.email([("new 1", "New paying markets the bot does not quote: 3 markets, $6 a day.\n\n- Widgets")])
        self.assertEqual(run.call_args[0][0][2], "Polymarket bot: New paying markets the bot does not quote")
        self.assertNotIn(pw.OFF, run.call_args[0][0][3])                    # nothing there to turn off


if __name__ == "__main__":
    unittest.main()
