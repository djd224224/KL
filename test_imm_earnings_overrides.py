#!/usr/bin/env python3
"""Unit tests for imm_earnings_overrides.wh_schedule_start -- the Factbase
White-House calendar match that gives KXTRUMPMENTION events a start time.

Run: python -m unittest test_imm_earnings_overrides

Fixtures are real calendar entries, trimmed to the fields the matcher reads.
The direction of every error matters: no match only leaves the event on the
ticker-day live gate (and in the UNRESOLVED email); a WRONG match moves the
quoting cutoff and the live-gate arm to the wrong time.
"""

import os
import sys
import unittest
from datetime import date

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


if __name__ == "__main__":
    unittest.main()
