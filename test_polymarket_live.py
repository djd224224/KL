"""Unit tests for polymarket_live.py and the live fair test in polymarket_imm.py
-- run: python -m unittest test_polymarket_live"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest import mock

import polymarket_imm as pm
import polymarket_live as pl
import polymarket_risk as pr
import test_polymarket_imm as base
from polymarket_us_client import PolymarketUSError

C = 100
DEM, REP = base.DEM, base.REP
FED = base.FED
CUT, HOLD, HIKE = FED + "cut25", FED + "nochng", FED + "hike25"
VAIL, VAIL2, VAIL3 = (f"skistc-vail-2098-01-15-{x}in" for x in (100, 120, 140))
VANCE, VANCE_NOM = "ewc-usp-2028-11-07-jdvan", "enwc-uspres-nom-rep-2028-jdvan"
STATES = [f"pvwc-usp-{x}-2028-11-07-dem" for x in ("pa", "tx", "ga", "az", "nv", "wi", "mi", "nc")]
book = base.book


def sided(bids, offers):
    """A book with these cents only."""
    return {"state": "MARKET_STATE_OPEN", "stats": {}, **{
        k: [{"px": {"value": f"{c / 100:.2f}"}, "qty": "900"} for c in v] for k, v in (("bids", bids), ("offers", offers))}}


def iso(ts=None):
    return datetime.fromtimestamp(ts or time.time(), timezone.utc).isoformat().replace("+00:00", "Z")


class Exchange(base._Exchange):
    """A live account: orders rest until cancelled or filled; the position list and the trade
    list can be told to lag."""

    def __init__(self, slugs):
        super().__init__(slugs)
        self.open, self.done, self.net, self.tape, self.bodies, self.cancelled = {}, {}, {}, [], [], []
        self.answer = None                # what the next creates do: a status, "lost" or "vanish"
        self.earned, self.deaf, self.n = [], 0, 0
        self.together = []                # how many orders each request for several held
        self.cash = 1150.0

    def balances(self):
        return [{"currency": "USD", "currentBalance": 1300.0, "buyingPower": self.cash, "marginRequirement": 0}]

    def positions(self):
        return {s: {"netPositionDecimal": str(q)} for s, q in self.net.items() if q}

    def open_orders(self, slugs=None):
        return [dict(o) for o in self.open.values()]

    def order(self, oid):
        return self.done.get(oid) or self.open.get(oid) or {}

    def trades(self, limit=100, cursor=None, market_slug=None):
        at = int(cursor or 0)
        more = at + limit < len(self.tape)
        return {"activities": [{"type": "ACTIVITY_TYPE_TRADE", "trade": t} for t in self.tape[at:at + limit]],
                "nextCursor": str(at + limit) if more else "", "eof": not more}

    def incentive_earnings(self, start, end):
        return self.earned

    def row(self, slug, side, px, qty):
        self.n += 1
        return {"id": f"X{self.n}", "marketSlug": slug,
                "side": "ORDER_SIDE_BUY" if side == "bid" else "ORDER_SIDE_SELL",
                "price": {"value": f"{px:.4f}"}, "quantity": qty, "leavesQuantity": qty, "createTime": iso()}

    def _take(self, body):
        self.bodies.append(body)
        side = "bid" if body["intent"] in ("ORDER_INTENT_BUY_LONG", "ORDER_INTENT_SELL_SHORT") else "ask"
        row = self.row(body["marketSlug"], side, float(body["price"]["value"]), body["quantity"])
        if self.answer == "vanish":
            self.done[row["id"]] = {**row, "state": "ORDER_STATE_REJECTED"}
        else:
            self.open[row["id"]] = row
        return row["id"]

    def create_order(self, body):
        if isinstance(self.answer, int):
            self.bodies.append(body)
            raise PolymarketUSError(self.answer, "no", "POST", "/v1/orders")
        oid = self._take(body)
        if self.answer == "lost":
            raise PolymarketUSError(0, "timed out", "POST", "/v1/orders")
        return {"id": oid}

    def create_orders(self, bodies):
        """One request: refused whole, or every order taken and answered with its id, in the order sent."""
        self.together.append(len(bodies))
        if isinstance(self.answer, int):
            raise PolymarketUSError(self.answer, "no", "POST", "/v1/orders/batched")
        ids = [self._take(body) for body in bodies]
        if self.answer == "lost":
            raise PolymarketUSError(0, "timed out", "POST", "/v1/orders/batched")
        return ids

    def cancel_order(self, oid, slug):
        self.cancel_orders([(oid, slug)])

    def cancel_orders(self, pairs):
        self.cancelled.append([oid for oid, _ in pairs])
        if self.deaf:                     # it answers, and does nothing
            self.deaf -= 1
            return
        for oid, _ in pairs:
            self.open.pop(oid, None)

    def resting(self, slug, side):
        want = "ORDER_SIDE_BUY" if side == "bid" else "ORDER_SIDE_SELL"
        return next(o for o in self.open.values() if o["marketSlug"] == slug and o["side"] == want)

    def fill(self, slug, side, qty, position=True, trade=True, rebate=0.15):
        """Our resting order there trades `qty` with a stranger."""
        o = self.resting(slug, side)
        o["leavesQuantity"] -= qty
        if not o["leavesQuantity"]:
            self.done[o["id"]] = {**self.open.pop(o["id"]), "state": "ORDER_STATE_FILLED"}
        other = self.row(slug, "ask" if side == "bid" else "bid", float(o["price"]["value"]), qty)
        self.n += 1
        row = {"id": f"T{self.n}", "state": "TRADE_STATE_NEW", "marketSlug": slug, "createTime": iso(),
               "passiveExecution": {"order": dict(o), "lastShares": str(qty), "lastPx": o["price"],
                                    "commissionNotionalCollected": {"value": str(-rebate)}},
               "aggressorExecution": {"order": other, "lastShares": str(qty), "lastPx": o["price"],
                                      "commissionNotionalCollected": {"value": "0.6"}}}
        if trade:
            self.tape.insert(0, row)
        if position:
            self.net[slug] = self.net.get(slug, 0.0) + (qty if side == "bid" else -qty)
        return row


class LiveCase(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(pm, "log"), mock.patch.object(pm, "PENDING_GRACE_S", -1.0)):
            p.start()
            self.addCleanup(p.stop)

    def bot(self, slugs, root=None, x=None, live=True, **kw):
        kw = {"budget": 1000.0, "daily_loss": 50.0, **kw}
        c = base.cfg(status_root=root or tempfile.mkdtemp(), name="fair-test", fair_gate=True, keep_state=True,
                     levels=((0, 50.0),), max_per_event=12, max_markets=100, min_period_income=0.0,
                     book_threads=4, row_s=300.0, **kw)
        self.x = x or Exchange(slugs)
        self.f = base._Fairs({s: 0.41 for s in slugs})
        return pm.PolymarketIMM(c, live=live, client=self.x, fairs=self.f)

    def rows(self, bot, name):
        return base.TestFairRun.rows(self, bot, name)

    def sides(self, bot, slug):
        return {o.side for o in bot.orders.values() if o.slug == slug}

    def ready(self, bot):
        """The pauses after a fill are over."""
        bot.risk.holds.clear()
        bot.cooldown.clear()


class TestLastTrade(LiveCase):
    def test_the_dashboards_row_has_our_mark_and_the_last_trade(self):
        bot, real = self.bot([DEM]), self.x.book
        self.x.book = lambda s: {**real(s), "stats": {"lastTradePx": {"value": "0.47"}}}
        bot.cycle()
        self.x.fill(DEM, "bid", 20)
        bot.cycle()
        bot.pnl_row()
        got = self.rows(bot, "pnl")[-1]["markets"][DEM]
        self.assertEqual(got[2:], [bot.marks[DEM] / pm.PIPS, 0.47])
        again = self.bot([DEM], root=bot.cfg.status_root, x=self.x)
        self.assertEqual(again.lasts, {DEM: bot.lasts[DEM]})


class TestFillsFromTrades(LiveCase):
    def test_a_fill_is_booked_once_at_what_was_paid(self):
        bot = self.bot([DEM])
        bot.cycle()
        self.assertEqual(self.sides(bot, DEM), {"bid", "ask"})
        self.x.fill(DEM, "bid", 20)
        bot.cycle()
        p = bot.ledger[DEM]
        self.assertEqual((p.pos, p.avg), (20.0, 40.0 * C))
        self.assertAlmostEqual(bot.equity, 0.15 + 20 * 0.01)            # marked at 41c
        self.assertEqual(self.sides(bot, DEM), {"ask"})                  # that side rests a while
        bot.cycle()
        self.assertEqual((bot.day_fills, bot.ledger[DEM].pos), (1, 20.0))
        row, = self.rows(bot, "fills")
        self.assertEqual((float(row["qty"]), float(row["rebate"])), (20.0, 0.15))

    def test_a_strangers_trade_is_not_ours(self):
        bot = self.bot([DEM])
        bot.cycle()
        row = self.x.fill(DEM, "bid", 20, position=False, trade=False)
        for ex in ("passiveExecution", "aggressorExecution"):
            row[ex]["order"]["id"] = "somebody-" + ex
        self.x.tape.insert(0, row)
        bot.cycle()
        self.assertEqual((sum(p.pos for p in bot.ledger.values()), bot.day_fills), (0, 0))

    def test_a_fill_dated_just_before_the_start_is_booked(self):
        start = time.time()
        bot = self.bot([DEM])
        bot.cycle()
        row = self.x.fill(DEM, "bid", 50)
        row["createTime"] = iso(start - 0.5)                             # the exchange's clock is half a second behind
        bot.cycle()
        self.assertEqual(bot.day_fills, 1)

    def test_the_position_moving_first_pulls_the_quotes_and_books_later(self):
        bot = self.bot([CUT, HOLD])
        bot.cycle()
        row = self.x.fill(CUT, "bid", 50, trade=False)
        bot.cycle()
        self.assertEqual(bot.day_fills, 0)
        self.assertNotIn("bid", self.sides(bot, CUT))
        until = bot.cooldown[(CUT, "bid")]
        counts = dict(bot.risk.counts)
        self.x.tape.insert(0, row)
        bot.cycle()
        self.assertEqual((bot.day_fills, bot.ledger[CUT].pos), (1, 50.0))
        self.assertEqual(bot.cooldown[(CUT, "bid")], until)              # the same fill, not another
        self.assertEqual(dict(bot.risk.counts), counts)

    def test_the_trade_row_first(self):
        bot = self.bot([DEM])
        bot.cycle()
        self.x.fill(DEM, "ask", 50, position=False)
        bot.cycle()
        self.assertEqual((bot.day_fills, bot.ledger[DEM].pos), (1, -50.0))
        self.x.net[DEM] = -50.0
        bot.cycle()
        self.assertEqual((bot.day_fills, bot.ledger[DEM].pos, bot.gap_since), (1, -50.0, {}))

    def test_a_restart_books_what_filled_meanwhile_and_nothing_twice(self):
        bot = self.bot([DEM])
        bot.cycle()
        self.x.fill(DEM, "bid", 20)
        bot.cycle()
        bot._save_state()
        self.x.fill(DEM, "ask", 10)                    # while the bot is down
        again = self.bot([DEM], root=bot.cfg.status_root, x=self.x)
        again.cycle()
        self.assertEqual((again.ledger[DEM].pos, again.gap_since), (10.0, {}))
        self.assertAlmostEqual(again.equity, 0.15 * 2 + 10 * 0.02 + 10 * 0.01)
        self.assertEqual(len(self.rows(again, "fills")), 2)

    def test_a_kill_in_the_first_pass_loses_no_fill(self):
        bot = self.bot([DEM])
        with mock.patch.object(bot, "_keep_state"):
            bot.cycle()                              # orders are out; it dies before the pass's own save
        self.x.fill(DEM, "bid", 20)
        again = self.bot([DEM], root=bot.cfg.status_root, x=self.x)
        again.cycle()
        self.assertEqual((again.ledger[DEM].pos, again.base_pos), (20.0, {}))

    def test_no_start_on_positions_that_do_not_read(self):
        bot = self.bot([DEM])
        bot.cycle()
        with open(os.path.join(bot.dir, "state.json"), "w") as f:
            f.write("{")
        with self.assertRaises(RuntimeError):
            self.bot([DEM], root=bot.cfg.status_root, x=self.x)

    def test_what_the_account_held_before_is_not_ours(self):
        bot = self.bot([DEM])
        self.x.net = {DEM: 75.0, "october-market": -50.0}
        bot.cycle()
        self.assertEqual((sum(p.pos for p in bot.ledger.values()), bot.equity, bot.gap_since), (0, 0.0, {}))
        self.x.fill(DEM, "ask", 50)
        bot.cycle()
        self.assertEqual((bot.ledger[DEM].pos, bot.gap_since), (-50.0, {}))

    def test_a_trade_by_hand_stops_the_market_and_becomes_the_new_base(self):
        bot = self.bot([DEM, REP])
        bot.cycle()
        self.x.net[DEM] = 30.0
        bot.cycle()
        self.assertIn(DEM, bot.gap_since)
        with mock.patch.object(pm, "GAP_S", 0.0):
            bot.cycle()
        self.assertEqual((self.sides(bot, DEM), bot.base_pos[DEM]), (set(), 30.0))
        self.assertGreater(bot.market_halt[DEM], time.time() + 3 * 3600)
        bot.cycle()
        self.assertEqual(bot.gap_since, {})

    def test_a_resolved_market_is_settled_not_a_gap(self):
        bot = self.bot([DEM])
        bot.cycle()
        self.x.fill(DEM, "bid", 50)
        bot.cycle()
        self.x.net[DEM] = 0.0
        self.x.markets[DEM] = {"status": "MARKET_STATUS_RESOLVED", "marketSides": [{"long": True, "price": "1"}]}
        with mock.patch.object(pm, "GAP_S", 0.0):
            bot.cycle()
        self.assertEqual(bot.ledger[DEM].pos, 0.0)
        self.assertAlmostEqual(bot.ledger[DEM].realized, 0.15 + 50 * 0.60)


class TestTogether(LiveCase):
    """Jack 2027-01-01, of "placing orders in batches of 20 (it places one at a time)": "do it"."""

    def test_a_pass_sends_its_orders_in_requests_of_twenty(self):
        bot = self.bot(STATES)
        with mock.patch.object(pm.polymarket_us_client, "CREATE_BATCH", 6):
            bot.cycle()
        self.assertEqual((self.x.together, len(self.x.bodies), len(bot.orders)), ([6, 6, 4], 16, 16))
        self.assertEqual(set(bot.orders), set(self.x.open))                       # each under the id the exchange gave it
        self.assertEqual({(o.slug, o.side) for o in bot.orders.values()}, {(s, side) for s in STATES for side in ("bid", "ask")})
        rows = [r for r in self.rows(bot, "orders") if r["op"] == "place"]
        self.assertEqual((len(rows), {r["with"] for r in rows}), (16, {6, 4}))
        bot.cycle()
        self.assertEqual((self.x.together, len(bot.orders)), ([6, 6, 4], 16))      # nothing is sent twice

    def test_one_left_over_goes_alone(self):
        bot = self.bot(STATES[:1] + [CUT])
        with mock.patch.object(pm.polymarket_us_client, "CREATE_BATCH", 3):
            bot.cycle()
        self.assertEqual((self.x.together, len(self.x.bodies), len(bot.orders)), ([3], 4, 4))

    def test_a_request_refused_whole_is_sent_again_order_by_order(self):
        bot = self.bot(STATES[:2])
        self.x.answer = 400
        bot.cycle()
        self.assertEqual((self.x.together, len(self.x.bodies), bot.orders), ([4], 4, {}))
        self.assertEqual(bot.trouble["refused"], 4)                               # each one has its own answer
        self.x.answer = None
        self.ready(bot)
        bot.cycle()
        self.assertEqual(len(bot.orders), 4)

    def test_a_request_without_an_answer_leaves_its_orders_to_be_found(self):
        bot = self.bot(STATES[:2])
        self.x.answer = "lost"
        bot.cycle()
        self.assertEqual((bot.orders, len(self.x.open), len(bot.lost)), ({}, 4, 4))
        self.x.answer = None
        bot.cycle()
        self.assertEqual((self.x.open, bot.lost, len(bot.my_ids), len(self.x.bodies)), ({}, [], 4, 4))      # found as ours and taken out, as one sent alone is
        self.ready(bot)
        bot.cycle()
        self.assertEqual(len(bot.orders), 4)

    def test_asked_for_fewer_requests_it_places_them_at_the_next_pass(self):
        bot = self.bot(STATES[:2])
        self.x.answer = 429
        bot.cycle()
        self.assertEqual((bot.orders, bot.cooldown, bot.lost, len(self.x.bodies)), ({}, {}, [], 0))
        self.x.answer = None
        bot.cycle()
        self.assertEqual(len(bot.orders), 4)

    def test_the_file_that_turns_it_off(self):
        bot = self.bot(STATES[:2])
        os.makedirs(os.path.join(bot.cfg.status_root, "fair-test"), exist_ok=True)
        open(os.path.join(bot.cfg.status_root, "fair-test", pm.BATCH_OFF), "w").close()
        bot.cycle()
        self.assertEqual((self.x.together, len(self.x.bodies), len(bot.orders)), ([], 4, 4))

    def test_a_pass_that_broke_off_places_nothing_old(self):
        bot = self.bot(STATES[:2])
        bot._queue = [(STATES[0], pm.Quote("bid", 11 * C, 50.0))]
        bot.cycle()
        self.assertNotIn(11 * C, {o.price for o in bot.orders.values()})


class TestRaise(LiveCase):
    """Jack 2027-01-01: "Raise to 500 a side only elections markets that I quote on kalshi but Polymarket
    has better ROI"."""
    PA, TX = STATES[0], STATES[1]
    TICKER = "KXPRESSTATE-PA-28-D"

    def raised(self, per_1k, quoted=(TICKER,), off=False, **kw):
        bot = self.bot([self.PA, self.TX], up=5, **kw)
        tickers = {self.PA: self.TICKER, self.TX: "KXPRESSTATE-TX-28-D"}
        self.f.get = lambda slug, now=None: replace(base.fair(self.f.p[slug]), ticker=tickers[slug])
        if off:
            os.makedirs(os.path.join(bot.cfg.status_root, "fair-test"), exist_ok=True)
            open(os.path.join(bot.cfg.status_root, "fair-test", pm.UP_OFF), "w").close()
        with mock.patch.object(pm.pr, "kalshi_pay", return_value=(set(quoted), {"KXPRESSTATE-PA-28": per_1k, "KXPRESSTATE-TX-28": per_1k})) as read:
            bot.cycle()
        self.read = read
        return bot

    def sizes(self, bot, slug):
        return sorted(o.remaining for o in bot.orders.values() if o.slug == slug)

    def test_a_vote_kalshis_bot_quotes_rests_five_times_where_this_pays_more(self):
        bot = self.raised(0.001)
        self.assertEqual((self.sizes(bot, self.PA), self.sizes(bot, self.TX)), ([250.0, 250.0], [50.0, 50.0]))      # Kalshi's bot is not in Texas
        self.assertEqual((bot.selected[self.PA].up, bot.selected[self.TX].up, bot._part(self.PA), bot._part(self.TX)), (5, 1, 0.2, 1.0))
        self.assertEqual((bot._market_status(self.PA, time.time())["up"], bot._market_status(self.TX, time.time())["up"]), (5, 1))
        chosen = {r["slug"]: r.get("up") for r in self.rows(bot, "selection")[-1]["chosen"]}
        self.assertEqual(chosen, {self.PA: 5, self.TX: None})
        self.x.fill(self.PA, "bid", 250)                                          # its position limit grew with it
        bot.cycle()
        self.ready(bot)
        bot.cycle()
        self.assertEqual(self.sides(bot, self.PA), {"bid", "ask"})                # at the day's limit of 100 the bid would be gone

    def test_not_where_kalshi_pays_more_for_the_dollar(self):
        bot = self.raised(1e9)
        self.assertEqual((self.sizes(bot, self.PA), bot.selected[self.PA].up), ([50.0, 50.0], 1))

    def test_not_where_kalshis_bot_has_no_orders(self):
        bot = self.raised(0.001, quoted=())
        self.assertEqual(self.sizes(bot, self.PA), [50.0, 50.0])

    def test_every_state_winner_rests_five_times_whoever_quotes_it(self):
        """Jack 2027-01-01: "raise state winners to 500"."""
        bot = self.raised(1e9, quoted=(), up_states=True)          # Kalshi's bot in neither, and Kalshi pays more
        self.assertEqual((self.sizes(bot, self.PA), self.sizes(bot, self.TX)), ([250.0, 250.0], [250.0, 250.0]))
        self.assertEqual((bot.selected[self.PA].up, bot.selected[self.TX].up, bot._part(self.TX)), (5, 5, 0.2))
        self.assertTrue(pm.Config.fair_test().up_states)

    def test_a_state_winner_on_polymarkets_own_price_too(self):
        bot = self.bot([self.PA, self.TX], up=5, up_states=True)
        self.f.get = lambda slug, now=None: replace(base.fair(self.f.p[slug]), source="book", ticker="")
        with mock.patch.object(pm.pr, "kalshi_pay", return_value=(set(), {})):
            bot.cycle()
        self.assertEqual((self.sizes(bot, self.PA), self.sizes(bot, self.TX)), ([250.0, 250.0], [250.0, 250.0]))

    def test_a_size_jack_gave_by_name_holds_on_polymarkets_own_price(self):
        """Jack 2027-01-01: "Raise other elections to 150 a side. Central banks to 100, season long
        sports to 100." 41 of the 46 central banks quoted that day went by Polymarket's own price."""
        boj = "rdc-boj-2027-01-22-hike25"
        bot = self.bot([boj, self.PA], sizes={"central_bank": 150.0, "election": 80.0})
        bot.cycle()
        self.assertEqual((self.sizes(bot, boj), self.sizes(bot, self.PA)), ([150.0, 150.0], [80.0, 80.0]))    # past the cap of 100
        self.f.get = lambda slug, now=None: replace(base.fair(self.f.p[slug]), source="book", ticker="")
        for o in bot.orders.values():
            o.placed_ts -= bot.cfg.order_ttl_s
        bot.cycle()
        self.assertEqual((self.sizes(bot, boj), self.sizes(bot, self.PA)), ([150.0, 150.0], [50.0, 50.0]))    # a kind's size does not
        self.x.fill(boj, "bid", 150)
        bot.cycle()
        self.ready(bot)
        bot.cycle()
        self.assertEqual(self.sides(bot, boj), {"ask"})                           # one full fill still ends that side

    def test_the_file_that_leaves_sizes_to_their_kind(self):
        boj = "rdc-boj-2027-01-22-hike25"
        bot = self.bot([boj, self.PA], sizes={"central_bank": 150.0, "election": 80.0})
        os.makedirs(os.path.join(bot.cfg.status_root, "fair-test"), exist_ok=True)
        open(os.path.join(bot.cfg.status_root, "fair-test", pm.SIZES_OFF), "w").close()
        bot.cycle()
        self.assertEqual((self.sizes(bot, boj), self.sizes(bot, self.PA)), ([50.0, 50.0], [80.0, 80.0]))

    def test_no_other_vote_is_raised_with_them(self):
        nom = "enwc-uspres-nom-dem-2028-gavnew"                    # a vote, but no state winner: the first rule decides
        bot = self.bot([self.PA, nom], up=5, up_states=True)
        tickers = {self.PA: self.TICKER, nom: "KXSENATEPAD-28-GN"}
        self.f.get = lambda slug, now=None: replace(base.fair(self.f.p[slug]), ticker=tickers[slug])
        with mock.patch.object(pm.pr, "kalshi_pay", return_value=(set(), {})):
            bot.cycle()
        self.assertEqual((self.sizes(bot, self.PA), bot.selected[nom].up), ([250.0, 250.0], 1))

    def test_the_file_that_leaves_state_winners_to_the_first_rule(self):
        bot = self.bot([self.PA, self.TX], up=5, up_states=True)
        tickers = {self.PA: self.TICKER, self.TX: "KXPRESSTATE-TX-28-D"}
        self.f.get = lambda slug, now=None: replace(base.fair(self.f.p[slug]), ticker=tickers[slug])
        os.makedirs(os.path.join(bot.cfg.status_root, "fair-test"), exist_ok=True)
        open(os.path.join(bot.cfg.status_root, "fair-test", pm.UP_STATES_OFF), "w").close()
        with mock.patch.object(pm.pr, "kalshi_pay", return_value=({self.TICKER}, {"KXPRESSTATE-PA-28": 0.001, "KXPRESSTATE-TX-28": 0.001})):
            bot.cycle()
        self.assertEqual((self.sizes(bot, self.PA), self.sizes(bot, self.TX)), ([250.0, 250.0], [50.0, 50.0]))

    def test_the_first_file_turns_state_winners_off_too(self):
        bot = self.raised(0.001, off=True, up_states=True)
        self.assertEqual((self.sizes(bot, self.PA), self.sizes(bot, self.TX)), ([50.0, 50.0], [50.0, 50.0]))

    def test_the_2028_nominee_and_winner_count_while_no_program_pays_them(self):
        """Jack 2027-01-01: "i quote these normally but there aren't any rewards right now. So that
        should still count"."""
        bot = self.bot([self.PA, self.TX], up=5)
        tickers = {self.PA: "KXPRESNOMD-28-GN", self.TX: "KXVPRESNOMD-28-GN"}      # a nominee; a running mate is not named
        self.f.get = lambda slug, now=None: replace(base.fair(self.f.p[slug]), ticker=tickers[slug])
        with mock.patch.object(pm.pr, "kalshi_pay", return_value=({"KXPRESSTATE-OH-28-D"}, {})):      # Kalshi's bot rests on neither
            bot.cycle()
        self.assertEqual((self.sizes(bot, self.PA), self.sizes(bot, self.TX)), ([250.0, 250.0], [50.0, 50.0]))
        self.assertEqual(pm.pr.KALSHI_NO_PROGRAM, {"KXPRESNOMD-28", "KXPRESNOMR-28", "KXPRESPERSON-28", "KXPRESPARTY-2028"})

    def test_the_file_that_turns_it_off(self):
        bot = self.raised(0.001, off=True)
        self.assertEqual((self.sizes(bot, self.PA), self.read.call_count), ([50.0, 50.0], 0))

    def test_without_the_setting_nothing_is_read(self):
        bot = self.bot([self.PA])
        with mock.patch.object(pm.pr, "kalshi_pay") as read:
            bot.cycle()
        self.assertEqual((read.call_count, self.sizes(bot, self.PA)), (0, [50.0, 50.0]))

    def test_the_shared_bets_count_it_at_one_part_in_five_and_the_whole_cap_in_full(self):
        caps = dict(group_caps={"party": 400.0})
        small = self.raised(1e9, **caps)
        party, budget = {g: v for g, v in small.group_use.items() if g.startswith("party")}, small.use[self.PA].usd
        big = self.raised(0.001, **caps)
        self.assertEqual(self.sizes(big, self.PA), [250.0, 250.0])
        for g, usd in party.items():
            self.assertAlmostEqual(big.group_use[g], usd)
        self.assertAlmostEqual(big.use[self.PA].usd, 5 * budget)

    def test_what_the_whole_cap_has_no_room_for_stays_at_its_size(self):
        bot = self.raised(0.001, budget=100.0)
        self.assertEqual((self.sizes(bot, self.PA), bot.selected[self.PA].up), ([50.0, 50.0], 1))


class TestOrders(LiveCase):
    def test_orders_expire_and_a_refused_side_rests(self):
        bot = self.bot([DEM])
        self.x.answer = 400
        bot.cycle()
        self.assertEqual(len(self.x.bodies), 2)
        self.x.answer = None
        bot.cycle()
        self.assertEqual(len(self.x.bodies), 2)                      # both sides rest two minutes
        self.ready(bot)
        bot.cycle()
        self.assertEqual({b["tif"] for b in self.x.bodies}, {"TIME_IN_FORCE_GOOD_TILL_DATE"})
        self.assertTrue(all(b["participateDontInitiate"] and b["goodTillTime"] for b in self.x.bodies))
        self.assertEqual(len(bot.orders), 2)

    def test_ten_refusals_in_a_row_stop_placing(self):
        bot = self.bot(STATES)
        self.x.answer = 422
        bot.cycle()
        self.assertEqual(len(self.x.bodies), 10)
        self.ready(bot)
        bot.cycle()
        self.assertEqual(len(self.x.bodies), 10)

    def test_an_order_whose_answer_was_lost_is_found_and_cancelled(self):
        bot = self.bot([DEM])
        self.x.answer = "lost"
        bot.cycle()
        self.assertEqual((bot.orders, len(self.x.open), len(bot.lost)), ({}, 2, 2))
        self.x.answer = None
        hand = self.x.row(DEM, "bid", 0.40, 75)                      # placed by hand: another size
        self.x.open[hand["id"]] = hand
        bot.cycle()
        self.assertEqual((set(self.x.open), bot.lost, len(bot.my_ids)), ({hand["id"]}, [], 2))
        self.ready(bot)
        bot.cycle()
        self.assertEqual(self.sides(bot, DEM), {"bid", "ask"})
        self.assertNotIn(hand["id"], bot.my_ids)

    def test_a_fill_of_a_lost_order_is_ours(self):
        bot = self.bot([DEM])
        self.x.answer = "lost"
        bot.cycle()
        self.x.answer = None
        self.x.fill(DEM, "bid", 50)
        bot.cycle()
        self.assertEqual(bot.ledger[DEM].pos, 50.0)

    def test_a_cancel_that_did_not_take_comes_back(self):
        bot = self.bot([DEM])
        bot.cycle()
        self.x.deaf = 2
        del self.f.p[DEM]
        bot.cycle()
        self.assertEqual(len(self.x.open), 2)
        bot.cycle()
        bot.cycle()
        self.assertEqual((bot.orders, self.x.open), ({}, {}))

    def test_an_order_the_list_leaves_out_is_not_placed_twice(self):
        bot = self.bot([DEM])
        bot.cycle()
        with mock.patch.object(self.x, "open_orders", lambda slugs=None: []):
            for _ in range(4):
                bot.cycle()
        self.assertEqual((len(self.x.open), len(bot.orders)), (2, 2))
        with mock.patch.object(self.x, "open_orders", lambda slugs=None: []), \
                mock.patch.object(self.x, "order", side_effect=PolymarketUSError(500, "no", "GET", "/v1/order")):
            bot.cycle()
            self.assertEqual(len(bot.orders), 2)
            for o in bot.orders.values():
                o.placed_ts -= bot.cfg.order_ttl_s + 120              # past its expiry it is gone for sure
            self.x.open.clear()
            bot.sync_booked()
        self.assertEqual(bot.orders, {})

    def test_a_filled_order_is_not_replaced_before_its_trade_shows(self):
        bot = self.bot([DEM])
        bot.cycle()
        self.x.fill(DEM, "bid", 50, position=False, trade=False)
        bot.cycle()
        self.assertEqual(self.sides(bot, DEM), {"ask"})

    def test_one_refused_cancel_does_not_stop_the_pass(self):
        bot = self.bot([DEM, CUT])
        bot.cycle()
        stuck = {o.order_id for o in bot.orders.values() if (o.slug, o.side) == (DEM, "bid")}
        for s in (DEM, CUT):
            self.x.books[s] = book(38, 40)
            self.f.p[s] = 0.39
        real = self.x.cancel_orders

        def cancel(oid, slug):
            if oid in stuck:
                raise PolymarketUSError(400, "bad", "POST", "/v1/order")
            return real([(oid, slug)])

        def cancel_many(pairs):                  # a request with a wrong order in it is refused whole
            if stuck & {oid for oid, _ in pairs}:
                raise PolymarketUSError(400, "bad", "POST", "/v1/orders/batched/cancel")
            return real(pairs)
        with mock.patch.object(self.x, "cancel_order", cancel), mock.patch.object(self.x, "cancel_orders", cancel_many):
            bot.cycle()
        got = {(o.slug, o.side): o.price for o in bot.orders.values()}
        self.assertEqual(len([o for o in bot.orders.values() if (o.slug, o.side) == (DEM, "bid")]), 1)
        self.assertEqual((got[(DEM, "bid")], got[(CUT, "bid")]), (40 * C, 38 * C))
        self.assertEqual(bot.trouble["cancels refused"], 1)
        bot.cycle()
        self.assertEqual({o.price for o in bot.orders.values() if o.side == "bid"}, {38 * C})

    def test_an_old_lost_order_claims_nothing(self):
        bot = self.bot([DEM])
        bot.lost.append((DEM, "bid", 40 * C, 50.0, time.time() - 3600))
        row = self.x.row(DEM, "bid", 0.40, 50)
        self.x.open[row["id"]] = row
        bot.sync_booked()
        self.assertEqual((bot.orders, bot.lost), ({}, []))

    def test_accepted_then_rejected(self):
        bot = self.bot([DEM])
        self.x.answer = "vanish"
        bot.cycle()
        bot.cycle()
        self.assertEqual((bot.orders, bot.trouble["vanished"]), ({}, 2))
        self.assertEqual(len(self.x.bodies), 2)

    def test_halt_file_cancels_ours_until_gone_and_never_jacks(self):
        bot = self.bot([DEM])
        bot.cycle()
        hand = self.x.row(DEM, "bid", 0.30, 10)
        self.x.open[hand["id"]] = hand
        self.x.fill(DEM, "bid", 20)
        self.x.deaf = 1
        open(os.path.join(bot.dir, "HALT"), "w").close()
        with mock.patch.object(pm.time, "sleep"):
            bot.cycle()
            bot.cycle()
        self.assertEqual(set(self.x.open), {hand["id"]})
        self.assertEqual(bot.ledger[DEM].pos, 20.0)                   # still booked
        self.assertNotIn(hand["id"], [i for ids in self.x.cancelled for i in ids])

    def test_start_cancels_what_an_earlier_run_left(self):
        bot = self.bot([DEM])
        bot.cycle()
        with open(bot.journal_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"order_id": "old", "slug": DEM, "ts": time.time() - 5 * 86400}) + "\nbroken\n")
        again = self.bot([DEM], root=bot.cfg.status_root, x=self.x)
        self.assertNotIn("old", again.my_ids)
        again.cancel_stale_from_journal()
        self.assertEqual(self.x.open, {})


class TestProgramEnds(LiveCase):
    def ends(self, bot, slug, at):
        """The program behind this market ends then, in the feed and in the quotes that rest."""
        for r in self.x.rows:
            if r["marketSlug"] == slug:
                r["timePeriods"][0]["end"] = at.isoformat()
        if slug in bot.selected:
            bot.selected[slug].cand.slices[0].end = at

    def listed(self, slug):
        """Polymarket lists it again: a new program, no end yet."""
        for r in self.x.rows:
            if r["marketSlug"] == slug:
                r["timePeriods"][0].pop("end", None)

    def ask(self, bot):
        """The next pass asks, the one after it has the answer."""
        bot._asked_ts = 0.0
        bot.cycle()
        bot._refresher.join(10)
        bot.cycle()

    def test_its_quotes_go_at_once_and_return_when_it_is_listed_again(self):
        bot = self.bot([DEM, REP])
        bot.cycle()
        self.assertEqual(self.sides(bot, DEM), {"bid", "ask"})
        self.ends(bot, DEM, datetime.now(timezone.utc) + timedelta(hours=1))
        bot.cycle()
        self.assertEqual(self.sides(bot, DEM), {"bid", "ask"})
        self.ends(bot, DEM, datetime.now(timezone.utc))
        bot.selected[DEM].times, ranked, paid = 3, bot.universe_ts, bot.slug_accrued[DEM]
        reads = mock.Mock(side_effect=self.x.incentives)
        with mock.patch.object(self.x, "incentives", reads):
            bot.cycle()
            self.assertEqual((self.sides(bot, DEM), self.sides(bot, REP), list(bot.selected)), (set(), {"bid", "ask"}, [REP]))
            self.assertEqual((bot.slug_accrued[DEM], bot._risk_status(time.time())["programs_awaited"]), (paid, 1))
            bot.cycle()                                          # asked every two minutes, not every pass
            self.assertEqual(reads.call_count, 0)
            self.ask(bot)                                        # the list still shows the one that ended
            self.assertEqual((reads.mock_calls, list(bot.selected), bot.universe_ts), ([mock.call(symbols=[DEM])], [REP], ranked))

            self.listed(DEM)
            self.ask(bot)
            self.assertEqual(({s: sel.times for s, sel in bot.selected.items()}, self.sides(bot, DEM)), ({REP: 1, DEM: 3}, {"bid", "ask"}))
            self.assertEqual((reads.call_count, bot._awaited), (2, {}))
            bot._refresher.join(10)                              # and a ranking, without another read
            self.assertEqual((set(bot._pending[1]), reads.call_count), ({DEM, REP}, 2))

    def test_those_that_share_its_pool_are_asked_for_too(self):
        bot = self.bot([DEM, REP])
        bot.cycle()
        bot.cancel_market(REP, "test")
        del bot.selected[REP]                                    # not quoted, and it ends with the other
        for s in (DEM, REP):
            self.ends(bot, s, datetime.now(timezone.utc))
        bot.universe[REP].slices[0].end = datetime.now(timezone.utc)
        bot.cycle()
        self.assertEqual((bot._awaited, set(bot._ended), bot.universe), ({DEM: 1, REP: 1}, {DEM}, {}))
        bot.universe[VAIL] = bot._ended[DEM].cand                # something else goes on
        self.listed(DEM)
        self.ask(bot)
        self.assertEqual((list(bot.selected), bot._awaited), ([DEM], {REP: 1}))

    def test_a_ranking_that_saw_it_first_is_not_overruled(self):
        bot = self.bot([DEM, REP])
        bot.cycle()
        self.ends(bot, DEM, datetime.now(timezone.utc))
        bot.cycle()
        cand = bot._ended[DEM].cand
        bot.universe[DEM] = cand                                 # ranked since, and left out
        bot.take_back({DEM: cand})
        self.assertEqual((list(bot.selected), bot._ended, bot._awaited), ([REP], {}, {}))

    def test_after_two_hours_the_half_hourly_read_is_enough(self):
        bot = self.bot([DEM, REP])
        bot.cycle()
        self.ends(bot, DEM, datetime.now(timezone.utc))
        bot.cycle()
        bot._await_until = bot._asked_ts = 0.0
        bot.cycle()
        self.assertEqual((bot._awaited, bot._ended, bot._refresher), ({}, {}, None))

    def test_a_list_that_does_not_read_is_asked_again(self):
        bot = self.bot([DEM, REP])
        bot.cycle()
        self.ends(bot, DEM, datetime.now(timezone.utc))
        bot.cycle()
        self.listed(DEM)
        with mock.patch.object(self.x, "incentives", side_effect=PolymarketUSError(503, "down", "GET", "x")):
            self.ask(bot)
        self.assertEqual((list(bot.selected), list(bot._awaited)), ([REP], [DEM]))
        self.ask(bot)
        self.assertEqual(set(bot.selected), {DEM, REP})

    def test_one_of_two_programs(self):
        bot = self.bot([DEM])
        bot.cycle()
        sl, tp = bot.selected[DEM].cand.slices, self.x.rows[0]["timePeriods"]
        now = datetime.now(timezone.utc)
        sl.append(pm.Slice(**{**vars(sl[0]), "program_id": "p2", "end": now}))
        tp.append({**tp[0], "programId": "p2", "end": now.isoformat()})
        bot.cycle()
        self.assertEqual(([s.program_id for s in bot.selected[DEM].cand.slices], self.sides(bot, DEM)), ([sl[0].program_id], {"bid", "ask"}))
        self.ask(bot)
        self.assertEqual((bot._awaited, len(bot.selected[DEM].cand.slices)), ({DEM: 2}, 1))
        tp[1].pop("end")
        self.ask(bot)
        self.assertEqual((bot._awaited, len(bot.selected[DEM].cand.slices), self.sides(bot, DEM)), ({}, 2, {"bid", "ask"}))

    def test_a_restart_keeps_the_end(self):
        bot = self.bot([DEM])
        bot.cycle()
        end = datetime.now(timezone.utc) + timedelta(hours=1)
        self.ends(bot, DEM, end)
        row = bot._resume_row()
        pm.pf.write_json(os.path.join(bot.dir, "resume.json"), row)
        again = self.bot([DEM], root=bot.cfg.status_root, x=self.x)
        self.assertEqual((again._resume(), again.selected[DEM].cand.slices[0].end), (True, end))

    def test_a_restart_keeps_asking(self):
        bot = self.bot([DEM, REP])
        bot.cycle()
        self.ends(bot, DEM, datetime.now(timezone.utc))
        bot.cycle()
        row = bot._resume_row()
        pm.pf.write_json(os.path.join(bot.dir, "resume.json"), row)
        again = self.bot([DEM, REP], root=bot.cfg.status_root, x=self.x)
        self.assertEqual((again._resume(), list(again.selected), again._awaited, list(again._ended)), (True, [REP], {DEM: 1}, [DEM]))
        self.assertGreater(again._await_until, time.time() + 7000)
        for k in ("left", "awaited"):                            # written by the version before
            del row[k]
        pm.pf.write_json(os.path.join(bot.dir, "resume.json"), row)
        old = self.bot([DEM, REP], root=bot.cfg.status_root, x=self.x)
        self.assertEqual((old._resume(), old._awaited, old._ended), (True, {}, {}))


class TestRestart(LiveCase):
    """Jack 2026-12-30: "Restarts should leave orders up to maximize quote time, like on kalshi"."""

    def go(self, bot, *between, once=False):
        """run(), with one of `between` called after each pass and Ctrl-C after the last."""
        steps = list(between)

        def wait(due, start):
            if steps:
                steps.pop(0)()
            if not steps:
                raise KeyboardInterrupt
        with mock.patch.object(bot, "_wait", wait), mock.patch.object(bot, "_watchdog"), \
                mock.patch.object(bot, "_open_streams"):
            bot.run(once=once)

    def ask(self, bot):
        open(os.path.join(bot.dir, pm.RESTART), "w").close()

    def handed(self, slugs=(DEM, REP)):
        """A bot that was asked to restart after its first pass, and what it left resting."""
        bot = self.bot(list(slugs))
        self.go(bot, lambda: self.ask(bot), lambda: self.fail("it should have ended"))
        return bot, dict(self.x.open)

    def after(self, bot, slugs=(DEM, REP)):
        return self.bot(list(slugs), root=bot.cfg.status_root, x=self.x)

    def test_the_next_run_quotes_the_same_at_its_first_pass(self):
        bot, left = self.handed()
        self.assertEqual((bot.handed_over, bot.cycles, len(left), self.x.cancelled), (True, 2, 4, []))
        self.assertFalse(os.path.exists(os.path.join(bot.dir, pm.RESTART)))      # what the script waits for
        again, sent, seen = self.after(bot), len(self.x.bodies), []
        ranked = mock.Mock(side_effect=again.compute_selection)

        def look():
            again.write_status()
            seen.append((set(again.orders), list(again.selected), ranked.call_count, dict(again.trouble)))
        with mock.patch.object(again, "compute_selection", ranked):
            self.go(again, look, lambda: again._refresher.join(10))
        self.assertEqual(seen, [(set(left), list(bot.selected), 0, {})])         # no ranking before the first quotes
        self.assertEqual((ranked.call_count, len(self.x.bodies), again.kept), (1, sent, 4))
        self.assertEqual(self.x.open, {})                                        # nobody asked: Ctrl-C cancels
        with open(os.path.join(again.dir, "status.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["kept"], 4)

    def test_what_moved_meanwhile_is_quoted_anew(self):
        bot, left = self.handed([DEM])
        self.x.books[DEM] = book(41, 43)
        again = self.after(bot, [DEM])
        self.go(again, lambda: self.assertEqual(sorted(o.price for o in again.orders.values()), [41 * C, 43 * C]))
        self.assertEqual({i for ids in self.x.cancelled[:-1] for i in ids}, set(left))

    def test_a_fill_while_nobody_ran(self):
        bot, _ = self.handed([DEM])
        self.x.fill(DEM, "bid", 50)
        again = self.after(bot, [DEM])

        def look():
            self.assertEqual((again.ledger[DEM].pos, again.day_fills, self.sides(again, DEM)), (50.0, 1, {"ask"}))
            self.assertGreater(again.cooldown[(DEM, "bid")], time.time())
        self.go(again, look)

    def test_a_pause_goes_on_over_a_restart(self):
        bot = self.bot([DEM])

        def fill_and_ask():
            self.x.fill(DEM, "bid", 20)
            self.ask(bot)
        self.go(bot, fill_and_ask, lambda: self.fail("it should have ended"))
        self.assertTrue(bot.handed_over)
        again = self.after(bot, [DEM])
        self.go(again, lambda: self.assertEqual((self.sides(again, DEM), again.cooldown), ({"ask"}, bot.cooldown)))
        for k in pm.PolymarketIMM.HISTORY:
            self.assertEqual(getattr(bot, k)[DEM], getattr(again, k)[DEM][:len(getattr(bot, k)[DEM])], k)

    def test_a_killed_bots_orders_are_taken_over_too(self):
        bot = self.bot([DEM])
        bot.cycle()
        left = set(self.x.open)
        for o in self.x.open.values():
            o["createTime"] = iso(time.time() + 5)                               # the exchange's clock is ahead
        os.remove(os.path.join(bot.dir, "resume.json"))                          # or the code before this rule
        again = self.after(bot, [DEM])
        self.go(again, lambda: self.assertEqual((set(again.orders), again.kept, self.x.cancelled), (left, 2, [])))

    def test_a_market_the_ranking_drops_loses_its_orders(self):
        bot, _ = self.handed()
        os.remove(os.path.join(bot.dir, "resume.json"))
        self.x.rows = [r for r in self.x.rows if r["marketSlug"] == DEM]
        again = self.after(bot, [DEM])
        self.go(again, lambda: self.assertEqual({o["marketSlug"] for o in self.x.open.values()}, {DEM}))

    def test_a_resume_file_that_is_old_or_strange(self):
        bot, left = self.handed([DEM])
        path = os.path.join(bot.dir, "resume.json")
        with open(path, encoding="utf-8") as f:
            good = json.load(f)
        old = {**good, "ts": time.time() - bot.cfg.order_ttl_s - 1}
        other = json.loads(json.dumps(good))
        other["picks"][0]["cand"]["new_field"] = 1
        for name, row, want in (("good", good, True), ("old", old, False), ("other", other, False), ("empty", {}, False),
                                ("no picks", {**good, "picks": []}, False), ("list", {**good, "picks": 5}, False)):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(row, f)
            again = self.after(bot, [DEM])
            self.assertEqual((again._resume(), list(again.selected)), (want, [DEM] if want else []), name)
        self.go(again, lambda: self.assertEqual(set(again.orders), set(left)))   # ranks first, the orders rest

    def test_when_they_must_not_rest(self):
        def halt(bot):
            open(os.path.join(bot.cfg.status_root, "HALT"), "w").close()

        def own_halt(bot):
            open(os.path.join(bot.dir, "HALT"), "w").close()

        def switch(bot):
            open(os.path.join(bot.cfg.status_root, "fair-test", pm.CANCEL_ON_RESTART), "w").close()

        def loss(bot):
            bot.halted_until, bot.day_halted = time.time() + 600, True
            bot._save_state()
        for stop in (halt, own_halt, switch, loss):
            bot, left = self.handed([DEM])                                       # it went down first, then the stop
            self.assertEqual(len(left), 2)
            stop(bot)
            again = self.after(bot, [DEM])
            with mock.patch.object(again, "cycle"):
                self.go(again, lambda: self.assertEqual((self.x.open, again.selected), ({}, {}), stop.__name__))
            bot = self.bot([DEM])                                                # both between two passes
            with mock.patch.object(pm.time, "sleep"):
                self.go(bot, lambda: (stop(bot), self.ask(bot)), lambda: self.fail("it should have ended"))
            self.assertEqual((bot.handed_over, self.x.open), (True, {}), stop.__name__)

    def test_a_pass_that_failed_does_not_hand_over(self):
        bot = self.bot([DEM])
        real, fail = bot.cycle, [False, True, False]

        def cycle():
            if fail.pop(0):
                raise PolymarketUSError(500, "no", "GET", "/")
            real()
        with mock.patch.object(bot, "cycle", cycle):
            self.go(bot, lambda: self.ask(bot), lambda: self.assertFalse(bot.handed_over), lambda: self.fail("ended"))
        self.assertEqual((bot.handed_over, fail, len(self.x.open)), (True, [], 2))

    def test_an_old_request_and_a_single_pass(self):
        bot, _ = self.handed([DEM])
        self.ask(bot)                                                            # the script gave up, and it was late
        again = self.after(bot, [DEM])
        self.go(again, lambda: None, lambda: self.assertFalse(again.handed_over))
        self.assertEqual((again.handed_over, again.cycles), (False, 2))
        bot, left = self.handed([DEM])
        self.go(self.after(bot, [DEM]), once=True)
        self.assertEqual(set(self.x.cancelled[0]), set(left))                    # --once starts clean, as before

    def test_the_live_bot_raises_its_priority_unless_the_file_says_no(self):
        """Jack 2027-01-01: "Yes raise priority". Its task starts it below normal, and on a busy box
        a pass then took up to 137 seconds against 12 to 16."""
        root = tempfile.mkdtemp()
        cfg = base.cfg(status_root=root, name="fair-test", fair_gate=True)
        os.makedirs(os.path.join(root, "fair-test"))
        pm.pf.write_json(os.path.join(root, "fair-test", "test.json"), {"live": True})

        def run(live=True, once=False):
            with mock.patch.object(pm, "PolymarketIMM") as made, mock.patch.object(pm.os, "_exit"), \
                    mock.patch.object(pm, "LOG_DIR", None), mock.patch.object(pm, "normal_priority", return_value="CPU below normal -> normal") as up:
                made.return_value.handed_over = False
                self.assertEqual(pm.run_fair_test(cfg, live=live, once=once), 0)
            return up.call_count
        self.assertEqual((run(), run(live=False), run(once=True)), (1, 0, 0))
        open(os.path.join(root, "fair-test", pm.PRIORITY_OFF), "w").close()
        self.assertEqual(run(), 0)
        with mock.patch.object(pm.sys, "platform", "linux"):
            self.assertEqual(pm.normal_priority(), "")                           # only Windows starts a task below normal

    def test_the_process_ends_at_once_after_a_hand_over(self):
        cfg = base.cfg(status_root=tempfile.mkdtemp(), name="fair-test", fair_gate=True)
        for over, want in ((True, [mock.call(0)]), (False, [])):
            with mock.patch.object(pm, "PolymarketIMM") as made, mock.patch.object(pm.os, "_exit") as gone, \
                    mock.patch.object(pm, "LOG_DIR", None):
                made.return_value.handed_over = over
                self.assertEqual(pm.run_fair_test(cfg, live=False, once=False), 0)
            self.assertEqual(gone.call_args_list, want)


class TestLimits(LiveCase):
    def usd(self, bot):
        return bot.measure()[1]

    def test_the_budget_holds_through_fills(self):
        bot = self.bot(STATES, budget=120.0)
        bot.cycle()
        self.assertLessEqual(self.usd(bot)["budget"], 120.0)
        for slug in list(bot.selected)[:2]:
            self.x.fill(slug, "ask", 50)
            bot.cycle()
            self.ready(bot)
            bot.cycle()
            self.assertLessEqual(self.usd(bot)["budget"], 120.0)
        self.assertEqual(sum(1 for p in bot.ledger.values() if p.pos), 2)

    def test_a_group_past_its_limit_only_closes(self):
        bot = self.bot(STATES[:3], group_caps={"party": 70.0})
        bot.cycle()
        a, b = bot.selected
        self.x.fill(a, "ask", 50)
        bot.cycle()
        self.ready(bot)
        bot.cycle()
        self.assertNotIn("ask", self.sides(bot, a))
        party = [v for k, v in self.usd(bot).items() if k.startswith("party")]
        self.assertTrue(party and max(party) <= 70.0, self.usd(bot))

    def test_a_limit_of_its_own_holds_when_placing_too(self):
        for caps, kept in (({"party": 70.0}, False), ({"party": 70.0, "party:2028": 500.0}, True)):
            bot = self.bot(STATES[:3], group_caps=caps)
            bot.cycle()
            a = next(iter(bot.selected))
            self.x.fill(a, "ask", 50)
            bot.cycle()
            self.ready(bot)
            bot.cycle()
            self.assertIs(all(len(self.sides(bot, s)) == 2 for s in STATES[:3] if s != a), kept, caps)

    def test_the_parties_are_two_bets(self):
        dem, rep = STATES[0], "pvwc-usp-az-2028-11-07-rep"
        bot = self.bot([dem, rep], group_caps={"party": 100.0, "region": 200.0})
        D, R = "party:2028:dem", "party:2028:rep"
        long, short = pm.Stake(40.0, 20.0, 30.0), pm.Stake(40.0, 20.0, 30.0, False)
        for slug, stake, want in ((dem, long, {D: (40.0, 20.0), R: (0.0, 30.0)}), (dem, short, {D: (0.0, 20.0), R: (40.0, 30.0)}),
                                  (rep, long, {D: (0.0, 30.0), R: (40.0, 20.0)}), (rep, short, {D: (40.0, 30.0), R: (0.0, 20.0)})):
            self.assertEqual(bot._bets(slug, stake), want, slug)
        self.assertEqual(bot._bets(VAIL, long), {"region:colorado": (40.0, 30.0)})
        # what one side holds never pays for the other's
        bot.ledger[dem], bot.ledger[rep] = pm.Position(100.0, 40.0 * C), pm.Position(100.0, 40.0 * C)
        use = self.usd(bot)
        self.assertEqual((round(use[D]), round(use[R]), round(use["budget"])), (40, 40, 80))
        self.x.net.update({dem: 100.0, rep: 100.0})
        os.makedirs(os.path.join(bot.cfg.status_root, "fair-test"), exist_ok=True)
        off = os.path.join(bot.cfg.status_root, "fair-test", pm.LEAN_OFF)
        open(off, "w").close()
        self.assertEqual({k: round(v) for k, v in self.usd(bot).items() if k != "budget"}, {"party:2028": 80})
        os.remove(off)
        self.assertEqual(len(self.usd(bot)), 3)

    def test_a_full_side_still_lets_the_other_close(self):
        dem = STATES[0]
        bot = self.bot([dem], group_caps={"party": 30.0})
        bot.ledger[dem], bot.recon = pm.Position(100.0, 40.0 * C), pl.Reconciler({dem: 100.0})
        bot.use, bot.group_use = bot.measure()
        self.assertTrue(bot._fits(dem, [pm.Quote("ask", 42 * C, 100.0)]))         # only closes: adds to neither
        self.assertFalse(bot._fits(dem, [pm.Quote("bid", 40 * C, 50.0)]))
        self.assertTrue(bot._fits(dem, [pm.Quote("ask", 42 * C, 150.0)]))         # $29 the other way

    def test_resting_dollars_count_a_share_against_a_shared_bet(self):
        kw = dict(group_caps={"party": 48.0}, rest_share=0.1)
        self.assertEqual(len(self.bot(STATES, **{**kw, "rest_share": 1.0}).compute_selection(
            datetime.now(timezone.utc))[1]), 1)
        bot = self.bot(STATES, **kw)
        bot.cycle()
        self.assertEqual((len(bot.orders), len(bot.selected)), (16, 8))
        self.assertGreater(self.usd(bot)["budget"], 200.0)            # past the limit, were it counted in full
        a = next(iter(bot.selected))
        self.x.fill(a, "ask", 50)
        bot.cycle()
        self.ready(bot)
        bot.cycle()
        party = max(v for k, v in self.usd(bot).items() if k.startswith("party"))
        self.assertTrue(29.0 < party <= 48.0, party)                  # what is held counts in full
        self.assertIn("bid", self.sides(bot, a))
        self.assertLess(sum(1 for s in bot.selected if len(self.sides(bot, s)) == 2), 8)

    def test_more_rests_than_the_cash_until_a_fill_takes_it(self):
        bot = self.bot(STATES)
        self.x.cash = 60.0
        bot.cycle()
        self.assertEqual(len(bot.orders), 16)                         # each market fits it on its own
        self.assertGreater(self.usd(bot)["budget"], 200.0)
        a = next(iter(bot.selected))
        self.x.fill(a, "ask", 50)
        self.x.cash = 12.0                                            # and the exchange clears what that no longer covers
        for oid, o in list(self.x.open.items()):
            if o["marketSlug"] != a:
                self.x.done[oid] = {**self.x.open.pop(oid), "state": "ORDER_STATE_CANCELED"}
        n = len(self.x.bodies)
        for _ in range(3):
            bot.cycle()
            self.ready(bot)
        self.assertEqual(bot.account["buying_power"], 12.0)           # read again at the fill, not five minutes on
        self.assertEqual({(o.slug, o.side) for o in bot.orders.values()}, {(a, "bid")})
        self.assertLessEqual(len(self.x.bodies) - n, 1)               # nothing is sent to be cancelled again
        self.x.cash = 60.0
        bot._account_ts = 0.0
        bot.cycle()
        self.assertEqual(len({o.slug for o in bot.orders.values()}), 8)

    def test_a_pass_places_so_many_orders_and_the_next_one_the_rest(self):
        bot = self.bot(STATES)
        with mock.patch.multiple(pm, PLACES=6, PLACES_TOGETHER=6):
            for n in (6, 12, 16, 16):
                bot.cycle()
                self.assertEqual(len(bot.orders), n)
        life = {o.life for o in bot.orders.values()}
        self.assertTrue(len(life) == 16 and pm.RENEW_FROM <= min(life) and max(life) <= 1.0, life)

    def old(self, bot):
        """Every order is due for renewal, and none has run out."""
        for o in bot.orders.values():
            o.placed_ts -= bot.cfg.order_ttl_s - 2 * bot.cfg.poll_s

    def test_a_pass_renews_the_orders_it_can_place_and_the_rest_stay_up(self):
        """Live 2027-01-01 12:21-12:35Z: after a slow pass hundreds of orders were due. All were cancelled,
        60 a pass were placed, and two thirds of the resting orders were gone."""
        bot = self.bot(STATES)
        bot.cycle()
        self.assertEqual(len(bot.orders), 16)
        self.old(bot)
        was = set(bot.orders)
        with mock.patch.multiple(pm, PLACES=6, PLACES_TOGETHER=6):
            for renewed in (5, 10, 15, 16):                                  # one place in six is kept for a new price
                bot.cycle()
                self.assertEqual((len(bot.orders), len(was - set(bot.orders))), (16, renewed))
        self.assertEqual({(o.slug, o.side) for o in bot.orders.values()}, {(s, side) for s in STATES for side in ("bid", "ask")})

    def test_the_file_that_turns_it_off(self):
        bot = self.bot(STATES)
        bot.cycle()
        self.old(bot)
        os.makedirs(os.path.join(bot.cfg.status_root, "fair-test"), exist_ok=True)
        open(os.path.join(bot.cfg.status_root, "fair-test", pm.RENEW_OFF), "w").close()
        with mock.patch.multiple(pm, PLACES=6, PLACES_TOGETHER=6):
            bot.cycle()
        self.assertEqual(len(bot.orders), 6)                                 # as before: ten sides with nothing

    def test_old_orders_leave_room_for_a_new_price(self):
        bot = self.bot(STATES)
        bot.cycle()
        self.old(bot)
        for s in STATES[-3:]:                                                # the last three in the pass move two cents
            self.x.books[s], self.f.p[s] = book(38, 40), 0.39
        new = {("bid", 38 * C), ("ask", 40 * C)}
        last = lambda: [(o.side, o.price) in new for o in bot.orders.values() if o.slug in STATES[-3:]]
        with mock.patch.multiple(pm, PLACES=6, PLACES_TOGETHER=6):
            bot.cycle()
            self.assertEqual(last(), [True])                                 # none left at the old price, and one is up at the new
            self.assertEqual(len([o for o in bot.orders.values() if o.slug in STATES[:5]]), 10)      # the old ones stayed up
            for _ in range(3):
                bot.cycle()
        self.assertEqual(last(), [True] * 6)
        self.assertEqual(len(bot.orders), 16)

    def test_old_orders_come_back_together_and_all_in_one_pass(self):
        """Jack 2027-01-01: "Renewal fix". Live 20:10-20:20Z: a pass renewed 50 orders, one cancel a
        request, 1,600 rested, passes took a minute or more, and 336 ran out."""
        bot = self.bot(STATES)
        bot.cycle()
        self.old(bot)
        was, n, sent = set(bot.orders), len(self.x.cancelled), len(self.x.together)
        with mock.patch.object(pm.polymarket_us_client, "CREATE_BATCH", 6):
            bot.cycle()
        self.assertEqual((len(bot.orders), len(was & set(bot.orders))), (16, 0))
        self.assertEqual([len(ids) for ids in self.x.cancelled[n:]], [6, 6, 4])           # not sixteen requests
        self.assertEqual({i for ids in self.x.cancelled[n:] for i in ids}, was)
        self.assertEqual(self.x.together[sent:], [6, 6, 4])
        self.assertEqual({(o.slug, o.side) for o in bot.orders.values()}, {(s, side) for s in STATES for side in ("bid", "ask")})
        self.assertGreaterEqual(pm.PLACES_TOGETHER - pm.PLACES_TOGETHER // pm.NEW_KEPT, 240)      # what that day asked of a pass

    def test_the_file_that_sends_each_cancel_alone_again(self):
        bot = self.bot(STATES)
        bot.cycle()
        self.old(bot)
        os.makedirs(os.path.join(bot.cfg.status_root, "fair-test"), exist_ok=True)
        open(os.path.join(bot.cfg.status_root, "fair-test", pm.CANCEL_OFF), "w").close()
        was, n = set(bot.orders), len(self.x.cancelled)
        with mock.patch.multiple(pm, PLACES=6, PLACES_TOGETHER=6):
            bot.cycle()
        self.assertEqual(([len(ids) for ids in self.x.cancelled[n:]], len(bot.orders), len(was - set(bot.orders))), ([1] * 5, 16, 5))

    def test_a_cancel_the_exchange_refuses_leaves_its_orders_up(self):
        bot = self.bot(STATES)
        bot.cycle()
        self.old(bot)
        was = set(bot.orders)
        with mock.patch.object(self.x, "cancel_orders", side_effect=PolymarketUSError(500, "no", "POST", "/v1/orders/batched/cancel")):
            bot.cycle()
        self.assertEqual((set(bot.orders), bot.trouble["cancels refused"]), (was, 16))    # nothing placed beside them
        bot.cycle()
        self.assertEqual((len(bot.orders), len(was & set(bot.orders))), (16, 0))

    def test_once_the_exchange_asks_for_fewer_requests_a_pass_renews_nothing_more(self):
        bot = self.bot(STATES)
        bot.cycle()
        self.old(bot)
        was, n = set(bot.orders), len(self.x.cancelled)
        self.x.answer = 429
        with mock.patch.object(pm.polymarket_us_client, "CREATE_BATCH", 4):
            bot.cycle()
        self.assertEqual([len(ids) for ids in self.x.cancelled[n:]], [4])                 # the other twelve stay up
        self.assertEqual(set(bot.orders), was - set(self.x.cancelled[n]))
        self.x.answer = None
        bot.cycle()
        self.assertEqual((len(bot.orders), len(was & set(bot.orders))), (16, 0))

    def test_a_vote_is_quoted_under_five_cents_and_nothing_else_is(self):
        """Jack 2027-01-01: "bots price band should be extended for elections, just like kalshi"."""
        bot = self.bot([DEM, CUT], bands={"election": (0.01, 0.99)})
        for s in (DEM, CUT):
            self.x.books[s], self.f.p[s] = book(2, 3), 0.025
        bot.cycle()
        self.assertEqual({(o.side, o.price, o.remaining) for o in bot.orders.values() if o.slug == DEM},
                         {("bid", 2 * C, 50.0), ("ask", 3 * C, 25.0)})           # the long shot's ask at half
        self.assertEqual(self.sides(bot, CUT), set())                            # a rate decision keeps 5c to 95c

    def test_the_file_that_keeps_votes_to_the_old_band(self):
        bot = self.bot([DEM], bands={"election": (0.01, 0.99)})
        self.x.books[DEM], self.f.p[DEM] = book(2, 3), 0.025
        bot.cycle()
        self.assertEqual(self.sides(bot, DEM), {"bid", "ask"})
        os.makedirs(os.path.join(bot.cfg.status_root, "fair-test"), exist_ok=True)
        open(os.path.join(bot.cfg.status_root, "fair-test", pm.BAND_OFF), "w").close()
        bot.cycle()
        self.assertEqual(self.sides(bot, DEM), set())                            # at the next pass, and its orders go

    def test_an_event_has_a_limit_of_its_own(self):
        bot = self.bot([CUT, HOLD, HIKE], group_caps={"event": 65.0})
        bot.cycle()
        self.assertEqual(len(bot.selected), 2)
        out = self.rows(bot, "selection")[-1]["skipped"]          # what the limit kept out, and which one
        self.assertEqual({r["slug"] for r in out}, {CUT, HOLD, HIKE} - set(bot.selected))
        self.assertTrue(out[0]["why"].startswith("event:") and out[0]["est_day"] > 0 and out[0]["reserve"] > 0, out)

    def test_the_dashboards_row(self):
        bot = self.bot([DEM])
        bot.cycle()
        self.x.fill(DEM, "bid", 50)
        bot.cycle()
        bot.accrued_day = bot.slug_accrued[DEM] = 0.25
        bot._pnl_ts = 0.0
        bot.write_status()
        bot.write_status()                                          # not due again yet
        rows = self.rows(bot, "pnl")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["day"], rows[0]["rewards"], rows[0]["fills"]), (bot.day, 0.25, 1))
        self.assertEqual(rows[0]["markets"][DEM][0], 0.25)
        self.assertAlmostEqual(rows[0]["markets"][DEM][1], rows[0]["pnl"], 3)
        self.assertEqual(self.rows(bot, "fills")[0]["fair"], 0.41)
        # the day's last word is written before the new day clears it
        bot.day = "2026-01-01"
        bot.update_equity()
        last = self.rows(bot, "pnl")[-1]
        self.assertEqual((last["day"], last["rewards"]), ("2026-01-01", 0.25))
        self.assertEqual(bot.slug_accrued, {})

    def test_a_hold_is_written_once_as_it_starts(self):
        bot = self.bot([CUT, HOLD])
        bot.cycle()
        self.x.fill(CUT, "bid", 50)
        for _ in range(3):
            bot.cycle()
        rows = [r for r in self.rows(bot, "risk") if r["event"] == "hold"]
        self.assertTrue(rows)
        self.assertEqual(len(rows), len({(r["key"], r["side"], r["why"]) for r in rows}), rows)
        self.assertTrue(all(r["until"] > time.time() for r in rows))

    def test_unwind_only(self):
        bot = self.bot([DEM, REP])
        bot.cycle()
        self.x.fill(DEM, "bid", 30)
        bot.cycle()
        open(os.path.join(bot.dir, "UNWIND_ONLY"), "w").close()
        self.ready(bot)
        bot.cycle()
        o, = bot.orders.values()
        self.assertEqual((o.slug, o.side, o.remaining), (DEM, "ask", 30.0))

    def test_deposits_are_not_pnl(self):
        bot = self.bot([DEM])
        bot.cycle()
        self.x.balances = lambda: [{"currency": "USD", "currentBalance": 9000.0, "buyingPower": 9000.0}]
        bot.cycle()
        self.assertEqual(bot.equity, 0.0)

    def test_the_loss_stop_survives_a_restart(self):
        bot = self.bot([DEM])
        bot.cycle()
        bot.ledger[DEM] = pm.Position(0.0, 0.0, -60.0)
        bot.cycle()
        self.assertEqual(self.x.open, {})
        bot._save_state()
        again = self.bot([DEM], root=bot.cfg.status_root, x=self.x)
        self.assertAlmostEqual(again.halted_until, pr.day_end(time.time()), delta=2)
        again.cycle()
        self.assertEqual((self.x.open, round(again.equity, 6)), ({}, -60.0))

    def test_no_loss_stop_when_it_is_set_to_nothing(self):
        """Jack 2027-01-01: "Remove the $150 stop". 0 in the private file = no such stop."""
        bot = self.bot([DEM, CUT], daily_loss=0.0)
        bot.cycle()
        bot.ledger[CUT] = pm.Position(0.0, 0.0, -500.0)
        bot.cycle()
        self.assertEqual((bot.day_halted, bot.halted_until, self.sides(bot, DEM)), (False, 0.0, {"bid", "ask"}))

    def test_taking_the_stop_away_ends_the_days_halt(self):
        bot = self.bot([DEM])
        bot.cycle()
        bot.ledger[DEM] = pm.Position(0.0, 0.0, -60.0)
        bot.cycle()
        self.assertEqual(self.x.open, {})
        bot._save_state()
        again = self.bot([DEM], root=bot.cfg.status_root, x=self.x, daily_loss=0.0)
        self.assertEqual(again.halted_until, 0.0)
        again.cycle()
        self.assertEqual(self.sides(again, DEM), {"bid", "ask"})

    def test_the_loss_stop_outlives_a_kill_and_a_better_price(self):
        bot = self.bot([DEM, CUT])
        bot.cycle()
        bot.ledger[CUT] = pm.Position(0.0, 0.0, -50.5)
        bot.cycle()                                  # no clean exit: only what the pass itself saved
        again = self.bot([DEM, CUT], root=bot.cfg.status_root, x=self.x)
        again.ledger[CUT] = pm.Position(0.0, 0.0, -49.0)
        for _ in range(2):
            again.cycle()
            self.assertEqual(self.x.open, {})
        self.assertTrue(again.day_halted)
        with mock.patch.object(again, "_et_day", lambda: "2098-01-02"):
            again.halted_until = 1.0                 # its midnight has passed
            again.cycle()
        self.assertEqual((again.halted_until, self.sides(again, DEM)), (0.0, {"bid", "ask"}))

    def test_a_side_of_the_book_gone_is_no_loss(self):
        bot = self.bot([DEM, CUT], family_loss=25.0)
        bot.cycle()
        self.x.fill(DEM, "ask", 50)
        bot.cycle()
        was = bot.marks[DEM]
        self.x.books[DEM] = sided([], [99])
        bot.cycle()
        self.assertEqual((bot.marks[DEM], bot.halted_until), (was, 0.0))
        self.x.books[DEM] = sided([60], [99])       # but a real bid above it counts
        bot.cycle()
        self.assertEqual(bot.marks[DEM], 60 * C)

    def test_a_family_out_for_the_day(self):
        bot = self.bot([DEM, CUT], family_loss=20.0)
        bot.cycle()
        bot.ledger[CUT] = pm.Position(0.0, 0.0, -21.0)
        bot.cycle()
        self.assertEqual((self.sides(bot, CUT), self.sides(bot, DEM)), (set(), {"bid", "ask"}))

    def test_a_book_that_cannot_be_read(self):
        bot = self.bot([DEM])
        bot.cycle()
        self.x.fail = 500
        for _ in range(4):
            self.assertEqual(len(self.x.open), 2)
            bot.cycle()
        self.assertEqual(self.x.open, {})


class TestBuffers(LiveCase):
    """Jack 2027-01-01: "Yes add buffer only when necessary and when payoff justifies it and when the
    top of the book is 9c or more from 1/99"."""

    def short(self, slugs=(VAIL,), target=7500, pool=100.0, buffer=300.0, **kw):
        """Books with 900 contracts a side at 40c and 42c, short of the target."""
        x = Exchange(list(slugs))
        for r in x.rows:
            r["timePeriods"][0].update(targetSize=target, rewardPool=pool)
        for s in slugs:
            x.books[s] = sided([40], [42])
        return self.bot(list(slugs), x=x, buffer=buffer, **kw)

    def walls(self, bot, slug=VAIL):
        return sorted((o.side, o.price // C, o.remaining) for o in bot.orders.values()
                      if o.slug == slug and pm.is_buffer(o.side, o.price, o.remaining))

    def real(self, bot, slug=VAIL):
        return sorted((o.side, o.price // C, o.remaining) for o in bot.orders.values()
                      if o.slug == slug and not pm.is_buffer(o.side, o.price, o.remaining))

    BOTH = [("ask", 99, 7300.0), ("bid", 1, 7300.0)]               # 7,500 less the 900 and our 50, and a tenth more
    REAL = [("ask", 42, 50.0), ("bid", 40, 50.0)]

    def test_a_short_side_is_filled_up_first_and_then_quoted(self):
        bot = self.short()
        bot.cycle()
        self.assertEqual((self.walls(bot), self.real(bot)), (self.BOTH, self.REAL))
        self.assertEqual([b["quantity"] for b in self.x.bodies][:2], [7300, 7300])
        self.assertGreater(bot.selected[VAIL].est_rate_s, 0)
        sent = len(self.x.bodies)
        bot.cycle()
        self.assertEqual((len(self.x.bodies), self.x.cancelled), (sent, []))
        bot.write_status()
        with open(os.path.join(bot.dir, "status.json"), encoding="utf-8") as f:
            b = json.load(f)["buffers"]
        self.assertEqual((b["on"], b["usd"], b["max_usd"], b["sides"], b["markets"]), (True, 146.0, 300.0, 2, [VAIL]))
        self.assertGreater(bot.buffer_accrued, 0)
        self.assertAlmostEqual(bot.buffer_accrued, bot.accrued_day)          # all of it: neither side would pay

    def test_without_money_for_it_nothing_changes(self):
        bot = self.short(buffer=0.0)
        bot.cycle()
        self.assertEqual((self.walls(bot), self.real(bot), bot._buffer_status()), ([], [], None))

    def test_only_when_necessary(self):
        bot = self.short(target=950)                                         # our 50 complete it
        bot.cycle()
        self.assertEqual((self.walls(bot), self.real(bot)), ([], self.REAL))
        bot = self.short(target=951)
        bot.cycle()
        self.assertEqual((self.walls(bot), self.real(bot)), ([("ask", 99, 500.0), ("bid", 1, 500.0)], self.REAL))
        bot = self.short()
        self.x.books[VAIL]["bids"][0]["qty"] = "8000"                        # one side only
        bot.cycle()
        self.assertEqual((self.walls(bot), self.real(bot)), (self.BOTH[:1], self.REAL))

    def test_only_when_it_pays(self):
        """7,300 contracts are $73, lost on 1.2% of days: 88c a day, and the pay must be three times that."""
        need = pm.BUFFER_EDGE * pm.BUFFER_CHANCE["ski"] * 73
        share = 50 / 950 / 2                                                 # of the pool, on one side
        for pool, want in ((need / share * 0.97, []), (need / share * 1.03, self.BOTH)):
            bot = self.short(pool=pool)
            bot.cycle()
            self.assertEqual(self.walls(bot), want, pool)

    def test_only_nine_cents_or_more_from_the_wall(self):
        for bid, ask, want in ((10, 12, ["ask", "bid"]), (9, 11, ["ask"]), (88, 90, ["ask", "bid"]), (89, 91, ["bid"])):
            bot = self.short(pool=1000.0)
            self.x.books[VAIL], self.f.p[VAIL] = sided([bid], [ask]), (bid + ask) / 200
            bot.cycle()
            self.assertEqual([w[0] for w in self.walls(bot)], want, bid)
            self.assertEqual([r[0] for r in self.real(bot)], want, bid)

    def test_not_for_kinds_that_jump_or_programs_with_a_maximum_spread(self):
        for kind in ("weather", "crypto", "other"):
            bot = self.short()
            with mock.patch.object(pm.pf, "family", return_value=kind):
                bot.cycle()
            self.assertEqual((self.walls(bot), self.real(bot)), ([], []), kind)
        bot = self.short()
        self.x.rows[0]["timePeriods"][0]["maxSpread"] = 500
        bot.cycle()
        self.assertEqual(self.walls(bot), [])

    def test_the_cap_goes_to_the_best_first(self):
        bot = self.short((VAIL, VAIL2, VAIL3), buffer=150.0)
        self.x.rows[1]["timePeriods"][0]["rewardPool"] = 200.0
        bot.cycle()
        self.assertEqual([s for s in (VAIL, VAIL2, VAIL3) if self.walls(bot, s)], [VAIL2])
        self.assertEqual([self.real(bot, s) for s in (VAIL, VAIL3)], [[], []])
        bot.selected[VAIL] = pm.replace(bot.selected[VAIL2], cand=pm.replace(bot.selected[VAIL2].cand, slug=VAIL))
        self.assertAlmostEqual(bot._buffer_room(VAIL), 150.0 - 146.0)        # what rests elsewhere counts

    def test_one_that_rests_keeps_its_quote(self):
        """2027-01-01: others' buffers took the room of one that was already there, and our order beside it
        came and went every half a minute."""
        bot = self.short((VAIL, VAIL2))
        bot.cycle()
        bot.cfg.buffer = 200.0                                               # less than the 292 that rest
        for s in (VAIL, VAIL2):
            bot.selected[s].buffer = s == VAIL                               # the next ranking wants only one
        sent = len(self.x.bodies)
        bot.cycle()
        self.assertEqual((len(self.x.bodies), self.x.cancelled), (sent, []))
        self.assertEqual([self.real(bot, s) for s in (VAIL, VAIL2)], [self.REAL, self.REAL])
        for o in bot.orders.values():                                        # at their end that counts again
            o.placed_ts -= bot.cfg.order_ttl_s - 2 * bot.cfg.poll_s
        bot.cycle()
        self.assertEqual(self.real(bot, VAIL2), [])

    def test_the_cap_counts_the_other_side_of_the_same_market(self):
        bot = self.short(buffer=150.0, pool=1000.0)
        bot.cycle()
        self.x.books[VAIL]["offers"][0]["qty"] = "8000"                      # no longer needed, and it stays
        self.x.books[VAIL]["bids"][0]["qty"] = "100"                         # needs 8,100 now: 73 + 81 is too much
        bot.cycle()
        self.assertEqual((self.walls(bot), self.real(bot)), (self.BOTH, self.REAL[:1]))
        bot.cfg.buffer = 154.0
        bot.cycle()
        self.assertEqual((self.walls(bot), self.real(bot)), ([self.BOTH[0], ("bid", 1, 8100.0)], self.REAL))

    def test_a_little_more_pay_elsewhere_does_not_move_it(self):
        for pool, want in ((140.0, {VAIL}), (160.0, {VAIL2})):
            bot = self.short((VAIL, VAIL2), buffer=150.0)
            self.x.rows[1]["timePeriods"][0]["rewardPool"] = 90.0
            bot.cycle()
            self.assertEqual([bool(self.walls(bot, s)) for s in (VAIL, VAIL2)], [True, False])
            self.x.rows[1]["timePeriods"][0]["rewardPool"] = pool
            chosen = bot.compute_selection(datetime.now(timezone.utc))[1]
            self.assertEqual({s for s, sel in chosen.items() if sel.buffer}, want)

    def test_a_price_that_comes_near_does_not_pull_it(self):
        """The exchange's rule 7.2(e): no order with the intent to cancel it before it fills."""
        bot = self.short(pool=1000.0)
        self.x.books[VAIL], self.f.p[VAIL] = sided([10], [12]), 0.11
        bot.cycle()
        self.x.books[VAIL], self.f.p[VAIL] = sided([9], [11]), 0.10
        bot.cycle()
        self.assertEqual((self.walls(bot), [r[0] for r in self.real(bot)]), (self.BOTH, ["ask"]))
        for o in bot.orders.values():                                        # it is not renewed there
            o.placed_ts -= bot.cfg.order_ttl_s - 2 * bot.cfg.poll_s
        bodies = len(self.x.bodies)
        bot.cycle()
        new = [float(b["price"]["value"]) for b in self.x.bodies[bodies:] if b["quantity"] >= pm.BUFFER_MIN]
        self.assertEqual(new, [0.99])

    def test_a_sweep_pulls_the_quote_and_leaves_the_buffer(self):
        bot = self.short()
        bot.cycle()
        bot.risk.on_fill(VAIL, "bid", 50.0, 40 * C, True, time.time())
        bot.cancel_held()
        self.assertEqual((self.walls(bot), [r[0] for r in self.real(bot)]), (self.BOTH, ["ask"]))
        bot.halt_market(VAIL, 600, "test")
        self.assertEqual((self.walls(bot), self.real(bot)), (self.BOTH, []))

    def test_the_off_switch_takes_them_down(self):
        bot = self.short()
        bot.cycle()
        open(os.path.join(bot.cfg.status_root, bot.cfg.name, pm.BUFFER_OFF), "w").close()
        bot.cycle()
        self.assertEqual((self.walls(bot), self.real(bot), bot._buffer_status()["on"]), ([], [], False))

    def test_one_that_was_hit(self):
        bot = self.short()
        bot.cycle()
        oid = next(i for i, o in self.x.open.items() if o["quantity"] == 7300 and o["side"] == "ORDER_SIDE_BUY")
        with mock.patch.object(self.x, "resting", lambda slug, side: self.x.open[oid]):
            self.x.fill(VAIL, "bid", 30)
        bot.cycle()
        p = bot.ledger[VAIL]
        self.assertEqual((p.pos, p.avg), (30.0, 1.0 * C))
        self.assertIn(("bid", 1, 7270.0), self.walls(bot))                   # still enough: it stays
        self.assertEqual([r for r in self.real(bot) if r[0] == "ask"], [("ask", 42, 50.0)])

    def test_the_best_price_is_what_closes(self):
        quotes = [pm.Quote("ask", 99 * C, 7300.0), pm.Quote("ask", 42 * C, 50.0)]
        bids, asks = pm.added_by_side(quotes, 50.0)
        self.assertEqual((bids, round(asks, 2)), (0.0, 73.0))                # the 42c closes, the 99c adds
        self.assertEqual(pm.closing_only(quotes, 80.0), [pm.Quote("ask", 42 * C, 50.0)])

    def test_a_restart_knows_them_again(self):
        bot = self.short()
        bot.cycle()
        left = set(self.x.open)
        pm.pf.write_json(os.path.join(bot.dir, "resume.json"), bot._resume_row())
        again = self.bot([VAIL], root=bot.cfg.status_root, x=self.x, buffer=300.0)
        self.assertTrue(again._resume() and again.selected[VAIL].buffer)
        again.cycle()
        self.assertEqual((set(self.x.open), self.walls(again), self.real(again)), (left, self.BOTH, self.REAL))


class TestRiskHooks(LiveCase):
    def test_a_sweep_pulls_the_event_at_once(self):
        bot = self.bot([VAIL, VAIL2])
        bot.cycle()
        self.x.fill(VAIL, "bid", 50)
        n = len(self.x.cancelled)
        bot.sync_booked()
        self.assertEqual((self.sides(bot, VAIL), self.sides(bot, VAIL2)), ({"ask"}, {"ask"}))
        self.assertEqual(len(self.x.cancelled), n + 1)                   # one call, before any book is read

    def test_a_burst_of_trades(self):
        bot = self.bot([VAIL, VAIL2])
        bot.cycle()
        self.x.books[VAIL] = book(40, 42, shares=5000)
        bot.cycle()
        self.assertEqual(sum(bot.risk.counts.values()), 1, bot.risk.counts)
        self.assertEqual(self.sides(bot, VAIL), set())
        # a short hold does not cost the markets their place in the next ranking
        self.assertEqual(len(bot.compute_selection(datetime.now(timezone.utc))[1]), 2)

    def test_the_count_restated_at_half_past_five_is_no_burst(self):
        bot = self.bot([VAIL, VAIL2])
        self.x.books[VAIL] = book(40, 42, shares=70)
        self.x.books[VAIL]["stats"]["lastTradeSetTime"] = "2026-12-31T21:58:03Z"
        bot.cycle()
        again = book(40, 42, shares=5070)
        again["stats"]["lastTradeSetTime"] = "2026-12-31T21:58:03Z"
        self.assertEqual(bot.look(VAIL, again), "")
        self.x.books[VAIL] = again
        bot.cycle()
        self.assertEqual((sum(bot.risk.counts.values()), len(self.sides(bot, VAIL))), (0, 2))
        traded = book(40, 42, shares=5570)                               # and the next real burst counts from there
        traded["stats"]["lastTradeSetTime"] = "2026-12-31T22:40:00Z"
        self.assertEqual(bot.look(VAIL, traded), "burst")
        self.x.books[VAIL] = traded
        bot.cycle()
        self.assertEqual((sum(bot.risk.counts.values()), self.sides(bot, VAIL)), (1, set()))

    def test_net_short_a_person_gets_no_asks(self):
        with mock.patch.object(base._Exchange, "market", lambda s, slug: {
                "orderPriceMinTickSize": "0.01", "minimumTradeQty": "1", "question": slug, "title": "JD Vance"}):
            bot = self.bot([VANCE, VANCE_NOM], group_caps={"person": 100.0})
            bot.cycle()
            self.x.fill(VANCE, "ask", 50)
            bot.cycle()
            self.x.net[VANCE] = -90.0
            bot.ledger[VANCE] = pm.Position(-90.0, 40.0 * C)
            bot.recon = pl.Reconciler(dict(self.x.net))
            self.ready(bot)
            bot.cycle()
        self.assertEqual((self.sides(bot, VANCE) - {"bid"}, self.sides(bot, VANCE_NOM) - {"bid"}), (set(), set()))
        self.assertTrue(bot.risk.unwind)

    def test_holds_survive_a_restart_in_paper_too(self):
        bot = self.bot([VAIL, VAIL2], live=False)
        bot.cycle()
        bot.on_fill(VAIL, "ask", 50, 42 * C, "paper", True)
        bot._save_state()
        again = self.bot([VAIL, VAIL2], live=False, root=bot.cfg.status_root)
        again.cycle()
        self.assertEqual((self.sides(again, VAIL), self.sides(again, VAIL2)), ({"bid"}, {"bid"}))

    def test_drifting_sides_rest_half(self):
        bot = self.bot([DEM])
        bot.cycle()
        bot.mid_hist[DEM] = [(time.time() - 400, 43 * C)]
        bot.cycle()
        self.assertIn(25.0, {o.remaining for o in bot.orders.values()})


class TestStatus(LiveCase):
    def test_status_and_earnings(self):
        bot = self.bot([DEM], group_caps={"party": 200.0})
        self.x.earned = [{"date": "2026-12-30", "marketSlug": DEM, "reward": "1.25", "status": "PAID"},
                         {"date": "2026-12-30", "marketSlug": "october-market", "reward": "9"}]
        bot.cycle()
        self.x.fill(DEM, "bid", 20)
        bot.cycle()
        bot.write_status()
        with open(os.path.join(bot.dir, "status.json"), encoding="utf-8") as f:
            st = json.load(f)
        self.assertEqual((st["mode"], st["limits"]["budget"]), ("live", 1000.0))
        self.assertTrue(st["account"])
        m, = st["markets"]
        self.assertEqual((m["bid"], m["ask"], m["fair"], m["pos"], m["reduce_only"]), (0.4, 0.42, 0.41, 20.0, False))
        self.assertGreater(st["use"]["budget"], 0)
        with open(os.path.join(bot.dir, "earnings.json"), encoding="utf-8") as f:
            days = json.load(f)["days"]
        self.assertEqual(sum(days["2026-12-30"].values()), 1.25)


class TestTradeTape(unittest.TestCase):
    def trade(self, i, ts, state="TRADE_STATE_NEW"):
        return {"id": i, "createTime": iso(ts), "state": state}

    def client(self, rows, size=2):
        self.pages = 0

        def trades(limit=100, cursor=None, **kw):
            at = int(cursor or 0)
            self.pages += 1
            return {"activities": [{"trade": t} for t in rows[at:at + size]],
                    "nextCursor": str(at + size) if at + size < len(rows) else "", "eof": at + size >= len(rows)}
        return mock.Mock(trades=trades)

    def test_pages_until_something_known(self):
        now = time.time()
        rows = [self.trade(str(i), now - i) for i in range(9)]
        tape = pl.TradeTape(now - 100, pm.parse_ts, ["4"])
        self.assertEqual([t["id"] for t in tape.read(self.client(rows))], ["5", "3", "2", "1", "0"])   # 5: listed late
        self.assertEqual(self.pages, 3)

    def test_older_than_the_start_and_dead_rows(self):
        now = time.time()
        rows = [self.trade("a", now), self.trade("b", now - 1, "TRADE_STATE_BUSTED"), self.trade("c", now - 60)]
        self.assertEqual([t["id"] for t in pl.TradeTape(now - 30, pm.parse_ts).read(self.client(rows, 10))], ["a"])

    def test_an_unclaimed_row_is_kept_for_a_while(self):
        now = time.time()
        tape = pl.TradeTape(now - 3600, pm.parse_ts)
        t = self.trade("a", now - 60)
        tape.done(t, False, now)
        self.assertEqual(len(tape.read(self.client([t]))), 1)
        tape.done(t, False, now + 700)
        self.assertEqual(tape.read(self.client([t])), [])


class TestReconciler(unittest.TestCase):
    def test_either_order_counts_once(self):
        r = pl.Reconciler({"a": 10.0})
        self.assertEqual((r.trade("a", 5.0), r.position("a", 15.0)), (5.0, 0.0))
        self.assertEqual((r.position("a", 5.0), r.trade("a", -10.0)), (-10.0, 0.0))

    def test_opposite_moves_are_not_the_same_fill(self):
        r = pl.Reconciler({})
        r.trade("a", 5.0)                                   # bought, not in the position yet
        self.assertEqual(r.position("a", -3.0), -3.0)       # a sale, no row yet


if __name__ == "__main__":
    unittest.main()
