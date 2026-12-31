"""Unit tests for polymarket_sports.py (every scoreboard is a fake)
-- run: python -m unittest test_polymarket_sports"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import unittest
from datetime import date, datetime, timezone

import polymarket_sports as ps

GOALS, POINTS = "aachc-nhl-plrgoals40-2027-04-10-artpan", "aachc-nhl-plrpts100-2027-04-10-artpan"
OPENING, SEASON = "asscmlb-mlb-openingday-2027-08-31-mar31", "agpcmlb-mlb-seasongames-2027-12-31-gt1215"


def et(*a):
    return datetime(*a, tzinfo=ps.ET).timestamp()


def game(gid, start, state="pre", **kw):
    """One game as ESPN's scoreboard has it."""
    at = datetime.fromtimestamp(start, timezone.utc)
    return {"id": gid, "date": f"{at:%Y-%m-%dT%H:%MZ}", "status": {"type": {"state": state, "name": "STATUS_" + state.upper(), **kw}}}


class TestBets(unittest.TestCase):
    def test_every_shape(self):
        for slug, want in (
                (GOALS, ("KXNHLSEASONGOALS-27C40", "name", None, "nhl-2027-artpan", "NHL", date(2027, 4, 10))),
                (POINTS, ("KXNHLSEASONPPTS-27C100", "name", None, "nhl-2027-artpan", "NHL", date(2027, 4, 10))),
                (SEASON, ("KXMLBSEASONGAMES-27", "strike", 1215.0, "KXMLBSEASONGAMES-27", None, date(2027, 12, 31))),
                (OPENING, ("KXMLBOPENINGDAY-27", "ticker", "27APR01", "KXMLBOPENINGDAY-27", "MLB", date(2027, 3, 31))),
                (OPENING.replace("mar31", "jul12"), ("KXMLBOPENINGDAY-27", "ticker", "27JUL13", "KXMLBOPENINGDAY-27", "MLB", date(2027, 7, 12)))):
            self.assertEqual(tuple(ps.bet(slug)), want, slug)

    def test_other_sport_is_none_of_them(self):
        for slug in ("aachc-nhl-plrassists60-2027-04-10-conmcd", "asscmlb-mlb-openingday-2027-08-31-feb30", "asscmlb-mlb-openingday-2027-08-31-zzz31",
                     "agpcmlb-mlb-seasongames-2027-13-31-gt600", "agpcmlb-mlb-seasongames-2027-12-31-lt600", "tec-mlb-nlds-sd-mil-2026-10-09-w-sd",
                     "aachc-nba-plrpts100-2027-04-10-x", "cbbc-duke-unc", ""):
            self.assertIsNone(ps.bet(slug), slug)

    def test_the_last_day_is_out(self):
        b = ps.bet(OPENING)
        self.assertIsNone(ps.past(b, date(2027, 3, 30)))
        for day in (date(2027, 3, 31), date(2027, 4, 2)):
            self.assertIn("passed", ps.past(b, day))


class TestGames(unittest.TestCase):
    def setUp(self):
        self.boards, self.urls, self.logs = {}, [], []
        self.games = ps.Games(get=self.get, log=self.logs.append)

    def get(self, url):
        self.urls.append(url)
        day = url.rsplit("=", 1)[1]
        if isinstance(self.boards.get(day), Exception):
            raise self.boards[day]
        return {"events": self.boards.get(day, [])}

    def tick(self, now, *leagues):
        self.games.tick(leagues or ("NHL",), now)
        if self.games._thread:
            self.games._thread.join(10)

    def test_out_from_a_games_start_until_15_minutes_after_its_end(self):
        start = et(2026, 12, 31, 14)
        self.assertEqual(self.games.out("NHL", start), "no NHL scoreboard to go by")
        self.assertIsNone(self.games.out(None, start))                      # a bet no game moves
        self.boards["20261231"] = [game("1", start)]
        self.tick(start - 600)
        self.assertEqual([self.games.out("NHL", start + s) for s in (-1, 0, 1200)], [None, "NHL games are on", "NHL games are on"])       # no read in between
        end = start + 9000
        self.boards["20261231"] = [game("1", start, "in")]
        self.tick(end - 60)
        self.assertIn("are on", self.games.out("NHL", end - 60))
        self.boards["20261231"] = [game("1", start, "post", completed=True)]
        self.tick(end)
        self.assertEqual([bool(self.games.out("NHL", end + s)) for s in (0, ps.COOLDOWN_S - 1, ps.COOLDOWN_S)], [True, True, False])
        self.tick(end + 600)                                                # its end counts from the first look
        self.assertIsNone(self.games.out("NHL", end + ps.COOLDOWN_S))

    def test_one_game_of_several_is_enough(self):
        a, b = et(2026, 12, 31, 14), et(2026, 12, 31, 21)
        self.boards["20261231"] = [game("1", a, "post"), game("2", b)]
        self.games.ended["1"] = a + 9000
        self.tick(b - 600)
        self.assertEqual([bool(self.games.out("NHL", x)) for x in (b - 600, b - 1, b)], [False, False, True])

    def test_what_is_no_game(self):
        now = et(2026, 12, 31, 20)
        self.boards["20261231"] = [game("1", now - 3600, "post", name="STATUS_POSTPONED"), game("2", now - 3600, name="STATUS_CANCELED"),
                                   game("3", now - 5 * 3600, "post")]       # over since long before our first look
        self.tick(now)
        self.assertIsNone(self.games.out("NHL", now))
        self.boards["20261231"] = [{"id": "4", "date": "soon", "status": {"type": {"state": "in"}}}]
        self.tick(now + ps.QUIET_S)
        self.assertIn("are on", self.games.out("NHL", now + ps.QUIET_S))

    def test_after_midnight_last_nights_games_count(self):
        late = et(2026, 12, 31, 22)
        self.boards["20261231"] = [game("1", late, "in")]
        self.tick(late + 9000)                                              # 00:30
        self.assertEqual([u.rsplit("=", 1)[1] for u in self.urls], ["20270101", "20261231"])
        self.assertIn("are on", self.games.out("NHL", late + 9000))
        self.tick(et(2027, 1, 1, 4))
        self.assertEqual(self.urls[-1].rsplit("=", 1)[1], "20270101")
        self.assertIsNone(self.games.out("NHL", et(2027, 1, 1, 4)))

    def test_how_often_it_is_read(self):
        start = et(2026, 12, 31, 14)
        self.boards["20261231"] = [game("1", start, "in"), game("2", start + 7200, "in")]
        self.tick(start)
        for now, due in ((start + 60, False), (start + ps.QUIET_S, True)):
            self.assertEqual(self.games.due("NHL", now), due)
        late = start + 7200 + ps.SHORTEST_S                                 # from here the last one can end
        self.tick(late)
        self.assertEqual([self.games.due("NHL", late + s) for s in (59, 60)], [False, True])
        n = len(self.urls)
        self.tick(late + 10, "NHL")
        self.assertEqual(len(self.urls), n)
        self.tick(late + 10, "MLB")
        self.assertIn("baseball/mlb", self.urls[-1])

    def test_a_failed_read_keeps_the_last_one_until_it_is_old(self):
        now = et(2026, 12, 31, 10)
        self.tick(now)
        self.boards["20261231"] = OSError("down")
        self.tick(now + ps.QUIET_S)
        self.assertEqual((len(self.logs), "down" in self.logs[0]), (1, True))
        self.assertFalse(self.games.due("NHL", now + ps.QUIET_S + 59))      # tried a minute ago
        self.assertEqual([self.games.out("NHL", now + s) for s in (ps.MAX_AGE_S, ps.MAX_AGE_S + 1)], [None, "no NHL scoreboard to go by"])

    def test_a_board_that_says_nothing_is_no_board(self):
        self.games._get = lambda url: {}
        self.tick(et(2026, 12, 31, 10))
        self.assertIn("no NHL scoreboard", self.games.out("NHL", et(2026, 12, 31, 10)))

    def test_the_next_run_has_the_same_answer(self):
        start = et(2026, 12, 31, 14)
        self.boards["20261231"] = [game("1", start, "post"), game("2", start + 9900)]
        self.tick(start + 9000)
        again = ps.Games(get=self.get, log=self.logs.append)
        again.load(json.loads(json.dumps(self.games.dump())))
        self.assertEqual((again.boards, again.ended), (self.games.boards, self.games.ended))
        self.assertEqual([bool(again.out("NHL", start + 9000 + s)) for s in (0, 899, 900)], [True, True, True])        # the second one is on by then
        again.load({})
        self.assertEqual((again.boards, again.ended), ({}, {}))


if __name__ == "__main__":
    unittest.main()
