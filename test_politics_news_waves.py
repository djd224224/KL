"""POLITICS: NEWS-DRIVEN OUT reaches the waves (Jack 2026-11-28: "Waves should
also not include these"): pvd_scan lists no market of an out series, wave_detect
calls it CHECK (no relight), and the dark check names its listed markets as off
on purpose. Never touches the trading box's run-logs: both dirs are temp dirs."""
import argparse
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-11-29)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import incentive_mm as imm
imm_test_sandbox.install(imm)
import pvd_scan
import pvd_waves
import wave_alert
import wave_detect

NOW = datetime(2026, 11, 28, 18, 0, tzinfo=timezone.utc)


class _OutList(unittest.TestCase):

    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="polwave_")
        self.addCleanup(td.cleanup)
        self.tmp = td.name
        for p in (mock.patch.object(imm, "STATUS_DIR", self.tmp),
                  mock.patch.object(imm, "POLITICS_NEWS_GUARD", True),
                  mock.patch.object(imm, "POLITICS_NEWS_KEEP", frozenset()),
                  # these fixtures are the out-for-good list (no "until"):
                  # IMM_POLITICS_NEWS_PAUSE_H=0, the mode before 2026-11-30
                  mock.patch.object(imm, "POLITICS_NEWS_PAUSE_H", 0.0),
                  # the launcher's switches are read once a process: not the box's here
                  mock.patch.dict(imm._politics_news_state, {"launcher": True, "mtimes": (None, None)}),
                  mock.patch.dict(imm.POLITICS_NEWS_OUT, {}, clear=True),
                  # the Politics auto members: this temp dir's file (none unless a test writes one)
                  mock.patch.object(imm, "POLITICS_AUTO_SERIES", set()),
                  mock.patch.dict(imm._politics_auto_state, {"mtime": 0.0}),
                  mock.patch.object(pvd_waves, "INC", self.tmp),
                  mock.patch.dict(pvd_waves._NEWS_OUT, {}, clear=True)):
            p.start()
            self.addCleanup(p.stop)
        with open(imm.politics_news_paths()[0], "w", encoding="utf-8") as f:
            json.dump({"series": {"KXOUT": {"at": "2026-11-28T14:53:00+00:00", "source": "tape",
                                            "why": "KXOUT-26NOV: 20c -> 7c on 4,771 contracts"}}}, f)
        with open(imm.politics_news_paths()[1], "w", encoding="utf-8") as f:
            json.dump({"series": {"KXFILL": {"at": "2026-11-28T16:10:00+00:00", "source": "fill",
                                             "why": "KXFILL-26NOV: a taker filled out our adding bid"}}}, f)


class TestTheScanListsNone(_OutList):

    def test_an_out_series_is_never_listed(self):
        self.assertTrue(pvd_scan.news_driven_out("KXOUT"))
        self.assertTrue(pvd_scan.news_driven_out("KXFILL"))       # the bot's own fill-out list
        self.assertFalse(pvd_scan.news_driven_out("KXDCSTATEHOODHOUSE"))
        with mock.patch.object(imm, "POLITICS_NEWS_KEEP", frozenset({"KXOUT"})):
            self.assertFalse(pvd_scan.news_driven_out("KXOUT"))   # Jack's keep list
        with mock.patch.object(imm, "POLITICS_NEWS_GUARD", False):
            self.assertFalse(pvd_scan.news_driven_out("KXOUT"))   # the rule off
        # a series that goes out between scans is out at the next one (the files are re-read)
        with open(imm.politics_news_paths()[0], "w", encoding="utf-8") as f:
            json.dump({"series": {"KXOUT": {"at": "x"}, "KXLATER": {"at": "2026-11-28T17:00:00+00:00"}}}, f)
        os.utime(imm.politics_news_paths()[0], (1e9, 1e9))
        self.assertTrue(pvd_scan.news_driven_out("KXLATER"))


class TestTheDetectorCallsItCheck(_OutList):

    def _g(self, s, months=("26NOV", "27JUL01"), leg=""):
        # with no market read, an event is the ticker less its last part: a `leg` makes each month its own
        return {"markets": {f"{s}-{m}{leg}": {"pool": 100.0, "start": NOW, "end": NOW, "target": 1000.0}
                            for m in months},
                "pool": 100.0 * len(months), "start": NOW, "end": NOW}

    FIVE = ("26NOV", "26DEC", "27JAN", "27FEB", "27JUL01")

    def test_out_is_check_not_listed_and_no_relight(self):
        # both series belong to a registry wave (w1111-pol lists KXDCSTATEHOODHOUSE)
        ctx = {"listed": set(), "quoted": set(),
               "reg_series": {"KXOUT": {"wave": "w1111-pol", "cap": None},
                              "KXIN": {"wave": "w1111-pol", "cap": None}}}
        a = argparse.Namespace(min_events=5, min_days_out=14, min_soon_days=1)
        self.assertEqual(wave_detect.quick_verdict("KXOUT", list(self._g("KXOUT")["markets"]),
                                                   ctx, 5, NOW), "CHECK")
        self.assertEqual(wave_detect.quick_verdict("KXIN", list(self._g("KXIN")["markets"]),
                                                   ctx, 5, NOW), "LISTED")
        g5 = self._g("KXOUT", self.FIVE, leg="-Y")
        r = wave_detect.judge("KXOUT", g5, {}, {}, ctx, a, NOW)
        self.assertEqual(r["verdict"], "CHECK")
        self.assertFalse(r["relight"])
        self.assertEqual(r["registry_wave"], "")
        self.assertIn("news-driven: Politics news-rule evidence since 2026-11-28, off every wave",
                      r["why"])
        # the alert names it as such among the denied
        self.assertIn("news-driven", wave_alert.deny_reason(r))
        r = wave_detect.judge("KXIN", self._g("KXIN"), {}, {}, ctx, a, NOW)
        self.assertEqual((r["verdict"], r["registry_wave"], r["relight"]), ("LISTED", "w1111-pol", True))

    def test_out_under_5_events_is_not_a_wave_and_never_relights(self):
        # Jack 2026-12-10, of a your-call email of one-event series: under 5 events is not a
        # wave whatever holds it -- FEW, not a your-call CHECK; still no relight, the rule said
        ctx = {"listed": set(), "quoted": set(), "reg_series": {"KXOUT": {"wave": "w1111-pol", "cap": None}}}
        a = argparse.Namespace(min_events=5, min_days_out=14, min_soon_days=1)
        r = wave_detect.judge("KXOUT", self._g("KXOUT"), {}, {}, ctx, a, NOW)
        self.assertEqual((r["verdict"], r["registry_wave"], r["relight"]), ("FEW", "", False))
        self.assertEqual(r["why"], ["1 event(s) lit: a wave needs 5+ in one series",
                                    "news-driven: Politics news-rule evidence since 2026-11-28, off every wave"])
        self.assertEqual(wave_alert.deny_reason(r), "not a wave: under 5 events in its series")
        c = wave_detect.wave_call([r], {}, argparse.Namespace(min_markets=1, min_pool=1.0))
        self.assertFalse(c["wave"] or c["needs_jack"])
        with mock.patch.dict(os.environ, {"WAVE_FEW_FIRST": "0"}):       # the 12/03 order
            self.assertEqual(wave_detect.judge("KXOUT", self._g("KXOUT"), {}, {}, ctx, a, NOW)["verdict"],
                             "CHECK")


class TestTheDarkCheckNamesIt(_OutList):

    def test_off_on_purpose(self):
        why = pvd_waves.dark_off_reason({"event": "KXOUT-26NOV"}, "w1111-pol", {"waves": {}})
        self.assertIn("news-driven: Politics news-rule evidence since 2026-11-28, off every wave", why)
        self.assertIn("2026-11-28", pvd_waves.dark_off_reason({"event": "KXFILL-26NOV"}, None, {"waves": {}}))
        self.assertIsNone(pvd_waves.dark_off_reason({"event": "KXIN-26NOV"}, None, {"waves": {}}))
        self.assertIsNone(pvd_waves.dark_off_reason({}, None, {"waves": {}}))      # no event: as before
        pvd_waves._NEWS_OUT.clear()
        with mock.patch.object(imm, "POLITICS_NEWS_KEEP", frozenset({"KXOUT"})):
            self.assertIsNone(pvd_waves.dark_off_reason({"event": "KXOUT-26NOV"}, None, {"waves": {}}))


class TestEveryPoliticsMemberOffWaves(_OutList):
    """Jack 2026-11-30: "with Today's change ... turned 'out for good' into a
    3-hour pause, the applicable markets shouldnt be part of waves anymore" --
    a Politics auto member with no evidence, and a series whose pause is over,
    stay off every wave."""

    def setUp(self):
        super().setUp()
        with open(imm.politics_auto_path(), "w", encoding="utf-8") as f:
            json.dump({"series": ["KXMEMBER", "KXOUT"]}, f)
        p = mock.patch.object(imm, "POLITICS_NEWS_PAUSE_H", 3.0)    # the pause, as live
        p.start()
        self.addCleanup(p.stop)

    def test_members_and_paused_out_series_stay_off(self):
        # KXOUT's 11/28 entry has no "until": its pause ended 3h after -- back in the family
        self.assertIsNone(imm.politics_news_out("KXOUT"))
        self.assertTrue(pvd_scan.news_driven_out("KXOUT"))          # ...but off every wave
        self.assertTrue(pvd_scan.news_driven_out("KXMEMBER"))       # a member, no evidence
        self.assertFalse(pvd_scan.news_driven_out("KXOTHERSERIES"))
        with mock.patch.object(imm, "POLITICS_WAVES_OFF", False):   # the 11/28 reading
            self.assertFalse(pvd_scan.news_driven_out("KXOUT"))
            self.assertFalse(pvd_scan.news_driven_out("KXMEMBER"))
        with mock.patch.object(imm, "POLITICS_NEWS_KEEP", frozenset({"KXMEMBER"})):
            self.assertFalse(pvd_scan.news_driven_out("KXMEMBER"))

    def test_the_detector_and_the_dark_check_say_why(self):
        ctx = {"listed": set(), "quoted": set(), "reg_series": {}}
        a = argparse.Namespace(min_events=5, min_days_out=14, min_soon_days=1)
        g = {"markets": {"KXMEMBER-26NOV": {"pool": 300.0, "start": NOW, "end": NOW, "target": 1000.0}},
             "pool": 300.0, "start": NOW, "end": NOW}
        r = wave_detect.judge("KXMEMBER", g, {}, {}, ctx, a, NOW)
        self.assertEqual((r["verdict"], r["relight"]), ("FEW", False))      # one event: not a wave (12/10)
        self.assertIn("news-driven: a Politics auto member, off every wave for its news risk", r["why"])
        g5 = {"markets": {f"KXMEMBER-{m}-Y": {"pool": 60.0, "start": NOW, "end": NOW, "target": 1000.0}
                          for m in ("26NOV", "26DEC", "27JAN", "27FEB", "27MAR")},
              "pool": 300.0, "start": NOW, "end": NOW}
        r = wave_detect.judge("KXMEMBER", g5, {}, {}, ctx, a, NOW)
        self.assertEqual((r["verdict"], r["relight"]), ("CHECK", False))
        self.assertIn("news-driven: a Politics auto member, off every wave for its news risk", r["why"])
        why = pvd_waves.dark_off_reason({"event": "KXMEMBER-26NOV"}, "w1111-pol", {"waves": {}})
        self.assertIn("a Politics auto member, for its news risk, off every wave", why)


if __name__ == "__main__":
    unittest.main()
