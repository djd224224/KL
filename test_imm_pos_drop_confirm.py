"""A POSITION IS DROPPED ONLY ON A SECOND READ, AND TAKEN BACK (Jack 2027-01-01: "Yes", to "make the
bot require the flat read twice before dropping a position, and take back a dropped position when the
account shows it again"). On the evening of 12/31 one paged read of the account's positions left out
the five held markets of one Democratic-primary event; the settle loop dropped all five from the own
book as offset by hand, the account still held them, and the event's fifteen markets stood off as
"manual" until someone looked. No network: the client is a stub, and every position here is made up."""
import imm_test_sandbox  # never the live run-logs, however the tests run: BEFORE any KL import
imm_test_sandbox.install()
import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

import incentive_mm as imm
imm_test_sandbox.install(imm)
import imm_dashboard

BOT_LOG = imm.log                          # the tests put their own in its place
A, B, C = "KXDPRESPRIMARY-28ZZ-AAA", "KXDPRESPRIMARY-28ZZ-BBB", "KXDPRESPRIMARY-28ZZ-CCC"


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


class _Client:
    """Kalshi as the bot's client shows it: a market read, and one market's position read alone."""

    def __init__(self):
        self.markets, self.account, self.changed = {}, {}, {}
        self.alone_reads, self.fail = [], set()

    def get_market(self, t):
        return {"market": dict(self.markets.get(t) or {"result": "", "status": "active"})}

    def get_positions(self, ticker=None, limit=None, cursor=None, settlement_status=None, **kw):
        self.alone_reads.append(ticker)
        if ticker in self.fail:
            raise RuntimeError("503")
        # the whole account comes back whatever was asked: the bot must pick its own market out
        return {"market_positions": [{"ticker": t, "position": p,
                                      "last_updated_ts": iso(self.changed.get(t, 1_000_000_000))}
                                     for t, p in self.account.items()], "cursor": ""}


class _Base(unittest.TestCase):
    def setUp(self):
        self.logs = []
        for name, val in (("log", lambda m, *a, **k: self.logs.append(str(m))),
                          ("load_snipe_book", lambda path=None: {})):
            p = mock.patch.object(imm, name, val)
            p.start()
            self.addCleanup(p.stop)
        mm = imm.IncentiveMarketMaker.__new__(imm.IncentiveMarketMaker)
        mm.tag, mm.pnl, mm.state = "[t]", imm.PnlTracker(), imm.BotState()
        mm.client = _Client()
        self.rows, self.saves = [], []
        mm._sink = lambda name, rec: self.rows.append((name, dict(rec)))
        mm._save_persist = lambda: self.saves.append(1)
        mm._event_of = lambda t: t.rsplit("-", 1)[0]
        self.mm = mm

    def hold(self, t, pos, avg):
        self.mm.pnl.pos[t], self.mm.pnl.avg[t] = pos, avg

    def later(self, t, secs=None):
        """The first sighting of `t` was `secs` ago (the hold, by default)."""
        self.mm._flat_first[t] -= imm.POS_DROP_CONFIRM_SECS + 1 if secs is None else secs

    def logged(self, text):
        return [x for x in self.logs if text in x]


class SecondRead(_Base):
    def test_the_first_read_that_leaves_a_market_out_drops_nothing(self):
        mm = self.mm
        self.hold(A, 2000.0, 20.0)
        mm.state.last_mark[A] = 18.0
        mm._settle_or_drop(A)
        self.assertEqual((mm.pnl.pos[A], mm.pnl.avg[A]), (2000.0, 20.0))
        self.assertEqual(mm.state.last_mark[A], 18.0)              # still marked: still in the loss halt
        self.assertEqual((self.rows, mm.client.alone_reads), ([], []))
        self.assertEqual(len(self.logged("kept until a second read")), 1)
        mm._settle_or_drop(A)                                       # the next cycle, inside the hold
        self.assertEqual((mm.pnl.pos[A], self.rows, mm.client.alone_reads), (2000.0, [], []))
        self.assertEqual(len(self.logged("kept until a second read")), 1)      # said once

    def test_a_second_read_that_agrees_drops_it_as_before(self):
        mm = self.mm
        self.hold(A, 2000.0, 20.0)
        mm.state.last_mark[A] = 18.0
        mm._settle_or_drop(A)
        self.later(A)
        mm._settle_or_drop(A, via="startup_reconcile")
        self.assertNotIn(A, mm.pnl.pos)
        self.assertNotIn(A, mm.pnl.avg)
        self.assertNotIn(A, mm.state.last_mark)
        self.assertEqual(mm.pnl.total_realized(), 0.0)
        [(name, row)] = self.rows
        self.assertEqual((name, row["result"], row["own_pos_at_settle"], row["own_avg_cents"], row["via"]),
                         ("settlements", "manual_offset", 2000.0, 20.0, "startup_reconcile"))
        self.assertEqual(mm.client.alone_reads, [A])               # that market, read by itself
        self.assertNotIn(A, mm._flat_first)
        self.assertTrue(self.logged("manually offset; dropping stale entry"))

    def test_the_account_holds_it_when_read_alone_so_it_stays(self):
        """The 12/31 case had the list been wrong twice: the market's own read decides."""
        mm = self.mm
        self.hold(A, 2000.0, 20.0)
        mm.client.account[A] = 2000.0
        mm._settle_or_drop(A)
        self.later(A)
        mm._settle_or_drop(A)
        self.assertEqual((mm.pnl.pos[A], self.rows), (2000.0, []))
        self.assertEqual(len(self.logged("read alone the account holds +2000.00; not a hand offset")), 1)
        mm._settle_or_drop(A)                                       # not read again every cycle
        self.assertEqual(mm.client.alone_reads, [A])

    def test_another_markets_position_in_the_answer_is_not_this_ones(self):
        mm = self.mm
        self.hold(A, 2000.0, 20.0)
        mm.client.account[B] = 700.0
        mm._settle_or_drop(A)
        self.later(A)
        mm._settle_or_drop(A)
        self.assertNotIn(A, mm.pnl.pos)

    def test_a_failed_read_keeps_the_entry_and_tries_again_a_hold_later(self):
        mm = self.mm
        self.hold(A, -500.0, 4.0)
        mm.client.fail.add(A)
        mm._settle_or_drop(A)
        self.later(A)
        mm._settle_or_drop(A)
        self.assertEqual((mm.pnl.pos[A], self.rows), (-500.0, []))
        self.assertEqual(len(self.logged("the read of that market alone failed")), 1)
        mm._settle_or_drop(A)
        self.assertEqual(mm.client.alone_reads, [A])               # inside the new hold: no read
        mm.client.fail.clear()
        self.later(A)
        mm._settle_or_drop(A)
        self.assertNotIn(A, mm.pnl.pos)

    def test_a_settled_market_is_booked_at_once_with_no_second_read(self):
        mm = self.mm
        self.hold(A, 10.0, 40.0)
        mm.client.markets[A] = {"result": "no", "status": "finalized"}
        mm._settle_or_drop(A)
        self.assertAlmostEqual(mm.pnl.realized[A], -4.0)
        self.assertAlmostEqual(mm.pnl.pos.get(A, 0.0), 0.0)
        self.assertEqual(([r["result"] for _, r in self.rows], mm.client.alone_reads), (["no"], []))

    def test_a_market_that_settles_while_waiting_is_booked_not_dropped(self):
        mm = self.mm
        self.hold(A, 10.0, 40.0)
        mm._settle_or_drop(A)
        mm.client.markets[A] = {"result": "yes", "status": "finalized"}
        mm._settle_or_drop(A)
        self.assertAlmostEqual(mm.pnl.realized[A], 6.0)
        self.assertEqual(([r["result"] for _, r in self.rows], mm._flat_first), (["yes"], {}))

    def test_the_sniper_s_book_is_netted_out_of_the_read_alone(self):
        """The list the bot trusts is the account less the sniper's book; so is this read."""
        mm = self.mm
        self.hold(A, 50.0, 30.0)
        mm.client.account[A] = -80.0                                # all of it the sniper's
        with mock.patch.object(imm, "load_snipe_book", lambda path=None: {A: -80.0}):
            self.assertEqual(mm._position_alone(A)[0], 0.0)
            mm._settle_or_drop(A)
            self.later(A)
            mm._settle_or_drop(A)
        self.assertNotIn(A, mm.pnl.pos)

    def test_off_switch_drops_on_the_first_read(self):
        mm = self.mm
        self.hold(A, 2000.0, 20.0)
        with mock.patch.object(imm, "POS_DROP_CONFIRM", False):
            mm._settle_or_drop(A)
        self.assertNotIn(A, mm.pnl.pos)
        self.assertEqual((len(self.rows), mm.client.alone_reads), (1, []))

    def test_one_bad_read_of_a_whole_event_drops_nothing(self):
        """12/31: three held markets of one event missing from one read, back on the next."""
        mm = self.mm
        book = {A: (2000.0, 20.0), B: (-500.0, 4.0), C: (900.0, 5.0)}
        for t, (pos, avg) in book.items():
            self.hold(t, pos, avg)
            mm._settle_or_drop(t)                                   # the read that left them out
        self.assertEqual(sorted(mm._flat_first), [A, B, C])
        mm._flat_first_sweep({t: pos for t, (pos, _avg) in book.items()})      # the next read has them
        self.assertEqual(mm._flat_first, {})
        self.assertEqual({t: (mm.pnl.pos[t], mm.pnl.avg[t]) for t in book}, book)
        self.assertEqual((self.rows, mm.client.alone_reads), ([], []))
        self.assertEqual(len(self.logged("back on the account's list")), 3)

    def test_the_sweep_forgets_a_market_the_book_no_longer_holds_and_keeps_the_rest(self):
        mm = self.mm
        self.hold(A, 2000.0, 20.0)
        self.hold(B, 0.0, 0.0)
        mm._flat_first = {A: 1.0, B: 2.0}
        mm._flat_first_sweep({})
        self.assertEqual(mm._flat_first, {A: 1.0})                  # A still off the list: still waiting
        self.assertEqual(self.logs, [])


class TakeBack(_Base):
    NOW = 1_800_000_000.0
    DROP = NOW - 7 * 3600                                           # dropped seven hours ago

    def setUp(self):
        super().setUp()
        self.mm._offset_drops = {A: {"pos": 2000.0, "avg": 20.0, "ts": self.DROP}}
        self.mm.client.account[A] = 2000.0
        self.mm.client.changed[A] = self.DROP - 20 * 86400          # Kalshi's row: unchanged for weeks

    def run_it(self, positions, now=None):
        self.mm._offset_takeback(positions, self.NOW if now is None else now)

    def test_a_drop_the_account_never_made_is_booked_back(self):
        mm = self.mm
        self.run_it({A: 2000.0})
        self.assertEqual((mm.pnl.pos[A], mm.pnl.avg[A]), (2000.0, 20.0))
        self.assertEqual(mm.pnl.total_realized(), 0.0)
        self.assertEqual(mm.state.prev_pos[A], 2000.0)              # not a sweep to the fill tripwires
        self.assertEqual((mm._offset_drops, len(self.saves)), ({}, 1))
        [line] = self.logged("own-book take-back")
        self.assertIn("never left the account", line)
        self.assertLess(abs(2000.0 - mm.pnl.pos[A]), imm.MANUAL_STANDOFF_CONTRACTS)   # standoff clears
        self.run_it({A: 2000.0}, self.NOW + 3600)                   # once
        self.assertEqual((mm.pnl.pos[A], len(self.saves)), (2000.0, 1))

    def test_the_dashboard_reads_the_bots_own_line(self):
        """Jack 2027-01-01: "Do 2" -- the page books the return from this line (read_take_backs)."""
        mm = self.mm
        mm._offset_drops = {A: {"pos": -15.5, "avg": 7.0, "ts": self.DROP},
                            B: {"pos": 2000.0, "avg": 20.25, "ts": self.DROP},
                            C: {"pos": 30.0, "avg": 5.0, "ts": self.DROP}}
        mm.pnl.on_fill(A, "yes", "buy", 120.0, 9.0)
        mm.client.account = {A: 104.5, B: 2000.0, C: 30.0}
        mm.client.changed = {A: self.DROP - 21, B: self.DROP - 86400, C: self.DROP + 3600}     # C: a hand's trade
        self.run_it(dict(mm.client.account))
        self.assertEqual(len(self.logged("own-book take-back")), 3)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            for line in self.logs:
                BOT_LOG(line)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bot.log")
            with open(path, "w", encoding="utf-8") as f:
                f.write(out.getvalue())
            rows, _end = imm_dashboard.read_take_backs(path)
        self.assertEqual(sorted((r["t"], r["pos"], r["avg"]) for r in rows), [(A, -15.5, 7.0), (B, 2000.0, 20.25)])
        self.assertLess(abs(rows[0]["ts"] - time.time()), 60)

    def test_a_short_comes_back_short(self):
        mm = self.mm
        mm._offset_drops = {A: {"pos": -500.0, "avg": 4.0, "ts": self.DROP}}
        mm.client.account[A] = -500.0
        self.run_it({A: -500.0})
        self.assertEqual((mm.pnl.pos[A], mm.pnl.avg[A], mm.pnl.total_realized()), (-500.0, 4.0, 0.0))

    def test_a_lot_the_book_traded_against_since_closes_at_its_own_average(self):
        """Dropped short 15.5 @ 7c in the same cycle a 120 lot was bought at 9c: the account holds
        104.5, and the short's part of that buy realizes as it would have had it never left."""
        mm = self.mm
        mm._offset_drops = {A: {"pos": -15.5, "avg": 7.0, "ts": self.DROP}}
        mm.pnl.on_fill(A, "yes", "buy", 120.0, 9.0)
        mm.client.account[A], mm.client.changed[A] = 104.5, self.DROP - 21
        self.run_it({A: 104.5})
        self.assertAlmostEqual(mm.pnl.pos[A], 104.5)
        self.assertAlmostEqual(mm.pnl.avg[A], 9.0)
        self.assertAlmostEqual(mm.pnl.realized[A], 15.5 * (7.0 - 9.0) / 100)

    def test_a_position_that_changed_after_the_drop_is_somebody_s_trade(self):
        mm = self.mm
        mm.client.changed[A] = self.DROP + 3600                     # bought back by hand an hour later
        self.run_it({A: 2000.0})
        self.assertNotIn(A, mm.pnl.pos)
        [line] = self.logged("NOT taken back")
        self.assertIn("changed after the drop", line)
        self.assertEqual((mm._offset_drops, self.saves), ({}, []))  # final: never asked again
        self.run_it({A: 2000.0}, self.NOW + 3600)
        self.assertEqual(mm.client.alone_reads, [A])

    def test_the_clock_slack_is_seconds_not_minutes(self):
        mm = self.mm
        mm.client.changed[A] = self.DROP + imm.POS_TAKEBACK_SLACK_SECS - 1
        self.run_it({A: 2000.0})
        self.assertEqual(mm.pnl.pos.get(A), 2000.0)
        mm2 = self.mm
        mm2.pnl, mm2._offset_drops = imm.PnlTracker(), {A: {"pos": 2000.0, "avg": 20.0, "ts": self.DROP}}
        mm2._takeback_next = {}
        mm2.client.changed[A] = self.DROP + imm.POS_TAKEBACK_SLACK_SECS + 1
        self.run_it({A: 2000.0})
        self.assertNotIn(A, mm2.pnl.pos)

    def test_no_time_on_kalshi_s_position_takes_nothing_back(self):
        mm = self.mm
        mm.client.get_positions = lambda **kw: {"market_positions": [{"ticker": A, "position": 2000.0}]}
        self.run_it({A: 2000.0})
        self.assertNotIn(A, mm.pnl.pos)
        self.assertIn("gives no time", self.logged("NOT taken back")[0])

    def test_an_account_that_does_not_hold_exactly_the_dropped_lot_is_left_alone(self):
        mm = self.mm
        for positions in ({}, {B: 2000.0}, {A: 1999.0}, {A: 2000.6}, {A: -2000.0}, {A: 300.0}):
            self.run_it(positions)
        mm.pnl.pos[A] = 40.0                                        # the book holds 40 more now
        self.run_it({A: 2000.0})
        self.assertEqual((mm.pnl.pos[A], mm.client.alone_reads, self.saves, self.logs), (40.0, [], [], []))
        self.assertIn(A, mm._offset_drops)                          # still remembered

    def test_the_list_and_the_market_must_both_say_it(self):
        mm = self.mm
        mm.client.account[A] = 1200.0                               # read alone: not the dropped lot
        self.run_it({A: 2000.0})
        self.assertNotIn(A, mm.pnl.pos)
        self.run_it({A: 2000.0}, self.NOW + 60)                     # not read again for a while
        self.assertEqual(mm.client.alone_reads, [A])
        mm.client.account[A] = 2000.0
        self.run_it({A: 2000.0}, self.NOW + imm.POS_TAKEBACK_RETRY_SECS + 1)
        self.assertEqual(mm.pnl.pos[A], 2000.0)

    def test_a_failed_read_takes_nothing_back_and_tries_later(self):
        mm = self.mm
        mm.client.fail.add(A)
        self.run_it({A: 2000.0})
        self.assertNotIn(A, mm.pnl.pos)
        self.assertEqual(len(self.logged("read failed")), 1)
        mm.client.fail.clear()
        self.run_it({A: 2000.0}, self.NOW + imm.POS_TAKEBACK_RETRY_SECS + 1)
        self.assertEqual(mm.pnl.pos[A], 2000.0)

    def test_an_old_drop_is_forgotten(self):
        mm = self.mm
        mm._offset_drops[A]["ts"] = self.NOW - imm.POS_TAKEBACK_DAYS * 86400 - 1
        self.run_it({A: 2000.0})
        self.assertEqual((mm._offset_drops, mm.client.alone_reads), ({}, []))
        self.assertNotIn(A, mm.pnl.pos)

    def test_never_raises_into_the_cycle(self):
        mm = self.mm
        mm._offset_drops = {A: {"pos": "x"}}
        self.run_it({A: 2000.0})
        self.assertEqual(len(self.logged("own-book take-back failed")), 1)

    def test_a_drop_made_this_run_is_remembered_without_the_sink(self):
        """The second read agreed, the lot was dropped -- and Kalshi's row then shows it was wrong."""
        mm = self.mm
        mm._offset_drops = None                                     # the sink not read yet
        mm._sink = lambda name, rec: None                           # analytics off
        self.hold(B, 900.0, 5.0)
        mm._settle_or_drop(B)
        mm._flat_first[B] -= imm.POS_DROP_CONFIRM_SECS + 1
        mm._settle_or_drop(B)
        self.assertNotIn(B, mm.pnl.pos)
        mm.client.account[B], mm.client.changed[B] = 900.0, time.time() - 86400
        with mock.patch.object(imm, "STATUS_DIR", tempfile.mkdtemp(prefix="imm_takeback_")):
            mm._offset_takeback({B: 900.0}, time.time() + 120)
        self.assertEqual((mm.pnl.pos[B], mm.pnl.avg[B]), (900.0, 5.0))

    def test_the_account_guard_s_measure_does_not_move(self):
        mm = self.mm
        mm._acct_paid, mm._last_trade, mm._last_trade_at, mm._acct_lasts_ready = {}, {}, {}, True
        mm.pnl.on_fill(B, "yes", "buy", 100.0, 50.0)
        mm._last_trade[B], mm._last_trade_at[B] = 40.0, time.time()
        mm.state.acct_own_real0, mm.state.acct_own_unreal0 = 0.0, -10.0
        mm.client.markets[A] = {"result": "", "status": "active", "last_price_dollars": "0.1500"}
        with mock.patch.object(imm, "account_own_allowance", lambda: 500.0), \
                mock.patch.object(imm, "last_trade_cents", lambda m: 15.0 if m.get("last_price_dollars") else None):
            before = mm._acct_own_since()
            self.run_it({A: 2000.0})
            after = mm._acct_own_since()
        self.assertEqual(mm.pnl.pos[A], 2000.0)
        self.assertAlmostEqual(mm.pnl.unrealized(mm._last_trade), -10.0 + 2000 * (15.0 - 20.0) / 100)
        self.assertIsNotNone(before)
        self.assertAlmostEqual(after, before)                       # the lot's -$100 is not a loss of today's


class DropsFromTheSink(_Base):
    NOW = 1_800_000_000.0

    def setUp(self):
        super().setUp()
        self.d = tempfile.mkdtemp(prefix="imm_takeback_")
        p = mock.patch.object(imm, "STATUS_DIR", self.d)
        p.start()
        self.addCleanup(p.stop)

    def row(self, ts, ticker, pos, avg=10.0, result="manual_offset"):
        day = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
        with open(os.path.join(self.d, f"settlements_{day}.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": datetime.fromtimestamp(ts, timezone.utc).isoformat(),
                                 "ticker": ticker, "result": result, "own_pos_at_settle": pos,
                                 "own_avg_cents": avg, "via": "settle_loop"}) + "\n")

    def test_the_newest_hand_offset_of_each_market_in_the_window(self):
        n = self.NOW
        self.row(n - 3 * 86400, A, 300.0, 2.0)
        self.row(n - 7 * 3600, A, 2000.0, 20.0)                     # the newer one wins
        self.row(n - 7 * 3600, B, -500.0, 4.0)
        self.row(n - 7 * 3600, C, 40.0, 30.0, result="no")          # a settlement is not a drop
        self.row(n - (imm.POS_TAKEBACK_DAYS + 2) * 86400, "OLD-1", 80.0)       # before the window
        self.row(n - 3600, "TINY-1", 0.4)                           # under a contract: nothing to book
        with open(os.path.join(self.d, "settlements_" + datetime.fromtimestamp(n, timezone.utc)
                               .strftime("%Y-%m-%d") + ".jsonl"), "a", encoding="utf-8") as fh:
            fh.write('{"result": "manual_offset", "ticker": "BAD-1"}\nnot json manual_offset\n')
        got = self.mm._offset_drops_load(n)
        self.assertEqual(sorted(got), [A, B])
        self.assertEqual((got[A]["pos"], got[A]["avg"], got[B]["pos"], got[B]["avg"]),
                         (2000.0, 20.0, -500.0, 4.0))
        self.assertAlmostEqual(got[A]["ts"], n - 7 * 3600)

    def test_no_sink_files_is_no_drops(self):
        self.assertEqual(self.mm._offset_drops_load(self.NOW), {})

    def test_the_next_run_takes_back_what_the_last_one_dropped(self):
        """The 12/31 drops were made by the run before this code: their sink rows bring them back."""
        mm, n = self.mm, self.NOW
        self.row(n - 7 * 3600, A, 2000.0, 20.0)
        self.row(n - 7 * 3600, B, -500.0, 4.0)
        mm.client.account.update({A: 2000.0, B: -500.0})
        mm.client.changed.update({A: n - 20 * 86400, B: n - 30 * 86400})
        self.assertIsNone(mm.__dict__.get("_offset_drops"))
        mm._offset_takeback({A: 2000.0, B: -500.0}, n)
        self.assertEqual((mm.pnl.pos[A], mm.pnl.avg[A], mm.pnl.pos[B], mm.pnl.avg[B]),
                         (2000.0, 20.0, -500.0, 4.0))
        self.assertEqual((mm._offset_drops, len(self.saves)), ({}, 1))
        # a restart reads the same rows again: the account is the own book now, nothing to add
        mm._offset_drops = None
        mm._offset_takeback({A: 2000.0, B: -500.0}, n + 600)
        self.assertEqual((mm.pnl.pos[A], mm.pnl.pos[B], len(self.saves)), (2000.0, -500.0, 1))


class WiredIn(unittest.TestCase):
    def test_the_cycle_calls_both_before_the_reconcile_and_manual_events(self):
        with open(imm.__file__, encoding="utf-8") as fh:
            src = fh.read()
        cyc = src[src.index("positions = self.fetch_positions()"):]
        i_sweep, i_take = cyc.index("self._flat_first_sweep(positions)"), cyc.index("self._offset_takeback(positions, now_ts)")
        i_rec, i_man = cyc.index("self._reconcile_orphaned_fills(positions)"), cyc.index("self.manual_events(positions)")
        self.assertLess(i_sweep, i_take)
        self.assertLess(i_take, i_rec)
        self.assertLess(i_rec, i_man)
        self.assertIn("if POS_TAKEBACK and not in_grace and self.live and not fast_only:", cyc[:i_take])

    def test_defaults(self):
        self.assertEqual((imm.POS_DROP_CONFIRM, imm.POS_TAKEBACK, imm.POS_DROP_CONFIRM_SECS,
                          imm.POS_TAKEBACK_DAYS), (True, True, 60, 7))


if __name__ == "__main__":
    unittest.main()
