"""Two IMM bots on one box: which bot each process is, and what each is handed.

THE MIRROR (Jack 2026-12-05: "want to mirror IMM bot on a different kalshi
account, and run both in parallel before eventually sunsetting the current
kalshi account"). While it runs, two IMM chains live side by side: A, today's
bot, whose command lines are unchanged, and B on the second account
("-Instance b" / "--instance b" / run_incentive_mm_b_hidden.vbs). The restart
script and the watchdog must count, ask and kill only their own bot's
processes: a watchdog that counted B's python as A's would never revive a
dead A, and a restart of A that killed B's python would take the mirror down
unasked. The launcher must hand A exactly what it handed it before (unless
the guard is armed) and B its wiring, last.

Each case runs the real function, cut out of the real script, in Windows
PowerShell against temp files and fake process tables. Nothing here touches
the live bot, its tasks or its run-logs.
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

import imm_launcher_env as le

HERE = os.path.dirname(os.path.abspath(__file__))
RESTART = os.path.join(HERE, "restart_imm.ps1")
WATCHDOG = os.path.join(HERE, "watchdog_imm_guard.ps1")
LAUNCHER = os.path.join(HERE, "run_incentive_mm.ps1")
PS = shutil.which("powershell")

KL = r"C:\Users\jackd\Documents\KL"
PY = r"C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe"
WPS = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
# (pid, parent, name, command line, the bot it is). A's rows are the live
# chain's command lines as read on the box 2026-12-05.
CHAIN = [
    (11, 1, "wscript.exe", rf'"wscript.exe" //B "{KL}\run_incentive_mm_hidden.vbs"', "a"),
    (12, 11, "powershell.exe",
     rf'"{WPS}" -NoProfile -ExecutionPolicy Bypass -File "{KL}\run_incentive_mm.ps1" -Probe', "a"),
    (13, 12, "cmd.exe", rf'"C:\WINDOWS\system32\cmd.exe" /c "set IMM_POLL_SECS=10&& "{PY}" '
                        rf'"{KL}\incentive_mm.py" --live >> "x.log" 2>&1"', ""),
    (14, 13, "python.exe", rf'"{PY}"  "{KL}\incentive_mm.py" --live ', "a"),
    (21, 1, "wscript.exe", rf'"wscript.exe" //B "{KL}\run_incentive_mm_b_hidden.vbs"', "b"),
    (22, 21, "powershell.exe",
     rf'"{WPS}" -NoProfile -ExecutionPolicy Bypass -File "{KL}\run_incentive_mm.ps1" -Probe -Instance b',
     "b"),
    (23, 22, "cmd.exe", rf'"C:\WINDOWS\system32\cmd.exe" /c "set IMM_INSTANCE=b&& "{PY}" '
                        rf'"{KL}\incentive_mm.py" --live --instance b >> "y.log" 2>&1"', ""),
    (24, 23, "python.exe", rf'"{PY}"  "{KL}\incentive_mm.py" --live --instance b', "b"),
]
# processes of neither chain, and spellings of either
OTHERS = [
    (31, 1, "python.exe", rf'"{PY}" "{KL}\incentive_mm.py" --live --instance=b', "b"),
    (32, 1, "python.exe", rf'"{PY}" "{KL}\incentive_mm.py" --live --instance a', "a"),
    (33, 1, "python.exe", rf'"{PY}" "{KL}\INCENTIVE_MM.PY" --live --Instance B', "b"),
    (34, 1, "pwsh.exe", rf'pwsh -File "{KL}\run_incentive_mm.ps1" -Probe -Instance:b', "b"),
    (35, 1, "python.exe", rf'"{PY}" -m unittest test_incentive_mm', ""),
    (36, 1, "python.exe", rf'"{PY}" p4/run_mods2.py wt r3 test_incentive_mm test_imm_sibling', ""),
    (37, 1, "python.exe", rf'"{PY}" "{KL}\imm_health_alert.py"', ""),
    (38, 1, "powershell.exe", rf'powershell.exe -NoProfile -File "{KL}\restart_imm.ps1" -Instance b', ""),
    (39, 1, "powershell.exe", rf'powershell.exe -NoProfile -File "{KL}\watchdog_imm_guard.ps1" -Instance b',
     ""),
    (40, 1, "wscript.exe", rf'"wscript.exe" //B "{KL}\run_watchdog_hidden.vbs"', ""),
    (41, 1, "wscript.exe", rf'"wscript.exe" //B "{KL}\run_imm_health_alert_b_hidden.vbs"', ""),
    (42, 1, "cmd.exe", rf'cmd.exe /c "set IMM_INSTANCE=b&& "{PY}" "{KL}\imm_health_alert.py""', ""),
]


def ps_function(path: str, name: str) -> str:
    """Function `name` of a .ps1, from its `function` line to the closing
    brace at column 0."""
    with open(path, encoding="utf-8-sig") as f:
        text = f.read().replace("\r\n", "\n")
    m = re.search(r"^function " + re.escape(name) + r"\b.*?^}\n", text, re.M | re.S)
    if not m:
        raise AssertionError(f"no function {name} in {os.path.basename(path)}")
    return m.group(0)


def ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def procs_ps(rows) -> str:
    """A PowerShell array of fake Win32_Process rows."""
    items = [f"[pscustomobject]@{{ ProcessId = {pid}; ParentProcessId = {parent}; "
             f"Name = {ps_quote(name)}; CommandLine = {ps_quote(cl)} }}"
             for pid, parent, name, cl, _ in rows]
    return "@(" + ",\n  ".join(items) + ")"


@unittest.skipUnless(PS, "needs Windows PowerShell")
class _PS(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm-chain-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def run_ps(self, body: str, *args: str) -> str:
        path = os.path.join(self.dir, "harness.ps1")
        with open(path, "w", encoding="utf-8-sig") as f:
            f.write(body)
        p = subprocess.run([PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-File", path] + list(args),
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return p.stdout


class TestWhichBot(_PS):
    def test_the_restart_script_and_the_watchdog_carry_one_rule(self):
        self.assertEqual(ps_function(RESTART, "Get-ImmInstanceOf"),
                         ps_function(WATCHDOG, "Get-ImmInstanceOf"))

    def test_each_process_is_its_own_bots(self):
        rows = CHAIN + OTHERS
        out = self.run_ps(ps_function(RESTART, "Get-ImmInstanceOf") + "\n"
                          + "foreach ($p in " + procs_ps(rows) + ") {\n"
                          + "  Write-Output (\"{0}={1}\" -f $p.ProcessId, "
                          + "(Get-ImmInstanceOf $p.Name $p.CommandLine)) }\n")
        got = dict(ln.strip().split("=", 1) for ln in out.splitlines() if "=" in ln)
        self.assertEqual(got, {str(r[0]): r[4] for r in rows})

    def test_the_watchdog_counts_only_its_own_bot(self):
        with open(WATCHDOG, encoding="utf-8-sig") as f:
            text = f.read()
        self.assertIn("Where-Object { (Get-ImmInstanceOf $_.Name $_.CommandLine) -eq $Instance })",
                      text)
        self.assertNotIn("-like '*incentive_mm.py*') -or", text)    # the old any-bot match
        # no mirror registered: silence, never the "task not found" error
        # (run, not just read, in test_watchdog_imm_guard)
        self.assertIn("if (-not $task -and $Instance -ne 'a') { return 0 }", text)


class TestRestartScript(_PS):
    """restart_imm.ps1 dot-sourced -LibraryOnly (its main body never runs),
    with Get-CimInstance, Get-ScheduledTask and Start-Process replaced."""

    def harness(self, instance: str, body: str) -> str:
        return ("param([string]$Script)\n"
                ". $Script -LibraryOnly\n"
                # set after loading: the load itself only ever sees A's own dir
                f"$Instance = '{instance}'\n"
                "$LogPath = Join-Path $PSScriptRoot 'restart-imm.log'\n"
                "$global:Fake = " + procs_ps(CHAIN + OTHERS) + "\n"
                "function Get-CimInstance {\n"
                "    param([string]$ClassName, [string]$Filter)\n"
                "    if ($Filter -match '^ProcessId=(\\d+)$') {\n"
                "        return @($global:Fake | Where-Object { $_.ProcessId -eq [int]$Matches[1] })\n"
                "    }\n"
                "    if ($Filter -eq \"Name like '%python%'\") {\n"
                "        return @($global:Fake | Where-Object { $_.Name -like '*python*' })\n"
                "    }\n"
                "    return $global:Fake\n"
                "}\n" + body)

    def test_the_chain_is_only_the_named_bots_in_kill_order(self):
        body = ("foreach ($p in @(Get-ImmChain)) { Write-Output (\"chain {0} {1}\" -f $p.ProcessId, $p.Rank) }\n"
                "foreach ($p in @(Get-BotProcs)) { Write-Output (\"bot {0}\" -f $p.ProcessId) }\n")

        def read(instance):
            out = self.run_ps(self.harness(instance, body), "-Script", RESTART).splitlines()
            chain = [tuple(int(x) for x in ln.split()[1:]) for ln in out if ln.startswith("chain ")]
            bots = sorted(int(ln.split()[1]) for ln in out if ln.startswith("bot "))
            ranks = [r for _, r in chain]
            self.assertEqual(ranks, sorted(ranks))          # kill order: launcher first
            return dict(chain), bots
        # B: its launchers (either spelling), its cmd shim, its wrapper, its pythons
        self.assertEqual(read("b"), ({22: 0, 34: 0, 23: 1, 21: 2, 24: 3, 31: 3, 33: 3},
                                     [24, 31, 33]))
        # A: exactly the live chain's four, and a python started --instance a
        self.assertEqual(read("a"), ({12: 0, 13: 1, 11: 2, 14: 3, 32: 3}, [14, 32]))

    def follow(self, instance="a", bound="@{}", task_state="Ready", switches=""):
        body = ("$global:Started = @()\n"
                "function Get-ScheduledTask {\n"
                "    param([string]$TaskName)\n"
                f"    if ('{task_state}' -eq 'none') {{ return $null }}\n"
                f"    return [pscustomobject]@{{ TaskName = $TaskName; State = '{task_state}' }}\n"
                "}\n"
                "function Start-Process {\n"
                "    param($FilePath, $ArgumentList, $WindowStyle, [switch]$PassThru)\n"
                "    $global:Started += ($FilePath + ' ' + ($ArgumentList -join ' '))\n"
                "    return [pscustomobject]@{ Id = 4242 }\n"
                "}\n"
                + switches +
                f"$r = @(Start-MirrorRestarts -Bound {bound})\n"
                "Write-Output ('letters=' + ($r -join ','))\n"
                "foreach ($s in $global:Started) { Write-Output ('started=' + $s) }\n")
        out = self.run_ps(self.harness(instance, body), "-Script", RESTART)
        letters = [ln.split("=", 1)[1] for ln in out.splitlines() if ln.startswith("letters=")]
        started = [ln.split("=", 1)[1] for ln in out.splitlines() if ln.startswith("started=")]
        return letters[0], started

    def test_a_restart_naming_no_bot_restarts_the_mirror_too(self):
        letters, started = self.follow()
        self.assertEqual(letters, "b")
        self.assertEqual(len(started), 1)
        self.assertTrue(started[0].startswith("powershell.exe -NoProfile -ExecutionPolicy Bypass -File "))
        self.assertIn('restart_imm.ps1" -Instance b', started[0])
        self.assertNotIn("-Task", started[0])
        # the same switches go with it
        letters, started = self.follow(switches="$Task = $true\n$Now = $true\n$NoHandoff = $true\n"
                                                "$HandoffWaitSecs = 300\n",
                                       bound="@{ HandoffWaitSecs = 300 }")
        self.assertTrue(started[0].endswith("-Instance b -Task -Now -NoHandoff -HandoffWaitSecs 300"),
                        started[0])

    def test_nothing_follows_a_named_bot_or_a_mirror_not_running(self):
        for kw in ({"bound": "@{ Instance = 'a' }"},          # -Instance a: A only
                   {"bound": "@{ TaskName = 'KL x' }"},       # a throwaway task
                   {"instance": "b"},                         # the mirror's own run
                   {"task_state": "Disabled"},                # its pause switch
                   {"task_state": "none"}):                   # not registered yet
            letters, started = self.follow(**kw)
            self.assertEqual((letters, started), ("", []), kw)

    def test_a_mirror_restart_uses_its_own_dir_and_task(self):
        out = self.run_ps("param([string]$Script)\n"
                          "function New-Item { }\n"           # the load makes no dir anywhere
                          ". $Script -LibraryOnly -Instance b\n"
                          "Write-Output $StatusDir\nWrite-Output $TaskName\nWrite-Output $LogPath\n",
                          "-Script", RESTART)
        self.assertEqual(out.splitlines()[:3],
                         [KL + r"\run-logs\incentive-mm-b", "KL incentive_mm b",
                          KL + r"\run-logs\incentive-mm-b\restart-imm.log"])


class TestLauncherWiring(_PS):
    def mirror_env(self, instance: str, files: dict) -> list:
        log_dir = os.path.join(self.dir, "incentive-mm" + ("" if instance == "a" else "-" + instance))
        shared = os.path.join(self.dir, "incentive-mm")
        for d in {log_dir, shared}:
            os.makedirs(d, exist_ok=True)
        for rel, text in files.items():
            with open(os.path.join(self.dir, rel), "w", encoding="utf-8") as f:
                f.write(text)
        out = self.run_ps(ps_function(LAUNCHER, "Get-MirrorEnv")
                          + "$e, $a = Get-MirrorEnv $args[0] $args[1] $args[2]\n"
                          + "Write-Output ('ENV=[' + $e + ']')\nWrite-Output ('ARG=[' + $a + ']')\n",
                          instance, log_dir, shared)
        got = {ln[:3]: ln[5:-1] for ln in out.splitlines() if ln[:4] in ("ENV=", "ARG=")}
        return [got["ENV"], got["ARG"]], log_dir, shared

    def test_a_alone_is_handed_nothing_new(self):
        self.assertEqual(self.mirror_env("a", {})[0], ["", ""])
        for junk in ("a\n", "bb\n", "\n", "1\n", "b;x\n"):
            self.assertEqual(self.mirror_env("a", {r"incentive-mm\mirror_sibling.txt": junk})[0],
                             ["", ""], junk)

    def test_the_armed_primary_is_guarded_against_its_mirror(self):
        for text in ("b\n", " B \r\nignored\n"):
            self.assertEqual(self.mirror_env("a", {r"incentive-mm\mirror_sibling.txt": text})[0],
                             ["set IMM_SIBLING=b&& ", ""])

    def test_the_mirror_gets_its_wiring_and_its_own_knobs_last(self):
        (env, arg), log_dir, shared = self.mirror_env("b", {})
        wiring = (f"set IMM_INSTANCE=b&& set IMM_SIBLING=a&& set IMM_STATUS_DIR={log_dir}&& "
                  f"set IMM_SHARED_DIR={shared}&& ")
        self.assertEqual((env, arg), (wiring, " --instance b"))
        lines = ["IMM_PROBE_SIZE_MULT=0.2", "kalshi_rate_limit_ms=100", "IMM_FORCE_EVENTS=",
                 "IMM_B_KALSHI_API_KEY_ID=zzz", "IMM_KALSHI_PRIVATE_KEY_PATH=C:\\k.pem",
                 "IMM_ALERT_TOKEN=t", "IMM_STATUS_DIR=C:\\x", "IMM_SIBLING=c", "IMM_INSTANCE=a",
                 "IMM_SHARED_DIR=C:\\y", "IMM_Y=1&del x", "IMM_Z=50%", "IMM_Q=a|b", "IMM_R=\"q\"",
                 "# a comment", "IMM_W = 3", "PATH=C:\\evil", "  IMM_LAST=7  "]
        (env, arg), _, _ = self.mirror_env("b", {r"incentive-mm-b\mirror_env.txt": "\n".join(lines)})
        self.assertEqual(env, wiring + "set IMM_PROBE_SIZE_MULT=0.2&& set KALSHI_RATE_LIMIT_MS=100&& "
                                       "set IMM_FORCE_EVENTS=&& set IMM_LAST=7&& ")
        self.assertEqual(arg, " --instance b")

    def test_the_cmd_line_adds_the_wiring_after_probe_env_and_nothing_for_a(self):
        with open(LAUNCHER, encoding="utf-8-sig") as f:
            text = f.read()
        cmd = [ln for ln in text.splitlines() if "& cmd.exe /c" in ln and "incentive_mm.py" in ln]
        self.assertEqual(len(cmd), 1)
        self.assertIn("&& $ProbeEnv$MirrorEnv`\"$Python`\"", cmd[0])
        self.assertIn("incentive_mm.py`\" --live$InstanceArg >> `\"$log`\"", cmd[0])
        self.assertIn("$MirrorEnv, $InstanceArg = Get-MirrorEnv $Instance $LogDir $SharedDir", text)
        # the emails' model of the live bot: A's env, none of the wiring
        env = le.launcher_env(LAUNCHER, os.path.join(self.dir, "none.txt"))
        for name in ("IMM_INSTANCE", "IMM_SIBLING", "IMM_STATUS_DIR", "IMM_SHARED_DIR"):
            self.assertNotIn(name, env)
        self.assertGreaterEqual(len(env), 30)

    def test_the_mirrors_wrappers_differ_from_as_only_by_the_instance(self):
        def text(name):
            with open(os.path.join(HERE, name), encoding="utf-8-sig") as f:
                return [ln for ln in f.read().splitlines() if ln and not ln.startswith("'")]
        a, b = text("run_incentive_mm_hidden.vbs"), text("run_incentive_mm_b_hidden.vbs")
        self.assertEqual([ln.replace('" -Probe"', '" -Probe -Instance b"') for ln in a], b)
        a, b = text("run_imm_health_alert_hidden.vbs"), text("run_imm_health_alert_b_hidden.vbs")
        self.assertEqual([ln.replace("site-packages&& ", "site-packages&& set IMM_INSTANCE=b&& ")
                          .replace(r"run-logs\incentive-mm\health", r"run-logs\incentive-mm-b\health")
                          for ln in a], b)
        wd = text("run_watchdog_hidden.vbs")
        guard = [ln for ln in wd if "watchdog_imm_guard.ps1" in ln]
        self.assertEqual(len(guard), 2)
        self.assertEqual(guard[0].replace('ps1""", 0, True', 'ps1"" -Instance b", 0, True'), guard[1])


if __name__ == "__main__":
    unittest.main()
