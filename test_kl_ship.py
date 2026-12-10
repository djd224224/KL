"""Tests for kl_ship.py (P7: one approval per change). Every git repo here is a temp
folder with a bare "origin": no test touches the live tree, GitHub, the bot or a real key.
Secret-shaped test strings are built at run time, so this file itself scans clean."""
import imm_test_sandbox

imm_test_sandbox.install()

import json  # noqa: E402
import os  # noqa: E402
import random  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

import kl_ship  # noqa: E402


def sh(cwd, *args):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if r.returncode:
        raise AssertionError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout.strip()


def write(root, path, text, newline="\n"):
    full = os.path.join(root, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8", newline=newline) as f:
        f.write(text)


def configure(repo, autocrlf="false"):
    sh(repo, "config", "user.name", "t")
    sh(repo, "config", "user.email", "t@example.com")
    sh(repo, "config", "core.autocrlf", autocrlf)


class Clock:
    def __init__(self, t):
        self.t = t
        self.slept = 0.0
        self.on_sleep = None

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept += s
        self.t += timedelta(seconds=s)
        if self.on_sleep:
            self.on_sleep()


class Repo:
    """A bare origin, the "live" clone on main, and worktrees where changes are made."""

    def __init__(self, tmp, autocrlf="false"):
        self.tmp = tmp
        self.n = 0
        self.origin = os.path.join(tmp, "origin.git")
        self.live = os.path.join(tmp, "live")
        sh(tmp, "init", "-q", "--bare", self.origin)
        sh(self.origin, "symbolic-ref", "HEAD", "refs/heads/main")
        os.makedirs(self.live)
        sh(self.live, "init", "-q")
        sh(self.live, "symbolic-ref", "HEAD", "refs/heads/main")
        configure(self.live, autocrlf)
        sh(self.live, "remote", "add", "origin", self.origin)
        write(self.live, "incentive_mm.py", "import os\nimport imm_helper\n\ndef f():\n    from imm_lazy import g\n    return g\n")
        write(self.live, "imm_helper.py", "Y = 2\n")
        write(self.live, "imm_lazy.py", "def g():\n    return 1\n")
        write(self.live, "run_incentive_mm.ps1", "$env:IMM_X = '1'\n")
        write(self.live, "tool.py", "Z = 3\n")
        write(self.live, "notes.md", "notes\n")
        sh(self.live, "add", "-A")
        sh(self.live, "commit", "-q", "-m", "base")
        sh(self.live, "push", "-q", "origin", "main")
        sh(self.live, "fetch", "-q", "origin")

    def change(self, files=None, deletes=(), msg="change", base="HEAD"):
        """A commit on top of live main, made in its own worktree as a session would."""
        self.n += 1
        wt = os.path.join(self.tmp, f"wt{self.n}")
        sh(self.live, "worktree", "add", "-q", "--detach", wt, base)
        for p, txt in (files or {}).items():
            write(wt, p, txt)
        for p in deletes:
            os.remove(os.path.join(wt, p))
        sh(wt, "add", "-A")
        sh(wt, "commit", "-q", "-m", msg)
        return sh(wt, "rev-parse", "HEAD")

    def commit_on_live(self, path, text, msg="other session"):
        write(self.live, path, text)
        sh(self.live, "add", path)
        sh(self.live, "commit", "-q", "-m", msg)
        return sh(self.live, "rev-parse", "HEAD")

    def head(self):
        return sh(self.live, "rev-parse", "HEAD")

    def origin_main(self):
        return sh(self.origin, "rev-parse", "refs/heads/main")


class Base(unittest.TestCase):
    autocrlf = "false"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.tmp = self._tmp.name
        self.repo = Repo(self.tmp, self.autocrlf)
        self.ship = os.path.join(self.tmp, "ship")
        self.lines = []

    def tearDown(self):
        self._tmp.cleanup()

    def out(self, s):
        self.lines.append(s)

    def text(self):
        return "\n".join(self.lines)


class WindowTests(unittest.TestCase):
    def t(self, hh, mm, ss=0):
        return datetime(2026, 12, 6, hh, mm, ss, tzinfo=timezone.utc)

    def test_window_edges(self):
        self.assertTrue(kl_ship.in_window(self.t(23, 50)))
        self.assertTrue(kl_ship.in_window(self.t(23, 54, 59)))
        self.assertFalse(kl_ship.in_window(self.t(23, 55)))
        self.assertFalse(kl_ship.in_window(self.t(23, 49, 59)))

    def test_next_window(self):
        self.assertEqual(kl_ship.next_window_start(self.t(23, 10)), self.t(23, 50))
        self.assertEqual(kl_ship.next_window_start(self.t(23, 56)),
                         datetime(2026, 12, 7, 0, 50, tzinfo=timezone.utc))
        self.assertEqual(kl_ship.next_window_start(self.t(23, 52)), self.t(23, 52))

    def test_et_minutes_are_utc_minutes(self):
        # 18:52 ET in December is 23:52Z; in July 22:52Z: the window is the same minutes
        summer = datetime(2026, 7, 6, 18, 52, tzinfo=kl_ship.ET)
        self.assertTrue(kl_ship.in_window(summer))


class BotModulesTests(Base):
    def test_imports_found_top_level_and_lazy(self):
        mods = kl_ship.bot_modules(self.repo.live, "HEAD")
        self.assertEqual(mods, {"imm_helper.py", "imm_lazy.py"})   # os is not a repo file


class PlanTests(Base):
    def plan(self, sha, **kw):
        return kl_ship.plan_landing(self.repo.live, sha, **kw)

    def test_tool_change_needs_no_restart(self):
        p = self.plan(self.repo.change({"tool.py": "Z = 4\n"}))
        self.assertEqual(p["problems"], [])
        self.assertEqual(p["modified"], ["tool.py"])
        self.assertEqual(p["restart"], "none")

    def test_bot_source_restarts_itself(self):
        p = self.plan(self.repo.change({"incentive_mm.py": "import imm_helper\nX = 2\n"}))
        self.assertEqual((p["restart"], p["bot_files"]), ("self", ["incentive_mm.py"]))

    def test_imported_module_needs_python_restart(self):
        p = self.plan(self.repo.change({"imm_lazy.py": "def g():\n    return 2\n"}))
        self.assertEqual((p["restart"], p["bot_files"]), ("python", ["imm_lazy.py"]))

    def test_launcher_needs_task_restart(self):
        p = self.plan(self.repo.change({"run_incentive_mm.ps1": "$env:IMM_X = '2'\n",
                                        "incentive_mm.py": "X = 3\n"}))
        self.assertEqual(p["restart"], "task")

    def test_main_moved_is_refused(self):
        sha = self.repo.change({"tool.py": "Z = 4\n"})
        self.repo.commit_on_live("notes.md", "other\n")
        p = self.plan(sha)
        self.assertEqual(len(p["problems"]), 1)
        self.assertIn("does not contain", p["problems"][0])

    def test_already_live_is_refused(self):
        p = self.plan(self.repo.head())
        self.assertIn("already live main", p["problems"][0])

    def test_unknown_sha_is_refused(self):
        p = self.plan("0123456789abcdef0123456789abcdef01234567")
        self.assertIn("not a commit", p["problems"][0])

    def test_staged_is_refused(self):
        sha = self.repo.change({"tool.py": "Z = 4\n"})
        write(self.repo.live, "scratch.py", "x\n")
        sh(self.repo.live, "add", "scratch.py")
        self.assertTrue(any("staged" in m for m in self.plan(sha)["problems"]))

    def test_added_file_already_present_is_refused(self):
        sha = self.repo.change({"new_tool.py": "A = 1\n"})
        write(self.repo.live, "new_tool.py", "untracked copy\n")
        self.assertTrue(any("already exists" in m for m in self.plan(sha)["problems"]))

    def test_dirty_target_is_refused_but_other_dirt_is_fine(self):
        sha = self.repo.change({"tool.py": "Z = 4\n"})
        write(self.repo.live, "notes.md", "edited by hand\n")      # not in the range
        self.assertEqual(self.plan(sha)["problems"], [])
        write(self.repo.live, "tool.py", "Z = 99\n")               # in the range
        self.assertTrue(any("uncommitted changes" in m for m in self.plan(sha)["problems"]))

    def test_deletion_needs_the_flag(self):
        sha = self.repo.change(deletes=("notes.md",))
        self.assertTrue(any("deletes" in m for m in self.plan(sha)["problems"]))
        self.assertEqual(self.plan(sha, allow_delete=True)["problems"], [])

    def test_lock_file_is_refused(self):
        sha = self.repo.change({"tool.py": "Z = 4\n"})
        gd = sh(self.repo.live, "rev-parse", "--absolute-git-dir")
        open(os.path.join(gd, "MERGE_HEAD"), "w").close()
        self.assertTrue(any("MERGE_HEAD" in m for m in self.plan(sha)["problems"]))

    def test_not_on_main_is_refused(self):
        sha = self.repo.change({"tool.py": "Z = 4\n"})
        sh(self.repo.live, "checkout", "-q", "-b", "side")
        self.assertTrue(any("not main" in m for m in self.plan(sha)["problems"]))


class CrlfPlanTests(Base):
    autocrlf = "true"

    def test_line_ending_only_copy_passes(self):
        sha = self.repo.change({"tool.py": "Z = 4\n"})
        write(self.repo.live, "tool.py", "Z = 3\r\n", newline="")   # same content, CRLF
        self.assertEqual(kl_ship.plan_landing(self.repo.live, sha)["problems"], [])


class LandTests(Base):
    def land(self, sha, clock=None, **kw):
        clock = clock or Clock(datetime(2026, 12, 6, 23, 51, tzinfo=timezone.utc))
        kw.setdefault("restart_runner", self.runner)
        return kl_ship.land(self.repo.live, sha, clock=clock.now, sleep=clock.sleep,
                            ship_dir=self.ship, out=self.out, **kw)

    def setUp(self):
        super().setUp()
        self.restarts = []
        self.runner_rc = 0

    def runner(self, repo, task, out):
        self.restarts.append(task)
        return self.runner_rc

    def rows(self):
        return kl_ship.read_rows(self.ship)

    def test_tool_change_lands_at_once_and_keeps_other_dirt(self):
        sha = self.repo.change({"tool.py": "Z = 4\n"})
        write(self.repo.live, "notes.md", "edited by hand\n")
        clock = Clock(datetime(2026, 12, 6, 23, 10, tzinfo=timezone.utc))   # outside the window
        self.assertEqual(self.land(sha, clock), kl_ship.EXIT_OK)
        self.assertEqual(self.repo.head(), sha)
        self.assertEqual(clock.slept, 0)
        with open(os.path.join(self.repo.live, "notes.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "edited by hand\n")
        row = self.rows()[-1]
        self.assertTrue(row["ok"])
        self.assertEqual((row["sha"], row["restart"], row["modified"]), (sha, "none", ["tool.py"]))
        self.assertEqual(self.restarts, [])

    def test_bot_change_waits_for_the_window(self):
        sha = self.repo.change({"incentive_mm.py": "X = 2\n"})
        clock = Clock(datetime(2026, 12, 6, 23, 40, tzinfo=timezone.utc))
        self.assertEqual(self.land(sha, clock), kl_ship.EXIT_OK)
        self.assertEqual(self.repo.head(), sha)
        self.assertTrue(kl_ship.in_window(clock.t))
        self.assertAlmostEqual(clock.slept, 600, delta=1)
        self.assertEqual(self.rows()[-1]["waited_s"], 600)
        self.assertEqual(self.restarts, [])           # incentive_mm.py restarts itself

    def test_main_moving_during_the_wait_refuses(self):
        sha = self.repo.change({"incentive_mm.py": "X = 2\n"})
        clock = Clock(datetime(2026, 12, 6, 23, 45, tzinfo=timezone.utc))
        moved = []

        def other_session():
            if not moved:
                moved.append(self.repo.commit_on_live("notes.md", "other\n"))
        clock.on_sleep = other_session
        self.assertEqual(self.land(sha, clock), kl_ship.EXIT_REFUSED)
        self.assertEqual(self.repo.head(), moved[0])
        self.assertFalse(self.rows()[-1]["ok"])

    def test_now_skips_the_wait(self):
        sha = self.repo.change({"incentive_mm.py": "X = 2\n"})
        clock = Clock(datetime(2026, 12, 6, 23, 10, tzinfo=timezone.utc))
        self.assertEqual(self.land(sha, clock, now=True, reason="loss stop fix"), kl_ship.EXIT_OK)
        self.assertEqual(clock.slept, 0)
        self.assertEqual(self.rows()[-1]["reason"], "loss stop fix")

    def test_module_change_runs_the_python_restart(self):
        sha = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.assertEqual(self.land(sha), kl_ship.EXIT_OK)
        self.assertEqual(self.restarts, [False])

    def test_launcher_change_runs_the_task_restart(self):
        sha = self.repo.change({"run_incentive_mm.ps1": "$env:IMM_X = '2'\n"})
        self.assertEqual(self.land(sha), kl_ship.EXIT_OK)
        self.assertEqual(self.restarts, [True])

    def test_no_restart_flag(self):
        sha = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.assertEqual(self.land(sha, restart=False), kl_ship.EXIT_OK)
        self.assertEqual(self.restarts, [])
        self.assertIn("--no-restart", self.text())

    def test_failed_restart_is_a_failure(self):
        self.runner_rc = 1
        sha = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.assertEqual(self.land(sha), kl_ship.EXIT_FAILED)
        self.assertEqual(self.repo.head(), sha)       # landed, but reported
        self.assertIn("exited 1", self.rows()[-1]["problems"][0])

    def test_refused_landing_changes_nothing(self):
        sha = self.repo.change({"tool.py": "Z = 4\n"})
        before = self.repo.commit_on_live("notes.md", "other\n")
        self.assertEqual(self.land(sha), kl_ship.EXIT_REFUSED)
        self.assertEqual(self.repo.head(), before)

    def test_cli_lands_and_logs_under_the_repo(self):
        sha = self.repo.change({"tool.py": "Z = 4\n"})
        self.assertEqual(kl_ship.main(["--repo", self.repo.live, "check", sha]), kl_ship.EXIT_OK)
        self.assertNotEqual(self.repo.head(), sha)                 # check changes nothing
        self.assertEqual(kl_ship.main(["--repo", self.repo.live, "land", sha]), kl_ship.EXIT_OK)
        self.assertEqual(self.repo.head(), sha)
        rows = kl_ship.read_rows(os.path.join(self.repo.live, "run-logs", "ship"))
        self.assertEqual((rows[-1]["step"], rows[-1]["sha"], rows[-1]["ok"]), ("land", sha, True))

    def test_check_prints_the_plan(self):
        sha = self.repo.change({"incentive_mm.py": "X = 2\n"})
        self.assertEqual(kl_ship.check(self.repo.live, sha, out=self.out), kl_ship.EXIT_OK)
        self.assertIn("restarts itself", self.text())
        self.assertEqual(self.repo.head() == sha, False)


class WaveSkillTests(Base):
    """Jack 2026-12-09: warn when a landing changes wave code but not the market-wave
    skill. A warning only: the landing goes ahead."""
    SKILL = ".claude/skills/market-wave/SKILL.md"
    BOT_BASE = "import os\nimport imm_helper\n\ndef f():\n    from imm_lazy import g\n    return g\n"
    OUTSIDE = datetime(2026, 12, 6, 23, 10, tzinfo=timezone.utc)

    def check_lines(self, sha):
        self.lines = []
        self.assertEqual(kl_ship.check(self.repo.live, sha, out=self.out), kl_ship.EXIT_OK)
        return list(self.lines)

    def land(self, sha):
        self.lines = []
        clock = Clock(self.OUTSIDE)
        rc = kl_ship.land(self.repo.live, sha, clock=clock.now, sleep=clock.sleep,
                          restart_runner=lambda r, t, o: 0, ship_dir=self.ship, out=self.out)
        return rc, list(self.lines)

    def warned(self, lines):
        return any(ln.startswith("WARNING (wave skill)") for ln in lines)

    def test_the_name_rule(self):
        for f, want in (("pvd_waves.py", True), ("pvd_watch_keepalive.ps1", True),
                        ("wave_alert.py", True), ("wave_detect.py", True), ("wave_fair.py", True),
                        ("relight_watch.py", True), ("fx_event_fair.py", True),
                        ("crypto_event_fair.py", True), ("cpi_far_fair.py", True),
                        ("imm_pvd_watch.py", True), ("run_pvd_scan_waves.cmd", True),
                        ("wave_pocket.py", False), ("wave_pocket_publish.py", False),
                        ("test_wave_alert.py", False), ("test_pvd_waves.py", False),
                        ("rain_fair.py", False), ("tool.py", False), ("incentive_mm.py", False),
                        ("docs/pvd_waves.py", False)):
            self.assertEqual(kl_ship.is_wave_file(f), want, f)

    def test_a_wave_tool_without_the_skill_warns_last_and_still_lands(self):
        sha = self.repo.change({"wave_alert.py": "A = 1\n"})
        lines = self.check_lines(sha)
        self.assertTrue(lines[-1].startswith("WARNING (wave skill)"), lines[-1])
        self.assertIn("wave_alert.py", lines[-1])
        self.assertIn("Wave-skill: <why>", lines[-1])
        rc, lines = self.land(sha)
        self.assertEqual(rc, kl_ship.EXIT_OK)
        self.assertEqual(self.repo.head(), sha)
        self.assertTrue(lines[-1].startswith("WARNING (wave skill)"), lines[-1])
        row = kl_ship.read_rows(self.ship)[-1]
        self.assertTrue(row["ok"])
        self.assertEqual((row["wave_skill"], row["wave_skill_waived"]), (["wave_alert.py"], None))

    def test_the_skill_in_the_same_change_is_quiet(self):
        sha = self.repo.change({"pvd_scan.py": "S = 1\n", self.SKILL: "the rule\n"})
        self.assertFalse(any("wave skill" in ln for ln in self.check_lines(sha)))
        rc, lines = self.land(sha)
        self.assertEqual(rc, kl_ship.EXIT_OK)
        self.assertFalse(any("wave skill" in ln for ln in lines))
        self.assertEqual(kl_ship.read_rows(self.ship)[-1]["wave_skill"], [])

    def test_the_skill_later_in_the_range_is_quiet(self):
        a = self.repo.change({"wave_detect.py": "D = 1\n"})
        b = self.repo.change({self.SKILL: "the rule\n"}, base=a)
        self.assertTrue(self.warned(self.check_lines(a)))
        self.assertFalse(self.warned(self.check_lines(b)))

    def test_another_skill_does_not_count(self):
        sha = self.repo.change({"crypto_event_fair.py": "C = 1\n",
                                ".claude/skills/imm-daily-review/SKILL.md": "x\n"})
        self.assertTrue(self.warned(self.check_lines(sha)))

    def test_tests_and_other_tools_are_quiet(self):
        sha = self.repo.change({"test_wave_alert.py": "T = 1\n", "wave_pocket.py": "P = 1\n",
                                "rain_fair.py": "R = 1\n", "tool.py": "Z = 9\n"})
        self.assertFalse(any("wave skill" in ln for ln in self.check_lines(sha)))

    def test_the_bot_counts_from_five_lines_on_waves(self):
        four = self.repo.change({"incentive_mm.py": self.BOT_BASE + "".join(
            f"# wave rule {i}\n" for i in range(4)) + "X = 1\n"})
        self.assertFalse(self.warned(self.check_lines(four)))
        five = self.repo.change({"incentive_mm.py": self.BOT_BASE + "".join(
            f"WAVE_NEAR_SPOT_{i} = {i}\n" for i in range(5))})
        lines = self.check_lines(five)
        self.assertTrue(self.warned(lines))
        self.assertIn("incentive_mm.py (5 changed lines on waves)", lines[-1])

    def test_a_wave_skill_line_quiets_it_and_is_logged(self):
        why = "an internal date format fix, no wave behaviour changes"
        sha = self.repo.change({"pvd_watch_keepalive.ps1": "x\n"},
                               msg=f"keepalive: ISO dates\n\nWave-skill: {why}\n")
        lines = self.check_lines(sha)
        self.assertFalse(self.warned(lines))
        self.assertEqual(lines[-1], f"wave skill: not updated, by the commit message: {why}")
        rc, lines = self.land(sha)
        self.assertEqual(rc, kl_ship.EXIT_OK)
        row = kl_ship.read_rows(self.ship)[-1]
        self.assertEqual((row["wave_skill"], row["wave_skill_waived"]),
                         (["pvd_watch_keepalive.ps1"], why))

    def test_the_warning_never_refuses_a_landing(self):
        sha = self.repo.change({"wave_fair.py": "F = 1\n"})
        p = kl_ship.plan_landing(self.repo.live, sha)
        self.assertEqual(p["problems"], [])
        self.assertEqual(p["wave_skill"]["files"], ["wave_fair.py"])


def secrets():
    return {
        "pem": "-----BEGIN " + "RSA PRIVATE KEY-----",
        "aws": "AKIA" + "Q7" * 8,
        "gh": "ghp_" + "a1B2" * 9,
        "email": "jane.doe" + "@" + "corp-mail.io",
        "assign_val": "Zk9wQ" * 3,
        "b64": "QUJD" * 100,
    }


class ScanTests(Base):
    def scan(self, sha, **kw):
        kw.setdefault("key_paths", [])
        return kl_ship.scan_range(self.repo.live, "origin/main", sha, **kw)

    def kinds(self, findings):
        return sorted({k for _w, _l, k, _p in findings})

    def test_clean_change_is_clean(self):
        sha = self.repo.change({"tool.py": "Z = 4\n# mail noreply" + "@anthropic.com or a@example.com\n"})
        self.assertEqual(self.scan(sha), [])

    def test_each_shape_is_found_and_never_printed(self):
        s = secrets()
        body = "\n".join([s["pem"], f"key = '{s['aws']}'", f"tok = '{s['gh']}'",
                          f"# ask {s['email']}", f'api_key = "{s["assign_val"]}"', s["b64"]])
        sha = self.repo.change({"leak.py": body + "\n"})
        found = self.scan(sha)
        self.assertEqual(self.kinds(found), ["aws_access_key", "email_address", "github_token",
                                             "long_base64", "private_key_block", "secret_assignment"])
        shown = json.dumps(found)
        for v in (s["aws"], s["gh"], s["assign_val"], s["b64"], s["email"]):
            self.assertNotIn(v, shown)
        self.assertIn("j***@corp-mail.io", shown)
        lines = {k: ln for _w, ln, k, _p in found}
        self.assertEqual(lines["aws_access_key"], 2)

    def test_placeholders_are_not_secrets(self):
        sha = self.repo.change({"cfg.py": 'password = "changeme123"\nsecret = os.environ.get("S", "")\n'
                                          'api_key = "<your key here>"\n'})
        self.assertEqual(self.scan(sha), [])

    def test_names_data_and_size(self):
        sha = self.repo.change({"keys/kalshi_private_key.b64.txt": "short\n",
                                "portfolio_daily/balance.csv": "a,b\n",
                                "run-logs/x/y.json": "{}\n"})
        k = [(w, kind) for w, _l, kind, _p in self.scan(sha)]
        self.assertIn(("keys/kalshi_private_key.b64.txt", "secret_file_name"), k)
        self.assertIn(("portfolio_daily/balance.csv", "data_file"), k)
        self.assertIn(("run-logs/x/y.json", "data_file"), k)

    def test_box_key_fragments(self):
        rnd = random.Random(7)
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        body = "".join(rnd.choice(alphabet) for _ in range(1200))
        keyf = os.path.join(self.tmp, "box.key")
        write(keyf.rsplit(os.sep, 1)[0], os.path.basename(keyf),
              "-----BEGIN " + "PRIVATE KEY-----\n"
              + "\n".join(body[i:i + 64] for i in range(0, len(body), 64))
              + "\n-----END " + "PRIVATE KEY-----\n")
        piece = body[200:250]                 # 50 chars, crosses no line of the commit
        sha = self.repo.change({"oops.py": f"x = '{piece}'\n"})
        found = self.scan(sha, key_paths=[keyf])
        self.assertIn("box_key_material", self.kinds(found))
        self.assertNotIn(piece, json.dumps(found))
        self.assertEqual(self.scan(sha, key_paths=[]), [])

    def test_fictional_555_gateway_number_is_not_a_finding(self):
        fake = "555" + "0001234" + "@" + "tmomail.net"
        real = "917" + "5550123" + "@" + "tmomail.net"
        sha = self.repo.change({"t.py": f"a = '{fake}'\nb = '{real}'\n"})
        found = self.scan(sha)
        self.assertEqual([(ln, k) for _w, ln, k, _p in found], [(2, "email_address")])
        self.assertNotIn(real, json.dumps(found))

    def test_commit_message_is_scanned(self):
        sha = self.repo.change({"tool.py": "Z = 5\n"}, msg="fix (reported by " + secrets()["email"] + ")")
        found = self.scan(sha)
        self.assertEqual([(w.startswith("commit "), k) for w, _l, k, _p in found], [(True, "email_address")])

    def test_allow_clears_one_finding(self):
        sha = self.repo.change({"data/x.csv": "a\n", "data/y.csv": "b\n"})
        found = self.scan(sha, allow=["data/x.csv", "data/y.csv:data_file"])
        self.assertEqual(found, [])
        self.assertEqual(len(self.scan(sha, allow=["data/x.csv:email_address"])), 2)

    def test_deleted_files_are_not_findings(self):
        sha = self.repo.change(deletes=("notes.md",))
        self.assertEqual(self.scan(sha), [])

    def test_this_test_file_and_the_tool_scan_clean(self):
        here = os.path.dirname(os.path.abspath(__file__))
        files = {}
        for name in ("kl_ship.py", "test_kl_ship.py"):
            with open(os.path.join(here, name), encoding="utf-8") as f:
                files[name] = f.read()
        sha = self.repo.change(files)
        self.assertEqual(self.scan(sha), [])


class PushTests(Base):
    def land_now(self, files):
        sha = self.repo.change(files)
        rc = kl_ship.land(self.repo.live, sha, now=True, reason="test", ship_dir=self.ship,
                          out=self.out, restart_runner=lambda *a: 0)
        self.assertEqual(rc, kl_ship.EXIT_OK)
        return sha

    def push(self, sha):
        return kl_ship.push(self.repo.live, sha, key_paths=[], ship_dir=self.ship, out=self.out)

    def test_refuses_what_has_not_landed(self):
        sha = self.repo.change({"tool.py": "Z = 4\n"})
        before = self.repo.origin_main()
        self.assertEqual(self.push(sha), kl_ship.EXIT_REFUSED)
        self.assertEqual(self.repo.origin_main(), before)

    def test_pushes_a_clean_landed_sha(self):
        sha = self.land_now({"tool.py": "Z = 4\n"})
        self.assertEqual(self.push(sha), kl_ship.EXIT_OK)
        self.assertEqual(self.repo.origin_main(), sha)
        row = kl_ship.read_rows(self.ship)[-1]
        self.assertEqual((row["step"], row["ok"], row["commits"]), ("push", True, 1))
        self.assertEqual(self.push(sha), kl_ship.EXIT_OK)       # already there
        self.assertTrue(kl_ship.read_rows(self.ship)[-1].get("already"))

    def test_pushes_only_the_sha_not_later_commits(self):
        sha = self.land_now({"tool.py": "Z = 4\n"})
        later = self.repo.commit_on_live("notes.md", "later\n")
        self.assertEqual(self.push(sha), kl_ship.EXIT_OK)
        self.assertEqual(self.repo.origin_main(), sha)
        self.assertNotEqual(self.repo.origin_main(), later)

    def test_a_finding_stops_the_push(self):
        sha = self.land_now({"cfg.py": "k = '" + secrets()["aws"] + "'\n"})
        before = self.repo.origin_main()
        self.assertEqual(self.push(sha), kl_ship.EXIT_REFUSED)
        self.assertEqual(self.repo.origin_main(), before)
        self.assertIn("aws_access_key", self.text())
        self.assertNotIn(secrets()["aws"], self.text())

    def test_never_forces_over_a_diverged_remote(self):
        sha = self.land_now({"tool.py": "Z = 4\n"})
        other = os.path.join(self.tmp, "other")
        sh(self.tmp, "clone", "-q", self.repo.origin, other)
        configure(other)
        write(other, "notes.md", "pushed elsewhere\n")
        sh(other, "commit", "-q", "-am", "elsewhere")
        sh(other, "push", "-q", "origin", "main")
        theirs = self.repo.origin_main()
        self.assertEqual(self.push(sha), kl_ship.EXIT_REFUSED)
        self.assertEqual(self.repo.origin_main(), theirs)
        self.assertIn("never a force push", self.text())


class WatchTests(Base):
    def setUp(self):
        super().setUp()
        self.sd = os.path.join(self.tmp, "status")
        os.makedirs(self.sd)
        self.sha = self.repo.change({"incentive_mm.py": "X = 2\n"})
        self.start = datetime(2026, 12, 6, 23, 55, 10, tzinfo=timezone.utc)
        kl_ship.write_row({"step": "land", "ok": True, "sha": self.sha, "restart": "self",
                           "ts": "2026-12-06T23:52:00+00:00"}, self.ship)

    def history(self, git_sha, ts):
        with open(os.path.join(self.sd, "config_history_2026-12-06.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": ts.isoformat(), "git_sha": git_sha, "run_id": "r2",
                                "config_hash": "c2", "config": {}}) + "\n")

    def log(self, lines):
        with open(os.path.join(self.sd, "incentive-mm-2026-12-06.log"), "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    def status(self, updated):
        with open(os.path.join(self.sd, "status_incentive_mm.json"), "w", encoding="utf-8") as f:
            json.dump({"updated_at": updated.strftime("%Y-%m-%dT%H:%M:%SZ"), "cycles_today": 40,
                       "errors_today": 0}, f)

    def old_and_new_run(self, new_extra=()):
        self.log(["2026-12-06 23:40:00Z [IMM] ! 10 position(s) unmarkable (valued at cost): A",
                  "2026-12-06 23:51:00Z [IMM] ! cycle error #1: old process",
                  "2026-12-06 23:54:30Z [IMM] source file changed on disk (synced deploy); clean exit",
                  "2026-12-06 18:54:40Z launcher: bot exited (code 0); restarting in 30s",
                  "2026-12-06 18:55:05Z launcher: starting incentive_mm live [MICRO-PROBE]",
                  *new_extra,
                  "2026-12-06 23:55:09Z [IMM] family verdicts: 175 loaded",
                  "2026-12-06 23:56:00Z [IMM] ! 11 position(s) unmarkable (valued at cost): B"])

    def watch(self, clock, **kw):
        return kl_ship.watch(self.repo.live, self.sha, status_dir=self.sd, ship_dir=self.ship,
                             clock=clock.now, sleep=clock.sleep, out=self.out, **kw)

    def test_ok(self):
        self.history(self.sha[:7], self.start)
        self.old_and_new_run()
        clock = Clock(datetime(2026, 12, 6, 23, 59, 30, tzinfo=timezone.utc))
        self.status(clock.t)
        self.assertEqual(self.watch(clock), kl_ship.EXIT_OK, self.text())
        row = kl_ship.read_rows(self.ship)[-1]
        self.assertEqual((row["step"], row["ok"], row["run_id"]), ("watch", True, "r2"))
        self.assertEqual(row["new_warning_kinds"], [])       # the old process's cycle error is not counted

    def test_waits_for_the_restart(self):
        clock = Clock(datetime(2026, 12, 6, 23, 53, tzinfo=timezone.utc))
        self.old_and_new_run()

        def appear():
            if clock.t >= self.start and not os.path.exists(
                    os.path.join(self.sd, "config_history_2026-12-06.jsonl")):
                self.history(self.sha[:7], self.start)
                self.status(clock.t + timedelta(minutes=5))
        clock.on_sleep = appear
        self.assertEqual(self.watch(clock), kl_ship.EXIT_OK, self.text())
        self.assertGreater(clock.slept, 100)

    def test_import_error_before_the_first_stamp_fails(self):
        self.history(self.sha[:7], self.start)
        self.old_and_new_run(new_extra=["Traceback (most recent call last):",
                                        '  File "incentive_mm.py", line 1'])
        clock = Clock(datetime(2026, 12, 6, 23, 59, 30, tzinfo=timezone.utc))
        self.status(clock.t)
        self.assertEqual(self.watch(clock), kl_ship.EXIT_FAILED)
        self.assertIn("traceback", self.text())

    def test_a_later_commit_counts(self):
        later = self.repo.change({"tool.py": "Z = 9\n"}, base=self.sha)
        self.history(later[:7], self.start)
        self.old_and_new_run()
        clock = Clock(datetime(2026, 12, 6, 23, 59, 30, tzinfo=timezone.utc))
        self.status(clock.t)
        self.assertEqual(self.watch(clock), kl_ship.EXIT_OK, self.text())

    def test_an_older_run_does_not_count_and_times_out(self):
        self.history(self.repo.head()[:7], self.start)      # still the old code
        clock = Clock(datetime(2026, 12, 6, 23, 59, tzinfo=timezone.utc))
        self.assertEqual(self.watch(clock, minutes=5), kl_ship.EXIT_TIMEOUT)
        self.assertFalse(kl_ship.read_rows(self.ship)[-1]["ok"])

    def test_new_warning_kind_is_listed_not_failed(self):
        self.history(self.sha[:7], self.start)
        self.old_and_new_run(new_extra=[])
        self.log(["2026-12-06 23:57:00Z [IMM] ! brand new problem with 3 markets"])
        clock = Clock(datetime(2026, 12, 6, 23, 59, 30, tzinfo=timezone.utc))
        self.status(clock.t)
        self.assertEqual(self.watch(clock), kl_ship.EXIT_OK)
        self.assertEqual(kl_ship.read_rows(self.ship)[-1]["new_warning_kinds"],
                         ["brand new problem with # markets"])

    def test_stale_status_fails(self):
        self.history(self.sha[:7], self.start)
        self.old_and_new_run()
        clock = Clock(datetime(2026, 12, 7, 0, 10, tzinfo=timezone.utc))
        self.status(datetime(2026, 12, 6, 23, 58, tzinfo=timezone.utc))
        self.assertEqual(self.watch(clock), kl_ship.EXIT_FAILED)
        self.assertIn("stale", self.text())


if __name__ == "__main__":
    unittest.main()
