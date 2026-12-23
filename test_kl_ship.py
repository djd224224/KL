"""Tests for kl_ship.py (P7: one approval per change). Every git repo here is a temp
folder with a bare "origin": no test touches the live tree, GitHub, the bot or a real key.
Secret-shaped test strings are built at run time, so this file itself scans clean."""
import imm_test_sandbox

imm_test_sandbox.install()

import contextlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import random  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402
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
        self.checked = []                   # (commit, bot files) of each load check

    def tearDown(self):
        self._tmp.cleanup()

    def loads_ok(self, wt, files):
        """THE LOAD CHECK's stand-in; LoadCheckTests and BatchLoadCheckTests run the real one."""
        self.checked.append((sh(wt, "rev-parse", "HEAD"), sorted(files)))
        return ""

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


class BatchPlanTests(unittest.TestCase):
    """THE BATCH PLAN: the start minute and what fits, from each module's measured time."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.ship = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def t(self, hh, mm, ss=0):
        return datetime(2026, 12, 6, hh, mm, ss, tzinfo=timezone.utc)

    def test_the_times_keep_the_last_runs(self):
        for secs in (10, 20, 30, 40, 50, 60):
            kl_ship.note_test_time(self.ship, "test_a", secs)
        self.assertEqual(kl_ship.test_times(self.ship), {"test_a": [20.0, 30.0, 40.0, 50.0, 60.0]})
        with open(os.path.join(self.ship, kl_ship.TEST_TIMES_FILE), "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertEqual(kl_ship.test_times(self.ship), {})          # unread: the seeds plan it

    def test_a_module_is_planned_at_its_longest_recent_run(self):
        times = {"test_a": [100.0, 400.0, 200.0]}
        self.assertEqual(kl_ship.module_secs(times, "test_a"), 400.0)
        self.assertEqual(kl_ship.module_secs({}, "test_incentive_mm"),
                         kl_ship.TEST_S_SEED["test_incentive_mm"])
        self.assertEqual(kl_ship.module_secs({}, "test_never_run"), kl_ship.TEST_S_DEFAULT)
        self.assertEqual(kl_ship.batch_modules([{"tests": ["a", "b"]}, {"tests": ["b", "c"]}]),
                         ["a", "b", "c"])
        self.assertEqual(kl_ship.plan_secs(["test_a"], times),
                         kl_ship.BATCH_OVERHEAD_S + kl_ship.BATCH_MARGIN * 400.0)

    def test_the_start_is_as_early_as_the_queue_needs(self):
        e = lambda *m: {"tests": list(m)}                                   # noqa: E731
        times = {"test_a": [120.0], "test_b": [600.0], "test_c": [3000.0]}
        self.assertEqual(kl_ship.batch_start_min([], times), 45)            # nothing: the latest
        self.assertEqual(kl_ship.batch_start_min([e("test_a")], times), 45) # 3.5 min: minute 45
        # 60 + 1.25 x 720 = 960 s = 16 min: done by minute 50 from minute 34
        self.assertEqual(kl_ship.batch_start_min([e("test_a"), e("test_b", "test_a")], times), 34)
        self.assertEqual(kl_ship.batch_start_min([e("test_c")], times), 25)  # never before 25
        self.assertTrue(kl_ship.in_batch_phase(self.t(23, 34), 34))
        self.assertFalse(kl_ship.in_batch_phase(self.t(23, 33, 59), 34))
        self.assertFalse(kl_ship.in_batch_phase(self.t(23, 55), 34))
        self.assertEqual(kl_ship.next_batch_start(self.t(23, 10), 34), self.t(23, 34))
        self.assertEqual(kl_ship.next_batch_start(self.t(23, 56), 34),
                         datetime(2026, 12, 7, 0, 34, tzinfo=timezone.utc))

    def test_what_fits_is_taken_oldest_first(self):
        times = {"test_big": [600.0], "test_a": [60.0], "test_b": [60.0]}
        q = [{"sha": "1", "tests": ["test_a"]}, {"sha": "2", "tests": ["test_big"]},
             {"sha": "3", "tests": ["test_b", "test_a"]}]
        take, wait = kl_ship.fit_batch(q, 600.0, times)        # 60 + 1.25 x 120 = 210 s fits
        self.assertEqual([x["sha"] for x in take], ["1", "3"])
        self.assertEqual([x["sha"] for x in wait], ["2"])        # first in line next hour
        take, wait = kl_ship.fit_batch(q, 1200.0, times)
        self.assertEqual([x["sha"] for x in take], ["1", "2", "3"])
        self.assertEqual(wait, [])

    def test_a_changes_own_times_plan_the_modules_no_batch_has_run(self):
        """TIMING NEW MODULES (Jack 2026-12-15: "a")."""
        times = {"test_a": [100.0]}
        q = [{"sha": "1", "tests": ["test_a", "test_n"], "secs": {"test_a": 5.0, "test_n": 7.0}},
             {"sha": "2", "tests": ["test_n", "test_m"], "secs": {"test_n": 12.0, "test_m": True}},
             {"sha": "3", "tests": ["test_o"]}]
        t = kl_ship.plan_times(q, times)
        self.assertEqual(t["test_a"], [100.0])                    # a batch's own run wins
        self.assertEqual(t["test_n"], [12.0])                     # the longer of two changes' runs
        self.assertNotIn("test_m", t)                             # not a time: the guess plans it
        self.assertEqual(kl_ship.plan_times(q, t), t)             # idempotent
        self.assertEqual(kl_ship.module_secs(t, "test_o"), kl_ship.TEST_S_DEFAULT)
        self.assertEqual(times, {"test_a": [100.0]})              # the batch runs' times untouched
        # 12/15: 30 small never-batched modules, on the guess 60 + 1.25 x 30 x 60 = 2,310 s, more
        # than any window (minute 25 to 54: 1,800 s); timed at 5 s each, 60 + 1.25 x 150 = 248 s
        mods = [f"test_n{i:02d}" for i in range(30)]
        guessed = [{"sha": "4", "tests": mods}]
        timed = [{"sha": "4", "tests": mods, "secs": {m: 5.0 for m in mods}}]
        self.assertEqual(kl_ship.batch_start_min(guessed, {}), 25)
        self.assertEqual(kl_ship.fit_batch(guessed, 1800.0, {})[0], [])
        self.assertEqual(kl_ship.batch_start_min(timed, {}), 45)
        self.assertEqual([x["sha"] for x in kl_ship.fit_batch(timed, 1800.0, {})[0]], ["4"])

    def test_the_queue_view_plans_with_the_entries_own_times(self):
        kl_ship.queue_update(self.ship, lambda q: q["entries"].append(
            {"sha": "a" * 40, "tests": ["test_a", "test_b"], "restart": True,
             "at": "2026-12-15T20:00:00+00:00", "secs": {"test_a": 4.0, "test_b": 8.0}}))
        lines = []
        kl_ship.show_queue(self.ship, out=lines.append)
        # 60 + 1.25 x 12 = 75 s (on the guess: 60 + 1.25 x 120 = 210 s)
        self.assertIn("plan: 2 module(s), ~1 min", "\n".join(lines))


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

    # THE BOT SAYS WHAT IT LOADED (2026-12-16)
    def _live_file(self, modules, module_watch=True, pid=4242):
        write(self.repo.live, "run-logs/incentive-mm/bot_modules.json",
              json.dumps({"pid": pid, "run_id": "r1", "module_watch": module_watch,
                          "modules": modules}))

    def test_a_module_the_running_bot_watches_restarts_it_itself(self):
        # e9341b8, 12/16: restart_imm.ps1 could not reach the S4U bot and exited 0
        self._live_file(["imm_helper.py", "imm_lazy.py"])
        with mock.patch.object(kl_ship, "_pid_is_python", lambda pid: pid == 4242):
            sha = self.repo.change({"imm_lazy.py": "def g():\n    return 2\n"})
            p = self.plan(sha)
            self.assertEqual(kl_ship.change_files(self.repo.live, sha)["restart"], "self")
        self.assertEqual((p["restart"], p["bot_files"]), ("self", ["imm_lazy.py"]))

    def test_a_module_only_the_bot_knows_it_loaded_is_a_bot_file(self):
        # nbm_text.py: loaded through rain_wknd_fair, never named by incentive_mm.py
        self._live_file(["imm_helper.py", "imm_lazy.py", "tool.py"])
        with mock.patch.object(kl_ship, "_pid_is_python", lambda pid: True):
            p = self.plan(self.repo.change({"tool.py": "Z = 4\n"}))
        self.assertEqual((p["restart"], p["bot_files"]), ("self", ["tool.py"]))

    def test_a_module_the_running_bot_has_not_loaded_is_load(self):
        # incentive_mm.py imports imm_lazy inside f(); this run has not called it: the new code
        # is what it will load, and no start will come for `watch` to wait on
        self._live_file(["imm_helper.py"])
        with mock.patch.object(kl_ship, "_pid_is_python", lambda pid: True):
            sha = self.repo.change({"imm_lazy.py": "def g():\n    return 2\n"})
            p = self.plan(sha)
            ch = kl_ship.change_files(self.repo.live, sha)
            both = self.plan(self.repo.change({"imm_lazy.py": "def g():\n    return 3\n",
                                               "imm_helper.py": "Y = 3\n"}))
        self.assertEqual((p["restart"], p["bot_files"]), ("load", ["imm_lazy.py"]))
        self.assertEqual(ch["restart"], "load")          # a bot change: the window's batch
        self.assertEqual(both["restart"], "self")        # one it loaded restarts it
        self.assertIn("load", kl_ship.RESTART_TEXT)

    def test_a_gone_run_is_the_old_way(self):
        self._live_file(["imm_lazy.py", "tool.py"])
        with mock.patch.object(kl_ship, "_pid_is_python", lambda pid: False):
            p = self.plan(self.repo.change({"imm_lazy.py": "def g():\n    return 2\n"}))
            q = self.plan(self.repo.change({"tool.py": "Z = 4\n"}))
        self.assertEqual((p["restart"], p["bot_files"]), ("python", ["imm_lazy.py"]))
        self.assertEqual((q["restart"], q["bot_files"]), ("none", []))

    def test_a_bot_without_its_module_watch_is_the_old_way(self):
        self._live_file(["imm_lazy.py"], module_watch=False)
        with mock.patch.object(kl_ship, "_pid_is_python", lambda pid: True):
            p = self.plan(self.repo.change({"imm_lazy.py": "def g():\n    return 2\n"}))
        self.assertEqual(p["restart"], "python")

    def test_a_launcher_change_still_bounces_the_task(self):
        self._live_file(["imm_lazy.py"])
        with mock.patch.object(kl_ship, "_pid_is_python", lambda pid: True):
            p = self.plan(self.repo.change({"run_incentive_mm.ps1": "$env:IMM_X = '2'\n",
                                            "imm_lazy.py": "def g():\n    return 2\n"}))
        self.assertEqual(p["restart"], "task")

    def test_an_unreadable_record_is_no_record(self):
        write(self.repo.live, "run-logs/incentive-mm/bot_modules.json", "{not json")
        self.assertIsNone(kl_ship.live_bot(self.repo.live, pid_alive=lambda pid: True))
        self._live_file(["imm_lazy.py", "sub/x.py", "incentive_mm.py"])
        live = kl_ship.live_bot(self.repo.live, pid_alive=lambda pid: True)
        self.assertEqual(kl_ship.live_modules(live), {"imm_lazy.py"})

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


class LandBase(Base):
    def land(self, sha, clock=None, **kw):
        clock = clock or Clock(datetime(2026, 12, 6, 23, 51, tzinfo=timezone.utc))
        kw.setdefault("restart_runner", self.runner)
        kw.setdefault("load_check", self.loads_ok)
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


class LandTests(LandBase):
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

    # THE LAUNCHER IT COULD NOT STOP (2026-12-17): batch 10a02f5's -Task restart ran from a
    # normal shell and could not stop the task's launcher; the script now ends with exit 5
    # before it touches the task or a bot, and the landing says what that means.

    def test_a_launcher_the_restart_could_not_stop_is_said_plainly_with_the_command(self):
        self.runner_rc = kl_ship.RESTART_NEEDS_ELEVATION
        sha = self.repo.change({"run_incentive_mm.ps1": "$env:IMM_X = '2'\n"})
        self.assertEqual(self.land(sha), kl_ship.EXIT_FAILED)
        self.assertEqual(self.repo.head(), sha)       # the landing is on main
        self.assertEqual(self.restarts, [True])
        row = self.rows()[-1]
        self.assertFalse(row["ok"])
        self.assertEqual((row["restart"], row["restart_rc"]), ("task", 5))
        problem = row["problems"][0]
        self.assertIn("the launcher change is NOT LIVE", problem)
        self.assertIn("the landing is on main", problem)
        self.assertIn("could not stop the task's launcher from this shell", problem)
        self.assertIn("the task was not stopped and no bot was asked to hand over", problem)
        command = ('powershell -NoProfile -ExecutionPolicy Bypass -File "'
                   + os.path.join(self.repo.live, "restart_imm.ps1") + '" -Task')
        self.assertTrue(problem.endswith("Run this from an ELEVATED PowerShell: " + command), problem)
        self.assertNotIn("exited 5", problem)
        text = self.text()
        self.assertIn("PROBLEM: the launcher change is NOT LIVE", text)
        self.assertIn(command, text)
        self.assertIn(f"next: the elevated restart above, then python kl_ship.py watch {sha[:7]}", text)
        self.assertNotIn(f"next: python kl_ship.py watch {sha[:7]}", text)

    # A LAUNCHER RESTART HAS A WAY BACK (2026-12-22): imm_restart_guard.py runs it

    def run_script(self, task, guard_rc, guard=True):
        for name in [kl_ship.RESTART_SCRIPT] + ([kl_ship.GUARD_SCRIPT] if guard else []):
            with open(os.path.join(self.repo.live, name), "w") as f:
                f.write("x")
        ran = []

        def fake(args, cwd=None, timeout=0):
            ran.append(os.path.basename(args[1]) if args[0] == sys.executable else "restart_imm")
            rc = guard_rc if ran[-1] == kl_ship.GUARD_SCRIPT else 0
            return subprocess.CompletedProcess(args, rc, stdout="", stderr="")
        with mock.patch.object(kl_ship, "_run", fake):
            return kl_ship.run_restart_script(self.repo.live, task, self.out), ran

    def test_a_launcher_restart_goes_through_the_guard_and_the_code_restart_does_not(self):
        self.assertEqual(self.run_script(True, 0), (0, [kl_ship.GUARD_SCRIPT]))
        self.assertEqual(self.run_script(True, kl_ship.GUARD_WENT_BACK), (4, [kl_ship.GUARD_SCRIPT]))
        self.assertEqual(self.run_script(False, 0), (0, ["restart_imm"]))

    def test_a_guard_that_refuses_or_is_missing_leaves_the_plain_restart(self):
        self.assertEqual(self.run_script(True, kl_ship.GUARD_REFUSED),
                         (0, [kl_ship.GUARD_SCRIPT, "restart_imm"]))
        os.remove(os.path.join(self.repo.live, kl_ship.GUARD_SCRIPT))
        self.assertEqual(self.run_script(True, 0, guard=False), (0, ["restart_imm"]))

    def test_a_landing_the_guard_took_back_is_not_called_live(self):
        for rc, said in ((kl_ship.GUARD_WENT_BACK, "NOT LIVE"), (kl_ship.GUARD_DOWN, "NOT QUOTING")):
            self.runner_rc = rc
            sha = self.repo.change({"run_incentive_mm.ps1": f"$env:IMM_X = '{rc}'\n"})
            self.assertEqual(self.land(sha), kl_ship.EXIT_FAILED)
            self.assertIn(said, self.rows()[-1]["problems"][0])

    def test_the_guards_exit_codes_are_the_ones_it_uses(self):
        import imm_restart_guard as g
        self.assertEqual((g.REFUSED, g.OLD, g.DOWN, g.NEEDS_ELEVATION),
                         (kl_ship.GUARD_REFUSED, kl_ship.GUARD_WENT_BACK, kl_ship.GUARD_DOWN,
                          kl_ship.RESTART_NEEDS_ELEVATION))

    def test_exit_5_from_the_python_restart_is_an_ordinary_failure(self):
        self.runner_rc = kl_ship.RESTART_NEEDS_ELEVATION
        sha = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.assertEqual(self.land(sha), kl_ship.EXIT_FAILED)
        self.assertEqual(self.restarts, [False])
        self.assertEqual(self.rows()[-1]["problems"], ["restart_imm.ps1 exited 5"])
        self.assertIn(f"next: python kl_ship.py watch {sha[:7]}", self.text())

    def test_the_exit_code_is_the_one_the_restart_script_uses(self):
        here = os.path.dirname(os.path.abspath(kl_ship.__file__))
        with open(os.path.join(here, kl_ship.RESTART_SCRIPT), encoding="utf-8-sig") as f:
            script = f.read()
        self.assertIn(f"$ExitNeedsElevation = {kl_ship.RESTART_NEEDS_ELEVATION}\n", script.replace("\r\n", "\n"))
        self.assertEqual(script.count("exit $ExitNeedsElevation"), 2)   # before the stop, and the sweep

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


class LoadCheckTests(LandBase):
    """THE LOAD CHECK (Jack 2026-12-23), the real one: a child python loads the fake repo's bot."""
    OUTSIDE = datetime(2026, 12, 6, 23, 10, tzinfo=timezone.utc)

    def land(self, sha, clock=None, **kw):
        self.clock = clock or Clock(self.OUTSIDE)
        kw.setdefault("load_check", kl_ship.run_load_check)
        return super().land(sha, self.clock, **kw)

    def refuses(self, sha, *words, **kw):
        before = self.repo.head()
        self.assertEqual(self.land(sha, **kw), kl_ship.EXIT_REFUSED, self.text())
        self.assertEqual(self.repo.head(), before)
        self.assertEqual(self.restarts, [])
        self.assertEqual(self.clock.slept, 0)           # said at once, not after the window's wait
        row = self.rows()[-1]
        self.assertFalse(row["ok"])
        self.assertIn("does not load", row["refused"][0])
        for w in words:
            self.assertIn(w, row["refused"][0])
        self.assertNotIn("kl-ship-time", sh(self.repo.live, "worktree", "list"))

    def test_a_syntax_error_is_refused_with_its_line(self):
        self.refuses(self.repo.change({"incentive_mm.py": "X = 1\nY = (2\n"}),
                     "SyntaxError", "incentive_mm.py line 2")

    def test_an_error_while_loading_is_refused_with_its_line(self):
        self.refuses(self.repo.change({"incentive_mm.py": "import os\nX = NOT_DEFINED\n"}),
                     "NameError", "NOT_DEFINED", "incentive_mm.py line 2")

    def test_now_is_checked_too(self):
        self.refuses(self.repo.change({"incentive_mm.py": "X = NOT_DEFINED\n"}), "NameError",
                     now=True, reason="a fix")

    def test_a_changed_module_the_bot_only_imports_later_is_checked(self):
        # imm_lazy is imported inside a function: importing incentive_mm alone passes
        self.refuses(self.repo.change({"imm_lazy.py": "def g(:\n    return 1\n"}),
                     "SyntaxError", "imm_lazy.py line 1")

    def test_a_deleted_module_the_bot_still_imports_is_refused(self):
        self.refuses(self.repo.change(deletes=("imm_helper.py",)), "ModuleNotFoundError",
                     "imm_helper", allow_delete=True)

    def test_a_deleted_module_nothing_imports_any_more_lands(self):
        sha = self.repo.change({"incentive_mm.py": "import os\n"}, deletes=("imm_helper.py",))
        self.assertEqual(self.land(sha, allow_delete=True), kl_ship.EXIT_OK, self.text())
        self.assertEqual(self.repo.head(), sha)

    def test_a_module_that_ends_the_process_quietly_did_not_load(self):
        self.refuses(self.repo.change({"incentive_mm.py": "import sys\nsys.exit(0)\n"}),
                     "exit code 0")

    def test_code_that_never_finishes_loading_is_refused(self):
        sha = self.repo.change({"incentive_mm.py": "import time\ntime.sleep(60)\n"})
        with mock.patch.object(kl_ship, "LOAD_CHECK_TIMEOUT_S", 2):
            self.refuses(sha, "had not loaded after 2 s")

    def test_the_launchers_env_is_the_bots(self):
        # the live reader on the change's own launcher: a value the bot cannot read is refused
        with open(os.path.join(os.path.dirname(os.path.abspath(kl_ship.__file__)),
                               "imm_launcher_env.py"), encoding="utf-8") as f:
            reader = f.read()
        base = {"imm_launcher_env.py": reader,
                "incentive_mm.py": "import os\nX = float(os.environ['IMM_TEST_LOAD_X'])\n"}
        self.refuses(self.repo.change({**base, "run_incentive_mm.ps1":
                                       '$env:IMM_TEST_LOAD_X = "1.2.3"\n'}), "ValueError", "1.2.3")
        sha = self.repo.change({**base, "run_incentive_mm.ps1": '$env:IMM_TEST_LOAD_X = "1.2"\n'})
        self.assertEqual(self.land(sha), kl_ship.EXIT_OK, self.text())

    def test_code_that_loads_lands_and_the_change_is_what_was_checked(self):
        sha = self.repo.change({"incentive_mm.py": "import imm_helper\nX = imm_helper.Y + 1\n"})
        self.assertEqual(self.land(sha), kl_ship.EXIT_OK, self.text())
        self.assertEqual(self.repo.head(), sha)
        self.assertGreater(self.clock.slept, 0)
        self.assertIn("it loads", self.text())
        self.assertNotIn("load_check", self.rows()[-1])

    def test_a_change_the_bot_does_not_load_is_not_checked(self):
        sha = self.repo.change({"tool.py": "def broken(:\n"})
        self.assertEqual(self.land(sha, load_check=self.loads_ok), kl_ship.EXIT_OK)
        self.assertEqual(self.checked, [])
        self.assertNotIn("load check", self.text())

    def test_every_kind_of_bot_change_is_checked_once(self):
        for f, txt in (("imm_helper.py", "Y = 3\n"), ("run_incentive_mm.ps1", "$env:IMM_X = '2'\n"),
                       ("incentive_mm.py", "X = 2\n")):
            self.checked = []
            sha = self.repo.change({f: txt})
            self.assertEqual(self.land(sha, load_check=self.loads_ok), kl_ship.EXIT_OK)
            self.assertEqual(self.checked, [(sha, [f])])

    def test_the_way_past_it_needs_now_and_is_logged(self):
        sha = self.repo.change({"incentive_mm.py": "X = NOT_DEFINED\n"})
        self.assertEqual(self.land(sha, load_check=None), kl_ship.EXIT_REFUSED)
        self.assertIn("--no-load-check goes with --now", self.rows()[-1]["refused"][0])
        self.assertEqual(self.land(sha, load_check=None, now=True, reason="the check is broken"),
                         kl_ship.EXIT_OK)
        self.assertEqual(self.repo.head(), sha)
        self.assertIs(self.rows()[-1]["load_check"], False)
        self.assertIn("NOT checked", self.text())

    def test_the_command_line(self):
        with mock.patch.object(kl_ship, "land", return_value=0) as land:
            kl_ship.main(["--repo", self.repo.live, "land", "abc"])
            self.assertIs(land.call_args.kwargs["load_check"], kl_ship.run_load_check)
            kl_ship.main(["--repo", self.repo.live, "land", "abc", "--now", "why", "--no-load-check"])
            self.assertIsNone(land.call_args.kwargs["load_check"])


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
                          restart_runner=lambda r, t, o: 0, ship_dir=self.ship, out=self.out,
                          load_check=self.loads_ok)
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
                          out=self.out, restart_runner=lambda *a: 0, load_check=self.loads_ok)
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

    def test_a_bot_that_stayed_on_its_old_code_is_said_at_once(self):
        # incentive_mm's STAY_ON_BAD_CODE: no start will come, so the watch does not wait for one
        self.log(["2026-12-06 23:20:00Z [IMM] ! NEW CODE DOES NOT LOAD (imm_old.py): an older one",
                  "2026-12-06 23:53:10Z [IMM] ! NEW CODE DOES NOT LOAD (incentive_mm.py): NameError"])
        clock = Clock(datetime(2026, 12, 6, 23, 53, tzinfo=timezone.utc))
        self.assertEqual(self.watch(clock), kl_ship.EXIT_FAILED)
        self.assertLess(clock.slept, 60)
        self.assertIn("keeps quoting on the code it ran before", self.text())
        self.assertIn("(incentive_mm.py): NameError", self.text())
        self.assertIn("(incentive_mm.py)", kl_ship.read_rows(self.ship)[-1]["stayed"])

    def test_an_older_stay_line_is_not_this_landings(self):
        self.log(["2026-12-06 23:20:00Z [IMM] ! NEW CODE DOES NOT LOAD (imm_old.py): an older one"])
        clock = Clock(datetime(2026, 12, 6, 23, 53, tzinfo=timezone.utc))
        self.assertEqual(self.watch(clock, minutes=5), kl_ship.EXIT_TIMEOUT)

    def test_new_warning_kind_is_listed_not_failed(self):
        self.history(self.sha[:7], self.start)
        self.old_and_new_run(new_extra=[])
        self.log(["2026-12-06 23:57:00Z [IMM] ! brand new problem with 3 markets"])
        clock = Clock(datetime(2026, 12, 6, 23, 59, 30, tzinfo=timezone.utc))
        self.status(clock.t)
        self.assertEqual(self.watch(clock), kl_ship.EXIT_OK)
        self.assertEqual(kl_ship.read_rows(self.ship)[-1]["new_warning_kinds"],
                         ["brand new problem with # markets"])

    def test_a_load_landing_is_watched_without_waiting_for_a_start(self):
        kl_ship.write_row({"step": "land", "ok": True, "sha": self.sha, "restart": "load",
                           "ts": "2026-12-06T23:52:00+00:00"}, self.ship)
        self.log(["2026-12-06 23:53:00Z [IMM] family verdicts: 175 loaded"])
        clock = Clock(datetime(2026, 12, 6, 23, 52, 30, tzinfo=timezone.utc))
        clock.on_sleep = lambda: self.status(clock.t)
        self.status(clock.t)
        self.assertEqual(self.watch(clock), kl_ship.EXIT_OK, self.text())
        self.assertNotIn("waiting for the bot to start", self.text())

    def test_stale_status_fails(self):
        self.history(self.sha[:7], self.start)
        self.old_and_new_run()
        clock = Clock(datetime(2026, 12, 7, 0, 10, tzinfo=timezone.utc))
        self.status(datetime(2026, 12, 6, 23, 58, tzinfo=timezone.utc))
        self.assertEqual(self.watch(clock), kl_ship.EXIT_FAILED)
        self.assertIn("stale", self.text())

    # THE FIRST CYCLE (Jack 2026-12-17). The status is written at a cycle's end; the first
    # cycle after a restart re-prices the book it was handed and took 6-8 min on 12/17,
    # so both watches that day failed at 4 min on a healthy bot.

    def orders(self, clock, n, run="r2"):
        day = clock.t.date().isoformat()        # the sink is per UTC day
        with open(os.path.join(self.sd, f"orders_{day}.jsonl"), "a", encoding="utf-8") as f:
            for _ in range(n):
                f.write(json.dumps({"ts": clock.t.isoformat(), "kind": "place", "run_id": run}) + "\n")

    def old_status_and_run(self):
        self.history(self.sha[:7], self.start)
        self.old_and_new_run()
        self.status(datetime(2026, 12, 6, 23, 54, 20, tzinfo=timezone.utc))    # the old run's last

    def test_a_slow_first_cycle_is_waited_for(self):
        self.old_status_and_run()
        clock = Clock(self.start + timedelta(seconds=245))
        self.orders(clock, 50, run="r1")        # the old run's rows: not the new run's
        self.orders(clock, 7)                   # already there when the wait starts: not counted
        first = self.start + timedelta(minutes=8, seconds=17)     # 00:03:27Z, the next UTC day

        def cycle():
            self.orders(clock, 30)
            if clock.t >= first and (self.read_status() or "") < "2026-12-07T00:03":
                self.status(first)
        clock.on_sleep = cycle
        self.assertEqual(self.watch(clock), kl_ship.EXIT_OK, self.text())
        self.assertIn("waiting up to 15 min from its start (00:10:10Z)", self.text())
        self.assertIn("still in its first cycle at", self.text())
        self.assertIn("first status since the restart at 00:03:27Z, 8.3 min after the start", self.text())
        self.assertLess(clock.t, first + timedelta(seconds=21))     # no wait past the status
        row = kl_ship.read_rows(self.ship)[-1]
        self.assertTrue(row["ok"])
        self.assertEqual(row["first_status_s"], 497)
        # 13 looks of 20 s, 30 rows each, across the UTC midnight roll: each row once
        self.assertEqual(row["first_cycle_orders"], 13 * 30)

    def read_status(self):
        with open(os.path.join(self.sd, "status_incentive_mm.json"), encoding="utf-8") as f:
            return json.load(f).get("updated_at")

    def test_a_dead_restart_still_fails_at_the_bound(self):
        self.old_status_and_run()
        clock = Clock(self.start + timedelta(seconds=245))
        self.assertEqual(self.watch(clock), kl_ship.EXIT_FAILED, self.text())
        bound = self.start + timedelta(minutes=kl_ship.FIRST_STATUS_MIN)
        self.assertGreaterEqual(clock.t, bound)
        self.assertLess(clock.t, bound + timedelta(seconds=kl_ship.FIRST_STATUS_POLL_S))
        self.assertIn("has not written its status since the restart, 15.0 min ago", self.text())
        self.assertIn("placed no orders while waited for: dead or stuck?", self.text())
        self.assertNotIn("stale", self.text())          # one problem, said once
        row = kl_ship.read_rows(self.ship)[-1]
        self.assertFalse(row["ok"])
        self.assertIsNone(row["first_status_s"])
        self.assertEqual(row["first_cycle_orders"], 0)

    def test_a_run_stuck_in_its_first_cycle_fails_at_its_bound(self):
        self.old_status_and_run()
        clock = Clock(self.start + timedelta(seconds=245))
        clock.on_sleep = lambda: self.orders(clock, 4)
        self.assertEqual(self.watch(clock, first_status_min=10), kl_ship.EXIT_FAILED, self.text())
        self.assertLess(clock.t, self.start + timedelta(minutes=10, seconds=21))
        self.assertIn("a first cycle gets 10 min", self.text())
        self.assertIn("stuck in its first cycle?", self.text())
        self.assertGreater(kl_ship.read_rows(self.ship)[-1]["first_cycle_orders"], 0)

    def test_a_status_written_since_the_restart_is_not_waited_for(self):
        self.old_status_and_run()
        clock = Clock(self.start + timedelta(seconds=245))
        self.status(self.start + timedelta(seconds=200))
        self.assertEqual(self.watch(clock), kl_ship.EXIT_OK, self.text())
        self.assertEqual(clock.slept, 0)
        self.assertNotIn("first cycle", self.text())
        self.assertNotIn("first_status_s", kl_ship.read_rows(self.ship)[-1])


class FileLockTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = os.path.join(self._tmp.name, "d", "x.lock")

    def tearDown(self):
        self._tmp.cleanup()

    def test_one_holder_at_a_time(self):
        a, b = kl_ship.FileLock(self.path), kl_ship.FileLock(self.path)
        self.assertFalse(b.held_elsewhere())           # no file yet: nobody holds it
        self.assertTrue(a.acquire(0))
        self.assertFalse(b.acquire(0))
        self.assertTrue(b.held_elsewhere())
        self.assertFalse(a.held_elsewhere())           # its own holder
        a.release()
        self.assertFalse(b.held_elsewhere())
        self.assertTrue(b.acquire(0))
        b.release()

    def test_a_dead_holder_frees_it(self):
        code = ("import sys, kl_ship; l = kl_ship.FileLock(sys.argv[1]); "
                "print(l.acquire(0), flush=True); sys.stdin.read()")
        p = subprocess.Popen([sys.executable, "-c", code, self.path], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True, cwd=os.path.dirname(kl_ship.__file__))
        try:
            self.assertEqual(p.stdout.readline().strip(), "True")
            self.assertTrue(kl_ship.FileLock(self.path).held_elsewhere())
        finally:
            p.kill()
            p.wait()
            p.stdin.close()
            p.stdout.close()
        self.assertFalse(kl_ship.FileLock(self.path).held_elsewhere())


class BatchBase(Base):
    """THE WINDOW BATCH. One land() runs in this process; other sessions' waiting kl_ships
    are queue entries whose wait lock this test holds."""

    def setUp(self):
        super().setUp()
        self.restarts = []
        self.runner_rc = 0
        self.ran = []                       # (module, files the batch's worktree holds)
        self.failing = set()
        self.test_minutes = 0.0
        self.clock = Clock(datetime(2026, 12, 6, 23, 30, tzinfo=timezone.utc))
        self.held_locks = []
        for m in ("test_a", "test_b", "test_x"):      # the modules --tests names must exist
            write(self.repo.live, f"{m}.py", "")
        sh(self.repo.live, "add", "-A")
        sh(self.repo.live, "commit", "-q", "-m", "test modules")

    def tearDown(self):
        for lk in self.held_locks:
            lk.release()
        super().tearDown()

    def runner(self, repo, task, out):
        self.restarts.append(task)
        return self.runner_rc

    def fake_tests(self, wt, module):
        files = {}
        for f in ("imm_helper.py", "imm_lazy.py", "incentive_mm.py", "tool.py", "notes.md"):
            with open(os.path.join(wt, f), encoding="utf-8") as fh:
                files[f] = fh.read()
        self.ran.append((module, files))
        self.clock.t += timedelta(minutes=self.test_minutes)
        return 1 if module in self.failing else 0

    def land(self, sha, tests="test_a", **kw):
        kw.setdefault("restart_runner", self.runner)
        kw.setdefault("test_runner", self.fake_tests)
        kw.setdefault("time_modules", False)            # the timing tests turn it on
        kw.setdefault("load_check", self.loads_ok)
        return kl_ship.land(self.repo.live, sha, clock=self.clock.now, sleep=self.clock.sleep,
                            ship_dir=self.ship, out=self.out, tests=tests, **kw)

    def other_waiter(self, sha, tests=("test_b",), alive=True):
        """Another session's kl_ship, queued for the window and still waiting."""
        kl_ship.queue_update(self.ship, lambda q: q["entries"].append(
            {"sha": sha, "tests": list(tests), "restart": True, "at": "2026-12-06T23:20:00+00:00"}))
        if alive:
            lk = kl_ship.wait_lock(self.ship, sha)
            self.assertTrue(lk.acquire(0))
            self.held_locks.append(lk)

    def queue(self):
        return kl_ship.queue_read(self.ship)

    def set_times(self, times):
        os.makedirs(self.ship, exist_ok=True)
        with open(os.path.join(self.ship, kl_ship.TEST_TIMES_FILE), "w", encoding="utf-8") as f:
            json.dump(times, f)

    def rows(self):
        return kl_ship.read_rows(self.ship)

    def contains(self, sha):
        return kl_ship.is_ancestor(self.repo.live, sha, self.repo.head())


class BatchTests(BatchBase):
    # ------------------------------------------------------------ the batch lands as one

    def test_two_bot_changes_land_as_one_tested_batch(self):
        b = self.repo.change({"imm_lazy.py": "def g():\n    return 2\n"})
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.other_waiter(b, tests=("test_b",))
        self.assertEqual(self.land(a, tests="test_a test_b"), kl_ship.EXIT_OK, self.text())
        head = self.repo.head()
        self.assertTrue(self.contains(a) and self.contains(b))
        self.assertNotIn(head, (a, b))                  # the batch's merge commit
        self.assertEqual([m for m, _ in self.ran], ["test_b", "test_a"])    # the union, once each
        for _, files in self.ran:                       # tested on the merged commit, both in it
            self.assertEqual(files["imm_helper.py"], "Y = 3\n")
            self.assertEqual(files["imm_lazy.py"], "def g():\n    return 2\n")
        self.assertEqual(self.restarts, [False])        # one restart for both
        self.assertTrue(kl_ship.in_window(self.clock.t))
        batch_row = [r for r in self.rows() if r.get("sha") == head][-1]
        self.assertEqual(batch_row["batch_of"], [b, a])
        self.assertEqual(batch_row["tested"], ["test_b", "test_a"])
        self.assertEqual(batch_row["restart"], "python")
        for s in (a, b):
            r = [r for r in self.rows() if r.get("sha") == s][-1]
            self.assertTrue(r["ok"])
            self.assertEqual(r["in_batch"], head)
        oc = self.queue()["outcomes"][b]
        self.assertTrue(oc["ok"])
        self.assertEqual(oc["batch"], head)
        self.assertEqual(self.queue()["entries"], [])
        self.assertEqual(self.queue()["windows"]["2026-12-06T23"]["landed"], [head])
        self.assertIn(f"next: python kl_ship.py push {head[:7]}", self.text())
        self.assertFalse(os.path.exists(os.path.join(self.repo.live, ".claude", "worktrees",
                                                     f"kl-ship-batch-{os.getpid()}")))
        self.assertNotIn("kl-ship-batch", sh(self.repo.live, "worktree", "list"))

    def test_a_batch_whose_task_restart_could_not_stop_the_launcher_says_so(self):
        # 2026-12-17 17:50Z, batch 10a02f5: a launcher change in the window's batch
        self.runner_rc = kl_ship.RESTART_NEEDS_ELEVATION
        b = self.repo.change({"imm_lazy.py": "def g():\n    return 2\n"})
        a = self.repo.change({"run_incentive_mm.ps1": "$env:IMM_X = '2'\n"})
        self.other_waiter(b, tests=("test_b",))
        self.assertEqual(self.land(a, tests="test_a test_b"), kl_ship.EXIT_FAILED, self.text())
        head = self.repo.head()
        self.assertTrue(self.contains(a) and self.contains(b))     # the batch is on main
        self.assertEqual(self.restarts, [True])
        batch_row = [r for r in self.rows() if r.get("sha") == head][-1]
        self.assertEqual((batch_row["restart"], batch_row["restart_rc"]), ("task", 5))
        self.assertIn("the launcher change is NOT LIVE", batch_row["problems"][0])
        self.assertIn("ELEVATED PowerShell: powershell -NoProfile -ExecutionPolicy Bypass -File",
                      batch_row["problems"][0])
        self.assertIn("PROBLEM: the launcher change is NOT LIVE", self.text())

    def test_main_moved_by_a_tool_change_is_merged_not_refused(self):
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        moved = []

        def other_session():
            if not moved:
                moved.append(self.repo.commit_on_live("tool.py", "Z = 9\n"))
        self.clock.on_sleep = other_session
        self.assertEqual(self.land(a), kl_ship.EXIT_OK, self.text())
        self.assertTrue(self.contains(a) and self.contains(moved[0]))
        self.assertEqual([m for m, _ in self.ran], ["test_a"])
        self.assertEqual(self.ran[0][1]["tool.py"], "Z = 9\n")     # tested with main's new commit
        self.assertEqual(self.restarts, [False])

    def test_one_change_on_top_of_main_lands_its_own_sha_untested(self):
        a = self.repo.change({"incentive_mm.py": "X = 2\n"})
        self.assertEqual(self.land(a), kl_ship.EXIT_OK, self.text())
        self.assertEqual(self.repo.head(), a)
        self.assertEqual(self.ran, [])
        self.assertEqual(self.clock.t, datetime(2026, 12, 6, 23, 50, tzinfo=timezone.utc))
        self.assertEqual(self.restarts, [])             # incentive_mm.py restarts itself
        self.assertIn(f"landed as {a[:7]}", self.text())

    # ------------------------------------------------------------ only the bad change waits

    def test_a_conflict_holds_only_that_change(self):
        b = self.repo.change({"imm_helper.py": "Y = 4\n"})
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.other_waiter(b)
        self.assertEqual(self.land(a), kl_ship.EXIT_REFUSED, self.text())
        self.assertEqual(self.repo.head(), b)           # b alone: its own sha
        self.assertIn("conflicts", self.text())
        self.assertFalse(self.queue()["outcomes"][a]["ok"])
        self.assertTrue(self.queue()["outcomes"][b]["ok"])
        refused = [r for r in self.rows() if r.get("sha") == a and not r["ok"]]
        self.assertIn("conflicts", refused[-1]["refused"][0])
        self.assertEqual(sh(self.repo.live, "status", "--porcelain", "--untracked-files=no"), "")

    def test_a_failing_module_holds_its_change_and_the_rest_land(self):
        b = self.repo.change({"imm_helper.py": "Y = 3\n"})
        a = self.repo.change({"incentive_mm.py": "import imm_helper\nX = 2\n"})
        self.other_waiter(b, tests=("test_b",))
        self.failing = {"test_a"}
        self.assertEqual(self.land(a), kl_ship.EXIT_REFUSED, self.text())
        self.assertEqual(self.repo.head(), b)
        self.assertIn("test_a failed on the window's batch", self.text())
        self.assertTrue(self.queue()["outcomes"][b]["ok"])

    def test_a_module_both_list_holds_the_newer_first(self):
        b = self.repo.change({"imm_helper.py": "Y = 3\n"})
        a = self.repo.change({"incentive_mm.py": "import imm_helper\nX = 2\n"})
        self.other_waiter(b, tests=("test_x",))
        self.failing = {"test_x"}
        self.assertEqual(self.land(a, tests="test_x"), kl_ship.EXIT_REFUSED, self.text())
        self.assertEqual(self.repo.head(), b)           # b alone sits on main: its own tested sha
        self.assertEqual([m for m, _ in self.ran], ["test_x"])

    def test_main_failing_holds_everything(self):
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        before = self.repo.commit_on_live("tool.py", "Z = 9\n")
        self.failing = {"test_a"}
        self.assertEqual(self.land(a), kl_ship.EXIT_REFUSED, self.text())
        self.assertEqual(self.repo.head(), before)
        self.assertEqual([m for m, _ in self.ran], ["test_a"])    # queued and tested, not refused at once
        self.assertIn("test_a failed on the window's batch", self.text())
        self.assertEqual(self.restarts, [])

    def test_a_hand_edited_file_holds_only_its_change(self):
        b = self.repo.change({"tool.py": "Z = 5\n"})
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.other_waiter(b)
        write(self.repo.live, "tool.py", "Z = 77\n")            # by hand, after b queued
        self.assertEqual(self.land(a), kl_ship.EXIT_OK, self.text())
        self.assertEqual(self.repo.head(), a)
        self.assertIn("tool.py has uncommitted changes", self.queue()["outcomes"][b]["why"])
        self.assertFalse(self.queue()["outcomes"][b]["ok"])

    def test_a_moved_main_still_checks_the_live_tree_at_queueing(self):
        a = self.repo.change({"imm_helper.py": "Y = 3\n", "imm_new.py": "N = 1\n"})
        self.repo.commit_on_live("tool.py", "Z = 9\n")
        write(self.repo.live, "imm_new.py", "stray\n")
        self.assertEqual(self.land(a), kl_ship.EXIT_REFUSED)
        self.assertIn("imm_new.py already exists in the live tree", self.text())
        self.assertEqual(self.clock.slept, 0)                   # at once, not at minute 45
        self.assertEqual(self.queue()["entries"], [])

    def test_a_hand_edit_during_the_wait_refuses_the_batch(self):
        b = self.repo.change({"tool.py": "Z = 5\n"})
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.other_waiter(b)
        before = self.repo.head()

        def hand_edit():
            if self.clock.t.minute >= 47:
                write(self.repo.live, "imm_helper.py", "Y = 99\n")
        self.clock.on_sleep = hand_edit
        self.assertEqual(self.land(a), kl_ship.EXIT_REFUSED, self.text())
        self.assertEqual(self.repo.head(), before)
        self.assertIn("uncommitted changes", self.queue()["outcomes"][b]["why"])
        self.assertEqual(self.restarts, [])

    def test_the_wave_skill_warning_prints_once(self):
        a = self.repo.change({"incentive_mm.py": "X = 2\n", "pvd_new.py": "W = 1\n"})
        self.assertEqual(self.land(a), kl_ship.EXIT_OK, self.text())
        self.assertEqual(self.text().count("WARNING (wave skill)"), 1)

    # ------------------------------------------------------------ time and dead waiters

    def test_out_of_time_waits_for_the_next_window(self):
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.repo.commit_on_live("tool.py", "Z = 9\n")
        self.test_minutes = 11                          # the first batch's tests run past :54
        calls = []

        def slow_then_fast(wt, m):
            calls.append(m)
            rc = self.fake_tests(wt, m)
            self.test_minutes = 0.5
            return rc
        self.assertEqual(self.land(a, test_runner=slow_then_fast), kl_ship.EXIT_OK, self.text())
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.clock.t.hour, 0)          # the next hour's window
        self.assertTrue(kl_ship.in_window(self.clock.t))
        self.assertTrue(self.contains(a))
        self.assertTrue(self.queue()["windows"]["2026-12-06T23"]["late"])
        self.assertIn("out of time", self.text())

    def test_never_landing_gives_up_after_the_max_windows(self):
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.repo.commit_on_live("tool.py", "Z = 9\n")
        self.test_minutes = 31              # longer than any window, even one built from minute 25
        self.assertEqual(self.land(a), kl_ship.EXIT_REFUSED, self.text())
        self.assertFalse(self.contains(a))
        self.assertEqual(len(self.ran), 1)  # the next windows plan the measured 31 min: no run
        self.assertIn("more than any window has: land it with --now", self.text())
        self.assertIn(f"not landed in {kl_ship.BATCH_MAX_WINDOWS} windows", self.text())
        self.assertEqual(self.queue()["entries"], [])

    # ------------------------------------------------------------ timing new modules

    def _read(self, wt, f):
        with open(os.path.join(wt, f), encoding="utf-8") as fh:
            return fh.read()

    def test_never_batched_modules_are_timed_on_the_changes_own_code_before_it_queues(self):
        """TIMING NEW MODULES (Jack 2026-12-15: "a")."""
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.repo.commit_on_live("tool.py", "Z = 9\n")        # main moved: the batch tests a merge
        self.set_times({"test_b": [30.0]})                     # a batch ran it: not timed again
        timed, seen = [], []

        def timer(wt, m):
            timed.append((m, os.path.basename(wt), self._read(wt, "imm_helper.py"),
                          self._read(wt, "tool.py")))
            self.clock.t += timedelta(seconds={"test_a": 4, "test_x": 9}[m])
            return 0
        self.clock.on_sleep = lambda: seen.append([dict(e) for e in self.queue()["entries"]])
        self.assertEqual(self.land(a, tests="test_a test_b test_x", time_modules=True,
                                   time_runner=timer), kl_ship.EXIT_OK, self.text())
        self.assertEqual([x[0] for x in timed], ["test_a", "test_x"])     # in order, one at a time
        for _, name, helper, tool in timed:
            self.assertTrue(name.startswith(kl_ship.TIME_WORKTREE_PREFIX), name)
            self.assertEqual(helper, "Y = 3\n")                           # the change's own code
            self.assertNotEqual(tool, "Z = 9\n")                          # not main's, not a merge
        self.assertEqual(seen[0][0]["secs"], {"test_a": 4.0, "test_x": 9.0})
        self.assertIn("  test_a: 4 s", self.text())
        self.assertIn("  test_x: 9 s", self.text())
        self.assertIn("its own 3 module(s) plan at ~2 min (~4 min on the guess)", self.text())
        # the batch planned on them: 60 + 1.25 x (4 + 30 + 9) = 114 s
        self.assertIn("window batch plan: 3 module(s), ~2 min planned", self.text())
        self.assertEqual([m for m, _ in self.ran], ["test_a", "test_b", "test_x"])  # the batch's own
        self.assertTrue(self.contains(a))
        wts = os.path.join(self.repo.live, ".claude", "worktrees")
        self.assertEqual([n for n in os.listdir(wts) if n.startswith(kl_ship.TIME_WORKTREE_PREFIX)], [])
        self.assertNotIn(kl_ship.TIME_WORKTREE_PREFIX, sh(self.repo.live, "worktree", "list"))

    def _many(self, n=30):
        mods = [f"test_n{i:02d}" for i in range(n)]
        a = self.repo.change({**{f"{m}.py": "" for m in mods}, "imm_helper.py": "Y = 3\n"})
        self.repo.commit_on_live("tool.py", "Z = 9\n")
        return a, " ".join(mods)

    def test_twelve_fifteen_a_long_list_of_small_new_modules_lands_in_its_hour(self):
        """12/15: 23 modules, 14 never batched, planned at 31 min on the 60 s guess (they ran in
        ~6.5 min one at a time): refused after 3 windows. Timed first, 30 such modules land in
        their own hour."""
        a, mods = self._many()
        self.test_minutes = 5 / 60.0                           # the batch's runs: 5 s each

        def timer(wt, m):
            self.clock.t += timedelta(seconds=5)
            return 0
        self.assertEqual(self.land(a, tests=mods, time_modules=True, time_runner=timer),
                         kl_ship.EXIT_OK, self.text())
        self.assertTrue(self.contains(a))
        self.assertEqual(self.clock.t.hour, 23)                 # its own hour
        self.assertIn("its own 30 module(s) plan at ~4 min (~38 min on the guess)", self.text())
        self.assertIn("window batch plan: 30 module(s), ~4 min planned", self.text())
        self.assertEqual(len(self.ran), 30)                     # each once, on the merge

    def test_twelve_fifteen_without_the_timing_no_window_takes_it(self):
        a, mods = self._many()
        self.assertEqual(self.land(a, tests=mods), kl_ship.EXIT_REFUSED, self.text())
        self.assertFalse(self.contains(a))
        self.assertEqual(self.ran, [])
        self.assertIn("more than any window has", self.text())
        self.assertIn(f"not landed in {kl_ship.BATCH_MAX_WINDOWS} windows", self.text())

    def test_a_module_failing_on_its_own_code_refuses_before_it_queues(self):
        """Alone on top of main the batch would land it untested: a failure seen while timing
        refuses the land, as a failure on the batch holds the change."""
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})

        def timer(wt, m):
            return {"test_a": 1, "test_x": 124}.get(m, 0)
        self.assertEqual(self.land(a, tests="test_a test_b test_x", time_modules=True,
                                   time_runner=timer), kl_ship.EXIT_REFUSED, self.text())
        self.assertIn("test_a (exit 1), test_x (exit 124, timed out) failed on "
                      f"{a[:7]}'s own code before it queued", self.text())
        self.assertIn("  test_a: 0 s, FAILED (exit 1)", self.text())
        self.assertFalse(self.contains(a))
        self.assertEqual(self.ran, [])                          # no batch ran
        self.assertEqual(self.queue()["entries"], [])           # it never queued
        self.assertFalse(kl_ship.wait_lock(self.ship, a).held_elsewhere())
        self.assertFalse(self.rows()[-1]["ok"])

    # ------------------------------------------------------------ the batch plan

    def test_a_heavy_queue_starts_the_batch_early_and_lands_in_its_hour(self):
        """12/12: 6 changes, ~11+ min of tests one by one, and a batch fixed at minute 45: out of
        time at 07:50 and 08:50 ET, nothing landed. Planned on the measured times it starts in
        time."""
        b = self.repo.change({"imm_lazy.py": "def g():\n    return 2\n"})
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.other_waiter(b, tests=("test_b",))
        self.set_times({"test_a": [540.0], "test_b": [360.0]})     # 15 min one by one
        self.clock.t = datetime(2026, 12, 6, 23, 10, tzinfo=timezone.utc)
        self.test_minutes = 7.5
        starts = []

        def runner(wt, m):
            starts.append(self.clock.t)
            return self.fake_tests(wt, m)
        self.assertEqual(self.land(a, tests="test_a test_b", test_runner=runner), kl_ship.EXIT_OK,
                         self.text())
        # 60 + 1.25 x 900 = 1,185 s: 20 min, so the batch starts at minute 30
        self.assertEqual(starts[0], datetime(2026, 12, 6, 23, 30, tzinfo=timezone.utc))
        self.assertEqual(self.clock.t.hour, 23)                       # landed in its own hour
        self.assertTrue(kl_ship.in_window(self.clock.t))
        self.assertTrue(self.contains(a) and self.contains(b))
        self.assertIn("built from ET minute 30", self.text())
        self.assertIn("window batch plan: 2 module(s), ~20 min planned, 25 min left", self.text())
        self.assertEqual(kl_ship.test_times(self.ship),
                         {"test_a": [540.0, 450.0], "test_b": [360.0, 450.0]})

    def test_what_doesnt_fit_waits_and_is_first_in_the_next_window(self):
        b = self.repo.change({"imm_lazy.py": "def g():\n    return 2\n"})
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.other_waiter(b, tests=("test_b",))
        self.set_times({"test_a": [900.0], "test_b": [900.0]})     # 30 min together: no window
        self.assertEqual(self.land(a, tests="test_a"), kl_ship.EXIT_OK, self.text())
        q = self.queue()
        self.assertTrue(q["outcomes"][b]["ok"])                    # the older one, this hour
        self.assertEqual(q["windows"]["2026-12-06T23"]["landed"], [b])
        self.assertIn(f"{a[:7]} waits for the next window", self.text())
        self.assertTrue(self.contains(a) and self.contains(b))     # the newer one, next hour
        self.assertEqual(self.clock.t.hour, 0)
        self.assertEqual(q["windows"]["2026-12-07T00"]["landed"], [self.repo.head()])
        self.assertEqual([m for m, _ in self.ran], ["test_a"])

    def test_a_late_joiner_that_doesnt_fit_waits_for_the_next_hour(self):
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.repo.commit_on_live("tool.py", "Z = 9\n")            # not alone on main: tested
        self.set_times({"test_a": [300.0]})                         # 60 + 375 s > 4 min left
        wid = "2026-12-06T23"
        self.clock.t = datetime(2026, 12, 6, 23, 51, tzinfo=timezone.utc)
        kl_ship.queue_update(self.ship, lambda q: q["windows"].__setitem__(
            wid, {"landed": ["0" * 40], "late": False, "at": "2026-12-06T23:50:00+00:00"}), self.clock.t)
        self.assertEqual(self.land(a), kl_ship.EXIT_OK, self.text())
        self.assertEqual(len(self.ran), 1)                          # never started past its time
        self.assertEqual(self.clock.t.hour, 0)
        self.assertTrue(self.contains(a))
        self.assertTrue(self.queue()["windows"][wid]["late"])

    def test_a_waiter_whose_kl_ship_has_gone_is_dropped(self):
        b = self.repo.change({"tool.py": "Z = 5\n", "imm_helper.py": "Y = 9\n"})
        a = self.repo.change({"incentive_mm.py": "X = 2\n"})
        self.other_waiter(b, alive=False)
        self.assertEqual(self.land(a), kl_ship.EXIT_OK, self.text())
        self.assertEqual(self.repo.head(), a)
        self.assertFalse(self.contains(b))
        self.assertIn(f"{b[:7]} dropped", self.text())
        self.assertNotIn(b, self.queue()["outcomes"])

    def test_an_entry_already_on_main_is_answered(self):
        b = self.repo.change({"tool.py": "Z = 5\n"})
        sh(self.repo.live, "merge", "--ff-only", "-q", b)
        a = self.repo.change({"incentive_mm.py": "X = 2\n"})
        self.other_waiter(b)
        self.assertEqual(self.land(a), kl_ship.EXIT_OK, self.text())
        self.assertTrue(self.queue()["outcomes"][b]["ok"])

    def test_a_late_joiner_runs_its_own_batch_if_the_window_has_time(self):
        a = self.repo.change({"incentive_mm.py": "X = 2\n"})
        wid = "2026-12-06T23"
        self.clock.t = datetime(2026, 12, 6, 23, 51, tzinfo=timezone.utc)
        kl_ship.queue_update(self.ship, lambda q: q["windows"].__setitem__(
            wid, {"landed": ["0" * 40], "late": False, "at": "2026-12-06T23:50:00+00:00"}), self.clock.t)
        self.assertEqual(self.land(a), kl_ship.EXIT_OK, self.text())
        self.assertEqual(self.repo.head(), a)
        self.assertEqual(self.clock.t, datetime(2026, 12, 6, 23, 51, tzinfo=timezone.utc))
        self.assertIn("landed before", self.text())
        self.assertEqual(len(self.queue()["windows"][wid]["landed"]), 2)

    # ------------------------------------------------------------ the rest waits for the batch

    def test_any_landing_waits_while_a_batch_holds_the_lock(self):
        sha = self.repo.change({"tool.py": "Z = 4\n"})
        lk = kl_ship.FileLock(os.path.join(self.ship, kl_ship.BATCH_LOCK))
        self.assertTrue(lk.acquire(0))
        self.held_locks.append(lk)
        naps = []

        def batch_done():
            naps.append(1)
            if len(naps) == 3:
                lk.release()
        self.clock.on_sleep = batch_done
        self.assertEqual(self.land(sha, tests=None), kl_ship.EXIT_OK, self.text())
        self.assertEqual(self.repo.head(), sha)
        self.assertEqual(len(naps), 3)
        self.assertIn("batch is being built", self.text())
        self.assertEqual(self.rows()[-1]["waited_s"], 30)       # 3 naps of 10 s, in the ship log

    def test_a_batch_that_never_lets_go_refuses_the_landing(self):
        sha = self.repo.change({"tool.py": "Z = 4\n"})
        lk = kl_ship.FileLock(os.path.join(self.ship, kl_ship.BATCH_LOCK))
        self.assertTrue(lk.acquire(0))
        self.held_locks.append(lk)
        self.assertEqual(self.land(sha, tests=None), kl_ship.EXIT_REFUSED, self.text())
        self.assertNotEqual(self.repo.head(), sha)
        self.assertGreaterEqual(self.clock.slept, kl_ship.BATCH_LOCK_WAIT_S)

    def test_without_tests_a_moved_main_refuses_with_the_tip(self):
        sha = self.repo.change({"imm_helper.py": "Y = 3\n"})
        moved = []

        def other_session():
            if not moved:
                moved.append(self.repo.commit_on_live("notes.md", "other\n"))
        self.clock.on_sleep = other_session
        self.assertEqual(self.land(sha, tests=None), kl_ship.EXIT_REFUSED)
        self.assertIn("--tests", self.text())
        self.assertEqual(self.queue()["entries"], [])

    # ------------------------------------------------------------ the guards

    def test_a_tool_change_with_tests_lands_at_once(self):
        sha = self.repo.change({"tool.py": "Z = 4\n"})
        self.assertEqual(self.land(sha), kl_ship.EXIT_OK)
        self.assertEqual(self.repo.head(), sha)
        self.assertEqual(self.clock.slept, 0)
        self.assertEqual(self.queue()["entries"], [])

    def test_now_skips_the_queue(self):
        sha = self.repo.change({"incentive_mm.py": "X = 2\n"})
        self.assertEqual(self.land(sha, now=True, reason="loss stop"), kl_ship.EXIT_OK)
        self.assertEqual(self.clock.slept, 0)
        self.assertEqual(self.ran, [])

    def test_a_module_not_in_the_change_is_refused(self):
        sha = self.repo.change({"incentive_mm.py": "X = 2\n"})
        self.assertEqual(self.land(sha, tests="test_nope"), kl_ship.EXIT_REFUSED)
        self.assertIn("test_nope.py is not in", self.text())
        self.assertEqual(self.land(sha, tests="../evil"), kl_ship.EXIT_REFUSED)
        self.assertIn("is not a module name", self.text())
        self.assertEqual(self.queue()["entries"], [])
        self.assertEqual(self.clock.slept, 0)

    def test_a_sha_already_waiting_is_refused(self):
        sha = self.repo.change({"incentive_mm.py": "X = 2\n"})
        lk = kl_ship.wait_lock(self.ship, sha)
        self.assertTrue(lk.acquire(0))
        self.held_locks.append(lk)
        self.assertEqual(self.land(sha), kl_ship.EXIT_REFUSED)
        self.assertIn("already waiting", self.text())

    def test_a_deletion_still_needs_the_flag(self):
        sha = self.repo.change({"incentive_mm.py": "X = 2\n"}, deletes=["imm_lazy.py"])
        self.assertEqual(self.land(sha), kl_ship.EXIT_REFUSED)
        self.assertIn("--allow-delete", self.text())
        self.assertEqual(self.land(sha, allow_delete=True), kl_ship.EXIT_OK, self.text())
        self.assertFalse(os.path.exists(os.path.join(self.repo.live, "imm_lazy.py")))

    def test_a_deletion_needs_the_flag_when_main_moved_too(self):
        sha = self.repo.change({"incentive_mm.py": "X = 2\n"}, deletes=["imm_lazy.py"])
        self.repo.commit_on_live("tool.py", "Z = 9\n")       # main moved: the queue path's own check
        self.assertEqual(self.land(sha), kl_ship.EXIT_REFUSED)
        self.assertIn("--allow-delete", self.text())
        self.assertEqual(self.queue()["entries"], [])
        self.assertEqual(self.ran, [])

    def test_other_guards_still_refuse_in_the_queue_path(self):
        sha = self.repo.change({"incentive_mm.py": "X = 2\n"})
        write(self.repo.live, "incentive_mm.py", "hand edit\n")
        self.assertEqual(self.land(sha), kl_ship.EXIT_REFUSED)
        self.assertIn("uncommitted changes", self.text())
        self.assertEqual(self.queue()["entries"], [])

    def test_a_failed_restart_reaches_every_waiter(self):
        self.runner_rc = 1
        b = self.repo.change({"tool.py": "Z = 5\n"})
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.other_waiter(b)
        self.assertEqual(self.land(a), kl_ship.EXIT_FAILED, self.text())
        self.assertTrue(self.contains(a) and self.contains(b))
        self.assertEqual(self.queue()["outcomes"][b]["rc"], kl_ship.EXIT_FAILED)

    def test_no_restart_from_any_waiter_holds_the_restart(self):
        b = self.repo.change({"tool.py": "Z = 5\n"})
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.other_waiter(b)
        self.assertEqual(self.land(a, restart=False), kl_ship.EXIT_OK, self.text())
        self.assertEqual(self.restarts, [])
        self.assertIn("--no-restart", self.text())

    def test_change_files_counts_only_the_change(self):
        self.repo.commit_on_live("incentive_mm.py", "import os\nimport imm_helper\nW = 1\n")
        sha = self.repo.change({"tool.py": "Z = 4\n"}, base="HEAD~1")
        c = kl_ship.change_files(self.repo.live, sha)
        self.assertEqual((c["modified"], c["restart"]), (["tool.py"], "none"))
        sha2 = self.repo.change({"imm_lazy.py": "def g():\n    return 2\n"}, base="HEAD~1")
        self.assertEqual(kl_ship.change_files(self.repo.live, sha2)["restart"], "python")

    def test_old_outcomes_and_windows_are_pruned(self):
        kl_ship.queue_update(self.ship, lambda q: (
            q["outcomes"].__setitem__("a" * 40, {"at": "2026-12-01T00:00:00+00:00"}),
            q["outcomes"].__setitem__("b" * 40, {"at": "2026-12-06T00:00:00+00:00"}),
            q["windows"].__setitem__("2026-12-01T00", {"at": "2026-12-01T00:00:00+00:00"})),
            now=datetime(2026, 12, 6, 12, tzinfo=timezone.utc))
        q = self.queue()
        self.assertEqual(list(q["outcomes"]), ["b" * 40])
        self.assertEqual(q["windows"], {})

    def test_the_queue_command(self):
        a = self.repo.change({"incentive_mm.py": "X = 2\n"})
        ship = os.path.join(self.repo.live, "run-logs", "ship")
        kl_ship.queue_update(ship, lambda q: q["entries"].append({"sha": a, "tests": ["test_a"]}))
        printed = []
        self.assertEqual(kl_ship.show_queue(ship, out=printed.append), kl_ship.EXIT_OK)
        self.assertIn("queued for the window's batch: 1", printed[0])
        self.assertIn("plan: 1 module(s), ~2 min", printed[1])
        self.assertIn("the batch starts at ET minute 45", printed[1])
        self.assertIn("its kl_ship has gone", printed[2])
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(kl_ship.main(["--repo", self.repo.live, "queue"]), kl_ship.EXIT_OK)
        self.assertIn("queued for the window's batch: 1", buf.getvalue())

    def test_check_points_a_bot_change_at_the_batch(self):
        sha = self.repo.change({"incentive_mm.py": "X = 2\n"})
        self.assertEqual(kl_ship.check(self.repo.live, sha, out=self.out), kl_ship.EXIT_OK)
        self.assertIn('--tests "MODULES"', self.text())


class BatchLoadCheckTests(BatchBase):
    """THE LOAD CHECK in the window's batch (Jack 2026-12-23)."""
    REAL = staticmethod(kl_ship.run_load_check)

    def counted(self, wt, files):
        self.loads_ok(wt, files)
        return kl_ship.run_load_check(wt, files)

    def test_a_change_that_does_not_load_never_queues(self):
        a = self.repo.change({"incentive_mm.py": "X = NOT_DEFINED\n"})
        self.assertEqual(self.land(a, load_check=self.REAL), kl_ship.EXIT_REFUSED)
        self.assertIn("NameError", self.rows()[-1]["refused"][0])
        self.assertEqual(self.queue()["entries"], [])
        self.assertEqual(self.clock.slept, 0)

    def test_the_merged_code_is_checked_once(self):
        b = self.repo.change({"imm_lazy.py": "def g():\n    return 2\n"})
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        self.other_waiter(b)
        self.assertEqual(self.land(a), kl_ship.EXIT_OK, self.text())
        self.assertEqual(self.checked, [(a, ["imm_helper.py"]),
                                        (self.repo.head(), ["imm_helper.py", "imm_lazy.py"])])

    def test_alone_on_main_it_is_not_checked_again(self):
        a = self.repo.change({"incentive_mm.py": "X = 2\n"})
        self.assertEqual(self.land(a), kl_ship.EXIT_OK, self.text())
        self.assertEqual(self.checked, [(a, ["incentive_mm.py"])])

    def test_alone_on_main_but_queued_by_an_older_kl_ship_it_is_checked(self):
        a = self.repo.change({"imm_helper.py": "Y = 3\n"})
        res = kl_ship.build_batch(self.repo.live, [{"sha": a, "tests": ["test_a"]}],
                                  clock=self.clock.now, deadline=self.clock.t + timedelta(hours=1),
                                  test_runner=self.fake_tests, out=self.out, load_check=self.loads_ok)
        self.assertEqual(res["sha"], a)
        self.assertEqual(self.checked, [(a, ["imm_helper.py"])])

    def test_two_changes_that_load_alone_but_not_together(self):
        # b takes Y away, a starts to use it: git merges them cleanly
        b = self.repo.change({"imm_helper.py": "W = 2\n"})
        a = self.repo.change({"incentive_mm.py": "import imm_helper\nX = imm_helper.Y\n"})
        c = self.repo.change({"imm_lazy.py": "def g():\n    return 3\n"})
        self.other_waiter(b)
        self.other_waiter(c)
        self.assertEqual(self.land(a, load_check=self.counted), kl_ship.EXIT_REFUSED, self.text())
        self.assertTrue(self.contains(b) and self.contains(c))
        self.assertFalse(self.contains(a))
        why = self.queue()["outcomes"][a]["why"]
        self.assertIn("does not load with it merged", why)
        self.assertIn("AttributeError", why)
        self.assertIn("incentive_mm.py line 2", why)
        self.assertTrue(self.queue()["outcomes"][b]["ok"] and self.queue()["outcomes"][c]["ok"])
        self.assertEqual([m for m, _ in self.ran], ["test_b"])     # no test ran on the broken merge
        # a's own, the whole, then one after each merge: b, c, a
        self.assertEqual(len(self.checked), 5)
        self.assertNotIn("kl-ship", sh(self.repo.live, "worktree", "list"))

    def test_the_one_in_the_middle_is_held_and_the_rest_land(self):
        b = self.repo.change({"imm_helper.py": "W = 2\n"})
        a = self.repo.change({"incentive_mm.py": "import imm_helper\nX = imm_helper.Y\n"})
        c = self.repo.change({"imm_lazy.py": "def g():\n    return 3\n"})
        entries = [{"sha": x, "tests": ["test_b"]} for x in (b, a, c)]
        res = kl_ship.build_batch(self.repo.live, entries, clock=self.clock.now,
                                  deadline=self.clock.t + timedelta(hours=1),
                                  test_runner=self.fake_tests, out=self.out, load_check=self.REAL)
        self.assertEqual(list(res["held"]), [a])
        self.assertEqual([e["sha"] for e in res["included"]], [b, c])
        self.assertTrue(kl_ship.is_ancestor(self.repo.live, b, res["sha"]))
        self.assertTrue(kl_ship.is_ancestor(self.repo.live, c, res["sha"]))
        self.assertFalse(kl_ship.is_ancestor(self.repo.live, a, res["sha"]))


if __name__ == "__main__":
    unittest.main()
