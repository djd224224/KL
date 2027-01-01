"""Unit tests for polymarket_own.py -- run: python -m unittest test_polymarket_own"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timezone
from unittest import mock

import polymarket_own as po

HORMUZ, SUEZ = "stsc-hormuz-week-2027-01-10-gte20lt40", "stsc-suez-highavg-2027-01-31-gt45"
HOME = "hpizlw-miamizhvi-dec-2027-01-16-gt475k"
BOC, FED27, NEXT = "rdc-boc-2027-03-03-cut25", "rvcus-fedfnds-ondt-2027-06-30-gt3pt5", "cbpac-cut-boj-2027-06-30"
GOV, VP = "enwc-uspgov-nom-rep-ms-2027-08-03-annsmi", "enwc-usp-vp-nom-dem-2028-08-01-annsmi"
BIRTHS, HOT, UNIONS, VAX = "gfrc-us-2026-gt1pt6", "trc-hottest-2027-1st", "unmbc-us-2026-gt10pct", "lawec-anyst-vaxmandban-2027-12-31"
FILM, SONG, BOND = "rotc-t-artifi-2027-01-11-gte75", "sbhscd-biggame-firstsong-2027-02-14-x", "fcrcjb-nextbondgirl-2027-12-31-x"
LIST28, RUBIO = "cranc-uspres28-12-31-2027-marrub", "cranc-uspres28-marrub-2027-03-31"
SEC, STAFF, GPT = "apdc-seaduf-sectrans-2027-03-31", "apdc-trumpadmin-2026-kashpatel", "aimc-openai-gpt-7-2027-03-31"
FLU, EGGS, CAGDP = "aidcus-hpai-iowa-commercial-2027-01-31", "eggpc-useggs-dec-2027-01-13-gt2pt35", "gdpc-cagdp-nov-mom-2027-01-29-gt0pt1pct"
JOBS_JP, DEBT, TARIFF = "urc-jpunemp-december-2027-01-29-gt2pt5pct", "tpdoc-usdebt-hi-2027-12-31-gte44t", "cusdc-ustariff-fy2027-gte250b"
EPS, REV, GTA = "kpic-nvda-q4eps-2027-02-24-above-2pt1", "kpic-nvda-q4rev-2027-02-24-above-80b", "kpic-ttwo-gta6units-2027-03-31-gte100m"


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
        for slug in (VP, "cpc-btc-100k-01-31-2027", "aimrc-x", "apdc-x-2027-01-31", "aaagaspc-x", "lawec-anyst-other-2027-12-31",
                     "lawec-usfarmbill-2026-12-31", "tac-oscars-2027-03-14-x", "stscx-a", "skistc-vail-2027-01-15-100in", ""):
            self.assertEqual(po.family(slug), "", slug)

    def test_what_is_quoted_because_kalshis_bot_does(self):
        for slug, family, series, nights in (
                (FILM, "shows", "KXRT", False), (SONG, "shows", "KXFIRSTSUPERBOWLSONG", False), ("sbhscd-biggame-setlist-2027-02-14-x", "shows", "KXSBSETLISTS", False),
                (LIST28, "politicians", "KXPRESRUN", False), (RUBIO, "politicians", "KXPRESRUN", False), (BOND, "shows", "KXPERFORMROLE007", True),
                (SEC, "politicians", "KXTRUMPADMINLEAVE", True), (STAFF, "politicians", "KXTRUMPADMINLEAVE", True), (GPT, "companies", "KXGPT", True),
                (EPS, "companies", "KXAVGOEPS", True), (REV, "companies", "KXAVGOREV", True), ("kpic-nvda-fy28dcrev-2028-02-23-above-400b", "companies", "KXNVDADCREV", True),
                (GTA, "companies", "KXGTA6UNITS", True)):
            got = po.as_kalshi(slug)
            self.assertEqual((po.family(slug), series in got[0], got[1]), (family, True, nights), slug)
        for slug in (HORMUZ, BOC, GOV, ""):
            self.assertIsNone(po.as_kalshi(slug), slug)

    def test_the_rest_of_those_kinds_stays_out(self):
        """Kalshi's bot holds them, or has never quoted one."""
        for slug in ("apdc-jenhua-nvda-ceo-again-2027-12-31", "apdc-andburpm-2027-06-30", "aimc-anthropic-claude-6-2027-03-31", "sbhacd-x-2027-02-14",
                     "kpic-googl-fy27capexg-2027-02-04-above-275b", "kpic-ant-q4rev-2027-02-25-above-20pt5b", "kpic-oai-q4rev-2027-02-25-above-20b",
                     "kpic-nvda-q4gm-2027-02-24-above-75pct", "kpic-tsla-dlvs-2027-01-02-above-400k"):
            self.assertEqual((po.family(slug), po.as_kalshi(slug)), ("", None), slug)

    def test_only_asks_on_who_runs_in_2028(self):
        self.assertEqual([po.asks_only(s) for s in (LIST28, "cranc-uspres28-12-31-2026-jdvan", RUBIO, FILM, "ewc-usp-party-2028-11-07-dem")], [True, True, False, False, False])

    def test_the_day_in_a_slug(self):
        self.assertEqual([po.day_of(s) for s in (FILM, LIST28, STAFF, HORMUZ, "trc-hottest-2027-1st", "stsc-suez-week-2027-02-31-gt4", "cranc-uspres28-13-31-2027-x")],
                         [date(2027, 1, 11), date(2027, 12, 31), date(2026, 12, 31), date(2027, 1, 10), None, None, None])

    def test_a_politician_is_named_by_the_question(self):
        for slug, question, title, want in (
                (RUBIO, "Marco Rubio Announces a Presidential Run by...?", "March 31, 2027", "Marco Rubio"), (SEC, "Sean Duffy Announced Out by...?", "March 31", "Sean Duffy"),
                ("cranc-uspres28-aleoca-2027-03-31", "AOC Announces a Presidential Run by...?", "March 31", "Alexandria Ocasio-Cortez"),
                (LIST28, "Who Will Announce a Presidential Run Before 2028?", "Marco Rubio", "Marco Rubio"), (SEC, "", "March 31", "March 31"),
                (FILM, "Marco Rubio Announces a Presidential Run", "75 or more", "75 or more")):
            self.assertEqual(po.title_of(slug, question, title), want, slug)

    def test_home_values(self):
        self.assertEqual((po.family(HOME), po.event_of(HOME), po.exclusive(HOME), po.direction(HOME)), ("homes", "hpizlw-miamizhvi-dec-2027-01-16", False, 1))
        self.assertEqual(po.groups(HOME), po.groups("hpizlw-austinzhvi-dec-2027-01-16-gt405k"))         # one file has every city
        self.assertNotEqual(po.groups(HOME), po.groups("hpizlw-miamizhvi-jan-2027-02-16-gt475k"))
        self.assertFalse(po.family("hpizlw-us-rent-2027-01-16-gt2k"))

    def test_events_winners_and_directions(self):
        self.assertEqual([po.event_of(s) for s in (HORMUZ, BOC, VAX, HOT)],
                         ["stsc-hormuz-week-2027-01-10", "rdc-boc-2027-03-03", "lawec-anyst-vaxmandban", "trc-hottest-2027"])
        self.assertEqual([po.exclusive(s) for s in (BOC, GOV, HOT, HORMUZ, FED27, NEXT, VAX)], [True, True, True, False, False, False, False])
        self.assertEqual([po.exclusive(s) for s in (SONG, BOND, "sbhscd-biggame-setlist-2027-02-14-x", LIST28, EPS, FILM)], [True, True, False, False, False, False])
        for slug, want in ((HORMUZ, 1), ("stsc-suez-week-2027-01-10-lte20", -1), (BOC, -1), ("rdc-boc-2027-03-03-hike25", 1), ("rdc-boc-2027-03-03-nochng", 0),
                           (NEXT, -1), ("rvcusd-fed-2027-12-31-eq0", -1), ("ussewc-mn-2027-11-02-dem", 1), ("ussewc-mn-2027-11-02-rep", -1), ("stsc-suez-clsd-2027-01-31", -1)):
            self.assertEqual(po.direction(slug), want, slug)

    def test_every_bet_on_one_strait_is_one_group(self):
        self.assertEqual(po.groups(HORMUZ), po.groups("stsc-hormuz-highw-2027-01-17-gt60"))
        self.assertEqual(po.groups("stsc-bab-el-mandeb-week-2027-01-10-gt20"), ["region:bab-el-mandeb"])
        self.assertNotEqual(po.groups(SUEZ), po.groups(HORMUZ))
        self.assertEqual(po.groups(BOC), [])

    def test_one_companys_report_is_one_group(self):
        self.assertEqual((po.groups(EPS), po.groups(REV)), (["release:nvda-2027-02-24"],) * 2)
        self.assertNotEqual(po.groups(EPS), po.groups("kpic-amd-q4eps-2027-02-24-above-1"))
        self.assertNotEqual(po.groups(EPS), po.groups("kpic-nvda-q1eps-2027-05-26-above-2"))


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

    def test_the_shutdown_market_leaves_a_week_before_funding_runs_out(self):
        """Jack 2027-01-01: "Quote government shutdown at 50". Its name carries two dates and neither is the
        last funded day, 2027-03-19: votes decide it, so it leaves as a vote does."""
        gov, = po.NAMED
        self.assertEqual((po.family(gov), po.day_of(gov), bool(po.ONE_PERSON.match(gov))), ("other", date(2027, 3, 19), False))
        self.assertEqual([self.out(gov, *at) for at in ((2027, 1, 1, 16), (2027, 1, 15, 12), (2027, 3, 12, 23, 59), (2027, 3, 13, 0, 0), (2027, 3, 19, 12), (2027, 3, 21))],
                         [False, False, False, True, True, True])
        self.assertIn("this week", self.own.aside(gov, et(2027, 3, 13, 9)))

    def test_which_markets_are_published_figures(self):
        """Jack 2027-01-01, of "the two bird-flu markets and the government-statistics markets at 50 a side": "Yes"."""
        for slug, how, day in ((FLU, "period", date(2027, 1, 31)), (EGGS, "release", date(2027, 1, 13)), (CAGDP, "release", date(2027, 1, 29)),
                               (JOBS_JP, "release", date(2027, 1, 29)), (DEBT, "period", date(2027, 12, 31)), (TARIFF, "period", date(2027, 9, 30)),
                               ("snapc-ussnap-40m-2027-12-31-gte40m", "period", date(2027, 12, 31)), ("dccc-measles-us-2027-12-31-gt5000", "period", date(2027, 12, 31)),
                               ("rncpc-usrentcpi-fall-2027-yes", "period", date(2027, 12, 31)), ("rxcpc-usrxcpi-fall-2027-yes", "period", date(2027, 12, 31)),
                               ("gbapc-usbeef-lw-yr-2026-12-31-lte6pt60", "period", date(2026, 12, 31)), ("unrtc-usunemp-sa-hi-yr-2026-12-31-gte4pt6", "period", date(2026, 12, 31)),
                               ("hucmc-uscompl-2026-gte1pt30m", "period", date(2026, 12, 31)), ("gdpc-us-ann-2026-gt2pt6", "period", date(2026, 12, 31))):
            self.assertEqual((po.figure(slug), po.family(slug), po.day_of(slug), bool(po.ONE_PERSON.match(slug))), (how, "figures", day, False), slug)
        # Kalshi lists these too, and the rest has no rule here
        for slug in ("gdpc-us-saa-q4-2027-01-28-gt2pt0", "urc-usunemp-sa-december-2027-01-08-gt4pt0pct", "urc-mxunemp-december-2027-01-21-gt2pt5pct",
                     "cpic-us-yoy-dec-2027-01-13-gt2pt9", "eggpc-uk-dec-2027-01-13-gt2", "aidcus-measles-iowa-2027-01-31", BOC, HORMUZ, FILM):
            self.assertEqual((po.figure(slug), po.family(slug) == "figures"), (None, False), slug)

    def test_a_figures_strikes_are_one_bet(self):
        self.assertEqual(po.groups(EGGS), po.groups("eggpc-useggs-dec-2027-01-13-gt2pt45"))
        self.assertEqual(po.groups(FLU), po.groups("aidcus-hpai-iowa-commercial-2027-02-28"))             # one outbreak settles both deadlines
        self.assertEqual(po.groups(FLU), ["release:aidcus-hpai-iowa-commercial"])
        self.assertNotEqual(po.groups(EGGS), po.groups("eggpc-useggs-jan-2027-02-10-gt2pt35"))
        self.assertNotEqual(po.groups(DEBT), po.groups(TARIFF))
        self.assertEqual([po.exclusive(s) for s in (JOBS_JP, EGGS, FLU, DEBT)], [True, False, False, False])       # above, below or the same
        for slug, want in ((JOBS_JP, 1), ("urc-jpunemp-december-2027-01-29-lt2pt5pct", -1), ("urc-jpunemp-december-2027-01-29-eq2pt5pct", 0), (EGGS, 1),
                           (DEBT, 1), ("gbapc-usbeef-lw-yr-2026-12-31-lte6pt60", -1), ("rncpc-usrentcpi-fall-2027-yes", 1)):
            self.assertEqual(po.direction(slug), want, slug)

    def test_a_figure_leaves_the_day_before_it_is_published(self):
        # Tokyo publishes at 08:30 its time: 18:30 ET the evening before
        for slug, day in ((EGGS, 13), (CAGDP, 29), (JOBS_JP, 29)):
            self.assertEqual([self.out(slug, *at) for at in ((2027, 1, 1), (2027, 1, day - 2, 23, 59), (2027, 1, day - 1, 0, 0), (2027, 1, day, 8), (2027, 2, 5))],
                             [False, False, True, True, True], slug)
        self.assertIn("published within a day", self.own.aside(EGGS, et(2027, 1, 12, 9)))

    def test_a_figure_that_counts_a_period_leaves_when_the_period_ends(self):
        for slug, last in ((FLU, (2027, 1, 31)), (TARIFF, (2027, 9, 30)), (DEBT, (2027, 12, 31))):
            y, m, d = last
            self.assertEqual([self.out(slug, *at) for at in ((2027, 1, 1), (y, m, d - 1, 23, 59), (y, m, d, 0, 0), (2028, 2, 1))], [False, False, True, True], slug)
            self.assertIsNone(self.own.aside(slug, et(2027, 1, 5)), slug)
        # the day the period ends comes before the release rule below
        self.assertIn("one report settles it", self.own.aside("rncpc-usrentcpi-fall-2027-yes", et(2028, 1, 3)))
        # what 2026 came to is one report away: these stay out
        for slug in ("gbapc-usbeef-hi-yr-2026-12-31-gte7pt00", "unrtc-usunemp-sa-lw-yr-2026-12-31-lte3pt8", "hucmc-uscompl-2026-gte1pt30m", "gdpc-us-ann-2026-gt2pt6"):
            self.assertIn("one report settles it", self.own.aside(slug, et(2027, 1, 1, 12)), slug)

    def test_a_figure_a_us_release_moves_is_out_on_that_releases_day(self):
        rents, drugs, jobless, gdp = "rncpc-usrentcpi-fall-2027-yes", "rxcpc-usrxcpi-fall-2027-yes", "unrtc-usunemp-sa-hi-yr-2027-12-31-gte4pt6", "gdpc-us-ann-2027-gt2pt2"
        for slug in (rents, drugs, jobless, gdp, "gbapc-usbeef-hi-yr-2027-12-31-gte7pt00"):
            self.assertIn("is not known", self.own.aside(slug, et(2027, 1, 5)), slug)
        listed = ["cpic-uscpi-dec-yoy-2027-01-13-gt2pt5pct", "cpic-uscpicore-jan-mom-2027-02-10-gt0pt2pct", "eggpc-useggs-dec-2027-01-13-gt2pt35",
                  "nfpc-usnfp-sa-december-2027-01-08-gt50k", "urc-usunemp-sa-january-2027-02-05-gt4pt0pct", "gdpc-us-saa-q4-2027-01-28-gt2pt0",
                  "gdpc-cagdp-nov-mom-2027-01-29-gt0pt1pct", "urc-jpunemp-december-2027-01-29-gt2pt5pct", "urc-mxunemp-december-2027-01-21-gt2pt5pct", BOC]
        self.own.learn(listed, date(2027, 1, 5))
        self.assertEqual(self.own.prints, {"CPI": ["2027-01-13", "2027-02-10"], "jobs report": ["2027-01-08", "2027-02-05"], "GDP": ["2027-01-28"]})
        self.assertEqual([self.out(rents, 2027, 1, d) for d in (12, 13, 14)], [False, True, False])
        self.assertEqual([self.out(drugs, 2027, 2, d) for d in (9, 10, 11)], [False, True, False])
        self.assertEqual([self.out(jobless, 2027, 1, d) for d in (7, 8, 9, 13)], [False, True, False, False])
        self.assertEqual([self.out(gdp, 2027, 1, d) for d in (13, 27, 28, 29)], [False, False, True, False])
        self.assertIn("CPI is out today", self.own.aside(rents, et(2027, 1, 13, 7)))
        # no U.S. release has a day for these: they go by the end of their period alone
        self.assertEqual([self.out(s, 2027, 1, 13) for s in (FLU, DEBT, TARIFF, "snapc-ussnap-40m-2027-12-31-gte40m", "dccc-measles-us-2027-12-31-gt5000")], [False] * 5)
        # a day stays known until it is over; with none to come the figure waits for the next listing
        self.own.learn([BOC], date(2027, 2, 10))
        self.assertEqual((self.own.prints, self.out(rents, 2027, 2, 10)), ({"CPI": ["2027-02-10"]}, True))
        self.own.learn([BOC], date(2027, 2, 11))
        self.assertEqual(self.own.prints, {})
        self.assertIn("next U.S. CPI is not known", self.own.aside(rents, et(2027, 2, 11)))
        again = po.OwnBook()
        self.own.learn(listed, date(2027, 1, 5))
        again.load(json.loads(json.dumps(self.own.dump())))
        self.assertEqual(again.prints, self.own.prints)

    def test_a_market_added_on_jacks_word_leaves_a_week_before_its_day(self):
        """Jack 2027-01-01: "Add DSA endorsed candidate". Its name has no date: the day is written in BY_WORD."""
        dsa = "enwc-uspres-nom-dem-2028-dsa-dsaend"
        self.assertEqual((po.family(dsa), po.day_of(dsa) == po.BY_WORD[dsa]), ("elections", True))
        self.assertEqual([self.out(dsa, *at) for at in ((2027, 1, 1), (2027, 7, 25, 12), (2027, 7, 26), (2027, 8, 2))], [False, False, True, True])
        self.assertEqual(self.out("enwc-uspres-nom-dem-2028-jonoss", 2027, 1, 1), True)          # any other name without a date stays out

    def test_home_values_leave_when_zillows_report_may_come(self):
        self.assertEqual([self.out(HOME, *at) for at in ((2026, 12, 20), (2027, 1, 4, 23, 59), (2027, 1, 5), (2027, 1, 16), (2027, 2, 1))], [False, False, True, True, True])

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

    def test_the_nights_of_kalshis_pilot(self):
        for slug in (GPT, EPS, BOND):
            self.assertEqual([self.out(slug, *at) for at in ((2027, 1, 5, 23, 59), (2027, 1, 6, 0, 0), (2027, 1, 6, 6, 59), (2027, 1, 6, 7, 0))], [True, False, False, True], slug)
        self.assertIn("midnight to 7am", self.own.aside(EPS, et(2027, 1, 6, 12)))
        self.assertEqual([self.out(EPS, *at) for at in ((2027, 1, 31, 3), (2027, 2, 1, 0), (2027, 2, 1, 3))], [False, True, True])
        self.assertIn("pilot, which is over", self.own.aside(EPS, et(2027, 2, 1, 3)))
        self.assertIn("today", self.own.aside(EPS, et(2027, 2, 24, 3)))                       # the day itself comes first

    def test_what_one_person_settles_is_never_quoted(self):
        """Jack 2027-01-01: "Don't quote single person markets eg "newsom will announce a presidential run""."""
        for slug in (LIST28, RUBIO, SONG, "sbhscd-biggame-setlist-2027-02-14-x", SEC, STAFF):
            self.assertEqual([self.own.aside(slug, et(2027, 1, 6, h)) for h in (3, 12, 23)], ["one person settles it"] * 3, slug)
        for slug in (FILM, HORMUZ, "enwc-uspres-nom-dem-2028-dsa-dsaend"):
            self.assertFalse(self.out(slug, 2026, 12, 30, 12), slug)

    def test_a_film_leaves_a_week_before_its_score_is_read(self):
        self.assertEqual([self.out(FILM, 2027, 1, d, 12) for d in (3, 4, 10)], [False, True, True])
        self.assertIn("within a week", self.own.aside(FILM, et(2027, 1, 4)))


class TestReviews(unittest.TestCase):
    """The review counts of the Kalshi bot's gate."""
    def setUp(self):
        self.own, self.now = po.OwnBook(), et(2027, 1, 2, 12)
        self.own.learn([FILM], self.now.date(), {FILM: "Artificial Rotten Tomatoes Score?"})
        self.path = os.path.join(tempfile.mkdtemp(), "rt_fair.json")

    def counted(self, n, minutes=1.0, landed=None):
        ago = lambda m: datetime.fromtimestamp(self.now.timestamp() - m * 60, timezone.utc).isoformat()    # noqa: E731
        row = {"n": n, "read_at": ago(minutes), **({"jump_at": ago(landed)} if landed is not None else {})}
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"films": {"KXRT-ART": row, "KXRT-GONE": row}, "open_events": {"KXRT-ART": {"title": "Artificial"}}}, f)
        self.own._reviews_mtime = 0.0
        self.own.read_reviews(self.path)
        return self.own.aside(FILM, self.now)

    def test_new_reviews_and_the_first_few(self):
        self.assertEqual([self.counted(n) for n in (0, 9, 10, 103)], [None, "only its first 9 reviews are in", None, None])
        self.assertEqual([self.counted(103, landed=m) for m in (0, 29, 30)], ["new reviews just landed"] * 2 + [None])

    def test_a_film_nobody_counted_lately_is_quoted_as_there(self):
        self.assertEqual((self.counted(9, 30), self.counted(9, 31), self.counted(103, 31, landed=5)), ("only its first 9 reviews are in", None, None))
        self.own.film = {}
        self.assertIsNone(self.counted(9))

    def test_a_file_that_is_missing_or_broken_keeps_the_last_count(self):
        self.counted(9)
        for text in ('{"films": {', "[]", "{}", '{"films": {"KXRT-ART": {}}, "open_events": {"KXRT-ART": {"title": "Artificial"}}}'):
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(text)
            self.own._reviews_mtime = 0.0
            self.own.read_reviews(self.path)
            self.assertEqual(self.own._film_out(FILM, self.now.timestamp()), "only its first 9 reviews are in", text)
        self.own.read_reviews(self.path + "x")
        self.assertEqual(list(self.own.reviews), ["Artificial"])

    def test_it_is_read_once_until_it_changes(self):
        self.counted(9)
        with mock.patch.object(po.json, "load", side_effect=AssertionError):
            self.own.read_reviews(self.path)

    def test_the_film_of_a_market_is_kept(self):
        again = po.OwnBook()
        again.load(json.loads(json.dumps(self.own.dump())))
        self.assertEqual(again.film, {FILM: "Artificial"})
        again.learn([FILM], self.now.date())                     # a list without its question
        self.assertEqual(again.film, {FILM: "Artificial"})
        again.learn([HORMUZ], self.now.date())
        self.assertEqual(again.film, {})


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

    def settle(self, minutes, bid, ask, **kw):
        self.own.saw(HORMUZ, *book(bid, ask), self.T + minutes * 60, **{"settles": True, **kw})
        return round(self.own.rows[HORMUZ][0], 2)

    def test_a_price_that_stood_still_two_hours_is_the_price(self):
        self.settle(0, 0.40, 0.44)
        self.settle(30, 0.40, 0.44)
        for m in (60, 90, 120, 150, 179):
            self.assertLess(self.settle(m, 0.60, 0.64), 0.45)
        self.assertEqual(self.settle(180, 0.61, 0.65), 0.63)              # a cent further on is still still
        self.assertEqual(self.price(180), (0.63, ""))
        self.assertEqual(self.settle(210, 0.62, 0.66), 0.63)              # inside the band it is slow again

    def test_what_starts_the_two_hours_again(self):
        for name, at in (("it moved on", lambda: self.settle(120, 0.56, 0.60)), ("a wide book", lambda: self.settle(120, 0.50, 0.70)),
                         ("nobody looked", lambda: None)):
            self.own = po.OwnBook()
            for m, bid in ((0, 0.40), (30, 0.40), (60, 0.60), (90, 0.60)):
                self.settle(m, bid, bid + 0.04)
            at()
            self.assertLess(self.settle(150, 0.60, 0.64), 0.50, name)
            for m in (180, 210, 240):
                self.assertLess(self.settle(m, 0.60, 0.64), 0.50, name)
            self.assertEqual(self.settle(270, 0.60, 0.64), 0.62, name)

    def test_not_where_it_may_not(self):
        for m in range(0, 301, 30):
            p = self.settle(m, *((0.40, 0.44) if m < 60 else (0.60, 0.64)), settles=False)
        self.assertLess(p, 0.50)

    def test_a_row_from_before_the_rule_is_read(self):
        self.own.load({"rows": {HORMUZ: [0.42, self.T, self.T + 1800, True]}})
        self.assertEqual(self.price(30), (0.42, ""))
        self.assertEqual([self.settle(m, 0.60, 0.64) for m in (60, 90, 120, 150, 180)][-1], 0.62)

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
