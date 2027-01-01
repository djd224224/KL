"""THE SWITCH-OVER, REHEARSED (switch_rehearsal.py): its rules on temp folders and fake
keys. No network, no live folder, no real key."""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import base64
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import kalshi_key
import switch_rehearsal as sr

KB = "bbbbbbbb-0000-0000-0000-000000000002"
# a real dry line (2027-01-01)
PLACED = "2027-01-01 18:00:47Z [SOL-MAX] [DRY] place KXSOLMAXMON-SOL-27JAN31-7000 BID  8x @ 38c (as yes buy 38c)\n"


class TestSwitchRehearsal(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="switch_t_")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def _write(self, folder, **files):
        d = os.path.join(self.root, folder)
        os.makedirs(d, exist_ok=True)
        for n, t in files.items():
            with open(os.path.join(d, n.replace("__", ".")), "w", encoding="utf-8") as f:
                f.write(t)
        return d

    def test_the_key_id_setting_blocks_and_the_named_file_does_not(self):
        got = {what: st for st, what, _ in sr.key_rules({}, KB)}
        self.assertEqual(got.pop("crypto bots on KALSHI_API_KEY_ID = B's key"), "TRAP")
        self.assertEqual(set(got.values()), {"OK"}, got)

    def test_the_named_blob_carries_the_id_with_the_key(self):
        pem = b"-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----\n"
        raw = base64.b64decode(sr.named_blob(pem, KB))
        self.assertEqual(kalshi_key.named_id(raw), KB)
        self.assertTrue(raw.endswith(pem))

    def test_a_child_gets_no_key_no_login_and_no_live_folder(self):
        with mock.patch.dict(os.environ, {"KALSHI_PRIVATE_KEY_PATH": "x", "IMM_KALSHI_API_KEY_ID": "x",
                                          "ALERT_EMAIL_PASSWORD": "x", "WU_API_KEY": "x"}):
            env = sr.child_env(self.root, KALSHI_PRIVATE_KEY="k")
        for n in ("KALSHI_PRIVATE_KEY_PATH", "IMM_KALSHI_API_KEY_ID", "ALERT_EMAIL_PASSWORD", "WU_API_KEY"):
            self.assertNotIn(n, env)
        self.assertEqual(env["KALSHI_PRIVATE_KEY"], "k")
        for n in ("CMM_STATUS_DIR", "CUD_STATUS_DIR", "CAY_STATUS_DIR", "IMM_STATUS_DIR"):
            self.assertEqual(env[n], self.root)

    def test_a_child_that_tries_to_write_stops(self):
        for call in ("post('/x', {})", "delete('/x')"):
            rc, text = sr.run_child("import KalshiClientsBaseV2ApiKey_FIXED as K\n"
                                    f"K.ExchangeClient.__new__(K.ExchangeClient).{call}\nprint('SENT')",
                                    sr.child_env(self.root), 60)
            self.assertNotEqual(rc, 0)
            self.assertIn("REHEARSAL: a write was attempted", text)
            self.assertNotIn("SENT", text)

    def test_the_account_files_are_the_bots_own_never_an_input(self):
        import imm_sibling
        for n in sr.switch_accounts.ACCOUNT_FILES + sr.switch_accounts.DAY_SINKS:
            self.assertNotIn(n, imm_sibling.INPUT_FILES)
            self.assertIn(n, imm_sibling.OWN_FILES + ("status_incentive_mm.json",))

    def test_a_cloud_job_with_its_own_signer_or_a_strange_key_file_blocks(self):
        wf = self._write("wf", a__yml='echo "${{ secrets.KALSHI_PRIVATE_KEY }}" > Lisa_Kalshi.txt\npython good.py\n')
        sc = self._write("sc", good__py="from KalshiClientsBaseV2ApiKey_FIXED import X\nAPI_KEY=1",
                         own__py="API_KEY_ID = 1")
        self.assertEqual(sr.cloud(wf, sc)[0][0], "OK")
        self._write("wf", b__yml='echo "${{ secrets.KALSHI_PRIVATE_KEY }}" > other.pem\npython own.py\n')
        st, what, seen = sr.cloud(wf, sc)[0]
        self.assertEqual((st, what[:1]), ("BLOCK", "2"))
        self.assertIn("other.pem", seen)
        self.assertIn("own.py signs on its own", seen)

    def test_every_real_cloud_job_passes(self):
        self.assertEqual(sr.cloud()[0][0], "OK", sr.cloud()[0])

    def test_ready_wants_the_bots_own_setting_and_a_file_that_names_bs_key(self):
        repo = self._write("repo", **{n.replace(".", "__"): "build_client()" for n in sr.CRYPTO_BOTS})
        user = {"IMM_B_KALSHI_API_KEY_ID": KB}
        self.assertEqual([x[0] for x in sr.ready("", repo, user.get)], ["BLOCK", "NOTE"])
        for n in sr.CRYPTO_BOTS:
            self._write("repo", **{n.replace(".", "__"): "client = mm.build_bot_client()"})
        k = self._write("k", named__txt=f"Kalshi-Key-Id: {KB}\n", bare__txt="a key with no id line")
        for f, want in (("named.txt", "OK"), ("bare.txt", "NOTE"), ("gone.txt", "NOTE")):
            user[sr.CRYPTO_KEY_VAR] = os.path.join(k, f)
            self.assertEqual([x[0] for x in sr.ready("", repo, user.get)], ["OK", want], f)
        self.assertEqual(sr.ready("", None, user.get)[0][0], "OK")                # the real bots

    def test_the_email_rows_are_read_back_against_each_accounts_own_cash(self):
        row = "Account {}     $156,128.51    $152,714.57      $3,413.93 {:>14s}     +55,948.33\n"
        rowa = "Account {}     $163,088.60     $29,176.65    $133,862.90 {:>14s}     +89,188.60\n"
        cash = "CASH a 152714.57\nCASH b 29176.65\n"
        ok = cash + row.format("B", "-0.07") + rowa.format("A", "+1,204.11") + "EMAIL 0\n"
        self.assertEqual([x[0] for x in sr.email_lines(ok, "")], ["OK", "OK"])
        for bad in (ok.replace("-0.07", "from tomorrow"), ok.replace("CASH a 152714.57", "CASH a 29176.65"),
                    cash + rowa.format("A", "+1.00") + row.format("B", "+1.00") + "EMAIL 0\n",
                    ok.replace("EMAIL 0", "EMAIL 1")):
            self.assertIn("BLOCK", [x[0] for x in sr.email_lines(bad, "")])

    def test_a_child_past_its_time_keeps_what_it_said(self):
        rc, text = sr.run_child("import time\nprint('HALFWAY')\ntime.sleep(60)", sr.child_env(self.root), 8)
        self.assertIsNone(rc)
        self.assertIn("HALFWAY", text)

    def _mainbot(self, rc, text):
        with mock.patch.object(sr, "copies", return_value=(self._write("a"), self._write("b"), "2027-01-01")), \
                mock.patch.object(sr, "main_as_b", return_value={}), \
                mock.patch.object(sr, "run_child", return_value=(rc, text)):
            got = [x[0] for x in sr.mainbot(self.root)]
        shutil.rmtree(os.path.join(self.root, "keep"))
        return got

    def test_the_main_bots_verdicts(self):
        login = "SIGNS bbbbbbbb B\nADOPTED 10 10\n"
        start = login + "[IMM] mirror: caps over both accounts: the old account holds 2,515 market(s), not read yet\n"
        self.assertEqual(self._mainbot(0, start + "CYCLE 0 300\n"), ["OK"] * 4)
        self.assertEqual(self._mainbot(None, start), ["OK", "OK", "OK", "NOTE"])           # out of time: never OK
        self.assertEqual(self._mainbot(None, login), ["OK", "OK", "NOTE", "NOTE"])
        self.assertEqual(self._mainbot(0, login + "CYCLE 0 300\n")[2], "BLOCK")            # it must count them
        self.assertEqual(self._mainbot(1, start + "boom\n"), ["OK", "OK", "OK", "BLOCK"])
        self.assertEqual(self._mainbot(0, start + "x ! cycle error #1\nCYCLE 0 3\n")[3], "BLOCK")
        self.assertEqual(self._mainbot(0, "SIGNS aaaaaaaa A\nADOPTED 9 10\nCYCLE 0 3\n")[:2], ["BLOCK", "BLOCK"])

    def test_the_banner_is_not_an_order(self):
        banner = "=== run=1 market=SOL mode=DRY RUN (no orders will be placed; use --live to trade) ===\n"
        self.assertIn("idle", sr.would_quote(banner + "[SOL ud] no open weekly event on KXSOLD; idle"))
        self.assertEqual(sr.would_quote(banner + PLACED * 2), "2 orders it would place")

    def test_keep_is_a_flag_not_a_step(self):
        with mock.patch.dict(sr.STEPS, {"cloud": mock.Mock(return_value=[("OK", "x", "y")])}), \
                mock.patch.object(sr.tempfile, "mkdtemp", side_effect=lambda **_k: self._write("out")):
            self.assertEqual(sr.main(["cloud", "--keep"]), 0)
            self.assertTrue(os.path.isdir(os.path.join(self.root, "out")))
            self.assertEqual(sr.main(["cloud"]), 0)
            self.assertFalse(os.path.isdir(os.path.join(self.root, "out")))

    def test_families(self):
        for t, f in (("KXBTCMAXMON-BTC-27JAN31-1", "crypto bots"), ("KXSOLD-27JAN0117-T1", "crypto bots"),
                     ("KXBTCPRICE-27-1", "main bot"), ("KXHIGHNY-27JAN01-B1", "weather bots"),
                     ("KXLOWTCHI-27JAN01-B1", "weather bots"), ("KXCPI-27JAN-T0.1", "main bot")):
            self.assertEqual(sr.family(t), f, t)

    def test_a_heavy_step_is_not_run_short_of_memory(self):
        ran = mock.Mock(return_value=[("OK", "x", "y")])
        with mock.patch.object(sr, "free_mb", return_value=100), mock.patch.dict(sr.STEPS, {"convert": ran}):
            self.assertEqual(sr.main(["convert"]), 1)
        ran.assert_not_called()
        self.assertEqual(sr.main(["nonsense"]), 2)


if __name__ == "__main__":
    unittest.main()
