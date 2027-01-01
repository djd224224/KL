"""THE OLD ACCOUNT'S POSITIONS STAY IN THE CAPS (imm_old_account; Jack 2027-01-01: "Yes"):
the book the old account's bot left behind uses up the main bot's room exactly as a second
bot's book does, and each position stops counting only once it is gone from that account.
Fake clients, temp folders, no network."""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import json
import os
import random
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

import imm_limits_audit as audit
import imm_old_account as old
import imm_sibling as sib
import incentive_mm as imm
imm_test_sandbox.install(imm)
import switch_accounts as sw  # noqa: E402
import test_imm_two_accounts as two_t  # noqa: E402 -- the shipped cycle beside another book
import test_incentive_mm as tim  # noqa: E402

OLD, NEW = "c3204983-77fc-491b-99f7-136600698178", "bbbbbbbb-0000-0000-0000-000000000002"
T = two_t.T


def setUpModule():
    tim.setUpModule()


def tearDownModule():
    tim.tearDownModule()


class FakeOld:
    """The old account: /api_keys, paged positions, markets."""

    def __init__(self, pos, keys=("c2283936-1",), page=2):
        self.pos, self.keys, self.page, self.fail, self.calls = dict(pos), keys, page, False, []
        self.quotes = {}

    def get(self, path):
        self.calls.append(path)
        return {"api_keys": [{"api_key_id": k} for k in self.keys]}

    def get_positions(self, limit, cursor, settlement_status):
        self.calls.append("positions")
        if self.fail:
            raise RuntimeError("HTTP 503")
        rows, i = sorted(self.pos.items()), int(cursor or 0)
        part = rows[i:i + self.page]
        return {"market_positions": [{"ticker": t, "position": q} for t, q in part],
                "cursor": str(i + self.page) if i + self.page < len(rows) else ""}

    def get_markets(self, limit, tickers):
        self.calls.append("markets")
        return {"markets": [dict(ticker=t, **self.quotes[t]) for t in tickers.split(",") if t in self.quotes]}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm_old_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.t, self.logs = 1000.0, []

    def reader(self, client, key=NEW):
        return old.Reader(self.dir, key, self.logs.append, lambda: client, lambda: self.t)

    def save(self, pos, marks=None, folder=None):
        return old.save_book(folder or self.dir, pos, marks or {}, {"c3204983", "c2283936"}, now=5.0)

    def left(self, r):
        return {t: q for t, (q, _m) in r.book()[0].items()}


class TestStillHeld(unittest.TestCase):
    def test_settled_reduced_flipped_and_added_to(self):
        saved = {"GONE": (10, 50), "LESS": (-10, 50), "FLIPPED": (10, 50), "MORE": (10, 50), "SAME": (-3, 50)}
        now = {"LESS": -4.0, "FLIPPED": -6.0, "MORE": 900.0, "SAME": -3.0, "HAND": 50.0}
        self.assertEqual({t: q for t, (q, _) in old.still_held(saved, [now, now]).items()},
                         {"LESS": -4.0, "MORE": 10.0, "SAME": -3.0})

    def test_it_never_counts_more_than_was_saved_nor_less_than_the_fuller_read(self):
        rnd = random.Random(5)
        for _ in range(3000):
            q = rnd.choice([-1, 1]) * rnd.uniform(0.1, 500)
            r1, r2 = ({"T": rnd.uniform(-600, 600)} if rnd.random() < 0.8 else {} for _ in range(2))
            n = old.still_held({"T": (q, 50.0)}, [r1, r2]).get("T", (0.0, 0))[0]
            self.assertGreaterEqual(n * q, 0)
            self.assertLessEqual(abs(n), abs(q) + 1e-9)
            way = 1 if q > 0 else -1
            self.assertAlmostEqual(abs(n), min(abs(q), max(way * r1.get("T", 0), way * r2.get("T", 0), 0)))


class TestReader(Base):
    def test_a_position_goes_only_when_two_reads_in_a_row_agree(self):
        self.save({"A": 5, "B": -7, "C": 2})
        c = FakeOld({"A": 5, "B": -7, "C": 2})
        r = self.reader(c)
        self.assertEqual(self.left(r), {"A": 5, "B": -7, "C": 2})     # before any read: all of it
        del c.pos["B"]
        r.step()
        self.assertEqual(self.left(r), {"A": 5, "B": -7, "C": 2})
        c.fail = True
        r.step()                                                       # a failure starts the two over
        c.fail = False
        r.step()
        self.assertEqual(self.left(r), {"A": 5, "B": -7, "C": 2})
        r.step()
        self.assertEqual(self.left(r), {"A": 5, "C": 2})
        self.assertIn("3 -> 2 market(s) still count", self.logs[-1])
        c.pos["B"] = -7                                                # it was there after all
        r.step()
        self.assertEqual(self.left(r), {"A": 5, "B": -7, "C": 2})

    def test_one_read_that_lost_half_the_list_lets_nothing_go(self):
        self.save({"A": 5, "B": -7})
        c = FakeOld({"A": 5, "B": -7})
        r = self.reader(c)
        r.step(), r.step()
        full, c.pos = c.pos, {}
        r.step()
        c.pos = full
        r.step(), r.step()
        self.assertEqual(self.left(r), {"A": 5, "B": -7})

    def test_short_reads_and_other_accounts_let_nothing_go(self):
        self.save({"A": 5})
        for c in (FakeOld({f"X{i}": 1 for i in range(9)}, page=1), FakeOld({}, keys=("bbbbbbbb-2",)),
                  FakeOld({}, keys=())):
            with mock.patch.object(old, "PAGES", 3):
                r = self.reader(c)
                for _ in range(4):
                    self.assertFalse(r.step())
            self.assertEqual(self.left(r), {"A": 5})
            self.assertIn("its last count stands", self.logs[-1])
        self.assertNotIn("positions", c.calls)                         # not even read on a wrong key

    def test_a_restart_goes_on_from_the_last_count_of_the_same_book(self):
        self.save({"A": 5, "B": -7})
        c = FakeOld({"A": 5})
        r = self.reader(c)
        r.step(), r.step()
        again = self.reader(FakeOld({}))
        self.assertEqual((self.left(again), again.book()[1]), ({"A": 5}, 1000.0))
        old.save_book(self.dir, {"A": 5, "B": -7}, {}, {"c3204983"}, now=6.0)      # a later switch
        self.assertEqual(self.left(self.reader(c)), {"A": 5, "B": -7})
        with open(os.path.join(self.dir, old.HELD_FILE), "w") as f:
            f.write("{torn")
        self.assertEqual(self.left(self.reader(c)), {"A": 5, "B": -7})

    def test_all_settled_is_an_end_and_survives_a_restart(self):
        self.save({"A": 5})
        r = self.reader(FakeOld({}))
        r.step(), r.step()
        self.assertEqual(self.left(r), {})
        self.assertIn("all settled", self.logs[-1])
        self.assertFalse(self.reader(FakeOld({})).on)

    def test_marks_are_read_again_hourly(self):
        self.save({"A": 5, "B": 5, "C": 5}, {"A": 30, "B": 40, "C": 45})
        c = FakeOld({"A": 5, "B": 5, "C": 5})
        c.quotes = {"A": {"yes_bid_dollars": "0.6000", "yes_ask_dollars": "0.6400", "last_price_dollars": "0.1"},
                    "B": {"yes_bid_dollars": "0.0000", "yes_ask_dollars": "1.0000", "last_price_dollars": "0.7"}}
        r = self.reader(c)
        r.step(), r.step(), r.step()
        self.assertEqual({t: round(m, 2) for t, (_q, m) in r.book()[0].items()}, {"A": 62.0, "B": 70.0, "C": 45.0})
        self.assertEqual(c.calls.count("markets"), 1)
        self.t += 3601
        r.step()
        self.assertEqual(c.calls.count("markets"), 2)

    def test_nothing_runs_without_a_file_or_on_the_old_account_itself(self):
        self.assertFalse(self.reader(None).on)
        self.save({"A": 5})
        self.assertFalse(self.reader(None, key=OLD).on)
        self.assertFalse(self.reader(None, key="c2283936-9").on)
        self.assertTrue(self.reader(None).on)
        for bad in ('{"taken_at": 1, "keys": [], "book": {"A": ["x", 1]}}', "{", '{"book": {}}'):
            with open(os.path.join(self.dir, old.BOOK_FILE), "w") as f:
                f.write(bad)
            with self.assertRaises(ValueError):
                self.reader(None)

    def test_it_only_ever_gets(self):
        with open(old.__file__, encoding="utf-8") as f:
            src = f.read()
        for word in ("create_order", "cancel", ".post(", ".delete(", "amend", "batch"):
            self.assertNotIn(word, src)


class TestTheBot(two_t.CycleBase):
    """The shipped cycle with one bot left: the old account's book in place of a sibling's."""

    def with_old(self, pos, **kw):
        folder = tempfile.mkdtemp(dir=self.dir)
        if pos is not None:
            old.save_book(folder, pos, {t: 50.0 for t in pos}, {"c3204983"})
        was = imm.IncentiveMarketMaker.run_cycle

        def cycle(bot):
            if not getattr(bot, "_tried", False):
                bot._tried = True
                with mock.patch.object(imm, "STATUS_DIR", folder), mock.patch.object(imm, "KEY_ID", self.key), \
                        mock.patch.object(old.Reader, "start") as st:
                    bot.attach_old_account()
                self.started = st.called
            return was(bot)
        with mock.patch.object(imm.IncentiveMarketMaker, "run_cycle", cycle):
            return self.orders(registry=False, **kw)

    key = NEW

    def test_the_same_orders_as_beside_a_second_bot_with_that_book(self):
        for other in ({T: 9e5}, {T: -9e5}, {two_t.T2: 9e5}, {T: 60.0}, {T: -60.0, two_t.T2: 200.0}):
            self.assertEqual(self.with_old(other, two=True), self.orders(other=other, two=True), other)
            self.assertTrue(self.started)

    def test_a_close_of_our_own_is_not_held_back(self):
        got = self.with_old({T: 9e5}, own={T: -12.0}).get((T, "bid"), 0)
        self.assertGreater(got, 0)
        self.assertLessEqual(got, 12)

    def test_no_file_the_switch_off_or_the_old_account_itself_change_nothing(self):
        plain = self.orders(registry=False)
        self.assertEqual(self.with_old(None), plain)
        self.assertFalse(self.started)
        with mock.patch.object(imm, "SIB_POS_CAPS", False):
            self.assertEqual(self.with_old({T: 9e5}, caps=False), plain)
        self.key = OLD
        self.assertEqual(self.with_old({T: 9e5}), plain)

    def test_a_book_that_cannot_be_read_is_alerted_and_never_stops_the_bot(self):
        bot = imm.IncentiveMarketMaker(tim.FakeClient(), live=False)
        with open(os.path.join(self.dir, old.BOOK_FILE), "w") as f:
            f.write("{torn")
        with mock.patch.object(imm, "STATUS_DIR", self.dir), mock.patch.object(bot.alerter, "alert") as al:
            bot.attach_old_account()
        al.assert_called_once()
        self.assertIsNone(bot._old_acct)

    def test_beside_a_running_second_bot_its_own_book_is_the_one(self):
        old.save_book(self.dir, {T: 5}, {}, {"c3204983"})
        bot = imm.IncentiveMarketMaker(tim.FakeClient(), live=False)
        bot._sib = mock.Mock()
        with mock.patch.object(imm, "STATUS_DIR", self.dir), mock.patch.object(imm, "KEY_ID", NEW):
            bot.attach_old_account()
        self.assertIsNone(bot._old_acct)

    def test_main_attaches_it_before_the_first_cycle(self):
        with open(imm.__file__, encoding="utf-8") as f:
            src = f.read()
        i = src.index("    bot.attach_old_account()")
        self.assertLess(src.index("why = bot.attach_sibling()"), i)
        self.assertLess(i, src.index("    bot.run(once=args.once)"))


class TestTheSwitchAndTheAudit(Base):
    def test_the_switch_saves_it_the_audit_reads_it_and_the_way_back_takes_it_away(self):
        a, b = os.path.join(self.dir, "incentive-mm"), os.path.join(self.dir, "incentive-mm-b")
        os.makedirs(os.path.join(a, "mirror"))
        os.makedirs(b)
        for d, key, pos in ((a, OLD, {"A": 5.0, "B": -7.0, "FLAT": 0.0}), (b, NEW, {"N": 1.0})):
            with open(os.path.join(d, "imm_state.json"), "w") as f:
                json.dump({"account_key_id": key, "own_pos": pos, "own_avg": {"A": 20.0, "B": 30.0}}, f)
        r = sib.Registry(sib.registry_path(a), "a").open()
        r.publish_positions({"A": (5.0, 61.0)})
        r.close()
        said = []
        self.assertEqual(sw.step_bots(False, a, b, NEW, said.append), 0)
        self.assertFalse(os.path.exists(os.path.join(a, old.BOOK_FILE)))           # only says
        self.assertEqual(sw.step_bots(True, a, b, NEW, said.append), 0, said)
        self.assertIn("2 market(s) of the old account go on counting", said[-1])
        got = old.load(a)
        self.assertEqual(got["book"], {"A": (5.0, 61.0), "B": (-7.0, 30.0)})       # its mark, else its cost
        self.assertEqual(got["keys"], ["c2283936", "c3204983"])
        self.assertEqual(audit.beside_book(a), {"A": 5.0, "B": -7.0})
        with mock.patch.object(sw.time, "strftime", return_value="switch-back"):
            self.assertEqual(sw.step_bots(True, a, b, OLD, said.append), 0, said)
        self.assertEqual(audit.beside_book(a), {})
        self.assertFalse(os.path.exists(os.path.join(a, old.BOOK_FILE)))
        self.assertTrue(os.path.exists(os.path.join(b, "switch-back", old.BOOK_FILE)))

    def test_a_switch_that_fails_leaves_no_saved_book(self):
        a, b = os.path.join(self.dir, "x"), os.path.join(self.dir, "x-b")
        for d, key in ((a, OLD), (b, NEW)):
            os.makedirs(d)
            with open(os.path.join(d, "imm_state.json"), "w") as f:
                json.dump({"account_key_id": key, "own_pos": {"A": 1.0}}, f)
        with mock.patch.object(sw, "exchange", side_effect=PermissionError(13, "in use")):
            with self.assertRaises(OSError):
                sw.move_bots(a, b, os.path.join(b, "keep"))
        self.assertEqual(os.listdir(a), ["imm_state.json"])


if __name__ == "__main__":
    unittest.main()
