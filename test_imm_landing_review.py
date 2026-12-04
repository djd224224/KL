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


class TestImportLoadersNeverRaise(_Dir):
    """load_quote_trials and load_shape_auto_series run at IMPORT: a raise
    there stops the bot starting, and every relaunch with it. A file in the
    wrong shape (a top-level list, "series" as a list) raised AttributeError;
    now it reads as unreadable and the members stand."""

    def setUp(self):
        super().setUp()
        saved = (dict(imm.QUOTE_TRIAL_SERIES), dict(imm.SHAPE_AUTO_SERIES),
                 dict(imm._quote_trials_state), dict(imm._shape_auto_state))

        def restore():
            imm.QUOTE_TRIAL_SERIES.clear()
            imm.QUOTE_TRIAL_SERIES.update(saved[0])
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
                ("predicate", lambda s: s == "KXZPRED", "KXPARENTB"),
                ("predicate", imm.quote_trial_series, imm.QUOTE_TRIAL_PARENT),
                ("predicate", lambda s: True, "KXLATE"))
        with mock.patch.object(imm, "FAMILY_OVERRIDE_PARENTS", rows):
            self.assertEqual(imm.trial_guard_conflict("KXZPRE1"), "KXPARENTA")
            self.assertEqual(imm.trial_guard_conflict("KXZPRED"), "KXPARENTB")
            self.assertIsNone(imm.trial_guard_conflict("KXZTRIAL"))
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


if __name__ == "__main__":
    unittest.main()
