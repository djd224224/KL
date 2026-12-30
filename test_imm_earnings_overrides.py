#!/usr/bin/env python3
"""Unit tests for imm_earnings_overrides.wh_schedule_start -- the Factbase
White-House calendar match that gives KXTRUMPMENTION events a start time.

Run: python -m unittest test_imm_earnings_overrides

Fixtures are real calendar entries, trimmed to the fields the matcher reads.
The direction of every error matters: no match only leaves the event on the
ticker-day live gate (and in the UNRESOLVED email); a WRONG match moves the
quoting cutoff and the live-gate arm to the wrong time.
"""

import io
import json
import os
import shutil
import sys
import tempfile
import threading
import types
import unittest
from datetime import date, datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import imm_earnings_overrides as ieo                               # noqa: E402


def _e(day, time, details, location):
    return {"date": day, "time": time, "details": details, "location": location}


# KXTRUMPMENTION-26OCT05, as published the morning of the rally
OCT05 = [
    _e("2026-10-05", None, "TBD: The President departs the White House en "
       "route Grand Island, Nebraska", "The White House"),
    _e("2026-10-05", None, "TBD: The President arrives Grand Island, Nebraska "
       "[CDT Local]", "Pinnacle Bank Expo Center, Grand Island, NE"),
    _e("2026-10-05", "08:00:00", "The President participates in Executive Time",
       "The White House"),
    _e("2026-10-05", "09:00:00", "In-Town Pool Call Time", "The White House"),
    _e("2026-10-05", "10:00:00", "The President participates in a Policy "
       "Meeting", "Oval Office"),
    _e("2026-10-05", "13:55:00", "Out-of-Town Travel Pool Call Time",
       "Joint Base Andrews"),
    _e("2026-10-05", "19:00:00", "The President delivers Remarks [6:00 PM "
       "Local]", "Pinnacle Bank Expo Center, Grand Island, NE"),
]
OCT05_TITLE = "What will Trump say during his rally in Nebraska?"
OCT05_SUB = ("Donald Trump - Midterm Rally in Grand Island, Nebraska originally "
             "scheduled for October 5, 2026")

# KXTRUMPMENTION-26AUG05 (hand-set 16:30): the city ties the title match
AUG05 = [
    _e("2026-08-05", "00:57:00", "The President arrives at Harry Reid "
       "International Airport, Las Vegas", "Harry Reid International Airport, "
       "Las Vegas"),
    _e("2026-08-05", "16:02:00", "The President departs Trump International "
       "Hotel, Las Vegas en route Red Rock Casino Resort and Spa",
       "Trump International Hotel, Las Vegas"),
    _e("2026-08-05", "16:30:00", "The President delivers Remarks [1:30 PM "
       "Local]", "Red Rock Casino Resort and Spa, Las Vegas"),
    _e("2026-08-05", "18:37:00", "The President departs Red Rock Casino Resort "
       "and Spa, Las Vegas", "Red Rock Casino Resort and Spa, Las Vegas"),
]


class TestWhScheduleStart(unittest.TestCase):

    def _with(self, entries):
        saved = dict(ieo._wh_cache)
        ieo._wh_cache.clear()
        ieo._wh_cache["entries"] = entries
        self.addCleanup(lambda: (ieo._wh_cache.clear(),
                                 ieo._wh_cache.update(saved)))

    def test_rally_resolves_through_the_place_fallback(self):
        self._with(OCT05)
        dt, det = ieo.wh_schedule_start(OCT05_TITLE, date(2026, 10, 5),
                                        OCT05_SUB)
        self.assertEqual(dt.isoformat(), "2026-10-05T19:00:00-04:00")
        self.assertIn("delivers Remarks", det)

    def test_rally_without_sub_title_stays_unresolved(self):
        self._with(OCT05)
        self.assertIsNone(ieo.wh_schedule_start(OCT05_TITLE, date(2026, 10, 5)))

    def test_title_tie_falls_back_to_the_place_match(self):
        self._with(AUG05)
        title = "What will Trump say during his remarks in Las Vegas?"
        self.assertIsNone(ieo.wh_schedule_start(title, date(2026, 8, 5)))
        dt, _det = ieo.wh_schedule_start(
            title, date(2026, 8, 5), "Donald Trump - Remarks in Las Vegas, Nevada")
        self.assertEqual(dt.isoformat(), "2026-08-05T16:30:00-04:00")

    def test_place_tie_resolves_to_nothing(self):
        """A timed departure from the same venue scores the same as the
        remarks: ambiguous, so no start time rather than a guess."""
        self._with(OCT05 + [_e(
            "2026-10-05", "20:30:00", "The President departs Grand Island, "
            "Nebraska en route the White House [CDT Local]",
            "Pinnacle Bank Expo Center, Grand Island, NE")])
        self.assertIsNone(ieo.wh_schedule_start(OCT05_TITLE, date(2026, 10, 5),
                                                OCT05_SUB))

    def test_title_match_still_wins_first(self):
        self._with([
            _e("2026-08-03", "10:00:00", "The President participates in a "
               "Policy Meeting", "Oval Office"),
            _e("2026-08-03", "13:30:00", "The President signs an Executive "
               "Order", "Oval Office"),
        ])
        dt, det = ieo.wh_schedule_start(
            "What will Trump say when he signs an Executive Order?",
            date(2026, 8, 3), "Donald Trump - THE PRESIDENT signs an Executive Order")
        self.assertEqual(dt.isoformat(), "2026-08-03T13:30:00-04:00")
        self.assertEqual(det, "The President signs an Executive Order")

    def test_place_words_spell_out_one_word_states_only(self):
        self.assertIn("nebraska", ieo._wh_place_words("Expo Center, Grand Island, NE"))
        self.assertFalse({"new", "york"} & ieo._wh_place_words("MVP Arena, Albany, NY"))
        self.assertFalse({"white", "house"} & ieo._wh_place_words("The White House"))


# RNC events page (2026-10-06): the San Antonio rally page as served, trimmed
# to the date line and the venue the matcher reads
SA_SUB = ("Donald Trump - Midterm Rally in San Antonio, Texas originally "
          "scheduled for October 7, 2026")
SA_URL = ("https://events.gop.com/events/"
          "midterm-rally-in-san-antonio-texas-president-donald-j-trump")
SA_HTML = ("<title>Midterm Rally in San Antonio, Texas featuring President "
           "Donald J. Trump</title><div class=\"mobile-info\"><p>\n"
           "                 Wed, October 07, 2026 - 06:00 pm\n"
           "                                     (US/Central)\n"
           "                             </p><p>Doors Open: 02:30 PM</p>"
           "<p>Freeman Coliseum<br></p>3201 E Houston St, San Antonio, TX")


class _Resp:
    def __init__(self, code, text=""):
        self.status_code, self.text = code, text


class TestRncRallyStart(unittest.TestCase):

    def _get(self, pages):
        calls = []

        def get(url):
            calls.append(url)
            return _Resp(200, pages[url]) if url in pages else _Resp(404)
        return get, calls

    def test_name_from_the_sub_title_rallies_only(self):
        self.assertEqual(ieo.rnc_event_name(SA_SUB), "Midterm Rally in San Antonio, Texas")
        self.assertIsNone(ieo.rnc_event_name(
            "Donald Trump - Oval Office announcement originally scheduled for "
            "October 7, 2026"))
        self.assertIsNone(ieo.rnc_event_name("Donald Trump - Rally"))   # no place
        self.assertIsNone(ieo.rnc_event_name(""))

    def test_the_page_time_in_its_own_zone(self):
        get, calls = self._get({SA_URL: SA_HTML})
        dt, url = ieo.rnc_rally_start(SA_SUB, date(2026, 10, 7), get=get)
        self.assertEqual(url, SA_URL)
        self.assertEqual(dt.isoformat(), "2026-10-07T19:00:00-04:00")   # 6pm CDT
        self.assertEqual(calls, [SA_URL])                 # first slug hit

    def test_remarks_time_beats_the_program_start(self):
        # Jack 2026-10-08: "Use the speaker time for things like trump remarks"
        # (Syracuse, 10/09: header 05:30 pm = program start; remarks 7:00 PM)
        html = (SA_HTML.replace("Wed, October 07, 2026 - 06:00 pm",
                                "Wed, October 07, 2026 - 05:30 pm")
                .replace("(US/Central)", "(US/Eastern)")
                + "<p>Event Schedule: 3:00 PM EST: Doors Open&nbsp; 5:30 PM EST: "
                  "Program Begins&nbsp; 7:00 PM EST: Remarks Begin</p>")
        get, _ = self._get({SA_URL: html})
        dt, _ = ieo.rnc_rally_start(SA_SUB, date(2026, 10, 7), get=get)
        self.assertEqual(dt.isoformat(), "2026-10-07T19:00:00-04:00")
        # read in the header's zone: 7:00 PM CDT = 8:00 PM EDT
        get, _ = self._get({SA_URL: html.replace("(US/Eastern)", "(US/Central)")})
        dt, _ = ieo.rnc_rally_start(SA_SUB, date(2026, 10, 7), get=get)
        self.assertEqual(dt.isoformat(), "2026-10-07T20:00:00-04:00")
        # a remarks time before the header, or > 6h after it, is not taken
        for bad in ("4:00 PM EST: Remarks Begin", "11:45 PM EST: Remarks Begin"):
            get, _ = self._get({SA_URL: html.replace("7:00 PM EST: Remarks Begin", bad)})
            dt, _ = ieo.rnc_rally_start(SA_SUB, date(2026, 10, 7), get=get)
            self.assertEqual(dt.isoformat(), "2026-10-07T17:30:00-04:00", bad)

    def test_state_abbreviated_slug(self):
        # Syracuse 10/09: the page is "...-in-syracuse-ny-president-donald-j-trump"
        sub = ("Donald Trump - Midterm Rally in Syracuse, New York originally "
               "scheduled for October 9, 2026")
        url = ieo.RNC_EVENTS_BASE + "midterm-rally-in-syracuse-ny-president-donald-j-trump"
        html = ("Fri, October 09, 2026 - 05:30 pm (US/Eastern) Doors Open: 03:00 PM "
                "Nicholas J. Pirro Convention Center, Syracuse, NY. Event Schedule: "
                "3:00 PM EST: Doors Open&nbsp; 5:30 PM EST: Program Begins&nbsp; "
                "7:00 PM EST: Remarks Begin")
        get, calls = self._get({url: html})
        dt, got = ieo.rnc_rally_start(sub, date(2026, 10, 9), get=get)
        self.assertEqual((got, dt.isoformat()), (url, "2026-10-09T19:00:00-04:00"))
        self.assertEqual(len(calls), len(ieo.RNC_SLUG_SUFFIXES) + 1)  # full names first
        self.assertEqual(ieo._rnc_names("Rally in Washington, District of Columbia"),
                         ["Rally in Washington, District of Columbia", "Rally in Washington dc"])
        self.assertEqual(ieo._rnc_names("Rally at Mar-a-Lago"), ["Rally at Mar-a-Lago"])

    def test_later_slug_variants_are_tried(self):
        alt = SA_URL.replace("-president-donald-j-trump",
                             "-featuring-president-donald-j-trump")
        get, calls = self._get({alt: SA_HTML})
        dt, url = ieo.rnc_rally_start(SA_SUB, date(2026, 10, 7), get=get)
        self.assertEqual((url, len(calls)), (alt, 2))

    def test_wrong_date_wrong_city_or_no_page_is_nothing(self):
        get, _ = self._get({SA_URL: SA_HTML})
        self.assertIsNone(ieo.rnc_rally_start(SA_SUB, date(2026, 10, 8), get=get))
        get, _ = self._get({SA_URL: SA_HTML.replace("San Antonio", "Austin")})
        self.assertIsNone(ieo.rnc_rally_start(SA_SUB, date(2026, 10, 7), get=get))
        get, calls = self._get({})
        self.assertIsNone(ieo.rnc_rally_start(SA_SUB, date(2026, 10, 7), get=get))
        self.assertEqual(len(calls), 2 * len(ieo.RNC_SLUG_SUFFIXES))   # -texas, -tx
        get, calls = self._get({SA_URL: SA_HTML.replace("06:00 pm", "TBD")})
        self.assertIsNone(ieo.rnc_rally_start(SA_SUB, date(2026, 10, 7), get=get))
        # a fetch error is a miss, not a crash
        def boom(url):
            raise OSError("down")
        self.assertIsNone(ieo.rnc_rally_start(SA_SUB, date(2026, 10, 7), get=boom))
        # not a rally: never fetched
        get, calls = self._get({})
        self.assertIsNone(ieo.rnc_rally_start(
            "Donald Trump - Oval Office announcement originally scheduled for "
            "October 7, 2026", date(2026, 10, 7), get=get))
        self.assertEqual(calls, [])

    def test_rnc_provenance_is_labelled_so_the_wh_schedule_can_replace_it(self):
        out = ieo.provenance_batch([], [], [], [
            ("KXTRUMPMENTION-26OCT07", "2026-10-07T19:00:00-04:00", "RNC events", "x"),
            ("KXTRUMPMENTION-26OCT05", "2026-10-05T19:00:00-04:00", "WH schedule", "y")])
        self.assertEqual([t[2] for t in out],
                         ["broadcast schedule [RNC events]", "broadcast schedule"])
        self.assertEqual(ieo.provenance_of(out[0][2]), "read")

# KXTRUMPMENTIONB-26OCT07 / KXTRUMPMENTION-26OCT07, as the calendar read the
# night before (2026-10-07 02:40Z)
OCT07 = [
    _e("2026-10-07", None, "TBD: The President departs the White House en "
       "route San Antonio, Texas", "The White House"),
    _e("2026-10-07", "08:00:00", "The President participates in Executive Time",
       "The White House"),
    _e("2026-10-07", "10:00:00", "The President participates in a Policy "
       "Meeting", "Oval Office"),
    _e("2026-10-07", "12:30:00", "The President participates in a Policy "
       "Meeting", "Oval Office"),
    _e("2026-10-07", "13:00:00", "The President makes an Announcement",
       "The White House"),
    _e("2026-10-07", "13:30:00", "Out-of-Town Travel Pool Call Time",
       "Joint Base Andrews"),
    _e("2026-10-07", "19:00:00", "The President delivers Remarks [6:00 PM "
       "Local]", "Freeman Coliseum, San Antonio, TX"),
]


class TestSingleWordUnique(unittest.TestCase):
    """Jack 2026-10-06: "teach the matcher to accept a single-word match when
    exactly one timed entry that day contains it"."""

    def setUp(self):
        self._saved = dict(ieo._wh_cache)
        ieo._wh_cache.clear()
        self.addCleanup(lambda: (ieo._wh_cache.clear(), ieo._wh_cache.update(self._saved)))

    def test_one_word_one_entry_resolves(self):
        ieo._wh_cache["entries"] = OCT07
        dt, det = ieo.wh_schedule_start(
            "What will Trump say during his announcement?", date(2026, 10, 7),
            "Donald Trump - Oval Office announcement originally scheduled for "
            "October 7, 2026")
        self.assertEqual((dt.isoformat(), det),
                         ("2026-10-07T13:00:00-04:00", "The President makes an Announcement"))
        # the rally still resolves through the place fallback
        dt, _ = ieo.wh_schedule_start(
            "What will Trump say during his rally in Texas?", date(2026, 10, 7),
            "Donald Trump - Midterm Rally in San Antonio, Texas originally "
            "scheduled for October 7, 2026")
        self.assertEqual(dt.isoformat(), "2026-10-07T19:00:00-04:00")

    def test_one_word_two_entries_is_nothing(self):
        ieo._wh_cache["entries"] = OCT07
        self.assertIsNone(ieo.wh_schedule_start(
            "What will Trump say during his meeting?", date(2026, 10, 7)))
        ieo._wh_cache["entries"] = OCT07 + [
            _e("2026-10-07", "16:00:00", "The President makes an Announcement",
               "Roosevelt Room")]
        self.assertIsNone(ieo.wh_schedule_start(
            "What will Trump say during his announcement?", date(2026, 10, 7)))
        # a travel entry never counts
        ieo._wh_cache["entries"] = [
            _e("2026-10-07", "13:00:00", "The President departs for the "
               "Announcement venue", "x")]
        self.assertIsNone(ieo.wh_schedule_start(
            "What will Trump say during his announcement?", date(2026, 10, 7)))
        # an untimed entry does not count, nor does another day's
        ieo._wh_cache["entries"] = [
            _e("2026-10-07", None, "TBD: The President makes an Announcement", "x"),
            _e("2026-10-08", "13:00:00", "The President makes an Announcement", "x")]
        self.assertIsNone(ieo.wh_schedule_start(
            "What will Trump say during his announcement?", date(2026, 10, 7)))


class _Sched:
    """A TVmaze /schedule response."""

    def __init__(self, entries):
        self._entries = entries

    def raise_for_status(self):
        pass

    def json(self):
        return self._entries


def _ep(name, airstamp, network="ABC"):
    return {"airstamp": airstamp, "show": {"name": name, "network": {"name": network}}}


# the 2026-10-12 US schedule, trimmed
OCT12_TV = [
    _ep("ABC News Live Reports", "2026-10-12T21:00:00+00:00", None),
    _ep("ABC World News Tonight with David Muir", "2026-10-12T22:30:00+00:00"),
    _ep("Dancing with the Stars", "2026-10-13T00:00:00+00:00"),
]


class TestTvmazeAirtime(unittest.TestCase):
    """Jack 2026-10-12, KXWORLDNEWSMENTION-26OCT12: the anchor in TVmaze's
    show name left every World News Tonight event without a start."""

    def _air(self, title, entries):
        from unittest import mock
        with mock.patch.object(ieo.requests, "get", lambda *a, **k: _Sched(entries)):
            return ieo.tvmaze_airtime(title, date(2026, 10, 12))

    def test_the_anchor_is_cut_from_the_show_name(self):
        title = ieo.SHOW_TITLE_RE.search(
            "What will the reporters say during ABC World News Tonight?").group(1)
        dt, net = self._air(title, OCT12_TV)
        self.assertEqual((dt.isoformat(), net), ("2026-10-12T18:30:00-04:00", "ABC"))

    def test_a_lower_case_tail_is_not_an_anchor(self):
        self.assertIsNone(self._air("Dancing", OCT12_TV))
        dt, _ = self._air("Dancing with the Stars", OCT12_TV)
        self.assertEqual(dt.isoformat(), "2026-10-12T20:00:00-04:00")

    def test_an_exact_name_beats_an_anchored_one(self):
        entries = [_ep("Special Report with Bret Baier", "2026-10-12T22:00:00+00:00", "FOX News"),
                   _ep("Special Report", "2026-10-13T03:00:00+00:00", "FOX News")]
        dt, _ = self._air("Special Report", entries)
        self.assertEqual(dt.isoformat(), "2026-10-12T23:00:00-04:00")

    def test_the_earliest_airing_wins(self):
        entries = [_ep("ABC World News Tonight with David Muir", "2026-10-12T23:30:00+00:00"),
                   _ep("ABC World News Tonight with David Muir", "2026-10-12T22:30:00+00:00")]
        dt, _ = self._air("ABC World News Tonight", entries)
        self.assertEqual(dt.isoformat(), "2026-10-12T18:30:00-04:00")

    def test_no_match_or_no_airstamp_is_nothing(self):
        self.assertIsNone(self._air("NBC Nightly News", OCT12_TV))
        self.assertIsNone(self._air("ABC World News Tonight",
                                    [_ep("ABC World News Tonight with David Muir", None)]))


class TestClassifyBlocklist(unittest.TestCase):
    def test_an_exact_series_cut_is_skipped(self):
        # Jack 2026-11-01, "i thought it was blocked": the KXLOLTEEMO- cut
        # missed this name check, so the family watch re-enrolled it into the
        # LoL family every 30 min and emailed each time
        verdict, why = ieo.classify_series("KXLOLTEEMO", "KXLOLTEEMO-WORLDS26-Y")
        self.assertEqual((verdict, why), ("skip", "blocklisted (cloud fleet / manual)"))
        self.assertNotEqual(
            ieo.classify_series("KXLOLREGION", "KXLOLREGION-WORLDS26-LCK")[0], "skip")


class TestLaborDealsOffField(unittest.TestCase):
    """Jack 2026-12-02 on KXMLBCBA ("dont quote"): a league's collective
    bargaining agreement and its terms are labor news decided at the table,
    not play -- the league auto family refuses them by Kalshi's contract
    (PLAYERAGREEMENT) and by name (CBA, LOCKOUT)."""

    @staticmethod
    def _se(tag, contract):
        return {"category": "Sports", "tags": [tag], "title": "t",
                "contract_url": f"https://kalshi.example/{contract}.pdf"}

    def test_cba_markets_are_refused(self):
        for s, sample, tag, contract in (
                ("KXMLBCBA", "KXMLBCBA-28-27JAN01", "Baseball", "PLAYERAGREEMENT"),
                ("KXMLBCBATERMS", "KXMLBCBATERMS-27DEC01CAP-YES", "Baseball", "PLAYERAGREEMENT"),
                ("KXNBACBA", "KXNBACBA-27-X", "Basketball", "SOMENEWCONTRACT"),
                ("KXNHLLOCKOUT", "KXNHLLOCKOUT-27-X", "Hockey", "SOMENEWCONTRACT")):
            e, why = ieo.league_auto_entry_for(None, s, sample, self._se(tag, contract))
            self.assertIsNone(e, (s, e))
            self.assertIn("off-field", why, s)

    def test_an_on_field_season_prop_still_enrolls(self):
        e, why = ieo.league_auto_entry_for(None, "KXMLBPLAYOFFHRS", "KXMLBPLAYOFFHRS-26-T40",
                                           self._se("Baseball", "ENTITYOUTCOME"))
        self.assertIsNotNone(e, why)
        self.assertEqual(e["league"], "MLB")


class TestEnrollByShape(unittest.TestCase):
    """ENROLL BY SHAPE in the enroller (P2, Jack 2026-12-03: "a new series whose
    category, settlement source and strike structure match an enrolled family
    joins it"): a series no family above took joins its sibling's file -- the
    shape file, or the finecon group's -- and its review row says why not when
    a sibling has its shape. enroll_new_series on fakes: Kalshi's programs and
    series, P1's sweep, the shape check (find_sibling has its own tests)."""
    SHAPE = {"category": "Economics", "contract": "ZQSTAT", "sources": ["Zq Agency"],
             "frequency": "monthly", "strikes": ["greater"]}
    SERIES = ("KXZQSHAPEONE", "KXZQSHAPETWO", "KXZQSHAPETHREE", "KXZQSHAPEFOUR",
              "KXZQSHAPEFIVE", "KXZQSHAPESIX")
    GAP = "KXZQSIB has rules keyed by name that it would miss: SAT_MULT_EXCLUDE"
    WHY = "no rule takes it"

    def setUp(self):
        import json
        from unittest import mock
        import imm_shape_join as sj
        imm = ieo.imm
        self.imm, self.sj, self.json = imm, sj, json
        live = os.path.join("Documents", "KL")
        for p in (imm.shape_auto_path(), imm.FINECON_EXTRA_FILE):
            self.assertNotIn(live, os.path.abspath(p))        # the sandbox's
        test = self

        class _Client:
            def get(self, path, params=None):
                if path == "/incentive_programs":
                    if (params or {}).get("status") != "active":
                        return {"incentive_programs": []}
                    return {"incentive_programs": [{"market_ticker": f"{x}-27JAN31-T5"}
                                                   for x in test.SERIES]}
                if path.startswith("/series/"):
                    x = path[len("/series/"):]
                    return {"series": {"ticker": x, "title": f"Zq {x}", "category": "Economics",
                                       "frequency": "monthly", "settlement_sources": [
                                           {"name": "Zq Agency", "url": "https://zq.gov/"}]}}
                raise AssertionError(path)
        self.client = _Client()
        # the dashboard: nothing quoted before, unless a test says so; read
        # once a run, and only for a join
        self.D = {"day_fields": ["rew", "pnl", "rest"], "days": {}}
        self.dash_reads = 0

        def dash_get():
            self.dash_reads += 1
            return self.D
        self.dash_get = dash_get
        # P1's sweep: every series read and open, each with its shape but SIX's
        verdicts = {x: {"verdict": "open", "title": f"Zq {x}", "shape": dict(self.SHAPE)}
                    for x in self.SERIES[:-1]}
        verdicts["KXZQSHAPESIX"] = {"verdict": "open", "title": "Zq KXZQSHAPESIX"}
        self.sweeps = []

        def run_sweep(client, series=None, dry=False, log=None):
            self.sweeps.append(sorted(series or []))
            return verdicts, [], []
        outcomes = {"KXZQSHAPEONE": ("KXZQSIB", "list", "the shape of KXZQSIB's family"),
                    "KXZQSHAPETWO": ("KXZQFIN", "finecon", "the shape of KXZQFIN's family"),
                    "KXZQSHAPETHREE": (None, "", sj.NO_SIBLING),
                    "KXZQSHAPEFOUR": (None, "", self.GAP)}
        self.found = []

        def find_sibling(imm_, x, shapes, seen):
            self.found.append(x)
            if x == "KXZQSHAPEFIVE":
                raise RuntimeError("boom")
            if x not in shapes:
                return None, "", sj.NOT_READ
            return outcomes[x]
        self.merged = []
        for p in (mock.patch.object(ieo.imm_info_risk, "run_sweep", run_sweep),
                  mock.patch.object(imm, "load_info_risk", lambda *a, **k: None),
                  mock.patch.object(imm, "INFO_RISK_HELD", {}),
                  mock.patch.object(imm, "ALLOWLIST_ONLY", True),
                  mock.patch.object(imm, "SHAPE_AUTO", True),
                  mock.patch.object(ieo, "classify_series", lambda x, sample: ("review", self.WHY)),
                  mock.patch.object(ieo.imm_shape_join, "find_sibling", find_sibling),
                  mock.patch.object(ieo, "_merge_series_file",
                                    lambda path, adds: self.merged.append((path, list(adds)))),
                  mock.patch.object(ieo, "log", lambda *a, **k: None)):
            p.start()
            self.addCleanup(p.stop)
        self._clean()
        self.addCleanup(self._clean)

    def _clean(self):
        try:
            os.remove(self.imm.shape_auto_path())
        except OSError:
            pass
        self.imm.SHAPE_AUTO_SERIES.clear()
        self.imm._shape_auto_state["mtime"] = 0.0

    def _shape_file(self):
        with open(self.imm.shape_auto_path(), encoding="utf-8") as f:
            return self.json.load(f)["series"]

    def test_a_shape_file_that_will_not_write_is_not_enrolled(self):
        # the merge with claude/imm-enroller-phases (2026-12-05): a shape join whose
        # file will not write is a failed join like any other -- before, its series
        # stayed in `enrolled` and the 6:45 run logged them ENROLLED
        cut = '{"series": {"KXZQOLD": '
        with open(self.imm.shape_auto_path(), "w", encoding="utf-8") as f:
            f.write(cut)
        failed = []
        enrolled, _review = ieo.enroll_new_series(self.client, dry=False, dash_get=self.dash_get,
                                                  join_failed=failed)
        self.assertEqual({x for x, _w, _s in enrolled}, {"KXZQSHAPETWO"})    # finecon still joins
        self.assertEqual([(x, fam) for x, _w, _s, fam, _e in failed], [("KXZQSHAPEONE", "shape")])
        self.assertTrue(failed[0][4].startswith("JSONDecodeError"), failed)
        with open(self.imm.shape_auto_path(), encoding="utf-8") as f:
            self.assertEqual(f.read(), cut)                                # left as it was

    def test_a_series_of_a_listed_familys_shape_joins_it(self):
        enrolled, review = ieo.enroll_new_series(self.client, dry=False, dash_get=self.dash_get)
        why = {x: w for x, w, _sample in enrolled}
        self.assertEqual(why, {
            "KXZQSHAPEONE": "the shape of KXZQSIB's family -> its guard set "
                            "(shape_auto_series.json)",
            "KXZQSHAPETWO": "the shape of KXZQFIN's family -> finecon group"})
        data = self._shape_file()
        self.assertEqual(list(data), ["KXZQSHAPEONE"])
        e = data["KXZQSHAPEONE"]
        self.assertEqual((e["sibling"], e["shape"], e["title"]),
                         ("KXZQSIB", self.SHAPE, "Zq KXZQSHAPEONE"))
        self.assertEqual(self.merged, [(self.imm.FINECON_EXTRA_FILE, ["KXZQSHAPETWO"])])
        # the review rows: why not, when a sibling has its shape or the check failed
        rows = {x: w for x, w, _sample in review}
        self.assertEqual(rows, {"KXZQSHAPETHREE": self.WHY,          # no sibling: nothing to say
                                "KXZQSHAPESIX": self.WHY,            # no shape read
                                "KXZQSHAPEFOUR": f"{self.WHY}; shape: {self.GAP}",
                                "KXZQSHAPEFIVE": f"{self.WHY}; shape: the shape check failed "
                                                 f"(RuntimeError)"})
        self.assertEqual(self.sweeps, [sorted(self.SERIES)])        # P1 read first
        self.assertEqual(self.dash_reads, 1)
        # the bot reads the member at once, and quotes it while a list admits
        # KXZQSIB (listed nowhere here)
        self.assertEqual(self.imm.load_shape_auto_series(), 1)
        self.assertEqual(self.imm.SHAPE_AUTO_SERIES, {"KXZQSHAPEONE": "KXZQSIB"})
        self.assertFalse(self.imm.shape_auto_series("KXZQSHAPEONE"))

    def test_dry_writes_nothing(self):
        enrolled, _review = ieo.enroll_new_series(self.client, dry=True, dash_get=self.dash_get)
        self.assertEqual(sorted(x for x, _w, _s in enrolled), ["KXZQSHAPEONE", "KXZQSHAPETWO"])
        self.assertFalse(os.path.exists(self.imm.shape_auto_path()))
        self.assertEqual(self.merged, [])

    def test_the_kill_switch(self):
        from unittest import mock
        with mock.patch.object(self.imm, "SHAPE_AUTO", False):       # IMM_SHAPE_AUTO=0
            enrolled, review = ieo.enroll_new_series(self.client, dry=False, dash_get=self.dash_get)
        self.assertEqual(enrolled, [])
        self.assertEqual({w for _x, w, _s in review}, {self.WHY})
        self.assertEqual(self.found, [])
        self.assertFalse(os.path.exists(self.imm.shape_auto_path()))
        self.assertEqual(self.merged, [])
        self.assertEqual(self.dash_reads, 0)

    def test_a_series_the_bot_quoted_before_does_not_join(self):
        # no rule admits it now because a decision took it out (KXEIACRUDEW,
        # cut by Jack 11/19): a join does not undo it
        self.D["days"] = {"2026-11-18": {"m": {"KXZQSHAPEONE-26NOV18-T5": [0.2, 0.0, 1.0]}}}
        enrolled, review = ieo.enroll_new_series(self.client, dry=False, dash_get=self.dash_get)
        self.assertEqual([x for x, _w, _s in enrolled], ["KXZQSHAPETWO"])
        rows = {x: w for x, w, _sample in review}
        self.assertEqual(rows["KXZQSHAPEONE"],
                         f"{self.WHY}; shape: the bot quoted it before (to 2026-11-18) and no "
                         f"rule admits it now: a decision took it out, which this does not undo")
        self.assertFalse(os.path.exists(self.imm.shape_auto_path()))

    def test_no_dashboard_no_join(self):
        enrolled, review = ieo.enroll_new_series(self.client, dry=False, dash_get=lambda: None)
        self.assertEqual(enrolled, [])
        rows = {x: w for x, w, _sample in review}
        for x in ("KXZQSHAPEONE", "KXZQSHAPETWO"):
            self.assertEqual(rows[x], f"{self.WHY}; shape: no dashboard read, so whether the bot "
                                      f"quoted it before is not known: asked again next run")
        self.assertEqual(self.merged, [])


class TestAFailedReadNeverWipesAFile(unittest.TestCase):
    """2026-12-05 ("Make the 6:45 enroller survive one failed step"): this task
    writes back whole every file it reads. One that was there but would not read
    (a lock, a broken hand edit) read as EMPTY, and the write after it replaced
    the file with this run's few entries -- 413 election series, 515 overrides on
    12/05. Now it raises and the file is left byte for byte; every write goes
    through this process's own temp file and replace_retry."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ieo_files_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.logs = []
        p = mock.patch.object(ieo, "log", lambda m, *a, **k: self.logs.append(m))
        p.start()
        self.addCleanup(p.stop)

    def _path(self, name, body=None):
        p = os.path.join(self.dir, name)
        if body is not None:
            with open(p, "w", encoding="utf-8") as f:
                f.write(body)
        return p

    @staticmethod
    def _bytes(p):
        with open(p, "rb") as f:
            return f.read()

    def _tmps(self):
        return [f for f in os.listdir(self.dir) if f.endswith(".tmp")]

    def test_what_reads_as_empty_and_what_raises(self):
        r = ieo._read_json
        self.assertEqual(r(self._path("missing.json"), {}), {})
        self.assertEqual(r(self._path("empty.json", ""), {}), {})
        self.assertEqual(r(self._path("blank.json", " \n"), {}), {})
        self.assertEqual(r(self._path("null.json", "null"), {}), {})
        self.assertEqual(r(self._path("bom.json", "﻿{\"a\": 1}"), {}), {"a": 1})
        for name, body in (("cut.json", '{"series": ["KXA",'), ("list.json", '["KXA"]')):
            with self.assertRaises(ValueError, msg=name):
                r(self._path(name, body), {})
        with self.assertRaises(ValueError):
            r(self._path("shape.json", '{"series": {"KXA": {}}}'), {}, series=list)
        self.assertEqual(r(self._path("ok.json", '{"series": ["KXA"]}'), {}, series=list),
                         {"series": ["KXA"]})

    def test_a_lock_is_read_again_and_a_lasting_one_raises(self):
        p = self._path("locked.json", '{"series": ["KXA"]}')
        real_open = open
        left = {"n": 2}

        def flaky(path, *a, **k):
            if path == p and left["n"] > 0:
                left["n"] -= 1
                raise PermissionError(13, "sharing violation", path)
            return real_open(path, *a, **k)
        with mock.patch.object(ieo, "open", flaky, create=True), \
                mock.patch.object(ieo, "_READ_WAIT_S", 0):
            self.assertEqual(ieo._read_json(p, {}), {"series": ["KXA"]})
            left["n"] = 10 ** 6
            with mock.patch.object(ieo, "_READ_TRIES", 3), self.assertRaises(PermissionError):
                ieo._read_json(p, {})

    def test_a_family_file_that_will_not_read_is_left_as_it_is(self):
        for merge, body in ((ieo._merge_series_file, '{"series": ["KXA", "KXB"'),
                            (ieo._merge_series_file, '{"series": {"KXA": {}}}'),
                            (ieo._merge_nfl_auto_file, '{"series": {"KXNFLA": {"size": "lad'),
                            (ieo._merge_nfl_auto_file, '{"series": ["KXNFLA"]}')):
            p = self._path("family.json", body)
            before = self._bytes(p)
            adds = ({"KXNEW": {"kind": "game"}} if merge is ieo._merge_nfl_auto_file
                    else ["KXNEW"])
            with self.assertRaises(ValueError, msg=body):
                merge(p, adds)
            self.assertEqual(self._bytes(p), before, body)
            self.assertEqual(self._tmps(), [])

    def test_every_write_goes_through_a_temp_of_its_own_and_replace_retry(self):
        calls = []
        real = ieo.replace_retry

        def spy(src, dst, *a, **k):
            calls.append((src, dst))
            return real(src, dst, *a, **k)
        fam, nfl = self._path("family.json"), self._path("nfl.json")
        ov, meta = self._path("overrides.json"), self._path("meta.json")
        ev, iso = "KXEARNINGSMENTIONFOO-26DEC10", "2026-12-10T16:00:00-05:00"
        with mock.patch.object(ieo, "replace_retry", spy), \
                mock.patch.object(ieo, "EVENT_OVERRIDES_FILE", ov), \
                mock.patch.object(ieo, "OVERRIDE_META_FILE", meta):
            ieo._merge_series_file(fam, ["KXB", "KXA"])
            ieo._merge_series_file(fam, ["KXC"])
            ieo._merge_nfl_auto_file(nfl, {"KXNFLA": {"kind": "game"}})
            ieo.write_file({ev: iso})
            ieo.record_meta([(ev, iso, "after close (4pm ET, Nasdaq)")], {ev: iso})
            self.assertEqual(ieo.load_file(), {ev: iso})
            self.assertEqual(ieo.load_meta()[ev]["confidence"], "read")
        pid = os.getpid()
        self.assertEqual(calls, [(f"{fam}.{pid}.tmp", fam), (f"{fam}.{pid}.tmp", fam),
                                 (f"{nfl}.{pid}.tmp", nfl), (f"{ov}.{pid}.tmp", ov),
                                 (f"{meta}.{pid}.tmp", meta)])
        with open(fam, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"series": ["KXA", "KXB", "KXC"]})
        self.assertEqual(self._tmps(), [])

    def test_a_write_waits_out_a_reader_holding_the_file(self):
        # Windows: os.replace fails while another handle holds the target -- the
        # bot reads these files every few seconds -- and replace_retry waits
        p = self._path("family.json", '{"series": ["KXA"]}')
        held = open(p, encoding="utf-8")
        t = threading.Timer(0.6, held.close)
        t.start()
        try:
            ieo._merge_series_file(p, ["KXB"])
        finally:
            t.cancel()
            held.close()
        with open(p, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"series": ["KXA", "KXB"]})
        self.assertEqual(self._tmps(), [])

    def test_a_failed_write_takes_its_temp_file_away(self):
        p = self._path("family.json", '{"series": ["KXA"]}')
        before = self._bytes(p)

        def locked(src, dst, *a, **k):
            raise PermissionError(5, "Access is denied", dst)
        with mock.patch.object(ieo, "replace_retry", locked), self.assertRaises(PermissionError):
            ieo._merge_series_file(p, ["KXB"])
        self.assertEqual(self._bytes(p), before)
        self.assertEqual(self._tmps(), [])

    def test_an_unreadable_sidecar_is_left_as_it_is(self):
        meta = self._path("meta.json", '{"KXEARNINGSMENTIONCELH-26AUG06": {"iso": "x"')
        before = self._bytes(meta)
        with mock.patch.object(ieo, "OVERRIDE_META_FILE", meta):
            ieo.record_meta([("KXEARNINGSMENTIONFOO-26DEC10", "2026-12-10T07:00:00-05:00",
                              "hand-set by operator")],
                            {"KXEARNINGSMENTIONFOO-26DEC10": "2026-12-10T07:00:00-05:00"})
        self.assertEqual(self._bytes(meta), before)                 # and it never raised
        self.assertTrue(any("sidecar not written" in m for m in self.logs), self.logs)

    def test_a_join_that_will_not_write_leaves_its_series_out(self):
        enrolled = [("KXA", "why a", "KXA-1"), ("KXB", "why b", "KXB-1"), ("KXC", "why c", "KXC-1")]
        failed = []

        def locked(path, additions):
            raise PermissionError(5, "Access is denied", path)
        self.assertFalse(ieo._join("election", locked, "x.json", ["KXA", "KXB"], enrolled, failed))
        self.assertEqual(enrolled, [("KXC", "why c", "KXC-1")])
        self.assertEqual([(s, why, fam) for s, why, _x, fam, _e in failed],
                         [("KXA", "why a", "election"), ("KXB", "why b", "election")])
        self.assertTrue(all(e.startswith("PermissionError") for *_r, e in failed))
        self.assertEqual([m.split(" (")[0] for m in self.logs],
                         ["! ENROLL FAILED KXA", "! ENROLL FAILED KXB"])
        wrote = []
        self.assertTrue(ieo._join("extra-allow", lambda p, a: wrote.append((p, a)), "y.json",
                                  ["KXC"], enrolled, failed))
        self.assertEqual(wrote, [("y.json", ["KXC"])])
        self.assertEqual(enrolled, [("KXC", "why c", "KXC-1")])
        self.assertEqual(len(failed), 2)


class TestMainSurvivesOneFailedStep(unittest.TestCase):
    """2026-12-05: the first step of the 6:45 run to raise ended the run -- a
    Kalshi error in the enroll pass left that run's release, call, stale-ticker
    and broadcast cutoffs unwritten and its summary and email unsent. Now each
    step runs whatever the steps before it did; a failed one is logged "!" with
    its traceback, named in the run summary, and the run exits 1, as when the
    failure ended it."""

    EV = "KXEARNINGSMENTIONFOO-26DEC10"
    ISO = "2026-12-10T16:00:00-05:00"
    OLD = "KXEARNINGSMENTIONOLD-26DEC01"

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ieo_main_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.ov = os.path.join(self.dir, "event_start_overrides.json")
        self.summary = os.path.join(self.dir, "overrides_last_runs.json")
        self.logs, self.mails, self.called = [], [], []
        test = self

        class _Alerter:
            enabled = True

            def __init__(self, *a, **k):
                pass

            def send_message(self, body, subject="", html=None):
                test.mails.append((subject, body))
                return True

        def called(name, ret):
            def f(*a, **k):
                test.called.append(name)
                return ret
            return f
        rel = (ieo.ET.localize(datetime(2026, 12, 10, 16, 0)), "after close (4pm ET, Nasdaq)")
        for name, val in (
                ("log", lambda m, *a, **k: self.logs.append(m)),
                ("EVENT_OVERRIDES_FILE", self.ov),
                ("OVERRIDE_META_FILE", os.path.join(self.dir, "meta.json")),
                ("SUMMARY_FILE", self.summary), ("Alerter", _Alerter),
                ("build_client", lambda: object()),
                ("load_file_event_overrides", lambda: 0),
                ("enroll_new_series", called("enroll", ([], []))),
                ("discover_company_disclosure", called("release", [])),
                ("discover_events", called("calls", [self.EV])),
                ("nasdaq_release_datetime", lambda tkr, now, days: rel),
                ("announced_release", lambda client, ev, now, rel: None),
                ("discover_stale_ticker_events", called("stale", [])),
                ("discover_broadcast_mention_events", called("broadcast", []))):
            p = mock.patch.object(ieo, name, val)
            p.start()
            self.addCleanup(p.stop)
        feed = types.ModuleType("imm_feed_audit")
        feed.delta_for_email = lambda client=None, save_state=True, found=None: ([], [])
        self.err = io.StringIO()
        for p in (mock.patch.dict(sys.modules, {"imm_feed_audit": feed}),
                  mock.patch("sys.stderr", self.err)):
            p.start()
            self.addCleanup(p.stop)

    def _run(self, *argv):
        rc = ieo.main(list(argv))
        with open(self.summary, encoding="utf-8") as f:
            return rc, json.load(f)[-1]

    def _overrides(self):
        with open(self.ov, encoding="utf-8") as f:
            return json.load(f)

    def _ov_bytes(self):
        with open(self.ov, "rb") as f:
            return f.read()

    def test_the_action_email_subject_names_what_needs_you(self):
        # Jack 2026-12-09: "go through my email alerts and find any that arent
        # formatted clearly and fix it" -- 12/09 21:46Z read "IMM overrides ACTION:
        # calls 0+/0?, releases 0+/0?, broadcast 0+/0?, audit 7 new" for 4 findings
        feed = sys.modules["imm_feed_audit"]

        def delta(client=None, save_state=True, found=None):
            found.update(unearnable=[], absent=["KXCHISNOWM"],
                         families=[("KXENDORSEAOCSEN", 351.0), ("KXSTEAMTOPSELLER", 347.0),
                                   ("KXGFBESTMABANK", 320.4)])
            return (["FEED AUDIT — enrolled family's programs LEFT the feed: KXCHISNOWM.", "",
                     "FEED AUDIT — new paying families NOT in the allowlist:",
                     "  KXENDORSEAOCSEN $351/day pool", "  KXSTEAMTOPSELLER $347/day pool",
                     "  KXGFBESTMABANK $320/day pool", ""], [])
        feed.delta_for_email = delta
        # no verdict read: the email as it was before 12/21
        with mock.patch.object(ieo, "enrol_verdicts", side_effect=RuntimeError("no scan")):
            rc, last = self._run()
        self.assertEqual(rc, 0)
        self.assertEqual(len(self.mails), 1)
        self.assertEqual(self.mails[0][0],
                         "IMM overrides ACTION: 1 enrolled family left the feed: KXCHISNOWM; "
                         "3 new paying families not enrolled: KXENDORSEAOCSEN $351/day, "
                         "KXSTEAMTOPSELLER $347/day, KXGFBESTMABANK $320/day")
        # the morning email's tallies count the findings, not the lines
        self.assertTrue(last["tallies"].endswith(", audit 4 new"), last["tallies"])

    def test_each_new_paying_family_carries_the_scans_verdict(self):
        # review R-261220-16 (Jack 2026-12-21: "yes, do all three"): the mail named
        # KXVENUEPERFORM's $511/day pool and not that Jack had turned it off
        feed = sys.modules["imm_feed_audit"]

        def delta(client=None, save_state=True, found=None):
            found.update(unearnable=[], absent=[], families=[("KXVENUEPERFORM", 511.0), ("KXUNSEC", 348.0)])
            return (["FEED AUDIT — new paying families NOT in the allowlist:",
                     "  KXVENUEPERFORM           $511/day pool", "  KXUNSEC                  $348/day pool",
                     ""], [])
        feed.delta_for_email = delta
        said = {"KXVENUEPERFORM": {"short": "blocked", "text": "DON'T QUOTE: Jack stopped it."},
                "KXUNSEC": {"short": "", "text": "not scored: the scan has not reached it"}}
        with mock.patch.object(ieo, "enrol_verdicts", return_value=said) as ev:
            rc, last = self._run()
        self.assertEqual(rc, 0)
        ev.assert_called_once_with(["KXVENUEPERFORM", "KXUNSEC"])
        self.assertEqual(self.mails[0][0], "IMM overrides ACTION: 2 new paying families not enrolled: "
                                           "KXVENUEPERFORM $511/day (blocked), KXUNSEC $348/day")
        self.assertEqual(last["action_lines"][1:5],
                         ["  KXVENUEPERFORM           $511/day pool", "      DON'T QUOTE: Jack stopped it.",
                          "  KXUNSEC                  $348/day pool",
                          "      not scored: the scan has not reached it"])
        self.assertTrue(last["tallies"].endswith(", audit 2 new"), last["tallies"])

    def test_what_was_not_asked_about_reaches_the_next_action_email_once(self):
        # Jack 2026-12-30 ("Yes" to "Should I fix the alert?"): the audit's notes rode the info
        # lines, which nobody has been sent since the 7:20 email went off on 10/11
        feed, says = sys.modules["imm_feed_audit"], {}

        def delta(client=None, save_state=True, found=None):
            found.update(unearnable=[], absent=list(says["absent"]), families=[])
            if says["quiet"]:
                found["quiet"] = list(says["quiet"])
            return ([f"LEFT the feed: {s}" for s in says["absent"]],
                    ["the state line"] + says["quiet"])
        feed.delta_for_email = delta
        says.update(absent=[], quiet=["feed-audit: KXA not asked"])
        _rc, last = self._run()
        self.assertEqual(self.mails, [])
        self.assertRegex(last["quiet"][0], r"^\d\d/\d\d \d\d:\d\d ET feed-audit: KXA not asked$")
        says.update(quiet=[])                                   # a run with nothing to say keeps it
        self.assertEqual(self._run()[1]["quiet"], last["quiet"])
        says.update(absent=["KXB"], quiet=["feed-audit: KXC not asked"])
        _rc, sent = self._run()
        body = self.mails[0][1]
        self.assertIn("not asked about, from the runs since your last ACTION email:\n  "
                      + last["quiet"][0] + "\n", body)
        self.assertEqual((body.count("KXA not asked"), body.count("KXC not asked")), (1, 1))
        self.assertEqual(sent["quiet"], [])
        says.update(quiet=[])
        self._run()                                             # sent once
        self.assertEqual(len(self.mails), 2)
        self.assertNotIn("not asked about", self.mails[1][1])

    def test_unsent_notes_reads_any_record(self):
        for runs in ([], None, {}, [None], [{"ts": "x"}], [{"quiet": None}]):
            self.assertEqual(ieo.unsent_notes(runs), [])
        self.assertEqual(ieo.unsent_notes([{"quiet": ["a"]}, {"quiet": ["b"]}]), ["b"])

    def test_action_subject_words(self):
        self.assertEqual(ieo.action_subject(), "")
        self.assertEqual(
            ieo.action_subject(read_err="x", unresolved=["KXA-1", "KXB-1", "KXC-1", "KXD-1"],
                               elec=[("KXNYSENMAJ", "KXNYSENMAJ-27FEB01-JBAI")],
                               found={"families": [("KXONE", 300.0)]}),
            "the overrides file will not read; 4 earnings call(s) with no date: KXA-1, KXB-1, "
            "KXC-1 +1 more; 1 election series need a voting day: KXNYSENMAJ; 1 new paying "
            "family not enrolled: KXONE $300/day")

    def test_a_clean_run_exits_0(self):
        rc, last = self._run()
        self.assertEqual(rc, 0)
        self.assertEqual(self.called, ["enroll", "release", "calls", "stale", "broadcast"])
        self.assertEqual(self._overrides(), {self.EV: self.ISO})
        self.assertEqual(last["failed"], [])
        self.assertNotIn("FAILED", last["tallies"])
        self.assertTrue(any(m.startswith("no action needed") for m in self.logs))

    def test_a_failed_enroll_pass_still_writes_the_cutoffs(self):
        def down(client, dry, join_failed=None):
            raise RuntimeError("kalshi 503")
        with mock.patch.object(ieo, "enroll_new_series", down):
            rc, last = self._run()
        self.assertEqual(rc, 1)                                     # as when it ended the run
        self.assertEqual(self.called, ["release", "calls", "stale", "broadcast"])
        self.assertEqual(self._overrides(), {self.EV: self.ISO})    # phase 2 ran after it
        self.assertEqual(last["failed"],
                         [["enrolling new series (phase 1)", "RuntimeError: kalshi 503"]])
        self.assertIn("enrolling new series (phase 1) FAILED this run: RuntimeError: kalshi 503",
                      last["info"])
        self.assertIn("1 step(s) FAILED", last["tallies"])
        self.assertTrue(any(m.startswith("! enrolling new series (phase 1) FAILED")
                            for m in self.logs))
        self.assertIn("Traceback", self.err.getvalue())             # the task log keeps it
        self.assertIn("RuntimeError: kalshi 503", self.err.getvalue())
        self.assertTrue(any(m.startswith("no action email") for m in self.logs))

    def test_every_cutoff_phase_is_a_step_of_its_own(self):
        for name, step, tag in (
                ("discover_company_disclosure", "release cutoffs (phase 3)", "release"),
                ("discover_events", "earnings call cutoffs (phase 2)", "calls"),
                ("discover_stale_ticker_events", "stale-ticker fixes (phase 2b)", "stale"),
                ("discover_broadcast_mention_events", "broadcast starts (phase 4)", "broadcast")):
            self.called.clear()
            if os.path.exists(self.ov):
                os.remove(self.ov)

            def down(*a, **k):
                raise RuntimeError("down")
            with mock.patch.object(ieo, name, down):
                rc, last = self._run()
            self.assertEqual(rc, 1, step)
            self.assertEqual(last["failed"], [[step, "RuntimeError: down"]], step)
            self.assertEqual(self.called,
                             [x for x in ("enroll", "release", "calls", "stale", "broadcast")
                              if x != tag], step)
            if tag != "calls":                                      # the call cutoff written
                self.assertEqual(self._overrides(), {self.EV: self.ISO}, step)

    def test_a_failed_write_is_a_failed_step(self):
        def locked(data):
            raise PermissionError(5, "Access is denied")
        with mock.patch.object(ieo, "write_file", locked):
            rc, last = self._run()
        self.assertEqual(rc, 1)
        self.assertEqual([s for s, _e in last["failed"]], ["writing the overrides file"])
        self.assertFalse(os.path.exists(self.ov))

    def test_a_failed_join_is_reported_not_enrolled(self):
        def joins(client, dry, join_failed=None):
            join_failed.append(("KXFOOELECTION", "why foo", "KXFOOELECTION-26", "election",
                                "PermissionError: [WinError 5] Access is denied"))
            return [("KXBAR", "why bar", "KXBAR-26")], []
        with mock.patch.object(ieo, "enroll_new_series", joins):
            rc, last = self._run()
        self.assertEqual(rc, 1)
        self.assertIn("ENROLLED KXBAR (why bar) e.g. KXBAR-26", self.logs)
        self.assertFalse(any("ENROLLED KXFOOELECTION" in m for m in self.logs))
        self.assertEqual(last["failed"], [["the election join",
                                           "PermissionError: [WinError 5] Access is denied; "
                                           "not enrolled: KXFOOELECTION"]])
        self.assertIn("series enrolled: KXBAR  [why bar]  e.g. KXBAR-26", last["info"])
        self.assertFalse(any(s.startswith("series enrolled: KXFOOELECTION") for s in last["info"]))
        self.assertEqual(self._overrides(), {self.EV: self.ISO})

    # THE ROW CHECK (Jack 2026-12-12: "Yes, fix it"): the 12/06-12/11 emails asked
    # for a KXJEFFRIESDEFECT voting day whose row had been on file since 11/09
    def _row_check_env(self, spec):
        for p in (mock.patch.object(ieo.imm, "load_election_dates_extra", lambda: 0),
                  mock.patch.object(ieo.imm, "ELECTION_DATES_EXTRA",
                                    list(ieo.imm._parse_election_dates(spec)) if spec else []),
                  mock.patch.object(ieo.imm, "ELECTION_TERM_ENDS", []),
                  mock.patch.dict(ieo.LAST_PAYING, clear=True),
                  mock.patch.object(ieo, "enroll_new_series",
                                    lambda client, dry, join_failed=None:
                                    ([("KXJEFF", ieo.ELECTION_ENROLL_WHY, "KXJEFF-27FEB01-AL10")],
                                     []))):
            p.start()
            self.addCleanup(p.stop)

    def test_an_election_series_with_its_row_is_not_asked(self):
        self._row_check_env("KXJEFF-27FEB01=2027-01-03")
        rc, last = self._run()
        self.assertEqual(rc, 0)
        self.assertFalse(any("ELECTION series" in a for a in last["action_lines"]),
                         last["action_lines"])
        self.assertIn("election series KXJEFF: every paying event has its voting-day row "
                      "(nothing to add)", last["info"])
        self.assertFalse(any("voting day" in subj for subj, _b in self.mails), self.mails)

    def test_an_election_series_without_its_row_is_still_asked(self):
        self._row_check_env("")
        rc, last = self._run()
        self.assertEqual(rc, 0)
        self.assertIn("  KXJEFF  1 of 1 event(s) with no row, e.g. KXJEFF-27FEB01-AL10",
                      last["action_lines"])
        self.assertTrue(any("1 election series need a voting day: KXJEFF" in subj
                            for subj, _b in self.mails), self.mails)

    def test_an_unreadable_overrides_file_is_left_as_it_is(self):
        with open(self.ov, "w", encoding="utf-8") as f:
            f.write('{"%s": "2026-12-01T07:00:00-05:00",' % self.OLD)   # a broken hand edit
        before = self._ov_bytes()
        with mock.patch.object(ieo, "enroll_new_series",
                               lambda client, dry, join_failed=None:
                               ([("KXBAR", "why bar", "KXBAR-26")], [])):
            rc, last = self._run()
        self.assertEqual(self._ov_bytes(), before)       # not written over
        self.assertEqual(rc, 1)
        self.assertEqual(self.called, [])                           # no cutoff step ran
        self.assertIn("ENROLLED KXBAR (why bar) e.g. KXBAR-26", self.logs)   # the enroll pass did
        self.assertEqual([s for s, _e in last["failed"]], ["reading the overrides file"])
        self.assertTrue(last["action_lines"][0].startswith("!! THE OVERRIDES FILE WILL NOT READ"))
        self.assertEqual(len(self.mails), 1)
        self.assertIn("THE OVERRIDES FILE WILL NOT READ", self.mails[0][1])

    def test_the_run_summary_keeps_8_runs_and_a_broken_one_is_replaced(self):
        with open(self.summary, "w", encoding="utf-8") as f:
            json.dump([{"ts": str(i)} for i in range(9)], f)
        self.assertEqual(self._run()[0], 0)
        with open(self.summary, encoding="utf-8") as f:
            runs = json.load(f)
        self.assertEqual([r["ts"] for r in runs[:7]], [str(i) for i in range(2, 9)])
        self.assertEqual(len(runs), 8)
        with open(self.summary, "w", encoding="utf-8") as f:
            f.write('[{"ts": "0"},')                                  # cut short
        rc, last = self._run()
        self.assertEqual(rc, 0)                     # the record heals; the run did its steps
        with open(self.summary, encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)), 1)                   # this run's alone
        self.assertTrue(any(m.startswith("! run summary") and "will not read" in m
                            for m in self.logs), self.logs)

    def test_set_never_writes_over_an_unreadable_file(self):
        with open(self.ov, "w", encoding="utf-8") as f:
            f.write('{"%s": ' % self.OLD)
        before = self._ov_bytes()
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            self.assertEqual(ieo.main(["--set", self.EV, self.ISO]), 1)
        self.assertEqual(self._ov_bytes(), before)
        self.assertIn("will not read", out.getvalue())
        with open(self.ov, "w", encoding="utf-8") as f:
            json.dump({self.OLD: "2026-12-01T07:00:00-05:00"}, f)
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(ieo.main(["--set", self.EV, self.ISO]), 0)
        self.assertEqual(self._overrides(),
                         {self.OLD: "2026-12-01T07:00:00-05:00", self.EV: self.ISO})


class NightCompanyMembers(unittest.TestCase):
    """The release pass covers the night family's company members (Jack
    2026-12-09: "Yes, build it", after "why am i quoting broadcom eps"):
    KXAVGOEPS, KXADBEEPS and KXORCLREV joined the night family on 12/06 and
    were outside COMPANY_DISCLOSURE_SERIES, so no release was ever dated."""

    def setUp(self):
        for p in (mock.patch.object(ieo.imm, "company_kpi_tagged", lambda: frozenset()),
                  mock.patch.dict(ieo.EVENT_START_OVERRIDES)):
            p.start()
            self.addCleanup(p.stop)
        ieo.EVENT_START_OVERRIDES.pop("KXAVGOEPS-26Q4", None)

    def test_company_ticker(self):
        self.assertEqual(ieo.company_ticker("KXAVGOEPS"), "AVGO")
        self.assertEqual(ieo.company_ticker("KXADBEEPS"), "ADBE")
        self.assertEqual(ieo.company_ticker("KXORCLREV"), "ORCL")
        self.assertEqual(ieo.company_ticker("KXGOOG"), "GOOGL")      # the map wins
        self.assertIsNone(ieo.company_ticker("KXGPT"))
        self.assertIsNone(ieo.company_ticker("KXBASEDAPPREV"))

    def test_the_members_come_from_the_launcher(self):
        env = {"IMM_ASTEST_MLB_SERIES": "KXMLBNEXTTEAM,KXAVGOEPS, KXGPT,KXORCLREV,KXDKS"}
        with mock.patch("imm_launcher_env.launcher_env", lambda: env):
            self.assertEqual(ieo.night_company_series(), {"KXAVGOEPS", "KXORCLREV", "KXDKS"})
        with mock.patch("imm_launcher_env.launcher_env", lambda: {}):
            self.assertEqual(ieo.night_company_series(), set())

        def gone():
            raise OSError("launcher gone")
        logs = []
        with mock.patch("imm_launcher_env.launcher_env", gone), \
                mock.patch.object(ieo, "log", logs.append):
            self.assertEqual(ieo.night_company_series(), set())
        self.assertTrue(any("unreadable" in m for m in logs), logs)

    def test_the_sweep_covers_a_night_member(self):
        class _C:
            def get(self, path, params=None):
                assert path == "/incentive_programs", path
                return {"incentive_programs": [
                    {"market_ticker": "KXAVGOEPS-26Q4-335"},
                    {"market_ticker": "KXAVGOEPS-26Q4-355"},
                    {"market_ticker": "KXGPT-26DEC31-X"}]}

            def get_market(self, t):
                return {"market": {"occurrence_datetime": None}}
        now = datetime(2026, 12, 9, 13, 0, tzinfo=ieo.timezone.utc)
        with mock.patch.object(ieo, "night_company_series", lambda: set()):
            self.assertEqual(ieo.discover_company_disclosure(_C(), now), [])
        with mock.patch.object(ieo, "night_company_series", lambda: {"KXAVGOEPS"}):
            self.assertEqual(ieo.discover_company_disclosure(_C(), now),
                             [("KXAVGOEPS-26Q4", None)])
        # Kalshi's shape: the occurrence is the March close, the expected
        # expiration the report -- surfaced on the expectation; both far: not yet
        for occ, exp, want in (("2027-03-01T15:00:00Z", "2026-12-09T21:15:00Z", True),
                               ("2027-03-01T15:00:00Z", "2027-02-26T21:15:00Z", False),
                               ("2026-12-10T21:00:00Z", None, True)):
            class _D(_C):
                def get_market(self, t, occ=occ, exp=exp):
                    return {"market": {"occurrence_datetime": occ,
                                       "expected_expiration_time": exp}}
            with mock.patch.object(ieo, "night_company_series", lambda: {"KXAVGOEPS"}):
                got = ieo.discover_company_disclosure(_D(), now)
            self.assertEqual(got, [("KXAVGOEPS-26Q4", occ)] if want else [], (occ, exp))
        ieo.EVENT_START_OVERRIDES["KXAVGOEPS-26Q4"] = now             # dated: not again
        with mock.patch.object(ieo, "night_company_series", lambda: {"KXAVGOEPS"}):
            self.assertEqual(ieo.discover_company_disclosure(_C(), now), [])


class NightMemberReleaseWritten(unittest.TestCase):
    """The run writes a night member's release from Nasdaq by its ticker,
    read off the series name (no COMPANY_TICKERS entry)."""

    EV = "KXEARNINGSMENTIONFOO-26DEC10"
    ISO = "2026-12-10T16:00:00-05:00"
    setUp = TestMainSurvivesOneFailedStep.setUp
    _run = TestMainSurvivesOneFailedStep._run
    _overrides = TestMainSurvivesOneFailedStep._overrides

    def test_a_night_members_release_is_written(self):
        asked = []
        rel = (ieo.ET.localize(datetime(2026, 12, 9, 16, 0)), "after close (4pm ET, Nasdaq)")

        def nasdaq(tkr, now, days):
            asked.append(tkr)
            return rel
        with mock.patch.object(ieo, "discover_company_disclosure",
                               lambda client, now: [("KXAVGOEPS-26Q4", None)]), \
                mock.patch.object(ieo, "discover_events", lambda client: []), \
                mock.patch.object(ieo, "source_urls", lambda client, ev: []), \
                mock.patch.object(ieo, "nasdaq_release_datetime", nasdaq):
            rc, last = self._run()
        self.assertEqual(rc, 0)
        self.assertIn("AVGO", asked)
        self.assertEqual(self._overrides(), {"KXAVGOEPS-26Q4": "2026-12-09T16:00:00-05:00"})
        self.assertTrue(any(m.startswith("RELEASE resolved KXAVGOEPS-26Q4") for m in self.logs))


class TestElectionRowCheck(unittest.TestCase):
    """THE ROW CHECK (Jack 2026-12-12): an enrolled election series is asked
    for only its events with no voting-day row the bot quotes to."""

    def setUp(self):
        rows = ieo.imm._parse_election_dates("KXJEFF-27FEB01=2027-01-03")
        for p in (mock.patch.object(ieo.imm, "load_election_dates_extra", lambda: 0),
                  mock.patch.object(ieo.imm, "ELECTION_DATES_EXTRA", list(rows)),
                  mock.patch.object(ieo.imm, "ELECTION_TERM_ENDS", [])):
            p.start()
            self.addCleanup(p.stop)

    def test_a_series_whose_event_has_its_row_is_not_asked(self):
        self.assertEqual(ieo.election_asks([("KXJEFF", "KXJEFF-27FEB01-AL10")], paying={},
                                           check=True), ([], ["KXJEFF"]))

    def test_every_paying_event_is_checked_and_the_undated_one_named(self):
        paying = {"KXJEFF": ["KXJEFF-27FEB01-AL10", "KXJEFF-27FEB01-AL3", "KXJEFF-27MAR01-AL3"]}
        self.assertEqual(ieo.election_asks([("KXJEFF", "KXJEFF-27FEB01-AL10")], paying=paying,
                                           check=True),
                         ([("KXJEFF", "KXJEFF-27MAR01-AL3", 1, 2)], []))

    def test_the_kill_switch_asks_every_series(self):
        self.assertEqual(ieo.election_asks([("KXJEFF", "KXJEFF-27FEB01-AL10")], paying={},
                                           check=False),
                         ([("KXJEFF", "KXJEFF-27FEB01-AL10", 1, 1)], []))

    def test_events_are_read_off_the_market_tickers(self):
        self.assertEqual(ieo.election_events_without_row(
            ["KXJEFF-27FEB01-AL1", "KXJEFF-27FEB01-AL2", "KXOTHER-28-X", ""]), ["KXOTHER-28"])


class TestTheFamilyTest(unittest.TestCase):
    """THE FAMILY TEST, one for both checks (Jack 2026-12-15: "Yes, build it",
    after "KXSAGNOM should quote as an award. why is it my call ?"): the
    enroller's chain is review_family, behind family_for, which the wave check
    (wave_detect.family_join) asks too. These branches read nothing."""
    SAG = {"ticker": "KXSAGNOM", "title": "who will be nominated for a Sag award",
           "category": "Entertainment", "tags": ["Awards"],
           "settlement_sources": [{"name": "The Actor Awards", "url": "https://www.actorawards.org/"}]}

    class _NoReads:
        def get(self, path, params=None):
            raise AssertionError(f"no read expected: {path}")

    def test_an_award_tagged_nominee_series_joins_the_awards_family(self):
        c = self._NoReads()
        self.assertEqual(ieo.review_family(c, "KXSAGNOM", "KXSAGNOM-ACTO27-SUL", self.SAG),
                         ("awards", ieo.AWARDS_ENROLL_WHY, None))
        self.assertEqual(ieo.family_for(c, "KXSAGNOM", "KXSAGNOM-ACTO27-SUL", self.SAG),
                         ("awards", ieo.AWARDS_ENROLL_WHY))

    def test_an_award_count_ladder_says_why_not(self):
        se = {"category": "Entertainment", "tags": ["Oscars"], "title": "Award wins for the film"}
        self.assertEqual(ieo.family_for(self._NoReads(), "KXZZAWARDCOUNT", "KXZZAWARDCOUNT-27-X", se),
                         ("", "awards: a count / threshold ladder, not a nominee binary"))

    def test_the_awards_switch_turns_the_family_off(self):
        with mock.patch.object(ieo.imm, "AWARDS_AUTO", False):
            self.assertEqual(ieo.family_for(self._NoReads(), "KXSAGNOM", "KXSAGNOM-ACTO27-SUL",
                                            self.SAG), ("", "unclassified"))

    def test_elections_join_the_election_family(self):
        self.assertEqual(ieo.family_for(self._NoReads(), "KXZZMAYOR", "KXZZMAYOR-28-X",
                                        {"category": "Elections", "title": "Mayor race"}),
                         ("election", ieo.ELECTION_ENROLL_WHY))

    def test_an_endorsement_is_never_enrolled(self):
        se = {"category": "Politics", "title": "Who will Trump endorse"}
        self.assertEqual(ieo.review_family(self._NoReads(), "KXZZPICK", "KXZZPICK-28-X", se),
                         ("skip", "an endorsement market (2026-11-26)", None))
        self.assertEqual(ieo.family_for(self._NoReads(), "KXZZPICK", "KXZZPICK-28-X", se),
                         ("", "an endorsement market (2026-11-26)"))

    def test_a_name_family_counts_and_no_family_says_why(self):
        self.assertEqual(ieo.family_for(self._NoReads(), "KXZZMENTION", "KXZZMENTION-26DEC20-X", {}),
                         ("extra-allow", "mention family (tailed variant)"))
        self.assertEqual(ieo.family_for(self._NoReads(), "KXZZLAB", "KXZZLAB-27-X",
                                        {"category": "Science and Technology", "title": "Which lab"}),
                         ("", "unclassified"))


if __name__ == "__main__":
    unittest.main()
