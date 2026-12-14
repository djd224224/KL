#!/usr/bin/env python3
"""The 12/04 landing review of P1-P6 (Jack: "check to be very careful everything (P1,2,3,4,6)
doesnt break any existing processes that will result in irreversible damage or stall quoting or
cause inaccurate quoting"): the bot-side fixes, each tested on the failure it closes.

Run: python -m unittest test_imm_landing_review
"""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import json                                                          # noqa: E402
import os                                                            # noqa: E402
import shutil                                                        # noqa: E402
import tempfile                                                      # noqa: E402
import time                                                          # noqa: E402
import unittest                                                      # noqa: E402
from datetime import datetime, timezone                              # noqa: E402
from types import SimpleNamespace                                    # noqa: E402
from unittest import mock                                            # noqa: E402

import incentive_mm as imm                                           # noqa: E402
imm_test_sandbox.install(imm)

QUIET = mock.patch.object(imm, "log", lambda *a, **k: None)


class _Dir(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        p = mock.patch.object(imm, "STATUS_DIR", self.d)
        p.start()
        self.addCleanup(p.stop)

    def put(self, name, raw):
        p = os.path.join(self.d, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(raw)
        return p


class TestHandFilesNeverRaise(_Dir):
    """r4 2026-12-05: hand-written values the parsers did not catch -- an int
    past a float in size_ceilings.json / size_steps.json (OverflowError), a
    number among a trial's sources (TypeError in sources_are_live, in
    _screen) -- read as none, never a raise in the quoting loop."""

    def test_size_files(self):
        big = "9" * 400
        ceil = self.put("ceil.json", '{"ceilings": {"KXZBIG": {"size": %s, "event": %s}}}'
                        % (big, big))
        steps = self.put("steps.json", '{"families": {"KXZBIG": {"mult": %s}}}' % big)
        fresh = {"mtime": None, "checked": float("-inf"), "data": {}}
        with mock.patch.object(imm, "SIZE_CEILINGS_FILE", ceil), \
                mock.patch.object(imm, "SIZE_STEPS_FILE", steps), \
                mock.patch.object(imm, "SIZE_STEPS", True), \
                mock.patch.dict(imm._size_ceilings, fresh), \
                mock.patch.dict(imm._size_steps, dict(fresh)), QUIET:
            self.assertIsNone(imm.size_ceiling("KXZBIG", "size"))
            self.assertIsNone(imm.size_ceiling("KXZBIG", "event"))
            self.assertEqual(imm.size_step_mult("KXZBIG"), 1.0)
            self.assertEqual(imm.event_room_ceiling("KXZBIG"), imm.EVENT_ROOM_CEILING)

    def test_a_ceilings_file_that_never_read_raises_no_room(self):
        # r4 2026-12-05: unreadable at a start, every family's room went to
        # EVENT_ROOM_CEILING (5,000) -- what a ceiling of 0 in it was there to stop
        p = self.put("ceil.json", "{not json")
        fresh = {"mtime": None, "checked": float("-inf"), "data": {}}
        t = [time.time()]

        def put(raw):
            self.put("ceil.json", raw)
            t[0] += 10
            os.utime(p, (t[0], t[0]))                            # a new mtime each write
        with mock.patch.object(imm, "SIZE_CEILINGS_FILE", p),                 mock.patch.dict(imm._size_ceilings, fresh),                 mock.patch.object(imm, "HOT_FILE_CHECK_SECS", 0.0), QUIET:
            self.assertEqual(imm.event_room_ceiling("KXZANY"), 0.0)
            put('{"ceilings": {"KXZOWN": {"event": 1234}}}')          # it reads
            self.assertEqual(imm.event_room_ceiling("KXZOWN"), 1234.0)
            self.assertEqual(imm.event_room_ceiling("KXZANY"), imm.EVENT_ROOM_CEILING)
            put("{not json")                                          # broken after a good read
            self.assertEqual(imm.event_room_ceiling("KXZOWN"), 1234.0)  # the last good read
            self.assertEqual(imm.event_room_ceiling("KXZANY"), imm.EVENT_ROOM_CEILING)
            os.remove(p)                                              # gone: no ceiling set
            self.assertEqual(imm.event_room_ceiling("KXZOWN"), imm.EVENT_ROOM_CEILING)
            put("[1]")                                                # back, broken: no rise
            self.assertEqual(imm.event_room_ceiling("KXZANY"), 0.0)

    def test_a_number_among_a_trials_sources(self):
        meta = SimpleNamespace(series="KXZSRC", ticker="KXZSRC-27JAN31-T5",
                               cutoff=datetime(2027, 1, 31, 5, tzinfo=timezone.utc),
                               cutoff_src="row")
        for bad in ([7], ["kalshi https://kalshi.com/", None], [{"url": "x"}]):
            self.assertEqual(imm.quote_trial_screen(meta, {"state": "on", "sources": bad}),
                             "trial_sources_unknown", bad)


class TestReadersKnowEveryTrialReason(unittest.TestCase):
    """r4 2026-12-05: trial_unbuffered (the 12/04 landing review's screen) was
    missing from all four readers, so a trial market out on it read as
    quotable in the gap scan and the unquoted list, and with no words in the
    dark list. Every trial_* reason the bot screens on is in each reader."""

    def test_each_reader_has_each_trial_reason(self):
        import imm_quote_gaps
        import imm_unquoted
        import imm_upcoming
        import imm_why
        reasons = {r for r in imm.STICKY_DEATH_REASONS if r.startswith("trial_")}
        self.assertIn("trial_unbuffered", reasons)
        for name, table in (("imm_quote_gaps.DEAD_REASONS", imm_quote_gaps.DEAD_REASONS),
                            ("imm_unquoted._DEAD", imm_unquoted._DEAD),
                            ("imm_unquoted._SCREEN_WORDS", imm_unquoted._SCREEN_WORDS),
                            ("imm_upcoming.DEAD_AT_START", imm_upcoming.DEAD_AT_START),
                            ("imm_why.DECISIONS", imm_why.DECISIONS)):
            self.assertEqual(reasons - set(table), set(), name)


class TestImportLoadersNeverRaise(_Dir):
    """load_quote_trials and load_shape_auto_series run at IMPORT: a raise
    there stops the bot starting, and every relaunch with it. A file in the
    wrong shape (a top-level list, "series" as a list) raised AttributeError;
    now it reads as unreadable and the members stand."""

    def setUp(self):
        super().setUp()
        saved = (dict(imm.QUOTE_TRIAL_SERIES), dict(imm.SHAPE_AUTO_SERIES),
                 dict(imm._quote_trials_state), dict(imm._shape_auto_state),
                 set(imm.QUOTE_TRIAL_UNCHECKED))

        def restore():
            imm.QUOTE_TRIAL_SERIES.clear()
            imm.QUOTE_TRIAL_SERIES.update(saved[0])
            imm.QUOTE_TRIAL_UNCHECKED.clear()
            imm.QUOTE_TRIAL_UNCHECKED.update(saved[4])
            imm.SHAPE_AUTO_SERIES.clear()
            imm.SHAPE_AUTO_SERIES.update(saved[1])
            imm._quote_trials_state.update(saved[2])
            imm._shape_auto_state.update(saved[3])
        self.addCleanup(restore)
        imm.QUOTE_TRIAL_SERIES.clear()
        imm.QUOTE_TRIAL_SERIES["KXZKEEP"] = {"state": "on"}
        imm.SHAPE_AUTO_SERIES.clear()
        imm.SHAPE_AUTO_SERIES["KXZKEEPS"] = "KXZSIB"
        self.mt = 1_700_000_000.0

    def test_wrong_shapes_keep_the_members(self):
        for raw in ("[1, 2]", '{"series": [1, 2]}', '{"series": "x"}', "{not json", "7"):
            for name, load in ((imm.QUOTE_TRIALS_FILE, imm.load_quote_trials),
                               (imm.SHAPE_AUTO_FILE, imm.load_shape_auto_series)):
                p = self.put(name, raw)
                self.mt += 10
                os.utime(p, (self.mt, self.mt))
                with QUIET:
                    self.assertEqual(load(), 0, (name, raw))
        self.assertEqual(set(imm.QUOTE_TRIAL_SERIES), {"KXZKEEP"})
        self.assertEqual(imm.SHAPE_AUTO_SERIES, {"KXZKEEPS": "KXZSIB"})

    def test_a_deleted_shape_file_takes_its_joins_out(self):
        # r4 2026-12-05: as the trials' (r3): a deleted file left its members
        # joined until a restart
        p = self.put(imm.SHAPE_AUTO_FILE, json.dumps({"series": {"KXZJOIN": {"sibling": "KXZSIB"}}}))
        self.mt += 10
        os.utime(p, (self.mt, self.mt))
        with QUIET:
            imm.load_shape_auto_series()
        self.assertEqual(imm.SHAPE_AUTO_SERIES, {"KXZJOIN": "KXZSIB"})
        os.remove(p)
        with QUIET:
            self.assertEqual(imm.load_shape_auto_series(), 1)
            self.assertEqual(imm.SHAPE_AUTO_SERIES, {})
            self.assertEqual(imm.load_shape_auto_series(), 0)          # nothing more to take


class TestFallbackMemory(_Dir):
    """P6's memory of first sightings: a sighting that is no time (NaN, inf, a
    typo) is dropped at load -- gate() formats it, and a raise in the market
    loop stopped every refresh. THE BREAKER: a refresh where most ticker-dated
    events lose Kalshi's expiration at once is a data fault, not bad dates."""
    CUT = datetime(2028, 6, 30, 4, tzinfo=timezone.utc)

    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(imm, "_config_gap", lambda *a, **k: None),
                  mock.patch.object(imm, "FALLBACK_CUTOFF_RULE", True),
                  mock.patch.object(imm, "FALLBACK_BREAKER_MIN", 20),
                  mock.patch.object(imm, "FALLBACK_BREAKER_SHARE", 0.25), QUIET):
            p.start()
            self.addCleanup(p.stop)

    def test_no_time_is_no_sighting(self):
        now = time.time()
        p = self.put("seen.json", '{"events": {"KXA-28JUN30": %.3f, "KXB-28JUN30": NaN, '
                                  '"KXC-28JUN30": Infinity, "KXD-28JUN30": 1e20, '
                                  '"KXE-28JUN30": -5}}' % (now - 600))
        fc = imm.FallbackCutoffs(p)
        self.assertEqual(set(fc.seen), {"KXA-28JUN30"})
        fc.begin()
        self.assertEqual(fc.gate("KXA", "KXA-28JUN30", self.CUT, None, now),
                         imm.RELEASE_GUARD_UNKNOWN)
        self.assertEqual(fc.gate("KXB", "KXB-28JUN30", self.CUT, None, now), self.CUT)

    def test_an_int_past_a_float_is_no_sighting_and_the_rest_stand(self):
        # r4 2026-12-05: float() of a 400-digit int raised OverflowError past the
        # except -- in the bot's __init__, so the bot would not start -- and one
        # bad entry dropped every sighting after it
        self.addCleanup(imm._fallback_file_state.update, mtime=None, events={}, tripped=False)
        now = float(int(time.time()))
        p = self.put("seen.json", '{"events": {"KXA-28JUN30": %.1f, "KXB-28JUN30": %s, '
                                  '"KXC-28JUN30": "x", "KXD-28JUN30": %.1f}}'
                     % (now - 600, "9" * 400, now - 700))
        fc = imm.FallbackCutoffs(p)
        self.assertEqual(fc.seen, {"KXA-28JUN30": now - 600, "KXD-28JUN30": now - 700})
        with mock.patch.object(imm, "FALLBACK_CUTOFF_FILE", p):
            imm._fallback_file_state["mtime"] = None
            self.assertEqual(imm.fallback_first_seen("KXD-28JUN30"), now - 700)
            self.assertIsNone(imm.fallback_first_seen("KXB-28JUN30"))
            self.assertFalse(imm.fallback_breaker_tripped())
        for raw in ("[1]", '{"events": [1]}', "{not json", '{"events": {"KXA-28JUN30": {}}}',
                    '{"events": {}, "tripped": "yes"}'):
            fc = imm.FallbackCutoffs(self.put("seen.json", raw))
            self.assertEqual((fc.seen, fc.tripped), ({}, False), raw)
        # the reports' cache keeps a file that will not read: no re-read a market
        bad = self.put("bad.json", "{not json")
        with mock.patch.object(imm, "FALLBACK_CUTOFF_FILE", bad), \
                mock.patch.object(imm, "_fallback_file_read",
                                  mock.Mock(wraps=imm._fallback_file_read)) as rd:
            imm._fallback_file_state["mtime"] = None
            for _ in range(5):
                self.assertIsNone(imm.fallback_first_seen("KXA-28JUN30"))
            self.assertEqual(rd.call_count, 1)

    def test_the_breaker_is_kept_across_a_restart(self):
        # r4 2026-12-05: a restart during a data fault cleared it, and the first
        # refresh after stood down every event first met while it held
        self.addCleanup(imm._fallback_file_state.update, mtime=None, events={}, tripped=False)
        p = os.path.join(self.d, "seen.json")
        t0 = float(int(time.time())) - 3600.0
        fc = imm.FallbackCutoffs(p)
        fc.begin()
        for i in range(30):
            ev = f"KXQ{i}-28JUN30"
            fc.saw(ev, imm.CUTOFF_SRC_FALLBACK)
            self.assertEqual(fc.gate("KXQ", ev, self.CUT, None, t0), self.CUT)
        fc.end(True)
        self.assertTrue(fc.tripped)
        with open(p, encoding="utf-8") as f:
            self.assertIs(json.load(f)["tripped"], True)
        fc2 = imm.FallbackCutoffs(p)                           # the restart
        self.assertTrue(fc2.tripped)
        self.assertEqual(len(fc2.seen), 30)
        fc2.begin()
        fc2.saw("KXQ0-28JUN30", imm.CUTOFF_SRC_FALLBACK)
        self.assertEqual(fc2.gate("KXQ", "KXQ0-28JUN30", self.CUT, None, t0 + 600), self.CUT)
        with mock.patch.object(imm, "FALLBACK_CUTOFF_FILE", p):   # ... and the reports
            imm._fallback_file_state["mtime"] = None
            self.assertTrue(imm.fallback_breaker_tripped())
        for i in range(1, 30):                                 # the dates read again
            fc2.saw(f"KXQ{i}-28JUN30", imm.CUTOFF_SRC_TICKER)
        fc2.end(True)
        self.assertFalse(fc2.tripped)
        with open(p, encoding="utf-8") as f:
            self.assertIs(json.load(f)["tripped"], False)       # on file: reset
        fc3 = imm.FallbackCutoffs(p)
        self.assertFalse(fc3.tripped)
        fc3.begin()
        self.assertEqual(fc3.gate("KXQ", "KXQ0-28JUN30", self.CUT, None, t0 + 1200),
                         imm.RELEASE_GUARD_UNKNOWN)            # the rule again

    def test_a_note_that_fails_never_stops_the_refresh(self):
        fc = imm.FallbackCutoffs()
        fc.begin()
        with mock.patch.object(imm, "_config_gap", mock.Mock(side_effect=RuntimeError("x"))):
            self.assertEqual(fc.gate("KXF", "KXF-28JUN30", self.CUT, None, 1000.0), self.CUT)
            self.assertEqual(fc.gate("KXF", "KXF-28JUN30", self.CUT, None, 2000.0),
                             imm.RELEASE_GUARD_UNKNOWN)

    def test_the_breaker_trips_on_a_mass_loss_and_resets(self):
        fc = imm.FallbackCutoffs()
        fc.begin()                                   # refresh 1: 25 of 30 uncorroborated
        for i in range(30):
            ev = f"KXQ{i}-28JUN30"
            fc.saw(ev, imm.CUTOFF_SRC_FALLBACK if i < 25 else imm.CUTOFF_SRC_TICKER)
            if i < 25:
                self.assertEqual(fc.gate("KXQ", ev, self.CUT, None, 1000.0), self.CUT)
        fc.end(True)
        self.assertTrue(fc.tripped)
        fc.begin()                                   # refresh 2: none stands down
        fc.saw("KXQ0-28JUN30", imm.CUTOFF_SRC_FALLBACK)
        self.assertEqual(fc.gate("KXQ", "KXQ0-28JUN30", self.CUT, None, 2000.0), self.CUT)
        for i in range(1, 30):
            fc.saw(f"KXQ{i}-28JUN30", imm.CUTOFF_SRC_TICKER)
        fc.end(True)
        self.assertFalse(fc.tripped)                 # 1 of 30: the rule again
        fc.begin()
        self.assertEqual(fc.gate("KXQ", "KXQ0-28JUN30", self.CUT, None, 3000.0),
                         imm.RELEASE_GUARD_UNKNOWN)

    def test_events_a_series_rule_dates_never_trip_it(self):
        # R-261211-01 (Jack 2026-12-13): 12/11 21:01Z, 97 of 329 -- the Zillow
        # build's 85 home-value events (ticker date 12/31, Kalshi's expiration
        # 1/20; their own rule dates them) never reach the gate, and the 3 that
        # do are the ones the stand-down acts on
        fc = imm.FallbackCutoffs()
        fc.begin()
        for i in range(85):
            fc.saw(f"KXZ{i}HOME-31DEC26", imm.CUTOFF_SRC_FALLBACK)      # a rule dates them
        for i in range(3):
            ev = f"KXQ{i}-28JUN30"
            fc.saw(ev, imm.CUTOFF_SRC_FALLBACK)
            fc.gate("KXQ", ev, self.CUT, None, 1000.0)
        for i in range(241):
            fc.saw(f"KXD{i}-28JUN30", imm.CUTOFF_SRC_TICKER)
        fc.end(True)
        self.assertFalse(fc.tripped)
        self.assertEqual(len(fc.base_undated), 88)
        self.assertEqual(fc.undated, {"KXQ0-28JUN30", "KXQ1-28JUN30", "KXQ2-28JUN30"})
        fc.begin()                                    # the rule stands those 3 down
        self.assertEqual(fc.gate("KXQ", "KXQ0-28JUN30", self.CUT, None, 2000.0),
                         imm.RELEASE_GUARD_UNKNOWN)
        # Kalshi drops the field: every event that lost its date reaches the gate
        fc.end(True)
        fc.begin()
        for i in range(241):
            ev = f"KXD{i}-28JUN30"
            fc.saw(ev, imm.CUTOFF_SRC_FALLBACK)
            fc.gate("KXD", ev, self.CUT, None, 3000.0)
        fc.end(True)
        self.assertTrue(fc.tripped)

    def test_held_an_hour_it_alerts_once_an_hour_and_names_the_events(self):
        # R-261211-01: it held 32 h on 12/11-12/13 and nothing alerted
        lines = []
        p = os.path.join(self.d, "seen.json")
        t0 = float(int(time.time())) - 6 * 3600.0
        fc = imm.FallbackCutoffs(p)

        def refresh(ts, n=30):
            fc.begin()
            for i in range(n):
                ev = f"KXQ{i:02d}-28JUN30"
                fc.saw(ev, imm.CUTOFF_SRC_FALLBACK)
                fc.gate("KXQ", ev, self.CUT, None, ts)
            fc.end(True, now=ts)
        with mock.patch.object(imm, "log", lines.append), \
                mock.patch.object(imm, "FALLBACK_BREAKER_MAX_MIN", 60.0):
            refresh(t0)
            self.assertTrue(fc.tripped)
            self.assertEqual(fc.tripped_at, t0)
            self.assertIn("KXQ00-28JUN30, KXQ01-28JUN30", lines[-1])
            self.assertIn("and 20 more", lines[-1])
            for m in (30, 59):
                refresh(t0 + m * 60)
            self.assertFalse([x for x in lines if "BREAKER ALERT" in x])
            refresh(t0 + 61 * 60)
            alerts = [x for x in lines if "BREAKER ALERT" in x]
            self.assertEqual(len(alerts), 1)
            self.assertIn("held 1.0 h", alerts[0])
            self.assertIn("30 of 30 counted", alerts[0])
            refresh(t0 + 100 * 60)                    # once an hour
            self.assertEqual(len([x for x in lines if "BREAKER ALERT" in x]), 1)
            refresh(t0 + 122 * 60)
            self.assertEqual(len([x for x in lines if "BREAKER ALERT" in x]), 2)
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data["tripped_at"], t0)
            self.assertEqual(data["counted"][:2], [30, 30])
            self.assertEqual(data["counted"][2][0], "KXQ00-28JUN30")
            fc2 = imm.FallbackCutoffs(p)               # a restart keeps the clock
            self.assertEqual(fc2.tripped_at, t0)
            refresh(t0 + 130 * 60, n=0)                # reset
            self.assertFalse(fc.tripped)
            self.assertIsNone(fc.tripped_at)
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            self.assertIsNone(data["tripped_at"])
            self.assertIsNone(data["counted"])
        lines.clear()
        fc = imm.FallbackCutoffs(os.path.join(self.d, "off.json"))
        with mock.patch.object(imm, "log", lines.append), \
                mock.patch.object(imm, "FALLBACK_BREAKER_MAX_MIN", 0.0):
            refresh(t0)
            refresh(t0 + 5 * 3600)                    # the kill switch: no ALERT line
        self.assertFalse([x for x in lines if "BREAKER ALERT" in x])

    def test_the_days_handful_never_trips_it(self):
        fc = imm.FallbackCutoffs()
        fc.begin()
        for i in range(8):                           # 12/04: 7-8 events, all uncorroborated
            fc.saw(f"KXQ{i}-28JUN30", imm.CUTOFF_SRC_FALLBACK)
        fc.end(True)
        self.assertFalse(fc.tripped)
        fc.begin()
        for i in range(19):
            fc.saw(f"KXQ{i}-28JUN30", imm.CUTOFF_SRC_FALLBACK)
        for i in range(19, 400):
            fc.saw(f"KXQ{i}-28JUN30", imm.CUTOFF_SRC_TICKER)
        fc.end(True)
        self.assertFalse(fc.tripped)


class TestQuoteTrialIsX1(_Dir):
    """A QUOTE trial quotes at x1: no P4 size step, no yield size mode, no
    family side lean (Econ & rates asks x1.5 reached the trials)."""

    def setUp(self):
        super().setUp()
        for p in (mock.patch.dict(imm.QUOTE_TRIAL_SERIES, {"KXZTRIAL": {"state": "on"}}),
                  mock.patch.object(imm, "QUOTE_TRIALS", True),
                  mock.patch.object(imm, "SIZE_STEPS", True)):
            p.start()
            self.addCleanup(p.stop)

    def test_no_step_no_yield_mode_no_lean(self):
        steps = self.put("steps.json", json.dumps(
            {"families": {"KXZTRIAL": {"mult": 1.5}, "KXZOTHER": {"mult": 1.5}}}))
        ceil = self.put("ceil.json", json.dumps(
            {"ceilings": {"KXZTRIAL": {"size": 2.25}, "KXZOTHER": {"size": 2.25}}}))
        fresh = {"mtime": None, "checked": float("-inf"), "data": {}}
        with mock.patch.object(imm, "SIZE_STEPS_FILE", steps), \
                mock.patch.object(imm, "SIZE_CEILINGS_FILE", ceil), \
                mock.patch.dict(imm._size_steps, fresh), \
                mock.patch.dict(imm._size_ceilings, fresh), QUIET:
            self.assertEqual(imm.size_step_mult("KXZOTHER"), 1.5)
            self.assertEqual(imm.size_step_mult("KXZTRIAL"), 1.0)
        self.assertTrue(imm.yield_size_eligible("KXZOTHER"))
        self.assertFalse(imm.yield_size_eligible("KXZTRIAL"))
        with mock.patch.object(imm, "FAMILY_SIDE_LEANS", {"Econ & rates": (0.75, 1.5)}), \
                mock.patch.object(imm, "series_family", lambda s: "Econ & rates"):
            self.assertEqual(imm.series_side_mults("KXZOTHER"), (0.75, 1.5))
            self.assertEqual(imm.series_side_mults("KXZTRIAL"), (1.0, 1.0))

    def test_a_trial_quotes_only_on_a_buffered_cutoff(self):
        cut = datetime(2027, 1, 31, 5, tzinfo=timezone.utc)
        e = {"sources": ["zq agency https://zq.gov/"], "state": "on"}
        for src, want in (("occurrence", "trial_unbuffered"), ("expiration", "trial_unbuffered"),
                          ("ticker?", "trial_unbuffered"), ("earnings lead", "trial_unbuffered"),
                          ("ticker", None), ("start:row", None), ("start:feed", None),
                          ("stop:its report month", None), ("row:its election day", None)):
            meta = SimpleNamespace(series="KXZTRIAL", ticker="KXZTRIAL-27JAN31-T5",
                                   cutoff=cut, cutoff_src=src)
            with mock.patch.object(imm, "sources_are_live", lambda s: False):
                self.assertEqual(imm.quote_trial_screen(meta, e), want, src)

    def test_the_guard_set_a_trial_would_take(self):
        rows = (("prefix", "KXZPRE", "KXPARENTA"),
                ("predicate", lambda s: s in ("KXZPRED", "KXZQPRED"), "KXPARENTB"),
                ("predicate", imm.quote_trial_series, imm.QUOTE_TRIAL_PARENT),
                ("predicate", lambda s: True, "KXLATE"))
        with mock.patch.object(imm, "FAMILY_OVERRIDE_PARENTS", rows):
            self.assertEqual(imm.trial_guard_conflict("KXZPRE1"), "KXPARENTA")
            self.assertEqual(imm.trial_guard_conflict("KXZQPRED"), "KXPARENTB")
            # the first row that claims it, as in ensure_family_override:
            # KXZPRED starts with KXZPRE, so the prefix row takes it (r3 12/05:
            # the 12/04 fixture expected the later row)
            self.assertEqual(imm.trial_guard_conflict("KXZPRED"), "KXPARENTA")
            self.assertIsNone(imm.trial_guard_conflict("KXZTRIAL"))
            # ...and it names the parent ensure_family_override really gives
            a = imm.SERIES_OVERRIDES[imm.SCAN_GRADUATE_ARCHETYPE]
            b = imm.SERIES_OVERRIDES[imm.QUOTE_TRIAL_PARENT]
            with mock.patch.dict(imm.SERIES_OVERRIDES, {"KXPARENTA": a, "KXPARENTB": b}), QUIET:
                for s in ("KXZPRE1", "KXZPRED", "KXZQPRED"):
                    want = {"KXPARENTA": a, "KXPARENTB": b}[imm.trial_guard_conflict(s)]
                    imm.ensure_family_override(s)
                    self.assertIs(imm.SERIES_OVERRIDES[s], want, s)
            own = imm.SERIES_OVERRIDES[imm.SCAN_GRADUATE_ARCHETYPE]
            trial = imm.SERIES_OVERRIDES[imm.QUOTE_TRIAL_PARENT]
            with mock.patch.dict(imm.SERIES_OVERRIDES, {"KXZOWN": own, "KXZT2": trial}):
                self.assertEqual(imm.trial_guard_conflict("KXZOWN"), "its own guard set")
                self.assertIsNone(imm.trial_guard_conflict("KXZT2"))


class TestEventCapMost(unittest.TestCase):
    """The 7am digest reads event caps in its own process, where no strike is
    programmed and the room reads 0: a position built while the room was up
    (a Saturday night) read as a breach. It judges against the most the cap
    can be."""

    def test_the_most_a_cap_can_be(self):
        with mock.patch.object(imm, "_event_cap_static", lambda ev: (1000.0, False)), \
                mock.patch.object(imm, "event_room_ceiling", lambda s: 5000.0), \
                mock.patch.object(imm, "EVENT_ROOM_SIZE", True):
            self.assertEqual(imm.event_cap_most("KXZ-26DEC31"), 5000.0)
            self.assertEqual(imm.event_cap_contracts("KXZ-26DEC31"), 1000.0)
        with mock.patch.object(imm, "_event_cap_static", lambda ev: (1000.0, True)):
            self.assertEqual(imm.event_cap_most("KXZ-26DEC31"), 1000.0)
        with mock.patch.object(imm, "_event_cap_static", lambda ev: (1000.0, False)), \
                mock.patch.object(imm, "EVENT_ROOM_SIZE", False):
            self.assertEqual(imm.event_cap_most("KXZ-26DEC31"), 1000.0)


class TestProgrammedCountsOnFile(_Dir):
    """r4 2026-12-05: the 7am digest judged every event against the most its cap
    could be (5,000), which hid a real breach under it. The live bot writes its
    programmed counts; a reader loads them and judges against the most the cap
    was over the last day."""

    def setUp(self):
        super().setUp()
        saved = dict(imm.EVENT_PROGRAMMED_N)
        self.addCleanup(lambda: (imm.EVENT_PROGRAMMED_N.clear(),
                                 imm.EVENT_PROGRAMMED_N.update(saved)))
        self.addCleanup(imm._programmed_saved.update, dict(imm._programmed_saved))

    def test_only_the_live_bot_writes_and_a_reader_loads_fresh_counts(self):
        imm.EVENT_PROGRAMMED_N.clear()
        imm.EVENT_PROGRAMMED_N.update({"KXZA-26DEC31": 7, "KXZB-26DEC31": 3})
        path = os.path.join(self.d, imm.PROGRAMMED_N_FILE)
        self.assertFalse(imm.save_programmed_counts())            # a reader: never
        self.assertFalse(os.path.exists(path))
        now = time.time()
        with mock.patch.object(imm, "_PROGRAMMED_FILE_IO", True):
            imm._programmed_saved.update(counts=None, at=0.0)
            self.assertTrue(imm.save_programmed_counts(now))
            self.assertFalse(imm.save_programmed_counts(now + 600))   # unchanged
            self.assertTrue(imm.save_programmed_counts(now + 3700))   # an hour on
        imm.EVENT_PROGRAMMED_N.clear()
        self.assertEqual(imm.load_programmed_counts(now_ts=now + 3700), 2)
        self.assertEqual(imm.EVENT_PROGRAMMED_N, {"KXZA-26DEC31": 7, "KXZB-26DEC31": 3})
        imm.EVENT_PROGRAMMED_N.clear()
        self.assertIsNone(imm.load_programmed_counts(now_ts=now + 3700 + 7 * 3600))  # stale
        self.assertEqual(imm.EVENT_PROGRAMMED_N, {})
        for raw in ("{not json", "[1]", '{"at": "x", "events": {}}',
                    '{"at": "2026-12-05T00:00:00+00:00", "events": [1]}',
                    '{"at": "2026-12-05T00:00:00+00:00", "events": {"A": 1e400}}'):
            self.put(imm.PROGRAMMED_N_FILE, raw)
            self.assertIsNone(imm.load_programmed_counts(), raw)

    def test_the_peak_is_the_most_over_the_day(self):
        ev = "KXZ-26DEC31"
        now = datetime(2026, 12, 5, 17, tzinfo=timezone.utc)        # noon ET
        room = {h: 100.0 * h for h in range(25)}                   # the room, by hours back

        def size_room(e, t):
            return room[round((now - t).total_seconds() / 3600)]
        with mock.patch.object(imm, "_event_cap_static", lambda e: (1000.0, False)), \
                mock.patch.object(imm, "event_room_ceiling", lambda s: 5000.0), \
                mock.patch.object(imm, "EVENT_ROOM_SIZE", True), \
                mock.patch.object(imm, "event_size_room", size_room):
            self.assertEqual(imm.event_cap_at(ev, now), 1000.0)    # room 0 now: the static
            self.assertEqual(imm.event_cap_peak(ev, now), 2400.0)  # 24 hours back
            room[24] = 9000.0
            self.assertEqual(imm.event_cap_peak(ev, now), 5000.0)  # never past the ceiling

    def test_the_digest_judges_on_the_counts_when_they_are_fresh(self):
        import send_imm_digest as sd
        now = datetime.now(timezone.utc)
        with mock.patch.object(sd, "log", lambda *a, **k: None), \
                mock.patch.object(imm, "event_cap_peak", lambda ev, t: ("peak", ev)), \
                mock.patch.object(imm, "event_cap_most", lambda ev: ("most", ev)):
            with mock.patch.object(imm, "load_programmed_counts", lambda *a, **k: 12):
                self.assertEqual(sd.event_cap_judge(now)("KXZ-26DEC31"), ("peak", "KXZ-26DEC31"))
            with mock.patch.object(imm, "load_programmed_counts", lambda *a, **k: None):
                self.assertEqual(sd.event_cap_judge(now)("KXZ-26DEC31"), ("most", "KXZ-26DEC31"))
            with mock.patch.object(imm, "load_programmed_counts",
                                   mock.Mock(side_effect=RuntimeError("x"))):
                self.assertEqual(sd.event_cap_judge(now)("KXZ-26DEC31"), ("most", "KXZ-26DEC31"))


class TestTrialBounds(_Dir):
    """r3 2026-12-05 (the harm check of P2-1, P2-2, P2-4, P2-5): a trial's
    unbuffered cutoff is sticky like its siblings; a trial takes no near-cliff
    size; its file gone takes the trials out, and unreadable a day takes them
    out until it reads."""

    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(imm, "QUOTE_TRIALS", True),
                  mock.patch.object(imm, "_off_files", {}),
                  mock.patch.dict(imm.QUOTE_TRIAL_SERIES, {}, clear=True),
                  mock.patch.dict(imm._quote_trials_state, {"mtime": 0.0, "bad_since": None}),
                  mock.patch.object(imm, "log")):
            p.start()
            self.addCleanup(p.stop)

    def write(self, raw, mtime):
        path = self.put(imm.QUOTE_TRIALS_FILE, raw)
        os.utime(path, (mtime, mtime))
        return path

    def test_an_unbuffered_cutoff_is_sticky(self):
        for r in ("trial_undated", "trial_live_source", "trial_sources_unknown",
                  "trial_unbuffered"):
            self.assertIn(r, imm.STICKY_DEATH_REASONS)

    def test_a_trial_takes_no_near_cliff_size(self):
        bot = SimpleNamespace(_near_cliff_boost={"KXZQT-1": 1.0, "KXZQN-1": 1.0})
        imm.QUOTE_TRIAL_SERIES["KXZQT"] = {"state": "on"}
        with mock.patch.object(imm, "NEAR_CLIFF_SIZE_MULT", 1.5), \
                mock.patch.object(imm, "ca_landing_window", lambda s, t: False):
            self.assertEqual(imm.IncentiveMarketMaker._near_cliff_size_mult(bot, "KXZQT-1"), 1.0)
            self.assertEqual(imm.IncentiveMarketMaker._near_cliff_size_mult(bot, "KXZQN-1"), 1.5)

    def test_the_file_gone_takes_the_trials_out(self):
        path = self.write(json.dumps({"series": {"KXZQT": {"state": "on"}}}), 1.7e9)
        self.assertEqual(imm.load_quote_trials(), 1)
        self.assertIn("KXZQT", imm.QUOTE_TRIAL_SERIES)
        os.remove(path)
        self.assertEqual(imm.load_quote_trials(), 1)
        self.assertEqual(imm.QUOTE_TRIAL_SERIES, {})
        self.assertEqual(imm.load_quote_trials(), 0)

    def test_unreadable_a_day_takes_the_trials_out_until_it_reads(self):
        good = json.dumps({"series": {"KXZQT": {"state": "on"}}})
        self.write(good, 1.7e9)
        clock = [1.8e9]
        with mock.patch.object(imm, "time", SimpleNamespace(time=lambda: clock[0])):
            self.assertEqual(imm.load_quote_trials(), 1)
            self.write("{not json", 1.7e9 + 60)
            self.assertEqual(imm.load_quote_trials(), 0)             # the members stand
            self.assertIn("KXZQT", imm.QUOTE_TRIAL_SERIES)
            clock[0] += 23 * 3600
            self.assertEqual(imm.load_quote_trials(), 0)             # (unchanged file, 23h)
            self.assertIn("KXZQT", imm.QUOTE_TRIAL_SERIES)
            clock[0] += 3600
            self.assertEqual(imm.load_quote_trials(), 1)             # a day: out
            self.assertEqual(imm.QUOTE_TRIAL_SERIES, {})
            self.write(good, 1.7e9 + 120)                          # fixed: back
            self.assertEqual(imm.load_quote_trials(), 1)
            self.assertIn("KXZQT", imm.QUOTE_TRIAL_SERIES)
            self.assertIsNone(imm._quote_trials_state["bad_since"])


class TestSwitchFilesReachEveryProcess(_Dir):
    """P1-5 / P6-4 (r3, 2026-12-05): an env kill switch reaches only the process
    whose own launcher sets it. Each switch also reads a file in STATUS_DIR, so
    one file turns it off for every process that reads the bot module (the
    bot, the family watch, the quote-gaps email, imm_why), with no launcher
    edit and no restart."""

    HELD = "KXZQHELD"
    EV = "KXZQFB-99DEC31"
    CUT = datetime(2099, 12, 31, 5, tzinfo=timezone.utc)

    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(imm, "OFF_FILE_TTL_S", 0.0),
                  mock.patch.object(imm, "_off_files", {}),
                  mock.patch.object(imm, "INFO_RISK_GATE", True),
                  mock.patch.object(imm, "QUOTE_TRIALS", True),
                  mock.patch.object(imm, "SHAPE_AUTO", True),
                  mock.patch.dict(imm.QUOTE_TRIAL_SERIES, {"KXZQT": {"state": "on"}}, clear=True),
                  mock.patch.dict(imm.SHAPE_AUTO_SERIES, {"KXZQJOIN": "KXZQSIB"}, clear=True),
                  mock.patch.object(imm, "ALLOW_SERIES", set(imm.ALLOW_SERIES) | {"KXZQSIB"}),
                  mock.patch.object(imm, "INFO_RISK_HELD", {self.HELD: {"kind": "a pick"}}),
                  mock.patch.object(imm, "INFO_RISK_KEEP", set()),
                  mock.patch.object(imm, "INFO_RISK_KEEP_ENV", frozenset()),
                  mock.patch.object(imm, "FALLBACK_CUTOFF_RULE", True),
                  # the gaps' own memory, fresh: a gap recorded once is never
                  # recorded again in one process (_config_gap)
                  mock.patch.object(imm, "_config_gaps", {}),
                  mock.patch.object(imm, "_release_guard_warned", set()),
                  mock.patch.object(imm, "_config_gaps_seen", set()),
                  mock.patch.object(imm, "log")):
            p.start()
            self.addCleanup(p.stop)

    def test_the_info_risk_file_turns_the_gate_off_and_back_on(self):
        self.assertIsNotNone(imm.info_risk_held(self.HELD))
        path = self.put(imm.INFO_RISK_OFF_NAME, "off")
        self.assertIsNone(imm.info_risk_held(self.HELD))
        self.assertFalse(imm.info_risk_gate_on())
        os.remove(path)
        self.assertIsNotNone(imm.info_risk_held(self.HELD))

    def test_the_env_switch_alone_still_turns_the_gate_off(self):
        with mock.patch.object(imm, "INFO_RISK_GATE", False):
            self.assertIsNone(imm.info_risk_held(self.HELD))
        self.assertIsNone(imm.info_risk_held("KXZQOPEN"))      # no verdict: open

    def test_the_file_is_looked_up_at_most_every_ttl(self):
        clock = [1000.0]
        with mock.patch.object(imm, "OFF_FILE_TTL_S", 30.0), \
                mock.patch.object(imm, "time", SimpleNamespace(time=lambda: clock[0])):
            self.assertIsNotNone(imm.info_risk_held(self.HELD))
            self.put(imm.INFO_RISK_OFF_NAME, "off")
            clock[0] += 29.0
            self.assertIsNotNone(imm.info_risk_held(self.HELD))     # not looked up yet
            clock[0] += 1.0
            self.assertIsNone(imm.info_risk_held(self.HELD))

    def test_the_trials_file_takes_every_trial_out(self):
        import imm_quote_trials as qtr
        self.assertEqual(qtr.OFF_NAME, imm.QUOTE_TRIALS_OFF_NAME)      # one name, two modules
        self.assertTrue(imm.quote_trial_series("KXZQT"))
        path = self.put(imm.QUOTE_TRIALS_OFF_NAME, "off")
        self.assertFalse(imm.quote_trial_series("KXZQT"))
        self.assertIn(imm.QUOTE_TRIALS_OFF_NAME, qtr.trials_off(self.d))
        os.remove(path)
        self.assertTrue(imm.quote_trial_series("KXZQT"))

    def test_the_shape_file_takes_every_join_out(self):
        self.assertTrue(imm.shape_auto_series("KXZQJOIN"))
        self.assertEqual(imm.trial_guard_conflict("KXZQJOIN"), "its shape sibling KXZQSIB")
        path = self.put(imm.SHAPE_AUTO_OFF_NAME, "off")
        self.assertFalse(imm.shape_auto_series("KXZQJOIN"))
        self.assertNotEqual(imm.trial_guard_conflict("KXZQJOIN"), "its shape sibling KXZQSIB")
        os.remove(path)
        self.assertTrue(imm.shape_auto_series("KXZQJOIN"))

    def test_each_file_turns_off_its_own_feature_in_its_own_dir(self):
        self.put(imm.QUOTE_TRIALS_OFF_NAME, "off")
        self.assertFalse(imm.quote_trials_on())
        self.assertTrue(imm.shape_auto_on())
        self.assertTrue(imm.info_risk_gate_on())
        self.assertTrue(imm.fallback_cutoff_rule_on())
        other = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, other, True)
        with mock.patch.object(imm, "OFF_FILE_TTL_S", 3600.0):
            with mock.patch.object(imm, "STATUS_DIR", other):
                self.assertTrue(imm.quote_trials_on())      # another dir: its own lookup
            self.assertFalse(imm.quote_trials_on())

    def test_the_monday_list_says_off_while_the_file_is_there(self):
        import imm_family_watch as fw
        self.put(imm.INFO_RISK_OFF_NAME, "off")
        with mock.patch.object(fw.imm_info_risk, "weekly_due", return_value=True), \
                mock.patch.object(fw, "log"):
            subject = fw.info_risk_weekly({}, {}, dry=True, now_ts=1.8e9)
        self.assertIn("OFF, nothing held", subject)

    def test_the_fallback_file_stops_the_stand_down_and_the_gap_says_so(self):
        fb = imm.FallbackCutoffs()
        off = self.put(imm.FALLBACK_RULE_OFF_NAME, "off")
        self.assertFalse(imm.fallback_cutoff_rule_on())
        for ts in (1000.0, 1600.0):
            fb.begin()
            self.assertEqual(fb.gate("KXZQFB", self.EV, self.CUT, None, ts), self.CUT)
            fb.end(True)
        self.assertIn("NOT standing it down: the rule is off", imm._config_gaps[self.EV]["msg"])
        os.remove(off)
        fb.begin()                       # back on: the first sight was kept, so it stands down
        self.assertEqual(fb.gate("KXZQFB", self.EV, self.CUT, None, 2200.0),
                         imm.RELEASE_GUARD_UNKNOWN)
        self.assertIn("standing it down (fail closed)", imm._config_gaps[self.EV]["msg"])

    def test_the_gap_says_not_standing_down_while_the_breaker_holds(self):
        fb = imm.FallbackCutoffs()
        fb.tripped = True
        fb.begin()
        self.assertEqual(fb.gate("KXZQFB", self.EV, self.CUT, None, 1000.0), self.CUT)
        self.assertIn("NOT standing it down: THE BREAKER holds", imm._config_gaps[self.EV]["msg"])


if __name__ == "__main__":
    unittest.main()
