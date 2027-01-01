"""THE TWO ACCOUNTS, FOR THE REPORTS (imm_two_accounts): which accounts a report covers,
and a reader signed by each account's own key that never leaves the process signing as
the other one. No network, no live folder."""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import imm_account
import imm_two_accounts as two

KA, KB = "aaaaaaaa-0000-0000-0000-000000000001", "bbbbbbbb-0000-0000-0000-000000000002"


class TestAccounts(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="imm_rep_")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def _b(self):
        d = two.status_dir("b", self.root)
        os.makedirs(d)
        open(os.path.join(d, two.STATE_FILE), "w").close()

    def test_b_is_covered_once_its_bot_has_saved_a_state(self):
        self.assertEqual(two.accounts(self.root, environ={}), ["a"])
        self._b()
        self.assertEqual(two.accounts(self.root, environ={}), ["a", "b"])
        self.assertEqual(two.accounts(self.root, environ={"IMM_REPORT_B": "0"}), ["a"])

    def test_bs_folder_beside_any_a_folder(self):
        self._b()
        a = two.status_dir("a", self.root)
        self.assertEqual(two.sibling_dir(a), two.status_dir("b", self.root))
        self.assertEqual(two.accounts(a_dir=a + os.sep, environ={}), ["a", "b"])


class TestReadsAs(unittest.TestCase):
    def setUp(self):
        sys.modules.pop("kalshi_reads_b", None)
        self.addCleanup(sys.modules.pop, "kalshi_reads_b", None)
        p = mock.patch.object(imm_account, "user_env", lambda n: None)
        p.start()
        self.addCleanup(p.stop)

    def _env(self, **kv):
        keep = {k: v for k, v in os.environ.items() if "KALSHI" not in k and k != "IMM_INSTANCE"}
        return mock.patch.dict(os.environ, {**keep, **kv}, clear=True)

    def test_each_account_signs_with_its_own_key(self):
        with self._env(IMM_KALSHI_API_KEY_ID=KA, IMM_KALSHI_PRIVATE_KEY_PATH="a.pem",
                       IMM_B_KALSHI_API_KEY_ID=KB, IMM_B_KALSHI_PRIVATE_KEY_PATH="b.pem"):
            b = two.reads_as("b")
            self.assertEqual(b.KEY_ID, KB)
            self.assertNotIn("IMM_INSTANCE", os.environ)
            self.assertIs(two.reads_as("b"), b)
            self.assertIsNot(sys.modules.get("kalshi_reads"), b)

    def test_an_unset_or_shared_key_is_refused(self):
        with self._env():
            self.assertRaises(RuntimeError, two.reads_as, "b")
        with self._env(IMM_KALSHI_API_KEY_ID=KA, IMM_KALSHI_PRIVATE_KEY_PATH="a.pem",
                       IMM_B_KALSHI_API_KEY_ID=KA, IMM_B_KALSHI_PRIVATE_KEY_PATH="a.pem"):
            self.assertRaises(RuntimeError, two.reads_as, "b")


if __name__ == "__main__":
    unittest.main()
