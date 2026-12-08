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


def _off_block() -> str:
    """The script's off-list parse through Get-PageAction, as the script has it."""
    with open(SCRIPT, encoding="utf-8") as fh:
        text = fh.read().replace("\r\n", "\n")
    m = re.search(r"(?s)# -- off list parse --\n(.*?)# -- end off list parse --\n", text)
    if not m:
        raise AssertionError("pvd_watch_keepalive.ps1 has no off list parse block")
    return m.group(1)


FAKE_PAGES = '''import os, sys
here = os.path.dirname(os.path.abspath(__file__))
open(os.path.join(here, "called.txt"), "a").write("pages\\n")
if sys.argv[1:] != ["pages"]:
    sys.exit(9)
rc = int(open(os.path.join(here, "rc.txt")).read())
if rc == 0:
    sys.stdout.write(open(os.path.join(here, "rows.txt")).read())
else:
    sys.stderr.write("pages: cannot read the wave list\\n")
sys.exit(rc)
'''
ROWS = ("8777 w1109-control 0 -\n"
        "8778 w1111-elec2028 975 2026-12-12T23:10:49Z\n"
        "8780 w1111-pol 3 2026-12-20T05:00:00Z\n"
        "8781 w1111-statenom 0 -\n"
        "8783 w1114-cryptoev 12 2026-12-10T05:00:00Z\n"
        "8784 w1119-inx 238 2026-12-10T05:00:00Z\n"
        "garbage line the keepalive skips\n")
OFF = ("# a comment line\n"
       "8774  # 11/04 election wave (no registry wave)\n"
       "8780  off  # off for good, even in its wave's period\n"
       "8781  # w1111-statenom (0 live entries)\n"
       "8783  on 2026-12-04T02:00Z 2026-12-06T05:15Z  # a window that has passed\n"
       "8784  # w1119-inx\n"
       "8785  on 2026-12-08T00:00Z 2026-12-09T00:00Z  # inside its window\n")
PORTS = (8774, 8777, 8778, 8780, 8781, 8783, 8784, 8785)


class OffListPeriodPages(unittest.TestCase):
    """Jack 2026-12-08, of "Build the keepalive change so a wave's page comes up by itself
    while that wave has a live period?": "Yes, build it". Runs the script's own off-list
    block (never the keepalive, which stops and starts processes) in each PowerShell, on a
    stand-in pvd_waves.py that prints `pages` rows or fails."""

    def _shells(self):
        found = [s for s in ("pwsh", "powershell") if shutil.which(s)]
        if not found:
            self.skipTest("no PowerShell on this machine")
        return found

    def _probe(self, shell: str, off: str, rc: int = 0, rows: str = ROWS):
        with tempfile.TemporaryDirectory() as kl:
            with open(os.path.join(kl, "pvd_waves.py"), "w", encoding="utf-8") as fh:
                fh.write(FAKE_PAGES)
            with open(os.path.join(kl, "rc.txt"), "w") as fh:
                fh.write(str(rc))
            with open(os.path.join(kl, "rows.txt"), "w") as fh:
                fh.write(rows)
            with open(os.path.join(kl, "dash_off.txt"), "w") as fh:
                fh.write(off)
            ports = ",".join(str(p) for p in PORTS)
            body = (
                "$ErrorActionPreference = 'Continue'\n"
                f"$KL = '{kl}'\n$Py = '{sys.executable}'\n"
                f"$OffFile = '{os.path.join(kl, 'dash_off.txt')}'\n"
                "$NowU = [datetime]::SpecifyKind([datetime]'2026-12-08 23:30:00', 'Utc')\n"
                "$stamp = 'T'\nfunction Say($m) { \"SAY $m\" }\n$AutoOnly = $false\n"
                + _off_block() +
                "'OFF ' + (($OffPorts | Sort-Object) -join ',')\n"
                "'HARD ' + (($HardOff | Sort-Object) -join ',')\n"
                "'WINDOW ' + (($OnWindow.Keys | Sort-Object) -join ',')\n"
                "foreach ($k in ($AutoOn.Keys | Sort-Object)) { \"AUTO $k $($AutoOn[$k])\" }\n"
                f"foreach ($p in {ports}) {{ \"ACT $p $(Get-PageAction $p)\" }}\n"
                "$AutoOnly = $true\n"
                f"foreach ($p in {ports}) {{ \"ONLY $p $(Get-PageAction $p)\" }}\n")
            path = os.path.join(kl, "probe.ps1")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body)
            r = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path],
                               capture_output=True, text=True, timeout=120)
            if r.returncode != 0:
                raise AssertionError(f"{shell} exited {r.returncode}: {r.stderr[-400:]}")
            called = os.path.exists(os.path.join(kl, "called.txt"))
        lines = r.stdout.strip().splitlines()
        acts = {int(x.split()[1]): x.split()[2] for x in lines if x.startswith("ACT ")}
        only = {int(x.split()[1]): x.split()[2] for x in lines if x.startswith("ONLY ")}
        return lines, acts, only, called

    def test_an_off_list_page_runs_while_its_wave_has_a_period(self):
        for shell in self._shells():
            with self.subTest(shell=shell):
                lines, acts, only, called = self._probe(shell, OFF)
                self.assertTrue(called)
                self.assertIn("OFF 8774,8780,8781,8783,8784", lines)
                self.assertIn("HARD 8780", lines)
                self.assertIn("WINDOW 8785", lines)
                self.assertIn("AUTO 8784 w1119-inx has 238 market(s) in a running period, to "
                              "2026-12-10T05:00:00Z", lines)
                self.assertIn("AUTO 8783 w1114-cryptoev has 12 market(s) in a running period, to "
                              "2026-12-10T05:00:00Z", lines)
                self.assertEqual(acts, {
                    8774: "off",     # no registry wave: off as before
                    8777: "run",     # not on the list
                    8778: "run",     # not on the list (a period too)
                    8780: "off",     # "8780 off": off even with 3 in a running period
                    8781: "off",     # its wave has none
                    8783: "auto",    # a dated window that has passed, but a period now
                    8784: "auto",    # the S&P wave's period
                    8785: "run"})    # inside its dated window
                # -AutoOnly touches only the pages a period brings back
                self.assertEqual(only, {p: ("auto" if p in (8783, 8784) else "skip") for p in PORTS})
                self.assertFalse([x for x in lines if x.startswith("SAY")])

    def test_a_failed_pages_read_leaves_off_list_pages_as_they_are(self):
        for shell in self._shells():
            with self.subTest(shell=shell):
                lines, acts, only, called = self._probe(shell, OFF, rc=2)
                self.assertTrue(called)
                self.assertIn("SAY T keepalive: pvd_waves.py pages exited 2 -- off-list pages left "
                              "as they are this pass", lines)
                self.assertFalse([x for x in lines if x.startswith("AUTO")])
                self.assertEqual(acts, {8774: "hold", 8777: "run", 8778: "run", 8780: "off",
                                        8781: "hold", 8783: "hold", 8784: "hold", 8785: "run"})
                self.assertEqual(set(only.values()), {"skip"})

    def test_no_soft_line_no_read(self):
        for shell in self._shells():
            with self.subTest(shell=shell):
                lines, acts, only, called = self._probe(shell, "8780 off\n8784   off # both for good\n")
                self.assertFalse(called)
                self.assertEqual((acts[8780], acts[8784], acts[8777]), ("off", "off", "run"))
                self.assertEqual(set(only.values()), {"skip"})
                # an empty list: nothing off, no read
                lines, acts, only, called = self._probe(shell, "# nothing\n")
                self.assertFalse(called)
                self.assertEqual(set(acts.values()), {"run"})

    def test_the_task_runs_it_again_last_with_autoonly(self):
        with open(os.path.join(HERE, "run_pvd_scan_waves.cmd"), encoding="utf-8") as fh:
            lines = [x for x in fh.read().splitlines() if x.strip()]
        runs = [i for i, x in enumerate(lines) if "pvd_watch_keepalive.ps1" in x and not x.startswith("rem")]
        self.assertEqual(len(runs), 2)
        self.assertTrue(lines[runs[0]].endswith('pvd_watch_keepalive.ps1" > nul 2>&1'))       # pass 0
        self.assertEqual(runs[1], len(lines) - 1)                                             # the last line
        self.assertTrue(lines[-1].endswith('pvd_watch_keepalive.ps1" -AutoOnly > nul 2>&1'))
        with open(SCRIPT, encoding="utf-8") as fh:
            text = fh.read()
        self.assertRegex(text, r"(?m)^param\(\[switch\]\$AutoOnly\)\s*$")


if __name__ == "__main__":
    unittest.main()
