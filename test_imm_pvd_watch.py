"""imm_pvd_watch's page-row helpers (the wave dashboards)."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

os.environ.setdefault("IMM_STATUS_DIR", os.path.join(tempfile.gettempdir(), "imm_pvd_watch_test_status"))
os.makedirs(os.environ["IMM_STATUS_DIR"], exist_ok=True)

import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import imm_pvd_watch as w  # noqa: E402


class TestUnwindState(unittest.TestCase):
    """Jack 2026-11-19: "make that clear in the dashboard, what has resting positions
    already and are unwinding"."""

    def row(self, pos, bid=None, ask=None):
        rest = 300 if (bid is not None or ask is not None) else 0
        return {"pos": pos, "our_bid": bid, "our_ask": ask, "rest_ct": rest}

    def test_flat_is_blank(self):
        self.assertEqual(w.unwind_state(self.row(0, 5, 95)), "")
        self.assertEqual(w.unwind_state(self.row(0.4, 5, None)), "")

    def test_only_the_closing_order_is_unwinding(self):
        # short YES: the closing order is our bid; long YES: our ask
        self.assertEqual(w.unwind_state(self.row(-200, bid=25)), "unwinding")
        self.assertEqual(w.unwind_state(self.row(200, ask=10)), "unwinding")

    def test_the_adding_side_resting_is_holding_and_quoting(self):
        self.assertEqual(w.unwind_state(self.row(-200, bid=25, ask=26)), "holding + quoting")
        self.assertEqual(w.unwind_state(self.row(200, bid=9)), "holding + quoting")

    def test_nothing_resting(self):
        self.assertEqual(w.unwind_state(self.row(-4)), "unwinding, nothing resting")
        self.assertIn("unwinding, nothing resting", w.UNWIND_STATES)
        self.assertNotIn("holding + quoting", w.UNWIND_STATES)


def mkt(last=None, bid=None, ask=None, result="", status="active", value=None):
    """A /markets record in the V2 dollar fields (an empty bid reads 0, an empty ask 1.00)."""
    return {"last_price_dollars": f"{last / 100:.4f}" if last is not None else "0.0000",
            "yes_bid_dollars": f"{bid / 100:.4f}" if bid is not None else "0.0000",
            "yes_ask_dollars": f"{ask / 100:.4f}" if ask is not None else "1.0000",
            "result": result, "status": status,
            "settlement_value_dollars": None if value is None else f"{value / 100:.4f}"}


class TestTradingPL(unittest.TestCase):
    """Jack 2026-11-19, the w1113-fxmetals page: "the P&L looks broken"."""

    def test_a_settled_market_is_realized_at_what_it_paid(self):
        # KXUSDJPYEVENT-15NOV261950-T15600: 180 YES sold at 93c, settled YES 11/16. The page
        # showed -$10.80 OPEN at the 99c last trade; Kalshi paid -$12.60
        m = mkt(last=99, ask=None, result="yes", status="finalized", value=100)
        fx = w.fifo([(-180, 93.0)], w.mark_fn(m), w.settle_cents(m))
        self.assertAlmostEqual(fx["real"], -12.60)
        self.assertEqual((fx["open"], fx["net"], fx["cost"], fx["lots"]), (0.0, 0, 0.0, []))
        # KXGBPUSDEVENT-17NOV260930-T13550: 10 bought at 2c, settled NO
        m = mkt(last=2, result="no", status="finalized", value=0)
        fx = w.fifo([(10, 2.0)], w.mark_fn(m), w.settle_cents(m))
        self.assertAlmostEqual(fx["real"], -0.20)
        self.assertEqual(fx["cost"], 0.0)

    def test_settle_cents_follows_the_bots_settlement_rule(self):
        self.assertEqual(w.settle_cents(mkt(result="yes", status="determined")), 100.0)
        self.assertEqual(w.settle_cents(mkt(result="no")), 0.0)
        self.assertIsNone(w.settle_cents(mkt(last=40, bid=39, ask=41)))
        # a scalar pays its settlement value, once Kalshi finalizes it
        self.assertAlmostEqual(w.settle_cents(mkt(result="scalar", status="finalized", value=21.6)), 21.6)
        self.assertIsNone(w.settle_cents(mkt(result="scalar", status="determined", value=21.6)))
        # a void refunds cost: the lots close at their own price
        m = mkt(result="void", status="settled")
        self.assertEqual(w.settle_cents(m), "void")
        fx = w.fifo([(50, 30.0), (-20, 35.0)], w.mark_fn(m), w.settle_cents(m))
        self.assertAlmostEqual(fx["real"], 1.0)              # the 20 matched at 35 vs 30 only
        self.assertEqual((fx["open"], fx["net"]), (0.0, 0))

    def test_open_positions_stay_at_the_last_trade(self):
        # Kalshi values the account at the last trade (Jack 11/09: "conform to last-traded"):
        # T16150, 825 bought at 17c, last 4c on a 7 x 15 book
        fx = w.fifo([(825, 17.0)], w.mark_fn(mkt(last=4, bid=7, ask=15)))
        self.assertAlmostEqual(fx["open"], -107.25)
        self.assertEqual(fx["mark"], 4.0)
        self.assertAlmostEqual(fx["cost"], 140.25)

    def test_no_last_trade_is_never_the_mid_of_a_wide_book(self):
        # 11:53Z: T16150 read moments before its first trade (our 825 at 17c) on a 17 x 80
        # book. The plain mid, 48.5c, showed +$259.87; the bot's rule exits a long at the bid
        fx = w.fifo([(825, 17.0)], w.mark_fn(mkt(bid=17, ask=80)))
        self.assertEqual(fx["mark"], 17.0)
        self.assertAlmostEqual(fx["open"], 0.0)
        # a short exits at the ask; a narrow two-sided book marks at its mid
        self.assertEqual(w.fifo([(-100, 60.0)], w.mark_fn(mkt(bid=5, ask=70)))["mark"], 70.0)
        self.assertEqual(w.fifo([(100, 10.0)], w.mark_fn(mkt(bid=10, ask=14)))["mark"], 12.0)
        # nothing on the book, never traded: cost (the empty ask's $1.00 is no price)
        fx = w.fifo([(100, 10.0)], w.mark_fn(mkt()))
        self.assertEqual((fx["mark"], fx["open"]), (10.0, 0.0))
        # a flat market needs no mark
        self.assertIsNone(w.fifo([(100, 10.0), (-100, 12.0)], w.mark_fn(mkt()))["mark"])

    def test_the_latest_block_keeps_every_period_still_running(self):
        # 11/19 17:01Z: 439 new strikes listed on a period of their own while the 336 of the
        # 11/18 relight still ran; the block showed only the newest and read $0.02
        rows = {"old": {"period": "2026-11-13T18:01:49Z", "active": False},
                "a": {"period": "2026-11-18T19:01:20Z", "active": True},
                "b": {"period": "2026-11-19T17:01:01Z", "active": True},
                "x": {"period": "wave-1104", "active": True}}
        self.assertEqual(w.latest_periods(rows), {"2026-11-18T19:01:20Z", "2026-11-19T17:01:01Z"})
        # once every period has ended: the newest one, as before
        for r in rows.values():
            r["active"] = False
        self.assertEqual(w.latest_periods(rows), {"2026-11-19T17:01:01Z"})
        self.assertEqual(w.latest_periods({"x": {"period": "wave-1104", "active": True}}), set())

    def test_one_renewals_starts_seconds_apart_read_as_one_period(self):
        # 12/05 on 8778: KXPRESSTATE's renewal began at 23:10:46-49Z and the header read
        # "3 from 12/5, 6:10 PM ET, 32 from 12/5, 6:10 PM ET, ..." (Jack: "Yes, merge them")
        lpn = [["2026-12-05T23:10:49Z", 31], ["2026-12-02T05:00:00Z", 255], ["2026-12-04T05:00:00Z", 560],
               ["2026-12-05T23:10:46Z", 3], ["2026-12-05T23:10:47Z", 32], ["2026-12-05T23:10:48Z", 34]]
        g = w.period_groups(lpn)
        self.assertEqual([(p, n) for p, n, _ in g], [("2026-12-02T05:00:00Z", 255), ("2026-12-04T05:00:00Z", 560),
                                                     ("2026-12-05T23:10:46Z", 100)])
        self.assertEqual(g[2][2], ["2026-12-05T23:10:46Z", "2026-12-05T23:10:47Z",
                                   "2026-12-05T23:10:48Z", "2026-12-05T23:10:49Z"])
        # the window runs from the group's FIRST start: 60s joins, 61s starts a new group,
        # and a chain of starts 50s apart does not walk one group across minutes
        g = w.period_groups([["2026-12-05T23:10:00Z", 1], ["2026-12-05T23:10:50Z", 1],
                             ["2026-12-05T23:11:00Z", 1], ["2026-12-05T23:11:01Z", 1], ["2026-12-05T23:11:40Z", 1]])
        self.assertEqual([(p, n) for p, n, _ in g], [("2026-12-05T23:10:00Z", 3), ("2026-12-05T23:11:01Z", 2)])
        # a start that does not parse stays alone; nothing in, nothing out
        g = w.period_groups([["2026-12-05T23:10:00Z", 1], ["junk", 2]])
        self.assertEqual([(p, n) for p, n, _ in g], [("2026-12-05T23:10:00Z", 1), ("junk", 2)])
        self.assertEqual(w.period_groups([]), [])


class TestCreditGap(unittest.TestCase):
    """2026-12-03: the crypto page (:8783) was off 11/27 to 12/04 (dash_off.txt);
    its first read back would have credited the week at that read's rate."""

    def test_a_read_credits_the_time_since_the_last(self):
        self.assertAlmostEqual(w.credit_days(1_000_000.0, 1_000_300.0), 300 / 86400)
        self.assertAlmostEqual(w.credit_days(1_000_000.0, 1_000_000.0 + 55 * 60), 55 * 60 / 86400)

    def test_a_gap_over_two_hours_credits_nothing(self):
        self.assertEqual(w.GAP_MAX_SECS, 7200.0)
        self.assertEqual(w.credit_days(1_000_000.0, 1_000_000.0 + 7201), 0.0)
        self.assertEqual(w.credit_days(1_000_000.0, 1_000_000.0 + 6.6 * 86400), 0.0)

    def test_a_page_with_no_history_counts_from_the_go_live(self):
        g = w.GO_LIVE.timestamp()
        self.assertAlmostEqual(w.credit_days(None, g + 600), 600 / 86400)


class TestPriceBands(unittest.TestCase):
    """The 'Quotes, rewards, fills and cash by price' table's arithmetic, shared by the whole
    wave and the latest relight (Jack 2026-11-25: "need to see 'Quotes, rewards, fills and
    cash by price' section for just the relight")."""

    def band(self, bands, name):
        return next(b for b in bands if b["band"] == name)

    def test_a_fill_lands_in_the_band_of_what_it_ties_up(self):
        bs = w.new_bands()
        w.bands_fill(bs, 100, 3)          # a bid filled at 3c
        w.bands_fill(bs, 50, 100 - 96)     # an ask filled at 96c: 4c a contract
        b = self.band(bs, "2-5c")
        self.assertEqual((b["fills"], b["ct"], round(b["used"], 2)), (2, 150.0, 5.0))

    def test_open_lots_yes_at_its_price_no_at_100_minus_it(self):
        bs = w.new_bands()
        w.bands_lots(bs, [(200, 40.0), (-100, 95.0)], 50.0)
        y, n = self.band(bs, "30-50c"), self.band(bs, "2-5c")
        self.assertEqual((y["open_ct"], round(y["held"], 2), round(y["open_pl"], 2)), (200, 80.0, 20.0))
        self.assertEqual((n["open_ct"], round(n["held"], 2), round(n["open_pl"], 2)), (100, 5.0, 45.0))

    def test_rewards_split_by_each_sides_share_of_its_book(self):
        bs = w.new_bands()
        own = [("bid", 3, 300.0), ("ask", 60, 100.0)]
        # our bid is 300 of 600 on its side (50%), our ask 100 of 400 (25%): 2/3 and 1/3
        w.bands_quotes(bs, own, {"yd": 300.0, "nd": 300.0}, 1.5, 0.3)
        lo, hi = self.band(bs, "2-5c"), self.band(bs, "30-50c")
        self.assertEqual((lo["q_ct"], lo["q_n"], round(lo["rew"], 2), round(lo["rate"], 2)), (300.0, 1, 1.0, 0.2))
        self.assertEqual((hi["q_ct"], hi["q_n"], round(hi["rew"], 2), round(hi["q_usd"], 2)), (100.0, 1, 0.5, 40.0))

    def test_no_cycle_log_splits_evenly(self):
        bs = w.new_bands()
        w.bands_quotes(bs, [("bid", 10, 100.0), ("ask", 90, 100.0)], {}, 2.0, 0.0)
        self.assertEqual(round(self.band(bs, "5-15c")["rew"], 2), 2.0)   # both sides cost 10c

    def test_out_rounds_floats_only(self):
        bs = w.new_bands()
        w.bands_fill(bs, 1, 1.23456)
        b = self.band(w.bands_out(bs), "2c or under")
        self.assertEqual((b["fills"], b["used"]), (1, 0.01))

    def test_a_close_ties_up_nothing(self):
        bs = w.new_bands()
        w.bands_fill(bs, 100, 98, closing=100)     # sold YES at 2c against a long: a close
        w.bands_fill(bs, 50, 97, closing=20)       # 20 closed, 30 opened a NO at 97c
        w.bands_fill(bs, 10, 99, closing=25)       # never more closing than filled
        b = self.band(bs, "over 90c")
        self.assertEqual((b["fills"], b["ct"], b["close_fills"], b["close_ct"]), (3, 160.0, 3, 130.0))
        self.assertEqual(round(b["used"], 2), 29.1)                  # 30 x 97c
        self.assertEqual(self.band(w.bands_out(bs), "over 90c")["close_ct"], 130.0)


class TestRelightCarriedLots(unittest.TestCase):
    """Jack 2026-12-05 on the 8778 page: "shows fills over 90c this relight, is that just
    unwinding? i thought 90c+ was turned off". It was the unwind: the latest relight replayed
    each market's fills from its period's start from nothing, so selling YES at 2c against a
    long carried in from the last period read as a new NO at 98c, held at cost."""

    def test_fifo_says_what_each_fill_closed(self):
        fx = w.fifo([(50, 30.0), (-20, 35.0), (-50, 36.0)], None)
        self.assertEqual(fx["closed"], [0.0, 20.0, 30.0])
        self.assertEqual(fx["lots"], [(-20.0, 36.0)])
        self.assertEqual((fx["carried_real"], fx["carried_closed"], fx["carried_left"]), (0.0, 0.0, []))

    def test_without_carried_lots_the_numbers_are_unchanged(self):
        fx = w.fifo([(100, 10.0), (-30, 12.0), (50, 11.0)], 13.0)
        self.assertEqual((round(fx["real"], 4), round(fx["open"], 4), fx["net"], round(fx["cost"], 4)),
                         (0.6, 3.1, 120.0, 12.5))
        self.assertEqual((fx["lots"], fx["closed"]), ([(70.0, 10.0), (50.0, 11.0)], [0.0, 30.0, 0.0]))

    def test_a_close_of_a_carried_long_is_not_a_new_position(self):
        pre, cur = [(1119.0, 3.0)], [(-1119.0, 2.0)]
        old = w.fifo(cur, 2.0)                       # from nothing: a phantom NO at 98c
        self.assertEqual((old["net"], round(old["cost"], 2)), (-1119.0, 1096.62))
        fx = w.relight_fx(pre, cur, 2.0)
        self.assertEqual((fx["lots"], fx["net"], fx["cost"], fx["open"], fx["real"]), ([], 0, 0.0, 0.0, 0.0))
        self.assertEqual(fx["closed"], [1119.0])
        self.assertEqual((fx["carried_closed"], round(fx["carried_real"], 2), fx["carried_left"]),
                         (1119.0, -11.19, []))
        bs = w.new_bands()
        for (q, px), c in zip(cur, fx["closed"]):
            w.bands_fill(bs, abs(q), px if q > 0 else 100 - px, c)
        w.bands_lots(bs, fx["lots"], fx["mark"])
        b = next(b for b in bs if b["band"] == "over 90c")
        self.assertEqual((b["fills"], b["close_fills"], b["ct"], b["close_ct"], b["used"], b["open_ct"], b["held"]),
                         (1, 1, 1119.0, 1119.0, 0.0, 0.0, 0.0))

    def test_a_flip_closes_the_carried_lot_then_opens_its_own(self):
        fx = w.relight_fx([(100, 5.0)], [(-150, 3.0)], 4.0)
        self.assertEqual((fx["closed"], fx["lots"]), ([100.0], [(-50.0, 3.0)]))
        self.assertEqual((round(fx["carried_real"], 2), round(fx["cost"], 2), round(fx["open"], 2)), (-2.0, 48.5, -0.5))

    def test_the_carried_lot_closes_first_then_the_periods_own(self):
        fx = w.relight_fx([(100, 5.0)], [(40, 6.0), (-120, 7.0)], 7.0)
        self.assertEqual(fx["closed"], [0.0, 120.0])
        self.assertEqual((fx["carried_closed"], round(fx["carried_real"], 2)), (100.0, 2.0))
        self.assertEqual((round(fx["real"], 2), fx["lots"]), (0.2, [(20.0, 6.0)]))

    def test_carried_lots_left_open_stay_out_of_the_period(self):
        fx = w.relight_fx([(100, 5.0), (-30, 6.0)], [(-20, 4.0)], 4.0)     # 70 @ 5c carried in
        self.assertEqual(fx["carried_left"], [(50.0, 5.0)])
        self.assertEqual((fx["lots"], fx["cost"], fx["open"], round(fx["carried_real"], 2)), ([], 0.0, 0.0, -0.2))

    def test_a_settled_market_settles_the_carried_lots_apart(self):
        fx = w.relight_fx([(100, 5.0)], [(50, 6.0)], None, settle=100)
        self.assertEqual((round(fx["real"], 2), round(fx["carried_real"], 2), fx["lots"], fx["carried_left"]),
                         (47.0, 95.0, [], []))
        void = w.relight_fx([(100, 5.0)], [(50, 6.0)], None, settle="void")
        self.assertEqual((void["real"], void["carried_real"], void["lots"]), (0.0, 0.0, []))


class TestCarriedFromBeforeGoLive(unittest.TestCase):
    """Jack 2026-12-05 on the 8778 page ("Yes, fix the page"): KXPRESSTATE-TX-28-R bought 675
    YES @ 68c on 11/08, before the page's 11/11 go-live; the page showed it flat and quoting to
    earn while the bot only rested its closing ask, and pvd_wave_tune judged it as an earner."""
    GO = 1794399189.0                                    # 2026-11-11T12:13:09Z

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._log_dir = w.LOG_DIR
        w.LOG_DIR = self.tmp.name
        w._pre_cache.clear()

    def tearDown(self):
        w.LOG_DIR = self._log_dir
        w._pre_cache.clear()
        self.tmp.cleanup()

    def write(self, day, rows):
        with open(os.path.join(self.tmp.name, f"fills_{day}.jsonl"), "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")

    def fill(self, t, ts, n, px, side):
        return {"ticker": t, "ts": ts, "count": n, "yes_price_cents": px, "our_book_side": side}

    def test_the_fills_before_the_go_live_carry_in_and_nothing_after(self):
        tx, ms = "KXPRESSTATE-TX-28-R", "KXPRESSTATE-MS-28-R"
        self.write("2026-11-08", [self.fill(tx, 1794104015, 675, 68.0, "bid"),
                                  self.fill("KXOTHER-1", 1794104016, 5, 50.0, "bid")])
        self.write("2026-11-11", [self.fill(ms, self.GO - 60, 100, 80.0, "ask"),     # the go-live day, before it
                                  self.fill(ms, self.GO + 60, 40, 79.0, "bid")])     # after it: bot_fills'
        self.write("2026-11-12", [self.fill(tx, self.GO + 86400, 10, 70.0, "bid")])
        self.write("bad-name", [self.fill(tx, 1, 1, 1.0, "bid")])
        pre = w.pre_golive_fills({tx, ms, "KXNONE"}, self.GO)
        self.assertEqual(pre, {tx: [(675.0, 68.0)], ms: [(-100.0, 80.0)], "KXNONE": []})
        # read once: the past days' logs are not read again for a ticker already read
        for p in os.listdir(self.tmp.name):
            os.remove(os.path.join(self.tmp.name, p))
        self.assertEqual(w.pre_golive_fills({tx}, self.GO), {tx: [(675.0, 68.0)]})

    def test_a_position_from_before_the_go_live_is_held_and_unwinding(self):
        fx = w.fifo([], 62.0, carried=w.fifo([(675.0, 68.0)], None)["lots"])
        held, cost = w.held_position(fx)
        self.assertEqual((held, round(cost, 2)), (675.0, 459.0))           # Kalshi: 675, $459 exposure
        self.assertEqual((fx["net"], fx["cost"], fx["open"], fx["real"]), (0, 0.0, 0.0, 0.0))   # not the page's trading
        row = {"pos": round(held), "rest_ct": 675, "our_bid": None, "our_ask": 62}
        self.assertEqual(w.unwind_state(row), "unwinding")
        self.assertEqual(w.unwind_state({"pos": 0, "rest_ct": 675, "our_bid": None, "our_ask": 62}), "")

    def test_its_close_is_a_close_not_a_new_short(self):
        fx = w.fifo([(-675.0, 62.0)], 62.0, carried=[(675.0, 68.0)])
        self.assertEqual((fx["closed"], fx["lots"], w.held_position(fx)), ([675.0], [], (0, 0.0)))
        self.assertEqual((fx["carried_closed"], round(fx["carried_real"], 2), fx["real"]), (675.0, -40.5, 0.0))
        part = w.fifo([(-200.0, 62.0), (50.0, 61.0)], 61.0, carried=[(675.0, 68.0)])
        held, cost = w.held_position(part)
        self.assertEqual((held, round(cost, 2)), (525.0, 353.5))           # 475 @ 68c carried + 50 @ 61c its own
        self.assertEqual((part["net"], round(part["cost"], 2)), (50.0, 30.5))
        self.assertEqual(part["carried_left"], [(475.0, 68.0)])


class PollCase(unittest.TestCase):
    """poll() itself, on a list, fills logs and a history of its own and with every read faked."""
    GO = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    STOP = "2099-01-01T05:00:00Z"
    COMBINED = False
    A, B, N = "KXDPRESPRIMARY-28AZ-A", "KXPRESSTATEPERSON-28AZ-B", "ECMOV-28NOV07-N"
    PROGS: dict = {}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.last = {self.A: 10, self.B: 20, self.N: 30}
        entry = {"stop": self.STOP, "pool_day": 10.0, "kind": "live", "size": 200, "bid_max": 50, "ask_min": 5,
                 "period_start": "2026-12-25T05:00:00Z"}
        self.put("list.json", {"markets": {self.A: dict(entry, event="KXDPRESPRIMARY-28AZ"),
                                           self.B: dict(entry, event="KXPRESSTATEPERSON-28AZ")}})
        for p in (mock.patch.multiple(
                w, LOG_DIR=self.dir, LIST_FILE=os.path.join(self.dir, "list.json"), HIST_DIR=self.dir,
                HIST_FILE=os.path.join(self.dir, "history.json"), SCAN_FILE=os.path.join(self.dir, "none.json"),
                WAVE_SERIES={"KXDPRESPRIMARY"}, WAVE_EXCLUDE=set(), COMBINED=self.COMBINED, GO_LIVE=self.GO,
                read_orders=lambda client: [], bot_est_fracs=lambda tickers, now: {},
                read_markets=lambda ts: {t: mkt(last=self.last[t]) for t in ts}),
                mock.patch.object(w.pres, "programs", lambda read, now: dict(self.PROGS))):
            p.start()
            self.addCleanup(p.stop)
        w._pre_cache.clear()
        self.addCleanup(w._pre_cache.clear)

    def put(self, name, obj):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as fh:
            json.dump(obj, fh)

    def fills(self, day, *rows):
        with open(os.path.join(self.dir, f"fills_{day}.jsonl"), "w", encoding="utf-8") as fh:
            for t, ts, n, px, side in rows:
                fh.write(json.dumps({"ticker": t, "ts": ts, "count": n, "yes_price_cents": px, "our_book_side": side}) + "\n")

    def poll(self, hist, at):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return at
        with mock.patch.object(w, "datetime", Clock):
            return w.poll(mock.Mock(get=lambda *a, **k: {}), hist)

    @staticmethod
    def rows(d):
        return {r["ticker"]: r for r in d["rows"]}


class TestShareOnExactPrices(PollCase):
    """Jack 2026-12-30: "Yes", to moving the scan and pace tools to exact prices. Where the bot has
    no fresh estimate of its own for a market, the page scores what rests itself: now on the exact
    book where the market is priced finer than a cent, as the bot does."""
    OB = {"orderbook_fp": {"yes_dollars": [["0.0630", "600"], ["0.0640", "400"]],
                           "no_dollars": [["0.9000", "2000"]]}}
    TAPER = [{"start": "0.0000", "end": "0.1000", "step": "0.0010"},
             {"start": "0.1000", "end": "0.9000", "step": "0.0100"},
             {"start": "0.9000", "end": "1.0000", "step": "0.0010"}]

    def share(self, ranges):
        order = {"ticker": self.A, "client_order_id": w.imm.CLIENT_ORDER_PREFIX + "-1", "side": "yes",
                 "action": "buy", "yes_price_dollars": "0.0630", "remaining_count_fp": "600.00"}
        with mock.patch.multiple(
                w, read_orders=lambda client: [order], read_book=lambda t: (t, self.OB),
                read_markets=lambda ts: {t: dict(mkt(last=self.last[t]), **({"price_ranges": ranges} if ranges else {}))
                                         for t in ts}):
            r = self.rows(self.poll({}, self.GO + timedelta(hours=1)))[self.A]
        self.assertEqual((r["est_src"], r["our_bid"], r["rest_ct"]), ("dash", 6, 600))
        return r["share"]

    def test_our_bid_a_tick_under_the_reference_reads_half_weight(self):
        # 600 of ours at 6.3c under a 400-lot at 6.4c: 300 of 700 on the YES side
        self.assertAlmostEqual(self.share(self.TAPER), round((300.0 / 700.0) / 2, 4))
        # a market on the penny grid: 600 of the cent's 1,000, as before
        self.assertAlmostEqual(self.share(None), round((600.0 / 1000.0) / 2, 4))
        with mock.patch.object(w.imm, "REWARD_EST_EXACT", False):       # the bot's switch off
            self.assertAlmostEqual(self.share(self.TAPER), round((600.0 / 1000.0) / 2, 4))


class TestToday(PollCase):
    """Jack 2026-12-29: "Where did I get hit today? I don't see it showing up on either"."""

    def test_the_day_starts_at_the_last_read_before_midnight_et(self):
        self.fills("2026-12-29", (self.A, self.GO.timestamp() + 60, 100, 12.0, "bid"))
        hist = {}
        eve = datetime(2026, 12, 30, 4, 55, tzinfo=timezone.utc)            # 11:55 PM ET on the 29th
        d = self.poll(hist, eve)
        # a page with no saved trading starts its day at this read, not at the go-live
        self.assertEqual((d["totals"]["day_net"], d["totals"]["trade"]), (0.0, -2.0))
        self.assertEqual(d["totals"]["day_at"], eve.timestamp())
        self.last[self.A] = 11
        self.assertEqual(self.poll(hist, eve + timedelta(minutes=4))["totals"]["day_trade"], 1.0)
        self.last[self.A] = 4
        d = self.poll(hist, eve + timedelta(minutes=9))                     # 12:04 AM ET
        self.assertEqual((d["totals"]["day_trade"], self.rows(d)[self.A]["day_net"]), (-7.0, -7.0))
        self.assertEqual(d["totals"]["day_at"], (eve + timedelta(minutes=4)).timestamp())
        self.assertEqual(d["totals"]["trade"], -8.0)

    def test_the_day_outlives_a_restart(self):
        self.fills("2026-12-29", (self.A, self.GO.timestamp() + 60, 100, 12.0, "bid"))
        t0 = datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc)
        self.poll({}, t0)
        self.last[self.A] = 5
        d = self.poll(w.load_hist(), t0 + timedelta(minutes=5))
        self.assertEqual(d["totals"]["day_trade"], -5.0)

    def test_a_page_that_went_live_today_counts_from_its_go_live(self):
        self.fills("2026-12-20", (self.A, self.GO.timestamp() + 60, 100, 12.0, "bid"))
        d = self.poll({}, self.GO + timedelta(hours=1))
        self.assertEqual((d["totals"]["day_trade"], d["totals"]["day_at"]), (-2.0, self.GO.timestamp()))

    def test_a_page_of_one_wave_is_as_it_was(self):
        d = self.poll({}, self.GO + timedelta(hours=1))
        self.assertEqual(set(self.rows(d)), {self.A})
        self.assertIsNone(d["groups"])
        self.assertEqual(d["left_out"], [])
        self.assertIsNone(d["wave"])
        self.assertEqual(w.page_html(), w.PAGE)


class TestCombinedPage(PollCase):
    """Jack 2026-12-29: "Combine the presidential market waves onto 1 dashboard (primaries, states,
    general election, etc)"."""
    COMBINED = True
    PROGS = {"ECMOV-28NOV07-N": ["2026-12-24T00:25:59Z", "2099-01-01T05:00:00Z", 15.0]}
    NOW = datetime(2026, 12, 30, 3, 0, tzinfo=timezone.utc)

    def hist(self):
        return {"last_ts": self.NOW.timestamp() - 300, "cum": {self.A: 5.0}, "pcum": {self.A: ["2026-12-25T05:00:00Z", 2.0]},
                "series": [[self.NOW.timestamp() - 300, 5.0, 0.0, 5.0, 0.0, 0.0, 5.0, 0.0]]}

    def test_the_first_read_joins_the_others_where_they_stood(self):
        self.put(w.pres.SEED_NAME, {"est": {self.B: [3.0, "2026-12-25T05:00:00Z", 1.0],
                                            self.N: [2.0, "2026-12-24T00:25:59Z", 0.5]}})
        self.fills("2026-12-29", (self.B, self.GO.timestamp() + 60, 100, 25.0, "bid"))
        hist = self.hist()
        d = self.poll(hist, self.NOW)
        r = self.rows(d)
        self.assertEqual({t: (x["est"], x["period_est"], x["trade"], x["day_net"]) for t, x in r.items()},
                         {self.A: (5.0, 2.0, 0.0, 0.0), self.B: (3.0, 1.0, -5.0, 0.0), self.N: (2.0, 0.5, 0.0, 0.0)})
        self.assertEqual((d["totals"]["est"], d["totals"]["trade"], d["totals"]["day_net"]), (10.0, -5.0, 0.0))
        self.assertEqual([g["group"] for g in d["groups"]],
                         ["Democratic primaries", "States: winning person", "General election"])
        # the chart has no step where they joined, and moves once
        moved = [10.0, -5.0, 5.0, 0.0, 0.0, 8.0, -5.0]
        self.assertEqual(d["series"][0][1:], moved)
        self.last[self.B] = 15
        d = self.poll(hist, self.NOW + timedelta(minutes=5))
        self.assertEqual((d["totals"]["est"], d["totals"]["trade"], d["totals"]["day_trade"]), (10.0, -10.0, -5.0))
        self.assertEqual(d["series"][0][1:], moved)

    def test_a_failed_first_read_does_not_count_the_seed_twice(self):
        self.put(w.pres.SEED_NAME, {"est": {self.B: [3.0, "2026-12-25T05:00:00Z", 1.0]}})
        hist = self.hist()
        with mock.patch.object(w, "read_orders", side_effect=RuntimeError("torn")):
            with self.assertRaises(RuntimeError):
                self.poll(hist, self.NOW)
        d = self.poll(hist, self.NOW)
        self.assertEqual((d["totals"]["est"], d["series"][0][1]), (8.0, 8.0))

    def test_the_waves_own_numbers_stay_apart_for_its_report(self):
        self.put(w.pres.SEED_NAME, {"est": {self.B: [3.0, None, 0.0]}})
        self.fills("2026-12-29", (self.B, self.GO.timestamp() + 60, 100, 25.0, "bid"),
                   (self.A, self.GO.timestamp() + 60, 10, 12.0, "bid"))
        own = self.poll(self.hist(), self.NOW)["wave"]
        t = own["totals"]
        self.assertEqual((t["est"], t["trade"], t["listed"], t["fills"], t["cost"]), (5.0, -0.2, 1, 1, 1.2))
        self.assertEqual(own["pace"]["active"], 1)

    def test_a_normal_path_market_shows_no_list_size_or_limits(self):
        r = self.rows(self.poll(self.hist(), self.NOW))[self.N]
        self.assertEqual((r["size"], r["bsize"], r["asize"], r["limits"]), (None, None, None, [None, None]))
        self.assertEqual((r["kind"], r["src"], r["pool"], r["active"]), ("normal", w.pres.NORMAL_SRC, 15.0, True))

    def test_a_presidential_series_in_no_group_is_named(self):
        with mock.patch.dict(w.pres._progs, unknown=["KXPRESNEWTHING"]):
            self.assertEqual(self.poll(self.hist(), self.NOW)["left_out"], ["KXPRESNEWTHING"])
        self.assertIn("Not on this page, no group yet", w.page_html())

    def test_the_page_is_named_for_it(self):
        h = w.page_html()
        self.assertIn("<h1>Presidential markets</h1>", h)
        for gone in ("Whole wave", "whole wave", "wave's last 40", "wave\\'s last 40", "Dead Books Live"):
            self.assertNotIn(gone, h)


if __name__ == "__main__":
    unittest.main()
