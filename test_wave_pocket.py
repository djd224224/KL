"""wave_pocket tab names and the compact fills chart, and wave_pocket_publish's
outcome (Jack 2026-12-26: "Yes", to "Should I make the same fix in the Wave
Pocket's publish script?"). No network, no Claude run."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import imm_pocket_publish
import wave_pocket as wp
import wave_pocket_publish as pub

NOW = datetime(2026, 11, 11, 17, 30, tzinfo=timezone.utc)          # 12:30 PM ET 11/11
DASHES = [("w2028", 8773, "2028 election wave", None), ("pol1106", 8771, "Political wave 11/06", None),
          ("e1104", 8774, "11/04 election wave", None),
          ("w1109-control", 8777, "w1109-control", "2026-11-09T14:08:09Z"),
          ("w1111-elec2028", 8778, "w1111-elec2028", "2026-11-11T12:13:09Z"),
          ("w1111-w28", 8779, "w1111-w28", "2026-11-11T13:31:38Z"),
          ("w1111-pol", 8780, "w1111-pol", "2026-11-11T13:31:39Z"),
          ("w1111-statenom", 8781, "w1111-statenom", "2026-11-11T16:08:15Z")]


class TabNames(unittest.TestCase):
    def test_todays_two_waves_lead_and_say_so(self):
        """Jack 2026-11-11: "Name them clearly in wave pocket. I can't tell which are the 2
        waves from today" """
        got = wp.name_dashboards(DASHES, NOW)
        self.assertEqual([t for _i, _p, t, _a in got], [
            "Today #1 · 2028 primaries",
            "Today #2 · Senate/Gov nominees + state races",
            "11/09 · 2030 Senate & House control",
            "Relight group · old 2028 House races",
            "Relight group · 11/06 politics",
            "Since 11/06 · every 2028 market",
            "Since 11/06 · politics",
            "Since 11/06 · 11/04 wave + other listed"])
        about = {i: a for i, _p, _t, a in got}
        self.assertTrue(about["w1111-statenom"].endswith("(w1111-statenom, :8781)"))
        self.assertIn("INCLUDES today's 2028 primaries", about["w2028"])
        # the next day the same waves carry their date, not "Today"
        nxt = wp.name_dashboards(DASHES, datetime(2026, 11, 12, 17, 0, tzinfo=timezone.utc))
        self.assertEqual(nxt[0][2], "11/11 · Senate/Gov nominees + state races")   # newest first
        self.assertEqual(nxt[1][2], "11/11 · 2028 primaries")

    def test_an_unnamed_new_wave(self):
        got = wp.name_dashboards(DASHES + [("w1111-foo", 8782, "Foo things", "2026-11-11T17:00:00Z")], NOW)
        self.assertEqual(got[2][2], "Today #3 · Foo things")
        self.assertEqual(got[2][3], "(w1111-foo, :8782)")


class PublishOutcome(unittest.TestCase):
    def run_main(self, text, err, reply, url=pub.URL, rc=0):
        """main()'s exit code and its log line, for a run whose one publish came back with text."""
        evs = [{"type": "assistant", "message": {"content": [
                   {"type": "tool_use", "id": "a", "name": "Artifact", "input": {"action": "publish", "url": url}}]}},
               {"type": "user", "message": {"content": [
                   {"type": "tool_result", "tool_use_id": "a", "is_error": err, "content": text}]}},
               {"type": "result", "result": reply, "total_cost_usd": 0.188}]
        done = subprocess.CompletedProcess([], rc, "\n".join(json.dumps(e) for e in evs) if text else "", "")
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(pub, "LOG_FILE", os.path.join(d, "p.log")), mock.patch.object(pub, "OUT_DIR", d), \
                mock.patch.object(pub, "TOKEN_FILE", os.path.join(d, "none.txt")), \
                mock.patch.object(pub, "build", return_value="wave pocket built"), \
                mock.patch.object(pub.subprocess, "run", return_value=done) as run:
            code = pub.main([])
            cmd = run.call_args[0][0]
            self.assertEqual(cmd[cmd.index("--output-format") + 1:][:2], ["stream-json", "--verbose"])
            with open(pub.LOG_FILE, encoding="utf-8") as f:
                return code, f.read()

    def test_a_refused_publish_is_a_failure(self):
        for reply in ("UNCHANGED", "PUBLISHED"):
            code, line = self.run_main("Publish refused: nothing was merged or published", True, reply)
            self.assertEqual(code, 1)
            self.assertIn("FAILED: wave pocket built -> REFUSED: Publish refused: nothing was merged", line)

    def test_an_accepted_publish_of_this_page(self):
        code, line = self.run_main(f"Published C:/d/wave_pocket_page.html at {pub.URL} (Version 9)", None, "?")
        self.assertEqual(code, 0)
        self.assertIn(" ok: wave pocket built -> PUBLISHED version 9 (", line)
        # the IMM Pocket's page is not this page
        self.assertNotEqual(pub.URL, imm_pocket_publish.URL)
        code, line = self.run_main(f"Published C:/d/x.html at {imm_pocket_publish.URL} (Version 9)", None, "PUBLISHED")
        self.assertEqual(code, 1)
        self.assertIn("FAILED", line)

    def test_a_run_that_printed_nothing(self):
        code, line = self.run_main("", None, "", rc=1)
        self.assertEqual(code, 1)
        self.assertIn("(no reply) exit 1: non-JSON output", line)


if __name__ == "__main__":
    unittest.main()
