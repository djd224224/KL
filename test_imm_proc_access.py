"""imm_proc_access: the bot's own user can read and stop its chain again (2026-12-16).

Since the bot's task runs S4U (12/15 22:52Z) its processes' access lists name nothing the
desktop logon holds: from a normal PowerShell their command lines read empty and nothing can
stop them, so restart_imm.ps1 saw "no bot" and a landing's restart did nothing (12/16
13:52:54Z). The S4U shape is reproduced here on a real process: its access list is replaced by
one entry for another account (SYSTEM), which refuses this user exactly as the S4U chain does;
the grant must then give back read, the command line and stop -- and nothing more.
"""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import ctypes
import os
import subprocess
import sys
import unittest
from unittest import mock

import imm_proc_access as pa

ON_WIN = sys.platform == "win32"


def _restrict_to_system(pid):
    """The S4U shape: the access list of `pid` becomes one entry, SYSTEM may do everything."""
    k, a = pa._win()
    sid = ctypes.c_void_p()
    if not a.ConvertStringSidToSidW("S-1-5-18", ctypes.byref(sid)):
        raise OSError("ConvertStringSidToSid failed")
    try:
        return pa._set_dacl_entry(pid, sid, 0x1FFFFF, pa.SET_ACCESS, keep_old=False)
    finally:
        k.LocalFree(sid)


def _opens(pid, access):
    k, a = pa._win()
    h = k.OpenProcess(access, 0, int(pid))
    if h:
        k.CloseHandle(h)
        return True
    return False


@unittest.skipUnless(ON_WIN, "Windows access lists")
class TestGrantOnARealProcess(unittest.TestCase):

    def setUp(self):
        self.child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(self._end)

    def _end(self):
        # Popen's own handle was opened with every right at creation, whatever the list says now
        try:
            self.child.kill()
        except OSError:
            pass
        self.child.wait(timeout=30)

    def test_the_s4u_shape_refuses_and_the_grant_gives_back_read_and_stop(self):
        import psutil
        pid = self.child.pid
        self.assertIsNone(_restrict_to_system(pid))
        # what restart_imm.ps1 met on 12/16: no handle, no command line
        self.assertFalse(_opens(pid, pa.PROCESS_QUERY_LIMITED_INFORMATION))
        with self.assertRaises(psutil.AccessDenied):
            psutil.Process(pid).cmdline()
        self.assertIsNone(pa.grant(pid))
        self.assertTrue(_opens(pid, pa.PROCESS_QUERY_LIMITED_INFORMATION))
        self.assertIn("time.sleep(120)", " ".join(psutil.Process(pid).cmdline()))
        self.assertEqual(pa.allowed_mask(pid), pa.ACCESS)      # read and stop, nothing more
        psutil.Process(pid).terminate()                         # a new handle: the stop right
        self.assertIsNotNone(self.child.wait(timeout=30))

    def test_the_grant_keeps_every_entry_already_there(self):
        pid = self.child.pid
        before = pa.allowed_mask(pid)
        self.assertIsNotNone(before)
        self.assertIsNone(pa.grant(pid))
        self.assertEqual(pa.allowed_mask(pid) & before, before)

    def test_a_process_that_is_gone_is_a_reason_not_an_exception(self):
        why = pa.grant(4294967292)
        self.assertIsInstance(why, str)
        self.assertIn("OpenProcess", why)


class FakeProc:
    def __init__(self, pid, name, parent=None, boom=False):
        self.pid, self._name, self._parent, self._boom = pid, name, parent, boom

    def name(self):
        return self._name

    def parent(self):
        if self._boom:
            raise RuntimeError("unreadable")
        return self._parent


def _bot_chain():
    svc = FakeProc(2360, "svchost.exe")
    ws = FakeProc(187680, "wscript.exe", svc)
    ps = FakeProc(139944, "powershell.exe", ws)
    cmd = FakeProc(192708, "cmd.exe", ps)
    return FakeProc(164884, "python.exe", cmd)


class TestTheChain(unittest.TestCase):

    def test_it_walks_up_to_the_tasks_wscript_and_stops_at_the_scheduler(self):
        # the 12/16 chain, as Win32_Process listed it
        self.assertEqual(pa.chain(_bot_chain()), [
            (164884, "python.exe"), (192708, "cmd.exe"),
            (139944, "powershell.exe"), (187680, "wscript.exe")])

    def test_names_match_in_any_case_and_an_unreadable_parent_ends_it(self):
        top = FakeProc(5, "WScript.exe", FakeProc(6, "explorer.exe"))
        self.assertEqual(pa.chain(FakeProc(1, "python.exe", FakeProc(2, "CMD.EXE", top))),
                         [(1, "python.exe"), (2, "CMD.EXE"), (5, "WScript.exe")])
        self.assertEqual(pa.chain(FakeProc(1, "python.exe", boom=True)), [(1, "python.exe")])

    def test_a_runaway_parent_loop_is_cut(self):
        a = FakeProc(1, "cmd.exe")
        a._parent = a
        self.assertEqual(len(pa.chain(a)), pa.CHAIN_MAX)

    @unittest.skipUnless(ON_WIN, "psutil chain of this process")
    def test_the_real_chain_starts_with_this_process(self):
        self.assertEqual(pa.chain()[0][0], os.getpid())


class TestOpenChain(unittest.TestCase):

    def test_every_process_of_the_chain_is_granted(self):
        seen = []
        rows = pa.open_chain(_bot_chain(), grant_fn=lambda pid: seen.append(pid) or None)
        self.assertEqual(seen, [164884, 192708, 139944, 187680])
        self.assertEqual(pa.summary(rows), "chain access: its own user may read and stop "
                         "python.exe 164884, cmd.exe 192708, powershell.exe 139944, wscript.exe 187680")

    def test_a_refusal_is_named_and_the_rest_still_granted(self):
        rows = pa.open_chain(_bot_chain(),
                             grant_fn=lambda pid: "OpenProcess: error 5" if pid == 187680 else None)
        line = pa.summary(rows)
        self.assertIn("may read and stop python.exe 164884", line)
        self.assertIn("! not granted: wscript.exe 187680 (OpenProcess: error 5)", line)

    def test_an_unreadable_chain_is_a_row_not_an_exception(self):
        def boom(proc):
            raise ImportError("No module named 'psutil'")
        rows = pa.open_chain(chain_fn=boom, grant_fn=lambda pid: None)
        self.assertEqual(len(rows), 1)
        self.assertIn("the chain could not be read", pa.summary(rows))

    def test_the_off_switch(self):
        with mock.patch.object(pa, "ENABLE", False):
            self.assertEqual(pa.open_chain(_bot_chain(), grant_fn=lambda pid: None), [])
            self.assertEqual(pa.summary([]), "chain access: off (IMM_CHAIN_ACCESS=0)")


if __name__ == "__main__":
    unittest.main()
