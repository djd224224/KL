"""imm_defense_score.py: P5's weekly defense score (Jack 2026-12-06: "build p5 and 7").
The rule on the shapes the 10/13-12/05 replay turned up, the actions it writes, their
expiry, and what it never touches. No sends: the sandbox refuses mail, and the email
step is replaced here."""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import imm_defense
import imm_defense_score as ds


def days(end: date, nets):
    """{ET day: net}, the last of `nets` on `end`."""
    n = len(nets)
    return {(end - timedelta(days=n - 1 - i)).isoformat(): v for i, v in enumerate(nets)}


END = date(2026, 12, 12)
NOW = datetime(2026, 12, 13, 14, 30, tzinfo=timezone.utc)


class RuleTests(unittest.TestCase):
    def test_a_steady_loser_fires(self):
        # the lone-ref guard to 10/24: -33 -45 +57 +19 -20 -119 -21 -4 -7
        s = ds.score(days(END, [-33, -45, 57, 19, -20, -119, -21, -4, -7]), END)
        self.assertEqual((s["days"], s["net"], s["ex_worst"]), (9, -173.0, -54.0))
        self.assertTrue(s["fire"])

    def test_one_bad_night_and_rent_do_not(self):
        # the join wait to 11/14: election night -135, then a few dollars of rent a day
        s = ds.score(days(END, [0, -135, -8, -7, -1, -5, -4, -1, 0, -2, -2, -23, 28]), END)
        self.assertLess(s["net"], -ds.BAR_USD)
        self.assertGreater(s["ex_worst"], -ds.BAR_USD)
        self.assertFalse(s["fire"])

    def test_paying_now_does_not(self):
        s = ds.score(days(END, [-60] * 7 + [5] * 7), END)        # -$385, but +$35 the last 7 d
        self.assertFalse(s["fire"])

    def test_too_few_days(self):
        self.assertFalse(ds.score(days(END, [-100] * 6), END)["fire"])
        self.assertTrue(ds.score(days(END, [-100] * 7), END)["fire"])

    def test_the_window_is_14_days(self):
        s = ds.score(days(END, [-500] * 5 + [-1] * 14), END)      # the old losses are outside
        self.assertEqual(s["days"], 14)
        self.assertFalse(s["fire"])


class RunTests(unittest.TestCase):
    def setUp(self):
        self.sd = tempfile.mkdtemp(prefix="p5_score_")
        self.mails = []

    def _stores(self, toxic_weather, toxic_other, jw=None, lr=None, cfg=None):
        """toxic: two classes' daily nets; join wait / lone ref: book-wide nets."""
        tox = {}
        for (d, w), o in zip(days(END, toxic_weather).items(), toxic_other):
            tox[d] = {"ok": True, "halts_net": w + o, "n_halts": 3,
                      "by_class": {"weather": w, "politics": o}}
        with open(os.path.join(self.sd, "toxic_halts_profit.json"), "w") as f:
            json.dump({"days": tox}, f)
        with open(os.path.join(self.sd, "join_wait_report.json"), "w") as f:
            json.dump({d: {"net": v, "waits": 9, "mode": "on"}
                       for d, v in days(END, jw or [1.0] * 14).items()}, f)
        with open(os.path.join(self.sd, "lone_ref_monitor.json"), "w") as f:
            json.dump({d: {"net": v, "holds": 9, "mode": "dry"}
                       for d, v in days(END, lr or [-30.0] * 14).items()}, f)
        if cfg is not None:
            with open(os.path.join(self.sd, "config_history_2026-12-12.jsonl"), "w") as f:
                f.write(json.dumps({"config": cfg}) + "\n")

    def _run(self, apply=True, now=NOW, end=END):
        return ds.run(end, self.sd, apply, now)

    def _overrides(self):
        with open(os.path.join(self.sd, imm_defense.OVERRIDES_FILE)) as f:
            return json.load(f)["defenses"]

    def test_narrows_to_the_losing_class(self):
        self._stores([-9.0] * 14, [6.0] * 14)                     # weather -126, politics +84
        r = self._run()
        self.assertFalse(r["scores"]["toxic"]["fire"])             # book-wide -70, ex-worst -61...
        self.assertTrue(r["scores"]["toxic"]["classes"]["weather"]["fire"])
        ov = self._overrides()
        self.assertEqual(sorted(ov["toxic"]["classes"]), ["weather"])
        self.assertIsNone(ov["toxic"]["all"])
        self.assertEqual([(a["defense"], a["scope"]) for a in r["started"]], [("toxic", "weather")])
        self.assertIn("toxic side halt (weather) to logging only", r["line"])
        # and the bot's reader agrees
        live = imm_defense.load_overrides(self.sd, NOW.timestamp())
        self.assertEqual(imm_defense.override_mode(live, "toxic", "weather"), "dry")
        self.assertIsNone(imm_defense.override_mode(live, "toxic", "politics"))

    def test_book_wide_when_the_whole_defense_loses(self):
        self._stores([-9.0] * 14, [-9.0] * 14)
        r = self._run()
        self.assertTrue(r["scores"]["toxic"]["fire"])
        self.assertIsNotNone(self._overrides()["toxic"]["all"])
        self.assertEqual([a["scope"] for a in r["started"]], ["all"])

    def test_never_a_mode_jack_set(self):
        # the lone-ref guard fails the test but is on dry by Jack's call: shown, not acted on
        self._stores([1.0] * 14, [1.0] * 14, lr=[-30.0] * 14)
        r = self._run()
        self.assertTrue(r["scores"]["lone_ref"]["fire"])
        self.assertFalse(r["scores"]["lone_ref"]["acts"])
        self.assertEqual(self._overrides(), {})
        self.assertIn("lone-ref guard -$420 (dry, your call)", r["line"])
        # and a join wait Jack switched off is left alone too
        self._stores([1.0] * 14, [1.0] * 14, jw=[-30.0] * 14, cfg={"code:JOIN_WAIT_MODE": "off",
                                                                     "code:TOXIC_HALT": "True"})
        r = self._run()
        self.assertTrue(r["scores"]["join_wait"]["fire"])
        self.assertEqual(r["scores"]["join_wait"]["mode"], "off")
        self.assertEqual(self._overrides(), {})

    def test_renewal_and_expiry(self):
        self._stores([-9.0] * 14, [6.0] * 14)
        first = self._run()
        until1 = self._overrides()["toxic"]["classes"]["weather"]["until"]
        # a week on, still failing: renewed, its start kept
        later = NOW + timedelta(days=7)
        r = self._run(now=later)
        self.assertEqual([a["scope"] for a in r["renewed"]], ["weather"])
        self.assertEqual(r["started"], [])
        w = self._overrides()["toxic"]["classes"]["weather"]
        self.assertGreater(w["until"], until1)
        self.assertEqual(w["since"], first["at"])
        # the class pays again: no renewal, the action runs to its expiry ...
        self._stores([5.0] * 14, [4.0] * 14)
        r = self._run(now=later + timedelta(days=7))
        self.assertEqual(r["renewed"] + r["started"], [])
        self.assertIn("weather", self._overrides()["toxic"]["classes"])
        # ... and past it the defense is back on
        r = self._run(now=later + timedelta(days=ds.ACTION_DAYS + 1))
        self.assertEqual(self._overrides(), {})
        self.assertEqual(r["active"], [])

    def test_report_only_and_the_off_file(self):
        self._stores([-9.0] * 14, [6.0] * 14)
        r = self._run(apply=False)
        self.assertFalse(r["applied"])
        self.assertFalse(os.path.exists(os.path.join(self.sd, imm_defense.OVERRIDES_FILE)))
        self.assertEqual([a["scope"] for a in r["would_start"]], ["weather"])
        self.assertIn("WOULD go to logging only (not applied)", r["line"])
        open(os.path.join(self.sd, ds.OFF_FILE), "w").close()
        r = self._run(apply=True)
        self.assertFalse(r["applied"])
        self.assertTrue(r["off_file"])
        self.assertFalse(os.path.exists(os.path.join(self.sd, imm_defense.OVERRIDES_FILE)))

    def test_the_read_and_the_log_are_written(self):
        self._stores([1.0] * 14, [1.0] * 14)
        r = self._run()
        with open(os.path.join(self.sd, ds.SCORE_FILE)) as f:
            self.assertEqual(json.load(f)["line"], r["line"])
        with open(os.path.join(self.sd, ds.LOG_FILE)) as f:
            self.assertEqual(len(f.readlines()), 1)
        self.assertTrue(r["line"].startswith("14 d to 12-12: toxic side halt +$28, join wait +$14"))
        self.assertTrue(r["line"].endswith("nothing switched"))

    def test_email_only_when_an_action_starts(self):
        calls = []
        with mock.patch.object(ds.subprocess, "run",
                               side_effect=lambda *a, **k: calls.append(a) or
                               mock.Mock(returncode=0, stdout="sent", stderr="")):
            self._stores([1.0] * 14, [1.0] * 14)
            self.assertEqual(ds.email(self._run()), 0)
            self.assertEqual(calls, [])
            self._stores([-9.0] * 14, [6.0] * 14)
            ds.email(self._run())
            self.assertEqual(len(calls), 1)
            self.assertIn("toxic side halt (weather) to logging only until", calls[0][0][2])

    def test_main_reads_the_sandbox_folder(self):
        self._stores([1.0] * 14, [1.0] * 14)
        with mock.patch.dict(os.environ, {"IMM_STATUS_DIR": self.sd}):
            self.assertEqual(ds.status_dir(), self.sd)
            with mock.patch("sys.stdout"):
                self.assertEqual(ds.main(["--day", END.isoformat(), "--no-email"]), 0)
        self.assertTrue(os.path.exists(os.path.join(self.sd, ds.SCORE_FILE)))
        self.assertFalse(os.path.exists(os.path.join(self.sd, imm_defense.OVERRIDES_FILE)))


if __name__ == "__main__":
    unittest.main()
