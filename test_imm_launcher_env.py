"""Tests for imm_launcher_env.py -- the live bot's env read the way
run_incentive_mm.ps1 builds it, the bot's own record of it, and the drift
between them. Temp folders only; no incentive_mm (Jack 2026-11-30: "Do this
task here: Mirror env_overrides size mults in the IMM emails")."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import imm_launcher_env as le

LAUNCHER = r'''param(
    [switch]$Probe,
    [string]$PollSecs = "10",
    [int]$Other = 3
)
$env:PYTHONIOENCODING = "utf-8"
$env:IMM_SUMMARY_EMAIL = "0"
$ProbeEnv = ""
if ($Probe) {
    $ProbeEnv = "set IMM_SCAN_TOP_N=0&& set IMM_FORCE_EVENTS=&& set IMM_X_SIZE_MULT=2&& set IMM_POLL_SECS=12&& set KALSHI_RATE_LIMIT_MS=25&& "
}
$EnvOverrides = Join-Path $Repo "run-logs\incentive-mm\env_overrides.txt"
if (Test-Path $EnvOverrides) {
    foreach ($ln in (Get-Content -Path $EnvOverrides -ErrorAction SilentlyContinue)) {
        if ($ln -match '^\s*(IMM_[A-Z0-9_]+_SIZE_MULT)=([0-9]+(\.[0-9]+)?)\s*$') {
            $ProbeEnv += "set $($Matches[1])=$($Matches[2])&& "
        }
    }
}
while ($true) {
    & cmd.exe /c "set PYTHONPATH=$UserSite&& set IMM_POLL_SECS=$PollSecs&& $ProbeEnv`"$Python`" `"$Repo\incentive_mm.py`" --live >> `"$log`" 2>&1"
}
'''

OVERRIDES = """# Jack's size overrides
IMM_X_SIZE_MULT=3
imm_snow_days_size_mult=10
IMM_RAIN_MONTHLY_SIZE_MULT=2.5
IMM_NOT_A_SIZE=7
IMM_BAD_SIZE_MULT=abc
IMM_NEG_SIZE_MULT=-1
   IMM_SPACED_SIZE_MULT=4
"""


class _Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="lenv_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, name, text, encoding="utf-8"):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding=encoding, newline="\r\n") as fh:
            fh.write(text)
        return p


class TestLauncherEnv(_Tmp):
    def test_the_four_sources_in_the_launchers_order(self):
        env = le.launcher_env(self.write("run.ps1", LAUNCHER), self.write("ov.txt", OVERRIDES))
        # 1 $env line, 2 the cmd line (the parameter's default), 3 $ProbeEnv, 4 the overrides
        self.assertEqual(env["IMM_SUMMARY_EMAIL"], "0")
        self.assertEqual(env["IMM_POLL_SECS"], "12")          # $ProbeEnv comes after the cmd line's own
        self.assertEqual(env["IMM_SCAN_TOP_N"], "0")
        self.assertEqual(env["KALSHI_RATE_LIMIT_MS"], "25")
        self.assertEqual(env["IMM_X_SIZE_MULT"], "3")         # the override wins over $ProbeEnv's 2
        self.assertEqual(env["IMM_SNOW_DAYS_SIZE_MULT"], "10")   # -match ignores case
        self.assertEqual(env["IMM_RAIN_MONTHLY_SIZE_MULT"], "2.5")
        self.assertEqual(env["IMM_SPACED_SIZE_MULT"], "4")
        for junk in ("IMM_NOT_A_SIZE", "IMM_BAD_SIZE_MULT", "IMM_NEG_SIZE_MULT", "PYTHONIOENCODING",
                     "PYTHONPATH"):
            self.assertNotIn(junk, env)
        self.assertIn("IMM_FORCE_EVENTS", env)
        self.assertIsNone(env["IMM_FORCE_EVENTS"])            # cmd's `set NAME=` unsets
        # the order applied: the overrides last
        self.assertEqual(list(env)[-4:], ["IMM_X_SIZE_MULT", "IMM_SNOW_DAYS_SIZE_MULT",
                                          "IMM_RAIN_MONTHLY_SIZE_MULT", "IMM_SPACED_SIZE_MULT"])

    def test_the_cmd_lines_parameter_when_probe_env_does_not_set_it(self):
        text = LAUNCHER.replace("set IMM_POLL_SECS=12&& ", "")
        env = le.launcher_env(self.write("run.ps1", text), os.path.join(self.tmp, "none.txt"))
        self.assertEqual(env["IMM_POLL_SECS"], "10")
        self.assertNotIn("IMM_X_SIZE_MULT_FROM_FILE", env)
        self.assertEqual(env["IMM_X_SIZE_MULT"], "2")         # no overrides file: $ProbeEnv's

    def test_no_launcher_is_nothing_and_a_bom_is_read(self):
        self.assertEqual(le.launcher_env(os.path.join(self.tmp, "missing.ps1")), {})
        p = self.write("ov.txt", "IMM_A_SIZE_MULT=5\n", encoding="utf-8-sig")
        self.assertEqual(le.overrides(p), {"IMM_A_SIZE_MULT": "5"})

    def test_the_real_launcher_still_parses(self):
        # the repo's own run_incentive_mm.ps1: a change of its format must fail here, not in an email
        env = le.launcher_env(le.LAUNCHER_PATH, os.path.join(self.tmp, "none.txt"))
        self.assertGreaterEqual(len(env), 30)
        for name in ("IMM_SUMMARY_EMAIL", "IMM_POLL_SECS", "IMM_COLLATERAL_BUDGET", "IMM_MAX_POSITION"):
            self.assertIn(name, env)
        self.assertEqual(env["IMM_SUMMARY_EMAIL"], "0")
        for name, val in env.items():
            self.assertEqual(name, name.upper())
            self.assertTrue(val is None or (val and "&" not in val and '"' not in val), (name, val))


class TestLeadOptIns(unittest.TestCase):
    def test_only_the_two_nhl_season_series_are_opted_in(self):
        # Jack 2027-01-01: "Yes", to the two NHL season-stat series and no other
        env = le.launcher_env(le.LAUNCHER_PATH, os.devnull)
        self.assertEqual(env.get("IMM_LEAD_NEW_FAMILY_OK"), "KXNHLSEASONPPTS,KXNHLSEASONGOALS")
        self.assertNotIn("IMM_LEAD_NEW_FAMILIES", env)


class TestRunlogs(_Tmp):
    def test_a_copy_without_run_logs_reads_the_live_boxs(self):
        # a worktree has no run-logs: a check run from one must still see the live overrides
        repo, live = os.path.join(self.tmp, "wt"), os.path.join(self.tmp, "kl")
        os.makedirs(os.path.join(live, "run-logs", "incentive-mm"))
        os.makedirs(repo)
        with mock.patch.object(le, "REPO", repo), mock.patch.object(le, "LIVE_KL", live):
            self.assertEqual(le._runlogs(), os.path.join(live, "run-logs", "incentive-mm"))
            here = os.path.join(repo, "run-logs", "incentive-mm")
            os.makedirs(here)
            open(os.path.join(here, "config_history_2026-11-30.jsonl"), "w").close()
            self.assertEqual(le._runlogs(), here)           # on the box: its own, beside the code


class TestApply(_Tmp):
    def test_sets_and_unsets_and_keeps_a_workflows_own(self):
        environ = {"IMM_FORCE_EVENTS": "", "IMM_STATUS_DIR": "C:/scratch", "IMM_X_SIZE_MULT": "1"}
        env = {"IMM_STATUS_DIR": "C:/live", "IMM_FORCE_EVENTS": None, "IMM_X_SIZE_MULT": "3",
               "IMM_NEW": "7", "IMM_GONE": None}
        done = le.apply(dict(env), environ)
        self.assertEqual(environ, {"IMM_STATUS_DIR": "C:/live", "IMM_X_SIZE_MULT": "3", "IMM_NEW": "7"})
        self.assertEqual(done, env)
        environ = {"IMM_STATUS_DIR": "C:/scratch", "IMM_FORCE_EVENTS": "x"}
        done = le.apply(dict(env), environ, keep_existing=True)
        self.assertEqual(environ, {"IMM_STATUS_DIR": "C:/scratch", "IMM_FORCE_EVENTS": "x",
                                   "IMM_X_SIZE_MULT": "3", "IMM_NEW": "7"})
        self.assertNotIn("IMM_STATUS_DIR", done)
        self.assertEqual(le.set_values(env, "IMM_"), {"IMM_STATUS_DIR": "C:/live", "IMM_X_SIZE_MULT": "3",
                                                      "IMM_NEW": "7"})


class TestNeverInATestProcess(_Tmp):
    """2026-12-07 (Jack: "Do this task here", to "Test isolation: new-programs test loads
    the live launcher env"): with the sandbox installed, apply_launcher_env reads the
    launcher and returns its env but puts nothing into os.environ; outside a test
    process it applies it as before."""

    PROBE = LAUNCHER.replace("set IMM_SCAN_TOP_N=0&& ", "set IMM_LENV_PIN_TEST=7&& ")

    def test_this_is_a_test_process(self):
        self.assertTrue(imm_test_sandbox.installed())
        self.assertTrue(le.in_test_sandbox())

    def test_it_reads_the_launcher_and_applies_nothing(self):
        lp = self.write("run_incentive_mm.ps1", self.PROBE)
        ov = self.write("env_overrides.txt", OVERRIDES)
        with mock.patch.dict(os.environ, {"IMM_FORCE_EVENTS": "kept"}):
            before = dict(os.environ)
            got = le.apply_launcher_env(launcher_path=lp, overrides_path=ov)
            self.assertEqual(got, le.launcher_env(lp, ov))
            self.assertEqual(got["IMM_LENV_PIN_TEST"], "7")
            self.assertIsNone(got["IMM_FORCE_EVENTS"])               # an unset, not applied
            self.assertEqual(dict(os.environ), before)

    def test_outside_a_test_process_it_applies(self):
        lp = self.write("run_incentive_mm.ps1", self.PROBE)
        ov = self.write("env_overrides.txt", OVERRIDES)
        with mock.patch.dict(os.environ, {"IMM_FORCE_EVENTS": "x"}),                 mock.patch.object(le, "in_test_sandbox", return_value=False):
            got = le.apply_launcher_env(launcher_path=lp, overrides_path=ov)
            self.assertEqual(os.environ.get("IMM_LENV_PIN_TEST"), "7")
            self.assertEqual(os.environ.get("IMM_X_SIZE_MULT"), "3")   # the override wins
            self.assertNotIn("IMM_FORCE_EVENTS", os.environ)           # cmd's `set NAME=`
            self.assertEqual(got["IMM_LENV_PIN_TEST"], "7")
        self.assertNotIn("IMM_LENV_PIN_TEST", os.environ)

    def test_no_sandbox_module_no_sandbox(self):
        with mock.patch.dict("sys.modules", {"imm_test_sandbox": None}):
            self.assertFalse(le.in_test_sandbox())


class TestToolKeys(_Tmp):
    """Jack 2026-12-30: "Yes", to moving the scan and pace tools to exact prices. A tool takes the
    bot's reward-estimate switch from the launcher, so one off switch covers both."""

    OFF = LAUNCHER.replace("set IMM_SCAN_TOP_N=0&& ", "set IMM_SCAN_TOP_N=0&& set IMM_REWARD_EST_EXACT=off&& ")

    def test_only_the_named_keys_and_never_over_the_tools_own(self):
        lp = self.write("run_incentive_mm.ps1", self.OFF)
        ov = self.write("env_overrides.txt", OVERRIDES)
        with mock.patch.dict(os.environ, {}), mock.patch.object(le, "in_test_sandbox", return_value=False):
            for k in ("IMM_REWARD_EST_EXACT", "IMM_SCAN_TOP_N", "IMM_X_SIZE_MULT"):
                os.environ.pop(k, None)
            self.assertEqual(le.apply_launcher_keys(launcher_path=lp, overrides_path=ov),
                             {"IMM_REWARD_EST_EXACT": "off"})
            self.assertEqual(os.environ.get("IMM_REWARD_EST_EXACT"), "off")
            self.assertNotIn("IMM_SCAN_TOP_N", os.environ)            # not a named key
            self.assertNotIn("IMM_X_SIZE_MULT", os.environ)
            os.environ["IMM_REWARD_EST_EXACT"] = "on"                 # the tool's own value wins
            self.assertEqual(le.apply_launcher_keys(launcher_path=lp, overrides_path=ov), {})
            self.assertEqual(os.environ["IMM_REWARD_EST_EXACT"], "on")
            os.environ.pop("IMM_REWARD_EST_EXACT", None)
            # a launcher that does not set it, or cannot be read: the tool's defaults
            plain = self.write("plain.ps1", LAUNCHER)
            self.assertEqual(le.apply_launcher_keys(launcher_path=plain, overrides_path=ov), {})
            self.assertEqual(le.apply_launcher_keys(launcher_path=os.path.join(self.tmp, "missing.ps1"),
                                                    overrides_path=ov), {})
            self.assertNotIn("IMM_REWARD_EST_EXACT", os.environ)

    def test_a_test_process_takes_nothing_from_the_launcher(self):
        lp = self.write("run_incentive_mm.ps1", self.OFF)
        self.assertTrue(le.in_test_sandbox())
        with mock.patch.dict(os.environ, {}):
            os.environ.pop("IMM_REWARD_EST_EXACT", None)
            self.assertEqual(le.apply_launcher_keys(launcher_path=lp), {})
            self.assertNotIn("IMM_REWARD_EST_EXACT", os.environ)


class TestBotRecord(_Tmp):
    def row(self, ts, run_id, mode="LIVE", **env):
        cfg = {"code:POLL_SECS": 10, "KALSHI_PRIVATE_KEY_PATH": "<redacted>",
               "IMM_SECRET_PATH": "<redacted>", **env}
        return json.dumps({"ts": ts, "run_id": run_id, "mode": mode, "config": cfg})

    def test_the_newest_live_row_and_nothing_redacted(self):
        self.write("config_history_2026-11-29.jsonl", self.row("2026-11-29T10:00:00+00:00", "old",
                                                               IMM_X_SIZE_MULT="2") + "\n")
        self.write("config_history_2026-11-30.jsonl", "\n".join([
            self.row("2026-11-30T09:00:00+00:00", "live", IMM_X_SIZE_MULT="3", IMM_POLL_SECS="10"),
            "not json",
            self.row("2026-11-30T09:30:00+00:00", "dry", mode="DRY RUN (no orders placed; --live to trade)",
                     IMM_X_SIZE_MULT="9")]) + "\n")
        meta, env = le.bot_record(self.tmp)
        self.assertEqual(meta["run_id"], "live")                # a dry run is not the bot
        self.assertEqual(env, {"IMM_X_SIZE_MULT": "3", "IMM_POLL_SECS": "10"})
        self.assertEqual(le.bot_record(os.path.join(self.tmp, "empty")), (None, {}))


class TestDrift(unittest.TestCase):
    def test_what_differs_and_what_does_not(self):
        record = {"IMM_X_SIZE_MULT": "3", "IMM_POLL_SECS": "10", "IMM_HEARTBEAT_URL": "https://example.invalid/x",
                  "IMM_SNOW_DAYS_SIZE_MULT": "10"}
        environ = {"IMM_X_SIZE_MULT": "3", "IMM_POLL_SECS": "10", "IMM_FORCE_EVENTS": "",
                   "IMM_WORKFLOW_ONLY": "1"}
        d = le.drift(record, environ, names=["IMM_FORCE_EVENTS", "IMM_X_SIZE_MULT", "KALSHI_RATE_LIMIT_MS"])
        # the override the mirror missed; a URL from the user's env and a name neither side sets are not drift
        self.assertEqual(d, {"IMM_SNOW_DAYS_SIZE_MULT": ("10", None)})
        environ["IMM_SNOW_DAYS_SIZE_MULT"] = "10"
        self.assertEqual(le.drift(record, environ, names=["IMM_FORCE_EVENTS"]), {})
        meta = {"run_id": "470e6fd8", "ts": "2026-12-01T00:27:07.036805+00:00"}
        self.assertEqual(le.drift_text(meta, {}),
                         "matches the running bot's own record (run 470e6fd8, started 2026-12-01 00:27Z)")
        line = le.drift_text(meta, d)
        self.assertIn("differs from the running bot's own record (run 470e6fd8, started 2026-12-01 00:27Z) on 1: "
                      "IMM_SNOW_DAYS_SIZE_MULT: bot 10, here unset", line)
        self.assertIn("no LIVE run", le.drift_text(None, {}))
        self.assertEqual(le.drift_text(None, {}), "could not be checked: no LIVE run of the bot in config_history")

    def test_the_mirrors_wiring_is_not_drift(self):
        # THE MIRROR (Jack 2026-12-05): a guarded A records IMM_SIBLING=b, and a
        # model of the live bot is A unguarded: which bot and where its files
        # are is not config, so no email reports it as a launcher edit
        record = {"IMM_POLL_SECS": "10", "IMM_SIBLING": "b", "IMM_INSTANCE": "a",
                  "IMM_SHARED_DIR": r"C:\x\run-logs\incentive-mm"}
        self.assertEqual(le.drift(record, {"IMM_POLL_SECS": "10"}), {})
        self.assertEqual(le.drift(record, {"IMM_POLL_SECS": "12"}), {"IMM_POLL_SECS": ("10", "12")})


if __name__ == "__main__":
    unittest.main()
