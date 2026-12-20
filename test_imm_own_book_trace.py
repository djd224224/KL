"""THE OWN-BOOK TRACE (Jack 2026-12-19: "Yes, and fix the root issue for next time"). On 12/17 a
second bot (run 3cf29701) took fills the surviving bot never booked: its fills read skips an order it
did not place and moves its cursor on, and the startup reconcile looks back one hour, at
known_tickers alone. Two cities' markets read as Jack's own trading and kept all of
KXPRECIPDAYSWEEKDAYS dark for 2.8 days. The bot now traces a standing divergence itself and books the
fills of its own behind it, only when they account for the whole of it. No network: a stub client."""
import imm_test_sandbox  # never the live run-logs, however the tests run: BEFORE any KL import
imm_test_sandbox.install()
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import incentive_mm as imm
imm_test_sandbox.install(imm)

E = "KXPRECIPDAYSWEEKDAYS-01DEC26-01JUN27-"
HOU, LAX = E + "HOU", E + "LAX"
P = imm.CLIENT_ORDER_PREFIX
NOW = 1797735600.0                     # 2026-12-20 03:00Z
SINCE = 1796622660                     # 12/07 05:51Z, the oldest fill still remembered


def fill(fid, oid, ts, side, count, yes_px, ticker, action="buy"):
    return {"fill_id": fid, "order_id": oid, "ts": ts, "ticker": ticker, "side": side, "action": action,
            "count_fp": str(count), "yes_price_dollars": f"{yes_px / 100:.4f}"}


class _Client:
    """Kalshi's fills (ticker / min_ts honored, two a page) and orders ({oid: client id}; absent = 404)."""

    def __init__(self, fills, orders=None):
        self.fills, self.orders = fills, dict(orders or {})
        self.fill_reads, self.order_reads, self.boom = [], [], None

    def get_fills(self, ticker=None, min_ts=None, limit=None, cursor=None, **kw):
        self.fill_reads.append(ticker)
        if self.boom:
            raise self.boom
        rows = [dict(f) for f in self.fills if f["ticker"] == ticker and f["ts"] >= (min_ts or 0)]
        k = int(cursor or 0)
        return {"fills": rows[k:k + 2], "cursor": str(k + 2) if len(rows) > k + 2 else None}

    def get_order(self, oid):
        self.order_reads.append(oid)
        if oid not in self.orders:
            raise imm.HttpError("Not Found", 404)
        if isinstance(self.orders[oid], Exception):
            raise self.orders[oid]
        return {"order": {"order_id": oid, "client_order_id": self.orders[oid]}}


# the two markets as Kalshi lists them
REAL = [fill("f-hou-1", "o-h1", 1797511027, "no", 237.0, 40.3, HOU),
        fill("f-hou-2", "o-h2", 1797514327, "no", 227.0, 84.1, HOU),
        fill("f-lax-1", "o-l1", 1796997224, "yes", 195.96, 60.5, LAX),
        fill("f-lax-2", "o-l1", 1796997225, "yes", 22.04, 60.5, LAX),
        fill("f-lax-3", "o-l3", 1797490031, "yes", 213.0, 49.7, LAX)]


class Trace(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="imm_trace_")
        self.logs = []
        for p in (mock.patch.object(imm, "STATUS_DIR", self.d),
                  mock.patch.object(imm, "log", lambda m, *a, **k: self.logs.append(str(m))),
                  mock.patch.multiple(imm, OWN_BOOK_TRACE=True, OWN_BOOK_TRACE_HOLD_SECS=900,
                                      OWN_BOOK_TRACE_RETRY_SECS=21600, OWN_BOOK_TRACE_PER_CYCLE=3,
                                      OWN_BOOK_TRACE_LOOKUPS=25)):
            p.start()
            self.addCleanup(p.stop)
        mm = imm.IncentiveMarketMaker.__new__(imm.IncentiveMarketMaker)
        mm.tag, mm.pnl, mm.state = "[t]", imm.PnlTracker(), imm.BotState()
        mm._own_trace, mm._own_trace_orders, mm._own_trace_sink = {}, {}, {}
        self.saves, self.alerts, self.booked = [], [], []
        mm._save_persist = lambda: self.saves.append(1)
        mm.alerter = mock.Mock()
        mm.alerter.alert = lambda *a, **k: self.alerts.append((a, k))

        def book(f, now_ts, toxic=True):        # (_book_fill's own-book part; its sink row noted)
            self.booked.append((f["fill_id"], toxic))
            mm.pnl.on_fill(f["ticker"], f["side"], f["action"], float(f["count_fp"]),
                           float(f["yes_price_dollars"]) * 100)
        mm._book_fill = book
        mm.client = _Client(list(REAL), {"o-h1": f"{P}-3cf29701-a", "o-h2": f"{P}-3cf29701-b",
                                         "o-l3": f"{P}-3cf29701-c"})
        mm.pnl.on_fill(LAX, "yes", "buy", 218.0, 60.5)
        mm.state.seen_fill_ids = {"old": SINCE, "f-lax-1": 1796997224, "f-lax-2": 1796997225}
        mm.state.last_fill_ts = int(NOW) - 60
        mm.state.known_tickers = {LAX}          # (the survivor had never managed Houston)
        self.mm = mm
        self.positions = {HOU: -464.0, LAX: 431.0}

    def sink(self, rows, day="2026-12-17"):
        with open(os.path.join(self.d, f"fills_{day}.jsonl"), "a", encoding="utf-8") as fh:
            for fid, t in rows:
                fh.write(json.dumps({"fill_id": fid, "ticker": t, "run_id": "3cf29701"}) + "\n")

    def run_trace(self, at=NOW, held=True):
        if held:
            self.mm._trace_own_book(self.positions, at - 900)        # first seen
        self.mm._trace_own_book(self.positions, at)

    def own(self, t):
        return round(self.mm.pnl.pos.get(t, 0.0), 2)

    def test_the_stray_runs_fills_are_booked_and_both_markets_land_on_the_account(self):
        self.sink([("f-hou-1", HOU), ("f-hou-2", HOU), ("f-lax-3", LAX)])
        self.run_trace()
        self.assertEqual((self.own(HOU), self.own(LAX)), (-464.0, 431.0))
        self.assertAlmostEqual(self.mm.pnl.avg[LAX], (218 * 60.5 + 213 * 49.7) / 431)
        self.assertEqual(self.mm.client.order_reads, [])        # our own sink says whose they were
        self.assertEqual(self.booked, [])                       # ... and has their rows: none written twice
        self.assertEqual(self.mm.state.fills_today, 0)
        self.assertTrue({"f-hou-1", "f-hou-2", "f-lax-3"} <= set(self.mm.state.seen_fill_ids))
        self.assertIn(HOU, self.mm.state.known_tickers)
        self.assertEqual(self.mm.state.prev_pos[HOU], -464.0)   # an old fill is no sweep
        self.assertEqual(len(self.saves), 1)
        self.assertEqual((len(self.alerts), self.alerts[0][1]["urgent"]), (1, False))
        for t in (HOU, LAX):
            self.assertLess(abs(self.positions[t] - self.mm.pnl.pos[t]), imm.MANUAL_STANDOFF_CONTRACTS)
        # nothing left to do, and nothing read again
        n = len(self.mm.client.fill_reads)
        self.run_trace(NOW + 1e5)
        self.assertEqual((self.own(HOU), self.own(LAX)), (-464.0, 431.0))
        self.assertEqual(len(self.mm.client.fill_reads), n)

    def test_a_fill_no_run_logged_is_found_by_its_order_and_booked_the_full_way(self):
        """A hard kill: the order carries our prefix, no sink row exists."""
        self.run_trace()
        self.assertEqual(self.own(LAX), 431.0)
        self.assertEqual(self.booked, [("f-lax-3", False)])
        self.assertIn("o-l3", self.mm.state.our_order_ids)
        self.assertEqual(self.own(HOU), 0.0)                    # not known, not in the sink: never read
        self.assertNotIn(HOU, self.mm.client.fill_reads)

    def test_a_hand_trade_is_never_claimed(self):
        self.mm.client.orders["o-l3"] = ""                      # placed by hand: no client id
        self.run_trace()
        self.assertEqual((self.own(LAX), self.saves, self.alerts), (218.0, [], []))
        self.assertNotIn("f-lax-3", self.mm.state.seen_fill_ids)
        self.assertTrue(any("no unbooked fill on our orders" in s and "+213.00 on other orders" in s
                            for s in self.logs))
        # an order Kalshi no longer has is not shown to be ours either
        self.setUp()
        del self.mm.client.orders["o-l3"]
        self.run_trace()
        self.assertEqual(self.own(LAX), 218.0)

    def test_ours_and_a_hand_trade_together_book_only_ours(self):
        self.mm.client.fills.append(fill("jack", "o-j", 1797490500, "yes", 100.0, 50.0, LAX))
        self.mm.client.orders["o-j"] = ""
        self.positions[LAX] = 531.0
        self.run_trace()
        self.assertEqual(self.own(LAX), 431.0)                  # his 100 stay manual: the standoff holds
        self.assertGreaterEqual(abs(531.0 - self.own(LAX)), imm.MANUAL_STANDOFF_CONTRACTS)
        self.assertNotIn("jack", self.mm.state.seen_fill_ids)

    def test_a_divergence_the_fills_do_not_account_for_books_nothing(self):
        self.positions[LAX] = 500.0
        self.run_trace()
        self.assertEqual((self.own(LAX), self.saves), (218.0, []))
        self.assertNotIn("f-lax-3", self.mm.state.seen_fill_ids)
        self.assertTrue(any("do not account for it" in s and "f-lax-3" in s for s in self.logs))
        # said once a divergence, then read again only after the retry
        n = len(self.mm.client.fill_reads)
        self.mm._trace_own_book(self.positions, NOW + 60)
        self.assertEqual(len(self.mm.client.fill_reads), n)
        self.mm._trace_own_book(self.positions, NOW + 21600)
        self.assertGreater(len(self.mm.client.fill_reads), n)

    def test_it_waits_out_the_hold_and_a_moving_divergence_starts_again(self):
        self.mm._trace_own_book(self.positions, NOW)
        self.mm._trace_own_book(self.positions, NOW + 899)
        self.assertEqual(self.mm.client.fill_reads, [])
        self.mm._trace_own_book(dict(self.positions, **{LAX: 440.0}), NOW + 900)   # moved: held afresh
        self.assertEqual(self.mm.client.fill_reads, [])
        self.mm._trace_own_book({LAX: 218.0}, NOW + 950)                          # closed by itself
        self.assertEqual(self.mm._own_trace, {})

    def test_a_fill_the_next_fills_read_can_still_book_is_left_to_it(self):
        self.mm.state.last_fill_ts = 1797490031
        self.run_trace()
        self.assertEqual((self.own(LAX), self.booked), (218.0, []))
        self.assertNotIn("f-lax-3", self.mm.state.seen_fill_ids)

    def test_a_failed_read_books_nothing_and_is_tried_after_the_hold(self):
        for where in ("fills", "order"):
            with self.subTest(where):
                self.setUp()
                if where == "fills":
                    self.mm.client.boom = RuntimeError("503")
                else:
                    self.mm.client.orders["o-l3"] = imm.HttpError("Service Unavailable", 503)
                self.run_trace()
                self.assertEqual(self.own(LAX), 218.0)
                self.mm.client.boom = None
                self.mm.client.orders["o-l3"] = f"{P}-3cf29701-c"
                self.mm._trace_own_book(self.positions, NOW + 900)
                self.assertEqual(self.own(LAX), 431.0)

    def test_the_lookup_budget_finishes_over_several_cycles(self):
        for k in range(5):                      # five foreign orders, flat among themselves but for +5
            self.mm.client.fills.append(fill(f"j{k}", f"oj{k}", 1797490100 + k, "yes", 1.0, 50.0, LAX))
            self.mm.client.orders[f"oj{k}"] = "cmm-fleet"
        self.positions[LAX] = 436.0
        with mock.patch.object(imm, "OWN_BOOK_TRACE_LOOKUPS", 2):
            self.run_trace()
            self.assertEqual((self.own(LAX), len(self.mm.client.order_reads)), (218.0, 2))
            self.mm._trace_own_book(self.positions, NOW + 60)
            self.assertEqual((self.own(LAX), len(self.mm.client.order_reads)), (218.0, 4))
            self.mm._trace_own_book(self.positions, NOW + 120)
            self.assertEqual((self.own(LAX), len(self.mm.client.order_reads)), (431.0, 6))

    def test_at_most_three_markets_a_cycle(self):
        ts = [f"KXA-26DEC31-{k}" for k in range(5)]
        self.mm.state.known_tickers = set(ts)
        self.positions = {t: 10.0 for t in ts}
        self.run_trace()
        self.assertEqual(len(self.mm.client.fill_reads), 3)
        self.mm._trace_own_book(self.positions, NOW + 60)
        self.assertEqual(sorted(self.mm.client.fill_reads), ts)

    def test_no_fill_memory_or_the_switch_off_reads_nothing(self):
        self.mm.state.seen_fill_ids = {}
        self.run_trace()
        self.assertEqual(self.mm.client.fill_reads, [])
        self.mm.state.seen_fill_ids = {"old": SINCE}
        with mock.patch.object(imm, "OWN_BOOK_TRACE", False):
            self.run_trace(NOW + 5000)
        self.assertEqual(self.mm.client.fill_reads, [])

    def test_a_grown_sink_file_is_read_again_and_a_broken_row_skipped(self):
        self.sink([("a", LAX)])
        self.assertEqual(self.mm._own_sink_fills(SINCE, NOW), {"a": LAX})
        self.sink([("b", HOU)])
        with open(os.path.join(self.d, "fills_2026-12-17.jsonl"), "a", encoding="utf-8") as fh:
            fh.write('{"fill_id": "c", "tick')
        self.assertEqual(self.mm._own_sink_fills(SINCE, NOW), {"a": LAX, "b": HOU})

    def test_the_cycle_runs_it_before_the_standoff_is_judged(self):
        with open(imm.__file__, encoding="utf-8") as fh:
            src = fh.read()
        call = src.index("self._trace_own_book(positions, now_ts)      #")
        self.assertLess(call, src.index("manual_evts = self.manual_events(positions)", call))
        self.assertIn("elif self._reconciled and not in_grace and self.live and not fast_only:",
                      src[call - 200:call])
        for k in ("OWN_BOOK_TRACE", "OWN_BOOK_TRACE_HOLD_SECS", "OWN_BOOK_TRACE_RETRY_SECS"):
            self.assertIn(k, imm._CONFIG_CODE_KNOBS)
        self.assertEqual(datetime.fromtimestamp(SINCE, timezone.utc).strftime("%m-%d %H:%M"), "12-07 05:51")


if __name__ == "__main__":
    unittest.main()
