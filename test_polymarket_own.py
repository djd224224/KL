"""Unit tests for polymarket_own.py -- run: python -m unittest test_polymarket_own"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import unittest
from datetime import date, datetime, timezone

import polymarket_own as po

HORMUZ, SUEZ = "stsc-hormuz-week-2027-01-10-gte20lt40", "stsc-suez-highavg-2027-01-31-gt45"
BOC, FED27, NEXT = "rdc-boc-2027-03-03-cut25", "rvcus-fedfnds-ondt-2027-06-30-gt3pt5", "cbpac-cut-boj-2027-06-30"
GOV, VP = "enwc-uspgov-nom-rep-ms-2027-08-03-annsmi", "enwc-usp-vp-nom-dem-2028-08-01-annsmi"
BIRTHS, HOT, UNIONS, VAX = "gfrc-us-2026-gt1pt6", "trc-hottest-2027-1st", "unmbc-us-2026-gt10pct", "lawec-anyst-vaxmandban-2027-12-31"


def et(*a):
    return datetime(*a, tzinfo=po.ET)


def book(bid, ask):
    """Both sides, prices in pips."""
    return [(round(bid * po.PIPS), 500.0)] if bid else [], [(round(ask * po.PIPS), 500.0)] if ask else []


class TestKinds(unittest.TestCase):
    def test_what_is_quoted_as_kalshis_bot_would(self):
        for slug, want in ((HORMUZ, "ships"), (BOC, "macro"), (NEXT, "macro"), (FED27, "macro"), ("rvcusd-fed-2027-12-31-gte2", "macro"), (UNIONS, "macro"),
                           (GOV, "elections"), ("ussewc-mn-2027-11-02-dem", "elections"), ("mlaec-x-2027-05-01-a", "elections"),
                           (BIRTHS, "other"), (HOT, "other"), (VAX, "other")):
            self.assertEqual(po.family(slug), want, slug)

    def test_what_is_not(self):
        for slug in (VP, "kpic-nvda-q4rev-2027-03-01-gt1", "cpc-btc-100k-01-31-2027", "aimrc-x", "apdc-x-2027-01-31", "aaagaspc-x", "cranc-x",
                     "lawec-anyst-other-2027-12-31", "lawec-usfarmbill-2026-12-31", "tac-oscars-2027-03-14-x", "stscx-a", "skistc-vail-2027-01-15-100in", ""):
            self.assertEqual(po.family(slug), "", slug)

    def test_events_winners_and_directions(self):
        self.assertEqual([po.event_of(s) for s in (HORMUZ, BOC, VAX, HOT)],
                         ["stsc-hormuz-week-2027-01-10", "rdc-boc-2027-03-03", "lawec-anyst-vaxmandban", "trc-hottest-2027"])
        self.assertEqual([po.exclusive(s) for s in (BOC, GOV, HOT, HORMUZ, FED27, NEXT, VAX)], [True, True, True, False, False, False, False])
        for slug, want in ((HORMUZ, 1), ("stsc-suez-week-2027-01-10-lte20", -1), (BOC, -1), ("rdc-boc-2027-03-03-hike25", 1), ("rdc-boc-2027-03-03-nochng", 0),
                           (NEXT, -1), ("rvcusd-fed-2027-12-31-eq0", -1), ("ussewc-mn-2027-11-02-dem", 1), ("ussewc-mn-2027-11-02-rep", -1), ("stsc-suez-clsd-2027-01-31", -1)):
            self.assertEqual(po.direction(slug), want, slug)

    def test_every_bet_on_one_strait_is_one_group(self):
        self.assertEqual(po.groups(HORMUZ), po.groups("stsc-hormuz-highw-2027-01-17-gt60"))
        self.assertEqual(po.groups("stsc-bab-el-mandeb-week-2027-01-10-gt20"), ["region:bab-el-mandeb"])
        self.assertNotEqual(po.groups(SUEZ), po.groups(HORMUZ))
        self.assertEqual(po.groups(BOC), [])


class TestClock(unittest.TestCase):
    def setUp(self):
        self.own = po.OwnBook()

    def out(self, slug, *at):
        return bool(self.own.aside(slug, et(*at)))

    def test_ships_leave_for_the_last_two_days_of_their_period(self):
        # PortWatch's 9 January begins at 19:00 ET on the 8th
        self.assertEqual([self.out(HORMUZ, *at) for at in ((2027, 1, 8, 18, 59), (2027, 1, 8, 19, 0), (2027, 1, 10, 12), (2027, 1, 12))], [False, True, True, True])
        self.assertEqual([self.out(SUEZ, *at) for at in ((2027, 1, 29, 18), (2027, 1, 29, 20))], [False, True])
        self.assertTrue(self.own.aside(HORMUZ, datetime(2027, 1, 9, 0, 0, tzinfo=timezone.utc)))
        self.assertFalse(self.own.aside(HORMUZ, datetime(2027, 1, 8, 23, 59, tzinfo=timezone.utc)))

    def test_a_bank_from_the_day_before_it_decides(self):
        self.assertEqual([self.out(BOC, *at) for at in ((2027, 3, 1, 23), (2027, 3, 2, 0), (2027, 3, 3, 9), (2027, 3, 4))], [False, True, True, True])

    def test_what_follows_a_bank_knows_its_days_from_the_list(self):
        self.assertIn("not known", self.own.aside(FED27, et(2027, 1, 5)))
        self.own.learn(["rdc-usfed-fomc-2027-01-27-cut25", "rdc-usfed-fomc-2027-03-17-nochng", "rdc-boj-2027-01-22-hike25", BOC, HORMUZ], date(2027, 1, 5))
        self.assertEqual(self.own.decisions, {"usfed": ["2027-01-27", "2027-03-17"], "boj": ["2027-01-22"], "boc": ["2027-03-03"]})
        # the Fed on the day; the others from the day before, Tokyo's morning being New York's evening
        self.assertEqual([self.out(FED27, 2027, 1, d) for d in (26, 27, 28)], [False, True, False])
        self.assertEqual([self.out(NEXT, 2027, 1, d) for d in (20, 21, 22, 23)], [False, True, True, False])
        self.assertEqual([self.out("cbpac-cut-fed-2027-06-30", 2027, 1, d) for d in (26, 27)], [False, True])
        self.assertTrue(self.out("cbpac-cut-snb-2027-06-30", 2027, 1, 5))
        self.own.learn([BOC], date(2027, 1, 22))                 # off the list, still to come
        self.assertEqual(self.own.decisions["boj"], ["2027-01-22"])
        self.own.learn([BOC], date(2027, 1, 23))
        self.assertNotIn("boj", self.own.decisions)

    def test_a_vote_leaves_six_days_before(self):
        self.assertEqual([self.out(GOV, 2027, 7, d) for d in (27, 28)], [False, True])
        self.assertTrue(self.out(GOV, 2027, 8, 4))

    def test_the_slow_counts(self):
        self.assertEqual([self.out(HOT, *at) for at in ((2027, 11, 30), (2027, 12, 1), (2028, 1, 2))], [False, True, True])
        self.assertEqual([self.out(BIRTHS, *at) for at in ((2027, 3, 31), (2027, 4, 1))], [False, True])
        self.assertEqual([self.out(UNIONS, 2027, *at) for at in ((1, 14), (1, 15), (2, 28), (3, 1))], [False, True, True, False])
        self.assertEqual([self.out(VAX, 2027, 12, d) for d in (30, 31)], [False, True])

    def test_no_day_no_quote(self):
        for slug in ("stsc-suez-soon-gt4", "enwc-uspres-nom-dem-2032-annsmi", "stsc-suez-week-2027-02-31-gt4", "trc-hottest-ever", "gfrc-us-ever"):
            self.assertTrue(self.out(slug, 2027, 1, 5), slug)

    def test_kalshis_weekly_closure_is_no_matter_here(self):
        self.assertFalse(self.out(HORMUZ, 2026, 12, 31, 4))


class TestSlowMiddle(unittest.TestCase):
    T = 1_000_000.0

    def setUp(self):
        self.own = po.OwnBook()

    def saw(self, minutes, bid, ask):
        self.own.saw(HORMUZ, *book(bid, ask), self.T + minutes * 60)

    def price(self, minutes, **kw):
        p, _, why = self.own.price(HORMUZ, self.T + minutes * 60, **kw)
        return p if p is None else round(p, 4), why

    def test_it_is_followed_before_it_is_quoted(self):
        self.assertIn("not read yet", self.price(0)[1])
        self.saw(0, 0.40, 0.44)
        self.assertEqual((self.price(0), self.price(0, young=True)), ((None, "its own price is followed for too short a time"), (0.42, "")))
        self.assertIsNone(self.price(24)[0])                     # time alone is not a second look
        self.saw(24, 0.40, 0.44)
        self.assertIsNone(self.price(24)[0])
        self.saw(25, 0.40, 0.44)
        self.assertEqual(self.price(25), (0.42, ""))

    def test_a_jump_leaves_it_behind_for_hours(self):
        self.saw(0, 0.40, 0.44)
        self.saw(30, 0.40, 0.44)
        for m in range(60, 60 + 24 * 60 + 1, 30):
            self.saw(m, 0.60, 0.64)
            if m == 180:
                self.assertAlmostEqual(self.price(m)[0], 0.42 + 0.20 * (1 - 2.71828 ** (-2.5 / 24)), places=3)
        self.assertAlmostEqual(self.price(60 + 24 * 60)[0], 0.42 + 0.20 * (1 - 2.71828 ** (-24.5 / 24)), places=3)       # over 3c away still

    def test_a_wide_or_empty_book_is_no_price(self):
        self.saw(0, 0.40, 0.55)
        self.assertEqual(self.own.rows, {})
        self.saw(0, 0.40, 0.44)
        self.saw(30, 0.41, 0.45)
        for bid, ask in ((0.40, 0.55), (None, 0.45), (0.40, None)):
            self.saw(31, bid, ask)
            self.assertEqual(self.price(31), (None, "one-sided or wide book"))
        self.saw(32, 0.40, 0.44)
        self.assertEqual(self.price(32)[1], "")                  # back at once: it was followed all along
        self.saw(33, 0.40, 0.50)                                 # 10c is not too wide
        self.assertEqual(self.price(33)[1], "")

    def test_an_old_look_is_no_price_and_a_very_old_one_starts_again(self):
        self.saw(0, 0.40, 0.44)
        self.saw(30, 0.40, 0.44)
        self.assertEqual([self.price(m)[0] is None for m in (80, 81)], [False, True])
        self.saw(30 + 300, 0.50, 0.54)                           # five hours: followed on
        self.assertTrue(0.42 < self.price(330)[0] < 0.45)
        self.saw(330 + 361, 0.50, 0.54)                          # six: from the price of now
        self.assertEqual((self.price(691)[0], self.price(691, young=True)[0]), (None, 0.52))
        self.saw(680, 0.10, 0.14)                                # an answer that came late
        self.assertEqual(self.price(691, young=True)[0], 0.52)

    def test_which_books_a_ranking_reads(self):
        due = lambda m: self.own.due(HORMUZ, self.T + m * 60)    # noqa: E731
        self.assertEqual(due(0), 0.0)
        self.saw(0, 0.40, 0.44)
        self.own.found(HORMUZ, True, self.T)
        self.assertEqual(due(0), -1.0)
        self.own.found(HORMUZ, False, self.T)
        self.assertEqual((due(119), due(120)), (None, self.T))
        self.assertEqual(self.price(119), (None, "nothing to quote at the last look"))
        self.own.found(HORMUZ, True, self.T + 120 * 60)
        self.assertEqual(due(121), -1.0)

    def test_what_left_the_list_is_forgotten(self):
        self.saw(0, 0.40, 0.44)
        self.own.found(HORMUZ, False, self.T)
        self.own.tidy({HORMUZ}, self.T + 60)
        self.assertEqual((len(self.own.rows), len(self.own.dull)), (1, 1))
        self.own.tidy({HORMUZ}, self.T + po.BOOK_KEPT_S + 1)     # nobody read it; that it was dull is still known
        self.assertEqual((len(self.own.rows), len(self.own.dull)), (0, 1))
        self.own.tidy(set(), self.T + 60)
        self.assertEqual(self.own.dull, {})

    def test_the_next_run_goes_on_from_there(self):
        self.saw(0, 0.40, 0.44)
        self.saw(30, 0.40, 0.44)
        self.own.found(SUEZ, False, self.T)
        self.own.learn([BOC], date(2027, 1, 5))
        again = po.OwnBook()
        again.load(json.loads(json.dumps(self.own.dump())))
        self.assertEqual((again.dump(), again.price(HORMUZ, self.T + 1800)[0]), (self.own.dump(), self.own.price(HORMUZ, self.T + 1800)[0]))
        again.load({})
        self.assertEqual(again.rows, {})


if __name__ == "__main__":
    unittest.main()
