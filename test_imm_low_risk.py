"""LOW-RISK MODE (Jack 2026-12-18: "Build a low-risk mode on IMM, that lowers my overall risk for
when I'm away from internet for multiple days"): the switch file, the half size and event budgets on
every order the cycle builds, nothing added on a new series, and the stop the daily roll does not
clear. A fake client, temp folders only (imm_test_sandbox)."""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()
import contextlib
import inspect
import io
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import imm_low_risk as lr
import incentive_mm as imm
imm_test_sandbox.install(imm)
from incentive_mm import IncentiveMarketMaker, Quote  # noqa: E402
# the bot's own cycle tests' fake exchange, and the module state they run under
from test_incentive_mm import (FakeClient, _clean_persist,  # noqa: E402
                               setUpModule, tearDownModule)  # noqa: F401

T = "KXGOOD-99DEC31-A"
EV = "KXGOOD-99DEC31"


class TestTheSwitch(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.p = os.path.join(self.d, lr.SWITCH_FILE)

    def put(self, text):
        with open(self.p, "w", encoding="utf-8") as f:
            f.write(text)

    def test_no_file_is_off(self):
        self.assertIsNone(lr.read_switch(self.p))

    def test_a_file_that_cannot_be_read_is_on_at_the_defaults(self):
        for text in ("", "{", "[]", "on", "\x00\x00"):
            self.put(text)
            st = lr.read_switch(self.p)
            self.assertEqual((st.size, st.event_usd, st.net_stop, st.new_series),
                             (0.5, 150.0, 4000.0, False), text)
            self.assertIn("defaults", st.note)
            self.assertIsNotNone(lr._epoch(st.since))
            self.assertEqual(lr.read_switch(self.p).since, st.since)      # one session, not one a cycle

    def test_values_out_of_range_fall_back_and_are_named(self):
        self.put(json.dumps({"since": "2026-12-20T00:00:00Z", "size": 3, "event_usd": "x",
                             "net_stop": 2500, "new_series": "yes"}))
        st = lr.read_switch(self.p)
        self.assertEqual((st.since, st.size, st.event_usd, st.net_stop, st.new_series),
                         ("2026-12-20T00:00:00Z", 0.5, 150.0, 2500.0, False))
        self.assertIn("size 3", st.note)
        self.assertIn("event_usd", st.note)

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = lr.main([*argv, "--dir", self.d])
        return rc, out.getvalue()

    def test_the_command_on_status_off(self):
        rc, out = self.run_cli("on")
        self.assertEqual(rc, 0)
        self.assertIn("ON since", out)
        self.assertIn("status file cannot be read", out)
        st = lr.read_switch(self.p)
        self.assertEqual((st.size, st.event_usd, st.net_stop, st.note), (0.5, 150.0, 4000.0, ""))
        with open(self.p, encoding="utf-8") as f:
            js = json.load(f)
        js["since"] = "2026-12-20T00:00:00Z"
        self.put(json.dumps(js))
        self.run_cli("on", "--size", "0.25")                   # on already: the same session, new size
        st = lr.read_switch(self.p)
        self.assertEqual((st.since, st.size, st.event_usd), ("2026-12-20T00:00:00Z", 0.25, 150.0))
        rc, out = self.run_cli("off")
        self.assertEqual(rc, 0)
        self.assertIn("OFF", out)
        self.assertFalse(os.path.exists(self.p))
        self.assertEqual(self.run_cli("off")[0], 0)            # off twice is fine

    def test_the_command_refuses_a_bad_value_and_writes_nothing(self):
        rc, out = self.run_cli("on", "--size", "2")
        self.assertEqual(rc, 2)
        self.assertIn("--size", out)
        self.assertFalse(os.path.exists(self.p))

    def test_status_says_whether_the_bot_has_it(self):
        now = time.time()
        self.run_cli("on")
        st = lr.read_switch(self.p)

        def status(block, age=0.0):
            with open(os.path.join(self.d, lr.STATUS_FILE), "w", encoding="utf-8") as f:
                json.dump({"updated_at": lr._iso(now - age), "low_risk": block}, f)
            return lr.show(self.d, now)

        self.assertIn("not picked it up yet", status({"on": False}))
        s = lr.new_session(st, now, [])
        self.assertIn("The bot has it on: net $+0", status(lr.status_block(st, s, now)))
        self.assertIn("is it running?", status(lr.status_block(st, s, now), age=3600))
        s["tripped"] = now
        self.assertIn("STOPPED at", status(lr.status_block(st, s, now)))
        self.run_cli("off")
        self.assertIn("turns off at its next cycle", status({"on": True, "since": st.since}))


class TestTheBudget(unittest.TestCase):
    def test_a_fill_that_adds_uses_its_cost_and_a_close_gives_back(self):
        a = {}
        self.assertAlmostEqual(lr.note_fill(a, "E", "bid", 100, 40, 0), 40.0)
        self.assertAlmostEqual(lr.note_fill(a, "E", "ask", 50, 30, 100), 25.0)     # sold 50 at 30c
        self.assertAlmostEqual(lr.note_fill(a, "E", "ask", 50, 30, 50), 10.0)      # the $10 lost stays used
        self.assertAlmostEqual(lr.note_fill(a, "E", "ask", 100, 90, 0), 20.0)      # NO at 10c
        self.assertAlmostEqual(lr.note_fill(a, "E", "bid", 100, 80, -100), 0.0)    # bought back: NO sold at 20c
        self.assertEqual(a, {})

    def test_a_fill_through_flat_closes_then_adds(self):
        a = {}
        self.assertAlmostEqual(lr.note_fill(a, "E", "ask", 150, 60, 100), 0.0)     # -60 back, then $20 of NO
        a = {"E": 100.0}
        self.assertAlmostEqual(lr.note_fill(a, "E", "ask", 150, 60, 100), 60.0)


class TestTheCut(unittest.TestCase):
    def cut(self, qs, size=0.5, left=1e9, pos=0.0):
        return lr.cut_quotes(qs, size, lambda t: left, lambda t: pos)

    def test_orders_that_add_rest_half(self):
        out, n = self.cut([Quote(T, "bid", 40, 101), Quote(T, "ask", 60, 1)])
        self.assertEqual([(q.count, q.keep_max) for q in out], [(50, 50.0), (1, None)])
        self.assertEqual(n, 1)

    def test_orders_that_close_keep_their_size(self):
        qs = [Quote(T, "ask", 60, 100), Quote(T, "ask", 62, 100), Quote(T, "bid", 40, 100)]
        out, _ = self.cut(qs, pos=120.0)
        self.assertEqual([q.count for q in out], [100, 60, 50])          # 20 close + half of 80
        out, _ = self.cut(qs, pos=120.0, left=0.0)
        self.assertEqual([(q.book_side, q.count) for q in out], [("ask", 100), ("ask", 20)])
        out, _ = self.cut([Quote(T, "bid", 40, 100), Quote(T, "ask", 60, 100)], pos=-30.0, left=-5.0)
        self.assertEqual([(q.book_side, q.count) for q in out], [("bid", 30)])

    def test_a_side_never_rests_more_than_its_event_has_left(self):
        out, _ = self.cut([Quote(T, "bid", 40, 2000), Quote(T, "bid", 38, 2000), Quote(T, "ask", 90, 400)], left=150.0)
        self.assertLessEqual(sum(q.count * q.price_cents for q in out if q.book_side == "bid") / 100.0, 150.0)
        self.assertGreater(sum(q.count * q.price_cents for q in out if q.book_side == "bid") / 100.0, 149.0)
        self.assertEqual([q.count for q in out if q.book_side == "ask"], [200])     # $20 of NO: under it

    def test_pads_keep_their_size_until_the_budget_is_gone(self):
        pad = Quote(T, "bid", 1, 900, is_pad=True)
        out, _ = self.cut([Quote(T, "bid", 40, 100), pad])
        self.assertEqual([q.count for q in out], [50, 900])
        out, _ = self.cut([Quote(T, "bid", 40, 1000), pad], left=100.0)
        self.assertEqual([q.count for q in out], [227, 900])                        # $91 left beside $9 of pads
        self.assertEqual(self.cut([Quote(T, "bid", 40, 100), pad], left=5.0)[0], [])

    def test_exact_prices_and_size_zero(self):
        out, _ = self.cut([Quote(T, "bid", 5, 10000, price_exact=5.2)], left=100.0)
        self.assertEqual(out[0].count, 1923)
        self.assertEqual(self.cut([Quote(T, "bid", 40, 100), Quote(T, "ask", 60, 10)], size=0.0, pos=10)[0],
                         [Quote(T, "ask", 60, 10)])


class TestTheStop(unittest.TestCase):
    def setUp(self):
        self.t0 = 1_800_000_000.0
        self.s = lr.new_session(lr.Settings("x"), self.t0, [])

    def look(self, pnl, mins, est=0.0, closed=False):
        return lr.judge_stop(self.s, pnl, est, self.t0 + 60.0 * mins, 4000.0, closed)

    def test_it_trips_after_thirty_minutes_under_the_line(self):
        self.assertFalse(self.look(-64000.0, 0))                     # the first look is the zero
        self.assertFalse(self.look(-68100.0, 10))
        self.assertFalse(self.look(-68100.0, 25))
        self.assertFalse(self.look(-67900.0, 30))                    # back over it: the count starts again
        self.assertFalse(self.look(-68100.0, 35))
        self.assertFalse(self.look(-68100.0, 50))
        self.assertTrue(self.look(-68200.0, 66))
        self.assertAlmostEqual(self.s["trip_net"], -4200.0)
        self.assertFalse(self.look(-69000.0, 70))                    # tripped once

    def test_two_far_apart_looks_are_not_enough(self):
        self.look(0.0, 0)
        self.assertFalse(self.look(-5000.0, 10))
        self.assertFalse(self.look(-5000.0, 60))
        self.assertTrue(self.look(-5000.0, 61))

    def test_a_closed_exchange_and_untrusted_marks_judge_nothing(self):
        self.look(0.0, 0)
        for m in range(10, 130, 10):
            self.assertFalse(self.look(-7000.0, m, closed=True))
        self.assertFalse(self.look(None, 130))
        self.assertFalse(self.look(-7000.0, 140))                    # reopened: 30 minutes from here
        self.assertEqual(self.s["low_reads"], 1)

    def test_the_first_trusted_reading_is_the_zero(self):
        self.assertFalse(self.look(None, 0))
        self.assertIsNone(self.s["base"])
        self.look(-500.0, 5)
        self.assertEqual((self.s["base"], self.s["pnl"]), (-500.0, 0.0))

    def test_rewards_count_across_the_roll_and_are_capped_a_day(self):
        self.look(0.0, 0, est=600.0)                                 # what the day had earned before the start
        self.look(0.0, 60, est=650.0)
        self.look(0.0, 120, est=20.0)                                # the roll
        self.look(0.0, 180, est=45.0)
        self.assertAlmostEqual(self.s["rew"], 95.0)
        net, rew = lr.net_since(self.s, self.t0 + 10800)
        self.assertAlmostEqual(rew, 95.0)
        self.s["rew"] = 9000.0                                       # an estimate gone wrong
        self.assertAlmostEqual(lr.net_since(self.s, self.t0 + 2 * 86400)[1], 3000.0)

    def test_the_session_rides_a_restart(self):
        self.look(-100.0, 0, est=5.0)
        self.look(-900.0, 10, est=9.0)
        lr.note_fill(self.s["added"], EV, "bid", 100, 40, 0)
        self.s["halt"] = 5.0
        back = lr.load_session(json.loads(json.dumps(self.s)))
        for k in ("since", "at", "known", "added", "base", "pnl", "rew", "rew_seen", "tripped", "halt"):
            self.assertEqual(back[k], self.s[k], k)
        for bad in (None, [], {}, {"since": "x"}, {"since": "x", "at": "y", "known": []}):
            self.assertEqual(lr.load_session(bad), {})


class TestTheBot(unittest.TestCase):
    def setUp(self):
        _clean_persist()
        self.addCleanup(_clean_persist)
        p = mock.patch.object(imm, "LOW_RISK_FILE", os.path.join(imm.STATUS_DIR, lr.SWITCH_FILE))
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.off)
        self.off()
        self.logs = []
        p = mock.patch.object(imm, "log", lambda m, *a, **k: self.logs.append(str(m)))
        p.start()
        self.addCleanup(p.stop)

    def on(self, since="2026-12-20T00:00:00Z", **kw):
        os.makedirs(os.path.dirname(imm.LOW_RISK_FILE), exist_ok=True)
        with open(imm_test_sandbox.refuse_live(imm.LOW_RISK_FILE), "w", encoding="utf-8") as f:
            json.dump(dict({"since": since}, **kw), f)

    def off(self):
        with contextlib.suppress(FileNotFoundError):
            os.remove(imm_test_sandbox.refuse_live(imm.LOW_RISK_FILE))

    def bot(self):
        return IncentiveMarketMaker(client=FakeClient(), live=False)

    def sizes(self, bot):
        out = {}
        for o in bot.state.sim_orders.values():
            if o["status"] == "resting" and o["ticker"] == T:
                out[o["book_side"]] = out.get(o["book_side"], 0) + o["remaining_count"]
        return out

    def test_off_changes_nothing(self):
        bot = self.bot()
        bot.run_cycle()
        self.assertIsNone(bot._low_risk)
        self.assertEqual(bot.state.low_risk, {})
        qs = [Quote(T, "bid", 40, 100)]
        self.assertIs(bot._low_risk_cut(qs), qs)
        self.assertFalse([m for m in self.logs if "LOW-RISK" in m])

    def test_on_then_off_without_a_restart(self):
        bot = self.bot()
        bot.run_cycle()
        full = self.sizes(bot)
        self.assertEqual(set(full), {"bid", "ask"}, full)
        self.on(event_usd=100000)
        bot.run_cycle()
        self.assertEqual(self.sizes(bot), {k: v // 2 for k, v in full.items()})
        self.assertTrue(any("LOW-RISK MODE ON since 2026-12-20" in m for m in self.logs))
        self.assertTrue(any(m.startswith("[IMM") and "low-risk mode: since" in m for m in self.logs))
        self.assertIn("KXGOOD", bot.state.low_risk["known"])
        self.off()
        bot.run_cycle()
        self.assertEqual(self.sizes(bot), full)
        self.assertEqual(bot.state.low_risk, {})
        self.assertTrue(any("LOW-RISK MODE OFF" in m for m in self.logs))

    def test_a_series_new_since_the_start_adds_nothing(self):
        self.on()
        bot = self.bot()
        bot.state.low_risk = lr.new_session(lr.read_switch(imm.LOW_RISK_FILE), time.time(), ["KXOTHER"])
        bot.run_cycle()
        self.assertEqual(self.sizes(bot), {})
        self.on(new_series=True)
        bot.run_cycle()
        self.assertEqual(set(self.sizes(bot)), {"bid", "ask"})

    def test_on_before_the_first_selection_treats_no_series_as_new(self):
        self.on()
        bot = self.bot()
        bot.run_cycle()
        self.assertIsNone(bot.state.low_risk["known"])
        self.assertEqual(set(self.sizes(bot)), {"bid", "ask"})
        bot.run_cycle()
        self.assertIn("KXGOOD", bot.state.low_risk["known"])
        self.assertEqual(lr.load_session(dict(bot.state.low_risk, known=None))["known"], None)

    def fill(self, side, action, count, px):
        n = self.n = getattr(self, "n", 0) + 1
        return {"ticker": T, "side": side, "action": action, "count_fp": f"{count:.2f}",
                "yes_price_dollars": f"{px:.4f}", "order_id": f"o{n}", "fill_id": f"f{n}",
                "trade_id": f"f{n}", "ts": int(time.time()), "is_taker": False}

    def test_an_event_past_its_budget_only_closes(self):
        bot = self.bot()
        bot.run_cycle()
        self.on()
        bot.run_cycle()
        self.assertEqual(bot._low_risk_left(T), 150.0)
        bot._book_fill(self.fill("yes", "buy", 250, 0.40), time.time(), toxic=False)
        self.assertAlmostEqual(bot._low_risk_left(T), 50.0)
        bot._book_fill(self.fill("no", "sell", 125, 0.40), time.time(), toxic=False)     # = buys YES
        self.assertAlmostEqual(bot.state.low_risk["added"][EV], 150.0)
        self.assertEqual(bot.pnl.pos[T], 375.0)
        out = bot._low_risk_cut([Quote(T, "bid", 49, 100), Quote(T, "ask", 51, 100)])
        self.assertEqual([(q.book_side, q.count) for q in out], [("ask", 100)])
        bot._book_fill(self.fill("no", "buy", 100, 0.50), time.time(), toxic=False)      # sells YES: $50 back
        self.assertAlmostEqual(bot._low_risk_left(T), 50.0)
        blk = lr.status_block(bot._low_risk, bot.state.low_risk, time.time())
        self.assertEqual((blk["on"], blk["events_added"], blk["events_at_budget"]), (True, 1, 0))

    def test_the_stop_cancels_holds_past_the_roll_and_clears_only_with_the_switch(self):
        self.on()
        bot = self.bot()
        bot.run_cycle()
        self.assertTrue(self.sizes(bot))
        s = bot.state.low_risk
        s["base"] = s["base"] + 5000.0                               # $5,000 down since the start
        s["low_since"], s["low_reads"] = time.time() - 1801, 2
        bot.run_cycle()
        self.assertTrue(s["tripped"])
        self.assertEqual(self.sizes(bot), {})
        self.assertGreater(bot.state.halted_until, time.time() + 7000)
        self.assertTrue(any("LOW-RISK STOP: net $-5,000" in m for m in self.logs))
        bot.run_cycle()
        self.assertEqual(self.sizes(bot), {})
        # the daily roll (or --clear-halt) zeroes halted_until; a restart loads the session
        saved = lr.load_session(json.loads(json.dumps(bot.state.low_risk)))
        bot2 = self.bot()
        bot2.state.low_risk = saved
        bot2.run_cycle()
        self.assertEqual(self.sizes(bot2), {})
        self.assertGreater(bot2.state.halted_until, time.time() + 7000)
        self.off()
        bot2.run_cycle()
        self.assertEqual(bot2.state.halted_until, 0.0)
        self.assertEqual(set(self.sizes(bot2)), {"bid", "ask"})

    def test_off_leaves_a_daily_halt_alone(self):
        self.on()
        bot = self.bot()
        bot.run_cycle()
        until = bot.state.halted_until = time.time() + 9 * 3600
        self.off()
        bot.run_cycle()
        self.assertEqual(bot.state.halted_until, until)

    def test_a_dip_inside_a_published_closure_does_not_count(self):
        self.on()
        bot = self.bot()
        bot.run_cycle()
        s = bot.state.low_risk
        s["base"] += 5000.0
        s["low_since"], s["low_reads"] = time.time() - 1801, 2
        with mock.patch.object(bot, "_xp_closure", return_value=((0.0, 9e9), "")):
            bot.run_cycle()
        self.assertFalse(s["tripped"])
        self.assertEqual(s["low_reads"], 0)

    def test_an_error_quotes_nothing_rather_than_full_size(self):
        self.on()
        bot = self.bot()
        bot.run_cycle()
        with mock.patch.object(lr, "cut_quotes", side_effect=RuntimeError("boom")):
            bot.run_cycle()
        self.assertEqual(self.sizes(bot), {})
        self.assertTrue(any("could not size the orders" in m for m in self.logs))

    def test_a_switch_read_that_fails_keeps_the_mode_as_it_was(self):
        self.on()
        bot = self.bot()
        bot.run_cycle()
        with mock.patch.object(lr, "read_switch", side_effect=RuntimeError("boom")):
            self.assertFalse(bot._low_risk_refresh(time.time()))
        self.assertIsNotNone(bot._low_risk)

    def test_the_state_file_carries_the_session(self):
        self.on()
        bot = IncentiveMarketMaker(client=FakeClient(), live=True)
        bot._low_risk_refresh(time.time())
        bot.state.low_risk["added"][EV] = 33.0
        bot._save_persist()
        again = IncentiveMarketMaker(client=FakeClient(), live=True)
        self.assertEqual(again.state.low_risk["added"], {EV: 33.0})
        self.assertEqual(again.state.low_risk["since"], "2026-12-20T00:00:00Z")

    def test_no_takes_while_it_is_on(self):
        bot = self.bot()
        bot._low_risk = lr.Settings("x")
        with mock.patch.object(imm, "RAIN_DIR_ENABLE", True), mock.patch.object(imm, "RAIN_DIR_SIZE", 5):
            bot.rain_directional_take("KXRAINNYC-X", 10, 20, 60.0, False, True, time.time())
        self.assertEqual(bot.state.rain_dir_done, {})

    def test_a_market_at_its_limit_is_a_named_hold_not_a_coverage_alert(self):
        self.on()
        bot = self.bot()
        bot.run_cycle()
        self.assertIsNone(bot.hold_reason(T, time.time()))
        bot.state.low_risk["added"][EV] = 149.5
        self.assertIn("low-risk mode", bot.hold_reason(T, time.time()))
        self.assertTrue(bot.coverage_exempt(T, time.time()))

    def test_the_digest_says_the_mode_is_on(self):
        import send_imm_digest as sd
        now = time.time()
        s = lr.new_session(lr.Settings("2026-12-20T00:00:00Z"), now, [])
        st = {"updated_at": lr._iso(now), "mode": "LIVE", "halted_until": 0.0,
              "low_risk": lr.status_block(None, {}, now)}
        self.assertEqual(sd.health_line(st, {"errors": 0}), "")
        st["low_risk"] = lr.status_block(lr.Settings(s["since"]), s, now)
        self.assertIn("LOW-RISK MODE on since 2026-12-20T00:00:00Z (net $+0)", sd.health_line(st, {"errors": 0}))
        s["tripped"] = now
        st.update(halted_until=now + 7200, low_risk=lr.status_block(lr.Settings(s["since"]), s, now))
        out = sd.health_line(st, {"errors": 0})
        self.assertIn("LOW-RISK STOP since", out)
        self.assertNotIn("DAILY-LOSS", out)

    def test_where_it_sits_in_the_cycle(self):
        src = inspect.getsource(IncentiveMarketMaker.run_cycle)
        cut = src.index("desired = self._low_risk_cut(desired)")
        self.assertLess(src.index("desired = self._market_usd_cap(desired, now_ts)"), cut)
        self.assertLess(cut, src.index("diff_orders("))
        self.assertLess(src.index("self._low_risk_refresh(now_ts)"), src.index("self.state.halted_until > now_ts"))
        self.assertLess(src.index("self._low_risk_judge(unrealized"), cut)
        self.assertIn("renew_place = self._low_risk_cut(renew_place)", src)


if __name__ == "__main__":
    unittest.main()
