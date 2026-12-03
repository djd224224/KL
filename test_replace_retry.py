"""replace_retry: the wave pipeline's file swaps wait out a reader (Jack 2026-11-25: "Yes, add the retry")."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

import replace_retry as rr


class TestReplaceRetry(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.dst = os.path.join(self.d, "list.json")
        self.tmp = self.dst + ".tmp"
        with open(self.dst, "w") as fh:
            fh.write("old")
        with open(self.tmp, "w") as fh:
            fh.write("new")

    def read(self):
        with open(self.dst) as fh:
            return fh.read()

    def test_first_try(self):
        self.assertEqual(rr.replace_retry(self.tmp, self.dst), 0)
        self.assertEqual(self.read(), "new")
        self.assertFalse(os.path.exists(self.tmp))

    def test_a_lock_that_clears_is_retried(self):
        real = os.replace
        calls = []

        def flaky(s, d):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(5, "Access is denied")
            real(s, d)
        slept = []
        with mock.patch.object(rr.os, "replace", side_effect=flaky):
            n = rr.replace_retry(self.tmp, self.dst, tries=5, wait=0.01, sleep=slept.append)
        self.assertEqual((n, len(slept), self.read()), (2, 2, "new"))

    def test_a_lock_that_stays_raises_after_the_tries(self):
        slept = []
        with mock.patch.object(rr.os, "replace", side_effect=PermissionError(5, "Access is denied")):
            with self.assertRaises(PermissionError):
                rr.replace_retry(self.tmp, self.dst, tries=4, wait=0.01, sleep=slept.append)
        self.assertEqual(len(slept), 3)
        self.assertEqual(self.read(), "old")

    def test_other_errors_are_not_retried(self):
        slept = []
        with self.assertRaises(FileNotFoundError):
            rr.replace_retry(self.tmp + ".missing", self.dst, tries=5, wait=0.01, sleep=slept.append)
        self.assertEqual(slept, [])

    @unittest.skipUnless(sys.platform == "win32", "the reader lock is a Windows behaviour")
    def test_a_real_reader_holding_the_file_on_windows(self):
        fh = open(self.dst)                          # a reader, as the bot holds the list
        with self.assertRaises(PermissionError):
            os.replace(self.tmp, self.dst)           # what the pass did before: fails outright
        threading.Timer(0.6, fh.close).start()       # the reader finishes
        n = rr.replace_retry(self.tmp, self.dst, tries=40, wait=0.05)
        self.assertGreater(n, 0)
        self.assertEqual(self.read(), "new")


if __name__ == "__main__":
    unittest.main()
