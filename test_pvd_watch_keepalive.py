"""pvd_watch_keepalive.ps1 hands imm_pvd_watch a go-live time it can read, whichever
PowerShell runs it (2026-12-07: a keepalive run from PowerShell 7 passed
'11/11/2026 12:13:09' and :8778 and :8782 died on startup).

Runs the script's own ConvertTo-IsoUtc in each PowerShell on this box (skipped where
there is none) on what that shell's ConvertFrom-Json makes of the registry's text, and
parses the result the way imm_pvd_watch does. Never runs the keepalive itself.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-12-08)
imm_test_sandbox.install()  # before any KL import (test_imm_test_sandbox: every test module)
SCRIPT = os.path.join(HERE, "pvd_watch_keepalive.ps1")
GO_LIVE = "2026-11-11T12:13:09Z"


def _function_text() -> str:
    with open(SCRIPT, encoding="utf-8") as fh:
        text = fh.read()
    m = re.search(r"(?s)function ConvertTo-IsoUtc\(\$v\) \{.*?\n\}\n", text.replace("\r\n", "\n"))
    if not m:
        raise AssertionError("pvd_watch_keepalive.ps1 has no ConvertTo-IsoUtc")
    return m.group(0)


def _run(shell: str, body: str) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "probe.ps1")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(_function_text() + body)
        r = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path],
                           capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise AssertionError(f"{shell} exited {r.returncode}: {r.stderr[-400:]}")
    return r.stdout.strip()


class GoLiveIsIsoInEveryShell(unittest.TestCase):
    def _shells(self):
        found = [s for s in ("pwsh", "powershell") if shutil.which(s)]
        if not found:
            self.skipTest("no PowerShell on this machine")
        return found

    def test_the_registry_text_comes_back_as_the_watch_reads_it(self):
        body = ("$w = '{\"go_live\": \"%s\"}' | ConvertFrom-Json\n"
                "ConvertTo-IsoUtc $w.go_live\n") % GO_LIVE
        for shell in self._shells():
            with self.subTest(shell=shell):
                out = _run(shell, body)
                self.assertEqual(out, GO_LIVE)
                # imm_pvd_watch's own parse of PVD_WATCH_GO_LIVE
                parsed = datetime.fromisoformat(out.replace("Z", "+00:00"))
                self.assertEqual(parsed, datetime(2026, 11, 11, 12, 13, 9, tzinfo=timezone.utc))

    def test_a_datetime_of_any_kind_is_written_in_utc(self):
        body = ("ConvertTo-IsoUtc ([datetime]::SpecifyKind([datetime]'2026-11-11 12:13:09', 'Utc'))\n"
                "ConvertTo-IsoUtc ([datetime]'2026-11-11 12:13:09')\n"
                "ConvertTo-IsoUtc ([datetime]::SpecifyKind([datetime]'2026-11-11 12:13:09', 'Utc').ToLocalTime())\n")
        for shell in self._shells():
            with self.subTest(shell=shell):
                self.assertEqual(_run(shell, body).splitlines(), [GO_LIVE] * 3)


if __name__ == "__main__":
    unittest.main()
