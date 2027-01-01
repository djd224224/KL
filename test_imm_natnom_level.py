#!/usr/bin/env python3
"""Tests for THE OWN-LEVEL CAP (Jack 2026-12-29: "Yes", to "Want me to build
the cap for the state primaries, with an off switch?"): on a state-primary
market a YES bid rests at most the larger of 0.5c and 15% over its own usual
multiple of the name's national price, a YES ask at least that far under its
own; only the national market moves a side further. The names and numbers
here are made up; the shapes are the walk it was built for (a bid stepped up
0.1c at a time by 2- and 20-contract bids while the national price stood).

Run: python -m unittest test_imm_natnom_level
"""

import inspect
import json
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()
import incentive_mm as imm  # noqa: E402
imm_test_sandbox.install(imm)
import test_incentive_mm as tim                                     # noqa: E402


def setUpModule():
    tim.setUpModule()


def tearDownModule():
    tim.tearDownModule()


SER, NAT = "KXFOOPRIM", "KXFOONOM-28"
T = f"{SER}-28GA-ABCD"
NAT_T = f"{NAT}-ABC"
NOW = 1_800_000_000.0
Q = imm.Quote


def hist(ratio, n=72, end=NOW - 1200.0, every=1200.0):
    """`n` samples of `ratio`, one every `every` secs, the newest at `end`."""
    return [[end - every * (n - 1 - i), ratio] for i in range(n)]


class TestPure(unittest.TestCase):
    def test_window_sizes(self):
        self.assertEqual(imm.natnom_level_keep_n(24.0, 1200.0), 72)
        self.assertEqual(imm.natnom_level_keep_n(12.0, 600.0), 72)
        self.assertEqual(imm.natnom_level_min_n(3.0, 1200.0), 9)
        self.assertEqual(imm.natnom_level_min_n(0.0, 1200.0), 1)

    def test_a_sample_every_20_minutes_and_the_newest_72(self):
        h = imm.natnom_level_sample(None, NOW, 0.7, every=1200.0, hours=24.0, max_age_h=168.0)
        self.assertEqual(h, [[round(NOW), 0.7]])
        # 19 min later: too soon
        self.assertEqual(imm.natnom_level_sample(h, NOW + 1140, 0.9, 1200.0, 24.0, 168.0), h)
        # 20 min later: one more
        h2 = imm.natnom_level_sample(h, NOW + 1200, 0.91234567, 1200.0, 24.0, 168.0)
        self.assertEqual(h2, [[round(NOW), 0.7], [round(NOW + 1200), 0.9123]])
        # nothing rests (None) or a bad ratio: nothing added
        self.assertEqual(imm.natnom_level_sample(h, NOW + 5000, None, 1200.0, 24.0, 168.0), h)
        self.assertEqual(imm.natnom_level_sample(h, NOW + 5000, 0.0, 1200.0, 24.0, 168.0), h)
        # the newest 72 stay
        full = hist(0.7, n=72, end=NOW)
        out = imm.natnom_level_sample(full, NOW + 1200, 0.8, 1200.0, 24.0, 168.0)
        self.assertEqual(len(out), 72)
        self.assertEqual(out[-1], [round(NOW + 1200), 0.8])
        self.assertEqual(out[0][0], full[1][0])

    def test_a_side_quoted_now_and_then_keeps_its_last_quoted_hours(self):
        # 10 samples from three days back and nothing since: still its level, inside 7 days
        old = hist(0.7, n=10, end=NOW - 3 * 86400)
        self.assertEqual(imm.natnom_level_ratio(old, NOW, min_n=9, max_age_h=168.0), (0.7, 10))
        kept = imm.natnom_level_sample(old, NOW, 0.72, 1200.0, 24.0, 168.0)
        self.assertEqual(len(kept), 11)
        # past the age it is gone: no level, and the history drops it
        self.assertIsNone(imm.natnom_level_ratio(old, NOW + 5 * 86400, min_n=9, max_age_h=168.0))
        self.assertEqual(imm.natnom_level_sample(old, NOW + 5 * 86400, 0.72, 1200.0, 24.0, 168.0),
                         [[round(NOW + 5 * 86400), 0.72]])

    def test_the_level_is_the_median_and_needs_three_hours(self):
        self.assertIsNone(imm.natnom_level_ratio(hist(0.7, n=8), NOW, min_n=9, max_age_h=168.0))
        self.assertIsNone(imm.natnom_level_ratio(None, NOW, min_n=9, max_age_h=168.0))
        # a walk in the newest third leaves the median where it was
        h = hist(0.7, n=48, end=NOW - 1200.0 * 25) + hist(1.0, n=24)
        self.assertEqual(imm.natnom_level_ratio(h, NOW, min_n=9, max_age_h=168.0), (0.7, 72))
        # junk rows are skipped
        self.assertEqual(imm.natnom_level_ratio(hist(0.7, n=9) + [["x", 1.0], [NOW]], NOW,
                                                min_n=9, max_age_h=168.0), (0.7, 9))

    def test_the_bound_is_the_larger_of_the_two_slacks(self):
        b = imm.natnom_level_bound
        # 15% of 3.9c is 0.585c: over 0.5c
        self.assertEqual(b("bid", 3.9, 0.5, 0.15), 4.485)
        self.assertEqual(b("ask", 3.9, 0.5, 0.15), 3.315)
        # 15% of 2c is 0.3c: 0.5c stands
        self.assertEqual(b("bid", 2.0, 0.5, 0.15), 2.5)
        self.assertEqual(b("ask", 2.0, 0.5, 0.15), 1.5)
        # either alone
        self.assertEqual(b("bid", 10.0, 0.5, 0.0), 10.5)
        self.assertEqual(b("bid", 10.0, 0.0, 0.15), 11.5)
        with mock.patch.object(imm, "NATNOM_LEVEL_SLACK_C", 0.5), \
                mock.patch.object(imm, "NATNOM_LEVEL_SLACK_FRAC", 0.15):
            self.assertEqual(b("bid", 3.9), 4.485)
            self.assertEqual(imm.natnom_level_rule(), "the larger of 0.5c and 15%")
        with mock.patch.object(imm, "NATNOM_LEVEL_SLACK_C", 0.5), \
                mock.patch.object(imm, "NATNOM_LEVEL_SLACK_FRAC", 0.0):
            self.assertEqual(imm.natnom_level_rule(), "0.5c")
        with mock.patch.object(imm, "NATNOM_LEVEL_SLACK_C", 0.0), \
                mock.patch.object(imm, "NATNOM_LEVEL_SLACK_FRAC", 0.2):
            self.assertEqual(imm.natnom_level_rule(), "20%")

    def test_best_rung_leaves_pads_out(self):
        qs = [Q(T, "bid", 1, 5000, is_pad=True), Q(T, "bid", 4, 1000, price_exact=4.2),
              Q(T, "bid", 4, 500), Q(T, "ask", 99, 5000, is_pad=True),
              Q(T, "ask", 6, 300, price_exact=5.6), Q(T, "ask", 7, 300)]
        self.assertEqual(imm.natnom_best_px(qs, "bid"), 4.2)
        self.assertEqual(imm.natnom_best_px(qs, "ask"), 5.6)
        self.assertIsNone(imm.natnom_best_px([Q(T, "bid", 1, 5000, is_pad=True)], "bid"))
        self.assertIsNone(imm.natnom_best_px([], "ask"))

    def test_the_file_round_trip(self):
        hs = {T: {"bid": hist(0.7222, n=3), "ask": hist(1.2, n=2)},
              "KXOLD-1": {"bid": hist(0.5, n=3, end=NOW - 9 * 86400)},
              "KXJUNK-1": {"bid": [["x", 1]]}, "KXNONE-1": None}
        pay = imm.natnom_level_payload(hs, NOW, max_age_h=168.0)
        self.assertEqual(sorted(pay), [T])                       # the old and the junk are dropped
        back = imm.natnom_level_load(json.loads(json.dumps(pay)))
        self.assertEqual(back[T]["bid"], [[round(s[0]), s[1]] for s in hs[T]["bid"]])
        self.assertEqual(len(back[T]["ask"]), 2)
        self.assertEqual(imm.natnom_level_load(None), {})
        self.assertEqual(imm.natnom_level_load({"A": [1, 2], "B": {"bid": "zz"}, "C": {"bid": []}}), {})


class Base(unittest.TestCase):
    # NAT_FLOOR: a bid's limit is never under the national price (2027-01-01); off here, so
    # these cases state the level alone. TestNeverUnderTheNational has it on.
    MODE, ASK, NAT_FLOOR = "on", True, False

    def setUp(self):
        for p in (mock.patch.object(imm, "NATNOM_EVENTS", {SER: NAT}),
                  mock.patch.object(imm, "NATNOM_LEVEL_MODE", self.MODE),
                  mock.patch.object(imm, "NATNOM_LEVEL_ASK", self.ASK),
                  mock.patch.object(imm, "NATNOM_LEVEL_NAT_FLOOR", self.NAT_FLOOR),
                  mock.patch.object(imm, "NATNOM_LEVEL_SLACK_C", 0.5),
                  mock.patch.object(imm, "NATNOM_LEVEL_SLACK_FRAC", 0.15),
                  mock.patch.object(imm, "NATNOM_LEVEL_HOURS", 24.0),
                  mock.patch.object(imm, "NATNOM_LEVEL_SAMPLE_S", 1200.0),
                  mock.patch.object(imm, "NATNOM_LEVEL_MIN_HOURS", 3.0),
                  mock.patch.object(imm, "NATNOM_LEVEL_MAX_AGE_H", 168.0)):
            p.start()
            self.addCleanup(p.stop)
        try:
            os.remove(imm_test_sandbox.refuse_live(imm.natnom_level_path()))
        except FileNotFoundError:
            pass
        self.meta = types.SimpleNamespace(series=SER)

    def bot(self, nat_bid=5.3, nat_ask=5.4, bid_ratio=None, ask_ratio=None, n=72, live=False):
        tim._clean_persist()
        bot = tim.IncentiveMarketMaker(client=tim.FakeClient(), live=False)
        bot.live = live
        bot._natnom_px_at[SER] = NOW
        bot._natnom_try_at = NOW
        bot._natnom_names[SER] = {"ABCD": "abcd"}
        bot._natnom_px[SER] = {"abcd": (NAT_T, nat_bid)} if nat_bid else {}
        bot._natnom_ask[SER] = {"abcd": (NAT_T, nat_ask)} if nat_ask else {}
        bot._natnom_level_loaded = True              # each test states its own history
        sides = {}
        if bid_ratio is not None:
            sides["bid"] = hist(bid_ratio, n=n)
        if ask_ratio is not None:
            sides["ask"] = hist(ask_ratio, n=n)
        if sides:
            bot._natnom_level_hist[T] = sides
        self.rows = []
        bot._sink = lambda name, rec: self.rows.append((name, rec))
        return bot

    @staticmethod
    def rungs(out):
        return sorted((x.book_side, x.price_cents, x.price_exact, x.count) for x in out)


class TestTheWalk(Base):
    def test_a_bid_walked_up_while_the_national_stands_is_held(self):
        # usual: 3.9c against a national ask of 5.4c (x0.7222). The book walked us to 5.5c.
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4))
        lines = []
        with mock.patch.object(imm, "log", lines.append):
            out = bot._natnom_level(T, self.meta, [Q(T, "bid", 5, 7813, price_exact=5.5),
                                                   Q(T, "ask", 7, 300, price_exact=6.4)], NOW, 0.0)
        # 3.9c + 15% = 4.485c -> the 0.1c grid under it; the ask has no history: as built
        self.assertEqual(self.rungs(out), [("ask", 7, 6.4, 300), ("bid", 4, 4.4, 7813)])
        self.assertTrue(any(
            f"own-level cap {T} bid: 5.5c -> 4.4c -- at most 4.48c: its usual x0.7222 of "
            f"{NAT_T} (5.4c) = 3.9c over 72 sample(s), + the larger of 0.5c and 15%" in s
            for s in lines), lines)
        (name, row), = self.rows
        self.assertEqual(name, "natnom_level")
        self.assertEqual((row["ticker"], row["side"], row["from"], row["to"], row["bound"],
                          row["level"], row["n"], row["national"], row["national_ref"],
                          row["mode"], row["short"]),
                         (T, "bid", 5.5, 4.4, 4.48, 3.9, 72, NAT_T, 5.4, "on", 0))
        # the next step of the walk (5.6c) changes nothing we rest: no new line, no new row
        with mock.patch.object(imm, "log", lines.append):
            out = bot._natnom_level(T, self.meta, [Q(T, "bid", 5, 7813, price_exact=5.6)],
                                    NOW + 10, 0.0)
        self.assertEqual(self.rungs(out), [("bid", 4, 4.4, 7813)])
        self.assertEqual(len(self.rows), 1)
        # back under the bound: clear, once
        with mock.patch.object(imm, "log", lines.append):
            out = bot._natnom_level(T, self.meta, [Q(T, "bid", 4, 7813, price_exact=4.0)],
                                    NOW + 20, 0.0)
            bot._natnom_level(T, self.meta, [Q(T, "bid", 4, 7813, price_exact=4.0)], NOW + 30, 0.0)
        self.assertEqual(self.rungs(out), [("bid", 4, 4.0, 7813)])
        self.assertEqual(sum(f"own-level cap {T} bid: clear" in s for s in lines), 1)

    def test_a_bid_inside_the_slack_rests_as_built(self):
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4))
        mq = [Q(T, "bid", 4, 7813, price_exact=4.4), Q(T, "bid", 3, 2000, price_exact=3.9)]
        self.assertEqual(bot._natnom_level(T, self.meta, mq, NOW, 0.0), mq)
        self.assertEqual(self.rows, [])

    def test_the_national_price_moving_moves_the_bound(self):
        # the same 5.5c bid after the national ask went 5.4c -> 7c: usual x0.7222 = 5.06c,
        # + 15% = 5.81c: it rests as built
        bot = self.bot(nat_bid=6.9, nat_ask=7.0, bid_ratio=round(3.9 / 5.4, 4))
        mq = [Q(T, "bid", 5, 7813, price_exact=5.5)]
        self.assertEqual(bot._natnom_level(T, self.meta, mq, NOW, 0.0), mq)
        # and falling brings it down: 5.4c -> 4c, usual 2.89c + 0.5c = 3.39c
        bot = self.bot(nat_bid=3.9, nat_ask=4.0, bid_ratio=round(3.9 / 5.4, 4))
        out = bot._natnom_level(T, self.meta, [Q(T, "bid", 3, 7813, price_exact=3.9)], NOW, 0.0)
        self.assertEqual(self.rungs(out), [("bid", 3, 3.3, 7813)])

    def test_cheap_names_take_the_half_cent(self):
        # usual 2c against a 2.3c national ask: 15% is 0.3c, so 0.5c -> 2.5c
        bot = self.bot(nat_bid=2.2, nat_ask=2.3, bid_ratio=round(2.0 / 2.3, 4))
        out = bot._natnom_level(T, self.meta, [Q(T, "bid", 3, 1000, price_exact=3.6)], NOW, 0.0)
        self.assertEqual(self.rungs(out), [("bid", 2, 2.5, 1000)])

    def test_rungs_merge_and_a_whole_cent_rung_goes_to_the_cent_under(self):
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4))
        out = bot._natnom_level(T, self.meta, [Q(T, "bid", 5, 1000, price_exact=5.5),
                                               Q(T, "bid", 5, 500, price_exact=5.2),
                                               Q(T, "bid", 4, 200, price_exact=4.1),
                                               Q(T, "bid", 1, 9000, is_pad=True)], NOW, 0.0)
        self.assertEqual(self.rungs(out), [("bid", 1, None, 9000), ("bid", 4, 4.1, 200),
                                           ("bid", 4, 4.4, 1500)])
        out = bot._natnom_level(T, self.meta, [Q(T, "bid", 6, 1000)], NOW + 10, 0.0)
        self.assertEqual(self.rungs(out), [("bid", 4, None, 1000)])

    def test_the_national_bid_stands_in_with_no_ask(self):
        bot = self.bot(nat_bid=5.4, nat_ask=None, bid_ratio=round(3.9 / 5.4, 4))
        out = bot._natnom_level(T, self.meta, [Q(T, "bid", 5, 100, price_exact=5.5)], NOW, 0.0)
        self.assertEqual(self.rungs(out), [("bid", 4, 4.4, 100)])

    def test_no_national_price_or_no_name_no_level(self):
        mq = [Q(T, "bid", 5, 100, price_exact=5.5), Q(T, "ask", 6, 100, price_exact=5.6)]
        bot = self.bot(nat_bid=None, nat_ask=None, bid_ratio=0.7, ask_ratio=2.0)
        self.assertEqual(bot._natnom_level(T, self.meta, mq, NOW, 0.0), mq)
        bot = self.bot(bid_ratio=0.7, ask_ratio=2.0)
        bot._natnom_names[SER] = {}
        self.assertEqual(bot._natnom_level(T, self.meta, mq, NOW, 0.0), mq)
        self.assertEqual(self.rows, [])


class TestTheSample(Base):
    def test_what_rests_is_the_sample_not_what_was_built(self):
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4), ask_ratio=1.2)
        bot._natnom_level(T, self.meta, [Q(T, "bid", 5, 7813, price_exact=5.5),
                                         Q(T, "ask", 7, 300, price_exact=6.4)], NOW, 0.0)
        h = bot._natnom_level_hist[T]
        self.assertEqual(h["bid"][-1], [round(NOW), round(4.4 / 5.4, 4)])
        self.assertEqual(h["ask"][-1], [round(NOW), round(6.4 / 5.3, 4)])
        self.assertEqual(len(h["bid"]), 72)
        # ten seconds on: no new sample
        bot._natnom_level(T, self.meta, [Q(T, "bid", 5, 7813, price_exact=5.6)], NOW + 10, 0.0)
        self.assertEqual(bot._natnom_level_hist[T]["bid"][-1][0], round(NOW))

    def test_a_held_walk_gains_one_slack_per_half_window_at_most(self):
        # the book holds 5.5c against us for 24 hours while the national stands
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4))
        rested = []
        for k in range(72):
            out = bot._natnom_level(T, self.meta, [Q(T, "bid", 5, 1000, price_exact=5.5)],
                                    NOW + 1200.0 * k, 0.0)
            rested.append(imm.natnom_best_px(out, "bid"))
        # the first 12 hours: 4.4c, the old level + the slack
        self.assertEqual(set(rested[:36]), {4.4})
        # after 24 hours: one more slack at most (4.4c is the level now: 4.4 x 1.15 = 5.06c)
        self.assertLessEqual(max(rested), 5.0)
        self.assertLess(rested[-1], 5.5)

    def test_under_three_hours_of_samples_it_rests_as_built_and_is_sampled(self):
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4), n=8)
        mq = [Q(T, "bid", 5, 1000, price_exact=5.5)]
        self.assertEqual(bot._natnom_level(T, self.meta, mq, NOW, 0.0), mq)
        self.assertEqual(len(bot._natnom_level_hist[T]["bid"]), 9)
        self.assertEqual(self.rows, [])
        # the ninth sample makes the level: eight at 3.9c and one at 5.5c -> still x0.7222
        out = bot._natnom_level(T, self.meta, mq, NOW + 10, 0.0)
        self.assertEqual(self.rungs(out), [("bid", 4, 4.4, 1000)])

    def test_a_market_never_quoted_starts_its_history(self):
        bot = self.bot()
        mq = [Q(T, "bid", 5, 1000, price_exact=5.5), Q(T, "ask", 6, 300, price_exact=6.0)]
        self.assertEqual(bot._natnom_level(T, self.meta, mq, NOW, 0.0), mq)
        self.assertEqual(bot._natnom_level_hist[T], {"bid": [[round(NOW), round(5.5 / 5.4, 4)]],
                                                     "ask": [[round(NOW), round(6.0 / 5.3, 4)]]})
        # one side resting: only that side is sampled
        bot = self.bot()
        bot._natnom_level(T, self.meta, [Q(T, "ask", 6, 300, price_exact=6.0)], NOW, 0.0)
        self.assertEqual(sorted(bot._natnom_level_hist[T]), ["ask"])


class TestShort(Base):
    def test_the_buy_back_keeps_its_price_and_is_no_sample(self):
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4))
        before = [list(s) for s in bot._natnom_level_hist[T]["bid"]]
        lines = []
        with mock.patch.object(imm, "log", lines.append):
            out = bot._natnom_level(T, self.meta, [Q(T, "bid", 5, 2000, price_exact=5.5)],
                                    NOW, -300.0)
        self.assertEqual(self.rungs(out), [("bid", 4, 4.4, 1700), ("bid", 5, 5.5, 300)])
        self.assertTrue(any("short 300: the buy-back keeps its price" in s for s in lines), lines)
        self.assertEqual(self.rows[0][1]["short"], 300)
        self.assertEqual(bot._natnom_level_hist[T]["bid"], before)
        # a long position changes nothing: its adding bid is capped the same
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4))
        out = bot._natnom_level(T, self.meta, [Q(T, "bid", 5, 2000, price_exact=5.5)], NOW, 3605.0)
        self.assertEqual(self.rungs(out), [("bid", 4, 4.4, 2000)])


class TestTheAsk(Base):
    def test_an_ask_walked_down_while_the_national_stands_is_held(self):
        # usual: 3.6c against a national bid of 3c (x1.2). Walked down to 2.8c.
        bot = self.bot(nat_bid=3.0, nat_ask=3.1, ask_ratio=1.2)
        lines = []
        with mock.patch.object(imm, "log", lines.append):
            out = bot._natnom_level(T, self.meta, [Q(T, "ask", 3, 5072, price_exact=2.8),
                                                   Q(T, "bid", 2, 1000, price_exact=2.0)],
                                    NOW, 5072.0)
        # 3.6c - 15% (0.54c) = 3.06c -> the 0.1c grid over it
        self.assertEqual(self.rungs(out), [("ask", 4, 3.1, 5072), ("bid", 2, 2.0, 1000)])
        self.assertTrue(any(
            f"own-level cap {T} ask: 2.8c -> 3.1c -- at least 3.06c: its usual x1.2 of "
            f"{NAT_T} (3c) = 3.6c over 72 sample(s), - the larger of 0.5c and 15%" in s
            for s in lines), lines)
        self.assertEqual([(r["side"], r["from"], r["to"]) for _n, r in self.rows],
                         [("ask", 2.8, 3.1)])
        self.assertEqual(bot._natnom_level_hist[T]["ask"][-1], [round(NOW), round(3.1 / 3.0, 4)])

    def test_the_national_bid_falling_lets_it_down(self):
        bot = self.bot(nat_bid=2.0, nat_ask=2.1, ask_ratio=1.2)
        mq = [Q(T, "ask", 3, 300, price_exact=2.8)]         # usual 2.4c - 0.5c = 1.9c
        self.assertEqual(bot._natnom_level(T, self.meta, mq, NOW, 0.0), mq)


class TestTheAskOff(Base):
    ASK = False

    def test_asks_are_left_alone_and_not_sampled(self):
        bot = self.bot(nat_bid=3.0, nat_ask=3.1, bid_ratio=0.6, ask_ratio=1.2)
        out = bot._natnom_level(T, self.meta, [Q(T, "ask", 3, 300, price_exact=2.8),
                                               Q(T, "bid", 3, 1000, price_exact=3.0)], NOW, 0.0)
        # the bid: usual 1.86c + 0.5c = 2.36c -> 2.3c; the ask as built
        self.assertEqual(self.rungs(out), [("ask", 3, 2.8, 300), ("bid", 2, 2.3, 1000)])
        self.assertEqual(bot._natnom_level_hist[T]["ask"][-1][0], NOW - 1200.0)


class TestNeverUnderTheNational(Base):
    """Jack 2027-01-01: "its ok to bid up to the national price though e.g. in your example we
    should be willing to bid up to 2.3 even if the usual multiple is .72x" """
    NAT_FLOOR = True

    def rest(self, px, **kw):
        bot = self.bot(**kw)
        out = bot._natnom_level(T, self.meta, [Q(T, "bid", int(px), 1000, price_exact=px)], NOW, 0.0)
        return imm.natnom_best_px(out, "bid")

    def test_the_bound(self):
        b = imm.natnom_level_bid_bound
        self.assertEqual(b(2.3 * 0.72, 2.3), (2.3, True))         # 1.66c + 0.5c = 2.16c: under 2.3c
        self.assertEqual(b(3.9, 5.4), (5.4, True))
        self.assertEqual(b(5.0, 5.4), (5.75, False))              # its level + 15% is past it
        self.assertEqual(b(6.0, 5.4), (6.9, False))
        with mock.patch.object(imm, "NATNOM_LEVEL_NAT_FLOOR", False):
            self.assertEqual(b(3.9, 5.4), (4.485, False))

    def test_the_example(self):
        # national ask 2.3c, usual x0.72: up to 2.3c as built, past it held at 2.3c
        for px, want in ((1.7, 1.7), (2.2, 2.2), (2.3, 2.3), (2.4, 2.3), (3.6, 2.3)):
            self.assertEqual(self.rest(px, nat_bid=2.2, nat_ask=2.3, bid_ratio=0.72), want, px)
        # with no national ask its bid is the national price, as before
        self.assertEqual(self.rest(3.6, nat_bid=2.2, nat_ask=None, bid_ratio=0.72), 2.2)

    def test_a_held_bid_says_so_and_samples_what_rests(self):
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4))
        lines = []
        with mock.patch.object(imm, "log", lines.append):
            out = bot._natnom_level(T, self.meta, [Q(T, "bid", 5, 7813, price_exact=5.5)], NOW, 0.0)
        self.assertEqual(self.rungs(out), [("bid", 5, 5.4, 7813)])
        self.assertTrue(any(
            f"own-level cap {T} bid: 5.5c -> 5.4c -- at most 5.4c: its usual x0.7222 of "
            f"{NAT_T} (5.4c) = 3.9c over 72 sample(s), + the larger of 0.5c and 15%, and never "
            "under the national price" in s for s in lines), lines)
        row = self.rows[0][1]
        self.assertEqual((row["from"], row["to"], row["bound"], row["level"], row["at_national"]),
                         (5.5, 5.4, 5.4, 3.9, True))
        self.assertEqual(bot._natnom_level_hist[T]["bid"][-1], [round(NOW), 1.0])

    def test_a_level_past_the_national_keeps_its_slack(self):
        bot = self.bot(bid_ratio=1.0)                              # 5.4c + 15% = 6.21c
        out = bot._natnom_level(T, self.meta, [Q(T, "bid", 7, 1000, price_exact=7.0)], NOW, 0.0)
        self.assertEqual(self.rungs(out), [("bid", 6, 6.2, 1000)])
        self.assertFalse(self.rows[0][1]["at_national"])

    def test_past_the_national_it_still_gains_one_slack_per_half_window(self):
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4))
        rested = []
        for k in range(72):
            out = bot._natnom_level(T, self.meta, [Q(T, "bid", 7, 1000, price_exact=7.5)],
                                    NOW + 1200.0 * k, 0.0)
            rested.append(imm.natnom_best_px(out, "bid"))
        self.assertEqual(set(rested[:36]), {5.4})                  # 12 hours at the national price
        self.assertLessEqual(max(rested), 6.2)                     # then one slack on it at most

    def test_asks_are_as_they_were(self):
        bot = self.bot(nat_bid=3.0, nat_ask=3.1, ask_ratio=1.2)
        out = bot._natnom_level(T, self.meta, [Q(T, "ask", 3, 5072, price_exact=2.8)], NOW, 0.0)
        self.assertEqual(self.rungs(out), [("ask", 4, 3.1, 5072)])
        self.assertFalse(self.rows[0][1]["at_national"])

    def test_the_buy_back_still_keeps_its_price(self):
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4))
        out = bot._natnom_level(T, self.meta, [Q(T, "bid", 6, 2000, price_exact=6.0)], NOW, -300.0)
        self.assertEqual(self.rungs(out), [("bid", 5, 5.4, 1700), ("bid", 6, 6.0, 300)])


class TestDry(Base):
    MODE = "dry"

    def test_dry_logs_and_samples_and_moves_nothing(self):
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4))
        mq = [Q(T, "bid", 5, 7813, price_exact=5.5)]
        lines = []
        with mock.patch.object(imm, "log", lines.append):
            out = bot._natnom_level(T, self.meta, mq, NOW, 0.0)
        self.assertEqual(out, mq)
        self.assertTrue(any(f"own-level cap (dry) {T} bid: 5.5c -> 4.4c" in s for s in lines), lines)
        self.assertEqual(self.rows[0][1]["mode"], "dry")
        self.assertEqual(bot._natnom_level_hist[T]["bid"][-1], [round(NOW), round(5.5 / 5.4, 4)])


class TestOff(Base):
    MODE = "off"

    def test_off_touches_nothing(self):
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4))
        before = json.dumps(bot._natnom_level_hist)
        mq = [Q(T, "bid", 5, 7813, price_exact=5.5)]
        self.assertIs(bot._natnom_level(T, self.meta, mq, NOW, 0.0), mq)
        self.assertEqual(json.dumps(bot._natnom_level_hist), before)
        self.assertEqual(self.rows, [])


class TestScopeAndSafety(Base):
    NAT_FLOOR = imm.NATNOM_LEVEL_NAT_FLOOR

    def test_another_series_is_untouched(self):
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4))
        mq = [Q(T, "bid", 5, 7813, price_exact=5.5)]
        other = types.SimpleNamespace(series="KXOTHER")
        self.assertIs(bot._natnom_level(T, other, mq, NOW, 0.0), mq)
        self.assertIs(bot._natnom_level(T, self.meta, [], NOW, 0.0).__class__, list)

    def test_a_failure_leaves_the_rungs_as_built_and_is_logged_once(self):
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4))
        mq = [Q(T, "bid", 5, 7813, price_exact=5.5)]
        lines = []
        with mock.patch.object(imm, "natnom_level_ratio", side_effect=RuntimeError("boom")), \
                mock.patch.object(imm, "log", lines.append):
            self.assertIs(bot._natnom_level(T, self.meta, mq, NOW, 0.0), mq)
            self.assertIs(bot._natnom_level(T, self.meta, mq, NOW + 10, 0.0), mq)
        self.assertEqual(sum("own-level cap failed" in s for s in lines), 1)

    def test_it_runs_right_after_the_floor_and_the_ceiling(self):
        src = inspect.getsource(imm.IncentiveMarketMaker)
        a = src.index("mq = self._natnom_floor(t, meta, mq, now_ts, own_pos)")
        b = src.index("mq = self._natnom_level(t, meta, mq, now_ts, own_pos)")
        self.assertLess(a, b)
        self.assertNotIn("self._psp_fair(", src[a:b])
        self.assertEqual(src.count("mq = self._natnom_level(t, meta, mq, now_ts, own_pos)"), 1)

    def test_the_knobs_default_as_approved(self):
        src = inspect.getsource(imm)
        for line in ('_env_float("IMM_NATNOM_LEVEL_SLACK_C", 0.5)',
                     '_env_float("IMM_NATNOM_LEVEL_SLACK_FRAC", 0.15)',
                     '_env_float("IMM_NATNOM_LEVEL_HOURS", 24.0)',
                     'os.environ.get("IMM_NATNOM_LEVEL", "on")',
                     'os.environ.get("IMM_NATNOM_LEVEL_ASK", "on")'):
            self.assertIn(line, src)
        self.assertRegex(src, r'os\.environ\.get\("IMM_NATNOM_LEVEL_NAT_FLOOR",\s+"on"\)')
        self.assertIs(imm.NATNOM_LEVEL_NAT_FLOOR, True)
        self.assertIn("NATNOM_LEVEL_NAT_FLOOR", imm._CONFIG_CODE_KNOBS)


class TestTheFile(Base):
    def test_the_live_bot_saves_and_the_next_run_reads_it(self):
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4), live=True)
        bot._natnom_level(T, self.meta, [Q(T, "bid", 5, 100, price_exact=5.5)], NOW, 0.0)
        path = imm_test_sandbox.refuse_live(imm.natnom_level_path())
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        self.assertEqual(len(raw["hist"][T]["bid"]), 72)
        self.assertEqual(raw["hist"][T]["bid"][-1], [round(NOW), round(4.4 / 5.4, 4)])
        # inside five minutes it does not write again
        os.remove(path)
        bot._natnom_level(T, self.meta, [Q(T, "bid", 5, 100, price_exact=5.5)], NOW + 60, 0.0)
        self.assertFalse(os.path.exists(path))
        bot._natnom_level(T, self.meta, [Q(T, "bid", 5, 100, price_exact=5.5)], NOW + 301, 0.0)
        self.assertTrue(os.path.exists(path))
        # a fresh bot reads it on its first market and holds the same bid
        nxt = self.bot()
        nxt._natnom_level_loaded = False
        out = nxt._natnom_level(T, self.meta, [Q(T, "bid", 5, 100, price_exact=5.5)],
                                NOW + 400, 0.0)
        self.assertEqual(self.rungs(out), [("bid", 4, 4.4, 100)])

    def test_a_dry_run_reads_the_file_and_never_writes_it(self):
        bot = self.bot(bid_ratio=round(3.9 / 5.4, 4), live=False)
        bot._natnom_level(T, self.meta, [Q(T, "bid", 5, 100, price_exact=5.5)], NOW, 0.0)
        self.assertFalse(os.path.exists(imm.natnom_level_path()))

    def test_a_broken_file_starts_empty(self):
        with open(imm_test_sandbox.refuse_live(imm.natnom_level_path()), "w", encoding="utf-8") as f:
            f.write("{not json")
        bot = self.bot()
        bot._natnom_level_loaded = False
        mq = [Q(T, "bid", 5, 100, price_exact=5.5)]
        self.assertEqual(bot._natnom_level(T, self.meta, mq, NOW, 0.0), mq)


if __name__ == "__main__":
    unittest.main()
