"""ONE-SHOT OWN-BOOK REBOOK (Jack 2026-12-18: "Trace and fix"). On 12/17 a second bot (run 3cf29701)
sold 359.46 YES of KXDPRESPRIMARY-28MI-JTAL and 113.71 of -28NM-AOC off its own asks; the bot that
survived had never placed those orders, so its fills read skipped them and its own book kept +525.42
and +300 against an account holding +165.96 and +186.29: both whole events stood off as "manual".
own_book_rebook.txt names the missed fills; the bot books them only when they are Kalshi's, unbooked,
on our orders, and land the own book on the account's position. No network: the client is a stub."""
import imm_test_sandbox  # never the live run-logs, however the tests run: BEFORE any KL import
imm_test_sandbox.install()
import os
import tempfile
import unittest
from unittest import mock

import incentive_mm as imm
imm_test_sandbox.install(imm)

MI, NM = "KXDPRESPRIMARY-28MI-JTAL", "KXDPRESPRIMARY-28NM-AOC"
P = imm.CLIENT_ORDER_PREFIX


def fill(fid, oid, ts, side, action, count, yes_px, ticker=MI):
    """A fill as the client hands it over (legacy customer view: buying NO = selling YES)."""
    return {"fill_id": fid, "order_id": oid, "ts": ts, "ticker": ticker, "side": side, "action": action,
            "count_fp": str(count), "yes_price_dollars": f"{yes_px / 100:.4f}"}


# Kalshi's fills on the two markets, 12/06-12/17 (the last of each is the stray run's)
MI_FILLS = [fill("f-mi-1", "o-mi-1", 1796592793, "yes", "buy", 525.0, 2.6),
            fill("f-mi-2", "o-mi-2", 1796751890, "no", "buy", 75.58, 1.9),
            fill("f-mi-3", "o-mi-3", 1796755937, "no", "buy", 449.0, 2.0),
            fill("f-mi-4", "o-mi-4", 1797270038, "yes", "buy", 525.0, 3.7),
            fill("f-mi-5", "o-mi-5", 1797489203, "no", "buy", 359.46, 2.7)]
NM_FILLS = [fill("f-nm-1", "o-nm-1", 1797236076, "yes", "buy", 300.0, 2.0, NM),
            fill("f-nm-2", "o-nm-2", 1797491165, "no", "buy", 113.71, 2.1, NM)]


class _Client:
    def __init__(self, fills, client_ids=None, fail=()):
        self.fills, self.fail, self.order_reads = fills, set(fail), []
        self.client_ids = {f["order_id"]: f"{P}-3cf29701-abc" for fs in fills.values() for f in fs}
        self.client_ids.update(client_ids or {})

    def get_fills(self, ticker=None, limit=None, cursor=None, **kw):
        if ticker in self.fail:
            raise RuntimeError("503")
        rows = self.fills.get(ticker, [])
        if cursor is None and len(rows) > 2:           # two pages, to walk the cursor
            return {"fills": [dict(f) for f in rows[:2]], "cursor": "p2"}
        return {"fills": [dict(f) for f in (rows[2:] if cursor == "p2" else rows)], "cursor": None}

    def get_order(self, oid):
        self.order_reads.append(oid)
        cid = self.client_ids.get(oid)
        return {"order": {"order_id": oid, "client_order_id": cid}} if cid is not None else None


class Rebook(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="imm_rebook_")
        self.path = os.path.join(self.d, "own_book_rebook.txt")
        p = mock.patch.object(imm, "OWN_BOOK_REBOOK_FILE", self.path)
        p.start()
        self.addCleanup(p.stop)
        self.logs = []
        p = mock.patch.object(imm, "log", lambda m, *a, **k: self.logs.append(str(m)))
        p.start()
        self.addCleanup(p.stop)
        mm = imm.IncentiveMarketMaker.__new__(imm.IncentiveMarketMaker)
        mm.tag, mm.pnl, mm.state = "[t]", imm.PnlTracker(), imm.BotState()
        self.saves = []
        mm._save_persist = lambda: self.saves.append(1)
        mm.client = _Client({MI: MI_FILLS, NM: NM_FILLS})
        # the surviving bot's book: everything but the stray run's two sells
        for f in MI_FILLS[:4]:
            mm.pnl.on_fill(MI, f["side"], f["action"], float(f["count_fp"]), float(f["yes_price_dollars"]) * 100)
        mm.pnl.on_fill(NM, "yes", "buy", 300.0, 2.0)
        mm.pnl.on_fill("OTHER-1", "yes", "buy", 10, 40)
        # its fill memory: the newer booked fills (the 12/06 one long pruned)
        mm.state.seen_fill_ids.update({"f-mi-2": 1796751890, "f-mi-3": 1796755937, "f-mi-4": 1797270038,
                                       "f-nm-1": 1797236076})
        self.mm = mm
        self.positions = {MI: 165.96, NM: 186.29, "OTHER-1": 10.0}

    def write(self, text):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def book(self):
        return (round(self.mm.pnl.pos.get(MI, 0.0), 2), round(self.mm.pnl.pos.get(NM, 0.0), 2))

    def test_the_two_missed_sells_are_booked_and_the_book_lands_on_the_account(self):
        mm = self.mm
        self.assertEqual(self.book(), (525.42, 300.0))
        avg_mi = mm.pnl.avg[MI]
        self.write(f"# the stray run's sells, 12/17\n{MI} f-mi-5   # 06:33Z\n\n{NM} f-nm-2\n")
        mm._apply_own_book_rebook(self.positions)
        self.assertEqual(self.book(), (165.96, 186.29))
        self.assertAlmostEqual(mm.pnl.avg[MI], avg_mi)                 # a partial close keeps the average
        self.assertAlmostEqual(mm.pnl.avg[NM], 2.0)
        self.assertAlmostEqual(mm.pnl.realized[MI] - (75.58 * (1.9 - 2.6) + 449 * (2.0 - 2.6)) / 100,
                               359.46 * (2.7 - avg_mi) / 100)
        self.assertAlmostEqual(mm.pnl.realized[NM], 113.71 * (2.1 - 2.0) / 100)
        self.assertEqual((mm.state.seen_fill_ids["f-mi-5"], mm.state.seen_fill_ids["f-nm-2"]),
                         (1797489203, 1797491165))
        self.assertEqual(dict(mm.state.our_order_ids), {})             # the stray orders are long cancelled
        self.assertAlmostEqual(mm.state.prev_pos[MI], 165.96)
        self.assertEqual(mm.pnl.pos["OTHER-1"], 10)                    # untouched
        self.assertEqual((os.path.exists(self.path), os.path.exists(self.path + ".done"), len(self.saves)),
                         (False, True, 1))
        # under the standoff line now: the market is the bot's again
        for t in (MI, NM):
            self.assertLess(abs(self.positions[t] - mm.pnl.pos[t]), imm.MANUAL_STANDOFF_CONTRACTS)
        self.assertTrue(any("own-book rebook: " + MI + " own +525.42" in s and "-> +165.96" in s for s in self.logs))
        # only the own book moved: no fills-sink row, no fill count for today
        self.assertEqual(mm.state.fills_today, 0)

    def test_a_second_run_of_the_same_file_books_nothing(self):
        self.write(f"{MI} f-mi-5\n")
        self.mm._apply_own_book_rebook(self.positions)
        self.write(f"{MI} f-mi-5\n")
        self.mm._apply_own_book_rebook(self.positions)
        self.assertEqual((self.book()[0], len(self.saves)), (165.96, 1))
        self.assertTrue(any("NOT booked: already booked: f-mi-5" in s for s in self.logs))

    def test_a_fill_kalshi_does_not_list_books_nothing(self):
        self.write(f"{MI} f-mi-5 f-nope\n")
        self.mm._apply_own_book_rebook(self.positions)
        self.assertEqual((self.book(), self.saves, "f-mi-5" in self.mm.state.seen_fill_ids), ((525.42, 300.0), [], False))
        self.assertTrue(any("Kalshi lists no fill f-nope" in s for s in self.logs))
        self.assertTrue(os.path.exists(self.path + ".done"))           # retired all the same: one shot

    def test_a_fill_on_someone_elses_order_books_nothing(self):
        # a hand trade: no client id / another prefix. The position gap is then really manual
        for cid in (None, "", "manual-1", "cmm-123"):
            self.setUp()
            self.mm.client.client_ids["o-mi-5"] = cid
            self.write(f"{MI} f-mi-5\n{NM} f-nm-2\n")
            self.mm._apply_own_book_rebook(self.positions)
            self.assertEqual(self.book(), (525.42, 186.29), cid)       # NM, on our order, still booked
            self.assertNotIn("f-mi-5", self.mm.state.seen_fill_ids)
            self.assertTrue(any("f-mi-5 is not on one of our orders" in s for s in self.logs))

    def test_an_order_the_bot_already_knows_needs_no_read(self):
        self.mm.state.our_order_ids["o-mi-5"] = 1.0
        self.mm.client.client_ids["o-mi-5"] = None
        self.write(f"{MI} f-mi-5\n")
        self.mm._apply_own_book_rebook(self.positions)
        self.assertEqual((self.book()[0], self.mm.client.order_reads), (165.96, []))

    def test_fills_that_do_not_land_on_the_account_book_nothing(self):
        mm = self.mm
        # the 12/06 buy was booked long ago and pruned from the fill memory: naming it would double it
        self.write(f"{MI} f-mi-1\n")
        mm._apply_own_book_rebook(self.positions)
        self.assertEqual((self.book()[0], self.saves), (525.42, []))
        self.assertTrue(any("would be +1050.42, the account holds +165.96" in s for s in self.logs))
        # both the stray sell and the old buy: still off the account
        self.write(f"{MI} f-mi-5 f-mi-1\n")
        mm._apply_own_book_rebook(self.positions)
        self.assertEqual((self.book()[0], self.saves, "f-mi-5" in mm.state.seen_fill_ids), (525.42, [], False))
        # the account moved since (a hand trade on top): the named fill alone no longer explains it
        self.write(f"{MI} f-mi-5\n")
        mm._apply_own_book_rebook(dict(self.positions, **{MI: 100.0}))
        self.assertEqual((self.book()[0], self.saves), (525.42, []))
        # ...and either side of the tolerance (half a contract)
        self.assertEqual(imm.OWN_BOOK_REBOOK_TOL, 0.5)
        self.write(f"{MI} f-mi-5\n")
        mm._apply_own_book_rebook(dict(self.positions, **{MI: 165.96 + 0.51}))
        self.assertEqual(self.book()[0], 525.42)
        self.write(f"{MI} f-mi-5\n")
        mm._apply_own_book_rebook(dict(self.positions, **{MI: 165.96 - 0.49}))
        self.assertEqual(self.book()[0], 165.96)

    def test_a_market_the_account_no_longer_holds(self):
        # the account is flat (no positions row): the named fills must bring the book to 0
        mm = self.mm
        mm.client.fills[NM] = NM_FILLS + [fill("f-nm-3", "o-nm-3", 1797500000, "no", "buy", 186.29, 2.2, NM)]
        mm.client.client_ids["o-nm-3"] = f"{P}-3cf29701-zzz"
        self.write(f"{NM} f-nm-3 f-nm-2\n")                             # any order: booked oldest first
        mm._apply_own_book_rebook({MI: 165.96})
        self.assertAlmostEqual(mm.pnl.pos[NM], 0.0)
        self.assertAlmostEqual(mm.pnl.realized[NM], (113.71 * 0.1 + 186.29 * 0.2) / 100)

    def test_a_failed_read_books_nothing_there_and_the_rest_goes_on(self):
        self.mm.client.fail = {MI}
        self.write(f"{MI} f-mi-5\n{NM} f-nm-2\n")
        self.mm._apply_own_book_rebook(self.positions)
        self.assertEqual((self.book(), len(self.saves)), ((525.42, 186.29), 1))
        self.assertTrue(any(MI + " failed" in s and "nothing booked" in s for s in self.logs))

    def test_lines_without_a_fill_and_repeats(self):
        self.write(f"{MI}\n{NM} f-nm-2 f-nm-2\n{NM} f-nm-2\n")
        self.mm._apply_own_book_rebook(self.positions)
        self.assertEqual(self.book(), (525.42, 186.29))
        self.assertTrue(any(MI + " names no fill id" in s for s in self.logs))

    def test_an_unreadable_file_changes_nothing(self):
        self.mm._apply_own_book_rebook(self.positions)                  # no file
        self.assertEqual((self.book(), self.saves), ((525.42, 300.0), []))

    def test_an_unparseable_fill_books_nothing(self):
        self.mm.client.fills[MI] = MI_FILLS[:4] + [dict(MI_FILLS[4], count_fp="0")]
        self.write(f"{MI} f-mi-5\n")
        self.mm._apply_own_book_rebook(self.positions)
        self.assertEqual((self.book()[0], self.saves, "f-mi-5" in self.mm.state.seen_fill_ids), (525.42, [], False))


class Wiring(unittest.TestCase):
    def test_the_file_is_in_the_status_dir_and_read_on_a_trusted_full_cycle_only(self):
        self.assertEqual(os.path.dirname(imm.OWN_BOOK_REBOOK_FILE), imm.STATUS_DIR)
        self.assertEqual(os.path.basename(imm.OWN_BOOK_REBOOK_FILE), "own_book_rebook.txt")
        with open(imm.__file__, encoding="utf-8") as fh:
            src = fh.read()
        call = src.index("self._apply_own_book_rebook(positions)")
        gate = src.rindex("if (not in_grace and self.live and not fast_only", 0, call)
        self.assertLess(call - gate, 200)
        self.assertIn("os.path.exists(OWN_BOOK_REBOOK_FILE)", src[gate:call])
        # in run_cycle after the account read, before the startup reconcile and before
        # manual_events reads the own book
        self.assertLess(call - src.rindex("positions = self.fetch_positions()", 0, call), 3000)
        self.assertLess(src.index("self._reconcile_orphaned_fills(positions)", call) - call, 1500)
        self.assertLess(src.index("manual_evts = self.manual_events(positions)", call) - call, 2500)


if __name__ == "__main__":
    unittest.main()
