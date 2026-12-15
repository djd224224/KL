"""THE BOOT PROBE's tests (2026-12-15). It must answer, never raise, and never trade."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import imm_test_sandbox  # noqa: E402
imm_test_sandbox.install()  # before any KL import: never the live run-logs (test_imm_test_sandbox: every test module)

import imm_boot_probe as P  # noqa: E402


class TestProbe(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.out = mock.patch.object(P, "OUT_DIR", os.path.join(self.d, "boot-probe"))
        self.out.start()

    def tearDown(self):
        self.out.stop()
        shutil.rmtree(self.d, ignore_errors=True)

    def _probe(self, env=None, key=None, status=None, launcher=None):
        """Run probe() with each outside piece stubbed."""
        le = mock.MagicMock()
        le.apply_launcher_env.side_effect = launcher
        kr = mock.MagicMock()
        kr.load_private_key.side_effect = key
        kr.read.side_effect = status
        with mock.patch.dict(sys.modules, {"imm_launcher_env": le, "kalshi_reads": kr}), \
                mock.patch.dict(os.environ, env if env is not None else {}, clear=True):
            return P.probe()

    ENV_OK = {"IMM_ORDER_TTL_SECS": "1800", "IMM_LADDER_MODE": "atref",
              "ALERT_EMAIL_FROM": "x", "ALERT_EMAIL_PASSWORD": "y",
              "CLOUDSDK_PYTHON": "z", "KALSHI_PRIVATE_KEY_PATH": "k", "USERNAME": "jackd"}

    def test_a_good_context_says_so(self):
        row = self._probe(env=self.ENV_OK, status=[{"trading_active": True}])
        self.assertTrue(row["ok"])
        self.assertEqual(row["missing"], [])
        self.assertEqual(row["warn"], [])
        self.assertEqual(row["key"], "loaded")
        self.assertEqual(row["exchange_status"], "trading")
        self.assertIn("would have what it needs", row["verdict"])

    def test_a_missing_launcher_env_is_fatal(self):
        """The failure S4U would most likely cause: the user's env never arrives."""
        row = self._probe(env={"USERNAME": "jackd"}, status=[{"trading_active": True}])
        self.assertFalse(row["ok"])
        self.assertTrue(any("IMM_ORDER_TTL_SECS" in m for m in row["missing"]))
        self.assertTrue(any("IMM_LADDER_MODE" in m for m in row["missing"]))
        self.assertIn("would NOT work", row["verdict"])

    def test_an_unreadable_key_is_fatal_and_skips_the_call(self):
        row = self._probe(env=self.ENV_OK, key=[OSError("no key here")])
        self.assertFalse(row["ok"])
        self.assertIn("FAILED", row["key"])
        self.assertNotIn("exchange_status", row)      # no signed call without a key
        self.assertTrue(any("signing key" in m for m in row["missing"]))

    def test_a_failed_signed_read_is_fatal(self):
        row = self._probe(env=self.ENV_OK, status=[RuntimeError("401")])
        self.assertFalse(row["ok"])
        self.assertIn("FAILED", row["exchange_status"])

    def test_alert_env_only_warns(self):
        """Without ALERT_EMAIL_* the bot still trades -- alerts just go log-only."""
        env = {k: v for k, v in self.ENV_OK.items() if not k.startswith("ALERT_")}
        row = self._probe(env=env, status=[{"trading_active": False}])
        self.assertTrue(row["ok"])
        self.assertTrue(any("ALERT_EMAIL_FROM" in w for w in row["warn"]))
        self.assertEqual(row["exchange_status"], "not trading")

    def test_the_launcher_env_raising_is_recorded_not_raised(self):
        row = self._probe(env=self.ENV_OK, launcher=[RuntimeError("boom")],
                          status=[{"trading_active": True}])
        self.assertFalse(row["ok"])
        self.assertIn("FAILED", row["launcher_env"])

    def test_the_session_is_recorded(self):
        s = P.session_facts()
        self.assertIn("session_id", s)
        self.assertIsInstance(s["session_id"], int)   # 0 under S4U, 1+ interactive

    def test_a_crash_still_writes_a_row_and_exits_2(self):
        with mock.patch.object(P, "probe", side_effect=RuntimeError("x")):
            rc = P.main(["--quiet"])
        self.assertEqual(rc, 2)
        with open(os.path.join(P.OUT_DIR, "last.json"), encoding="utf-8") as fh:
            row = json.load(fh)
        self.assertFalse(row["ok"])
        self.assertIn("crashed", row["verdict"])

    def test_the_exit_code_tracks_the_verdict(self):
        with mock.patch.object(P, "probe", return_value={"at": "2026-12-15T00:00:00Z",
                                                         "ok": True, "verdict": "fine",
                                                         "session": {}}):
            self.assertEqual(P.main(["--quiet"]), 0)
        with mock.patch.object(P, "probe", return_value={"at": "2026-12-15T00:00:00Z",
                                                         "ok": False, "verdict": "nope",
                                                         "session": {}}):
            self.assertEqual(P.main(["--quiet"]), 1)

    def test_it_places_no_order(self):
        """The probe must never write to Kalshi: only one GET, and nothing else."""
        kr = mock.MagicMock()
        kr.read.return_value = {"trading_active": True}
        with mock.patch.dict(sys.modules, {"imm_launcher_env": mock.MagicMock(),
                                           "kalshi_reads": kr}), \
                mock.patch.dict(os.environ, self.ENV_OK, clear=True):
            P.probe()
        kr.read.assert_called_once_with("/exchange/status")
        for bad in ("post", "create_order", "place", "cancel", "delete"):
            self.assertFalse(getattr(kr, bad).called, bad)


class TestRegisterScripts(unittest.TestCase):
    """The two .ps1 files are the only way this reaches the box: pin what they promise."""

    def _read(self, name):
        with open(os.path.join(HERE, name), encoding="utf-8") as fh:
            return fh.read()

    def test_the_probe_task_is_s4u_and_boots(self):
        s = self._read("register_imm_boot_probe.ps1")
        self.assertIn("-LogonType S4U", s)
        self.assertIn("New-ScheduledTaskTrigger -AtStartup", s)
        self.assertIn("IsInRole", s)          # refuses unelevated rather than half-doing it

    def test_both_scripts_leave_evidence(self):
        """A RUN MUST LEAVE EVIDENCE: launched with -Verb RunAs the window closes the instant
        the script ends. On 12/15 a run left no task, no registration event and nothing on
        screen. Every run now transcripts to run-logs/boot-probe/register.log and pauses."""
        for name in ("register_imm_boot_probe.ps1", "register_imm_boot_trigger.ps1"):
            s = self._read(name)
            self.assertIn("Start-Transcript", s, name)
            self.assertIn("register.log", s, name)
            self.assertIn("function Done", s, name)
            # The window it tells you to open must stay open AND be able to load the script:
            # LocalMachine is RemoteSigned on this box, so an unsigned local .ps1 is refused
            # with UnauthorizedAccess unless the policy is relaxed for that process -- which is
            # what every run_*_hidden.vbs in the repo already does. On 2026-12-15 the line this
            # script printed omitted it and the elevated window refused.
            self.assertIn("-NoExit -ExecutionPolicy Bypass -File", s, name)
            # every exit goes through Done, so the transcript always closes
            bare = [n for n, L in enumerate(s.splitlines(), 1)
                    if L.strip().startswith("exit ") and "$code" not in L]
            self.assertEqual(bare, [], f"{name}: bare exit on line(s) {bare}")

    def test_an_empty_description_is_not_passed_through(self):
        """AN EMPTY DESCRIPTION IS NOT A DESCRIPTION: "KL incentive_mm" carries none, and
        Register-ScheduledTask rejects -Description "". Passing the task's own description
        straight through failed AFTER every guard had passed (2026-12-15)."""
        s = self._read("register_imm_boot_trigger.ps1")
        self.assertIn("IsNullOrWhiteSpace", s)
        self.assertIn("function New-RegArgs", s)
        # both registration calls must splat, not pass -Description blindly
        self.assertNotIn("-Description $task.Description", s)
        self.assertEqual(s.count("Register-ScheduledTask @reg"), 2)

    def test_the_trigger_script_is_gated_and_revertible(self):
        s = self._read("register_imm_boot_trigger.ps1")
        self.assertIn("last.json", s)                  # the probe gate
        self.assertIn("session_id -ne 0", s)           # an interactive probe proves nothing
        self.assertIn("-not $row.ok", s)
        self.assertIn("MaxAgeHours", s)
        self.assertIn("$Revert", s)
        self.assertIn("-LogonType Interactive", s)     # the revert path
        self.assertIn("MSFT_TaskLogonTrigger", s)      # the logon trigger is KEPT
        self.assertIn("IsInRole", s)


if __name__ == "__main__":
    unittest.main()
