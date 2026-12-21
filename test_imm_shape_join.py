#!/usr/bin/env python3
"""Unit tests for imm_shape_join.py -- ENROLL BY SHAPE (P2 of the
hand-intervention study, Jack 2026-12-03: "a new series whose category,
settlement source and strike structure match an enrolled family joins it. It
inherits the family's fair value, dating, size, caps, release pause and
correlated group"): find_sibling's verdicts on the real bot module,
rule_gaps' simulated join undone after, and the file.

Run: python -m unittest test_imm_shape_join
"""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import json                                                          # noqa: E402
import os                                                            # noqa: E402
import shutil                                                        # noqa: E402
import tempfile                                                      # noqa: E402
import unittest                                                      # noqa: E402
from datetime import datetime, timezone                              # noqa: E402
from unittest import mock                                            # noqa: E402

import incentive_mm as imm                                           # noqa: E402
imm_test_sandbox.install(imm)
import imm_shape_join as sj                                          # noqa: E402

SHAPE = {"category": "Economics", "contract": "ZQSTAT", "sources": ["Zq Agency"],
         "frequency": "monthly", "strikes": ["greater"]}
NOW = datetime(2026, 12, 4, 15, tzinfo=timezone.utc)
SIB, NEW = "KXZQSIB", "KXZQNEW"


def tick(s):
    return f"{s}-27JAN31-T5"


def _arm_by_letters(series: str) -> str:
    """A 1-in-4 arm by the name's letters, as the base size split test's hash
    splits series (a stand-in for size_test_arm, read as the bot's own)."""
    return "A" if sum(map(ord, series)) % 4 == 0 else "B"


_arm_by_letters.__module__ = imm.__name__


class TestShapeKey(unittest.TestCase):

    def test_a_shape_needs_a_contract_a_source_and_a_strike(self):
        self.assertEqual(sj.shape_key(SHAPE), sj.shape_key(json.loads(json.dumps(SHAPE))))
        for k in ("contract", "sources", "strikes"):
            self.assertIsNone(sj.shape_key(dict(SHAPE, **{k: "" if k == "contract" else []})), k)
        self.assertIsNone(sj.shape_key(None))
        self.assertNotEqual(sj.shape_key(SHAPE), sj.shape_key(dict(SHAPE, frequency="weekly")))
        self.assertNotEqual(sj.shape_key(SHAPE), sj.shape_key(dict(SHAPE, strikes=["between"])))

    def test_the_controls_differ_only_mid_name(self):
        # a prefix or suffix rule reads them alike; only a hash or a transform
        # of the name tells them apart (the base size split test's arms)
        self.assertGreaterEqual(len(sj.CONTROLS), 8)
        self.assertEqual({c[:5] for c in sj.CONTROLS}, {"KXZZQ"})
        self.assertEqual({c[6:] for c in sj.CONTROLS}, {"SHAPE"})


class TestFindSibling(unittest.TestCase):
    """find_sibling on the real bot module, its lists patched."""

    def setUp(self):
        overrides = dict(imm.SERIES_OVERRIDES)

        def reset():
            imm.SERIES_OVERRIDES.clear()
            imm.SERIES_OVERRIDES.update(overrides)
        self.addCleanup(reset)
        for p in (mock.patch.object(imm, "ALLOWLIST_ONLY", True),
                  mock.patch.object(imm, "log", lambda *a, **k: None)):
            p.start()
            self.addCleanup(p.stop)
        self.shapes = {SIB: dict(SHAPE), NEW: dict(SHAPE)}
        self.samples = {SIB: tick(SIB), NEW: tick(NEW)}

    def _listed(self, *series):
        return mock.patch.object(imm, "EXTRA_ALLOW_SERIES", set(imm.EXTRA_ALLOW_SERIES) | set(series))

    def test_no_shape_or_no_admitted_sibling_is_no_match(self):
        self.assertEqual(sj.find_sibling(imm, NEW, {}, self.samples), (None, "", sj.NOT_READ))
        self.assertEqual(sj.find_sibling(imm, NEW, self.shapes, self.samples),
                         (None, "", sj.NO_SIBLING))                  # the sibling is not admitted
        with self._listed(SIB):
            self.assertEqual(sj.find_sibling(imm, NEW, self.shapes, {NEW: tick(NEW)}),
                             (None, "", sj.NO_SIBLING))              # nor paying
            self.assertEqual(sj.find_sibling(imm, NEW, dict(self.shapes, **{SIB: dict(
                SHAPE, contract="OTHER")}), self.samples), (None, "", sj.NO_SIBLING))

    def test_a_listed_family_of_its_shape_takes_it(self):
        imm.SERIES_OVERRIDES[SIB] = imm.SeriesOverride(safe_join=True, max_position=321.0)
        before = (dict(imm.SERIES_OVERRIDES), dict(imm.SHAPE_AUTO_SERIES), set(imm.FINECON_SERIES))
        with self._listed(SIB):
            self.assertEqual(sj.find_sibling(imm, NEW, self.shapes, self.samples),
                             (SIB, "list", f"the shape of {SIB}'s family"))
        # the simulated join is undone
        self.assertEqual((dict(imm.SERIES_OVERRIDES), dict(imm.SHAPE_AUTO_SERIES),
                          set(imm.FINECON_SERIES)), before)
        self.assertNotIn(NEW, imm.SERIES_OVERRIDES)

    def test_a_finecon_sibling_joins_the_finecon_group(self):
        with mock.patch.object(imm, "FINECON_SERIES", set(imm.FINECON_SERIES) | {SIB}):
            sib, kind, _why = sj.find_sibling(imm, NEW, self.shapes, self.samples)
            self.assertEqual((sib, kind), (SIB, "finecon"))
            self.assertNotIn(NEW, imm.FINECON_SERIES)

    def test_a_rule_that_left_it_out_decides(self):
        with mock.patch.dict(imm.GRADUATE_AUTO_SERIES, {SIB: "portwatch"}), \
                mock.patch.object(imm, "GRADUATE_AUTO", True):
            sib, _kind, why = sj.find_sibling(imm, NEW, self.shapes, self.samples)
        self.assertIsNone(sib)
        self.assertIn(f"{SIB} has its shape and is admitted by a rule (graduate auto", why)

    def test_listed_siblings_on_two_guard_sets_are_no_one_family(self):
        other = "KXZQSIBTWO"
        imm.SERIES_OVERRIDES[SIB] = imm.SeriesOverride(max_position=1.0)
        imm.SERIES_OVERRIDES[other] = imm.SeriesOverride(max_position=2.0)
        with self._listed(SIB, other):
            sib, _k, why = sj.find_sibling(imm, NEW, dict(self.shapes, **{other: dict(SHAPE)}),
                                           dict(self.samples, **{other: tick(other)}))
        self.assertIsNone(sib)
        self.assertIn("run on 2 different guard sets", why)

    def test_a_name_keyed_rule_it_would_miss_keeps_it_out(self):
        # a public prefix list holding the sibling's name: the series would miss it
        with self._listed(SIB), \
                mock.patch.object(imm, "SAT_MULT_EXCLUDE", tuple(imm.SAT_MULT_EXCLUDE) + (SIB,)):
            sib, _k, why = sj.find_sibling(imm, NEW, self.shapes, self.samples)
        self.assertIsNone(sib)
        self.assertIn("has rules keyed by name that it would miss: SAT_MULT_EXCLUDE", why)
        self.assertEqual(sj.rule_gaps(imm, NEW, SIB, tick(SIB), NOW), [])   # without it, none

    def test_the_lead_opt_in_is_not_a_gap(self):
        # 8ff90b1 (12/16): new families lead only by opt-in. A joined series IS one, so
        # the rule answers differently for every join; it never keeps a series out
        names = {n for n, _k in sj.keyed_functions(imm)}
        for f in ("new_family_paths", "new_family_lead_ok"):
            self.assertTrue(callable(getattr(imm, f)), f)          # still the bot's names
            self.assertNotIn(f, names)
        self.assertEqual(sj.rule_gaps(imm, NEW, SIB, tick(SIB), NOW), [])
        # and once joined it still takes no lead until Jack opts it in
        with mock.patch.dict(imm.SHAPE_AUTO_SERIES, {NEW: SIB}), self._listed(SIB):
            imm._new_family_cache.clear()
            self.addCleanup(imm._new_family_cache.clear)
            self.assertIsNotNone(imm.new_family_paths(tick(NEW)))
            self.assertFalse(imm.new_family_lead_ok(tick(NEW)))

    def test_a_split_by_hash_is_not_a_gap(self):
        # the base size split test hashes the name into its arms: whatever arms
        # the two names land in, it is no rule the series would miss. The case
        # two controls got wrong: they agree, and the two names do not
        news, arm = "KXZQNEWS", _arm_by_letters
        self.assertEqual(arm(sj.CONTROLS[0]), arm(sj.CONTROLS[1]))
        self.assertNotEqual(arm(SIB), arm(news))
        with self._listed(SIB), mock.patch.object(imm, "size_test_arm", arm):
            self.assertEqual(sj.rule_gaps(imm, news, SIB, tick(SIB), NOW), [])


class TestShapeFile(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_merge_adds_sorted_and_atomically(self):
        p = os.path.join(self.dir, "sub", "shape_auto_series.json")
        e = sj.entry(SIB, SHAPE, "Zq stat", NOW)
        self.assertEqual(e, {"sibling": SIB, "shape": SHAPE, "title": "Zq stat",
                             "since": "2026-12-04T15:00:00+00:00"})
        sj.merge_shape_file(p, {"KXZQB": e})
        sj.merge_shape_file(p, {"KXZQA": e})
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(list(data["series"]), ["KXZQA", "KXZQB"])
        self.assertFalse(os.path.exists(p + ".tmp"))


if __name__ == "__main__":
    unittest.main()


class TestLandingReviewMerge(unittest.TestCase):
    """The 12/04 landing review: a shape file that will not read is left as it
    is, never written over with this run's joins alone."""

    def test_merge_refuses_a_broken_file_and_creates_a_missing_one(self):
        import tempfile
        import shutil
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "shape_auto_series.json")
        sj.merge_shape_file(p, {"KXA": {"sibling": "KXB"}})
        with open(p, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["series"], {"KXA": {"sibling": "KXB"}})
        for bad in ("{not json", '{"series": [1]}', "[1]"):
            with open(p, "w", encoding="utf-8") as f:
                f.write(bad)
            with self.assertRaises(ValueError):
                sj.merge_shape_file(p, {"KXC": {"sibling": "KXB"}})
            with open(p, encoding="utf-8") as f:
                self.assertEqual(f.read(), bad)


class TestJoinsOwnState(unittest.TestCase):
    """A bot function keyed by a series that reads the join's own map
    (SHAPE_AUTO_SERIES) answers about the join, not about the sibling's
    markets. Read as a rule it differs for every joined series, so every join
    is refused: trial_guard_conflict (landing-review fix a8dc0fb) did exactly
    that until r3 (12/05). Each such function must be one rule_gaps never
    reads (imm_shape_join._OWN)."""

    def test_no_function_reading_the_join_map_is_read_as_a_rule(self):
        import inspect
        read = {name for name, _k in sj.keyed_functions(imm)}
        leaks = []
        for name, f in vars(imm).items():
            if not inspect.isfunction(f) or getattr(f, "__module__", None) != imm.__name__:
                continue
            try:
                src = inspect.getsource(f)
            except (OSError, TypeError):
                continue
            if "SHAPE_AUTO_SERIES" in src and name in read:
                leaks.append(name)
        self.assertEqual(leaks, [], "series-keyed bot functions that read the join's own "
                                    "map: add them to imm_shape_join._OWN")

    def test_a_joined_series_reads_as_its_sibling_on_the_trial_guard(self):
        # the r3 regression itself: with the sibling listed, the join's
        # rule_gaps must not name trial_guard_conflict
        self.assertNotIn("trial_guard_conflict", {n for n, _k in sj.keyed_functions(imm)})
