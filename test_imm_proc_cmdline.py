"""imm_proc_cmdline.ps1: the command line WMI can't read (Jack 2026-12-17: "Build it").

After the bot's chain grant went live (12/16 20:51Z) a normal shell could open the S4U bot with
query-limited, terminate and synchronize rights, but its read rights stayed denied (the bot runs
above the shell's integrity level), so WMI's Win32_Process.CommandLine still read empty and
restart_imm.ps1, the watchdog and the health alert stayed blind. The same shape is built here on
a real process -- its access list is SYSTEM plus this user's query-limited, terminate and
synchronize rights, nothing else -- and the helper must name it, under Windows PowerShell 5.1
and PowerShell 7 alike.
"""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import imm_proc_access as pa

HERE = os.path.dirname(os.path.abspath(__file__))
HELPER = os.path.join(HERE, "imm_proc_cmdline.ps1")
ON_WIN = sys.platform == "win32"
EDITIONS = [e for e in ("powershell", "pwsh") if shutil.which(e)]
LIVE_SHAPE = 0x1000 | 0x00100000 | 0x0001     # query-limited, synchronize, terminate (12/16)


def hide_like_the_s4u_bot(pid, grant=True):
    """The live bot as a normal shell met it on 12/16 after the grant: SYSTEM may do everything
    and this user only query-limited, synchronize and terminate (grant=False: SYSTEM alone, a
    chain that has granted nothing yet). Returns None, or the reason it could not."""
    k, a = pa._win()
    system = ctypes.c_void_p()
    if not a.ConvertStringSidToSidW("S-1-5-18", ctypes.byref(system)):
        return "ConvertStringSidToSid failed"
    try:
        err = pa._set_dacl_entry(pid, system, 0x1FFFFF, pa.SET_ACCESS, keep_old=False)
    finally:
        k.LocalFree(system)
    if err or not grant:
        return err
    buf, sid = pa.user_sid()
    return pa._set_dacl_entry(pid, sid, LIVE_SHAPE, pa.GRANT_ACCESS, keep_old=True)


def spawn(*extra):
    """A python that sleeps, with `extra` on its command line."""
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", *extra])


def end(child):
    # Popen's own handle was opened with every right at creation, whatever the list says now
    try:
        child.kill()
    except OSError:
        pass
    child.wait(timeout=30)


PROBE = r"""
param([int]$P, [int]$Gone, [string]$Helper)
. $Helper
$w = @(Get-CimInstance Win32_Process -Filter "ProcessId=$P")
$f = @(Add-QueryLimitedCommandLines $w)
$fake = @(
    [pscustomobject]@{ ProcessId = $P; Name = 'python.exe'; CommandLine = 'already read' },
    [pscustomobject]@{ ProcessId = $P; Name = 'notepad.exe'; CommandLine = '' },
    [pscustomobject]@{ ProcessId = $P; Name = 'pythonw.exe'; CommandLine = ''; ParentProcessId = 7 },
    [pscustomobject]@{ ProcessId = $Gone; Name = 'python.exe'; CommandLine = '' }
)
$g = @(Add-QueryLimitedCommandLines $fake)
@{ wmi_found = $w.Count; wmi = [string]$w[0].CommandLine
   filled = [string]$f[0].CommandLine; parent = [int]$f[0].ParentProcessId; name = [string]$f[0].Name
   direct = [string](Get-QueryLimitedCommandLine $P)
   kept = [string]$g[0].CommandLine; other_name = [string]$g[1].CommandLine
   pythonw = [string]$g[2].CommandLine; pythonw_parent = [int]$g[2].ParentProcessId
   gone = [string]$g[3].CommandLine; count = $g.Count } | ConvertTo-Json -Compress
"""


@unittest.skipUnless(ON_WIN and EDITIONS, "Windows PowerShell and access lists")
class TestTheCommandLineWmiCantRead(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm_proc_cmdline_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.probe = os.path.join(self.dir, "probe.ps1")
        with open(self.probe, "w", encoding="utf-8-sig") as f:
            f.write(PROBE)
        gone = spawn()
        end(gone)
        self.gone = gone.pid
        self.marker = f"kl-cmdline-probe-{os.getpid()}"
        self.child = spawn(self.marker)
        self.addCleanup(end, self.child)

    def run_probe(self, edition, env=None):
        p = subprocess.run([edition, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-File", self.probe, "-P", str(self.child.pid), "-Gone", str(self.gone),
                            "-Helper", HELPER], capture_output=True, text=True, timeout=180,
                           env=env)
        lines = [ln for ln in p.stdout.splitlines() if ln.startswith("{")]
        self.assertTrue(lines, edition + ": " + p.stdout + p.stderr)
        return json.loads(lines[-1])

    def test_wmi_reads_it_empty_and_the_query_limited_read_names_it(self):
        self.assertIsNone(hide_like_the_s4u_bot(self.child.pid))
        for ed in EDITIONS:
            with self.subTest(edition=ed):
                r = self.run_probe(ed)
                # the blind case, reproduced: listed, with an empty command line
                self.assertEqual((r["wmi_found"], r["wmi"]), (1, ""), r)
                self.assertIn(self.marker, r["filled"], r)
                self.assertIn(self.marker, r["direct"], r)
                self.assertEqual((r["name"], r["parent"]), ("python.exe", os.getpid()), r)
                # what it leaves alone: a line already read, another program, a gone pid
                self.assertEqual((r["kept"], r["other_name"], r["gone"], r["count"]),
                                 ("already read", "", "", 4), r)
                self.assertIn(self.marker, r["pythonw"], r)
                self.assertEqual(r["pythonw_parent"], 7, r)       # the copy keeps every field

    def test_the_off_switch_leaves_wmis_rows(self):
        self.assertIsNone(hide_like_the_s4u_bot(self.child.pid))
        env = dict(os.environ, IMM_CMDLINE_FALLBACK="0")
        r = self.run_probe(EDITIONS[0], env)
        self.assertEqual((r["wmi"], r["filled"]), ("", ""), r)

    def test_a_chain_that_granted_nothing_stays_unread(self):
        """SYSTEM alone (a chain whose python has not granted yet): no handle opens, the row stays
        empty, and the callers keep calling it unseen, never gone."""
        self.assertIsNone(hide_like_the_s4u_bot(self.child.pid, grant=False))
        r = self.run_probe(EDITIONS[0])
        self.assertEqual((r["wmi_found"], r["wmi"], r["filled"], r["direct"]), (1, "", "", ""), r)

    def test_an_open_process_reads_the_same_both_ways(self):
        r = self.run_probe(EDITIONS[0])
        self.assertIn(self.marker, r["wmi"], r)
        self.assertEqual(r["filled"], r["wmi"], r)          # WMI's own row, untouched


if __name__ == "__main__":
    unittest.main()
