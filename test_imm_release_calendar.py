#!/usr/bin/env python3
"""Unit tests for imm_release_calendar.py (Jack 2026-10-22: "Yes email. Also
check daily for new calendar times for any unresolved ones, and check
calendars when adding new events to this auto-quoting family").

Run: python -m unittest test_imm_release_calendar
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-11-29)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import imm_release_calendar as irc                                   # noqa: E402
import incentive_mm as imm                                           # noqa: E402
imm_test_sandbox.install(imm)

BLS = """<table class="release-list"><thead><tr><th>Reference Month</th><th>Release Date</th>
<th>Release Time</th></tr></thead><tbody><tr class="release-list-even-row"><td>December 2026</td>
<td>Jan. 22, 2027</td><td>10:00 AM</td></tr><tr><td>May 2027</td><td>Jun. 04, 2027</td>
<td>08:30 AM</td></tr><tr><td>August 2027</td><td>Sept. 17, 2027</td><td>10:00 AM</td></tr>
</tbody></table>"""
NASS = """<div>View: As Calendar Previous Next Date Time Release Status</div>
<div>Fri, 01/29/27</div><div>12:00 pm ET</div><div>Crop Production Historical Track Records</div>
<div>3:00 pm ET</div><div>Cattle</div><div>Report Pending ...</div><div>Cattle on Feed</div>
<div>Tue, 02/09/27</div><div>3:00 pm ET</div><div>Catfish Production</div>
<div>Wed, 02/10/27</div><div>12:00 pm ET</div><div>Crop Production</div>
<div>Crop Production Annual Summary</div><div>3:00 pm ET</div><div>Poultry Slaughter</div>
<div>Fri, 04/30/27</div><div>3:00 pm ET</div><div>Milk Production, Disposition, and Income</div>
<div>Poultry - Production and Value</div>"""
# NASS's month grid since 11/2026 (R-261124-18: the list parser read nothing from
# it): a <time> day cell, then one <li><span>time</span><a>report</a></li> a report.
# The leading 11/30 cell is December's neighbour; the 2022 <time> sits outside the
# grid, and so does the sidebar item after it (it must not land on the last day).
NASS_GRID = """<table class="nass-release-month-calendar"><tr>
<td class><time class="nass-release-month-calendar__date" datetime="2026-11-30">30</time>
<ul><li><span>3:00 PM ET</span><a href="/r/1">Cattle</a></li></ul> </td>
<td class><time class="nass-release-month-calendar__date" datetime="2026-12-18">18</time>
<ul><li><span>3:00 PM ET</span><a href="/r/2">Cattle on Feed</a></li></ul> </td>
<td class><time class="nass-release-month-calendar__date" datetime="2026-12-22">22</time>
<ul><li><span>12:00 PM ET</span><a href="/r/3">Cotton Ginnings</a></li>
<li><span>3:00 PM ET</span><a href="/r/4">Milk Production</a></li></ul> </td>
<td class><time class="nass-release-month-calendar__date" datetime="2026-12-23">23</time> <ul></ul> </td>
</tr></table>
<footer>Updated <time datetime="2022-01-14">Jan 14, 2022</time>
<ul><li><span>3:00 PM ET</span><a href="/r/9">Catfish Production</a></li></ul></footer>"""
EPM = "<p>Release Date:</p><p>October 23, 2026</p><p>Next Release Date:</p><p>November 24, 2026 Go</p>"
NGM = "<span>Release Date: October 30, 2026 | Next Release: November 30, 2026 | full report</span>"
QCR = "<p>Release Date:</p><p>October 1, 2026</p><p>Next Release Date:</p><p>TBD</p>"
STEO = "<tr><td>December 2026</td><td>12/08/2026</td></tr><tr><td>July 2027</td><td>07/07/2027 (Wednesday)</td></tr>"
BPS = """<tr><th>Survey Month</th><th>New Residential Construction - 8:30 a.m.</th><th>Revised</th></tr>
<tr><td><strong>December 2027</strong></td><td align="center">January 19, 2028</td>
<td align="center">January 26, 2028</td></tr>"""
POP = """<tr><td>National and State population and demographic components of population change</td>
<td>7/1/2025</td><td>December 17, 2026 (7/1/2026 data)</td></tr>
<tr><td>County population</td><td>7/1/2025</td><td>March 26, 2027 (7/1/2026 data)</td></tr>"""
FHFA = """<h3>2027 HPI Release Dates</h3><table><tr><td>Tuesday, January 26</td><td>Monthly Index</td>
</tr><tr><td>Tuesday, February 23</td><td>Quarterly Index</td></tr></table>"""


class TestParsers(unittest.TestCase):
    def test_each_agency_page(self):
        self.assertEqual(irc.parse_bls(BLS), ["2027-01-22 10:00", "2027-06-04 08:30",
                                              "2027-09-17 10:00"])
        self.assertEqual(irc.parse_nass(NASS), {
            "nass_cattle": ["2027-01-29 15:00"], "nass_cof": ["2027-01-29 15:00"],
            "nass_catfish": ["2027-02-09 15:00"],
            "nass_crop": ["2027-02-10 12:00", "2027-02-10 12:00"],      # forecast + annual
            "nass_milk": ["2027-04-30 15:00"], "nass_poultry": ["2027-04-30 15:00"]})
        self.assertEqual(irc.parse_eia_next(EPM), ["2026-11-24 10:00"])
        self.assertEqual(irc.parse_eia_next(NGM), ["2026-11-30 10:00"])
        self.assertEqual(irc.parse_eia_next(QCR), [])                   # TBD
        self.assertEqual(irc.parse_steo(STEO), ["2026-12-08 12:00", "2027-07-07 12:00"])
        self.assertEqual(irc.parse_census_bps(BPS), ["2028-01-19 08:30", "2028-01-26 08:00",
                                                     "2028-05-01 08:00"])  # + May's annual
        self.assertEqual(irc.parse_census_popest(POP), ["2026-12-17 00:01"])
        self.assertEqual(irc.parse_census_popest(POP.replace("December 17, 2026",
                                                             "December 2026")), [])
        self.assertEqual(irc.parse_fhfa(FHFA), ["2027-01-26 09:00", "2027-02-23 09:00"])

    def test_nass_month_grid(self):
        # R-261124-18: since 11/2026 the old address serves this grid, and the list
        # parser read nothing from it
        self.assertEqual(irc.parse_nass(NASS_GRID), {
            "nass_cattle": ["2026-11-30 15:00"], "nass_cof": ["2026-12-18 15:00"],
            "nass_milk": ["2026-12-22 15:00"]})           # no catfish: the footer is outside the grid
        self.assertEqual(irc.parse_nass("<html>no calendar</html>"), {})


class FakeClient:
    def __init__(self, markets):
        self.markets = markets

    def get_market(self, t):
        m = self.markets[t]
        if isinstance(m, Exception):
            raise m
        return {"market": m}


class TestRun(unittest.TestCase):
    NOW = datetime(2026, 10, 22, 21, 0, tzinfo=timezone.utc)
    MAP = {"KXSDCATTLE": ["nass_cattle"], "KXMTCATTLE": ["nass_cattle"],
           "KXILNUCLEAR": ["eia_epm"], "KXUTHOMEPRICE": ["fhfa_hpi"]}

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm_relcal_")
        self.cal = os.path.join(self.dir, "release_calendar.json")
        self.write_cal("late January")
        self.write_map(self.MAP)
        for p in (mock.patch.object(imm, "STATUS_DIR", self.dir),
                  mock.patch.object(imm, "RELEASE_CALENDAR_FILE", self.cal),
                  mock.patch.dict(imm._release_cal, {"checked": 0.0, "files": {}, "sources": {}}),
                  mock.patch.object(irc, "FETCH_GAP_SECS", 0),
                  mock.patch.object(irc, "log")):
            p.start()
            self.addCleanup(p.stop)
        self.pages = {}
        self.fetched = []

    def write_cal(self, cattle_note):
        with open(self.cal, "w", encoding="utf-8") as f:
            json.dump({"sources": {
                "nass_cattle": {"name": "USDA NASS Cattle", "note": cattle_note,
                                "times_et": []},
                "eia_epm": {"name": "EIA Electric Power Monthly", "times_et": ["2026-10-23 10:00"]},
                "fhfa_hpi": {"name": "FHFA HPI", "times_et": ["2027-02-23 09:00"]}}}, f)

    def write_map(self, series):
        with open(os.path.join(self.dir, imm.RELEASE_PAUSE_MAP_FILE), "w", encoding="utf-8") as f:
            json.dump({"series": series}, f)

    def fetch(self, url):
        self.fetched.append(url)
        if url in self.pages:
            return self.pages[url]
        return "<html></html>"

    def run_once(self, st, new=(), client=None, now=None, dry=False):
        return irc.run(client or FakeClient({}), list(new), st, dry, now=now or self.NOW,
                       fetcher=self.fetch)

    def test_a_report_with_no_date_is_looked_up_then_emailed_weekly(self):
        st = {}
        line, mail = self.run_once(st)
        self.assertTrue(any("nass.usda.gov" in u for u in self.fetched))     # nass_cattle: none
        self.assertTrue(any("electricity/monthly" in u for u in self.fetched))  # epm ends 10/23
        self.assertFalse(any("fhfa" in u for u in self.fetched))           # 2/23 is > 60 days out
        subject, text = mail
        self.assertEqual(subject, "IMM-WATCH release calendar: 1 report(s) with no upcoming date")
        self.assertIn("USDA NASS Cattle [NEW]", text)
        self.assertIn("Series:  KXMTCATTLE, KXSDCATTLE", text)
        self.assertIn("Note:    late January", text)
        self.assertIn("1 without an upcoming date", line)
        self.fetched.clear()
        _line, mail = self.run_once(st, now=self.NOW + timedelta(hours=1))   # same ET day
        self.assertIsNone(mail)
        self.assertEqual(self.fetched, [])                                  # read once a day
        _line, mail = self.run_once(st, now=self.NOW + timedelta(days=7, hours=1))
        self.assertIn("USDA NASS Cattle\n", mail[1])                         # weekly, not [NEW]

    def test_a_date_read_off_the_page_is_added_and_closes_it(self):
        self.pages[irc.NASS_URL.format(y=2027, m=1)] = (
            "<div>Fri, 01/29/27</div><div>3:00 pm ET</div><div>Cattle</div>")
        st = {}
        line, mail = self.run_once(st)
        self.assertIsNone(mail)
        self.assertIn("added 1 date(s)", line)
        with open(imm.release_calendar_found_path(), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["sources"]["nass_cattle"]["times_et"],
                             ["2027-01-29 15:00"])
        cal = imm.load_release_calendar(force=True)
        self.assertEqual(len(cal["nass_cattle"][1]), 1)                    # the bot merges it

    def test_the_grid_is_read_and_its_repeated_edge_days_land_once(self):
        # the same grid served for two months (its 11/30 cell repeats on November's page)
        grid = NASS_GRID.replace("2026-11-30", "2027-01-29").replace("2026-12-18", "2027-02-01")
        self.pages[irc.NASS_URL.format(y=2027, m=1)] = grid
        self.pages[irc.NASS_URL.format(y=2027, m=2)] = grid
        st = {}
        line, mail = self.run_once(st)
        self.assertIsNone(mail)
        with open(imm.release_calendar_found_path(), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["sources"]["nass_cattle"]["times_et"], ["2027-01-29 15:00"])

    def test_dry_writes_nothing(self):
        self.pages[irc.NASS_URL.format(y=2027, m=1)] = (
            "<div>Fri, 01/29/27</div><div>3:00 pm ET</div><div>Cattle</div>")
        _line, mail = self.run_once({}, dry=True)
        self.assertIsNone(mail)
        self.assertFalse(os.path.exists(imm.release_calendar_found_path()))

    def test_a_report_that_loses_its_last_date_is_read_before_it_is_emailed(self):
        st = {}
        self.run_once(st)                                    # 10/22: epm still has 10/23
        self.fetched.clear()
        self.pages["https://www.eia.gov/electricity/monthly/"] = (
            "<p>Next Release Date:</p><p>November 24, 2026</p>")
        after = datetime(2026, 10, 23, 15, 0, tzinfo=timezone.utc)   # the 10/23 release passed
        st["looked_day"] = after.astimezone(imm.ET).strftime("%Y-%m-%d")  # already read today
        line, mail = self.run_once(st, now=after)
        self.assertEqual(self.fetched, ["https://www.eia.gov/electricity/monthly/"])
        self.assertIn("added 1 date(s)", line)
        self.assertNotIn("Electric Power", (mail or ("", ""))[1])

    def test_new_state_series_are_checked_against_their_rules(self):
        client = FakeClient({
            "KXGAPEACH-27JUN30-T1": {"rules_primary": "If USDA NASS reports that Georgia's peach "
                                                      "production", "rules_secondary": ""},
            "KXNVTOUR-27JAN31-T9": {"rules_primary": "If the Nevada visitor authority reports",
                                    "rules_secondary": "Las Vegas visitor volume"},
            "KXCORNX-27JAN31-T1": {"rules_primary": "If USDA NASS reports that Ohio's corn "
                                                    "production", "rules_secondary": ""},
            "KXDOWN-27JAN31-T1": RuntimeError("503")})
        st = {}
        new = [("KXGAPEACH", "KXGAPEACH-27JUN30-T1"), ("KXNVTOUR", "KXNVTOUR-27JAN31-T9"),
               ("KXCORNX", "KXCORNX-27JAN31-T1"), ("KXDOWN", "KXDOWN-27JAN31-T1")]
        line, mail = self.run_once(st, new=new, client=client)
        subject, text = mail
        # nass_cattle from the map, and KXCORNX's nass_crop has no dates in this calendar
        self.assertEqual(subject, "IMM-WATCH release calendar: 2 report(s) with no upcoming "
                                  "date, 2 new state series with no report on the calendar")
        self.assertIn("KXGAPEACH (e.g. KXGAPEACH-27JUN30-T1)", text)    # USDA, but peaches
        self.assertIn("KXNVTOUR (e.g. KXNVTOUR-27JAN31-T9)", text)
        self.assertIn("Rules:   If the Nevada visitor authority reports Las Vegas visitor volume",
                      text)
        self.assertNotIn("KXCORNX (e.g.", text)                          # nass_crop: mapped
        self.assertNotIn("KXDOWN", text)                                 # read failed: retried
        self.assertEqual([p[0] for p in st["pending"]], ["KXDOWN"])
        self.assertIn("4 new series checked", line)
        client.markets["KXDOWN-27JAN31-T1"] = {"rules_primary": "BLS series SMU47000003133600001"}
        _line, mail = self.run_once(st, client=client, now=self.NOW + timedelta(minutes=30))
        self.assertEqual(st["pending"], [])
        self.assertNotIn("KXNVTOUR", (mail or ("", ""))[1])                # sent once

    def test_due_resends_weekly_and_remembers_one_offs(self):
        t0 = 1_000_000.0
        items = {"src:a": {"name": "A", "series": ["X"]}, "new:Y": {"once": True}}
        out, st = irc.due({}, items, t0)
        self.assertEqual([(k, new) for k, _it, new in out], [("new:Y", True), ("src:a", True)])
        out, st = irc.due(st, {"src:a": items["src:a"]}, t0 + 6 * 86400)
        self.assertEqual(out, [])
        self.assertIn("new:Y", st)                                       # remembered
        out, st = irc.due(st, {"src:a": items["src:a"]}, t0 + 7 * 86400 + 1)
        self.assertEqual([(k, new) for k, _it, new in out], [("src:a", False)])
        # closed: kept, marked, for a week from its last send (R-261124-18) ...
        out, st = irc.due(st, {}, t0 + 8 * 86400)
        self.assertTrue(st["src:a"]["closed"])
        out, st = irc.due(st, {"src:a": items["src:a"]}, t0 + 9 * 86400)   # ... so back inside it
        self.assertEqual(out, [])                                           # is not news
        self.assertNotIn("closed", st["src:a"])
        out, st = irc.due(st, {}, t0 + 10 * 86400)
        out, st = irc.due(st, {}, t0 + 14 * 86400 + 2)                    # its week is up: it leaves
        self.assertNotIn("src:a", st)
        self.assertIn("new:Y", st)
        out, st = irc.due(st, {"src:a": items["src:a"]}, t0 + 15 * 86400)  # a new episode is new
        self.assertEqual([(k, new) for k, _it, new in out], [("src:a", True)])

    def test_due_keeps_an_items_own_resend_period(self):
        t0, d = 1_000_000.0, 86400
        it = {"name": "A", "series": ["X"], "realert_hours": 30 * 24.0}  # waiting: monthly
        out, st = irc.due({}, {"src:a": it}, t0)
        self.assertEqual(len(out), 1)
        out, st = irc.due(st, {"src:a": it}, t0 + 29 * d)
        self.assertEqual(out, [])
        out, st = irc.due(st, {}, t0 + 29 * d + 1)                       # closed: kept its 30 days
        self.assertTrue(st["src:a"]["closed"])
        out, st = irc.due(st, {"src:a": dict(it, realert_hours=None)}, t0 + 29 * d + 2)
        self.assertEqual([(k, new) for k, _it, new in out], [("src:a", False)])  # weekly again: due

    def test_a_report_that_leaves_the_map_and_comes_back_is_not_news(self):
        # R-261124-18: the family watch's own build_meta rewrote the bot's map with its few
        # series, so nass_cattle left and came back, and every return went out as NEW
        st = {}
        _line, mail = self.run_once(st)
        self.assertIn("USDA NASS Cattle [NEW]", mail[1])
        self.write_map({"KXILNUCLEAR": ["eia_epm"]})                      # a part-written map
        line, mail = self.run_once(st, now=self.NOW + timedelta(hours=1))
        self.assertIsNone(mail)
        self.assertIn("1 without an upcoming date", line)                 # still in use: remembered
        with mock.patch.object(irc, "IN_USE_KEEP_HOURS", 0):               # past the memory it closes,
            line, mail = self.run_once(st, now=self.NOW + timedelta(hours=2))
        self.assertIsNone(mail)
        self.assertIn("0 without an upcoming date", line)
        self.assertTrue(st["items"]["src:nass_cattle"]["closed"])          # but is kept
        self.write_map(self.MAP)
        _line, mail = self.run_once(st, now=self.NOW + timedelta(hours=3))
        self.assertIsNone(mail)                                            # back: not news
        self.assertNotIn("closed", st["items"]["src:nass_cattle"])
        _line, mail = self.run_once(st, now=self.NOW + timedelta(days=7, hours=1))
        self.assertIn("USDA NASS Cattle\n", mail[1])                       # weekly, as before

    def test_a_report_waiting_on_its_publisher_is_sent_monthly(self):
        # R-261124-18 (Jack 2026-12-06): checked lately, no date posted -- nothing to add yet
        self.write_cal("late January; not on NASS's calendar yet (checked 2026-10-20)")
        st = {}
        line, mail = self.run_once(st)
        subject, text = mail
        self.assertEqual(subject, "IMM-WATCH release calendar: 1 report(s) with no upcoming date "
                                  "(1 waiting on a publisher)")
        self.assertIn("USDA NASS Cattle [NEW] [WAITING on its publisher: checked 2026-10-20, "
                      "none posted]", text)
        self.assertIn("(1 waiting on a publisher)", line)
        self.assertEqual(st["items"]["src:nass_cattle"]["waiting"], "2026-10-20")   # for imm_review
        for days in (7, 14, 21, 28):                                       # weekly would send these
            _line, mail = self.run_once(st, now=self.NOW + timedelta(days=days, hours=1))
            self.assertNotIn("USDA NASS Cattle", (mail or ("", ""))[1])
        _line, mail = self.run_once(st, now=self.NOW + timedelta(days=30, hours=1))
        self.assertIn("USDA NASS Cattle [WAITING", mail[1])                # monthly
        _line, mail = self.run_once(st, now=self.NOW + timedelta(days=37, hours=2))
        self.assertIn("USDA NASS Cattle\n", mail[1])                       # the check is 39 days old
        self.assertNotIn("waiting", st["items"]["src:nass_cattle"])

    def test_a_read_that_recognises_the_page_and_finds_none_is_waiting(self):
        # every NASS month page lists some report: blank ones mean the page changed (as in
        # 11/2026), and are never taken for "none posted"
        self.pages[irc.NASS_URL.format(y=2026, m=11)] = (
            "<div>Fri, 11/20/26</div><div>3:00 pm ET</div><div>Cattle on Feed</div>")
        st = {}
        _line, mail = self.run_once(st)
        self.assertIn("USDA NASS Cattle [NEW] [WAITING on its publisher: checked 2026-10-22, "
                      "none posted]", mail[1])
        self.assertEqual(st["checked"]["nass_cattle"]["upcoming"], 0)
        self.pages.clear()
        st = {}
        _line, mail = self.run_once(st)
        self.assertNotIn("WAITING", mail[1])
        self.assertIn("no report read off any month page", mail[1])        # Looked: says why
        self.assertNotIn("nass_cattle", st.get("checked") or {})

    def test_waiting_on(self):
        d = 86400
        now = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc).timestamp()
        st = {"checked": {"a": {"day": "2026-12-05", "ts": now - d, "upcoming": 0},
                          "b": {"day": "2026-12-05", "ts": now - d, "upcoming": 2},
                          "c": {"day": "2026-10-20", "ts": now - 47 * d, "upcoming": 0}}}
        self.assertEqual(irc.waiting_on("a", st, None, now), "2026-12-05")
        self.assertIsNone(irc.waiting_on("b", st, None, now))             # it read dates
        self.assertIsNone(irc.waiting_on("c", st, None, now))             # 47 days old
        self.assertEqual(irc.waiting_on("c", st, "still TBD when checked 2026-11-24", now), "2026-11-24")
        self.assertEqual(irc.waiting_on("a", st, "checked 2026-11-24", now), "2026-12-05")  # the later
        self.assertIsNone(irc.waiting_on("x", st, "checked 2026-10-01", now))   # 66 days
        self.assertIsNone(irc.waiting_on("x", st, "checked 2026-13-01", now))   # not a date
        with mock.patch.object(irc, "WAITING_DAYS", 0):                    # the off switch
            self.assertIsNone(irc.waiting_on("a", st, "checked 2026-12-06", now))

    def test_remember_in_use(self):
        st, h = {}, 3600.0
        self.assertEqual(irc.remember_in_use(st, {"a": {"X"}, "b": {"Y"}}, 0.0), {"a": {"X"}, "b": {"Y"}})
        self.assertEqual(irc.remember_in_use(st, {"a": {"X", "Z"}}, 5 * h),
                         {"a": {"X", "Z"}, "b": {"Y"}})                    # b: remembered
        self.assertEqual(irc.remember_in_use(st, {}, 6 * h + 1), {"a": {"X", "Z"}})  # b's 6h are up
        self.assertEqual(irc.remember_in_use(st, {}, 11 * h + 1), {})

    def test_an_empty_read_counts_only_when_the_page_says_none_is_posted(self):
        self.assertTrue(irc._recognised(irc.parse_eia_next, QCR, []))                 # "TBD"
        self.assertFalse(irc._recognised(irc.parse_eia_next, "<html>moved</html>", []))
        self.assertTrue(irc._recognised(irc.parse_census_popest,
                                        POP.replace("December 17, 2026", "December 2026"), []))
        self.assertFalse(irc._recognised(irc.parse_census_popest, "<p>moved</p>", []))
        self.assertTrue(irc._recognised(irc.parse_bls, BLS, irc.parse_bls(BLS)))
        self.assertFalse(irc._recognised(irc.parse_bls, "<html></html>", []))


class TestUserAgent(unittest.TestCase):
    """Only bls.gov gets a contact, and only the one Jack set (2026-11-26)."""

    def test_bls_gets_the_contact_the_variable_holds(self):
        ua = irc.user_agent("https://www.bls.gov/schedule/news_release/laus.htm",
                            contact="someone@example.test")
        self.assertEqual(ua, "Mozilla/5.0 (KL release-calendar check; contact someone@example.test)")

    def test_other_agencies_get_the_plain_name(self):
        for url in ("https://www.eia.gov/electricity/monthly/", irc.NASS_URL.format(y=2027, m=1),
                    "https://www.census.gov/construction/bps/schedule.html",
                    "https://www.fhfa.gov/data/hpi", "https://notbls.gov.example/x"):
            self.assertEqual(irc.user_agent(url, contact="someone@example.test"), irc.UA, url)

    def test_no_contact_set_sends_the_plain_name_to_bls_too(self):
        self.assertEqual(irc.user_agent("https://www.bls.gov/x", contact=""), irc.UA)

    def test_the_contact_is_read_from_the_environment_at_fetch_time(self):
        with mock.patch.dict(os.environ, {irc.UA_CONTACT_VAR: "later@example.test"}):
            self.assertIn("contact later@example.test", irc.user_agent("https://www.bls.gov/x"))
        self.assertNotIn("@", irc.UA)


if __name__ == "__main__":
    unittest.main()
