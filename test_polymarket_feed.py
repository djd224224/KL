"""Unit tests for polymarket_feed.py and what the live fair test does with it
-- run: python -m unittest test_polymarket_feed"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import ssl
import tempfile
import time
import unittest
from unittest import mock

import polymarket_feed as F
import polymarket_imm as pm
import test_polymarket_live as live

A, B = live.VAIL, live.VAIL2
HEADER = "never in a log line"


class Socket:
    """One connection that reads a list: dicts are messages, exceptions are raised, callables run."""

    def __init__(self, script):
        self.script, self.sent, self.pongs, self.closed = list(script), [], 0, False
        self.last_rx = time.monotonic()

    def connect(self):
        pass

    def settimeout(self, secs):
        pass

    def send_json(self, obj):
        self.sent.append(obj)

    def ping(self):
        self.sent.append("ping")

    def recv_message(self):
        if not self.script:
            raise F.WSClosed("end of the script")
        x = self.script.pop(0)
        if callable(x):
            x = x() or TimeoutError()
        if isinstance(x, Exception):
            raise x
        self.last_rx = time.monotonic()
        return 1, json.dumps(x).encode()

    def close(self):
        self.closed = True


def md(slug, bid=40, ask=42, at=None, qty=900, shares=0):
    row = live.book(bid, ask, shares=shares)
    row["bids"][0]["qty"] = row["offers"][0]["qty"] = str(qty)
    return {**row, "marketSlug": slug, "transactTime": live.iso(at)}


def execution(kind):
    return {"orderSubscriptionUpdate": {"execution": {"type": "EXECUTION_TYPE_" + kind}}}


class FeedCase(unittest.TestCase):
    def setUp(self):
        self.logged, self.headers = [], []

    def feed(self, *scripts, look=lambda slug, md: ""):
        """A feed whose connections read these lists, one after the other."""
        self.socks = [Socket(s) for s in scripts]
        left = list(self.socks)

        def connect(url, headers):
            self.headers.append(headers)
            return left.pop(0)
        return F.PolymarketFeed(lambda method, path: {"X-Sig": HEADER, "Content-Type": "json"}, look, self.logged.append, connect)

    def play(self, stream):
        with self.assertRaises(F.WSError):
            stream._session()

    def asked(self, sock):
        return [m["subscribe"]["marketSlugs"] for m in sock.sent if m != "ping"]


class TestBooks(FeedCase):
    def test_a_book_is_served_only_while_connected(self):
        got = []
        f = self.feed([{"marketData": md(A)}, lambda: got.append((f.book(A), f.book(B)))], [lambda: got.append(f.book(A))])
        f.set_markets([A])
        self.play(f.markets)
        self.assertEqual((got[0][0]["marketSlug"], got[0][1], f.book(A)), (A, None, None))
        self.play(f.markets)
        self.assertIsNone(got[1])                                        # connected again, but no book from before
        self.assertTrue(all(s.closed for s in self.socks))
        self.assertNotIn("Content-Type", self.headers[0])

    def test_each_market_is_asked_for_once(self):
        many = [f"m{i:03d}" for i in range(150)]
        f = self.feed([lambda: f.set_markets(many + [A]), TimeoutError(), lambda: f.set_markets([A]), TimeoutError()])
        f.set_markets(many)
        with self.assertRaisesRegex(F.WSClosed, "no longer quote"):       # 150 left over: a new connection
            f.markets._session()
        self.assertEqual([len(x) for x in self.asked(self.socks[0])], [100, 50, 1])

    def test_a_refused_subscription_starts_over(self):
        f = self.feed([{"requestId": "books-1", "error": "slug already subscribed: x"}])
        f.set_markets([A])
        with self.assertRaisesRegex(F.WSError, "already subscribed"):
            f.markets._session()

    def test_a_quiet_turn_keeps_the_connection(self):
        seen = []
        f = self.feed([{"marketData": md(A)}, TimeoutError(), ssl.SSLWantReadError(2, "read"), lambda: seen.append(f.book(A))])
        self.play(f.markets)
        self.assertIsNotNone(seen[0])

    def test_silence_is_a_dead_connection(self):
        seen = []

        def quiet():
            self.socks[0].last_rx -= F.QUIET_S + 1
            seen.append((f.markets.alive(), f.book(A)))
        f = self.feed([{"marketData": md(A)}, quiet])
        f.set_markets([A])
        with self.assertRaisesRegex(F.WSClosed, "nothing heard"):
            f.markets._session()
        self.assertEqual(seen, [(False, None)])

    def test_asked_to_start_over(self):
        seen = []

        def again():
            f.markets.again()
            seen.append(f.book(A))                                       # not trusted from here on
        f = self.feed([{"marketData": md(A)}, again, {"marketData": md(A)}], [{"marketData": md(A)}, lambda: seen.append(f.book(A))])
        with self.assertRaisesRegex(F.WSClosed, "asked for"):
            f.markets._session()
        self.play(f.markets)
        self.assertIsNone(seen[0])
        self.assertIsNotNone(seen[1])

    def test_down_until_a_connection_has_been_steady(self):
        f = self.feed([OSError("reset"), ], [lambda: None, F.WSClosed("x")])
        s, naps = f.markets, []

        def nap(secs):
            naps.append(secs)
            if len(naps) == 1:
                self.assertIsNotNone(s.down_since)
                mock.patch.object(F, "STEADY_S", 0.0).start()            # the next one is steady at once
            else:
                s.stop()
        self.addCleanup(mock.patch.stopall)
        with mock.patch.object(F.time, "sleep", nap):
            s.run()
        self.assertEqual((s.drops, naps), (2, [1.0, 1.0]))               # steady in between: the wait starts over
        self.assertIsNotNone(s.down_since)
        self.assertEqual([m.split()[2] for m in self.logged], ["dropped:", "is", "dropped:"])
        self.assertNotIn(HEADER, "".join(self.logged))


class TestLanes(FeedCase):
    """Jack 2027-01-01: "Remove market limit". A connection takes 10 subscriptions of 100 markets."""
    MANY = [f"m{i:04d}" for i in range(3500)]

    def test_past_a_thousand_markets_the_books_come_over_a_second_connection(self):
        f = self.feed([], [])
        f.set_markets(self.MANY[:1250])
        self.assertEqual(len(f.lanes), 2)
        for lane in f.lanes:
            self.play(lane.stream)
        self.assertEqual([[len(x) for x in self.asked(s)] for s in self.socks], [[100] * 10, [100, 100, 50]])
        self.assertIs(f.lane(self.MANY[0]), f.markets)
        self.assertIs(f.lane(self.MANY[1249]), f.lanes[1].stream)
        self.assertEqual(f.status()["markets"]["connections"], 2)

    def test_what_a_ranking_adds_goes_where_a_subscription_is_left(self):
        base, seen = self.MANY[:900], []
        f = self.feed([lambda: f.set_markets(base + [A]), lambda: f.set_markets(base + [A, B]), lambda: seen.append(len(f.lanes))], [])
        f.set_markets(base)
        self.play(f.markets)
        self.assertEqual([len(x) for x in self.asked(self.socks[0])], [100] * 9 + [1])       # the tenth took A
        self.assertEqual(seen, [2])                                       # and B opened a connection of its own,
        self.play(f.lanes[1].stream)
        self.assertEqual(self.asked(self.socks[1]), [[B]])                # so the 900 kept theirs

    def test_with_none_left_the_smallest_connects_again(self):
        base = self.MANY[:5]
        used = lambda lane: setattr(lane, "subs", F.SUBS_MAX)
        f = self.feed([lambda: used(f.lanes[0]), lambda: f.set_markets(base + [A])],
                      [lambda: used(f.lanes[1]), lambda: f.set_markets(base + [A, B])], [])
        f.set_markets(base)
        self.play(f.markets)
        f.markets.conn = object()                                         # still connected, all ten used
        self.assertEqual(len(f.lanes), 2)
        with self.assertRaisesRegex(F.WSClosed, "no subscription left"):
            f.lanes[1].stream._session()
        self.assertEqual(len(f.lanes), 2)                                 # one spare, not one a ranking
        self.play(f.lanes[1].stream)
        self.assertEqual([self.asked(s) for s in self.socks], [[base], [[A]], [[A, B]]])

    def test_a_book_is_served_by_its_own_connection(self):
        seen, last = [], self.MANY[1000]
        f = self.feed([{"marketData": md(last)}, lambda: seen.append((f.book(last), f.book(self.MANY[0]), f.alive()))])
        f.set_markets(self.MANY[:1001])
        self.play(f.lanes[1].stream)
        self.assertEqual((seen[0][0]["marketSlug"], seen[0][1:]), (last, (None, False)))
        self.assertIsNone(f.book(last))                                   # its connection is gone

    def test_a_connection_with_nothing_to_carry_is_closed(self):
        f = self.feed([{"marketData": md(self.MANY[1000])}])
        f.set_markets(self.MANY[:1001])
        spare = f.lanes[1]
        self.play(spare.stream)
        f.set_markets(self.MANY[:10])
        self.assertEqual((len(f.lanes), spare.closed, spare.stream._end, self.MANY[1000] in f.books), (1, True, True, False))
        self.assertIs(f.lanes[0].stream, f.markets)

    def test_what_three_connections_cannot_carry_is_read_from_rest(self):
        f = self.feed()
        f.set_markets(self.MANY)
        f.set_markets(self.MANY)
        self.assertEqual(([len(lane.want) for lane in f.lanes], len(self.logged)), ([1000] * 3, 1))
        self.assertIn("500 markets fit on no stream connection", self.logged[0])
        self.assertIsNone(f.book(self.MANY[-1]))

    def test_a_market_back_on_the_list_stays_where_it_is_subscribed(self):
        base = self.MANY[:900]
        f = self.feed([lambda: f.set_markets(base), lambda: f.set_markets(base + [A]), lambda: f.set_markets(base + [A, B])])
        f.set_markets(base + [A])
        self.play(f.markets)
        self.assertEqual([len(x) for x in self.asked(self.socks[0])], [100] * 9 + [1])       # A once, B never here
        self.assertIs(f.lane(A), f.markets)
        self.assertIsNot(f.lane(B), f.markets)


class TestWake(FeedCase):
    def test_our_fills_wake_the_bot_and_nothing_else_does(self):
        f = self.feed([execution("NEW"), execution("CANCELED"), lambda: self.assertFalse(f.woke.is_set()),
                       {"heartbeat": {}}, execution("PARTIAL_FILL")])
        self.play(f.fills)
        self.assertEqual((f.woke.is_set(), f.why), (True, "fill"))
        self.assertEqual(self.socks[0].sent[0]["subscribe"]["subscriptionType"], "SUBSCRIPTION_TYPE_ORDER")

    def test_a_book_the_bot_should_look_at(self):
        f = self.feed([{"marketData": md(A)}, lambda: self.assertFalse(f.woke.is_set()), {"marketData": md(A, 45, 47)}],
                      look=lambda slug, md: "jump" if md["bids"][0]["px"]["value"] == "0.45" else "")
        self.play(f.markets)
        self.assertEqual((f.woke.is_set(), f.why), (True, "jump"))


class Kalshi:
    """What the alarm uses of kalshi_ws.KalshiFeed."""

    def __init__(self):
        self.books, self.changed, self.want, self.calls = {}, set(), set(), []
        self.event_flag, self.stats = F.threading.Event(), {"disconnects": 2}

    def put(self, ticker, bid, ask, size=50.0, **more):
        """A book with this top; `more` = other (price, contracts) levels, by side."""
        yes, no = {0.01: 500.0, bid: size}, {0.01: 500.0, round(1 - ask, 4): size}
        yes.update(more.get("yes", ()))
        no.update(more.get("no", ()))
        self.books[ticker] = (yes, no)
        self.changed.add(ticker)

    def set_markets(self, tickers):
        self.want = set(tickers)

    def drain(self):
        changed, self.changed = self.changed, set()
        return changed, [], 0

    def book_levels(self, ticker):
        return self.books.get(ticker)

    def ready(self, tickers):
        return sum(t in self.books for t in tickers)

    def start(self):
        self.calls.append("start")

    def stop(self):
        self.calls.append("stop")


class TestKalshiStream(unittest.TestCase):
    def setUp(self):
        self.woke, self.logged, self.k = [], [], Kalshi()
        self.s = F.KalshiStream(self.woke.append, self.logged.append, self.k)
        self.k.put("D", 0.55, 0.57)
        self.s.watch(["D", "R"], {"D": 0.56})

    def rings(self):
        """How often a turn called the next pass."""
        self.woke.clear()
        self.s.turn()
        self.assertEqual(set(self.woke) - {"kalshi"}, set())
        return len(self.woke)

    def test_a_move_calls_once_and_the_next_cent_again(self):
        self.assertEqual((self.rings(), self.k.want), (0, {"D", "R"}))
        self.k.put("D", 0.56, 0.57)                                      # half a cent
        self.assertEqual(self.rings(), 0)
        self.k.put("D", 0.56, 0.58)
        self.assertEqual((self.rings(), self.rings()), (1, 0))
        self.k.put("D", 0.56, 0.58, size=70)                             # the same price again
        self.assertEqual(self.rings(), 0)
        self.k.put("D", 0.57, 0.59)
        self.assertEqual(self.rings(), 1)
        self.s.watch(["D", "R"], {"D": 0.58})                            # a pass has priced from it
        self.assertEqual((self.rings(), self.s.calls), (0, 2))
        self.k.put("D", 0.55, 0.57)
        self.assertEqual(self.rings(), 1)

    def test_a_move_during_the_pass_is_not_lost(self):
        self.k.put("D", 0.60, 0.62)
        self.s.watch(["D"], {})                                          # before that pass had a fair for it
        self.assertEqual(self.rings(), 0)
        self.s.watch(["D"], {"D": 0.56})                                 # it priced from an older book
        self.assertEqual(self.rings(), 1)

    def test_one_contract_moves_nothing_and_an_empty_side_does(self):
        self.k.put("D", 0.55, 0.57, yes={0.56: 9.0}.items(), no={0.99: 1.0}.items())
        self.assertEqual(self.rings(), 0)
        self.k.put("D", 0.55, 0.57, size=9.0)                            # what is left lies at 1c and 99c
        self.assertEqual(self.rings(), 1)
        self.k.books["D"] = ({0.55: 50.0}, {})
        self.k.changed.add("D")
        self.assertEqual(self.rings(), 1)

    def test_what_it_does_not_know_it_leaves_alone(self):
        self.rings()
        self.k.put("R", 0.10, 0.12)                                      # watched, without a fair
        self.k.put("X", 0.10, 0.12)
        self.assertEqual(self.rings(), 0)
        del self.k.books["D"]                                            # disconnected
        self.s.watch(["D"], {"D": 0.20})
        self.assertEqual(self.rings(), 0)

    def test_down_is_half_the_books_missing(self):
        self.assertIsNotNone(self.s.down_since)                          # until the first books are there
        self.rings()
        self.assertIsNone(self.s.down_since)
        self.assertEqual(self.s.status(), {"down_since": None, "drops": 2, "calls": 0, "markets": 2, "ready": 1})
        self.k.books.clear()
        self.rings()
        since = self.s.down_since
        self.rings()
        self.assertEqual(self.s.down_since, since)
        self.assertAlmostEqual(since, time.time(), delta=5)
        self.s.watch([], {})                                             # switched off is not down
        self.assertEqual((self.rings(), self.s.down_since), (0, None))

    def test_an_alarm_that_breaks_goes_on(self):
        left = [ValueError("x"), ValueError("x"), None, ValueError("x")]

        def turn():
            if len(left) == 1:
                self.s._end = True
            e = left.pop(0)
            if e:
                raise e
        with mock.patch.object(self.s, "turn", turn), mock.patch.object(F, "TURN_S", 0.0), mock.patch.object(F, "GATHER_S", 0.0):
            self.s.start()
            self.s.join(10)
        self.assertEqual((self.logged, self.k.calls), (["Kalshi's stream: ValueError('x')"] * 2, ["start"]))
        self.s.stop()
        self.assertEqual(self.k.calls, ["start", "stop"])

    def test_it_signs_with_the_clients_own_key(self):
        client = mock.Mock(key_id="K1", sign_pss_text=lambda text: "signed " + text)
        with mock.patch("kalshi_reads.signed_client", return_value=client), mock.patch.object(F, "KalshiFeed") as feed, \
                mock.patch.object(F.time, "time", return_value=5.0):
            F.kalshi_feed(self.logged.append)
            (url, headers), kw = feed.call_args
            self.assertEqual(headers(), {"KALSHI-ACCESS-KEY": "K1", "KALSHI-ACCESS-TIMESTAMP": "5000",
                                         "KALSHI-ACCESS-SIGNATURE": "signed 5000GET/trade-api/ws/v2"})
        self.assertEqual((url, kw["want_fills"], kw["want_order_groups"]),
                         ("wss://api.elections.kalshi.com/trade-api/ws/v2", False, False))


class _Stream:
    """What the bot uses of the feed."""

    def __init__(self, books=()):
        self.books, self.markets, self.want, self.resets, self.up = dict(books), self, set(), 0, True
        self.woke, self.why, self.down_since = F.threading.Event(), "", None

    def alive(self):
        return self.up

    def lane(self, slug):
        return self

    def nudge(self, why):
        self.why = why
        self.woke.set()

    def again(self):
        self.resets += 1

    def book(self, slug):
        return self.books.get(slug) if self.up else None

    def set_markets(self, slugs):
        self.want = set(slugs)

    def status(self):
        return {"markets": {"down_since": None, "drops": 0}}


class TestOldBooks(live.LiveCase):
    """REST's book can be from before our own orders (12/29: 34 of 71 cancels were requotes)."""

    def quoting(self, qty, now):
        bot = self.bot([A])
        self.x.books[A] = md(A, at=now, qty=qty)
        bot.cycle()
        self.assertEqual(self.sides(bot, A), {"bid", "ask"})
        return bot

    def test_a_book_from_before_our_order_is_all_somebody_elses(self):
        bot = self.quoting(55, time.time() - 20)
        bot.cycle()                                                      # still the old book: 55 less our 50 would leave 5
        self.assertEqual(self.x.cancelled, [])
        self.x.books[A] = md(A, qty=105)                                 # now with ours in it
        bot.cycle()
        self.assertEqual((self.x.cancelled, bot.tops[A][0][0]), ([], (40 * live.C, 55.0)))

    def test_a_book_from_before_our_cancel_still_has_it(self):
        bot = self.quoting(900, time.time() - 20)
        placed = time.time()
        old = md(A, at=placed + 1, qty=950)
        with mock.patch.object(pm.time, "time", lambda: placed + 10):
            bot.cancel_market(A, "test")
        self.assertEqual(bot.others(A, old)[0][0], (40 * live.C, 900.0))
        self.assertEqual(bot.others(A, md(A, at=placed + 12))[0][0], (40 * live.C, 900.0))
        with mock.patch.object(pm.time, "time", lambda: placed + 10 + pm.GONE_KEEP_S):
            bot._left([], pm.time.time())
        self.assertEqual(bot.gone, [])

    def test_a_held_side_and_a_full_stop_are_remembered_too(self):
        bot = self.quoting(900, time.time() - 20)
        bot.cooldown[(A, "bid")] = time.time() + 60
        bot._holds_n = -1
        bot.cancel_held()
        bot.cancel_everything("test")
        self.assertEqual({o.side for o, _ in bot.gone}, {"bid", "ask"})

    def test_a_book_without_a_time_is_read_as_before(self):
        bot = self.bot([A])
        bot.cycle()
        plain = live.book(40, 42)
        self.assertEqual(bot.others(A, plain)[0][0], (40 * live.C, 850.0))


class TestReads(live.LiveCase):
    def streaming(self, **books):
        bot = self.bot([A, B])
        self.x.books[A] = md(A, at=time.time() - 300)                    # our order is the last change we know of
        bot.cycle()                                                      # ranked and placed over REST
        now = time.time() + 2
        bot.feed = _Stream({A: md(A, at=now), B: md(B, at=now)})
        self.x.reads.clear()
        return bot

    def test_the_stream_first_and_rest_behind_it(self):
        bot = self.streaming()
        bot.cycle()
        self.assertEqual((self.x.reads, bot.feed.want), ([], {A, B}))
        del bot.feed.books[B]
        bot.cycle()
        self.assertEqual(self.x.reads, [B])
        bot.feed.up = False
        bot.cycle()
        self.assertEqual(sorted(self.x.reads), [A, B, B])

    def test_a_stream_that_missed_our_order(self):
        bot = self.streaming()
        bot.feed.books[A] = md(A, at=time.time() - 300)
        bot.cycle()
        self.assertEqual((bot.feed.resets, self.x.reads), (0, []))       # it may still be on its way
        bot.changed[A] -= pm.STREAM_LATE_S + 1
        self.x.books[A] = md(A, at=bot.changed[A])                       # REST has it
        bot.cycle()
        self.assertEqual((bot.feed.resets, self.x.reads), (1, [A]))
        bot.cycle()
        self.assertEqual(bot.feed.resets, 1)                             # one new connection for it, not one a pass

    def test_a_young_connection_is_left_alone(self):
        bot = self.streaming()
        bot.feed.books[A], self.x.books[A] = md(A, 40, 42, at=time.time() - 300), md(A, 45, 47, at=time.time() - 60)
        bot.changed[A] = time.time() - 60
        bot.feed.down_since = time.time() - 5
        for n in (1, 2):
            self.assertIs(bot.read_book(A), self.x.books[A])             # REST's for it, until the connection has lasted
            self.assertEqual((bot.feed.resets, len(self.x.reads)), (0, n))
        bot.feed.down_since = None
        bot.read_book(A)
        self.assertEqual(bot.feed.resets, 1)

    def test_a_change_no_book_shows(self):
        """1/01: where neither the stream nor REST ever shows it, no new connection helps."""
        bot = self.streaming()
        t = time.time()
        bot.feed.books[A] = self.x.books[A] = md(A, at=t - 300)
        for ago, reads in ((pm.STREAM_LATE_S - 2, 0), (pm.REST_OLD_S - 2, 1), (pm.REST_OLD_S + 1, 1), (None, 0)):
            self.x.reads.clear()
            if ago is not None:
                bot.changed[A] = t - ago
            self.assertIs(bot.read_book(A), bot.feed.books[A])
            self.assertEqual((bot.feed.resets, len(self.x.reads)), (0, reads), ago)      # then it is forgotten

    def test_a_stream_that_missed_somebody_elses(self):
        bot = self.streaming()
        bot.feed.books[A] = md(A, at=time.time() - 300)
        bot.changed.clear()
        self.x.books[A] = md(A, 45, 47, at=time.time() - 60)             # REST has a newer one
        got = bot.fetch_books([A, B])
        self.assertEqual((bot.feed.resets, pm.parse_book(got[A][1])[0][0][0]), (1, 45 * live.C))
        self.assertIs(got[B][1], bot.feed.books[B])                      # what we quote is ranked on the newer book

    def test_status(self):
        bot = self.streaming()
        bot.early["fill"] += 1
        bot.write_status()
        with open(os.path.join(bot.dir, "status.json"), encoding="utf-8") as f:
            st = json.load(f)
        self.assertEqual((st["stream"]["markets"]["drops"], st["early"]), (0, {"fill": 1}))


class TestEarlyPass(live.LiveCase):
    def test_what_should_not_wait(self):
        bot = self.bot([A])
        self.assertEqual(bot.look(A, md(A, 50, 52)), "")                 # nothing to compare with yet
        bot.cycle()
        now = time.time() + 2
        for want, book in (("", md(A, at=now)), ("", md(A, 41, 43, at=now)), ("jump", md(A, 42, 44, at=now)),
                           ("jump", md(A, 38, 40, at=now)), ("", md(A, at=now, shares=19)), ("burst", md(A, at=now, shares=20))):
            self.assertEqual(bot.look(A, book), want)
        self.assertEqual(bot.look(B, md(B, 60, 62)), "")
        tapes, tops = dict(bot.tapes), dict(bot.tops)
        bot.look(A, md(A, 45, 47, shares=500))
        self.assertEqual((bot.tapes, bot.tops), (tapes, tops))           # the burst and bait rules count from the last pass

    def test_the_wait_ends_early_but_not_too_early(self):
        bot = self.bot([A])
        bot.feed = _Stream()
        bot.feed.why = "fill"

        def waited():
            t = time.time()
            bot._wait(t + 0.6, t)
            return time.time() - t
        with mock.patch.object(pm, "EARLY_S", 0.2):
            bot.feed.woke.set()
            self.assertGreaterEqual(waited(), 0.55)                      # nothing rests
            bot.cycle()
            self.assertTrue(0.15 <= waited() < 0.5)
            bot.feed.woke.clear()
            self.assertGreaterEqual(waited(), 0.55)
        self.assertEqual(bot.early, {"fill": 1})

    def test_only_the_live_loop_opens_the_streams(self):
        made, alarms = [], []

        class Feed(_Stream):
            def __init__(self, sign, look, log):
                super().__init__()
                made.append(self)

            def start(self):
                pass

            def stop(self):
                self.stopped = True

        class Alarm:
            def __init__(self, nudge, log):
                alarms.append(self)
                if self.broken:
                    raise ValueError("no key here")

            def start(self):
                alarms.append("started")

            def status(self):
                return {"down_since": None, "drops": 0, "calls": 3}

        def stop_after_one(bot):
            def wait(due, start):
                raise KeyboardInterrupt
            return mock.patch.object(bot, "_wait", wait)
        for name, is_live, once, off, want in (("live", True, False, False, 1), ("off", True, False, True, 0),
                                               ("once", True, True, False, 0), ("paper", False, False, False, 0),
                                               ("no Kalshi", True, False, False, 1)):
            made.clear()
            alarms.clear()
            Alarm.broken = name == "no Kalshi"
            bot = self.bot([A], root=tempfile.mkdtemp(), live=is_live)
            self.x.sign_headers = lambda method, path: {}
            if off:
                open(os.path.join(bot.dir, "NO_STREAM"), "w").close()
            with mock.patch.object(pm.polymarket_feed, "PolymarketFeed", Feed), stop_after_one(bot), \
                    mock.patch.object(pm.polymarket_feed, "KalshiStream", Alarm), mock.patch.object(bot, "_watchdog"):
                bot.run(once=once)
            self.assertEqual(len(made), want, name)
            self.assertTrue(all(f.stopped for f in made))
            self.assertEqual("started" in alarms, name == "live")
            self.assertEqual((bot.cycles, (bot._stream_status() or {}).get("kalshi", {}).get("calls")),
                             (1, 3 if name == "live" else None))


if __name__ == "__main__":
    unittest.main()
