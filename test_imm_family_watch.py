"""Tests for the family watch (imm_family_watch.py) and the hot-reloaded rows
(imm_rows.py + incentive_mm's ELECTION_DATES_EXTRA / AWARDS_DATES_EXTRA).
Jack 2026-10-07: "yes build all 5. $5/day is the right threshold"."""

import io
import json
import os
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-11-29)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import imm_family_watch as fw
import imm_rows
import incentive_mm as imm
imm_test_sandbox.install(imm)

US = {"category": "Elections", "tags": ["Other US Elections"]}

_token_patch = None
_title_patch = None
_listed_patch = None
# the real reader, for its own tests (setUpModule stubs it out for the rest)
_REAL_KALSHI_LISTED = imm_rows.kalshi_listed


def _no_kalshi_title(glob):
    raise RuntimeError("no Kalshi title reads under test")


def _no_kalshi_listed(glob):
    raise RuntimeError("no Kalshi listing reads under test")

# THE BOT'S LIVE STATE IS NOT A FIXTURE (2026-11-28). Importing incentive_mm
# loads the trading box's hot-reloaded files from its status dir
# (run-logs/incentive-mm), and the watch's own reload calls re-read them in
# the middle of a test: the date rows (election_dates_extra.json, its
# term-end rows included, and awards_dates_extra.json),
# event_start_overrides.json, the high-temperature fair's members, the
# weather writers' files. Five tests passed only while those files said what
# they said when the tests were written, and failed once the box moved on:
# three research tests met re-check targets for the box's term-end rows once
# those were 5+ days unchecked (recheck:KXBCNDPLEAD-28JAN01:2026-10-28 and 27
# more), the marathon test met KXMARATHON-NYC26's start, hand-set on
# 10/30, and the email test met KXHIGHTSDF in the IMM's own high-temperature
# family (hight_fair.json), so not the high bot's. So for this module
# every path under the live status dir points into a temp dir, and what was
# loaded from those files is forgotten (both put back after the module);
# TestNoLiveStateUnderTest holds it. A module run before this one in the same
# process may have left imm.STATUS_DIR on its own temp dir (test_imm_upcoming
# and test_incentive_mm do, and never put it back): the paths under THAT dir
# move too, so no test here reads what another module's tests wrote.
_LIVE_STATUS_DIR = imm.STATUS_DIR
# the hot-reloaded files' memory: a container is emptied in place, a state
# dict's values reset by type (an mtime to 0.0, so the next load reads the
# temp dir's file, or none)
_LIVE_MEMORY = (imm.ELECTION_DATES_EXTRA, imm.ELECTION_TERM_ENDS, imm.AWARDS_DATES_EXTRA,
                imm._rows_extra_state, imm.ELECTION_EXTRA_SERIES, imm.POLITICS_NEWS_OUT)
_LIVE_STATES = (imm._election_extra_state, imm._file_override_state, imm._hight_state,
                imm._lowt_state, imm._rain_wknd_state, imm._snow_days_state,
                imm._politics_news_state)
_sandbox: dict = {"tmp": None, "attrs": [], "memory": [], "states": [], "overrides": {}}


def _sandbox_modules():
    return (imm, fw, imm_rows, fw.ieo, fw.ifa, fw.imm_upcoming, fw.dash, fw.imm_quote_gaps)


def _under(v, root) -> bool:
    """A path at or under `root`."""
    if not isinstance(v, str) or not v or not os.path.isabs(v) or not root:
        return False
    r = os.path.normcase(os.path.abspath(root))
    p = os.path.normcase(os.path.abspath(v))
    return p == r or p.startswith(r + os.sep)


def _live_path(v) -> bool:
    """A path at or under the trading box's status dir."""
    return _under(v, _LIVE_STATUS_DIR)


def _reset(v):
    return (0.0 if isinstance(v, (int, float)) else type(v)()
            if isinstance(v, (dict, set, frozenset, list, tuple)) else v)


def _start_sandbox():
    tmp = tempfile.mkdtemp(prefix="fw_status_")
    _sandbox["tmp"] = tmp
    roots = (_LIVE_STATUS_DIR, imm.STATUS_DIR)    # the box's; an earlier module's
    for mod in _sandbox_modules():
        for name, v in list(vars(mod).items()):
            root = next((r for r in roots if _under(v, r)), None)
            if root:
                rel = os.path.relpath(os.path.abspath(v), root)
                _sandbox["attrs"].append((mod, name, v))
                setattr(mod, name, os.path.normpath(os.path.join(tmp, rel)))
    _sandbox["overrides"] = dict(imm.EVENT_START_OVERRIDES)
    for ev in imm._file_override_state["keys"]:      # the overrides file's entries
        imm.EVENT_START_OVERRIDES.pop(ev, None)
    for m in _LIVE_MEMORY:
        _sandbox["memory"].append((m, type(m)(m)))
        m.clear()
    for st in _LIVE_STATES:
        _sandbox["states"].append((st, dict(st)))
        st.update({k: _reset(v) for k, v in st.items()})


def _stop_sandbox():
    for mod, name, v in reversed(_sandbox["attrs"]):
        setattr(mod, name, v)
    for m, saved in _sandbox["memory"]:
        m.clear()
        m.extend(saved) if isinstance(m, list) else m.update(saved)
    for st, saved in _sandbox["states"]:
        st.clear()
        st.update(saved)
    imm.EVENT_START_OVERRIDES.clear()
    imm.EVENT_START_OVERRIDES.update(_sandbox["overrides"])
    shutil.rmtree(_sandbox["tmp"] or "", ignore_errors=True)
    _sandbox.update(tmp=None, attrs=[], memory=[], states=[], overrides={})


def setUpModule():
    # no test may read the real research token (~/.claude/imm-research-token.txt)
    global _token_patch
    from unittest import mock
    _token_patch = mock.patch.object(
        fw, "RESEARCH_TOKEN_FILE", os.path.join(tempfile.mkdtemp(prefix="notok_"), "none.txt"))
    _token_patch.start()
    # ONE PERSON DECIDES (2026-12-02): a not-a-vote row reads its Kalshi title;
    # a test that wants one patches its own
    global _title_patch
    _title_patch = mock.patch.object(imm_rows, "kalshi_title", _no_kalshi_title)
    _title_patch.start()
    # LISTED AFTER THE VOTE (2026-12-15): an election add reads its listing;
    # unread, the check lets the row through (a test that wants one patches it)
    global _listed_patch
    _listed_patch = mock.patch.object(imm_rows, "kalshi_listed", _no_kalshi_listed)
    _listed_patch.start()
    _start_sandbox()


def tearDownModule():
    _stop_sandbox()
    _token_patch.stop()
    _title_patch.stop()
    _listed_patch.stop()


class TestPoliticsNewsOutIsOnPurpose(unittest.TestCase):
    """POLITICS: NEWS-DRIVEN OUT (Jack 2026-11-28): a Politics member out as
    news-driven is kept out on purpose -- DON'T QUOTE, never a fix."""

    def test_an_out_series_is_dont_quote(self):
        # the out-for-good kind (no "until"): IMM_POLITICS_NEWS_PAUSE_H=0, the
        # mode before 2026-11-30; a pause reads as paused (test below)
        p = mock.patch.object(imm, "POLITICS_NEWS_PAUSE_H", 0.0)
        p.start()
        self.addCleanup(p.stop)
        path = imm.politics_news_paths()[0]
        self.assertTrue(path.startswith(_sandbox["tmp"]))
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"series": {"KXMEDICAREAGELAW": {
                "at": "2026-11-28T14:13:00+00:00", "source": "tape",
                "why": "KXMEDICAREAGELAW-26NOV: 20c -> 7c on 4,771 contracts"}}}, f)
        self.addCleanup(os.remove, path)
        self.addCleanup(imm.POLITICS_NEWS_OUT.clear)
        imm._politics_news_state["mtimes"] = (None, None)
        why, other = fw.owner_of("KXMEDICAREAGELAW")
        self.assertIn("out of the Politics family as news-driven (KXMEDICAREAGELAW-26NOV: "
                      "20c -> 7c", why)
        self.assertFalse(other)
        call, _ = fw.quote_call("new:KXMEDICAREAGELAW", {"category": "Politics",
                                                          "est_total": 500.0}, {})
        self.assertEqual(call, "DON'T QUOTE")
        self.assertEqual(fw.owner_of("KXFBUSTER"), ("", False))

    def test_a_paused_headcount_vote_reads_as_paused(self):
        # an election headcount vote paused on a news move (2026-11-30, Jack:
        # "build 3 hour pause") says until when; a run-out pause says nothing
        path = imm.politics_news_paths()[0]
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        self.addCleanup(imm.POLITICS_NEWS_OUT.clear)
        for until, paused in (("2099-01-01T00:00:00+00:00", True),
                              ("2000-01-01T00:00:00+00:00", False)):
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"series": {"KXJEFFRIESVOTES": {
                    "at": "2026-11-30T14:00:00+00:00", "source": "tape (pause)",
                    "until": until, "qualify_ts": 1.0,
                    "why": "KXJEFFRIESVOTES-27FEB01-AL240: 89c -> 96c"}}}, f)
            imm._politics_news_state["mtimes"] = (None, None)
            why, other = fw.owner_of("KXJEFFRIESVOTES")
            if paused:
                self.assertIn(f"paused as news-driven until {until} "
                              "(KXJEFFRIESVOTES-27FEB01-AL240: 89c -> 96c)", why)
                self.assertFalse(other)
            else:
                self.assertNotIn("news-driven", why)


class TestNoLiveStateUnderTest(unittest.TestCase):
    """The sandbox above: nothing the watch reads comes from the box's run-logs."""

    def test_no_path_points_at_the_live_status_dir(self):
        self.assertTrue(_sandbox["tmp"])
        self.assertEqual(os.path.normcase(imm.STATUS_DIR), os.path.normcase(_sandbox["tmp"]))
        live = [f"{mod.__name__}.{name}" for mod in _sandbox_modules()
                for name, v in vars(mod).items() if _live_path(v)]
        self.assertEqual(live, [])
        self.assertFalse(_live_path(fw.STATE_FILE))
        self.assertFalse(_live_path(imm.election_dates_extra_path()))
        self.assertFalse(_live_path(imm.EVENT_OVERRIDES_FILE))
        self.assertFalse(_live_path(imm.HIGHT_FAIR_FILE))

    def test_the_reloads_read_nothing_live(self):
        for load in (imm.load_election_dates_extra, imm.load_awards_dates_extra,
                     imm.load_file_event_overrides, imm.load_election_extra_series,
                     imm.load_hight_fair, imm.load_rain_wknd, imm.load_snow_days):
            load()
        self.assertEqual((imm.ELECTION_DATES_EXTRA, imm.ELECTION_TERM_ENDS,
                          imm.AWARDS_DATES_EXTRA), ([], [], []))
        self.assertEqual(imm.ELECTION_EXTRA_SERIES, set())
        self.assertEqual(imm._file_override_state["keys"], set())
        self.assertEqual(imm._hight_state["series"], set())
        self.assertEqual(imm._rain_wknd_state["day_series"], {})
        self.assertEqual(imm._snow_days_state["auto"], frozenset())


def mk(rules, event="KXSTATELEG-TXSENA26", exp="2026-11-03T15:00:00Z", title=""):
    return {"rules_primary": rules, "event_ticker": event,
            "expected_expiration_time": exp, "title": title}


class TestUsGeneralRule(unittest.TestCase):

    def test_state_chamber_and_house_seats_pass(self):
        ok, _ = fw.us_general_vote_ok(US, mk(
            "If the Republican party wins the Texas Senate in 2026, then the market "
            "resolves to Yes. Winning is defined as holding more seats than any other "
            "party two weeks after the Senate is sat for the session following the election."))
        self.assertTrue(ok)
        ok, _ = fw.us_general_vote_ok(
            {"category": "Elections", "tags": ["House", "US Elections"]},
            mk("If Democrats win 9 seats in the 2026 U.S. House of Representatives "
               "elections in New Jersey, then the market resolves to Yes.",
               event="KXHOUSEWINSTATE-NJD", exp="2027-01-04T15:00:00Z"))
        self.assertTrue(ok)

    def test_markets_expiring_through_2027_are_trusted(self):
        # Jack 2026-10-23: "Also trust markets expiring through 2027 going forward"
        ok, why = fw.us_general_vote_ok(
            {"category": "Elections", "tags": ["Senate", "US Elections"]},
            mk("If the margin of victory for Roger Marshall in the 2026 U.S. Senate election "
               "in Kansas is within 4% to 6%, then the market resolves to Yes.",
               event="KXGENERALMOV-SENATEKS-26", exp="2027-11-03T14:00:00Z"))
        self.assertTrue(ok, why)
        ok, why = fw.us_general_vote_ok(
            {"category": "Elections", "tags": ["Senate", "US Elections"]},
            mk("If the Republicans win the Senate in 2026 ...", exp="2028-01-15T15:00:00Z"))
        self.assertFalse(ok)
        self.assertIn("expiry", why)

    def test_the_ticker_year_counts_when_the_terms_omit_it(self):
        ok, _ = fw.us_general_vote_ok(
            {"category": "Elections", "tags": ["Local", "US Elections"]},
            mk("If Ron Nirenberg wins the Bexar County Judge election, then the market "
               "resolves to Yes.", event="KXBEXARCOUNTYJUDGE-26"))
        self.assertTrue(ok)
        ok, why = fw.us_general_vote_ok(
            {"category": "Elections", "tags": ["US Elections"]},
            mk("If X wins the Chicago mayoral election, then the market resolves to Yes.",
               event="KXCHICAGOMAYOR-27", exp="2027-02-23T15:00:00Z"))
        self.assertFalse(ok)

    def test_non_votes_foreign_and_wrong_windows_fail(self):
        cases = [
            # a rally under a US Elections tag (KXOBAMARALLY)
            ({"category": "Elections", "tags": ["Senate", "US Elections"]},
             mk("If Josh Turek attends an in-person rally with Barack Obama after "
                "Issuance and before Nov 3, 2026, then the market resolves to Yes.",
                event="KXOBAMARALLY-26NOV03", exp="2026-11-10T15:00:00Z"), "rally"),
            ({"category": "Elections", "tags": ["International elections", "Brazil"]},
             mk("If Lula wins the 2026 Brazilian presidential runoff ..."), "US"),
            (US, mk("If Smith wins the 2026 Republican primary for ..."), "primary"),
            (US, mk("If Jones wins the 2026 special election for ..."), "special"),
            (US, mk("If Lee wins the 2026 Georgia Senate runoff ..."), "runoff"),
            ({"category": "Politics", "tags": ["US Elections"]},
             mk("If the Republicans win the Senate in 2026 ..."), "category"),
            (US, mk("If the Republicans win the Senate in 2026 ...",
                    exp="2026-10-20T15:00:00Z"), "expiry"),
            (US, mk("Will a court invalidate the 2026 result ..."), "court"),
            (US, mk("Who will lead the 2026 polling average ..."), "vote language"),
        ]
        for series, market, label in cases:
            ok, why = fw.us_general_vote_ok(series, market)
            self.assertFalse(ok, label)


class TestListedAfterTheVote(unittest.TestCase):
    """LISTED AFTER THE VOTE (Jack 2026-12-15: "yes fix it", of "add a check
    that rejects any row dated before its market was listed"). Research dated
    KXISRAELPOSTELECTIONPM-26OCT27 (listed 12/14 18:56Z, about the first
    Knesset election AFTER 10/27/2026) to 12/10, and its 10 markets sat dark."""

    EV = "KXISRAELPOSTELECTIONPM-26OCT27"
    LISTED = datetime(2026, 12, 14, 18, 56, 42, tzinfo=timezone.utc)
    SRC = ["https://example.org/a", "https://example.org/b"]

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rows_")
        self._saved = imm.STATUS_DIR
        imm.STATUS_DIR = self.tmp
        self.addCleanup(lambda: (setattr(imm, "STATUS_DIR", self._saved),
                                 shutil.rmtree(self.tmp, ignore_errors=True)))
        imm.ELECTION_DATES_EXTRA[:] = []
        imm.AWARDS_DATES_EXTRA[:] = []
        self.addCleanup(lambda: (imm.ELECTION_DATES_EXTRA.__setitem__(slice(None), []),
                                 imm.AWARDS_DATES_EXTRA.__setitem__(slice(None), [])))

    def _listed(self, when):
        p = mock.patch.object(imm_rows, "kalshi_listed", lambda g: when)
        p.start()
        self.addCleanup(p.stop)

    def test_the_israel_row_is_refused_and_nothing_is_written(self):
        self._listed(self.LISTED)
        ok, msg = imm_rows.add_row("election", self.EV, "2026-12-10", self.SRC,
                                   zone="Asia/Jerusalem", by="family-watch-research")
        self.assertFalse(ok)
        self.assertIn("LISTED AFTER THE VOTE", msg)
        self.assertIn("listed 2026-12-14", msg)
        self.assertEqual(imm_rows.load_rows("election"), [])
        # ...the CLI says REFUSED with exit 1
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            rc = imm_rows.main(["election", "add", self.EV, "2026-12-10", "--zone",
                                "Asia/Jerusalem", "--source", "a", "--source", "b"])
        self.assertEqual(rc, 1)
        self.assertTrue(out.getvalue().startswith("REFUSED: "), out.getvalue())

    def test_the_listing_day_itself_and_later_days_pass(self):
        self._listed(self.LISTED)
        ok, msg = imm_rows.add_row("election", self.EV, "2026-12-14", self.SRC,
                                   zone="Asia/Jerusalem")
        self.assertTrue(ok, msg)
        # the fix: a term-end row for the next Knesset election
        ok, msg = imm_rows.add_row("election", self.EV, "2030-10-29", self.SRC,
                                   zone="Asia/Jerusalem", term_end=True, replace=True)
        self.assertTrue(ok, msg)
        self.assertEqual(imm_rows.load_rows("election")[0]["date"], "2030-10-29")

    def test_the_day_is_read_in_the_rows_zone(self):
        # 03:00Z 12/15 is 12/14 in New York, 12/15 in Jerusalem
        self._listed(datetime(2026, 12, 15, 3, 0, tzinfo=timezone.utc))
        self.assertIn("LISTED AFTER THE VOTE", imm_rows.listed_why(
            "election", self.EV, "2026-12-14", "Asia/Jerusalem"))
        self.assertEqual(imm_rows.listed_why("election", self.EV, "2026-12-14", ""), "")

    def test_unread_unfound_award_and_switched_off_let_it_through(self):
        # unread (the module's stub raises): fail open
        self.assertEqual(imm_rows.listed_why("election", self.EV, "2026-12-10"), "")
        # no market found
        self._listed(None)
        self.assertEqual(imm_rows.listed_why("election", self.EV, "2026-12-10"), "")
        # award rows are never read (a reveal sequence starts before its market)
        calls = []
        with mock.patch.object(imm_rows, "kalshi_listed",
                               lambda g: calls.append(g) or self.LISTED):
            self.assertEqual(imm_rows.listed_why("award", "KXEMMYX-27", "2026-12-01"), "")
            with mock.patch.object(imm_rows, "LISTED_CHECK", False):
                self.assertEqual(imm_rows.listed_why("election", self.EV, "2026-12-10"), "")
            self.assertEqual(calls, [])
            self.assertIn("LISTED AFTER THE VOTE",
                          imm_rows.listed_why("election", self.EV, "2026-12-10"))

    def test_the_listing_is_the_earliest_market_of_what_the_glob_names(self):
        seen = []

        class Client:
            def get_markets(self, **kw):
                seen.append(kw)
                if kw.get("series_ticker"):
                    return {"markets": [
                        {"event_ticker": "KXSENX-28NOV07", "created_time": "2026-05-01T00:00:00Z"},
                        {"event_ticker": "KXSENX-30NOV05", "created_time": "2026-01-01T00:00:00Z"},
                        {"event_ticker": "KXSENX-28NOV07", "open_time": "2026-04-01T12:00:00Z"}]}
                return {"markets": [
                    {"created_time": "2026-12-14T19:20:00Z"},
                    {"created_time": "2026-12-14T18:56:42.438463Z"}, {}]}
        with mock.patch.object(imm, "_fair_reader_client", lambda: Client()):
            self.assertEqual(_REAL_KALSHI_LISTED(self.EV), self.LISTED.replace(microsecond=438463))
            self.assertEqual(seen[-1].get("event_ticker"), self.EV)
            # a wildcard glob: its series' open markets of the events it matches
            self.assertEqual(_REAL_KALSHI_LISTED("KXSENX-28NOV07*"),
                             datetime(2026, 4, 1, 12, 0, tzinfo=timezone.utc))
            self.assertEqual((seen[-1].get("series_ticker"), seen[-1].get("status")),
                             ("KXSENX", "open"))

    def test_lookup_shows_research_the_listing(self):
        class Client:
            def get_event(self, ev):
                return {"event": {"title": "Who will be Prime Minister after the next "
                                           "Israeli election?",
                                  "sub_title": "Next Knesset election", "category": "Elections"}}

            def get_markets(self, event_ticker=None):
                return {"markets": [{"ticker": f"{event_ticker}-GEIS", "status": "active",
                                     "created_time": "2026-12-14T18:56:42Z"}]}
        with mock.patch.object(imm, "_fair_reader_client", lambda: Client()), \
                mock.patch.object(imm, "_kalshi_vote_days", lambda e, m, tz: []):
            out = imm_rows.lookup(self.EV)
        self.assertIn("listed 2026-12-14 18:56Z: a vote held before that day is not this "
                      "market's", out)


class TestRows(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rows_")
        self._saved = imm.STATUS_DIR
        imm.STATUS_DIR = self.tmp
        self.addCleanup(lambda: (setattr(imm, "STATUS_DIR", self._saved),
                                 shutil.rmtree(self.tmp, ignore_errors=True)))
        imm.ELECTION_DATES_EXTRA[:] = []
        imm.AWARDS_DATES_EXTRA[:] = []
        self.addCleanup(lambda: (imm.ELECTION_DATES_EXTRA.__setitem__(slice(None), []),
                                 imm.AWARDS_DATES_EXTRA.__setitem__(slice(None), [])))

    def test_two_sources_and_well_formed_rows_only(self):
        self.assertIn("two different sources", imm_rows.validate(
            "election", "KXSTATELEG-LAHOUSE27", "2027-10-23", "", ["a", "a"]))
        self.assertIn("bad event glob", imm_rows.validate(
            "election", "kx bad", "2027-10-23", "", ["a", "b"]))
        self.assertIn("bad date", imm_rows.validate(
            "election", "KXSTATELEG-LAHOUSE27", "Oct 23", "", ["a", "b"]))
        self.assertTrue(imm_rows.validate(
            "election", "KXSTATELEG-LAHOUSE27", "2027-10-23", "Mars/Olympus", ["a", "b"]))
        self.assertIn("election rows only", imm_rows.validate(
            "award", "KXEMMYX-27", "2026-12-01", "America/Chicago", ["a", "b"]))
        # the code table already dates it: fix it there
        self.assertIn("code table already dates", imm_rows.validate(
            "election", "KXSTATELEG-TXSENA26", "2026-11-03", "", ["a", "b"]))
        self.assertEqual(imm_rows.validate(
            "election", "KXSTATELEG-LAHOUSE27", "2027-10-23", "America/Chicago",
            ["https://sos.la.gov/x", "https://ballotpedia.org/y"]), "")

    def test_add_reload_lookup_replace_remove(self):
        ok, msg = imm_rows.add_row("election", "KXSTATELEG-LAHOUSE27", "2027-10-23",
                                   ["src one", "src two"], zone="America/Chicago", by="test")
        self.assertTrue(ok, msg)
        self.assertGreater(imm.load_election_dates_extra(), 0)
        # 00:00 ET is earlier than 00:00 Central: the cutoff
        self.assertEqual(imm.election_cutoff_utc("KXSTATELEG-LAHOUSE27"),
                         datetime(2027, 10, 23, 4, 0, tzinfo=timezone.utc))
        self.assertEqual(imm.load_election_dates_extra(), 0)          # unchanged
        ok, msg = imm_rows.add_row("election", "KXSTATELEG-LAHOUSE27", "2027-10-24",
                                   ["src one", "src two"])
        self.assertFalse(ok)                                         # needs replace
        ok, _ = imm_rows.add_row("election", "KXSTATELEG-LAHOUSE27", "2027-10-23",
                                 ["src one", "src two"], zone="America/Chicago")
        self.assertTrue(ok)                                          # same row: no-op
        row = imm_rows.load_rows("election")[0]
        self.assertEqual((row["by"], row["sources"]), ("test", ["src one", "src two"]))
        ok, _ = imm_rows.remove_row("election", "KXSTATELEG-LAHOUSE27")
        self.assertTrue(ok)
        imm.load_election_dates_extra()
        self.assertIsNone(imm.election_cutoff_utc("KXSTATELEG-LAHOUSE27"))

    def test_legacy_unprefixed_series_take_hot_rows(self):
        # 2026-10-14: Kalshi's un-prefixed election series (CONTROLH, ECMOV)
        # were refused by a KX-only glob; a leading wildcard still is
        for g in ("KX*", "*", "C*", "controlh-2028"):
            self.assertIn("bad event glob", imm_rows.validate(
                "election", g, "2028-11-07", "", ["a", "b"]), g)
        ok, msg = imm_rows.add_row("election", "SENATEMOV-28NOV07*", "2028-11-07",
                                   ["2 U.S.C. 1", "2 U.S.C. 7"], by="test")
        self.assertTrue(ok, msg)
        self.assertGreater(imm.load_election_dates_extra(), 0)
        self.assertEqual(imm.election_cutoff_utc("SENATEMOV-28NOV07"),
                         datetime(2028, 11, 7, 5, 0, tzinfo=timezone.utc))

    def test_award_rows_reach_the_lookup_and_the_family_default(self):
        ok, msg = imm_rows.add_row("award", "KXOSCARPIC-28", "2028-01-20",
                                   ["academy schedule", "deadline"])
        self.assertTrue(ok, msg)
        imm.load_awards_dates_extra()
        self.assertEqual(imm.awards_event_start("KXOSCARPIC-28", None, True),
                         datetime(2028, 1, 20, 5, 0, tzinfo=timezone.utc))
        # a sibling category of the same edition defaults to it
        self.assertEqual(imm.awards_family_default("KXOSCARDIR-28"),
                         datetime(2028, 1, 20, 5, 0, tzinfo=timezone.utc))

    def test_award_rows_take_a_reveal_sequence_and_extend_a_code_row(self):
        # 2026-11-18 (REVEAL SEQUENCES): an award row may carry its reveals
        # in order; a code row is extended by LATER reveals only
        utc = lambda *a: datetime(*a, tzinfo=timezone.utc)
        self.assertEqual(imm_rows.validate(
            "award", "KXEMMYX-27", "2026-12-01+2027-01-10", "", ["a", "b"]), "")
        self.assertIn("earliest first", imm_rows.validate(
            "award", "KXEMMYX-27", "2027-01-10+2026-12-01", "", ["a", "b"]))
        self.assertIn("bad date", imm_rows.validate(
            "award", "KXEMMYX-27", "2026-12-01+Jan 10", "", ["a", "b"]))
        self.assertIn("bad date", imm_rows.validate(
            "election", "KXSTATELEG-LAHOUSE27", "2027-10-23+2027-11-02", "", ["a", "b"]))
        # the 69th Grammy winners' code row ends at the Feb 7 ceremony; the
        # nominations series' at Nov 16: only a later reveal may extend either
        self.assertIn("only add LATER reveals", imm_rows.validate(
            "award", "KXGRAMMY-BAMA69", "2027-01-15", "", ["a", "b"]))
        self.assertEqual(imm_rows.validate(
            "award", "KXGRAMMY-BAMA69", "2027-03-01", "", ["a", "b"]), "")
        self.assertIn("only add LATER reveals", imm_rows.validate(
            "award", "KXGRAMMYNOMAOTY-69", "2026-11-16", "", ["a", "b"]))
        ok, msg = imm_rows.add_row("award", "KXEMMYX-27", "2026-12-01+2027-01-10",
                                   ["src one", "src two"], by="test")
        self.assertTrue(ok, msg)
        self.assertGreater(imm.load_awards_dates_extra(), 0)
        self.assertEqual(imm.awards_reveals("KXEMMYX-27"),
                         [utc(2026, 12, 1, 5, 0), utc(2027, 1, 10, 5, 0)])

    def test_a_past_last_reveal_is_an_award_gap_until_a_later_reveal_lands(self):
        ev = "KXEMMYX-27"
        ok, msg = imm_rows.add_row("award", ev, "2026-01-05", ["src one", "src two"])
        self.assertTrue(ok, msg)
        imm.load_awards_dates_extra()
        gaps = {ev: {"series": "KXEMMYX",
                     "msg": f"{ev} is past its last reveal on file (2026-01-05) -- "
                            f"standing it down until a row dates its next narrowing"}}
        self.assertEqual(fw.gap_kind(gaps[ev]["msg"]), "award")
        self.assertIn(ev, fw.live_gaps(gaps))
        self.assertFalse(fw.target_fixed({"kind": "award", "event": ev}))
        ok, msg = imm_rows.add_row("award", ev, "2026-01-05+2099-01-10",
                                   ["src one", "src two"], replace=True)
        self.assertTrue(ok, msg)
        imm.load_awards_dates_extra()
        self.assertNotIn(ev, fw.live_gaps(gaps))
        self.assertTrue(fw.target_fixed({"kind": "award", "event": ev}))
        # the research run is asked for every reveal still to come
        p = fw.research_prompt([(f"gap:{ev}", {"kind": "award", "event": ev,
                                               "series": "KXEMMYX", "msg": "m"}, "")])
        self.assertIn("python imm_rows.py award add KXEMMYX-27 YYYY-MM-DD[+YYYY-MM-DD]", p)
        self.assertIn("NOT happened yet", p)

    def test_upcoming_programs_are_dated_before_they_start(self):
        # Jack 2026-11-18 ("also fix the root errors, so this doesnt happen
        # again"): KXSPAINABROAD-26NOV29-1's program was listed for 17:01Z
        # with no voting day on file, and research only saw the bot's gaps,
        # which come once a program is ACTIVE
        def prog(ev, series, market, start="2026-11-18T17:01:34Z", reward=1500000):
            return {"event_ticker": ev, "series_ticker": series, "market_ticker": market,
                    "start_date": start, "end_date": "2026-11-22T05:00:00Z",
                    "period_reward": reward}
        rows = [prog("KXSPAINABROAD-26NOV29-1", "KXSPAINABROAD", "KXSPAINABROAD-26NOV29-1-PP"),
                prog("KXSPAINABROAD-26NOV29-1", "KXSPAINABROAD", "KXSPAINABROAD-26NOV29-1-PSOE"),
                # dated by the code table: no target
                prog("KXSPAIN2ND-26NOV29", "KXSPAIN2ND", "KXSPAIN2ND-26NOV29-PP"),
                # the 69th winners: the code row's ceremony dates them
                prog("KXGRAMMY-BAMA69", "KXGRAMMY", "KXGRAMMY-BAMA69-LOS",
                     "2026-11-18T19:01:20Z", 850000),
                # a Grammy edition with no row at all: an award target
                prog("KXGRAMMY-BAMA70", "KXGRAMMY", "KXGRAMMY-BAMA70-X",
                     "2026-11-18T19:01:20Z", 850000),
                # no dated family
                prog("KXUSDJPYEVENT-25NOV261500", "KXUSDJPYEVENT",
                     "KXUSDJPYEVENT-25NOV261500-T15700", "2026-11-18T19:01:20Z", 600000)]
        members = {"KXSPAINABROAD", "KXSPAIN2ND"}
        with mock.patch.object(imm, "ELECTION_EXTRA_SERIES", members), \
                mock.patch.object(imm, "load_election_extra_series", lambda: 0):
            gaps = fw.upcoming_dating_gaps(rows)
            self.assertEqual(sorted(gaps), ["KXGRAMMY-BAMA70", "KXSPAINABROAD-26NOV29-1"])
            g = gaps["KXSPAINABROAD-26NOV29-1"]
            self.assertEqual((g["kind"], fw.gap_kind(g["msg"])), ("election", "election"))
            self.assertIn("program starts 2026-11-18 17:01Z", g["msg"])
            g = gaps["KXGRAMMY-BAMA70"]
            self.assertEqual((g["kind"], fw.gap_kind(g["msg"])), ("award", "award"))
            # research takes them under the bot's own gap keys
            with mock.patch.object(fw.ieo, "discover_broadcast_mention_events",
                                   lambda c, now: []):
                t = fw.research_targets(None, {}, datetime.now(timezone.utc), dry=True,
                                        upcoming=rows)
                self.assertEqual(sorted(t), ["gap:KXGRAMMY-BAMA70",
                                             "gap:KXSPAINABROAD-26NOV29-1"])
                self.assertTrue(t["gap:KXSPAINABROAD-26NOV29-1"]["upcoming"])
                self.assertEqual(t["gap:KXSPAINABROAD-26NOV29-1"]["event"],
                                 "KXSPAINABROAD-26NOV29-1")
                # the bot's own gap for the same event wins over the copy
                live = {"KXSPAINABROAD-26NOV29-1": {
                    "series": "KXSPAINABROAD",
                    "msg": "KXSPAINABROAD-26NOV29-1 has no verified election day in "
                           "ELECTION_DATES -- standing it down (fail closed)"}}
                t = fw.research_targets(None, live, datetime.now(timezone.utc), dry=True,
                                        upcoming=rows)
                self.assertNotIn("upcoming", t["gap:KXSPAINABROAD-26NOV29-1"])
            # once a verified row lands, it is no target
            ok, msg = imm_rows.add_row("election", "KXSPAINABROAD-26NOV29*", "2026-11-29",
                                       ["src one", "src two"], zone="Europe/Madrid")
            self.assertTrue(ok, msg)
            self.assertNotIn("KXSPAINABROAD-26NOV29-1", fw.upcoming_dating_gaps(rows))
        # priced by the upcoming pool, so research_due ranks them
        days = (datetime(2026, 11, 22, 5, tzinfo=timezone.utc)
                - datetime(2026, 11, 18, 17, 1, 34, tzinfo=timezone.utc)).total_seconds() / 86400
        pools = fw.upcoming_pools(rows)
        self.assertAlmostEqual(pools["KXSPAINABROAD-26NOV29-1"], 2 * 150 / days, places=6)
        self.assertEqual(fw.research_due({}, {"gap:A": {}}, 0.0, {"gap:A": 0.0}), [])
        self.assertEqual(fw.research_due({}, {"gap:A": {}}, 0.0,
                                         {"gap:A": pools["KXSPAINABROAD-26NOV29-1"]
                                          * fw.GAP_CAPTURE}), ["gap:A"])

    def test_a_bad_row_in_the_file_is_skipped(self):
        with open(imm.election_dates_extra_path(), "w", encoding="utf-8") as f:
            json.dump({"rows": [{"glob": "bad glob", "date": "2027-01-01"},
                                {"glob": "KXX-27", "date": "Jan 1"},
                                {"glob": "KXSTATELEG-LAHOUSE27", "date": "2027-10-23",
                                 "zone": "Not/AZone"},
                                {"glob": "KXSTATELEG-MSHOUSE27", "date": "2027-11-02"}]}, f)
        imm.load_election_dates_extra()
        self.assertEqual([r[0] for r in imm.ELECTION_DATES_EXTRA], ["KXSTATELEG-MSHOUSE27"])


class TestGapAlert(unittest.TestCase):
    PROGS = {
        "KXA-26-X": {"period_reward": 20000 * 10000, "start_date": "2026-10-01T00:00:00Z",
                     "end_date": "2026-10-11T00:00:00Z"},                  # $2,000/day
        "KXB-26-X": {"period_reward": 100 * 10000, "start_date": "2026-10-01T00:00:00Z",
                     "end_date": "2026-10-11T00:00:00Z"},                  # $10/day
    }

    def test_items_from_gaps_and_new_series_only(self):
        gaps = {"KXA-26": {"series": "KXA", "msg": "no verified election day"},
                "KXB-26": {"series": "KXB", "msg": "no row"}}
        items = fw.gap_items(self.PROGS, gaps, {"KXNEW": 900.0, "KXOLD": 5000.0}, {"KXOLD"})
        self.assertEqual(set(items), {"gap:KXA-26", "gap:KXB-26", "new:KXNEW"})
        self.assertAlmostEqual(items["gap:KXA-26"]["est"], 2000 * fw.GAP_CAPTURE, places=2)
        self.assertAlmostEqual(items["new:KXNEW"]["est"], 900 * fw.GAP_CAPTURE, places=2)

    def test_each_config_gap_names_its_own_fix(self):
        # Jack 2026-11-17: "Yes, fix both" -- KXART-PHI17NOV26's item said to
        # add an election / award row to an auction lot
        gaps = {
            "KXA-26": {"msg": "KXA-26 has no verified election day in ELECTION_DATES "
                              "-- standing it down (fail closed)"},
            "KXART-PHI17NOV26": {"msg": "auction-day cutoff needs the sale date in "
                                        "KXART-PHI17NOV26's rules or an "
                                        "event_start_overrides row -- standing it "
                                        "down (fail closed)"},
            "KXGGNOM-27": {"msg": "no hand-table row for KXGGNOM-27 -- on its family's "
                                  "earliest date for the show, 2026-12-08"},
            "KXOSCARNOM-27": {"msg": "pre-event stand-down needs the event start but "
                                     "KXOSCARNOM-27 has no usable date"},
            "KXNYCMARATHON-26": {"msg": "KXNYCMARATHON-26 has no race start on file "
                                        "(EVENT_START_OVERRIDES) -- standing it down"},
            "KXBIGSKY-26": {"msg": "Big Sky stop needs the month in KXBIGSKY-26 "
                                   "(<YYMON>) -- standing it down (fail closed)"},
            "KXB-26": {"series": "KXB"},
        }
        items = fw.gap_items(self.PROGS, gaps, {}, set())
        fix = {k[len("gap:"):]: it["fix"] for k, it in items.items()}
        self.assertEqual(fix["KXA-26"], "by hand: python imm_rows.py election add KXA-26 "
                                        "YYYY-MM-DD --source A --source B")
        self.assertTrue(fix["KXART-PHI17NOV26"].startswith(
            "by hand: python imm_earnings_overrides.py --set KXART-PHI17NOV26 "
            "\"YYYY-MM-DDT00:00:00-05:00\" (00:00 ET on the sale day"), fix["KXART-PHI17NOV26"])
        for ev in ("KXGGNOM-27", "KXOSCARNOM-27"):
            self.assertEqual(fix[ev], f"by hand: python imm_rows.py award add {ev} "
                                      "YYYY-MM-DD --source A --source B")
        self.assertIn("imm_earnings_overrides.py --set KXNYCMARATHON-26 ",
                      fix["KXNYCMARATHON-26"])
        self.assertEqual(fix["KXBIGSKY-26"], fw.GAP_FIX_OTHER)
        self.assertEqual(fix["KXB-26"], fw.GAP_FIX_OTHER)
        for f in fix.values():
            self.assertNotIn("election|award", f)
            f.encode("ascii")          # the task console is cp1252

    def test_a_new_weather_series_is_sent_whatever_its_estimate(self):
        # Jack 2026-10-31: "make sure new markets with 'RAIN', 'TEMP', etc are
        # always considered for auto-quoting as part of these families"
        items = fw.gap_items(self.PROGS, {}, {"KXRAINTURKEY": 10.0, "KXTEMPNYCH": 10.0,
                                              "KXNEWTHING": 10.0}, set())
        self.assertTrue(items["new:KXRAINTURKEY"]["always"])
        self.assertTrue(items["new:KXTEMPNYCH"]["always"])
        self.assertNotIn("always", items["new:KXNEWTHING"])
        t = 1_800_000_000.0
        _due, st = fw.due_alerts({}, items, t)
        due, st = fw.due_alerts(st, items, t + 31 * 60)
        self.assertEqual(sorted(k for k, _, _ in due), ["new:KXRAINTURKEY", "new:KXTEMPNYCH"])
        due, st = fw.due_alerts(st, items, t + 25 * 3600)
        self.assertEqual(due, [])                                     # once, as new: is

    def test_due_after_30_min_over_5_dollars_once_then_daily(self):
        items = {"gap:KXA-26": {"est": 44.0, "what": "a", "fix": "f"},
                 "gap:KXB-26": {"est": 0.22, "what": "b", "fix": "f"},
                 "new:KXNEW": {"est": 19.8, "what": "n", "fix": "f"}}
        t = 1_800_000_000.0
        due, st = fw.due_alerts({}, items, t)
        self.assertEqual(due, [])                                     # first sight
        due, st = fw.due_alerts(st, items, t + 29 * 60)
        self.assertEqual(due, [])                                     # < 30 min
        due, st = fw.due_alerts(st, items, t + 31 * 60)
        self.assertEqual(sorted(k for k, _, _ in due), ["gap:KXA-26", "new:KXNEW"])
        due, st = fw.due_alerts(st, items, t + 90 * 60)
        self.assertEqual(due, [])                                     # sent already
        due, st = fw.due_alerts(st, items, t + 25 * 3600)
        self.assertEqual([k for k, _, _ in due], ["gap:KXA-26"])      # daily; new: once
        # gone from the gaps file: the record outlives it for the grace period
        # (a bot restart empties the file for a refresh), so a return is not new
        due, st = fw.due_alerts(st, {"new:KXNEW": items["new:KXNEW"]}, t + 26 * 3600)
        self.assertEqual(set(st), {"gap:KXA-26", "gap:KXB-26", "new:KXNEW"})
        due, st = fw.due_alerts(st, items, t + 26.5 * 3600)
        self.assertEqual(due, [])                                     # back: not re-sent
        # gone past the grace: dropped (fixed, or gone)
        later = t + 26.5 * 3600 + (fw.STATE_GRACE_HOURS + 0.1) * 3600
        due, st = fw.due_alerts(st, {"new:KXNEW": items["new:KXNEW"]}, later)
        self.assertEqual(set(st), {"new:KXNEW"})

    def test_alert_body_names_value_age_and_fix(self):
        qs = {"ev:KXA-26": {"q": 0, "n": 3, "dec": fw.Counter({"payout_floor": 3}),
                            "cutoff": None}}
        subject, body = fw.alert_body([("gap:KXA-26", {"est": 44.0, "what": "KXA-26: no row",
                                                       "fix": "add a row"}, 95.0)], qs)
        self.assertEqual(subject, "IMM watch: 1 not quoted ~$44/day (KXA-26)")
        # Jack 2026-10-22: "Improve IMM watch email so it's way easier to read",
        # then "clean up the dark emails to make it more clear and succinct"
        self.assertEqual(body, "KXA-26\n"
                               "  Now:    not quoted for 2h, 0 of 3 markets (bot: payout "
                               "floor); needs a config fix (no row)\n"
                               "  Worth:  ~$44.00/day (rough: no book read)\n"
                               "  Fix:    add a row\n")

    def test_quoted_vs_not_quoted_and_what_is_missing(self):
        # Jack 2026-10-17: '"Dark" email should be clear on if the event isn't
        # quoted vs if it's missing an end date'
        cut = datetime(2026, 11, 2, 15, 0, tzinfo=timezone.utc).timestamp()
        qs = {"ev:KXTRUMPMENTIONB-26OCT19": {"q": 25, "n": 25, "dec": fw.Counter(),
                                             "cutoff": cut},
              "ev:KXSENGA-26": {"q": 0, "n": 4, "dec": fw.Counter(), "cutoff": None}}
        due = [("start:KXTRUMPMENTIONB-26OCT19",
                {"est": 49.86, "what": "KXTRUMPMENTIONB-26OCT19: no start time", "fix": "r"},
                1800.0),
               ("gap:KXSENGA-26", {"est": 12.0, "what": "KXSENGA-26: no verified election "
                                                        "day on file", "fix": "row"}, 60.0),
               ("new:KXNEW", {"est": 7.0, "what": "KXNEW: newly paying", "fix": "call"}, 60.0)]
        subject, body = fw.alert_body(due, qs)
        self.assertEqual(subject, "IMM watch: 2 not quoted ~$19/day, 1 missing a start or "
                                  "date ~$50/day (KXTRUMPMENTIONB-26OCT19, KXSENGA-26, KXNEW)")
        self.assertIn("KXTRUMPMENTIONB-26OCT19\n"
                      "  Now:    quoted on 25 of 25 markets until Nov 02 10:00 AM ET (live "
                      "gates); needs its start time (then it stops 10 min before the event)\n"
                      "  Worth:  ~$49.86/day", body)
        self.assertIn("KXSENGA-26\n  Now:    not quoted for 60 min, 0 of 4 markets; needs its "
                      "election day (no verified election day on file)\n", body)
        self.assertIn("KXNEW\n  Now:    not quoted for 60 min; needs a place on the allowlist "
                      "(a new family)\n", body)
        self.assertNotIn("Needs:", body)                      # folded into Now (10/22)
        self.assertNotIn("dark ", body)
        self.assertNotIn("QUOTED / NOT QUOTED =", body)       # the legend is gone

    def test_quote_state_reads_the_dashboard(self):
        D = {"markets": {
            "KXE-26-A": {"ev": "KXE-26", "ser": "KXE", "cur": {"q": 2}, "dec": "selected",
                         "cutoff": 1900000000.0},
            "KXE-26-B": {"ev": "KXE-26", "ser": "KXE", "cur": {"q": 0}, "dec": "payout_floor",
                         "cutoff": 1800000000.0}}}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "dash.html")
            with open(path, "w", encoding="utf-8") as f:
                f.write("<script>const D = " + json.dumps(D) + ";\n</script>")
            qs = fw.load_quote_state(path)
            self.assertEqual((qs["ev:KXE-26"]["q"], qs["ev:KXE-26"]["n"],
                              qs["ev:KXE-26"]["cutoff"]), (1, 2, 1900000000.0))
            self.assertEqual(dict(qs["ser:KXE"]["dec"]), {"payout_floor": 1})
            self.assertEqual(fw.load_quote_state(os.path.join(d, "missing.html")), {})

    def test_alert_says_what_each_item_is(self):
        # Jack 2026-10-11: "make sure the description of the event is listed,
        # otherwise i dont know what 'KXTSAD' is"
        class Client:
            def get(self, path, params=None):
                if path == "/series/KXTSAD":
                    return {"series": {"title": "Daily TSA passenger screenings",
                                       "category": "Economics", "frequency": "daily"}}
                if path == "/events/KXA-26":
                    return {"event": {"title": "Who will win the A primary?",
                                      "sub_title": "Nov 3, 2026"}}
                raise RuntimeError("down")
        due = [("new:KXTSAD", {"est": 68.0, "what": "KXTSAD: newly paying", "fix": "x"}, 30.0),
               ("gap:KXA-26", {"est": 44.0, "what": "KXA-26: no row", "fix": "y"}, 30.0),
               ("gap:KXB-26", {"est": 9.0, "what": "KXB-26: no row", "fix": "z"}, 30.0)]
        fw.describe(Client(), due)
        _subject, body = fw.alert_body(due)
        self.assertIn("KXTSAD: Daily TSA passenger screenings (Economics, daily)\n", body)
        self.assertIn("KXA-26: Who will win the A primary? -- Nov 3, 2026\n", body)
        self.assertIn("\nKXB-26\n", body)                    # no description: the ticker alone
        self.assertNotIn("title", due[2][1])            # a failed read: no line


class TestWriterHold(unittest.TestCase):
    """THE WRITERS' OWN READ (Jack 2026-11-26: "this should autoquote, fix
    root issue"): KXSNOWNYE was sent as "a weather series no family takes"
    at 16:51Z, 7 min before the weekend writer joined it."""
    T0 = 1_795_710_039.0          # 16:20:39Z 11/26, KXSNOWNYE first seen
    NOT_SCALAR = ("KXSNOWNYE-31DEC26-TTN: not a 'linear payout ... days with at "
                  "least ... snowfall' scalar")

    def setUp(self):
        d = tempfile.mkdtemp(prefix="fwhold_")
        self.addCleanup(shutil.rmtree, d, True)
        self.wk, self.sd = os.path.join(d, "rain_wknd.json"), os.path.join(d, "snow_days.json")
        for name, path in (("RAIN_WKND_FILE", self.wk), ("SNOW_DAYS_FILE", self.sd)):
            p = mock.patch.object(imm, name, path)
            p.start()
            self.addCleanup(p.stop)
        self.files(wk_rej={}, sd_rej={})

    def files(self, wk_rej, sd_rej, wk_joined=None):
        for path, data in ((self.wk, {"day_series": wk_joined or {}, "day_rejected": wk_rej}),
                           (self.sd, {"series": {}, "rejected": sd_rej})):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)

    def items(self, series="KXSNOWNYE"):
        return fw.gap_items(TestGapAlert.PROGS, {}, {series: 306.8}, set())

    def test_held_until_the_weekend_writer_reads_it(self):
        sd_rej = {"KXSNOWNYE": {"at": self.T0 + 424, "why": self.NOT_SCALAR}}
        self.files(wk_rej={}, sd_rej=sd_rej)
        _due, st = fw.due_alerts({}, self.items(), self.T0)
        # 16:51Z: the old watch sent it here
        items = self.items()
        due, _ = fw.due_alerts(st, dict(items), self.T0 + 31 * 60)
        self.assertEqual([k for k, _, _ in due], ["new:KXSNOWNYE"])
        notes = fw.hold_for_writers(items, {"items": st}, self.T0 + 31 * 60)
        self.assertTrue(items["new:KXSNOWNYE"]["hold"])
        self.assertEqual(notes, ["held new:KXSNOWNYE: the weekend writer: unread (31 min)"])
        due, st = fw.due_alerts(st, items, self.T0 + 31 * 60)
        self.assertEqual(due, [])
        # 16:58Z the writer joins: the bot allows it and the item is gone
        due, st = fw.due_alerts(st, {}, self.T0 + 61 * 60)
        self.assertEqual(due, [])

    def test_sent_at_once_with_the_writers_reasons_when_both_pass(self):
        self.files(wk_rej={"KXSNOWX": {"at": self.T0, "why": "KXSNOWX-26-0: not one market "
                                                             "per city"}},
                   sd_rej={"KXSNOWX": {"at": self.T0, "why": self.NOT_SCALAR}})
        _due, st = fw.due_alerts({}, self.items("KXSNOWX"), self.T0)
        items = self.items("KXSNOWX")
        self.assertEqual(fw.hold_for_writers(items, {"items": st}, self.T0 + 31 * 60), [])
        due, _ = fw.due_alerts(st, items, self.T0 + 31 * 60)
        self.assertEqual([k for k, _, _ in due], ["new:KXSNOWX"])
        fix = items["new:KXSNOWX"]["fix"]
        self.assertTrue(fix.startswith(
            "a weather series no family takes: the weekend writer passed on it (KXSNOWX-26-0: "
            "not one market per city); the snow-day writer passed on it (KXSNOWNYE-31DEC26-TTN"),
            fix)
        self.assertTrue(fix.endswith(". Your call (enroll it into a weather family, or leave "
                                     "it out)"), fix)
        fix.encode("ascii")

    def test_no_open_market_holds_while_fresh(self):
        st = {"items": {"new:KXRAINX": {"first": self.T0}}}
        now = self.T0 + 10 * 3600
        self.files(wk_rej={"KXRAINX": {"at": now - 600, "why": "no open market"}}, sd_rej={})
        items = self.items("KXRAINX")
        self.assertEqual(fw.hold_for_writers(items, st, now),
                         ["held new:KXRAINX: the weekend writer: no open market yet"])
        # the writer stopped re-reading it (down): sent, saying so
        self.files(wk_rej={"KXRAINX": {"at": now - 4 * 3600, "why": "no open market"}},
                   sd_rej={})
        items = self.items("KXRAINX")
        self.assertEqual(fw.hold_for_writers(items, st, now), [])
        self.assertNotIn("hold", items["new:KXRAINX"])
        self.assertIn("the weekend writer has not read it in 600 min",
                      items["new:KXRAINX"]["fix"])

    def test_a_series_a_writer_never_reads_is_held_only_two_passes(self):
        # its skip leaves it to another snow family, or the writer is down
        st = {"items": {"new:KXRAINX": {"first": self.T0}}}
        items = self.items("KXRAINX")
        fw.hold_for_writers(items, st, self.T0 + (fw.WRITER_HOLD_MAX_MIN - 1) * 60)
        self.assertTrue(items["new:KXRAINX"]["hold"])
        items = self.items("KXRAINX")
        fw.hold_for_writers(items, st, self.T0 + (fw.WRITER_HOLD_MAX_MIN + 1) * 60)
        self.assertNotIn("hold", items["new:KXRAINX"])
        self.assertIn(f"the weekend writer has not read it in "
                      f"{fw.WRITER_HOLD_MAX_MIN + 1:.0f} min", items["new:KXRAINX"]["fix"])

    def test_joined_but_not_allowed_is_held_then_sent_as_a_bug(self):
        self.files(wk_rej={}, sd_rej={}, wk_joined={"KXRAINX": {"sample": "KXRAINX-26-NYC"}})
        st = {"items": {"new:KXRAINX": {"first": self.T0}}}
        items = self.items("KXRAINX")
        fw.hold_for_writers(items, st, self.T0 + 31 * 60)
        self.assertTrue(items["new:KXRAINX"]["hold"])
        items = self.items("KXRAINX")
        fw.hold_for_writers(items, st, self.T0 + 3 * 3600)
        self.assertIn("the weekend writer took it, but the bot still reads it not allowlisted",
                      items["new:KXRAINX"]["fix"])

    def test_other_weather_series_are_untouched(self):
        # no contract writer reads a TEMP / hurricane series: sent as before
        for s in ("KXTEMPNYCH", "KXHURRCATX"):
            items = self.items(s)
            fix = items[f"new:{s}"]["fix"]
            self.assertEqual(fw.hold_for_writers(items, {}, self.T0 + 31 * 60), [])
            self.assertNotIn("hold", items[f"new:{s}"])
            self.assertEqual(items[f"new:{s}"]["fix"], fix)
        # nor any non-new item
        items = fw.gap_items(TestGapAlert.PROGS, {"KXRAINX-26": {"msg": "no row"}}, {}, set())
        self.assertEqual(fw.hold_for_writers(items, {}, self.T0), [])
        self.assertNotIn("hold", items["gap:KXRAINX-26"])

    def test_an_upcoming_weather_series_is_held_the_same_way(self):
        # KXSNOWNYE's alert was an upcoming one (programs from Nov 27 12:01 PM ET)
        items = {"new:KXSNOWNYE": {"est": 6.75, "what": "KXSNOWNYE: paying from ...",
                                   "fix": "a weather series no family takes: your call",
                                   "always": True, "upcoming_start": self.T0 + 86400}}
        fw.hold_for_writers(items, {}, self.T0 + 31 * 60)
        self.assertTrue(items["new:KXSNOWNYE"]["hold"])


class TestEventKeys(unittest.TestCase):

    def test_one_market_event_is_keyed_by_its_own_ticker(self):
        # KXTUREKOUTPERFORMRCP-26NOV03: the market ticker IS the event ticker
        day = {"start_date": "2026-10-08T00:00:00Z", "end_date": "2026-10-09T00:00:00Z"}
        progs = {"KXTUREKOUTPERFORMRCP-26NOV03": dict(day, period_reward=56 * 10000),
                 "KXHURCAT-26ISAIAS-T3": dict(day, period_reward=100 * 10000),
                 "KXHURCAT-26ISAIAS-T4": dict(day, period_reward=100 * 10000)}
        self.assertEqual(dict(fw._by_event(progs)), {
            "KXTUREKOUTPERFORMRCP-26NOV03": ["KXTUREKOUTPERFORMRCP-26NOV03"],
            "KXHURCAT-26ISAIAS": ["KXHURCAT-26ISAIAS-T3", "KXHURCAT-26ISAIAS-T4"]})
        pools = fw.event_pools(progs)
        self.assertAlmostEqual(pools["KXTUREKOUTPERFORMRCP-26NOV03"], 56.0)
        self.assertAlmostEqual(pools["KXHURCAT-26ISAIAS"], 200.0)
        self.assertNotIn("KXTUREKOUTPERFORMRCP", pools)


class TestEventMap(unittest.TestCase):

    def tearDown(self):
        fw._EVENT_OF.clear()

    def test_a_dash_in_the_strike_is_read_from_the_market_data(self):
        # KXSENGOPLEADRUN-26-27JAN01-JTHU is event KXSENGOPLEADRUN-26
        from unittest import mock
        day = {"start_date": "2026-10-09T00:00:00Z", "end_date": "2026-10-10T00:00:00Z",
               "period_reward": 10 * 10000}
        progs = {"KXSENGOPLEADRUN-26-27JAN01-JTHU": day,
                 "KXSENGOPLEADRUN-26-27JAN01-JBAR": day,
                 "KXHURCAT-26ISAIAS-T3": day}
        reads = []

        def bulk(client, tickers):
            reads.append(list(tickers))
            return {t: {"ticker": t, "event_ticker": "KXSENGOPLEADRUN-26"} for t in tickers}
        state = {}
        with mock.patch.object(fw.imm_quote_gaps, "bulk_market_details", bulk):
            self.assertEqual(fw.load_event_map(None, progs, state), 2)
            self.assertEqual(sorted(fw._by_event(progs)),
                             ["KXHURCAT-26ISAIAS", "KXSENGOPLEADRUN-26"])
            self.assertAlmostEqual(fw.event_pools(progs)["KXSENGOPLEADRUN-26"], 20.0)
            self.assertEqual(fw._item_markets("gap:KXSENGOPLEADRUN-26", progs),
                             ["KXSENGOPLEADRUN-26-27JAN01-JBAR",
                              "KXSENGOPLEADRUN-26-27JAN01-JTHU"])
            # cached in the state: the next run reads nothing
            fw._EVENT_OF.clear()
            self.assertEqual(fw.load_event_map(None, progs, state), 0)
        self.assertEqual(len(reads), 1)
        self.assertEqual(fw.event_key("KXSENGOPLEADRUN-26-27JAN01-JTHU"), "KXSENGOPLEADRUN-26")
        self.assertEqual(fw.event_key("KXHURCAT-26ISAIAS-T3"), "KXHURCAT-26ISAIAS")


class TestTermEnd(unittest.TestCase):
    """Jack 2026-10-28, of KXJAPANHOUSE-30FEB07 ("Next Japanese general
    election winner?", dark because no vote was called): "date it to term
    end as a rule"."""

    EV = "KXJAPANHOUSE-30FEB07"

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="term_end_")
        self._saved = imm.STATUS_DIR
        imm.STATUS_DIR = self.tmp
        self.addCleanup(lambda: (setattr(imm, "STATUS_DIR", self._saved),
                                 shutil.rmtree(self.tmp, ignore_errors=True)))
        for lst in (imm.ELECTION_DATES_EXTRA, imm.ELECTION_TERM_ENDS):
            self.addCleanup(lst.__setitem__, slice(None), list(lst))
            lst[:] = []

    def reload(self):
        imm._rows_extra_state.pop(imm.election_dates_extra_path(), None)
        imm.load_election_dates_extra()

    def add(self, day="2030-02-07", term_end=True, zone="Asia/Tokyo"):
        out = imm_rows.add_row("election", self.EV, day, ["src one", "src two"],
                               zone=zone, by="test", term_end=term_end)
        self.reload()
        return out

    def age(self, days):
        rows = imm_rows.load_rows("election")
        rows[0]["checked"] = (datetime.now(timezone.utc)
                              - timedelta(days=days)).isoformat(timespec="seconds")
        imm_rows.save_rows("election", rows)
        self.reload()

    def test_a_term_end_row_dates_the_vote_until_called(self):
        ok, msg = self.add()
        self.assertTrue(ok, msg)
        self.assertEqual(msg, f"election row {self.EV} = 2030-02-07 @Asia/Tokyo (term end)")
        row = imm_rows.load_rows("election")[0]
        self.assertEqual((row["term_end"], row["checked"]), (True, row["at"]))
        self.assertEqual(imm.election_cutoff_utc(self.EV),
                         datetime(2030, 2, 6, 15, 0, tzinfo=timezone.utc))
        # the same row again re-stamps its check and keeps when it was added
        self.age(6.0)
        before = imm_rows.load_rows("election")[0]
        ok, msg = self.add()
        self.assertTrue(msg.endswith("(term end, re-checked)"), msg)
        after = imm_rows.load_rows("election")[0]
        self.assertGreater(after["checked"], before["checked"])
        self.assertEqual(after["at"], before["at"])
        # a different term end needs replace; term ends are election rows only
        self.assertFalse(self.add(day="2030-02-08")[0])
        self.assertIn("--term-end is for election rows only", imm_rows.validate(
            "award", "KXOSCARPIC-28", "2028-01-20", "", ["a", "b"], term_end=True))
        # the vote is called: its voting day replaces the term end outright...
        ok, msg = self.add(day="2027-05-16", term_end=False)
        self.assertTrue(ok, msg)
        self.assertEqual(imm.ELECTION_TERM_ENDS, [])
        self.assertEqual(imm.election_cutoff_utc(self.EV),
                         datetime(2027, 5, 15, 15, 0, tzinfo=timezone.utc))
        # ...but a term end never silently replaces a voting day
        self.assertFalse(self.add()[0])

    def test_research_rechecks_a_row_before_it_lapses(self):
        self.add()
        now = datetime.now(timezone.utc)
        gaps = {self.EV: {"series": "KXJAPANHOUSE",
                          "msg": f"{self.EV} has no verified election day in ELECTION_DATES "
                                 "(its term-end row 2030-02-07 was last checked ...)"}}
        with mock.patch.object(fw.ieo, "discover_broadcast_mention_events", lambda c, now: []):
            self.assertEqual(fw.research_targets(None, {}, now, dry=True), {})   # fresh
            self.age(5.5)                                  # due a re-check, still quoting
            t = fw.research_targets(None, {}, now, dry=True)
            key = f"recheck:{self.EV}:{(now - timedelta(days=5.5)):%Y-%m-%d}"
            self.assertEqual(sorted(t), [key])
            self.age(7.5)                                  # lapsed: the bot's gap is back
            self.assertIsNone(imm.election_cutoff_utc(self.EV))
            t = fw.research_targets(None, gaps, now, dry=True)
        key = f"recheck:{self.EV}:{(now - timedelta(days=7.5)):%Y-%m-%d}"
        self.assertEqual(sorted(t), [key])                 # the gap is no second target
        tgt = t[key]
        p = fw.research_prompt([(key, tgt, "")])
        self.assertIn(f"KEY {key} -- recheck: find whether its vote has been CALLED", p)
        self.assertIn(f"python imm_rows.py election add {self.EV} 2030-02-07 --zone "
                      "Asia/Tokyo --term-end", p)
        self.assertIn("takes its TERM END instead", p)
        # its gap is held while research works on the re-check
        items = {f"gap:{self.EV}": {"est": 30.0, "what": "w", "fix": "f"}}
        state = {"research": {key: {"attempts": 1, "status": "unresolved", "note": "n"}},
                 "items": {f"gap:{self.EV}": {"first": time.time()}}}
        fw.hold_researched(items, t, state, time.time())
        self.assertTrue(items[f"gap:{self.EV}"]["hold"])
        # done once re-stamped, or once a voting day replaced it
        self.assertFalse(fw.target_fixed(tgt))
        self.add()
        self.assertTrue(fw.target_fixed(tgt))
        self.age(8.0)
        self.assertFalse(fw.target_fixed(tgt))
        self.add(day="2027-05-16", term_end=False)
        self.assertTrue(fw.target_fixed(tgt))


class TestResearchOnArrival(unittest.TestCase):
    """Jack 2026-10-08: "instead of separate gap-fixer routine, why not just
    research when a new series enrolls?" -> "yes switch"."""

    T = {"gap:KXISR-26OCT27": {"kind": "election", "event": "KXISR-26OCT27",
                               "series": "KXISR", "msg": "no verified election day"},
         "start:KXTRUMPMENTION-26OCT08": {"kind": "start", "event": "KXTRUMPMENTION-26OCT08",
                                          "series": "KXTRUMPMENTION", "msg": "no start time"}}

    def test_gap_kinds(self):
        self.assertEqual(fw.gap_kind("KXA-26 has no verified election day in ELECTION_DATES"),
                         "election")
        self.assertEqual(fw.gap_kind("no hand-table row for KXA-27 -- on its family's earliest"),
                         "award")
        self.assertEqual(fw.gap_kind("pre-event stand-down needs the event start but KXA-27 "
                                     "has no usable date (hand table, ...)"), "award")
        self.assertEqual(fw.gap_kind("Vercel pre-D cutoff needs the measured day"), "")

    def test_due_on_first_sight_then_backoff_judgment_and_cap(self):
        t = 1_800_000_000.0
        self.assertEqual(sorted(fw.research_due({}, self.T, t)), sorted(self.T))
        r = {"gap:KXISR-26OCT27": {"attempts": 1, "last": t, "status": "unresolved"},
             "start:KXTRUMPMENTION-26OCT08": {"attempts": 1, "last": t, "status": "judgment"}}
        self.assertEqual(fw.research_due(r, self.T, t + 1.9 * 3600), [])
        self.assertEqual(fw.research_due(r, self.T, t + 2.1 * 3600), ["gap:KXISR-26OCT27"])
        r["gap:KXISR-26OCT27"].update(attempts=2, last=t)
        self.assertEqual(fw.research_due(r, self.T, t + 3.9 * 3600), [])  # 4h after try 2
        self.assertEqual(fw.research_due(r, self.T, t + 4.1 * 3600), ["gap:KXISR-26OCT27"])
        r["gap:KXISR-26OCT27"].update(attempts=fw.RESEARCH_MAX_ATTEMPTS)
        self.assertEqual(fw.research_due(r, self.T, t + 99 * 3600), [])
        # highest value first, capped
        many = {f"gap:KX{i}-26": dict(self.T["gap:KXISR-26OCT27"], event=f"KX{i}-26")
                for i in range(20)}
        est = {f"gap:KX{i}-26": float(i) for i in range(20)}
        due = fw.research_due({}, many, t, est)
        self.assertEqual(len(due), fw.RESEARCH_MAX_TARGETS)
        self.assertEqual(due[0], "gap:KX19-26")
        # no active program ($0, or absent from est): waits until one lights
        unpaid = {k: 0.0 for k in many}
        unpaid["gap:KX3-26"] = 2.0
        self.assertEqual(fw.research_due({}, many, t, unpaid), ["gap:KX3-26"])
        self.assertEqual(fw.research_due({}, self.T, t, {}), [])

    def test_prompt_names_each_target_its_command_and_the_result_line(self):
        p = fw.research_prompt([(k, v, "Kalshi says ...") for k, v in self.T.items()])
        self.assertIn("KEY gap:KXISR-26OCT27 -- election", p)
        self.assertIn("python imm_rows.py election add KXISR-26OCT27 YYYY-MM-DD", p)
        self.assertIn("python imm_earnings_overrides.py --set KXTRUMPMENTION-26OCT08", p)
        self.assertIn("TWO independent sources", p)
        self.assertIn("RESULT_JSON:", p)
        self.assertIn("NOT a vote", p)
        # 10/09: a minister-after-the-election market takes the vote's day
        self.assertIn("OR by what a named upcoming vote decides", p)
        # 11/04: ...unless that vote is past -- then the day the government
        # takes office (KXBRFINMIN dark on the 10/25 runoff's row)
        self.assertIn("ALREADY been held", p)
        self.assertIn("never the past voting day", p)

    def test_parse_result_line(self):
        txt = ("did the work\n```\nRESULT_JSON: {\"gap:KXISR-26OCT27\": {\"status\": "
               "\"written\", \"note\": \"2026-10-27 via a, b\"}}\n```")
        self.assertEqual(fw.parse_research(txt)["gap:KXISR-26OCT27"]["status"], "written")
        self.assertEqual(fw.parse_research("no result line"), {})
        self.assertEqual(fw.parse_research("RESULT_JSON: {not json"), {})

    def test_run_research_passes_the_allowlist_and_budget(self):
        seen = {}

        class P:
            returncode = 0
            stdout = json.dumps({"result": "RESULT_JSON: {}", "total_cost_usd": 0.42})
            stderr = ""

        def fake_run(cmd, **kw):
            seen["cmd"], seen["kw"] = cmd, kw
            return P()
        from unittest import mock
        with mock.patch.object(fw.subprocess, "run", fake_run):
            text, cost, err = fw.run_research("do it")
        self.assertEqual((text, cost, err), ("RESULT_JSON: {}", 0.42, ""))
        cmd = seen["cmd"]
        self.assertEqual(cmd[1:3], ["-p", "do it"])
        self.assertIn("--no-session-persistence", cmd)
        self.assertIn("--restricted", cmd)
        self.assertIn("--strict-mcp-config", cmd)
        self.assertEqual(cmd[cmd.index("--max-budget-usd") + 1], f"{fw.RESEARCH_BUDGET_USD:g}")
        self.assertIn("Bash(python imm_rows.py:*)", cmd)
        self.assertIn("Bash(python imm_earnings_overrides.py --set:*)", cmd)
        self.assertEqual(seen["kw"]["cwd"], fw.KL_DIR)
        self.assertEqual(seen["kw"]["timeout"], fw.RESEARCH_TIMEOUT_SECS)

    def test_hold_until_research_gives_up_or_stale(self):
        t = 1_800_000_000.0
        items = {"gap:KXISR-26OCT27": {"est": 30.0, "what": "w", "fix": "f"},
                 "new:KXNEW": {"est": 30.0, "what": "n", "fix": "f"}}
        state = {"research": {"gap:KXISR-26OCT27": {"attempts": 1, "status": "unresolved",
                                                     "note": "page not up"}},
                 "items": {"gap:KXISR-26OCT27": {"first": t}}}
        fw.hold_researched(items, self.T, state, t + 3600)
        self.assertTrue(items["gap:KXISR-26OCT27"]["hold"])           # research pending
        self.assertNotIn("hold", items["new:KXNEW"])                  # not researchable
        self.assertIn("research (1 try): unresolved -- page not up",
                      items["gap:KXISR-26OCT27"]["fix"])
        state["research"]["gap:KXISR-26OCT27"]["attempts"] = 2        # gave up
        fw.hold_researched(items, self.T, state, t + 3600)
        self.assertFalse(items["gap:KXISR-26OCT27"]["hold"])
        state["research"]["gap:KXISR-26OCT27"].update(attempts=1, status="judgment")
        fw.hold_researched(items, self.T, state, t + 3600)
        self.assertFalse(items["gap:KXISR-26OCT27"]["hold"])
        state["research"]["gap:KXISR-26OCT27"].update(status="unresolved")
        fw.hold_researched(items, self.T, state, t + 7 * 3600)        # stale: alert anyway
        self.assertFalse(items["gap:KXISR-26OCT27"]["hold"])
        # a held item is tracked but never due
        due, st = fw.due_alerts({"gap:KXISR-26OCT27": {"first": t}},
                                {"gap:KXISR-26OCT27": dict(items["gap:KXISR-26OCT27"],
                                                           hold=True)}, t + 3 * 3600)
        self.assertEqual((due, set(st)), ([], {"gap:KXISR-26OCT27"}))

    def test_a_gap_a_row_now_covers_is_not_researched(self):
        # 10/08 14:38Z: the dating pass wrote 8 rows seconds before research
        # read the bot's (older) config_gaps.json and re-confirmed 7 of them
        from unittest import mock
        gaps = {"KXA-26NOV03": {"series": "KXA", "msg": "KXA-26NOV03 has no verified "
                                "election day in ELECTION_DATES"},
                "KXB-26NOV03": {"series": "KXB", "msg": "KXB-26NOV03 has no verified "
                                "election day in ELECTION_DATES"}}
        dated = lambda ev, market=None: (datetime(2026, 11, 3, 5, tzinfo=timezone.utc)
                                         if ev == "KXA-26NOV03" else None)
        with mock.patch.object(fw.imm, "election_cutoff_utc", dated), \
                mock.patch.object(fw.ieo, "discover_broadcast_mention_events",
                                  lambda c, now: []):
            t = fw.research_targets(None, gaps, datetime.now(timezone.utc), dry=True)
        self.assertEqual(sorted(t), ["gap:KXB-26NOV03"])

    def test_power_slap_matches_without_a_start_are_researched(self):
        # Jack 2026-10-23: "Powerslap bot should stop before match start, not at midnight et"
        from unittest import mock

        class Client:
            def get(self, path, params=None):
                assert path == "/events" and params["series_ticker"] == "KXPOWERSLAPMATCH"
                return {"events": [{"event_ticker": "KXPOWERSLAPMATCH-26NOV06AAABBB"},
                                   {"event_ticker": "KXPOWERSLAPMATCH-26NOV06CCCDDD"}]}
        start = datetime(2026, 11, 6, 23, 0, tzinfo=timezone.utc)
        with mock.patch.object(fw.ieo, "discover_broadcast_mention_events", lambda c, now: []), \
                mock.patch.dict(fw.imm.EVENT_START_OVERRIDES,
                                {"KXPOWERSLAPMATCH-26NOV06CCCDDD": start}):
            t = fw.research_targets(Client(), {}, datetime.now(timezone.utc), dry=True)
            self.assertEqual(sorted(t), ["start:KXPOWERSLAPMATCH-26NOV06AAABBB"])
            tgt = t["start:KXPOWERSLAPMATCH-26NOV06AAABBB"]
            self.assertEqual(tgt["kind"], "powerslap")
            self.assertFalse(fw.target_fixed(tgt))
            self.assertTrue(fw.target_fixed(dict(tgt, event="KXPOWERSLAPMATCH-26NOV06CCCDDD")))
            self.assertIn("Power Slap CARD", fw.research_prompt([("start:x", tgt, "")]))
        call, why = fw.quote_call("start:KXPOWERSLAPMATCH-26NOV06AAABBB",
                                  {"series": "KXPOWERSLAPMATCH"}, {})
        self.assertEqual(call, "KEEP QUOTING")
        self.assertIn("Power Slap match", why)

    def test_a_marathon_with_no_start_on_file_is_researched(self):
        # Jack 2026-10-30: "marathon shaped family should auto-quote" -- the bot
        # stands a race with no start on file down on a config gap, and
        # research writes the start of the event's field
        from unittest import mock
        msg = ("{ev} has no race start on file (EVENT_START_OVERRIDES) -- standing it "
               "down (fail closed) until research or imm_earnings_overrides.py --set adds "
               "its division's start")
        gaps = {ev: {"series": "KXMARATHON", "msg": msg.format(ev=ev)}
                for ev in ("KXMARATHON-NYC26", "KXMARATHON-NYCWOMENS26")}
        self.assertEqual(fw.gap_kind(gaps["KXMARATHON-NYC26"]["msg"]), "marathon")
        start = datetime(2026, 11, 1, 13, 35, tzinfo=timezone.utc)
        with mock.patch.object(fw.ieo, "discover_broadcast_mention_events", lambda c, now: []), \
                mock.patch.object(fw.imm, "load_file_event_overrides", lambda: 0), \
                mock.patch.dict(fw.imm.EVENT_START_OVERRIDES, {"KXMARATHON-NYCWOMENS26": start}):
            self.assertEqual(sorted(fw.live_gaps(gaps)), ["KXMARATHON-NYC26"])   # women's written since
            t = fw.research_targets(None, gaps, datetime.now(timezone.utc), dry=True)
            self.assertEqual(sorted(t), ["gap:KXMARATHON-NYC26"])
            tgt = t["gap:KXMARATHON-NYC26"]
            self.assertEqual(tgt["kind"], "marathon")
            self.assertFalse(fw.target_fixed(tgt))
            self.assertTrue(fw.target_fixed(dict(tgt, event="KXMARATHON-NYCWOMENS26")))
            prompt = fw.research_prompt([("gap:KXMARATHON-NYC26", tgt, "")])
            self.assertIn("the professional/elite start of that division", prompt)
            self.assertIn('imm_earnings_overrides.py --set KXMARATHON-NYC26 "YYYY-MM-DDTHH:MM:00-04:00"',
                          prompt)
        call, why = fw.quote_call("gap:KXMARATHON-NYC26",
                                  {"series": "KXMARATHON", "what": gaps["KXMARATHON-NYC26"]["msg"]}, {})
        self.assertEqual(call, "QUOTE ONCE DATED")
        self.assertIn("a marathon event", why)

    def test_an_election_excluded_series_is_not_researched(self):
        # 10/08 (Jack: "Talarico should not be quoted"): the bot keeps the gap
        # in config_gaps.json until a restart, so research must skip it itself
        from unittest import mock
        self.assertIn("KXPUBLICTALARICO", fw.imm.ELECTION_EXCLUDE)
        self.assertFalse(fw.imm.election_series("KXPUBLICTALARICO"))
        msg = " has no verified election day in ELECTION_DATES"
        gaps = {"KXPUBLICTALARICO-26OCT15": {"series": "KXPUBLICTALARICO",
                                             "msg": "KXPUBLICTALARICO-26OCT15" + msg},
                "KXB-26NOV03": {"series": "KXB", "msg": "KXB-26NOV03" + msg}}
        with mock.patch.object(fw.imm, "election_cutoff_utc", lambda ev, market=None: None), \
                mock.patch.object(fw.ieo, "discover_broadcast_mention_events",
                                  lambda c, now: []):
            t = fw.research_targets(None, gaps, datetime.now(timezone.utc), dry=True)
        self.assertEqual(sorted(t), ["gap:KXB-26NOV03"])

    def test_live_gaps_drops_fixed_and_excluded_gaps(self):
        # the alert reads the same filter as research: a gap whose row landed
        # after the bot's last write (or an excluded series) is not dark
        from unittest import mock
        msg = " has no verified election day in ELECTION_DATES"
        gaps = {"KXA-26NOV03": {"series": "KXA", "msg": "KXA-26NOV03" + msg},
                "KXB-26NOV03": {"series": "KXB", "msg": "KXB-26NOV03" + msg},
                "KXX-26": {"series": "KXX", "msg": "KXX-26" + msg},
                "KXV-1": {"series": "KXV", "msg": "Vercel pre-D cutoff needs the measured day"}}
        dated = lambda ev, market=None: (datetime(2026, 11, 3, 5, tzinfo=timezone.utc)
                                         if ev == "KXA-26NOV03" else None)
        with mock.patch.object(fw.imm, "election_cutoff_utc", dated), \
                mock.patch.object(fw.imm, "ELECTION_EXCLUDE", frozenset({"KXX"})):
            self.assertEqual(sorted(fw.live_gaps(gaps)), ["KXB-26NOV03", "KXV-1"])

    def test_start_targets_become_alert_items(self):
        progs = {"KXTRUMPMENTION-26OCT08-AI": {
            "period_reward": 5000 * 10000, "start_date": "2026-10-07T00:00:00Z",
            "end_date": "2026-10-08T00:00:00Z"}}
        items = fw.gap_items(progs, {}, {}, set(), self.T)
        self.assertEqual(set(items), {"start:KXTRUMPMENTION-26OCT08"})
        self.assertAlmostEqual(items["start:KXTRUMPMENTION-26OCT08"]["est"],
                               5000 * fw.GAP_CAPTURE, places=2)


class TestRealEstimates(unittest.TestCase):
    """Jack 2026-10-09: "in the dark email, try to apply what the actual
    rewards would be not just a 2% proxy", then "it should also show $ per
    event (for the whole duration)"."""

    NOW = 1_800_000_000.0

    def _iso(self, days):
        from datetime import timedelta
        t = datetime.fromtimestamp(self.NOW, timezone.utc) + timedelta(days=days)
        return t.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _progs(self, events=("KXISRINTMIN-26OCT27",)):
        # a 3-day program, 2 days left, $18/day a market
        p = {"start_date": self._iso(-1), "end_date": self._iso(2),
             "period_reward": 18 * 3 * 10000}
        return {f"{ev}-{c}": dict(p) for ev in events for c in ("A", "B", "C")}

    def _fakes(self, per_market, progs, unreadable=()):
        from types import SimpleNamespace
        from datetime import timedelta
        calls = {"bots": 0, "books": 0}
        end = datetime.fromtimestamp(self.NOW, timezone.utc) + timedelta(days=2)

        class Bot:
            def fetch_programs(self_):
                return {t: {"dollars_per_day": 18.0} for t in progs}

            def _estimate_candidate_yield(self_, meta, own):
                calls["books"] += 1
                if meta.ticker in unreadable:
                    return False
                meta.floor_dollars_per_day = per_market[meta.ticker]
                return True

        def make_bot(client):
            calls["bots"] += 1
            return Bot()

        class Client:
            def get(self_, path, params=None):
                ev = (params or {}).get("event_ticker")
                return {"markets": [{"ticker": t} for t in progs
                                    if fw.event_key(t) == ev]}

        def build_meta(bot, t, info, m, now):
            return SimpleNamespace(ticker=t, cutoff="sentinel", close_time=None,
                                   program_end=end, floor_dollars_per_day=0.0)
        return calls, make_bot, Client(), build_meta

    def test_the_bot_estimate_and_program_total_replace_the_proxy(self):
        from unittest import mock
        progs = self._progs()
        gaps = {"KXISRINTMIN-26OCT27": {"msg": "no verified election day"}}
        items = fw.gap_items(progs, gaps, {}, set())
        self.assertAlmostEqual(items["gap:KXISRINTMIN-26OCT27"]["est"], 3 * 18 * fw.GAP_CAPTURE, 2)
        per = {"KXISRINTMIN-26OCT27-A": 0.53, "KXISRINTMIN-26OCT27-B": 0.20,
               "KXISRINTMIN-26OCT27-C": 0.0}
        calls, make_bot, client, build_meta = self._fakes(per, progs)
        state = {}
        with mock.patch.object(fw.imm_quote_gaps, "build_meta", build_meta):
            fw.real_estimates(client, items, progs, state, self.NOW, make_bot=make_bot)
        it = items["gap:KXISRINTMIN-26OCT27"]
        self.assertAlmostEqual(it["est"], 0.73, 2)
        self.assertAlmostEqual(it["est_total"], 1.46, 2)          # 0.73/day x 2 days
        self.assertEqual(it["est_src"], "bot estimate, 3 markets, best $0.53/day")
        ev = it["est_events"][0]
        self.assertEqual(ev[:5], ["KXISRINTMIN-26OCT27", 0.73, 1.46, 2.0, 3.0])
        # cached: a second run reads no book and builds no bot
        items2 = fw.gap_items(progs, gaps, {}, set())
        with mock.patch.object(fw.imm_quote_gaps, "build_meta", build_meta):
            fw.real_estimates(client, items2, progs, state, self.NOW + 3600, make_bot=make_bot)
        self.assertEqual((calls["bots"], calls["books"]), (1, 3))
        self.assertAlmostEqual(items2["gap:KXISRINTMIN-26OCT27"]["est_total"], 1.46, 2)

    def test_unread_books_keep_the_proxy_and_say_so(self):
        from unittest import mock
        progs = self._progs()
        items = fw.gap_items(progs, {"KXISRINTMIN-26OCT27": {"msg": "no verified election day"}},
                             {}, set())
        per = {t: 0.5 for t in progs}
        calls, make_bot, client, build_meta = self._fakes(
            per, progs, unreadable={"KXISRINTMIN-26OCT27-C"})
        with mock.patch.object(fw.imm_quote_gaps, "build_meta", build_meta):
            fw.real_estimates(client, items, progs, {}, self.NOW, max_books=2,
                              make_bot=make_bot)
        it = items["gap:KXISRINTMIN-26OCT27"]
        proxy = 18 * fw.GAP_CAPTURE
        self.assertAlmostEqual(it["est"], 1.0 + proxy, 2)          # 2 read + 1 proxy
        self.assertAlmostEqual(it["est_total"], 2 * (1.0 + proxy), 2)
        self.assertIn("1 at pool proxy", it["est_src"])

    def test_a_series_item_is_split_per_event(self):
        from unittest import mock
        progs = self._progs(("KXNEW-26A", "KXNEW-26B"))
        per = {t: (1.0 if t.startswith("KXNEW-26A") else 0.25) for t in progs}
        items = fw.gap_items(progs, {}, {"KXNEW": 108.0}, set())
        calls, make_bot, client, build_meta = self._fakes(per, progs)
        with mock.patch.object(fw.imm_quote_gaps, "build_meta", build_meta):
            fw.real_estimates(client, items, progs, {}, self.NOW, make_bot=make_bot)
        it = items["new:KXNEW"]
        self.assertAlmostEqual(it["est"], 3.75, 2)
        self.assertAlmostEqual(it["est_total"], 7.5, 2)
        self.assertEqual([e[:3] for e in it["est_events"]],
                         [["KXNEW-26A", 3.0, 6.0], ["KXNEW-26B", 0.75, 1.5]])
        subject, body = fw.alert_body([("new:KXNEW", it, 90.0)])
        self.assertEqual(subject, "IMM watch: 1 state unknown ~$4/day (KXNEW)")
        self.assertIn("  Worth:  ~$3.75/day; ~$7.50 over the 2.0 days left (ends ", body)
        self.assertIn("  Events: KXNEW-26A ~$3.00/day (~$6.00 left); "
                      "KXNEW-26B ~$0.75/day (~$1.50 left)", body)

    def test_held_and_unpaid_items_are_not_estimated(self):
        progs = self._progs()
        items = {"gap:KXISRINTMIN-26OCT27": {"est": 1.2, "what": "w", "fix": "f", "hold": True},
                 "gap:KXUNPAID-26": {"est": 0.0, "what": "w", "fix": "f"}}
        calls, make_bot, client, _ = self._fakes({}, progs)
        fw.real_estimates(client, items, progs, {}, self.NOW, make_bot=make_bot)
        self.assertEqual(calls["bots"], 0)
        self.assertNotIn("est_src", items["gap:KXISRINTMIN-26OCT27"])

    def test_alert_body_labels_the_source(self):
        due = [("gap:A", {"est": 12.5, "est_src": "bot estimate, 3 markets, best $5.00/day",
                          "est_total": 25.0,
                          "est_events": [["A", 12.5, 25.0, 2.0, 3.0, "2026-10-11T03:59:00+00:00"]],
                          "what": "A: x", "fix": "f"}, 90.0),
               ("new:KXB", {"est": 6.0, "what": "KXB: y", "fix": "g"}, 60.0)]
        subject, body = fw.alert_body(due)
        self.assertIn("  Worth:  ~$12.50/day; ~$25.00 over the 2.0 days left "
                      "(ends Oct 11 03:59Z)\n", body)            # the bot's estimate
        self.assertIn("  Worth:  ~$6.00/day (rough: no book read)\n", body)   # pool proxy
        self.assertNotIn("Events:", body)                  # one event: no breakdown
        self.assertNotIn("no $1/market floor", body)       # the legend is gone


class TestResearchResilience(unittest.TestCase):
    """2026-10-10: a research run that wrote rows but printed no RESULT_JSON
    line, and a bot restart that emptied the gaps file for a run."""

    T = {"gap:KXALBERTAREFS-26OCT19": {"kind": "election", "event": "KXALBERTAREFS-26OCT19",
                                       "series": "KXALBERTAREFS", "msg": "m"},
         "gap:KXOBAMARALLY-26NOV03": {"kind": "election", "event": "KXOBAMARALLY-26NOV03",
                                      "series": "KXOBAMARALLY", "msg": "m"}}

    def test_no_result_line_is_checked_against_the_rows(self):
        from unittest import mock
        dated = lambda ev, market=None: (datetime(2026, 10, 19, 6, tzinfo=timezone.utc)
                                         if ev == "KXALBERTAREFS-26OCT19" else None)
        rstate = {}
        with mock.patch.object(fw.imm, "election_cutoff_utc", dated), \
                mock.patch.object(fw.imm, "load_election_dates_extra", lambda: 0), \
                mock.patch.object(fw.imm, "load_awards_dates_extra", lambda: 0), \
                mock.patch.object(fw.imm, "load_file_event_overrides", lambda: 0):
            fw.apply_results(rstate, list(self.T), self.T, {}, "", 1_800_000_000.0)
        self.assertEqual(rstate["gap:KXALBERTAREFS-26OCT19"]["status"], "written")
        self.assertEqual(rstate["gap:KXOBAMARALLY-26NOV03"]["status"], "error")
        # an error retries after half an hour, not the 2h backoff
        t = 1_800_000_000.0
        self.assertEqual(fw.research_due(rstate, self.T, t + 0.4 * 3600), [])
        self.assertEqual(fw.research_due(rstate, self.T, t + 0.6 * 3600),
                         ["gap:KXOBAMARALLY-26NOV03"])

    def test_a_result_line_still_wins(self):
        from unittest import mock
        rstate = {}
        res = {"gap:KXOBAMARALLY-26NOV03": {"status": "judgment", "note": "a rally"}}
        with mock.patch.object(fw.imm, "election_cutoff_utc", lambda ev, market=None: None), \
                mock.patch.object(fw.imm, "load_election_dates_extra", lambda: 0), \
                mock.patch.object(fw.imm, "load_awards_dates_extra", lambda: 0), \
                mock.patch.object(fw.imm, "load_file_event_overrides", lambda: 0):
            fw.apply_results(rstate, ["gap:KXOBAMARALLY-26NOV03"], self.T, res, "", 1.0)
        self.assertEqual(rstate["gap:KXOBAMARALLY-26NOV03"]["status"], "judgment")

    def test_research_records_outlive_a_restart_blip(self):
        t = 1_800_000_000.0
        rstate = {"gap:KXOBAMARALLY-26NOV03": {"attempts": 1, "status": "judgment",
                                               "last": t - 86400, "seen": t}}
        kept = fw.prune_research(rstate, {}, t + 600)                 # gaps file empty
        self.assertEqual(set(kept), {"gap:KXOBAMARALLY-26NOV03"})
        self.assertEqual(fw.research_due(kept, self.T, t + 1200), ["gap:KXALBERTAREFS-26OCT19"])
        gone = fw.prune_research(rstate, {}, t + (fw.STATE_GRACE_HOURS + 0.1) * 3600)
        self.assertEqual(gone, {})
        back = fw.prune_research(rstate, self.T, t + 7200)
        self.assertEqual(back["gap:KXOBAMARALLY-26NOV03"]["seen"], t + 7200)


class TestResearchResultKeys(unittest.TestCase):
    """Jack 2026-11-10: "Yes, fix it" -- the run keys its RESULT_JSON by the
    bare event, so every verdict since 11/09 17:53Z went unread and judgment
    calls were filed "error -- no result line" until their tries ran out."""

    # the tail of the 2026-11-10 probe run (the watch's own prompt, no Bash)
    PROBE = ('Both targets are "announcement" markets ... No command needed.\n\n'
             'RESULT_JSON: {"KXPRESRUNFIRSTR-28": {"status": "judgment", "note": '
             '"Market resolves on an announcement of a 2028 run, not a vote"}, '
             '"KXPRESRUNFIRSTD-28": {"status": "judgment", "note": "Market resolves on '
             'an announcement of a 2028 run, not a vote"}}')

    @staticmethod
    def T(*pairs):
        kind = {"gap": "election"}                 # research_targets' key -> kind
        return {k: {"kind": kind.get(k.split(":", 1)[0], k.split(":", 1)[0]), "event": ev,
                    "series": ev.split("-")[0], "msg": "m"} for k, ev in pairs}

    def apply(self, due, targets, res):
        rstate = {}
        with mock.patch.object(fw.imm, "election_cutoff_utc", lambda ev, market=None: None), \
                mock.patch.object(fw.imm, "election_term_end_row", lambda ev: None), \
                mock.patch.object(fw.imm, "EVENT_START_OVERRIDES", {}), \
                mock.patch.object(fw.imm, "load_election_dates_extra", lambda: 0), \
                mock.patch.object(fw.imm, "load_awards_dates_extra", lambda: 0), \
                mock.patch.object(fw.imm, "load_file_event_overrides", lambda: 0):
            notes = fw.apply_results(rstate, due, targets, res, "", 1.0)
        return rstate, notes

    def test_the_probe_runs_bare_event_keys_are_read(self):
        targets = {f"gap:{ev}": {"kind": "election", "event": ev, "series": ev.split("-")[0],
                                 "msg": "m"} for ev in ("KXPRESRUNFIRSTR-28", "KXPRESRUNFIRSTD-28")}
        rstate, notes = self.apply(list(targets), targets, fw.parse_research(self.PROBE))
        for k in targets:
            self.assertEqual(rstate[k]["status"], "judgment", k)
            self.assertIn("not a vote", rstate[k]["note"])
        self.assertFalse([n for n in notes if "matched no target" in n])
        # a judgment is never retried; the old "error" came back every 30 min
        self.assertEqual(fw.research_due(rstate, targets, 1.0 + 86400), [])

    def test_the_full_key_still_wins(self):
        targets = self.T(("gap:KXA-26NOV03", "KXA-26NOV03"))
        res = {"KXA-26NOV03": {"status": "unresolved", "note": "bare"},
               "gap:KXA-26NOV03": {"status": "judgment", "note": "full"}}
        rstate, notes = self.apply(list(targets), targets, res)
        self.assertEqual(rstate["gap:KXA-26NOV03"]["note"], "full")
        self.assertIn("research: RESULT_JSON keys that matched no target: KXA-26NOV03", notes)

    def test_a_shared_event_needs_its_full_key(self):
        # two targets on one event: the bare event is ambiguous, so neither takes it
        targets = self.T(("gap:KXB-26NOV03", "KXB-26NOV03"), ("start:KXB-26NOV03", "KXB-26NOV03"))
        rstate, notes = self.apply(list(targets), targets,
                                   {"KXB-26NOV03": {"status": "judgment", "note": "?"}})
        self.assertEqual({r["status"] for r in rstate.values()}, {"error"})
        self.assertIn("research: RESULT_JSON keys that matched no target: KXB-26NOV03", notes)
        rstate, _ = self.apply(list(targets), targets,
                               {"start:KXB-26NOV03": {"status": "unresolved", "note": "s"}})
        self.assertEqual(rstate["start:KXB-26NOV03"]["status"], "unresolved")
        self.assertEqual(rstate["gap:KXB-26NOV03"]["status"], "error")

    def test_case_the_key_label_and_judgement_spelling(self):
        targets = self.T(("gap:KXC-26NOV03", "KXC-26NOV03"))
        rstate, _ = self.apply(list(targets), targets,
                               {" KEY gap:kxc-26nov03 ": {"status": "Judgement", "note": "n"}})
        self.assertEqual(rstate["gap:KXC-26NOV03"]["status"], "judgment")

    def test_a_recheck_answers_to_its_glob(self):
        key = "recheck:KXJAPANHOUSE-30FEB07:2026-11-01"
        targets = {key: {"kind": "recheck", "event": "KXJAPANHOUSE-30FEB07",
                         "series": "KXJAPANHOUSE", "checked": 1.0, "msg": "m"}}
        rstate, _ = self.apply([key], targets,
                               {"KXJAPANHOUSE-30FEB07": {"status": "unresolved", "note": "u"}})
        self.assertEqual(rstate[key]["status"], "unresolved")

    def test_an_unknown_key_is_noted_and_the_target_errors(self):
        targets = self.T(("gap:KXD-26NOV03", "KXD-26NOV03"))
        rstate, notes = self.apply(list(targets), targets,
                                   {"KXZZZ-26NOV03": {"status": "judgment", "note": "?"}})
        self.assertEqual(rstate["gap:KXD-26NOV03"]["status"], "error")
        self.assertIn("research: RESULT_JSON keys that matched no target: KXZZZ-26NOV03", notes)


if __name__ == "__main__":
    unittest.main()


class TestQuoteCalls(unittest.TestCase):
    """Jack 2026-10-19: "In IMM watch emails, recommend if I should quote the
    market or not based on my strategies"."""

    TRACK = {"Politics & approval": {"rew": 801.0, "own": -259.0, "carried": -186.0,
                                     "quoting": 542.0, "net": 356.0},
             "Carbon Arc consumer": {"rew": 827.0, "own": -456.0, "carried": -520.0,
                                     "quoting": 371.0, "net": -149.0},
             "Sports & awards": {"rew": 531.0, "own": -872.0, "carried": -90.0,
                                 "quoting": -341.0, "net": -431.0}}

    def setUp(self):
        from unittest import mock
        # the calls below are the family-record / one-off rules; the Politics
        # family (2026-11-06) answers for Politics series while it is on, and
        # has its own test (test_politics_family_left_out_calls)
        self._p = [mock.patch.object(imm, "SERIES_BLOCKLIST_PREFIXES", ("KXHIGH", "KXLOW-")),
                   mock.patch.object(imm, "SCAN_EXCLUDE_PREFIXES", ("KXLOWT", "KXHIGH")),
                   mock.patch.object(imm, "POLITICS_AUTO", False)]
        for x in self._p:
            x.start()

    def tearDown(self):
        for x in self._p:
            x.stop()

    def call(self, key, fam="", **it):
        from unittest import mock
        it = dict({"est": 9.0, "est_total": 40.0, "what": key.split(":", 1)[1] + ": x",
                   "fix": "your call"}, **it)
        with mock.patch.object(fw, "family_name", lambda s, c="": fam):
            return fw.quote_call(key, it, self.TRACK)

    def test_politics_family_left_out_calls(self):
        # Jack 2026-11-06: "auto-enroll the ones that are quotable / without
        # pickoff risk into Politics family" -- a Politics series still dark
        # is one the family's rule left out, never a family-record QUOTE
        from unittest import mock
        with mock.patch.object(imm, "POLITICS_AUTO", True):
            c, why = self.call("new:KXSHELPRM", fam="Politics & approval", category="Politics",
                               frequency="custom",
                               title="Senate HELP Committee ranking member (Politics, custom)")
            self.assertEqual(c, "DON'T QUOTE")
            self.assertIn('"ranking member"', why)
            c, why = self.call("new:KXKEVCOUNT", fam="Politics & approval", category="Politics",
                               frequency="weekly", title="CISA KEV additions (Politics, weekly)")
            self.assertEqual(c, "YOUR CALL")
            self.assertIn("left it out", why)
            # small items still SKIP first
            self.assertEqual(self.call("new:KXSHELPRM", category="Politics", est_total=3.0,
                                       title="Senate HELP Committee ranking member")[0], "SKIP")

    def test_another_bots_markets_are_never_quoted(self):
        from unittest import mock
        # the high bot's KXHIGH dailies with the IMM's high-temperature family off
        with mock.patch.object(imm, "HIGHT_ENABLE", False):
            c, why = self.call("new:KXHIGHTSDF")
            self.assertEqual(c, "DON'T QUOTE")
            self.assertIn("high_temp_trading.py (cloud) trades the KXHIGH dailies", why)
            self.assertIn("self-trade prevention", why)
        # ...on (2026-10-23): the family quotes the next day of the series
        # its fair file models
        with mock.patch.dict(imm._hight_state, {"series": {"KXHIGHTSDF"}}),                 mock.patch.object(imm, "load_hight_fair", lambda: 0):
            self.assertEqual(fw.owner_of("KXHIGHTSDF"), ("", False))
        from unittest import mock
        # the low bot running: its KXLOWT dailies (scan-excluded, not blocklisted)
        with mock.patch.dict(imm._lowt_owner, {"at": 1e18, "paused": False}):
            c, why = self.call("new:KXLOWTMIA")
            self.assertEqual(c, "DON'T QUOTE")
            self.assertIn("low_temp_trading.py", why)
        # ...paused: the IMM's own low-temperature family (2026-10-23)
        with mock.patch.dict(imm._lowt_owner, {"at": 1e18, "paused": True}):
            self.assertEqual(fw.owner_of("KXLOWTMIA"), ("", False))
        self.assertEqual(fw.owner_of("KXLOW-26OCT"), ("blocklisted in incentive_mm.py", False))
        # an exact-series cut ("KXLOW-") by its bare name: the miss that
        # re-enrolled KXLOLTEEMO every 30 min after its cut (2026-11-01)
        self.assertEqual(fw.owner_of("KXLOW"), ("blocklisted in incentive_mm.py", False))
        self.assertEqual(fw.owner_of("KXFRANCEEMERGENCY"), ("", False))
        # a monthly rain city is the family's, named or not (2026-10-26, Jack:
        # "Enroll and prevent this issue in the future") -- not "kept out on
        # purpose" off the scan's KXRAIN exclusion
        for s in ("KXRAINATLM", "KXRAINPHXM"):
            self.assertEqual(fw.owner_of(s), ("", False), s)
        # ...and so is a per-city rain daily (2026-10-30, KXRAIND<CITY>)
        for s in ("KXRAINDNYC", "KXRAINDCHI"):
            self.assertEqual(fw.owner_of(s), ("", False), s)

    def test_rules_before_the_track_record(self):
        self.assertEqual(self.call("new:KXTINY", est_total=6.0)[0], "SKIP")
        self.assertEqual(self.call("new:KXMAMDANIMENTION", category="Mentions")[0],
                         "QUOTE WITH CARE")
        self.assertEqual(self.call("new:KXSENNEW", category="Elections")[0],
                         "QUOTE ONCE DATED")
        self.assertEqual(self.call("start:KXTRUMPMENTIONB-26OCT19")[0], "KEEP QUOTING")
        self.assertEqual(self.call("gap:KXSENGA-26", what="KXSENGA-26: no verified "
                                   "election day on file")[0], "QUOTE ONCE DATED")
        # 2026-11-10: a market no vote decides is out only when research
        # judged its news near ("unsafe"), not for being no vote
        c, why = self.call("gap:KXRETIREMM-26", research="unsafe",
                           fix="research (1 try): unsafe -- resigns this week, per reports")
        self.assertEqual(c, "DON'T QUOTE")
        self.assertIn("research judged it unsafe to quote for now", why)
        self.assertIn(f"within {fw.NONVOTE_HORIZON_DAYS} days", why)

    def test_the_family_it_would_join(self):
        c, why = self.call("new:KXBILLSNEW", fam="Politics & approval",
                           category="Politics", frequency="monthly")
        self.assertEqual(c, "QUOTE")
        self.assertIn("it would join Politics & approval: +$356 over the last 7 days "
                      "after rewards, its quoting +$542", why)
        c, why = self.call("new:KXNEWCC", fam="Carbon Arc consumer")
        self.assertEqual(c, "QUOTE WITH CARE")
        self.assertIn("the positions it held lost (-$520)", why)
        c, why = self.call("new:KXNEWSPORT", fam="Sports & awards")
        self.assertEqual(c, "NOT YET")
        self.assertIn("Sports & awards's own quoting lost $341", why)
        self.assertEqual(self.call("new:KXODD", fam="")[0], "YOUR CALL")

    def test_one_offs_by_how_the_answer_arrives(self):
        """Jack 2026-10-22: "One-off news is ok if it's not easy to be adversely
        selected against" (refining 10/19's "Don't suggest quoting one-off news
        events") -- someone decides or announces it -> DON'T QUOTE; a slow public
        process -> QUOTE WITH CARE; neither -> YOUR CALL. A good family record
        never makes a one-off a QUOTE; a one-off vote waits for its date."""
        def one_off(tick, title):
            return self.call("new:" + tick, fam="Politics & approval", category="Politics",
                             frequency="one_off", title=title)
        for tick, title in (
                ("KXOMARDENAT", "Will the U.S. government sue Ilhan Omar to revoke her U.S. "
                                "citizenship before 2027?"),
                ("KXTRUMPBBCDEPO", "Will Trump sit for a deposition in his BBC lawsuit?"),
                ("KXNEXTSTATEFLOCK", "Will another state ban or pause police use of Flock "
                                     "cameras?"),
                ("KXNEXTPRESSECPERM", "Who will be Trump's next Press Secretary?"),
                ("KXTRUMPXIPUTIN", "Trump, Xi and Putin trilateral meeting (Politics, one_off)"),
                ("KXFRANCEEMERGENCY", "France state of emergency (Politics, one_off)"),
                ("KXGPT", "When will OpenAI release Astra 6.1?")):
            c, why = one_off(tick, title)
            self.assertEqual(c, "DON'T QUOTE", tick)
            self.assertIn("insiders know first", why)
        c, why = one_off("KXONIONACT", "Will the Onion Futures Act be repealed before Jan 1, 2030?")
        self.assertEqual(c, "QUOTE WITH CARE")
        self.assertIn("slow public process", why)
        self.assertEqual(one_off("KXRUSDIESELIMPORT", "Will Russian diesel be imported into the "
                                 "United States? (Politics, one_off)")[0], "YOUR CALL")
        self.assertEqual(one_off("KXACTS", "Will there be acts of protest?")[0],
                         "YOUR CALL")                # lower-case "acts" is not a law
        for tick, title in (("KXSWEDENPMVOTE", "Swedish Prime Minister approval vote "
                                               "(Politics, one_off)"),
                            ("KXISRFIRSTMANDATE", "Who will get Israel's first mandate to form "
                                                  "a government? (Politics, one_off)")):
            c, why = self.call("new:" + tick, fam="Politics & approval", category="Politics",
                               frequency="one_off", title=title)
            self.assertEqual(c, "QUOTE ONCE DATED", tick)
        # a rally is not a vote even with a vote word in it: judged as a one-off
        self.assertEqual(self.call("new:KXRALLY", fam="Politics & approval", frequency="one_off",
                                   title="Will he rally voters before the vote?")[0],
                         "YOUR CALL")
        # mentions keep their own rule
        self.assertEqual(self.call("new:KXXMENTION", category="Mentions",
                                   frequency="one_off")[0], "QUOTE WITH CARE")

    def test_custom_series_get_the_insider_test(self):
        """Jack 2026-10-25: "Yes fix" -- KXNFLNEXTTEAM ("Player Next Team",
        Kalshi frequency custom) had been called QUOTE on its family's record;
        a custom title without an insider word keeps the record's call."""
        def custom(tick, title):
            return self.call("new:" + tick, fam="Politics & approval", category="Sports",
                             frequency="custom", title=title)
        for tick, title in (("KXNFLNEXTTEAM", "Player Next Team (Sports, custom)"),
                            ("KXMICHCOACH", "Michigan Next Coach (Sports, custom)"),
                            ("KXARODGRETIRE", "Aaron Rodgers Retire (Sports, custom)"),
                            ("KXWNBADRAFT5", "WNBA Draft 5th Pick (Sports, custom)")):
            c, why = custom(tick, title)
            self.assertEqual(c, "DON'T QUOTE", tick)
            self.assertIn("insiders know first", why)
        self.assertIn('"Next Team"', custom("KXNFLNEXTTEAM", "Player Next Team")[1])
        # stat and title-only words, and a closing "next", keep the record's call
        for tick, title in (("KXNFLFFHIGHSCORE", "Fantasy Football Highest Scoring "
                                                 "Performance (Sports, custom)"),
                            ("KXMCBLADESOFFIRE", "Blades of Fire Metacritic score"),
                            ("KXNEXTWIN", "Will golfer win this tournament next? "
                                          "(Sports, custom)"),
                            ("KXPOWERSLAPMATCH", "Power Slap match (Sports, custom)")):
            self.assertEqual(custom(tick, title)[0], "QUOTE", tick)
        self.assertEqual(fw.custom_insider_word("Player Next Team (Sports, custom)"),
                         "Next Team")
        self.assertIsNone(fw.custom_insider_word("Power Slap match"))

    def test_track_record_and_the_email(self):
        F = ["rew", "pnl", "real", "du", "xfer", "fills", "cts", "usd", "mk", "mk_n",
             "mk_cts", "rest", "pos0", "pos1", "mk0", "mk1", "settled", "cr", "cs", "fx"]

        def row(rew, pnl, cr=0.0):
            r = [0.0] * len(F)
            r[F.index("rew")], r[F.index("pnl")], r[F.index("cr")] = rew, pnl, cr
            return r
        D = {"day_fields": F, "markets": {"KXA-1": {"fam": "Politics & approval"}},
             "days": {"2026-10-17": {"m": {"KXA-1": row(30.0, -10.0, -4.0)}},
                      "2026-10-18": {"m": {"KXA-1": row(20.0, 5.0)}},
                      "2026-10-19": {"m": {"KXA-1": row(999.0, 0.0)}}}}   # today: left out
        t = fw.family_track(D, "2026-10-19")["Politics & approval"]
        self.assertEqual((t["rew"], t["own"], t["carried"], t["quoting"], t["net"]),
                         (50.0, -1.0, -4.0, 49.0, 45.0))
        self.assertEqual(fw.family_track(None), {})
        due = [("new:KXHIGHTSDF", {"est": 51.3, "what": "KXHIGHTSDF: newly paying",
                                   "fix": "your call"}, 60.0),
               ("new:KXSTATERENAME", {"est": 12.0, "est_total": 62.7, "category": "Politics",
                                      "frequency": "weekly", "fix": "your call",
                                      "what": "KXSTATERENAME: newly paying"}, 60.0)]
        from unittest import mock
        with mock.patch.object(fw, "family_name",
                               lambda s, c="": "Politics & approval" if s == "KXSTATERENAME"
                               else ""):
            subject, body = fw.alert_body(due, {}, self.TRACK)
        self.assertTrue(subject.endswith("(KXSTATERENAME, KXHIGHTSDF) | QUOTE 1, DON'T QUOTE 1"),
                        subject)
        # the DON'T QUOTE item needs nothing (2026-12-09): its fix said "your call"
        self.assertIn("  Fix:    none needed (the call is DON'T QUOTE)\n", body)
        self.assertIn("  Fix:    your call\n", body)                       # the QUOTE item's
        self.assertEqual(fw._fix_line("your call: enroll the family, or leave it out", "DON'T QUOTE"),
                         "none needed (the call is DON'T QUOTE); to quote it anyway: enroll the family")
        self.assertEqual(fw._fix_line("your call: enroll the family, or leave it out", "QUOTE"),
                         "your call: enroll the family, or leave it out")
        self.assertEqual(fw._fix_line("add a row", "DON'T QUOTE"), "add a row")
        self.assertNotIn("Calls:", body)                 # the subject carries the tally (10/22)
        self.assertIn("  Call:   QUOTE: it would join Politics & approval", body)
        self.assertIn("  Call:   DON'T QUOTE: high_temp_trading.py", body)
        # the QUOTE comes first though DON'T QUOTE is worth more (act-on order)
        self.assertLess(body.index("Call:   QUOTE:"), body.index("Call:   DON'T"))
        self.assertNotIn("(call = advice from your strategies", body)   # the legend is gone

    def test_model_coverage_gaps_get_a_call(self):
        import imm_model_coverage as mcov
        from unittest import mock
        shut = mcov._gap("Monthly snow (snow_monthly_fair)", "KXTTNSNOWM-26DEC",
                         ["KXTTNSNOWM-26DEC-12"], "closed", "no station", "add the city")
        opn = mcov._gap("Daily rain (rain_fair)", "BNA", ["KXRAIN-26OCT12-BNA"],
                        "open", "no station", "add a row")
        # 11/01: a stale Carbon Arc file with every market past its stop
        idle = dict(mcov._gap("Carbon Arc (carbon_arc_fair)", "(fair file)", [], "open",
                              "last written 6.2h ago", "a new token"), idle=True)
        with mock.patch.object(fw, "family_name", lambda s, c="": "Politics & approval"):
            self.assertEqual(fw.model_gap_call(shut, self.TRACK)[0], "QUOTE ONCE MODELED")
            self.assertEqual(fw.model_gap_call(opn, self.TRACK)[0], "QUOTE WITH CARE")
            self.assertEqual(fw.model_gap_call(idle, self.TRACK),
                             ("FIX, THEN QUOTE", "nothing is quoted on it now; make the fix "
                              "before new markets join, or they quote without the model's "
                              "protection"))
            # 12/08: the ended Carbon Arc feed is Jack's own call (12/07 "Keep as is")
            self.assertEqual(fw.model_gap_call(dict(idle, ended=True), self.TRACK)[0],
                             "KEEP AS IS")
            _s, text = mcov.body([(shut["key"], shut, 0.0, True)],
                                 call=lambda g: fw.model_gap_call(g, self.TRACK))
        self.assertIn("      call: QUOTE ONCE MODELED -- it sits dark until the model has it",
                      text)
        self.assertNotIn("call:", mcov.body([(shut["key"], shut, 0.0, True)])[1])

    def test_calls_weigh_the_last_30_days(self):
        """Jack 2026-10-25: "going forward consider the last 30 days as well
        when making calls" -- on KXSOFTWAREUNEMP, called NOT YET for Econ &
        rates' -$47 week though its month's quoting made +$588."""
        from unittest import mock

        def call(rec):
            with mock.patch.object(fw, "family_name", lambda s, c="": "Econ & rates"):
                return fw.quote_call("new:KXSOFTWAREUNEMP",
                                     {"est": 7.2, "est_total": 45.3, "frequency": "annual",
                                      "what": "x", "fix": "your call"},
                                     {"Econ & rates": rec})
        week = {"rew": 309.0, "own": -356.0, "carried": -166.0, "quoting": -47.0,
                "net": -213.0, "days30": 30}
        # a losing week in a paying month, its rewards at the month's pace
        c, why = call(dict(week, rew30=1200.0, own30=-612.0, carried30=-275.0,
                           quoting30=588.0, net30=313.0))
        self.assertEqual(c, "QUOTE WITH CARE")
        self.assertEqual(why, "Econ & rates's own quoting lost $47 over the last 7 days "
                              "(rewards +$309 vs its fills -$356), but made +$588 over 30 "
                              "with its rewards at their pace: a bad week in a paying month "
                              "-- quote small")
        # ...a month paid by rewards since faded: no defence
        c, why = call(dict(week, rew30=3000.0, own30=-2412.0, carried30=0.0,
                           quoting30=588.0, net30=588.0))
        self.assertEqual(c, "NOT YET")
        self.assertIn("its 30 days paid +$588, but on rewards since faded to +$44/day "
                      "from +$100/day", why)
        # ...a losing month agrees
        c, why = call(dict(week, rew30=900.0, own30=-1000.0, carried30=0.0,
                           quoting30=-100.0, net30=-100.0))
        self.assertEqual(c, "NOT YET")
        self.assertTrue(why.endswith("and $100 over 30"), why)
        # a paying week in a losing month: with care, not QUOTE
        good = dict(week, own=-200.0, quoting=109.0, net=50.0)
        c, why = call(dict(good, rew30=900.0, own30=-1000.0, carried30=0.0,
                           quoting30=-100.0, net30=-100.0))
        self.assertEqual(c, "QUOTE WITH CARE")
        self.assertIn("a good week in a losing month", why)
        # both pay: QUOTE, the month named
        c, why = call(dict(good, rew30=1200.0, own30=-600.0, carried30=0.0,
                           quoting30=600.0, net30=600.0))
        self.assertEqual(c, "QUOTE")
        self.assertIn("; 30 days +$600, its quoting +$600", why)
        # a closed model gap waits only on a losing week the month does not make up
        import imm_model_coverage as mcov
        shut = mcov._gap("Monthly snow (snow_monthly_fair)", "KXTTNSNOWM-26DEC",
                         ["KXTTNSNOWM-26DEC-12"], "closed", "no station", "add the city")
        with mock.patch.object(fw, "family_name", lambda s, c="": "Econ & rates"):
            paying = {"Econ & rates": dict(week, rew30=1200.0, own30=-612.0,
                                           carried30=0.0, quoting30=588.0, net30=588.0)}
            losing = {"Econ & rates": dict(week, rew30=900.0, own30=-1000.0,
                                           carried30=0.0, quoting30=-100.0, net30=-100.0)}
            self.assertEqual(fw.model_gap_call(shut, paying)[0], "QUOTE ONCE MODELED")
            self.assertEqual(fw.model_gap_call(shut, losing)[0], "NOT YET")

    def test_the_track_carries_the_month(self):
        F = ["rew", "pnl", "cr", "cs"]

        def row(rew, pnl):
            return [rew, pnl, 0.0, 0.0]
        days = {f"2026-09-{d:02d}": {"m": {"KXA-1": row(10.0, -2.0)}} for d in range(20, 31)}
        days.update({f"2026-10-{d:02d}": {"m": {"KXA-1": row(10.0, -2.0)}}
                     for d in range(1, 19)})
        days["2026-09-21"]["m"]["KXB-1"] = row(5.0, 0.0)       # quiet for the last 7 days
        D = {"day_fields": F, "markets": {"KXA-1": {"fam": "Elections"},
                                          "KXB-1": {"fam": "Company KPIs"}}, "days": days}
        t = fw.family_track(D, "2026-10-19")
        self.assertEqual(set(t), {"Elections"})              # a family seen this week only
        e = t["Elections"]
        self.assertEqual((e["quoting"], e["quoting30"], e["days30"]), (56.0, 232.0, 29))
    """Pass 5 (Jack 2026-10-09: "ensure i get alerted"): gaps are emailed,
    and a failing pass is emailed too -- at most daily -- so it can never go
    quiet."""

    def test_gaps_are_emailed_and_a_failing_pass_says_so(self):
        from unittest import mock
        import imm_model_coverage as mcov
        sent = []
        gap = mcov._gap("Daily rain (rain_fair)", "BNA", ["KXRAIN-26OCT12-BNA"],
                        "open", "no station", "add a row")
        with mock.patch.object(imm.Alerter, "send_message",
                               lambda self, body, subject=None: sent.append(subject) or True), \
                mock.patch.object(mcov, "find_gaps", lambda progs, now: {gap["key"]: gap}):
            state, summary = {}, []
            fw.model_coverage_pass({}, state, False, summary)
            self.assertEqual(len(sent), 1)
            self.assertIn("model coverage: 1 gap(s)", sent[0])
            fw.model_coverage_pass({}, state, False, summary)   # same gap, same day: quiet
            self.assertEqual(len(sent), 1)

        def boom(progs, now):
            raise RuntimeError("fair file unreadable")
        with mock.patch.object(imm.Alerter, "send_message",
                               lambda self, body, subject=None: sent.append(subject) or True), \
                mock.patch.object(mcov, "find_gaps", boom):
            fw.model_coverage_pass({}, state, False, [])
            fw.model_coverage_pass({}, state, False, [])         # a second failure: no repeat
        self.assertEqual(sent[1:], ["IMM-WATCH model coverage pass FAILED"])


class TestPassModulesLoadWithTheBot(unittest.TestCase):
    """2026-12-27: a module that reads incentive_mm and loads inside its pass
    can be a landing newer than the incentive_mm already loaded."""

    def test_no_bot_reading_module_is_loaded_inside_a_pass(self):
        import ast
        here = os.path.dirname(os.path.abspath(fw.__file__))
        with open(os.path.join(here, "imm_family_watch.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        late = []
        for fn in ast.walk(tree):
            if not (isinstance(fn, ast.FunctionDef) and fn.name.endswith("_pass")):
                continue
            for node in ast.walk(fn):
                names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                         else [node.module] if isinstance(node, ast.ImportFrom) else [])
                for n in names:
                    path = os.path.join(here, f"{n}.py")
                    if os.path.exists(path):
                        with open(path, encoding="utf-8") as f:
                            if re.search(r"^import incentive_mm", f.read(), re.M):
                                late.append((fn.name, n))
        self.assertEqual(late, [])
        for name in ("mcov", "irc", "istr", "csd"):
            self.assertIs(getattr(fw, name).imm, fw.imm)


class TestReleaseCalendarPass(unittest.TestCase):
    """Pass 6 (Jack 2026-10-22: "Yes email. Also check daily ..."): its email
    goes out unless dry, and a failing pass is emailed at most daily."""

    def test_the_email_and_a_failing_pass(self):
        from unittest import mock
        import imm_release_calendar as irc
        sent, seen = [], []

        def run(client, new_series, st, dry):
            seen.append((list(new_series), dry))
            return "release calendar: 1 report(s) in use", ("IMM-WATCH release calendar: x", "y")
        with mock.patch.object(imm.Alerter, "send_message",
                               lambda self, body, subject=None: sent.append(subject) or True), \
                mock.patch.object(irc, "run", run):
            state, summary = {}, []
            fw.release_calendar_pass(None, [("KXA", "KXA-27JAN31-T1")], state, True, summary)
            self.assertEqual(sent, [])                                    # dry: no email
            fw.release_calendar_pass(None, [], state, False, summary)
            self.assertEqual(sent, ["IMM-WATCH release calendar: x"])
            self.assertEqual(seen, [([("KXA", "KXA-27JAN31-T1")], True), ([], False)])
            self.assertIn("release_cal", state)

        def boom(client, new_series, st, dry):
            raise RuntimeError("bls.gov changed")
        with mock.patch.object(imm.Alerter, "send_message",
                               lambda self, body, subject=None: sent.append(subject) or True), \
                mock.patch.object(irc, "run", boom):
            fw.release_calendar_pass(None, [], state, False, [])
            fw.release_calendar_pass(None, [], state, False, [])       # a second failure: no repeat
        self.assertEqual(sent[1:], ["IMM-WATCH release calendar pass FAILED"])


class TestSizeTestPass(unittest.TestCase):
    """Pass 7 (Jack 2026-10-22: "Split test"): it reads the dashboard only when
    due, emails unless dry, and a failing pass is emailed at most daily."""

    def test_due_email_and_failure(self):
        from unittest import mock
        import imm_size_test_report as istr
        sent, loads = [], []
        with mock.patch.object(imm.Alerter, "send_message",
                               lambda self, body, subject=None: sent.append(subject) or True), \
                mock.patch.object(fw, "load_dashboard", lambda path=None: loads.append(1) or {"x": 1}), \
                mock.patch.object(istr, "due", lambda st, now: False):
            fw.size_test_pass({}, False, [])
        self.assertEqual((sent, loads), ([], []))                     # not due: no dashboard read
        with mock.patch.object(imm.Alerter, "send_message",
                               lambda self, body, subject=None: sent.append(subject) or True), \
                mock.patch.object(fw, "load_dashboard", lambda path=None: {"x": 1}), \
                mock.patch.object(istr, "due", lambda st, now: True), \
                mock.patch.object(istr, "run", lambda D, st, dry, now: ("size test: day 7",
                                                                        ("IMM size test week 1", "b"))):
            summary = []
            fw.size_test_pass({}, True, summary)
            self.assertEqual(sent, [])                                    # dry
            fw.size_test_pass({}, False, summary)
            self.assertEqual(sent, ["IMM size test week 1"])
            self.assertEqual(summary, ["size test: day 7", "size test: day 7"])

        def boom(D, st, dry, now):
            raise RuntimeError("dashboard torn")
        state = {}
        with mock.patch.object(imm.Alerter, "send_message",
                               lambda self, body, subject=None: sent.append(subject) or True), \
                mock.patch.object(fw, "load_dashboard", lambda path=None: {"x": 1}), \
                mock.patch.object(istr, "due", lambda st, now: True), \
                mock.patch.object(istr, "run", boom):
            fw.size_test_pass(state, False, [])
            fw.size_test_pass(state, False, [])                          # no repeat within a day
        self.assertEqual(sent[1:], ["IMM-WATCH size test pass FAILED"])


class TestCaSettledPass(unittest.TestCase):
    """Pass 8 (Jack 2026-11-01: "Yes, both"): the Carbon Arc settled-strike
    dry run adds its summary line, and a failing pass is emailed at most
    daily."""

    def test_summary_and_failure(self):
        from unittest import mock
        import ca_settled_dry as csd
        sent, seen = [], []
        res = {"strikes": 2, "pool": 30.0, "est": {"20/20": 0.5, "20/1000": 4.0, "150/1000": 5.0},
               "skip": {}}
        with mock.patch.object(imm.Alerter, "send_message",
                               lambda self, body, subject=None: sent.append(subject) or True), \
                mock.patch.object(csd, "run_pass",
                                  lambda progs, now=None, dry=False: seen.append((progs, dry)) or res):
            summary = []
            fw.ca_settled_pass({"KXFAKECC-26NOV07-T90": {}}, {}, True, summary)
        self.assertEqual(seen, [({"KXFAKECC-26NOV07-T90": {}}, True)])
        self.assertEqual(summary, ["ca settled (dry) 2 strikes, pool $30/day, est $0 / $4 / $5 "
                                   "a day at 20/20, 20/1000, 150/1000"])
        self.assertEqual(sent, [])

        def boom(progs, now=None, dry=False):
            raise RuntimeError("books torn")
        state = {}
        with mock.patch.object(imm.Alerter, "send_message",
                               lambda self, body, subject=None: sent.append(subject) or True), \
                mock.patch.object(csd, "run_pass", boom):
            fw.ca_settled_pass({}, state, False, [])
            fw.ca_settled_pass({}, state, False, [])                     # no repeat within a day
        self.assertEqual(sent, ["IMM-WATCH Carbon Arc dry run pass FAILED"])


class TestResearchLoginFailure(unittest.TestCase):
    """Jack 2026-10-12: "send an email right away when research fails on a
    login error, instead of waiting until items give up"."""

    EV = "KXWORLDNEWSMENTION-26OCT12"
    KEY = "start:" + EV
    T = {KEY: {"kind": "start", "event": EV, "series": "KXWORLDNEWSMENTION",
               "msg": "no start time"}}
    EXPIRED = ("Failed to authenticate: OAuth session expired and could not be "
               "refreshed", 0.0, "exit 1: ")

    def test_only_a_failed_runs_login_error_counts(self):
        self.assertEqual(fw.research_login_failure(*self.EXPIRED[::2]), self.EXPIRED[0])
        self.assertTrue(fw.research_login_failure("Invalid API key · Please run /login",
                                                  "exit 1: "))
        self.assertEqual(fw.research_login_failure(self.EXPIRED[0], ""), "")   # exit 0
        self.assertEqual(fw.research_login_failure("Exceeded USD budget (3)", "exit 1: "), "")
        self.assertEqual(fw.research_login_failure("", "TimeoutExpired: 720s"), "")

    def _run(self, state, t, result):
        from unittest import mock
        sent = []
        with mock.patch.object(fw, "research_targets", lambda *a, **k: dict(self.T)), \
                mock.patch.object(fw.ifa, "fetch_active_programs", lambda client: {}), \
                mock.patch.object(fw, "event_pools", lambda progs: {self.EV: 1000.0}), \
                mock.patch.object(fw.imm_rows, "lookup", lambda ev: "ctx"), \
                mock.patch.object(fw, "run_research", lambda prompt: result), \
                mock.patch.object(fw.time, "time", lambda: t), \
                mock.patch.object(fw.imm, "election_cutoff_utc", lambda ev, market=None: None), \
                mock.patch.object(fw.imm, "load_election_dates_extra", lambda: 0), \
                mock.patch.object(fw.imm, "load_awards_dates_extra", lambda: 0), \
                mock.patch.object(fw.imm, "load_file_event_overrides", lambda: 0), \
                mock.patch.object(imm.Alerter, "send_message",
                                  lambda self, body, subject=None: sent.append((subject, body)) or True):
            _, notes = fw.research_pass(None, {}, state, False)
        return sent, notes

    def test_emailed_at_once_then_every_6h_and_no_try_is_spent(self):
        t, state = 1_800_000_000.0, {}
        sent, notes = self._run(state, t, self.EXPIRED)
        self.assertEqual([s for s, _ in sent], ["IMM-WATCH research DOWN: Claude Code login failed"])
        body = sent[0][1]
        self.assertIn(self.EXPIRED[0], body)
        self.assertIn(self.KEY, body)
        self.assertIn(f"~${1000 * fw.GAP_CAPTURE:.2f}/day", body)  # the pool proxy
        self.assertIn("/login", body)
        self.assertTrue(any("LOGIN FAILED" in n for n in notes))
        self.assertNotIn(self.KEY, state["research"])            # no try spent
        self.assertEqual(fw.research_due(state["research"], self.T, t + 60), [self.KEY])
        sent, _ = self._run(state, t + 1800, self.EXPIRED)       # 30 min on: quiet
        self.assertEqual(sent, [])
        sent, _ = self._run(state, t + 6.1 * 3600, self.EXPIRED)  # still down 6h on
        self.assertEqual(len(sent), 1)
        self.assertIn("failing since 2027-01-15 08:00Z", sent[0][1])

    def test_a_working_run_clears_it_and_the_next_failure_emails_at_once(self):
        t, state = 1_800_000_000.0, {}
        self._run(state, t, self.EXPIRED)
        ok = ('RESULT_JSON: {"%s": {"status": "unresolved", "note": "not listed"}}'
              % self.KEY, 0.12, "")
        sent, _ = self._run(state, t + 1800, ok)
        self.assertEqual(sent, [])
        self.assertNotIn("research_login", state)
        self.assertEqual(state["research"][self.KEY]["attempts"], 1)
        sent, _ = self._run(state, t + 3600, self.EXPIRED)       # in its 2h backoff: no run
        self.assertEqual(sent, [])
        sent, _ = self._run(state, t + 1800 + 2.1 * 3600, self.EXPIRED)
        self.assertEqual(len(sent), 1)
        self.assertEqual(state["research"][self.KEY]["attempts"], 1)

    def test_a_failed_send_is_retried_next_run(self):
        from unittest import mock
        state = {}
        with mock.patch.object(imm.Alerter, "send_message", lambda self, body, subject=None: False):
            self.assertFalse(fw.alert_login_failure(state, "x", [], {}, 1.0))
        self.assertNotIn("alerted", state["research_login"])
        with mock.patch.object(imm.Alerter, "send_message", lambda self, body, subject=None: True):
            self.assertTrue(fw.alert_login_failure(state, "x", [], {}, 1801.0))


class TestResearchToken(unittest.TestCase):
    """Jack 2026-10-12: "do it for me" -- research runs on a one-year
    `claude setup-token` token instead of the interactive login."""

    TOKEN = "sk-ant-oat01-" + "Ab3_x-" * 8

    def setUp(self):
        from unittest import mock
        self.tmp = tempfile.mkdtemp(prefix="tok_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "imm-research-token.txt")
        p = mock.patch.object(fw, "RESEARCH_TOKEN_FILE", self.path)
        p.start()
        self.addCleanup(p.stop)

    def _write(self, text, encoding="utf-8"):
        with open(self.path, "w", encoding=encoding) as f:
            f.write(text)

    def test_the_token_is_read_bare_or_from_a_pasted_output(self):
        self.assertEqual((fw.research_token(), fw.research_auth()), ("", "stored login"))
        self._write(self.TOKEN + "\r\n")
        self.assertEqual((fw.research_token(), fw.research_auth()), (self.TOKEN, "token file"))
        self._write("Long-lived authentication token created successfully!\n\n"
                    f"Your OAuth token (valid for 1 year):\n\n{self.TOKEN}\n\n"
                    "Store this token securely.")
        self.assertEqual(fw.research_token(), self.TOKEN)
        self._write(self.TOKEN, encoding="utf-8-sig")                 # Notepad's BOM
        self.assertEqual(fw.research_token(), self.TOKEN)
        self._write("  \n")
        self.assertEqual((fw.research_token(), fw.research_auth()),
                         ("", "stored login (no token in the token file)"))
        self._write("paste the token here")
        self.assertEqual(fw.research_token(), "")

    def test_only_the_research_run_gets_the_token_and_no_api_key(self):
        from unittest import mock
        seen = {}

        class P:
            returncode = 0
            stdout = json.dumps({"result": "OK", "total_cost_usd": 0.01})
            stderr = ""

        def fake_run(cmd, **kw):
            seen["env"] = kw["env"]
            return P()
        with mock.patch.object(fw.subprocess, "run", fake_run), \
                mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k", "ANTHROPIC_AUTH_TOKEN": "t"}):
            fw.run_research("x")                                       # no file: as before
            self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", seen["env"])
            self.assertEqual(seen["env"]["ANTHROPIC_API_KEY"], "k")
            self._write(self.TOKEN)
            fw.run_research("x")
            self.assertEqual(seen["env"]["CLAUDE_CODE_OAUTH_TOKEN"], self.TOKEN)
            self.assertNotIn("ANTHROPIC_API_KEY", seen["env"])
            self.assertNotIn("ANTHROPIC_AUTH_TOKEN", seen["env"])
            self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", os.environ)    # the watch's own env

    def test_the_login_email_names_the_fix_for_the_login_in_use(self):
        from unittest import mock
        bodies = []
        with mock.patch.object(imm.Alerter, "send_message",
                               lambda self, body, subject=None: bodies.append(body) or True):
            fw.alert_login_failure({}, "x", [], {}, 1.0)
            self._write(self.TOKEN)
            fw.alert_login_failure({}, "x", [], {}, 1.0)
        self.assertIn("/login", bodies[0])
        self.assertIn("claude setup-token", bodies[0])
        self.assertIn("was rejected", bodies[1])
        self.assertNotIn(self.TOKEN, bodies[1])

    def test_renewal_reminder_from_day_350_then_weekly(self):
        from unittest import mock
        now = 1_800_000_000.0
        self.assertIsNone(fw.token_renewal_due({}, now))               # no token
        self._write(self.TOKEN)
        os.utime(self.path, (now - 349 * 86400, now - 349 * 86400))
        self.assertIsNone(fw.token_renewal_due({}, now))
        os.utime(self.path, (now - 351 * 86400, now - 351 * 86400))
        sent = []
        with mock.patch.object(imm.Alerter, "send_message",
                               lambda self, body, subject=None: sent.append((subject, body)) or True):
            state = {}
            self.assertTrue(fw.remind_token_renewal(state, now, False))
            self.assertFalse(fw.remind_token_renewal(state, now + 6 * 86400, False))
            self.assertTrue(fw.remind_token_renewal(state, now + 7.1 * 86400, False))
            self.assertFalse(fw.remind_token_renewal({}, now, True))    # dry: log only
        self.assertEqual([s for s, _ in sent], ["IMM-WATCH renew the research token"] * 2)
        self.assertIn("351 days", sent[0][1])
        self.assertNotIn(self.TOKEN, sent[0][1])

    def test_check_login(self):
        from unittest import mock
        with mock.patch.object(fw, "run_research", lambda p: ("OK", 0.01, "")):
            self.assertEqual(fw.check_login(), 0)
        with mock.patch.object(fw, "run_research",
                               lambda p: ("Failed to authenticate: OAuth session expired",
                                          0.0, "exit 1: ")):
            self.assertEqual(fw.check_login(), 1)


class TestNotAVote(unittest.TestCase):
    """Jack 2026-11-10, of KXPRESRUNFIRSTR / D-28 ("When will the first listed
    Republican / Democrat announce a 2028 presidential run?"), filed "not a
    vote" and left dark: "even if its not a vote, it can still be safe
    ascertain if it's safe or not to quote"."""

    # (was KXCHRISTIERUN-28 until 2026-12-02: one person decides whether he
    # runs, so ONE PERSON DECIDES refuses it -- TestOnePersonDecides)
    EV = "KXPRESDEBATEFIRSTD-28"
    TITLE = "When will the first 2028 Democratic primary debate be? | 2028"
    VOTE = "KXJAPANHOUSE-30FEB07"
    T = {"gap:KXPRESRUNFIRSTR-28": {"kind": "election", "event": "KXPRESRUNFIRSTR-28",
                                    "series": "KXPRESRUNFIRSTR",
                                    "msg": "no verified election day"}}

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="not_vote_")
        self._saved = imm.STATUS_DIR
        imm.STATUS_DIR = self.tmp
        self.addCleanup(lambda: (setattr(imm, "STATUS_DIR", self._saved),
                                 shutil.rmtree(self.tmp, ignore_errors=True)))
        for lst in (imm.ELECTION_DATES_EXTRA, imm.ELECTION_TERM_ENDS):
            self.addCleanup(lst.__setitem__, slice(None), list(lst))
            lst[:] = []
        p = mock.patch.object(imm_rows, "kalshi_title", lambda g: self.TITLE)
        p.start()
        self.addCleanup(p.stop)

    def reload(self):
        imm._rows_extra_state.pop(imm.election_dates_extra_path(), None)
        imm.load_election_dates_extra()

    def add(self, day="2027-04-01", term_end=True, not_vote=True, replace=False, glob=None,
            zone=""):
        out = imm_rows.add_row("election", glob or self.EV, day, ["kalshi terms", "news today"],
                               zone=zone, by="test", replace=replace, term_end=term_end,
                               not_vote=not_vote)
        self.reload()
        return out

    def stamp(self, at, glob=None):
        rows = imm_rows.load_rows("election")
        for r in rows:
            if r["glob"] == (glob or self.EV):
                r["checked"] = at.isoformat(timespec="seconds")
        imm_rows.save_rows("election", rows)
        self.reload()

    def age(self, days, glob=None):
        self.stamp(datetime.now(timezone.utc) - timedelta(days=days), glob)

    def test_the_lookup_lists_the_open_markets_dates_earliest_first(self):
        # 2026-11-11: research dated KXCHRISTIERUN-28 Apr 1 from three markets
        # in Kalshi's order, with a Jan 1 strike open -- 3 of 9 sat dark
        class Client:
            def get_event(self, ev):
                return {"event": {"title": "When will the first 2028 Democratic primary "
                                           "debate be?",
                                  "sub_title": "2028", "category": "Elections"}}

            def get_markets(self, event_ticker=None):
                def m(t, status, close):
                    return {"ticker": f"{event_ticker}-{t}", "status": status,
                            "close_time": close, "occurrence_datetime": close,
                            "expected_expiration_time": close, "rules_primary": f"before {t}"}
                return {"markets": [m("27JUN01", "active", "2027-06-01T14:00:00Z"),
                                    m("27APR01", "active", "2027-04-01T14:00:00Z"),
                                    m("26NOV01", "finalized", "2026-11-01T14:00:00Z"),
                                    m("27JAN01", "active", "2027-01-01T15:00:00Z"),
                                    m("27FEB01", "active", "2027-02-01T15:00:00Z")]}
        with mock.patch.object(imm, "_fair_reader_client", lambda: Client()):
            out = imm_rows.lookup(self.EV)
        self.assertIn("Kalshi dates of its 4 open market(s), ET, earliest first: 2027-01-01, "
                      "2027-02-01, 2027-04-01, 2027-06-01", out)
        self.assertEqual([ln.split()[0] for ln in out.splitlines()[2:]],
                         [f"{self.EV}-27JAN01", f"{self.EV}-27FEB01", f"{self.EV}-27APR01"])

    def test_a_ladder_row_is_moved_on_from_a_day_before_its_day(self):
        self.add(day="2027-01-01")
        self.add(day="2027-01-01", not_vote=False, glob=self.VOTE)     # a vote's row, same day
        when = imm.election_term_end_row(self.EV)[1]                    # 00:00 ET Jan 1 2027
        for glob in (self.EV, self.VOTE):
            self.stamp(when - timedelta(hours=30), glob)                # both checked lately
        with mock.patch.object(fw.ieo, "discover_broadcast_mention_events", lambda c, now: []), \
                mock.patch.object(fw, "powerslap_events_needing_start", lambda c: []):
            self.assertEqual(fw.research_targets(None, {}, when - timedelta(hours=25), dry=True), {})
            t = fw.research_targets(None, {}, when - timedelta(hours=23), dry=True)
        self.assertEqual([k.split(":")[1] for k in t], [self.EV])       # the vote's row waits
        p = fw.research_prompt([(k, v, "") for k, v in t.items()])
        self.assertIn("the first of the lookup's Kalshi dates more than a day away: when "
                      "2027-01-01 is not, that date instead, plus --replace", p)

    def test_a_safe_market_takes_a_marked_term_end_row(self):
        ok, msg = self.add()
        self.assertTrue(ok, msg)
        self.assertEqual(msg, f"election row {self.EV} = 2027-04-01 (term end, not a vote)")
        row = imm_rows.load_rows("election")[0]
        self.assertEqual((row["term_end"], row["not_vote"]), (True, True))
        self.assertEqual(imm.election_cutoff_utc(self.EV),
                         datetime(2027, 4, 1, 4, 0, tzinfo=timezone.utc))
        # only on a term-end election row: its re-checks are what keep it safe
        self.assertIn("needs --term-end", imm_rows.validate(
            "election", "KXVANHOLLENRUN-28", "2027-05-01", "", ["a", "b"], not_vote=True))
        self.assertIn("--not-vote is for election rows only", imm_rows.validate(
            "award", "KXOSCARPIC-28", "2028-01-20", "", ["a", "b"], not_vote=True))

    def test_the_mark_sticks_and_never_becomes_an_unchecked_dated_row(self):
        self.add()
        self.age(4.0)
        ok, msg = self.add(not_vote=False)              # a re-stamp that left the flag off
        self.assertTrue(ok, msg)
        self.assertTrue(msg.endswith("(term end, not a vote, re-checked)"), msg)
        self.assertTrue(imm_rows.load_rows("election")[0]["not_vote"])
        for replace in (False, True):
            ok, msg = self.add(day="2027-03-01", term_end=False, not_vote=False, replace=replace)
            self.assertFalse(ok)
            self.assertIn("stays a --term-end row", msg)
        # its day passed with later markets open: the next deadline, with replace
        self.assertFalse(self.add(day="2027-06-01")[0])
        ok, msg = self.add(day="2027-06-01", replace=True)
        self.assertTrue(ok, msg)
        self.assertTrue(imm_rows.load_rows("election")[0]["not_vote"])
        # the news came near: removed, the bot stands it down at once
        self.assertTrue(imm_rows.remove_row("election", self.EV)[0])
        self.reload()
        self.assertIsNone(imm.election_cutoff_utc(self.EV))

    def test_a_not_a_vote_row_is_re_checked_every_3_days_for_its_news(self):
        self.add()
        self.add(day="2030-02-07", not_vote=False, glob=self.VOTE, zone="Asia/Tokyo")
        now = datetime.now(timezone.utc)
        with mock.patch.object(fw.ieo, "discover_broadcast_mention_events", lambda c, now: []), \
                mock.patch.object(fw, "powerslap_events_needing_start", lambda c: []):
            self.assertEqual(fw.research_targets(None, {}, now, dry=True), {})
            self.age(3.5)
            self.age(3.5, glob=self.VOTE)
            t = fw.research_targets(None, {}, now, dry=True)
        key = f"recheck:{self.EV}:{(now - timedelta(days=3.5)):%Y-%m-%d}"
        self.assertEqual(sorted(t), [key])               # the vote's row waits its 5 days
        tgt = t[key]
        self.assertTrue(tgt["not_vote"])
        self.assertIn("not a vote; its news was quiet when last checked", tgt["msg"])
        p = fw.research_prompt([(key, tgt, "")])
        self.assertIn(f"KEY {key} -- recheck (not a vote): find whether the news that "
                      f"decides it is NEAR now", p)
        self.assertIn(f"near: python imm_rows.py election remove {self.EV}", p)
        self.assertIn(f"python imm_rows.py election add {self.EV} 2027-04-01 --term-end "
                      f"--not-vote", p)
        # done once re-stamped; removed is not "written"
        self.assertFalse(fw.target_fixed(tgt))
        self.add()
        self.assertTrue(fw.target_fixed(tgt))
        imm_rows.remove_row("election", self.EV)
        self.reload()
        self.assertFalse(fw.target_fixed(tgt))

    def test_the_prompt_judges_safety_instead_of_ruling_it_out(self):
        p = fw.research_prompt([(k, v, "") for k, v in self.T.items()])
        self.assertIn("NOT A VOTE: decide whether it is SAFE TO QUOTE now", p)
        self.assertIn(f"within the next {fw.NONVOTE_HORIZON_DAYS} days", p)
        self.assertIn("ANY person listed counts", p)
        self.assertIn("--term-end --not-vote", p)
        self.assertIn('status "unsafe"', p)
        self.assertNotIn("write nothing, status judgment", p)    # the rule it replaces
        self.assertIn('"written"|"unsafe"|"judgment"|"unresolved"', p)

    def test_unsafe_is_looked_at_again_every_3_days_however_many_looks(self):
        t = 1_800_000_000.0
        k = "gap:KXPRESRUNFIRSTR-28"
        r = {k: {"attempts": 1, "last": t, "status": "unsafe", "rules": fw.RESEARCH_RULES}}
        h = fw.NONVOTE_UNSAFE_RETRY_H
        self.assertEqual(fw.research_due(r, self.T, t + (h - 1) * 3600), [])
        self.assertEqual(fw.research_due(r, self.T, t + (h + 1) * 3600), [k])
        r[k]["attempts"] = fw.RESEARCH_MAX_ATTEMPTS + 3
        self.assertEqual(fw.research_due(r, self.T, t + (h + 1) * 3600), [k])
        r[k]["status"] = "judgment"
        self.assertEqual(fw.research_due(r, self.T, t + 99 * 86400), [])

    def test_an_unsafe_verdict_is_kept_and_called_dont_quote(self):
        t = 1_800_000_000.0
        T = dict(self.T, **{"start:KXTRUMPMENTION-26NOV12": {
            "kind": "start", "event": "KXTRUMPMENTION-26NOV12", "series": "KXTRUMPMENTION",
            "msg": "no start time"}})
        res = {"KXPRESRUNFIRSTR-28": {"status": "Unsafe", "note": "a run announced for next "
                                      "week (a, b)"},
               "start:KXTRUMPMENTION-26NOV12": {"status": "unsafe", "note": "?"}}
        rstate = {}
        with mock.patch.object(fw.imm, "election_cutoff_utc", lambda ev, market=None: None), \
                mock.patch.object(fw.imm, "load_election_dates_extra", lambda: 0), \
                mock.patch.object(fw.imm, "load_awards_dates_extra", lambda: 0), \
                mock.patch.object(fw.imm, "load_file_event_overrides", lambda: 0):
            fw.apply_results(rstate, list(T), T, res, "", t)
        k = "gap:KXPRESRUNFIRSTR-28"
        self.assertEqual((rstate[k]["status"], rstate[k]["rules"]), ("unsafe", fw.RESEARCH_RULES))
        # the not-a-vote test is for election markets only
        self.assertEqual(rstate["start:KXTRUMPMENTION-26NOV12"]["status"], "judgment")
        items = {k: {"est": 30.0, "what": "KXPRESRUNFIRSTR-28: no verified election day",
                     "fix": "f"}}
        fw.hold_researched(items, T, {"research": rstate, "items": {k: {"first": t}}}, t + 60)
        self.assertFalse(items[k]["hold"])                # alerted, not held
        self.assertEqual(items[k]["research"], "unsafe")
        with mock.patch.object(fw, "family_name", lambda s, c="": ""):
            c, why = fw.quote_call(k, items[k], {})
        self.assertEqual(c, "DON'T QUOTE")
        self.assertIn("research judged it unsafe to quote for now", why)

    def test_verdicts_from_before_the_rule_are_asked_again_once(self):
        t = 1_800_000_000.0
        T = {f"gap:{ev}": {"kind": "election", "event": ev, "series": imm.series_of(ev),
                           "msg": "no verified election day"}
             for ev in ("KXPRESRUNFIRSTR-28", "KXSENGOPLEADRUN-26", "KXISR-26OCT27")}
        T["start:KXTRUMPMENTION-26NOV12"] = {"kind": "start", "event": "KXTRUMPMENTION-26NOV12",
                                             "series": "KXTRUMPMENTION", "msg": "no start time"}
        rstate = {
            "gap:KXPRESRUNFIRSTR-28": {"attempts": 2, "last": t, "seen": t, "status": "judgment",
                                       "note": "Market resolves on an announcement of a "
                                               "candidacy, not a vote"},
            "gap:KXSENGOPLEADRUN-26": {"attempts": 6, "last": t, "seen": t, "status": "error",
                                       "note": "no result line for this target"},
            "gap:KXISR-26OCT27": {"attempts": 1, "last": t, "seen": t, "status": "unresolved",
                                  "note": "page not up"},
            "start:KXTRUMPMENTION-26NOV12": {"attempts": 1, "last": t, "seen": t,
                                             "status": "judgment", "note": "not a broadcast"}}
        notes = fw.requeue_old_rules(rstate, T)
        self.assertEqual(len(notes), 2, notes)
        self.assertTrue(notes[0].startswith("gap:KXPRESRUNFIRSTR-28: asked again under the "
                                            f"{fw.RESEARCH_RULES} rules (was judgment after 2 "
                                            "tries"), notes[0])
        self.assertEqual(rstate["gap:KXPRESRUNFIRSTR-28"],
                         {"attempts": 0, "rules": fw.RESEARCH_RULES, "seen": t})
        self.assertEqual(rstate["gap:KXSENGOPLEADRUN-26"]["attempts"], 0)
        self.assertEqual(rstate["gap:KXISR-26OCT27"]["status"], "unresolved")      # in hand
        self.assertEqual(rstate["start:KXTRUMPMENTION-26NOV12"]["status"], "judgment")
        self.assertEqual(sorted(fw.research_due(rstate, T, t + 60)),
                         ["gap:KXPRESRUNFIRSTR-28", "gap:KXSENGOPLEADRUN-26"])
        # once: a verdict under these rules stands
        rstate["gap:KXPRESRUNFIRSTR-28"].update(attempts=1, status="judgment", last=t)
        self.assertEqual(fw.requeue_old_rules(rstate, T), [])


class TestOnePersonDecides(unittest.TestCase):
    """ONE PERSON DECIDES (Jack 2026-12-02: "yes pull it out, and fix root
    issue", of KXRINERDROPOUT-27 -- "Will Teddy Riner drop out of the French
    presidential race?" -- after "why am i quoting KXRINERDROPOUT-27? i thought
    this is the type of market i dont quote"). Kalshi filed it under
    Elections, research judged it quiet under the not-a-vote test, and the bot
    quoted it; the insider rule (someone decides or announces: DON'T QUOTE)
    never saw it. A not-a-vote row one person decides is refused, removed at
    its re-check and by the sweep, judged without a research run, and called
    DON'T QUOTE."""

    RINER = "KXRINERDROPOUT-27"
    DEBATE = "KXPRESDEBATEFIRSTD-28"
    TITLES = {RINER: "Will Teddy Riner drop out of the French presidential race? | "
                     "2027 French presidential race",
              DEBATE: "When will the first 2028 Democratic primary debate be? | 2028",
              "KXCHRISTIERUN-28": "Will Chris Christie announce a presidential run? | 2028",
              "KXSADIQKHANRUN-28APR05": "Will Sadiq Khan seek a fourth term as Mayor of London?",
              "KXMACRONENDORSE27-27APR18": "Who will Macron endorse for president?",
              "KXSENTX-26": "Who will win the Texas Senate election? | resign"}

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="one_person_")
        self._saved = imm.STATUS_DIR
        imm.STATUS_DIR = self.tmp
        self.addCleanup(lambda: (setattr(imm, "STATUS_DIR", self._saved),
                                 shutil.rmtree(self.tmp, ignore_errors=True)))
        for lst in (imm.ELECTION_DATES_EXTRA, imm.ELECTION_TERM_ENDS):
            self.addCleanup(lst.__setitem__, slice(None), list(lst))
            lst[:] = []
        self.reads = []

        def title(g):
            self.reads.append(g)
            if g not in self.TITLES:
                raise RuntimeError("503")
            return self.TITLES[g]
        p = mock.patch.object(imm_rows, "kalshi_title", title)
        p.start()
        self.addCleanup(p.stop)

    def reload(self):
        imm._rows_extra_state.pop(imm.election_dates_extra_path(), None)
        imm.load_election_dates_extra()

    def add(self, glob, not_vote=True, day="2027-01-01"):
        out = imm_rows.add_row("election", glob, day, ["kalshi terms", "news today"],
                               by="test", term_end=True, not_vote=not_vote)
        self.reload()
        return out

    def plant(self, glob, day="2027-01-01"):
        """A not-a-vote row written before the rule (as Riner's was on 11/30)."""
        with mock.patch.object(imm_rows, "NONVOTE_ONE_PERSON", False):
            self.assertTrue(self.add(glob, day=day)[0])

    def test_the_words(self):
        w = imm_rows.one_person_word
        for t, want in ((self.TITLES[self.RINER], "drop out"),
                        (self.TITLES["KXCHRISTIERUN-28"], "announce"),
                        ("When will the first listed Republican announce a 2028 presidential "
                         "run?", "announce"),
                        (self.TITLES["KXSADIQKHANRUN-28APR05"], "seek"),
                        (self.TITLES["KXMACRONENDORSE27-27APR18"], "endorse"),
                        ("Which groups' first 2028 endorsement will be the Democratic nominee?",
                         "endorsement"),
                        ("Will Newsom suspend his campaign before Iowa?", "suspend his campaign"),
                        ("Will Vance run for president?", "run for"),
                        ("Will the senator resign?", "resign"),
                        ("Will Biden withdraw?", "withdraw")):
            self.assertEqual(w(t), want, t)
        # the rows that stay (12/02): debates, a recount, a referendum, a coalition
        for t in (self.TITLES[self.DEBATE],
                  "Will the DNC bar a 2028 debater over outside spending?",
                  "How many 2028 Democratic primary debates will the DNC hold?",
                  "Which creators will moderate or ask a question at a 2028 Democratic debate?",
                  "Will a recount be ordered in the Mississippi Senate race in 2026?",
                  "Will South Korea hold a presidential term-limit referendum?",
                  "Will INE approve a Morena, PT and PVEM coalition? | Will Morena, PT and "
                  "PVEM run as one coalition?"):
            self.assertIsNone(w(t), t)

    def test_riners_row_is_refused(self):
        ok, msg = self.add(self.RINER)
        self.assertFalse(ok)
        self.assertIn(f'one person decides {self.RINER} ("drop out"', msg)
        self.assertIn("status judgment", msg)
        self.assertEqual(imm_rows.load_rows("election"), [])
        self.assertIsNone(imm.election_cutoff_utc(self.RINER))        # stays dark
        # a market no ONE person decides still takes its row
        self.assertTrue(self.add(self.DEBATE)[0])

    def test_a_row_on_file_goes_at_its_re_stamp(self):
        self.plant(self.RINER)
        self.assertIsNotNone(imm.election_cutoff_utc(self.RINER))
        ok, msg = self.add(self.RINER, not_vote=False)    # the mark sticks: still asked
        self.assertFalse(ok)
        self.assertTrue(msg.startswith("removed the row on file -- one person decides"), msg)
        self.assertEqual(imm_rows.load_rows("election"), [])
        self.assertIsNone(imm.election_cutoff_utc(self.RINER))

    def test_a_failed_read_refuses_but_leaves_a_row_to_lapse(self):
        g = "KXUNREAD-28"
        ok, msg = self.add(g)
        self.assertFalse(ok)
        self.assertIn("could not be read", msg)
        with mock.patch.object(imm_rows, "NONVOTE_ONE_PERSON", False):
            self.assertTrue(self.add(g)[0])
        ok, msg = self.add(g)                             # its re-stamp, Kalshi down
        self.assertFalse(ok)
        self.assertEqual([r["glob"] for r in imm_rows.load_rows("election")], [g])

    def test_a_vote_row_is_never_asked(self):
        ok, msg = self.add("KXSENTX-26", not_vote=False)
        self.assertTrue(ok, msg)
        self.assertEqual(self.reads, [])

    def test_the_switch(self):
        with mock.patch.object(imm_rows, "NONVOTE_ONE_PERSON", False):
            self.assertTrue(self.add(self.RINER)[0])
            self.assertEqual(imm_rows.sweep_one_person(apply=True), [])
        self.assertEqual(self.reads, [])

    def test_the_sweep_clears_the_rows_on_file(self):
        for g in (self.RINER, "KXCHRISTIERUN-28", "KXSADIQKHANRUN-28APR05", self.DEBATE,
                  "KXUNREAD-28"):
            self.plant(g)
        self.assertTrue(self.add("KXSENTX-26", not_vote=False)[0])   # a vote: not looked at
        dry = imm_rows.sweep_one_person()
        self.assertEqual(sorted(g for g, _ in dry),
                         ["KXCHRISTIERUN-28", self.RINER, "KXSADIQKHANRUN-28APR05",
                          "KXUNREAD-28"])
        self.assertTrue(dict(dry)["KXUNREAD-28"].startswith("LEFT (title unread)"))
        self.assertEqual(len(imm_rows.load_rows("election")), 6)    # dry: nothing removed
        done = dict(imm_rows.sweep_one_person(apply=True))
        self.assertTrue(done[self.RINER].startswith(f"removed election row {self.RINER} -- "))
        self.reload()
        self.assertEqual(sorted(r["glob"] for r in imm_rows.load_rows("election")),
                         [self.DEBATE, "KXSENTX-26", "KXUNREAD-28"])
        self.assertIsNone(imm.election_cutoff_utc(self.RINER))
        self.assertIsNotNone(imm.election_cutoff_utc(self.DEBATE))

    def test_the_re_check_removes_it_without_research(self):
        self.plant(self.RINER)
        self.plant(self.DEBATE)
        rows = imm_rows.load_rows("election")
        for r in rows:                                    # both due their 3-day look
            r["checked"] = (datetime.now(timezone.utc) - timedelta(days=3.5)).isoformat(
                timespec="seconds")
        imm_rows.save_rows("election", rows)
        self.reload()
        now = datetime.now(timezone.utc)
        with mock.patch.object(fw.ieo, "discover_broadcast_mention_events", lambda c, now: []), \
                mock.patch.object(fw, "powerslap_events_needing_start", lambda c: []):
            t = fw.research_targets(None, {}, now, dry=True)          # dry: noted, kept
            self.assertEqual(sorted(k.split(":")[1] for k in t), [self.DEBATE])
            self.assertEqual(len(imm_rows.load_rows("election")), 2)
            t = fw.research_targets(None, {}, now, dry=False)
        self.assertEqual(sorted(k.split(":")[1] for k in t), [self.DEBATE])
        self.assertEqual([r["glob"] for r in imm_rows.load_rows("election")], [self.DEBATE])

    def test_a_due_gap_is_judged_without_a_research_run(self):
        t0 = 1_800_000_000.0
        T = {f"gap:{g}": {"kind": "election", "event": g, "series": g.split("-")[0],
                          "msg": "no verified election day"}
             for g in (self.RINER, self.DEBATE, "KXSENTX-26", "KXUNREAD-28")}
        T["start:KXTRUMPMENTION-26NOV12"] = {"kind": "start", "event": "KXTRUMPMENTION-26NOV12",
                                             "series": "KXTRUMPMENTION", "msg": "no start"}
        due, rstate = list(T), {}
        notes = fw.one_person_judged(rstate, due, T, t0)
        k = f"gap:{self.RINER}"
        # Riner leaves `due`; a debate, a vote (even with "resign" in it), an
        # unread title and a mention event go on to research
        self.assertEqual(sorted(due), sorted(set(T) - {k}))
        self.assertEqual((rstate[k]["status"], rstate[k]["rules"]), ("judgment", fw.RESEARCH_RULES))
        self.assertIn(fw.ONE_PERSON_NOTE, rstate[k]["note"])
        self.assertEqual(len(notes), 1)
        self.assertNotIn("start:KXTRUMPMENTION-26NOV12", self.reads)
        # ...never asked again, and called DON'T QUOTE
        self.assertEqual(fw.research_due(rstate, {k: T[k]}, t0 + 99 * 86400), [])
        it = {"est": 9.0, "est_total": 40.0, "what": f"{self.RINER}: no verified election day",
              "research": "judgment", "fix": f"research (1 try): judgment -- {rstate[k]['note']}"}
        call, why = fw.quote_call(k, it, {})
        self.assertEqual(call, "DON'T QUOTE")
        self.assertIn("one person decides it", why)
        with mock.patch.object(imm_rows, "NONVOTE_ONE_PERSON", False):
            due = [k]
            self.assertEqual(fw.one_person_judged({}, due, T, t0), [])
            self.assertEqual(due, [k])

    def test_a_new_elections_series_one_person_decides_is_dont_quote(self):
        with mock.patch.object(fw, "family_name", lambda s, c="": ""):
            call, why = fw.quote_call("new:KXRINERDROPOUT", {
                "est": 9.0, "est_total": 40.0, "category": "Elections",
                "title": "Will Teddy Riner drop out?"}, {})
            self.assertEqual((call, '("drop out")' in why), ("DON'T QUOTE", True))
            # a vote is quoted once dated, whatever else its title says
            self.assertEqual(fw.quote_call("new:KXSENTX", {
                "est": 9.0, "est_total": 40.0, "category": "Elections",
                "title": "Who will win the Texas Senate election after he resigns?"}, {})[0],
                "QUOTE ONCE DATED")

    def test_research_is_told_and_the_lookup_flags_it(self):
        p = fw.research_prompt([])
        self.assertIn("ONE PERSON DECIDES", p)
        self.assertIn("is NEVER safe", p)

        class Client:
            def get_event(self, ev):
                return {"event": {"title": "Will Teddy Riner drop out of the French "
                                           "presidential race?",
                                  "sub_title": "2027 French presidential race",
                                  "category": "Elections"}}

            def get_markets(self, event_ticker=None):
                return {"markets": []}
        with mock.patch.object(imm, "_fair_reader_client", lambda: Client()):
            out = imm_rows.lookup(self.RINER)
        self.assertIn('ONE PERSON DECIDES ("drop out"): never a not-a-vote row', out.splitlines()[1])

class TestFallbackDateResearch(unittest.TestCase):
    """P6 FALLBACK CUTOFFS (Jack 2026-12-04: "no market keeps a fallback cutoff
    past one refresh"): the bot records a config gap for an event cut off on a
    ticker date nothing corroborates and stands it down from its next
    refresh; the watch researches it (kind "date") until a start is on file."""

    EV = "KXBELGRADEMAYOR-28JUN30"

    def setUp(self):
        p = mock.patch.object(fw, "DATE_RESEARCH", True)    # off by default (the landing review)
        p.start()
        self.addCleanup(p.stop)

    def _gaps(self):
        with mock.patch.dict(imm._config_gaps, clear=True), \
                mock.patch.object(imm, "_write_config_gaps", lambda: None):
            imm._release_guard_warned.discard(self.EV)
            try:
                fb = imm.FallbackCutoffs()
                fb.begin()
                fb.gate("KXBELGRADEMAYOR", self.EV, imm.parse_event_date(self.EV),
                        datetime(2029, 6, 30, 14, tzinfo=timezone.utc), 1000.0)
                return dict(imm._config_gaps)
            finally:
                imm._release_guard_warned.discard(self.EV)

    def test_the_bots_gap_is_a_date_target_until_a_start_is_on_file(self):
        gaps = self._gaps()
        self.assertEqual(fw.gap_kind(gaps[self.EV]["msg"]), "date")
        with mock.patch.object(fw.ieo, "discover_broadcast_mention_events", lambda c, now: []), \
                mock.patch.object(fw.imm, "load_file_event_overrides", lambda: 0), \
                mock.patch.dict(fw.imm.EVENT_START_OVERRIDES, {}, clear=True):
            self.assertEqual(sorted(fw.live_gaps(gaps)), [self.EV])
            t = fw.research_targets(None, gaps, datetime.now(timezone.utc), dry=True)
            tgt = t[f"gap:{self.EV}"]
            self.assertEqual((tgt["kind"], tgt["series"]), ("date", "KXBELGRADEMAYOR"))
            self.assertFalse(fw.target_fixed(tgt))
            fw.imm.EVENT_START_OVERRIDES[self.EV] = datetime(2028, 6, 1, 18, tzinfo=timezone.utc)
            self.assertEqual(fw.live_gaps(gaps), {})
            self.assertTrue(fw.target_fixed(tgt))

    def test_off_by_default_the_gap_alerts_instead(self):
        # the landing review (12/04): research's answer is a start on file, which
        # wins over the rules a ticker date carries -- off until it writes a date
        gaps = self._gaps()
        with mock.patch.object(fw, "DATE_RESEARCH", False), \
                mock.patch.object(fw.ieo, "discover_broadcast_mention_events", lambda c, now: []), \
                mock.patch.object(fw.imm, "load_file_event_overrides", lambda: 0), \
                mock.patch.dict(fw.imm.EVENT_START_OVERRIDES, {}, clear=True):
            t = fw.research_targets(None, gaps, datetime.now(timezone.utc), dry=True,
                                    date_events={self.EV: {"series": "KXBELGRADEMAYOR"}})
            self.assertNotIn(f"gap:{self.EV}", t)
            self.assertEqual(sorted(fw.live_gaps(gaps)), [self.EV])     # it stays a live gap
        src = open(fw.__file__, encoding="utf-8").read()
        self.assertIn('DATE_RESEARCH = os.environ.get("IMM_WATCH_DATE_RESEARCH", "0") == "1"', src)


class TestUpcomingAlerts(unittest.TestCase):
    """Jack 2026-11-18 ("any other checks/watches that i currently do, that
    should be applied to upcoming programs?" -> "Yes, build them"): the dark
    alert, the new-family call, model coverage and the start-time research
    read Kalshi's upcoming programs, not only the paying ones."""

    NOW = datetime(2026, 11, 18, 13, 0, tzinfo=timezone.utc)

    def _row(self, t, kind, why, start_h=6, dpd=500.0):
        start = self.NOW + timedelta(hours=start_h)
        return {"ticker": t, "event": t.rsplit("-", 1)[0], "series": imm.series_of(t),
                "info": {"start": start, "end": start + timedelta(days=3),
                         "dollars_per_day": dpd},
                "pool": dpd * 3, "kind": kind, "why": why}

    def _items(self, rows, targets=None, state=None, baseline=(), waves=()):
        markets = {r["ticker"]: r for r in rows}
        with mock.patch.object(fw.imm_upcoming, "assess",
                               lambda c, b, u, a, n, max_books=None: {"markets": markets}):
            return fw.upcoming_alert_items(None, [{"market_ticker": "X"}], {}, targets or {},
                                           state or {}, set(baseline), self.NOW,
                                           make_bot=lambda c: None, waves=set(waves))

    def test_a_series_a_rule_holds_dark_and_a_new_family_are_items(self):
        rows = [self._row("KXGRAMMY-BAMA69-LOS", "no", "cutoff at or before the start"),
                self._row("KXGRAMMY-ROTY69-X", "no", "cutoff at or before the start"),
                self._row("KXOK-26DEC01-T1", "yes", ""),
                self._row("KXNEWFAM-26DEC01-T1", "no", "not allowlisted"),
                # a registry wave lists it at its start
                self._row("KXUSDJPYEVENT-25NOV261500-T157", "no", "not allowlisted"),
                # in the baseline: already seen, sent once
                self._row("KXOLDFAM-26DEC01-T1", "no", "not allowlisted"),
                # past the horizon
                self._row("KXFAR-26DEC30-T1", "no", "cutoff at or before the start", start_h=200),
                # no config fixes an extreme mid
                self._row("KXEXT-26DEC01-T1", "no", "extreme mid")]
        items = self._items(rows, baseline={"KXOLDFAM"}, waves={"KXUSDJPYEVENT"})
        self.assertEqual(sorted(items), ["new:KXNEWFAM", "upcoming:KXGRAMMY"])
        g = items["upcoming:KXGRAMMY"]
        self.assertEqual(g["events"], ["KXGRAMMY-BAMA69", "KXGRAMMY-ROTY69"])
        self.assertAlmostEqual(g["est"], round(1000 * fw.GAP_CAPTURE, 2))
        self.assertEqual((g["hold"], g["researched"]), (False, False))
        self.assertIn("2 markets in 2 events would start dark (cutoff at or before the start)",
                      g["what"])
        self.assertEqual(g["upcoming_start"], (self.NOW + timedelta(hours=6)).timestamp())
        self.assertIn("not on the allowlist", items["new:KXNEWFAM"]["what"])
        self.assertEqual(items["new:KXNEWFAM"]["markets"], ["KXNEWFAM-26DEC01-T1"])
        self.assertEqual(fw.upcoming_alert_items(None, [], {}, {}, {}, set(), self.NOW), {})

    def test_research_at_work_holds_the_item_and_a_give_up_alerts_it(self):
        rows = [self._row("KXSPAINABROAD-26NOV29-1-PP", "no", "cutoff at or before the start")]
        key = "gap:KXSPAINABROAD-26NOV29-1"
        targets = {key: {"kind": "election", "event": "KXSPAINABROAD-26NOV29-1"}}
        self.assertTrue(self._items(rows, targets=targets)["upcoming:KXSPAINABROAD"]["hold"])
        state = {"research": {key: {"status": "judgment", "attempts": 1}}}
        it = self._items(rows, targets=targets, state=state)["upcoming:KXSPAINABROAD"]
        self.assertEqual((it["hold"], it["researched"]), (False, True))
        self.assertEqual(fw.quote_call("upcoming:KXSPAINABROAD", it, {})[0], "QUOTE ONCE DATED")
        # a start-time target counts too (the Power Slap cards); an event with
        # no research at all keeps the series alerted
        rows = [self._row("KXPOWERSLAPMATCH-26NOV19AAABBB-AAA", "no",
                          "cutoff at or before the start"),
                self._row("KXPOWERSLAPMATCH-26NOV19CCCDDD-CCC", "no",
                          "cutoff at or before the start")]
        starts = {f"start:KXPOWERSLAPMATCH-26NOV19{m}": {"kind": "powerslap"}
                  for m in ("AAABBB", "CCCDDD")}
        self.assertTrue(self._items(rows, targets=starts)["upcoming:KXPOWERSLAPMATCH"]["hold"])
        one = {"start:KXPOWERSLAPMATCH-26NOV19AAABBB": {"kind": "powerslap"}}
        self.assertFalse(self._items(rows, targets=one)["upcoming:KXPOWERSLAPMATCH"]["hold"])

    def test_an_undated_dark_upcoming_event_is_researched_before_it_alerts(self):
        # P6 (Jack 2026-12-04; the proposal: "a cutoff at or before its program
        # start triggers research instead of an email"); off by default since
        # the landing review (12/04), on here
        p = mock.patch.object(fw, "DATE_RESEARCH", True)
        p.start()
        self.addCleanup(p.stop)
        ev = "KXTWNOMKMT-27DEC31"
        rows = [dict(self._row(ev + "-HYH", "no", "cutoff at or before the start"),
                     cutoff_src="ticker?"),
                dict(self._row("KXBAR-26NOV20-T1", "no", "cutoff at or before the start"),
                     cutoff_src="unknown:no verified election day")]
        state = {"research": {}}            # (an empty dict would be replaced by _items)
        items = self._items(rows, state=state)
        q = state["date_research"]
        self.assertEqual(sorted(q), [ev])                        # a date would fix it
        self.assertEqual((q[ev]["series"], q[ev]["src"], q[ev]["seen"]),
                         ("KXTWNOMKMT", "ticker?", self.NOW.timestamp()))
        self.assertIn("would start dark", q[ev]["msg"])
        # its item waits for research; the fail-closed one alerts as before
        self.assertEqual((items["upcoming:KXTWNOMKMT"]["hold"],
                          items["upcoming:KXTWNOMKMT"]["researched"]), (True, True))
        self.assertFalse(items["upcoming:KXBAR"]["hold"])
        # the next run's research pass targets it (kind "date")
        with mock.patch.object(fw.ieo, "discover_broadcast_mention_events", lambda c, now: []), \
                mock.patch.object(fw.imm, "load_file_event_overrides", lambda: 0), \
                mock.patch.dict(fw.imm.EVENT_START_OVERRIDES, {}, clear=True):
            evs = fw.date_research_events(state, self.NOW.timestamp() + 1800)
            t = fw.research_targets(None, {}, self.NOW, dry=True, date_events=evs)
            tgt = t[f"gap:{ev}"]
            self.assertEqual((tgt["kind"], tgt["event"], tgt["series"], tgt["upcoming"]),
                             ("date", ev, "KXTWNOMKMT", True))
            self.assertFalse(fw.target_fixed(tgt))
            prompt = fw.research_prompt([(f"gap:{ev}", tgt, "")])
            self.assertIn("the EARLIEST moment this market's OUTCOME can be known", prompt)
            self.assertIn(f'imm_earnings_overrides.py --set {ev} "YYYY-MM-DDTHH:MM:00-05:00"',
                          prompt)
            # a give-up alerts it (researched, no longer held)
            st = dict(state, research={f"gap:{ev}": {"status": "judgment", "attempts": 1}})
            it = self._items(rows, targets=t, state=st)["upcoming:KXTWNOMKMT"]
            self.assertEqual((it["hold"], it["researched"]), (False, True))
            # dated: no target, fixed
            fw.imm.EVENT_START_OVERRIDES[ev] = datetime(2027, 6, 1, 2, tzinfo=timezone.utc)
            self.assertTrue(fw.target_fixed(tgt))
            self.assertEqual(fw.research_targets(None, {}, self.NOW, dry=True, date_events=evs),
                             {})
        # an entry lapses DATE_RESEARCH_KEEP_H after the pass last saw it dark
        later = self.NOW.timestamp() + fw.DATE_RESEARCH_KEEP_H * 3600 + 1
        self.assertEqual(fw.date_research_events(state, later), {})
        self.assertEqual(state["date_research"], {})

    def test_the_email_says_when_it_starts_and_why_it_would_be_dark(self):
        rows = [self._row("KXGRAMMY-BAMA69-LOS", "no", "cutoff at or before the start"),
                self._row("KXNEWFAM-26DEC01-T1", "no", "not allowlisted")]
        items = self._items(rows)
        state = {k: {"first": 1.0} for k in items}         # seen 2.8 h ago
        due, _ = fw.due_alerts(state, items, 10_000.0, min_dpd=0.0)
        self.assertEqual(sorted(k for k, _, _ in due), ["new:KXNEWFAM", "upcoming:KXGRAMMY"])
        self.assertEqual(fw.quote_label("upcoming:KXGRAMMY", None), ("UPCOMING", None))
        subject, body = fw.alert_body(due, {}, {})
        self.assertIn("1 would start dark", subject)
        self.assertIn("would start dark; needs a fix before its programs start "
                      "(cutoff at or before the start)", body)
        self.assertIn("FIX, THEN QUOTE", body)
        self.assertIn("not allowed; needs a place on the allowlist", body)

    def test_model_coverage_reads_the_upcoming_markets(self):
        import imm_model_coverage as mcov
        seen = {}

        def find(progs, now_ts):
            seen.update(progs)
            return {}
        with mock.patch.object(mcov, "find_gaps", find), \
                mock.patch.object(mcov, "due", lambda st, g, now, baseline_once=False: ([], {})):
            fw.model_coverage_pass({"KXRAINNYC-26NOV20-T1": {"a": 1}}, {}, True, [],
                                   upcoming=[{"market_ticker": "KXRAINBOS-26NOV21-T1"},
                                             {"market_ticker": "KXRAINNYC-26NOV20-T1", "b": 2}])
        self.assertEqual(sorted(seen), ["KXRAINBOS-26NOV21-T1", "KXRAINNYC-26NOV20-T1"])
        self.assertEqual(seen["KXRAINNYC-26NOV20-T1"], {"a": 1})    # the paying program wins

    def test_an_upcoming_nominations_event_past_its_rows_is_researched(self):
        # Jack 2026-11-27 ("fix root issue"): the seven Critics Choice craft
        # nominee events' only row, a Nov 16 placeholder, had passed; the
        # watch alerted "FIX, THEN QUOTE" but research never had a target,
        # because a nominations series past its last reveal was skipped
        ev = "KXCRITICSCHOICENOM-CINE27"
        rows = [{"event_ticker": ev, "series_ticker": "KXCRITICSCHOICENOM",
                 "market_ticker": ev + "-ODY", "start_date": "2026-11-29T02:25:00Z",
                 "end_date": "2026-12-06T05:00:00Z", "period_reward": 500000}]
        with mock.patch.object(imm, "AWARDS_EVENT_DATES",
                               imm._parse_awards_dates(f"{ev}=2026-11-16")), \
                mock.patch.object(imm, "AWARDS_DATES_EXTRA", []), \
                mock.patch.object(imm, "load_awards_dates_extra", lambda: 0):
            gaps = fw.upcoming_dating_gaps(rows)
            self.assertEqual(gaps[ev]["kind"], "award")
            self.assertIn("past its last reveal on file (2026-11-16)", gaps[ev]["msg"])
            self.assertEqual(fw.gap_kind(gaps[ev]["msg"]), "award")
            self.assertFalse(fw.target_fixed({"kind": "award", "event": ev}))
        # the live table (the Nov 23 shortlist, then the Dec 4 nominations)
        self.assertNotIn(ev, fw.upcoming_dating_gaps(rows))
        # research is told a nominations market ends at its nominations
        p = fw.research_prompt([(f"gap:{ev}", {"kind": "award", "event": ev,
                                               "series": "KXCRITICSCHOICENOM",
                                               "msg": "m"}, "")])
        self.assertIn("never the ceremony", p)
        self.assertIn("NOMINATIONS market", p)

    def test_an_upcoming_marathon_is_researched_for_its_start(self):
        ev = "KXMARATHONNYC-26NOV29"
        rows = [{"event_ticker": ev, "series_ticker": "KXMARATHONNYC",
                 "market_ticker": ev + "-W", "start_date": "2026-11-20T17:00:00Z",
                 "end_date": "2026-11-29T05:00:00Z", "period_reward": 500000}]
        with mock.patch.dict(imm.EVENT_START_OVERRIDES, {}, clear=True), \
                mock.patch.object(imm, "load_file_event_overrides", lambda: 0):
            gaps = fw.upcoming_dating_gaps(rows)
            self.assertEqual(gaps[ev]["kind"], "marathon")
            self.assertEqual(fw.gap_kind(gaps[ev]["msg"]), "marathon")
            imm.EVENT_START_OVERRIDES[ev] = datetime(2026, 11, 29, 13, 40, tzinfo=timezone.utc)
            self.assertEqual(fw.upcoming_dating_gaps(rows), {})

    def test_the_mention_start_lookup_reads_the_upcoming_programs(self):
        now = datetime(2026, 10, 14, 12, 0, tzinfo=timezone.utc)
        asked = []

        class _Client:
            def get(self, path, params=None):
                asked.append(params.get("status"))
                rows = {"active": ["KXTRUMPMENTION-26OCT14-OIL"],
                        "upcoming": ["KXTRUMPMENTIONB-26OCT14-COAL"]}.get(params.get("status"), [])
                return {"incentive_programs": [{"market_ticker": t} for t in rows]}
        with mock.patch.dict(imm.EVENT_START_OVERRIDES, {}, clear=True), \
                mock.patch.object(imm, "UPCOMING_ENABLE", True), \
                mock.patch.object(imm, "load_mention_auto_series", lambda: 0):
            found = fw.ieo.discover_broadcast_mention_events(_Client(), now)
            self.assertEqual(asked, ["active", "upcoming"])
            self.assertIn(("KXTRUMPMENTIONB-26OCT14", "KXTRUMPMENTIONB"), found)
            asked.clear()
            with mock.patch.object(imm, "UPCOMING_ENABLE", False):
                fw.ieo.discover_broadcast_mention_events(_Client(), now)
            self.assertEqual(asked, ["active"])

    def test_the_wave_list_is_read_from_the_registry(self):
        tmp = tempfile.mkdtemp(prefix="waves_")
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "waves.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"waves": {"w1": {"series": ["KXGOLDEVENT", "KXUSDJPYEVENT"],
                                        "enabled": True},
                                 "w2": {"series": ["KXOFFEVENT"], "enabled": False}}}, f)
        self.assertEqual(fw.wave_listed_series(path), {"KXGOLDEVENT", "KXUSDJPYEVENT"})
        self.assertEqual(fw.wave_listed_series(os.path.join(tmp, "absent.json")), set())


class TestInfoRiskGate(unittest.TestCase):
    """THE INFO-RISK GATE (Jack 2026-12-03, "Build P1 and P3"): a series one
    person or office decides, when it chooses, is held out of every automatic
    path. The watch calls it DON'T QUOTE, pages nobody about it and lists it
    on Monday; a list Jack makes by hand, or his keep, wins."""
    HELD = {"verdict": "hold", "kind": "runs or quits", "word": "run for",
            "why": "one person or office decides it, when it chooses (\"run for\")",
            "title": "Will X run for Senate?", "first_held": "2026-12-03T15:44:45Z"}
    MONDAY = datetime(2026, 12, 7, 12, 30, tzinfo=timezone.utc).timestamp()   # 07:30 ET
    IT = {"category": "Elections", "est": 9.0, "est_total": 500.0}

    def setUp(self):
        for p in (mock.patch.object(imm, "INFO_RISK_HELD", {"KXZZRUN": dict(self.HELD)}),
                  mock.patch.object(imm, "INFO_RISK_KEEP", set()),
                  mock.patch.object(imm, "INFO_RISK_KEEP_ENV", frozenset()),
                  mock.patch.object(imm, "INFO_RISK_GATE", True),
                  mock.patch.object(fw, "family_name", lambda s, c="": "")):
            p.start()
            self.addCleanup(p.stop)
        self.assertIsNone(imm.info_risk_hand_listed("KXZZRUN"))

    def test_a_held_series_is_dont_quote(self):
        call, why = fw.quote_call("new:KXZZRUN", self.IT, {})
        self.assertEqual(call, "DON'T QUOTE")
        self.assertIn('the info-risk gate holds it (runs or quits: "run for")', why)
        self.assertIn('"keep KXZZRUN" quotes it anyway', why)
        # an event's key and an upcoming program's read their series the same way
        self.assertEqual(fw.quote_call("gap:KXZZRUN-28", self.IT, {})[0], "DON'T QUOTE")
        self.assertEqual(fw.quote_call("upcoming:KXZZRUN", self.IT, {})[0], "DON'T QUOTE")
        # an open series is called as before
        self.assertNotEqual(fw.quote_call("new:KXZZOPEN", self.IT, {})[0], "DON'T QUOTE")

    def test_jacks_hand_list_or_keep_wins(self):
        with mock.patch.object(imm, "ALLOW_SERIES", imm.ALLOW_SERIES | {"KXZZRUN"}):
            self.assertIsNone(fw.info_risk_hold("KXZZRUN"))
            self.assertNotEqual(fw.quote_call("new:KXZZRUN", self.IT, {})[0], "DON'T QUOTE")
        self.assertIsNotNone(fw.info_risk_hold("KXZZRUN"))
        imm.INFO_RISK_KEEP.add("KXZZRUN")                       # "keep KXZZRUN"
        self.assertIsNone(fw.info_risk_hold("KXZZRUN"))
        self.assertNotEqual(fw.quote_call("new:KXZZRUN", self.IT, {})[0], "DON'T QUOTE")
        imm.INFO_RISK_KEEP.clear()
        with mock.patch.object(imm, "INFO_RISK_GATE", False):   # IMM_INFO_RISK_GATE=0
            self.assertIsNone(fw.info_risk_hold("KXZZRUN"))

    def test_a_held_series_pages_nobody(self):
        items = {"new:KXZZRUN": {}, "upcoming:KXZZRUN": {}, "gap:KXZZRUN-28": {},
                 "new:KXZZOPEN": {}, "gap:KXZZOPEN-26DEC": {}}
        taken = fw.drop_info_risk_held(items)
        self.assertEqual(sorted(taken), ["gap:KXZZRUN-28", "new:KXZZRUN", "upcoming:KXZZRUN"])
        self.assertEqual(sorted(items), ["gap:KXZZOPEN-26DEC", "new:KXZZOPEN"])

    def test_the_monday_list_goes_once_a_week(self):
        sent, htmls = [], []

        class _Alerter:
            def __init__(self, *a, **k):
                pass

            def send_message(self, body, subject, html=None):
                sent.append((subject, body))
                htmls.append(html)
                return True
        verdicts = {"KXZZRUN": dict(self.HELD), "KXZZOPEN": {"verdict": "open", "kind": "measure"}}
        progs = {"KXZZRUN-28-X": {}}
        with mock.patch.object(fw.imm_info_risk, "load_verdicts", lambda *a, **k: verdicts), \
                mock.patch.object(fw.imm_info_risk, "load_keeps", lambda *a, **k: {}), \
                mock.patch.object(fw.imm_info_risk, "pools_per_day", lambda p: {"KXZZRUN": 40.0}), \
                mock.patch.object(imm, "Alerter", _Alerter), \
                mock.patch.object(fw, "log", lambda *a, **k: None):
            state = {}
            self.assertIsNone(fw.info_risk_weekly(progs, state, False, self.MONDAY - 3600))   # 06:30 ET
            self.assertIsNone(fw.info_risk_weekly(progs, state, False, self.MONDAY - 86400))  # Sunday
            subject = fw.info_risk_weekly(progs, state, True, self.MONDAY)                     # dry
            self.assertEqual((sent, state), ([], {}))
            self.assertIn("1 newly held this week, 1 held (1 paying $40/day in pools)", subject)
            self.assertEqual(fw.info_risk_weekly(progs, state, False, self.MONDAY), subject)
            self.assertEqual(len(sent), 1)
            self.assertIn('- KXZZRUN: Will X run for Senate? -- runs or quits: "run for"; '
                          'programs pay $40/day', sent[0][1])
            self.assertNotIn("KXZZOPEN", sent[0][1])
            # the HTML part (Jack 2026-12-07: "format this email better"): the paying table
            self.assertIn("<b>KXZZRUN</b>", htmls[0])
            self.assertIn("$40/day", htmls[0])
            self.assertIn("Paying now, held", htmls[0])
            self.assertTrue(state["info_risk_weekly_at"].startswith("2026-12-07T12:30"))
            self.assertIsNone(fw.info_risk_weekly(progs, state, False, self.MONDAY + 3600))
            self.assertEqual(len(sent), 1)                       # once that week
            self.assertTrue(fw.info_risk_weekly(progs, state, False, self.MONDAY + 7 * 86400))
            self.assertEqual(len(sent), 2)                       # and again the next Monday

    def test_a_monday_list_that_did_not_send_goes_next_run(self):
        sent, ok, logs = [], [False], []

        class _Alerter:
            def __init__(self, *a, **k):
                pass

            def send_message(self, body, subject, html=None):
                sent.append(subject)
                return ok[0]
        with mock.patch.object(fw.imm_info_risk, "load_verdicts",
                               lambda *a, **k: {"KXZZRUN": dict(self.HELD)}), \
                mock.patch.object(fw.imm_info_risk, "load_keeps", lambda *a, **k: {}), \
                mock.patch.object(fw.imm_info_risk, "pools_per_day", lambda p: {}), \
                mock.patch.object(imm, "Alerter", _Alerter), \
                mock.patch.object(fw, "log", logs.append):
            state = {}
            self.assertIsNone(fw.info_risk_weekly({}, state, False, self.MONDAY))
            self.assertEqual((len(sent), state), (1, {}))           # no mail went: not stamped
            self.assertIn("[WATCH] ! info-risk Monday list did not send; the next run tries "
                          "again", logs)
            ok[0] = True
            self.assertTrue(fw.info_risk_weekly({}, state, False, self.MONDAY + 600))
            self.assertEqual(len(sent), 2)
            self.assertTrue(state["info_risk_weekly_at"].startswith("2026-12-07T12:40"))

    def test_an_event_jack_listed_by_hand_still_pages(self):
        # _allowed admits a named event, or a market on a wave list, before it
        # asks the gate: the watch keeps that event's items and calls it as before
        far = datetime.now(timezone.utc) + timedelta(days=30)
        items = {"gap:KXZZRUN-28": {}, "start:KXZZRUN-29": {}, "gap:KXZZRUN-30": {},
                 "new:KXZZRUN": {}}
        with mock.patch.object(imm, "PVD_ENABLE", True), \
                mock.patch.dict(imm.PVD_MARKETS, {"KXZZRUN-28-X": {"stop": far}}), \
                mock.patch.object(imm, "named_event_of",
                                  lambda t: "KXZZRUN-29" if t.startswith("KXZZRUN-29") else None):
            self.assertEqual(sorted(fw.drop_info_risk_held(items)), ["gap:KXZZRUN-30", "new:KXZZRUN"])
            self.assertEqual(sorted(items), ["gap:KXZZRUN-28", "start:KXZZRUN-29"])
            self.assertNotEqual(fw.quote_call("gap:KXZZRUN-28", self.IT, {})[0], "DON'T QUOTE")
            self.assertEqual(fw.quote_call("gap:KXZZRUN-30", self.IT, {})[0], "DON'T QUOTE")
            self.assertEqual(fw.quote_call("new:KXZZRUN", self.IT, {})[0], "DON'T QUOTE")
        # off the wave list: held again
        self.assertEqual(fw.quote_call("gap:KXZZRUN-28", self.IT, {})[0], "DON'T QUOTE")


class TestQuoteTrials(unittest.TestCase):
    """QUOTE TRIALS (P2, Jack 2026-12-03: "a QUOTE or QUOTE WITH CARE call that
    passes P1 is enrolled at x1. It gets its own loss budget and a 14-day
    readout in the morning email"; "YOUR CALL items come to you as one weekly
    list"). The pass on fakes: Kalshi's series and markets, the bot's
    programs, the dashboard."""
    NOW = datetime(2026, 12, 4, 17, tzinfo=timezone.utc).timestamp()     # Fri 12:00 ET
    SRC = {"KXZQDATED": [{"name": "Zq Agency", "url": "https://zq.gov/"}],
           "KXZQUNDATED": [{"name": "Zq Agency", "url": "https://zq.gov/"}],
           "KXZQLIVE": [{"name": "ESPN", "url": "https://www.espn.com/"}]}
    TICK = {"KXZQDATED": "KXZQDATED-27JAN31-T5", "KXZQUNDATED": "KXZQUNDATED-27-T5",
            "KXZQLIVE": "KXZQLIVE-27JAN31-T5"}
    POOL = {"KXZQDATED": 300.0, "KXZQUNDATED": 200.0, "KXZQLIVE": 100.0}

    def setUp(self):
        import imm_info_risk as ir
        import imm_quote_trials as qtr
        self.ir, self.qtr = ir, qtr
        self.assertNotIn(os.path.join("Documents", "KL"),
                         os.path.abspath(qtr.path(imm.STATUS_DIR)))   # the sandbox's
        now = datetime.fromtimestamp(self.NOW, timezone.utc)
        start, end = now - timedelta(days=3), now + timedelta(days=60)
        self.programs = {t: {"dollars_per_day": self.POOL[s], "start": start, "end": end,
                             "target": 1000.0, "df": 0.5} for s, t in self.TICK.items()}
        # Kalshi's expiration backs each ticker date (a trial quotes only on a
        # corroborated ticker date, a row or a start: the landing review 12/04)
        self.markets = {s: [{"ticker": t, "event_ticker": t.rsplit("-", 1)[0], "status": "active",
                             "open_time": (now - timedelta(days=3)).isoformat(),
                             "close_time": (now + timedelta(days=60)).isoformat(),
                             "expected_expiration_time": "2027-01-31T20:00:00Z",
                             "yes_bid_dollars": "0.40", "yes_ask_dollars": "0.44"}]
                        for s, t in self.TICK.items()}
        self.verdicts = {s: {"v": ir.VERSION, "rules": ir.RULES, "shape": {}, "title": s,
                             "verdict": "open", "kind": "measure",
                             "at": ir._iso(self.NOW - 3600)} for s in self.TICK}
        self.reads = []
        test = self

        class _Client:
            def get(self, path, params=None):
                test.reads.append(path)
                if path.startswith("/series/"):
                    s_ = path[len("/series/"):]
                    return {"series": {"title": s_, "category": "Economics",
                                       "frequency": "monthly",
                                       "settlement_sources": test.SRC.get(s_, [])}}
                if path == "/markets":
                    return {"markets": test.markets.get((params or {}).get("series_ticker"), [])}
                raise AssertionError(path)

        class _Bot:
            resolver = type("R", (), {"resolve": staticmethod(lambda s, e: None)})()

            def fetch_programs(self):
                return test.programs
        self.client, self.bot = _Client(), _Bot()
        self.calls = {}
        for p in (mock.patch.object(fw.imm_info_risk, "load_verdicts", lambda *a, **k: self.verdicts),
                  mock.patch.object(fw, "family_track", lambda D: {}),
                  mock.patch.object(fw, "quote_call",
                                    lambda key, it, track: self.calls.get(key[4:], ("QUOTE", "it would join Zq"))),
                  mock.patch.object(fw, "trial_admits", lambda s_, t: True),
                  mock.patch.object(fw, "log", lambda *a, **k: None),
                  mock.patch.object(imm, "INFO_RISK_HELD", {}),
                  mock.patch.object(imm, "QUOTE_TRIALS", True),
                  mock.patch.object(fw.qtr, "ENABLED", True)):
            p.start()
            self.addCleanup(p.stop)
        self._clean()
        self.addCleanup(self._clean)

    def _clean(self):
        for p in (self.qtr.path(imm.STATUS_DIR),):
            if os.path.exists(p):
                os.remove(p)
        imm.QUOTE_TRIAL_SERIES.clear()
        imm.QUOTE_TRIAL_UNCHECKED.clear()
        imm._quote_trials_state["mtime"] = 0.0
        imm._quote_trials_state["checked_at"] = 0.0

    EMPTY = {"day_fields": ["rew", "pnl", "cr", "cs"], "days": {}, "generated": NOW - 600}

    def _pass(self, state, dry=False, D=None, now=None, na=None, **kw):
        self.dash_reads = 0

        def dash_get():
            self.dash_reads += 1
            return self.EMPTY if D is None else D
        progs = {t: {} for t in self.TICK.values()}
        return fw.trial_pass(self.client, dict(self.POOL if na is None else na), state, dry,
                             dash_get,
                             now_ts=now or self.NOW, progs=progs, make_bot=lambda c: self.bot,
                             **kw)

    def test_a_quote_call_with_a_guarded_market_is_trialled(self):
        state = {}
        on, notes = self._pass(state)
        self.assertEqual(on, {"KXZQDATED"})
        trials = self.qtr.load(imm.STATUS_DIR)
        e = trials["KXZQDATED"]
        self.assertEqual((e["call"], e["state"], e["budget"]), ("QUOTE", "on", self.qtr.LOSS_USD))
        self.assertEqual(e["sources"], ["zq agency https://zq.gov/"])  # what the bot screens on
        self.assertTrue(e["since"].startswith("2026-12-04T17:00"))
        # the bot's own trial screens kept the other two out
        self.assertIn("QUOTE trial not started KXZQUNDATED: none of its paying markets passes "
                      "the trial's realtime screens (1 trial_undated)", notes)
        self.assertIn("QUOTE trial not started KXZQLIVE: none of its paying markets passes the "
                      "trial's realtime screens (1 trial_live_source)", notes)
        self.assertEqual({k: v["call"] for k, v in state["trial_calls"].items()},
                         {"KXZQDATED": "QUOTE", "KXZQUNDATED": "OUT", "KXZQLIVE": "OUT"})
        self.assertEqual(set(imm.QUOTE_TRIAL_SERIES), {"KXZQDATED"})   # the bot's copy, reloaded
        # a day later nothing is asked again before its recall
        n = len(self.reads)
        self.assertEqual(self._pass(state, now=self.NOW + 3600)[0], {"KXZQDATED"})
        self.assertEqual(len(self.reads), n)

    def test_an_unreadable_trial_file_changes_nothing(self):
        # the landing review (12/04): read as empty, this run's save would write
        # over every trial's record
        p = self.qtr.path(imm.STATUS_DIR)
        with open(p, "w", encoding="utf-8") as f:
            f.write('{"series": [1, 2]}')
        on, notes = self._pass({})
        self.assertEqual(on, set())
        self.assertTrue(any("will not read" in n for n in notes), notes)
        with open(p, encoding="utf-8") as f:
            self.assertEqual(f.read(), '{"series": [1, 2]}')

    def test_a_stale_dashboard_checks_no_budget_and_a_day_unchecked_pauses(self):
        self.qtr.save(imm.STATUS_DIR, {"KXZQDATED": {
            "call": "QUOTE", "since": "2026-12-01T17:00:00+00:00", "budget": 100.0,
            "state": "on", "title": "Zq"}})
        state = {"trial_budget_at": self.NOW - 30 * 3600}
        stale = dict(self.EMPTY, generated=self.NOW - 5 * 3600)
        on, notes = self._pass(state, D=stale, na={})
        self.assertTrue(any("5.0h old" in n for n in notes), notes)
        e = self.qtr.load(imm.STATUS_DIR)["KXZQDATED"]
        self.assertEqual(e["state"], "paused")             # 30h unchecked > 24h
        self.assertEqual(on, set())
        # a fresh dashboard checks it again: back on its budget
        on, notes = self._pass(state, na={})
        self.assertEqual(self.qtr.load(imm.STATUS_DIR)["KXZQDATED"]["state"], "on")
        self.assertIn("QUOTE trial resumed KXZQDATED: its budget is checked again", notes)
        self.assertEqual(state["trial_budget_at"], self.NOW)

    def test_a_failed_budget_check_still_pauses(self):
        # r3 2026-12-05: a raise in the budget check skipped the pause after
        # it, and the trials quoted unchecked with no end
        self.qtr.save(imm.STATUS_DIR, {"KXZQDATED": {
            "call": "QUOTE", "since": "2026-12-01T17:00:00+00:00", "budget": 100.0,
            "state": "on", "title": "Zq"}})
        state = {"trial_budget_at": self.NOW - 30 * 3600}

        def boom(*a, **k):
            raise ValueError("a day row that is no number")
        with mock.patch.object(self.qtr, "budget_stops", boom):
            on, notes = self._pass(state, na={})
        self.assertTrue(any("the budget check failed" in n for n in notes), notes)
        self.assertEqual(self.qtr.load(imm.STATUS_DIR)["KXZQDATED"]["state"], "paused")
        self.assertEqual(state["trial_budget_at"], self.NOW - 30 * 3600)   # not checked
        self.assertEqual(on, set())

    OLD_ON = {"call": "QUOTE", "since": "2026-12-01T17:00:00+00:00", "budget": 100.0,
              "state": "on", "title": "Zq"}

    def test_a_check_goes_on_file_and_into_state_once_saved(self):
        # r4 2026-12-05: the bot reads the check off the file (its own
        # QUOTE_TRIAL_UNCHECKED_MAX_H), and state took the check before the
        # save: a failed save left a check the bot could not see
        self.qtr.save(imm.STATUS_DIR, {"KXZQDATED": dict(self.OLD_ON)})
        self.assertEqual(self.qtr.checked_at(imm.STATUS_DIR), 0.0)
        state = {"trial_budget_at": self.NOW - 3 * 3600}

        def no_disk(*a, **k):
            raise OSError("disk full")
        with mock.patch.object(self.qtr, "save", no_disk):
            with self.assertRaises(OSError):
                self._pass(state, na={})
        self.assertEqual(state["trial_budget_at"], self.NOW - 3 * 3600)    # not saved: not checked
        self._pass(state, na={})
        self.assertEqual(state["trial_budget_at"], self.NOW)
        self.assertEqual(self.qtr.checked_at(imm.STATUS_DIR), self.NOW)    # what the bot reads
        self.assertEqual(imm._quote_trials_state["checked_at"], self.NOW)  # ... and has read

    def test_a_save_with_no_check_keeps_the_last_one_on_file(self):
        self.qtr.save(imm.STATUS_DIR, {"KXZQDATED": dict(self.OLD_ON)},
                      checked=self.NOW - 30 * 3600)
        state = {"trial_budget_at": self.NOW - 30 * 3600}
        stale = dict(self.EMPTY, generated=self.NOW - 5 * 3600)
        self._pass(state, D=stale, na={})                               # no check: paused
        self.assertEqual(self.qtr.load(imm.STATUS_DIR)["KXZQDATED"]["state"], "paused")
        self.assertEqual(self.qtr.checked_at(imm.STATUS_DIR), self.NOW - 30 * 3600)

    def test_a_lost_state_takes_the_files_check(self):
        self.qtr.save(imm.STATUS_DIR, {"KXZQDATED": dict(self.OLD_ON)}, checked=self.NOW - 3600)
        on, notes = self._pass({}, na={})                               # state lost
        self.assertEqual(self.dash_reads, 0)                            # checked 1h ago: not due
        self.assertEqual(on, {"KXZQDATED"})                             # and not paused
        self.assertEqual(self.qtr.load(imm.STATUS_DIR)["KXZQDATED"]["state"], "on")

    def test_budget_only_checks_and_calls_nothing(self):
        # what a run whose audit failed does (main)
        self.qtr.save(imm.STATUS_DIR, {"KXZQDATED": dict(self.OLD_ON)})
        calls = {"KXZQOTHER": {"call": "OUT", "at": self.NOW - 3600}}
        state = {"trial_budget_at": self.NOW - 3 * 3600, "trial_calls": dict(calls),
                 "trial_meta": {"KXZQOTHER": {"at": self.NOW}}}
        on, notes = self._pass(state, na={}, budget_only=True)
        self.assertEqual(on, {"KXZQDATED"})
        self.assertEqual(state["trial_budget_at"], self.NOW)              # checked
        self.assertEqual(state["trial_calls"], calls)                     # nothing pruned
        self.assertIn("KXZQOTHER", state["trial_meta"])
        self.assertEqual(self.reads, [])                                  # nothing asked
        # ... and with a pool to call, still no call
        state = {"trial_budget_at": self.NOW}
        on, notes = self._pass(state, budget_only=True)
        self.assertEqual(self.reads, [])
        self.assertFalse(state.get("trial_calls"))

    def test_a_failed_audit_still_checks_the_budgets(self):
        # r4 2026-12-05: the trial pass ran only after the audit read
        seen = []

        def tp(client, na, state, dry, dash_get, **kw):
            seen.append((dict(na), kw.get("budget_only", False), dry))
            return set(), []

        def no_audit(client, progs):
            raise RuntimeError("Kalshi down")
        flags = ["--dry", "--no-enroll", "--no-date", "--no-research", "--no-model",
                 "--no-calendar", "--no-size-test", "--no-ca-settled"]
        with mock.patch.object(fw.ieo, "build_client", lambda: self.client), \
                mock.patch.object(fw.ifa, "fetch_active_programs", lambda c: {}), \
                mock.patch.object(fw, "fetch_upcoming", lambda c: []), \
                mock.patch.object(fw, "load_event_map", lambda c, p, s: 0), \
                mock.patch.object(fw, "trial_pass", tp), \
                mock.patch.object(fw, "info_risk_weekly", lambda *a: False), \
                mock.patch.object(fw, "load_dashboard", lambda: None):
            with mock.patch.object(fw.ifa, "run_audit", no_audit):
                self.assertEqual(fw.main(flags), 0)
            self.assertEqual(seen, [({}, True, True)])
            # an audit that reads: the full pass once, whatever fails after it
            seen.clear()
            with mock.patch.object(fw.ifa, "run_audit",
                                   lambda c, p: {"not_allowed": {"KXZQDATED": 1.0}}), \
                    mock.patch.object(fw, "gap_items", mock.Mock(side_effect=RuntimeError("x"))):
                self.assertEqual(fw.main(flags), 0)
            self.assertEqual(seen, [({"KXZQDATED": 1.0}, False, True)])

    def test_a_stale_dashboard_starts_no_trial(self):
        # r3 2026-12-05: new calls went ahead while no budget could be checked
        state = {}
        on, notes = self._pass(state, D=dict(self.EMPTY, generated=self.NOW - 5 * 3600))
        self.assertEqual(on, set())
        self.assertIn("! QUOTE trials: the dashboard is 5.0h old, no calls this run", notes)
        self.assertEqual(self.qtr.load(imm.STATUS_DIR), {})
        self.assertFalse(state.get("trial_calls"))

    def test_the_off_file_stops_every_trial_pass(self):
        off = os.path.join(imm.STATUS_DIR, imm.QUOTE_TRIALS_OFF_NAME)
        with open(off, "w", encoding="utf-8") as f:
            f.write("off")
        self.addCleanup(os.remove, off)
        with mock.patch.object(imm, "OFF_FILE_TTL_S", 0.0):
            self.assertEqual(self._pass({}), (set(), []))
        self.assertEqual(self.reads, [])                 # nothing asked of Kalshi

    def test_a_series_another_guard_set_would_take_is_not_trialled(self):
        with mock.patch.object(imm, "trial_guard_conflict",
                               lambda s_: "KXSUEZWEEKLY" if s_ == "KXZQDATED" else None):
            on, notes = self._pass({})
        self.assertEqual(on, set())
        self.assertTrue(any(n.startswith("QUOTE trial not started KXZQDATED: another guard set "
                                         "would take it (KXSUEZWEEKLY)") for n in notes), notes)

    def test_a_series_the_bot_quoted_before_is_not_trialled(self):
        # no rule admits it now because a decision took it out (KXEIACRUDEW,
        # cut by Jack 11/19): a trial does not undo it
        D = {"day_fields": ["rew", "pnl", "rest"], "generated": self.NOW - 600,
             "days": {"2026-11-18": {"m": {"KXZQDATED-26NOV18-T5": [0.4, 0.0, 6.0]}}}}
        state = {}
        on, notes = self._pass(state, D=D, na={"KXZQDATED": 300.0})
        self.assertEqual(on, set())
        self.assertEqual(state["trial_calls"]["KXZQDATED"]["call"], "OUT")
        self.assertIn("QUOTE trial not started KXZQDATED: the bot quoted it before (to "
                      "2026-11-18) and no rule admits it now: a decision took it out, which "
                      "this does not undo", notes)
        self.assertFalse(os.path.exists(self.qtr.path(imm.STATUS_DIR)))

    def test_dry_writes_nothing(self):
        on, _notes = self._pass({}, dry=True)
        self.assertEqual(on, {"KXZQDATED"})                  # what it would trial
        self.assertFalse(os.path.exists(self.qtr.path(imm.STATUS_DIR)))
        self.assertEqual(imm.QUOTE_TRIAL_SERIES, {})

    def test_the_cap_counts_the_trials_inside_their_read(self):
        old = dict(call="QUOTE", why="x", title="x", category="Economics", budget=100.0,
                   sources=[], state="on")
        with mock.patch.object(fw, "TRIAL_MAX_ON", 1):
            self.qtr.save(imm.STATUS_DIR, {"KXZQOLD": dict(old, since="2026-12-01T15:00:00+00:00")})
            on, notes = self._pass({"trial_budget_at": self.NOW})   # budgets read just now
            self.assertEqual(on, {"KXZQOLD"})
            self.assertIn("QUOTE trials: 1 inside their 14-day read (max 1); 3 series wait to "
                          "be called", notes)
            self.assertEqual(self.dash_reads, 0)                 # nothing called, nothing read
            # past its read it keeps quoting, and its slot goes to the biggest pool
            self.qtr.save(imm.STATUS_DIR, {"KXZQOLD": dict(old, since="2026-11-15T15:00:00+00:00")})
            state = {"trial_budget_at": self.NOW}
            on, notes = self._pass(state)
            self.assertEqual(on, {"KXZQOLD", "KXZQDATED"})
            self.assertIn("QUOTE trials: 1 inside their read; the rest wait", notes)
            self.assertEqual(set(state["trial_calls"]), {"KXZQDATED"})   # the rest: not called

    def test_the_budget_stops_a_trial(self):
        self.qtr.save(imm.STATUS_DIR, {"KXZQOLD": dict(
            call="QUOTE", why="x", title="x", category="Economics", budget=100.0, sources=[],
            state="on", since="2026-12-01T15:00:00+00:00")})
        D = {"day_fields": ["rew", "pnl", "cr", "cs"], "generated": self.NOW - 600,
             "days": {"2026-12-02": {"m": {"KXZQOLD-27JAN31-T5": [2.0, -103.0, 0, 0]}}}}
        state = {}
        on, notes = self._pass(state, D=D, na={})
        self.assertEqual(on, set())
        self.assertEqual(self.qtr.load(imm.STATUS_DIR)["KXZQOLD"]["state"], "stopped")
        self.assertIn("QUOTE trial stopped KXZQOLD: lost $101.00 since 2026-12-01 (budget $100)",
                      notes)
        self.assertEqual(state["trial_budget_at"], self.NOW)
        # never re-enrolled by itself, however much its programs pay
        self.assertEqual(self._pass(state, D=D, na={"KXZQOLD": 500.0})[0], set())
        self.assertNotIn("KXZQOLD", state["trial_calls"])

    def test_a_trial_needs_p1s_current_read(self):
        # read under other rules: read now, and held -- DON'T QUOTE
        self.verdicts["KXZQDATED"] = dict(self.verdicts["KXZQDATED"], rules="0123456789ab")
        held = dict(self.verdicts["KXZQUNDATED"], verdict="hold", kind="a company's or an "
                    "artist's call", word="raise the price of", rules=self.ir.RULES)
        sweeps = []

        def run_sweep(client, series, dry, log):
            sweeps.append((list(series), dry))
            return {series[0]: dict(held)}, [series[0]], []
        with mock.patch.object(fw.imm_info_risk, "run_sweep", run_sweep):
            state = {}
            on, notes = self._pass(state, na={"KXZQDATED": 300.0})
        self.assertEqual(sweeps, [(["KXZQDATED"], False)])
        self.assertEqual(on, set())
        self.assertEqual(state["trial_calls"]["KXZQDATED"]["call"], "DON'T QUOTE")
        self.assertIn("KXZQDATED", imm.INFO_RISK_HELD)
        # a read that fails: not called, asked again next run
        imm.INFO_RISK_HELD.clear()
        self.verdicts["KXZQDATED"] = dict(self.verdicts["KXZQDATED"], rules="0123456789ab")

        def broken(client, series, dry, log):
            raise RuntimeError("Kalshi down")
        with mock.patch.object(fw.imm_info_risk, "run_sweep", broken):
            state = {}
            self.assertEqual(self._pass(state, na={"KXZQDATED": 300.0})[0], set())
        self.assertNotIn("KXZQDATED", state.get("trial_calls", {}))

    def test_as_trial_puts_the_bot_back(self):
        before = (dict(imm.QUOTE_TRIAL_SERIES), "KXZQDATED" in imm.SERIES_OVERRIDES)
        with fw.as_trial("KXZQDATED", {"state": "on", "sources": []}):
            self.assertTrue(imm.quote_trial_series("KXZQDATED"))
            imm.ensure_family_override("KXZQDATED")
            self.assertIn("KXZQDATED", imm.SERIES_OVERRIDES)
        self.assertEqual((dict(imm.QUOTE_TRIAL_SERIES), "KXZQDATED" in imm.SERIES_OVERRIDES),
                         before)


class TestYourCallsWeekly(unittest.TestCase):
    """P2: "What stays yours: YOUR CALL items come to you as one weekly list"."""
    NOW = datetime(2026, 12, 4, 17, tzinfo=timezone.utc).timestamp()

    def test_a_new_familys_your_call_waits_for_monday(self):
        due = [("new:KXZQMINE", {"title": "Zq mine", "est": 3.0}, 0.0),
               ("new:KXZQWX", {"title": "Zq rain", "always": True}, 0.0),
               ("new:KXZQTRIAL", {"title": "Zq trial"}, 0.0),
               ("gap:KXZQGAP-27", {"title": "a gap"}, 0.0)]
        state = {}
        with mock.patch.object(fw, "quote_call", lambda key, it, track: ("YOUR CALL", "no record")):
            keep, notes = fw.park_new_calls(due, {"KXZQTRIAL"}, {}, state, now_ts=self.NOW)
            self.assertEqual([k for k, _it, _d in keep], ["new:KXZQWX", "gap:KXZQGAP-27"])
            self.assertEqual(list(state["your_calls"]), ["KXZQMINE"])
            self.assertIn("KXZQTRIAL: on a QUOTE trial, not emailed (its card is in the 7am "
                          "email)", notes)
            # no family records read: nothing parked as YOUR CALL
            state2 = {}
            keep, _n = fw.park_new_calls(due, set(), {}, state2, calls_ok=False, now_ts=self.NOW)
            self.assertEqual(state2["your_calls"], {})
            self.assertEqual(len(keep), 4)
        text = fw.your_calls_text({"KXZQB": {"title": "B", "why": "no record"},
                                   "KXZQA": {"title": "A", "why": "a one-off"}},
                                  {"KXZQA": 40.0})
        self.assertIn("YOUR CALL (2): new paying families", text)
        self.assertLess(text.index("KXZQA: A -- a one-off; programs pay $40/day"),
                        text.index("KXZQB: B -- no record; no program running now"))

    def test_the_monday_list_carries_them_and_clears_them(self):
        sent, htmls = [], []

        class _Alerter:
            def __init__(self, *a, **k):
                pass

            def send_message(self, body, subject, html=None):
                sent.append((subject, body))
                htmls.append(html)
                return True
        monday = datetime(2026, 12, 7, 12, 30, tzinfo=timezone.utc).timestamp()
        state = {"your_calls": {"KXZQMINE": {"title": "Zq mine", "why": "no record"}}}
        with mock.patch.object(fw.imm_info_risk, "load_verdicts", lambda *a, **k: {}), \
                mock.patch.object(fw.imm_info_risk, "load_keeps", lambda *a, **k: {}), \
                mock.patch.object(fw.imm_info_risk, "pools_per_day", lambda p: {}), \
                mock.patch.object(imm, "Alerter", _Alerter), \
                mock.patch.object(fw, "log", lambda *a, **k: None):
            subject = fw.info_risk_weekly({}, state, False, monday)
        self.assertTrue(subject.endswith("; YOUR CALL 1"))
        self.assertIn("- KXZQMINE: Zq mine -- no record; no program running now", sent[0][1])
        self.assertIn("Your call: new paying families", htmls[0])          # the HTML part's table
        self.assertIn("<b>KXZQMINE</b>", htmls[0])
        self.assertEqual(state["your_calls"], {})

    # what the 12/28 list asked about though Jack had enrolled it: three named
    # events (12/22) and the data center family (12/26)
    ENROLLED = {"KXMPOXCOUNT": "KXMPOXCOUNT-28JAN01-A40", "KXTBCOUNT": "KXTBCOUNT-28JAN01-A8000",
                "KXCYCLOCOUNT": "KXCYCLOCOUNT-28JAN01-A1000",
                "KXMXDATACENTERS": "KXMXDATACENTERS-27DEC31-T90"}

    def _monday(self, yc, waves=()):
        """(subject, body, html, logs, state) of a Monday list with `yc` parked."""
        sent, logs = [], []

        class _Alerter:
            def __init__(self, *a, **k):
                pass

            def send_message(self, body, subject, html=None):
                sent.append((body, html))
                return True
        state = {"your_calls": yc}
        monday = datetime(2026, 12, 28, 12, 20, tzinfo=timezone.utc).timestamp()
        with mock.patch.object(fw.imm_info_risk, "load_verdicts", lambda *a, **k: {}),                 mock.patch.object(fw.imm_info_risk, "load_keeps", lambda *a, **k: {}),                 mock.patch.object(fw.imm_info_risk, "pools_per_day", lambda p: {}),                 mock.patch.object(fw, "wave_listed_series", lambda *a: set(waves)),                 mock.patch.object(imm, "Alerter", _Alerter),                 mock.patch.object(fw, "log", logs.append):
            subject = fw.info_risk_weekly({}, state, False, monday)
        return subject, sent[0][0], sent[0][1], logs, state

    def test_a_call_enrolled_before_monday_leaves_the_list(self):
        # Jack 2026-12-28: "why does mpox, tv cases, mx data centers not
        # quote? I thought those shapes were enrolled"
        yc = {s: {"title": s, "why": "a one-off", "markets": [t]} for s, t in self.ENROLLED.items()}
        yc["KXZQMINE"] = {"title": "Zq mine", "why": "no record", "markets": ["KXZQMINE-27-A"]}
        subject, body, html, logs, state = self._monday(yc)
        self.assertTrue(subject.endswith("; YOUR CALL 1"), subject)
        self.assertIn("- KXZQMINE: Zq mine", body)
        for s in self.ENROLLED:
            self.assertNotIn(s, body)
            self.assertNotIn(s, html)
        self.assertIn("[WATCH] YOUR CALL: 4 enrolled since first seen, left off the Monday list: "
                      "KXCYCLOCOUNT, KXMPOXCOUNT, KXMXDATACENTERS, KXTBCOUNT", logs)
        self.assertEqual(state["your_calls"], {})
        # every one of them enrolled: no YOUR CALL section at all
        yc.pop("KXZQMINE")
        subject, body, html, _logs, _state = self._monday(yc)
        self.assertNotIn("YOUR CALL", subject + body)
        self.assertNotIn("Your call: new paying families", html)

    def test_a_call_the_gate_now_holds_leaves_the_list(self):
        # Jack 2026-12-28: "Yes on all 3", to "Block both snap elections?" --
        # KXSNAPELECTIONGRC was parked at 16:21Z that day, before its hold
        yc = {s: {"title": s, "why": "no record", "markets": [f"{s}-27-A"]}
              for s in ("KXSNAPELECTIONGRC", "KXZQMINE")}
        held = {"KXSNAPELECTIONGRC": {"verdict": "hold", "kind": "calling an election"}}
        with mock.patch.dict(imm.INFO_RISK_HELD, held), \
                mock.patch.object(imm, "INFO_RISK_GATE", True):
            subject, body, html, logs, state = self._monday(dict(yc))
        self.assertTrue(subject.endswith("; YOUR CALL 1"), subject)
        self.assertIn("- KXZQMINE: KXZQMINE", body)
        self.assertNotIn("KXSNAPELECTIONGRC", body + html)
        self.assertIn("[WATCH] YOUR CALL: KXSNAPELECTIONGRC is held by the info-risk gate since "
                      "first seen, left off the YOUR CALL list", logs)
        self.assertEqual(state["your_calls"], {})
        # one Jack kept is still his call, not the gate's
        with mock.patch.dict(imm.INFO_RISK_HELD, held), \
                mock.patch.object(imm, "INFO_RISK_KEEP", {"KXSNAPELECTIONGRC": {}}), \
                mock.patch.object(imm, "INFO_RISK_GATE", True):
            self.assertIn("KXSNAPELECTIONGRC", fw.open_calls(yc)[0])

    def test_a_series_stays_while_one_of_its_events_is_not_enrolled(self):
        # a named event enrolls that event alone
        both = {"markets": ["KXMPOXCOUNT-28JAN01-A40", "KXMPOXCOUNT-31JAN01-A40"]}
        with mock.patch.object(fw, "wave_listed_series", lambda *a: set()):
            self.assertTrue(fw.enrolled_since("KXMPOXCOUNT", {"markets": both["markets"][:1]}))
            self.assertFalse(fw.enrolled_since("KXMPOXCOUNT", both))
            # an item parked before its markets were kept is read by its series
            self.assertFalse(fw.enrolled_since("KXMPOXCOUNT", {}))
            self.assertTrue(fw.enrolled_since("KXMXDATACENTERS", {}))

    def test_a_news_stand_down_is_still_enrolled_and_a_block_is_not(self):
        e = {"markets": [self.ENROLLED["KXMPOXCOUNT"]]}
        with mock.patch.object(fw, "wave_listed_series", lambda *a: {"KXZQWAVE"}):
            with mock.patch.object(imm, "named_event_news_out", lambda *a, **k: {"why": "news"}):
                self.assertFalse(imm.IncentiveMarketMaker._allowed(e["markets"][0]))
                self.assertTrue(fw.enrolled_since("KXMPOXCOUNT", e))
            wave = {"markets": ["KXZQWAVE-27-A"]}
            self.assertTrue(fw.enrolled_since("KXZQWAVE", wave))
            with mock.patch.object(imm.IncentiveMarketMaker, "_blocked", staticmethod(lambda t: True)):
                self.assertFalse(fw.enrolled_since("KXMPOXCOUNT", e))
                self.assertFalse(fw.enrolled_since("KXZQWAVE", wave))

    def test_a_call_that_cannot_be_checked_stays_on_the_list(self):
        def boom(*a):
            raise RuntimeError("no file")
        with mock.patch.object(fw, "enrolled_since", boom):
            subject, body, _html, logs, _state = self._monday(
                {"KXMPOXCOUNT": {"title": "mpox", "why": "a one-off", "markets": []}})
        self.assertTrue(subject.endswith("; YOUR CALL 1"), subject)
        self.assertIn("- KXMPOXCOUNT: mpox", body)
        self.assertTrue(any("kept as YOUR CALL" in x for x in logs), logs)

    def test_a_new_familys_item_keeps_a_market_of_each_event_it_is_about(self):
        prog = {"period_reward": 1000000, "start_date": "2026-12-01T00:00:00Z",
                "end_date": "2026-12-11T00:00:00Z"}
        progs = {t: prog for t in ("KXZQMINE-27-A", "KXZQMINE-27-B", "KXZQMINE-28-A",
                                   "KXZQOTHER-27-A", "KXMPOXCOUNT-28JAN01-A40",
                                   "KXMPOXCOUNT-31JAN01-A40")}
        items = fw.gap_items(progs, {}, {"KXZQMINE": 30.0, "KXMPOXCOUNT": 10.0}, set())
        self.assertEqual(items["new:KXZQMINE"]["markets"], ["KXZQMINE-27-A", "KXZQMINE-28-A"])
        # the event already enrolled is not what the item asks about
        self.assertEqual(items["new:KXMPOXCOUNT"]["markets"], ["KXMPOXCOUNT-31JAN01-A40"])
        state = {}
        with mock.patch.object(fw, "quote_call", lambda key, it, track: ("YOUR CALL", "no record")):
            fw.park_new_calls([("new:KXZQMINE", items["new:KXZQMINE"], 0.0)], set(), {}, state,
                              now_ts=self.NOW)
        self.assertEqual(state["your_calls"]["KXZQMINE"]["markets"],
                         ["KXZQMINE-27-A", "KXZQMINE-28-A"])

    def test_a_page_that_fails_to_build_sends_the_text(self):
        sent = []

        class _Alerter:
            def __init__(self, *a, **k):
                pass

            def send_message(self, body, subject, html=None):
                sent.append((subject, html))
                return True

        def boom(*a, **k):
            raise ValueError("bad page")
        monday = datetime(2026, 12, 7, 12, 30, tzinfo=timezone.utc).timestamp()
        logs = []
        with mock.patch.object(fw.imm_info_risk, "load_verdicts", lambda *a, **k: {}), \
                mock.patch.object(fw.imm_info_risk, "load_keeps", lambda *a, **k: {}), \
                mock.patch.object(fw.imm_info_risk, "pools_per_day", lambda p: {}), \
                mock.patch.object(fw.imm_info_risk, "weekly_html", boom), \
                mock.patch.object(imm, "Alerter", _Alerter), \
                mock.patch.object(fw, "log", logs.append):
            subject = fw.info_risk_weekly({}, {}, False, monday)
        self.assertTrue(subject)
        self.assertEqual(sent, [(subject, None)])                          # text only, still sent
        self.assertTrue(any("HTML not built" in x for x in logs), logs)


class TestCryptoBotsOwnMarkets(unittest.TestCase):
    """Jack 2027-01-02, "fix the IMM watch email too": the watch listed KXBTCMINY and
    KXBTCMAXY as not quoted while the yearly Bitcoin bot quoted them."""
    NOW = datetime(2027, 1, 2, 10, 30, tzinfo=timezone.utc).timestamp()
    MAXY, MINY = "KXBTCMAXY-BTC-27DEC31", "KXBTCMINY-BTC-27DEC31"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for d in fw.CRYPTO_FLEET_DIRS:
            os.makedirs(os.path.join(self.tmp.name, d))

    def _status(self, folder, name, age_min=1.0, **kw):
        at = datetime.fromtimestamp(self.NOW - age_min * 60, timezone.utc)
        st = {"market": name, "mode": "LIVE", "updated_at": at.strftime("%Y-%m-%dT%H:%M:%SZ"), **kw}
        with open(os.path.join(self.tmp.name, folder, f"status_{name}.json"), "w", encoding="utf-8") as f:
            json.dump(st, f)

    def _yearly(self, events=(MAXY, MINY), **kw):
        self._status("crypto-annual", "BTC", event=events[0] if events else "",
                     series=["KXBTCMAXY", "KXBTCMINY", "KXBTCY"],
                     events=[{"ticker": e} for e in events], **kw)

    def _items(self, **extra):
        out = {f"new:{e.split('-')[0]}": {"est": 10.0, "fix": "your call", "markets": [f"{e}-52500"], **extra}
               for e in (self.MAXY, self.MINY)}
        out["new:KXZQOTHER"] = {"est": 9.0, "markets": ["KXZQOTHER-27-A"]}
        return out

    def _drop(self, items):
        return sorted(fw.drop_crypto_fleet(items, self.NOW, fw.crypto_fleet_bots(self.NOW, self.tmp.name)))

    def test_what_a_live_crypto_bot_quotes_is_not_an_item(self):
        self._yearly()
        items = self._items()
        self.assertEqual(self._drop(items), ["new:KXBTCMAXY", "new:KXBTCMINY"])
        self.assertEqual(list(items), ["new:KXZQOTHER"])

    def test_the_monthly_and_weekly_bots_count_too(self):
        # the monthly status names its event only, the weekly one its series as a string
        self._status("crypto-touch", "ETH-MIN", event="KXETHMINMON-ETH-27JAN31")
        self._status("crypto-updown", "XRP", event="KXXRPD-27JAN0817", series="KXXRPD",
                     events=[{"ticker": "KXXRPD-27JAN0817"}])
        items = {"new:KXETHMINMON": {"markets": ["KXETHMINMON-ETH-27JAN31-150000"]},
                 "new:KXXRPD": {"markets": ["KXXRPD-27JAN0817-T1.4999"]}}
        self.assertEqual(self._drop(items), ["new:KXETHMINMON", "new:KXXRPD"])

    def test_a_bot_that_is_down_keeps_the_item_and_says_so(self):
        for kw in ({"age_min": 45.0}, {"mode": "DRY"}):
            with self.subTest(**kw):
                self._yearly(**kw)
                items = self._items()
                self.assertEqual(self._drop(items), [])
                call, why = fw.quote_call("new:KXBTCMAXY", items["new:KXBTCMAXY"], {})
                self.assertEqual(call, "FIX, THEN QUOTE")
                self.assertIn("the crypto annual BTC bot quotes this series, and it is not running", why)

    def test_a_bot_not_on_the_paying_event_keeps_the_item(self):
        self._yearly(events=(self.MINY,))
        items = self._items()
        self.assertEqual(self._drop(items), ["new:KXBTCMINY"])
        call, why = fw.quote_call("new:KXBTCMAXY", items["new:KXBTCMAXY"], {})
        self.assertEqual(call, "FIX, THEN QUOTE")
        self.assertIn(f"is not on {self.MAXY}", why)

    def test_programs_still_to_start_wait_for_the_bot_to_roll(self):
        self._yearly(events=(), idle_reason="no open annual event")
        self.assertEqual(self._drop(self._items(upcoming_start=self.NOW + 3600)),
                         ["new:KXBTCMAXY", "new:KXBTCMINY"])
        self.assertEqual(self._drop(self._items(upcoming_start=self.NOW - 3600)), [])   # started: dark

    def test_a_series_no_crypto_bot_runs_is_as_before(self):
        items = {"new:KXBTCMAXW": {"markets": ["KXBTCMAXW-27JAN08-50000"]}}
        self._yearly()
        self.assertEqual(self._drop(items), [])
        self.assertEqual(fw.quote_call("new:KXBTCMAXW", items["new:KXBTCMAXW"], {})[0], "DON'T QUOTE")

    def test_the_off_switch_and_an_unreadable_status(self):
        self._yearly()
        with mock.patch.object(fw, "CRYPTO_FLEET_CHECK", False):
            self.assertEqual(self._drop(self._items()), [])
        with open(os.path.join(self.tmp.name, "crypto-annual", "status_BTC.json"), "w") as f:
            f.write("{half")
        self.assertEqual(self._drop(self._items()), [])


class TestOwnerSeesTheBotsOwnBlock(unittest.TestCase):

    def test_a_pattern_blocked_series_is_kept_out(self):
        # KXCPI is .*CPI.*: the bot's pattern keeps it out, so the watch's
        # call does too (the QUOTE trials' dry run called it QUOTE, 12/04)
        self.assertTrue(imm.IncentiveMarketMaker._blocked("KXCPIZQ-X"))
        self.assertFalse(imm.series_blocklisted("KXCPIZQ"))
        self.assertEqual(fw.owner_of("KXCPIZQ"), ("blocklisted in incentive_mm.py", False))
        self.assertEqual(fw.owner_of("KXZQNOTHING"), ("", False))
