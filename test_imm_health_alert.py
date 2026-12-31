#!/usr/bin/env python3
"""Tests for imm_health_alert.probe() read-retry behaviour.

WHY THIS FILE EXISTS. On 2026-08-05 23:38:48Z the liveness watcher emailed
"IMM DOWN - heartbeat unreadable (PermissionError)" while the bot was fully
healthy: 331 cycles, errors_today 0, heartbeat 0.3m old. The probe's read had
landed inside the bot's own os.replace() of status_incentive_mm.json (the
file's updated_at was that same second). A monitor that cries wolf is worse
than no monitor, so a transient read failure must not read as death -- while a
genuinely unreadable file still must.
"""

import builtins
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import imm_health_alert as ha  # noqa: E402


def _status(age_min: float = 0.1) -> str:
    ts = datetime.now(timezone.utc) - timedelta(minutes=age_min)
    return json.dumps({"updated_at": ts.strftime("%Y-%m-%dT%H:%M:%SZ")})


class _ProbeFixture(unittest.TestCase):
    """A healthy status file, process and task; no tests of its own."""

    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(_status())
        p = mock.patch.object(ha, "STATUS_PATH", self.path)
        p.start()
        self.addCleanup(p.stop)
        # healthy process + task, so the heartbeat read is the only variable
        ps = mock.patch.object(ha, "_ps",
                               side_effect=lambda c: "10972" if "Win32_Process" in c
                               else "Running")
        ps.start()
        self.addCleanup(ps.stop)
        # keep the suite fast; the real default is 1.0s
        r = mock.patch.object(ha, "READ_RETRY_SECS", 0.0)
        r.start()
        self.addCleanup(r.stop)
        self.addCleanup(lambda: os.path.exists(self.path) and os.remove(self.path))
        # the planned-restart files live next to the LIVE status: point them
        # at paths that do not exist, or a real restart on the trading box
        # would excuse the DOWN cases below
        d = tempfile.mkdtemp(prefix="imm_health_")
        self.log_dir = d                  # THE PROCESS READ IS CONFIRMED: the bot logs, none yet
        for name, val in (("STATUS_DIR", d), ("PID_RETRY_SECS", 0.0)):
            pv = mock.patch.object(ha, name, val)
            pv.start()
            self.addCleanup(pv.stop)
        for name, fn in (("RESTART_REQUEST_PATH", "restart_handoff_request.json"),
                         ("RESTART_HANDOFF_PATH", "restart_handoff.json"),
                         ("RESTART_HOLD_PATH", "restart_in_progress.json")):
            pr = mock.patch.object(ha, name, os.path.join(d, fn))
            pr.start()
            self.addCleanup(pr.stop)


class ProbeReadRetry(_ProbeFixture):
    def _open_failing(self, n_failures, exc=PermissionError):
        """Real open(), but the first n_failures calls on STATUS_PATH raise --
        exactly what an os.replace() collision looks like to a reader."""
        real = builtins.open
        calls = {"n": 0}

        def fake(path, *a, **kw):
            if str(path) == self.path:
                calls["n"] += 1
                if calls["n"] <= n_failures:
                    raise exc(13, "being replaced")
            return real(path, *a, **kw)
        return mock.patch.object(builtins, "open", fake), calls

    def test_healthy_read_is_alive(self):
        ok, headline, _ = ha.probe()
        self.assertTrue(ok)
        self.assertEqual(headline, "alive")

    def test_single_collision_does_not_alert(self):
        """The 23:38:48Z false alarm: one PermissionError, bot perfectly fine."""
        patch, calls = self._open_failing(1)
        with patch:
            ok, headline, _ = ha.probe()
        self.assertTrue(ok, f"one transient read failure reported DOWN: {headline}")
        self.assertEqual(headline, "alive")
        self.assertEqual(calls["n"], 2, "should have retried exactly once")

    def test_collisions_up_to_the_retry_budget_do_not_alert(self):
        patch, _ = self._open_failing(ha.READ_TRIES - 1)
        with patch:
            ok, headline, _ = ha.probe()
        self.assertTrue(ok, f"reported DOWN inside the retry budget: {headline}")

    def test_persistent_failure_still_alerts(self):
        """A retry must not blind the watcher to a genuinely unreadable file."""
        patch, calls = self._open_failing(ha.READ_TRIES)
        with patch:
            ok, headline, detail = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "heartbeat unreadable")
        self.assertIn(f"{ha.READ_TRIES} attempts", detail)
        self.assertEqual(calls["n"], ha.READ_TRIES)

    def test_missing_file_still_alerts(self):
        os.remove(self.path)
        ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "heartbeat unreadable")

    def test_corrupt_json_still_alerts(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{not json")
        ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "heartbeat unreadable")

    def test_retry_does_not_mask_a_stale_heartbeat(self):
        """Readable but old is a DIFFERENT failure and must survive the retry."""
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(_status(age_min=ha.STALE_MIN + 5))
        ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertIn("HEARTBEAT STALE", headline)

    def test_retry_does_not_mask_a_dead_process(self):
        """Fresh heartbeat but no pid = the 2026-08-05 18:49Z crash shape."""
        with mock.patch.object(ha, "_ps",
                               side_effect=lambda c: "" if "Win32_Process" in c
                               else "Ready"):
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "PROCESS GONE")


class ProbeProcessReadConfirmed(_ProbeFixture):
    """THE PROCESS READ IS CONFIRMED (Jack 2026-12-12: "fix the false DOWN alert
    too"): 12/12 04:37:11Z "DOWN -- PROCESS GONE -- pid=NONE task=Running
    heartbeat=3.4m" while the bot logged every minute and placed orders at
    04:37:00Z. One empty process read is read again, then checked against the
    bot's own log, before it pages."""

    def setUp(self):
        super().setUp()
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(_status(age_min=3.4))       # past the restart grace: no excuse there

    def _log(self, *lines, name="incentive-mm-2026-12-11.log"):
        path = os.path.join(self.log_dir, name)
        with open(path, "a", encoding="utf-8", newline="\r\n") as f:
            for age_s, text in lines:
                ts = datetime.now(timezone.utc) - timedelta(seconds=age_s)
                f.write(ts.strftime("%Y-%m-%d %H:%M:%SZ ") + text + "\n")
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        return path

    def _ps_pids(self, *pids):
        seq = list(pids)
        calls = {"n": 0}

        def ps(c):
            if "Win32_Process" not in c:
                return "Running"
            calls["n"] += 1
            return seq.pop(0) if seq else ""
        return mock.patch.object(ha, "_ps", side_effect=ps), calls

    def test_the_04_37_shape_reads_alive_on_the_bots_own_log(self):
        self._log((300, "[IMM] cycle"), (14, "[IMM] placed KXRPRESPRIMARY-28AL-TMAS BID"),
                  (5, "launcher: still running"))
        patch, calls = self._ps_pids("", "")
        with patch:
            ok, headline, detail = ha.probe()
        self.assertTrue(ok, detail)
        self.assertEqual(headline, "alive")
        self.assertRegex(detail, r"process list read empty 2x; the bot logged 1[45]s ago")
        self.assertEqual(calls["n"], 2)

    def test_one_empty_process_read_is_read_again(self):
        patch, calls = self._ps_pids("", "10972")
        with patch:
            ok, headline, detail = ha.probe()
        self.assertTrue(ok)
        self.assertEqual(headline, "alive")
        self.assertIn("pid=10972", detail)
        self.assertEqual(calls["n"], 2)

    def test_a_bot_that_stopped_logging_still_pages(self):
        self._log((ha.LOG_ALIVE_SECS + 60, "[IMM] last words"))
        patch, _ = self._ps_pids("", "")
        with patch:
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "PROCESS GONE")

    def test_the_launchers_own_lines_are_not_the_bot(self):
        self._log((ha.LOG_ALIVE_SECS + 60, "[IMM] last words"), (3, "launcher: bot exited 1"))
        patch, _ = self._ps_pids("", "")
        with patch:
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "PROCESS GONE")

    def test_no_bot_log_still_pages(self):
        patch, _ = self._ps_pids("", "")
        with patch:
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "PROCESS GONE")

    def test_the_newest_log_is_the_one_read(self):
        old = self._log((5, "[IMM] old run"), name="incentive-mm-2026-12-10.log")
        os.utime(old, (time.time() - 3600, time.time() - 3600))
        self._log((ha.LOG_ALIVE_SECS + 60, "[IMM] new run, gone quiet"))
        patch, _ = self._ps_pids("", "")
        with patch:
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "PROCESS GONE")

    def test_the_kill_switches_page_as_before(self):
        self._log((5, "[IMM] fine"))
        patch, calls = self._ps_pids("", "10972")
        with patch, mock.patch.object(ha, "LOG_ALIVE_SECS", 0.0), \
                mock.patch.object(ha, "PID_TRIES", 1):
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "PROCESS GONE")
        self.assertEqual(calls["n"], 1)


class ProbeUnreadTaskState(_ProbeFixture):
    """AN UNREAD TASK STATE IS CONFIRMED TOO (review R-261214-02; Jack
    2026-12-15: "fix"): 12/14 21:58 ET "DOWN -- task -- pid=165928 task=?
    heartbeat=7.1m (launcher exited)" three minutes into a deploy restart, with
    python up and 0 dark minutes. An empty task-state read with a live pid is
    checked against the bot's own log before it pages."""

    _log = ProbeProcessReadConfirmed._log

    def setUp(self):
        super().setUp()
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(_status(age_min=7.1))       # past the grace AND STALE_MIN, as on 12/14

    def _ps_as(self, pid, state):
        return mock.patch.object(ha, "_ps", side_effect=lambda c: pid
                                 if "Win32_Process" in c else state)

    def test_the_12_14_shape_reads_alive_on_the_bots_own_log(self):
        self._log((240, "[IMM] old run"), (20, "[IMM] cycle 1 selecting"))
        with self._ps_as("165928", ""):
            ok, headline, detail = ha.probe()
        self.assertTrue(ok, detail)
        self.assertEqual(headline, "alive")
        self.assertRegex(detail, r"task state unread; the bot logged (19|20|21)s ago")
        self.assertIn("pid=165928", detail)

    def test_a_silent_bot_with_an_unread_state_still_pages(self):
        self._log((ha.LOG_ALIVE_SECS + 60, "[IMM] last words"))
        with self._ps_as("165928", ""):
            ok, headline, detail = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "TASK STATE UNREAD")
        self.assertIn("the bot last logged", detail)
        self.assertNotIn("launcher exited", detail)

    def test_no_bot_log_with_an_unread_state_still_pages(self):
        with self._ps_as("165928", ""):
            ok, headline, detail = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "TASK STATE UNREAD")
        self.assertIn("no bot log line found", detail)

    def test_the_launchers_own_lines_are_not_the_bot(self):
        self._log((ha.LOG_ALIVE_SECS + 60, "[IMM] last words"), (3, "launcher: bot exited 1"))
        with self._ps_as("165928", ""):
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "TASK STATE UNREAD")

    def test_a_state_that_reads_disabled_or_queued_is_judged_as_before(self):
        self._log((5, "[IMM] still logging"))
        for state in ("Disabled", "Queued"):
            with self._ps_as("165928", state):
                ok, headline, detail = ha.probe()
            self.assertFalse(ok, state)
            self.assertEqual(headline, f"task {state}")
            self.assertIn("launcher exited", detail)

    def test_the_kill_switch_restores_the_old_reading(self):
        self._log((5, "[IMM] fine"))
        with self._ps_as("165928", ""), mock.patch.object(ha, "LOG_ALIVE_SECS", 0.0):
            ok, headline, detail = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "task ")
        self.assertIn("launcher exited", detail)


class ProbeReadyTaskLiveBot(_ProbeFixture):
    """A TASK THAT READS READY OVER A BOT STILL WRITING ITS LOG IS NOT DOWN
    (review R-261217-11; Jack 2026-12-19: "Do 1,2"): 288 "DOWN -- task Ready --
    pid=195392 task=Ready heartbeat=0.6m (launcher exited)" lines on 12/18
    while the bot ran 997 cycles with 0 dark minutes. The launcher was up; the
    task had stopped tracking it."""

    _log = ProbeProcessReadConfirmed._log
    _ps_as = ProbeUnreadTaskState._ps_as

    def setUp(self):
        super().setUp()
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(_status(age_min=0.6))                   # as on 12/18

    def test_the_12_18_shape_reads_unknown_not_down(self):
        self._log((240, "[IMM] earlier"), (20, "[IMM] cycle 512 done"))
        with self._ps_as("195392", "Ready"):
            ok, headline, detail = ha.probe()
        self.assertTrue(ok, detail)
        self.assertEqual(headline, "UNKNOWN")
        self.assertRegex(detail, r"task reads Ready, yet the bot logged (19|20|21)s ago")
        self.assertIn("pid=195392 task=Ready heartbeat=0.6m", detail)
        self.assertNotIn("launcher exited", detail)

    def test_a_ready_task_over_a_silent_bot_still_pages(self):
        self._log((ha.LOG_ALIVE_SECS + 60, "[IMM] last words"))
        with self._ps_as("195392", "Ready"):
            ok, headline, detail = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "task Ready")
        self.assertIn("launcher exited", detail)

    def test_right_at_the_line(self):
        self._log((ha.LOG_ALIVE_SECS - 10, "[IMM] slow cycle"))
        with self._ps_as("195392", "Ready"):
            self.assertTrue(ha.probe()[0])
        self._log((ha.LOG_ALIVE_SECS + 10, "[IMM] slow cycle"))
        with self._ps_as("195392", "Ready"):
            self.assertFalse(ha.probe()[0])

    def test_a_ready_task_with_no_bot_log_still_pages(self):
        with self._ps_as("195392", "Ready"):
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "task Ready")

    def test_the_launchers_own_lines_are_not_the_bot(self):
        self._log((ha.LOG_ALIVE_SECS + 60, "[IMM] last words"), (3, "launcher: bot exited 1"))
        with self._ps_as("195392", "Ready"):
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "task Ready")

    def test_a_ready_task_with_no_python_is_process_gone(self):
        # the real outage: the launcher AND the bot are gone
        self._log((ha.LOG_ALIVE_SECS + 60, "[IMM] last words"))
        with self._ps_as("", "Ready"):
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "PROCESS GONE")

    def test_the_kill_switch_restores_the_old_reading(self):
        self._log((5, "[IMM] fine"))
        with self._ps_as("195392", "Ready"), mock.patch.object(ha, "LOG_ALIVE_SECS", 0.0):
            ok, headline, detail = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "task Ready")
        self.assertIn("launcher exited", detail)


class ProbeRestartWindow(_ProbeFixture):
    """2026-10-01: restart_imm.ps1 -Task now stops the launcher (task Ready)
    and waits up to a cycle for the bot to hand its book over; the relaunch
    then needs ~1-2 min. A fresh request or handoff file explains that window
    -- a planned restart must not page DOWN then UP -- but only for a bounded
    time, and never a stale heartbeat on a live process."""

    def _touch(self, attr, age_secs):
        path = getattr(ha, attr)
        with open(path, "w", encoding="utf-8") as f:
            f.write("{}")
        t = time.time() - age_secs
        os.utime(path, (t, t))
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))

    def _ps_as(self, pid, state):
        return mock.patch.object(ha, "_ps", side_effect=lambda c: pid
                                 if "Win32_Process" in c else state)

    def test_handoff_wait_reads_as_restarting(self):
        self._touch("RESTART_REQUEST_PATH", 30)
        with self._ps_as("10972", "Ready"):
            ok, headline, detail = ha.probe()
        self.assertTrue(ok)
        self.assertEqual(headline, "restarting")
        self.assertIn("planned restart", detail)

    def test_relaunch_gap_reads_as_restarting(self):
        self._touch("RESTART_HANDOFF_PATH", 60)
        with self._ps_as("", "Running"):
            ok, headline, _ = ha.probe()
        self.assertTrue(ok)
        self.assertEqual(headline, "restarting")

    def test_a_restart_that_never_finished_alerts(self):
        self._touch("RESTART_REQUEST_PATH", ha.RESTARTING_MAX_SECS + 60)
        self._touch("RESTART_HANDOFF_PATH", ha.RESTART_HANDOFF_MAX_AGE_SECS + 60)
        with self._ps_as("", "Ready"):
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "PROCESS GONE")

    def test_a_stale_heartbeat_is_never_excused(self):
        self._touch("RESTART_REQUEST_PATH", 30)
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(_status(age_min=ha.STALE_MIN + 5))
        ok, headline, _ = ha.probe()          # pid alive, task Running
        self.assertFalse(ok)
        self.assertIn("HEARTBEAT STALE", headline)

    # THE RESTART HOLDS THE TASK (Jack 2026-12-06: "Yes, fix it"). 12/06
    # 23:20:59Z "DOWN - task Ready - pid=158128 task=Ready heartbeat=0.3m
    # (launcher exited)": restart_imm.ps1 -Task had killed the launcher chain
    # 21 s before and wrote its request 7 s after (the same at 11/27 19:55:08Z
    # and 11/30 14:46:00Z). Its hold, written before the kill, covers the gap.

    def test_the_chain_kill_gap_reads_as_restarting(self):
        self._touch("RESTART_HOLD_PATH", 21)
        with self._ps_as("158128", "Ready"):
            ok, headline, detail = ha.probe()
        self.assertTrue(ok)
        self.assertEqual(headline, "restarting")
        self.assertIn("planned restart", detail)

    def test_a_hold_past_the_restart_bound_alerts(self):
        self._touch("RESTART_HOLD_PATH", ha.RESTARTING_MAX_SECS + 60)
        with self._ps_as("158128", "Ready"):
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "task Ready")

    def test_the_hold_is_the_file_the_restart_script_and_the_watchdog_use(self):
        here = os.path.dirname(os.path.abspath(__file__))
        self.assertEqual(os.path.basename(ha.RESTART_HOLD_PATH), ha.RESTART_HOLD_FILE)
        for script in ("restart_imm.ps1", "watchdog_imm_guard.ps1"):
            with open(os.path.join(here, script), encoding="utf-8-sig") as f:
                self.assertIn(f"'{ha.RESTART_HOLD_FILE}'", f.read(), script)


class ProbeDeployRestart(_ProbeFixture):
    """2026-11-25 (review R-261124-04): a synced deploy restarts the bot with
    no request or handoff file -- the launcher stays Running and python comes
    back within ~1-2 min -- and a busy box can return nothing from both
    PowerShell reads. Neither is an outage while the heartbeat is fresh."""

    def _ps_as(self, pid, state):
        return mock.patch.object(ha, "_ps", side_effect=lambda c: pid
                                 if "Win32_Process" in c else state)

    def _age(self, minutes):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(_status(age_min=minutes))

    def test_self_restart_gap_reads_as_restarting(self):
        self._age(0.3)                        # 11/24 08:16 "PROCESS GONE ... heartbeat=0.3m"
        with self._ps_as("", "Running"):
            ok, headline, detail = ha.probe()
        self.assertTrue(ok)
        self.assertEqual(headline, "restarting")
        self.assertIn("deploy restart", detail)

    def test_both_reads_empty_with_a_fresh_heartbeat_does_not_alert(self):
        self._age(0.6)                        # "pid=NONE task=? heartbeat=0.6m"
        with self._ps_as("", ""):
            ok, headline, _ = ha.probe()
        self.assertTrue(ok)
        self.assertEqual(headline, "restarting")

    def test_live_process_with_an_unread_task_state_is_alive(self):
        self._age(0.6)                        # 11/24 16:31 "task  ... pid=134200 task=?"
        with self._ps_as("134200", ""):
            ok, headline, _ = ha.probe()
        self.assertTrue(ok)
        self.assertEqual(headline, "alive")

    def test_a_gap_past_the_grace_still_alerts(self):
        self._age(ha.RESTART_GRACE_MIN + 1.0)  # under STALE_MIN, over the grace
        with self._ps_as("", "Running"):
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "PROCESS GONE")

    def test_launcher_down_and_no_python_still_alerts_at_once(self):
        self._age(0.2)                        # the 2026-08-05 crash shape
        with self._ps_as("", "Ready"):
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "PROCESS GONE")

    def test_grace_off_restores_the_old_reading(self):
        self._age(0.3)
        with self._ps_as("", "Running"), mock.patch.object(ha, "RESTART_GRACE_MIN", 0.0):
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertEqual(headline, "PROCESS GONE")


class ProbeStartGrace(_ProbeFixture):
    """Jack 2026-12-07 ("Yes, build them"): the mirror's first live start
    emailed "IMM DOWN: heartbeat unreadable" at 09:59:35 ET -- task Running,
    python up -- because the bot writes its status file after each cycle and
    its first cycle ended at 10:01:39, 3.4 minutes after the task started.
    Within START_GRACE_MIN of the task's start, no status file (or a previous
    run's) reads as "starting"; the task's start, so a crash loop under one
    launcher still alerts."""

    def _ps_as(self, pid, state, started_ago_secs):
        def ps(c):
            if "Win32_Process" in c:
                return pid
            if "Get-ScheduledTaskInfo" in c:
                return "" if started_ago_secs is None else str(int(time.time() - started_ago_secs))
            return state
        return mock.patch.object(ha, "_ps", side_effect=ps)

    def _age(self, minutes):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(_status(age_min=minutes))

    def test_the_12_07_first_start_reads_as_starting(self):
        os.remove(self.path)                  # no status file yet
        with self._ps_as("165276", "Running", 80):
            ok, headline, detail = ha.probe()
        self.assertTrue(ok)
        self.assertEqual(headline, "starting")
        self.assertIn("task started 1.3m ago", detail)

    def test_no_python_yet_reads_as_starting(self):
        os.remove(self.path)
        with self._ps_as("", "Running", 20):
            ok, headline, _ = ha.probe()
        self.assertEqual((ok, headline), (True, "starting"))

    def test_a_previous_runs_status_reads_as_starting(self):
        self._age(600)                        # B stopped hours ago, started again
        for pid in ("165276", ""):
            with self._ps_as(pid, "Running", 120):
                ok, headline, _ = ha.probe()
            self.assertEqual((ok, headline), (True, "starting"), pid)

    def test_no_status_past_the_grace_alerts(self):
        os.remove(self.path)
        with self._ps_as("165276", "Running", ha.START_GRACE_MIN * 60 + 30):
            ok, headline, _ = ha.probe()
        self.assertEqual((ok, headline), (False, "heartbeat unreadable"))

    def test_a_crash_loop_alerts_once_the_tasks_grace_is_over(self):
        """The launcher relaunches python (a new pid each time) but the task's
        start stays: past the grace, a previous run's status is stale."""
        self._age(ha.START_GRACE_MIN + 3)
        with self._ps_as("170001", "Running", ha.START_GRACE_MIN * 60 + 60):
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertIn("HEARTBEAT STALE", headline)

    def test_this_runs_stale_heartbeat_still_alerts(self):
        """A status written after the start is this run's: judged as before."""
        self._age(ha.STALE_MIN + 1)           # written after a start 9 minutes ago
        with self._ps_as("165276", "Running", (ha.STALE_MIN + 2) * 60):
            ok, headline, _ = ha.probe()
        self.assertFalse(ok)
        self.assertIn("HEARTBEAT STALE", headline)

    def test_a_task_not_running_is_not_excused(self):
        os.remove(self.path)
        with self._ps_as("", "Ready", 30):
            ok, headline, _ = ha.probe()
        self.assertEqual((ok, headline), (False, "heartbeat unreadable"))

    def test_an_unreadable_file_is_not_excused(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{not json")
        with self._ps_as("165276", "Running", 30):
            ok, headline, _ = ha.probe()
        self.assertEqual((ok, headline), (False, "heartbeat unreadable"))

    def test_an_unread_task_start_is_no_grace(self):
        os.remove(self.path)
        with self._ps_as("165276", "Running", None):
            ok, headline, _ = ha.probe()
        self.assertEqual((ok, headline), (False, "heartbeat unreadable"))

    def test_grace_off_restores_the_old_reading(self):
        os.remove(self.path)
        with self._ps_as("165276", "Running", 30), \
                mock.patch.object(ha, "START_GRACE_MIN", 0.0):
            ok, headline, _ = ha.probe()
        self.assertEqual((ok, headline), (False, "heartbeat unreadable"))

    def test_a_healthy_probe_reads_no_task_start(self):
        """The usual path costs no third PowerShell call."""
        calls = []
        with mock.patch.object(ha, "_ps", side_effect=lambda c: calls.append(c) or (
                "10972" if "Win32_Process" in c else "Running")):
            ok, headline, _ = ha.probe()
        self.assertEqual((ok, headline), (True, "alive"))
        self.assertFalse(any("Get-ScheduledTaskInfo" in c for c in calls))

    def test_the_task_start_query_runs_in_powershell(self):
        """The query as PowerShell runs it: a task that does not exist prints
        nothing and no error (the task's own start is read the same way)."""
        import subprocess
        q = ha.task_start_query("KL no such task -- test_imm_health_alert")
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", q],
                               capture_output=True, text=True, timeout=60)
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            self.skipTest(f"no Windows PowerShell here ({type(e).__name__})")
        self.assertEqual((r.stdout.strip(), r.stderr.strip()), ("", ""))

class TestHeartbeat(unittest.TestCase):
    """Jack 2026-10-12: an outside heartbeat (healthchecks.io), so a restart
    that leaves the box at the sign-in screen is noticed from outside. No test
    here may reach the network or read the real IMM_HEARTBEAT_URL."""

    URL = "https://hc-ping.example/test-uuid"

    def setUp(self):
        import io
        self.calls = []

        def fake_urlopen(req, timeout=None):
            self.calls.append((req.full_url, req.data, req.get_method(), timeout))
            if getattr(self, "net_down", False):
                raise OSError("network down")
            return io.BytesIO(b"OK")
        p1 = mock.patch.object(ha.urllib.request, "urlopen", fake_urlopen)
        p2 = mock.patch.object(ha, "_env_from_registry", lambda name: "")
        p3 = mock.patch.dict(os.environ, {ha.HEARTBEAT_ENV: self.URL})
        for p in (p1, p2, p3):
            p.start()
            self.addCleanup(p.stop)

    def test_no_url_no_ping(self):
        with mock.patch.dict(os.environ, {ha.HEARTBEAT_ENV: ""}):
            self.assertFalse(ha.heartbeat("x"))
        self.assertEqual(self.calls, [])

    def test_pings_the_url_with_the_status(self):
        self.assertTrue(ha.heartbeat("IMM OK -- alive"))
        self.assertEqual(self.calls, [(self.URL, b"IMM OK -- alive", "POST",
                                       ha.HEARTBEAT_TIMEOUT_SECS)])

    def test_a_failed_ping_is_logged_not_raised(self):
        self.net_down = True
        self.assertFalse(ha.heartbeat("x"))
        self.assertEqual(len(self.calls), 1)

    def _fake_alerter(self):
        sent = []

        class FakeAlerter:
            enabled = False

            def __init__(self, tag, live):
                pass

            def send_message(self, body, subject=None):
                sent.append(subject)
                return True
        return FakeAlerter, sent

    def test_main_pings_on_scheduled_runs_only(self):
        fa, sent = self._fake_alerter()
        with mock.patch.object(ha, "probe", lambda: (True, "alive", "pid 1")),                 mock.patch.object(ha, "Alerter", fa):
            ha.main([])                       # credentials-missing exit, after the ping
            self.assertEqual(len(self.calls), 1)
            self.assertIn(b"IMM OK", self.calls[0][1])
            ha.main(["--status"])
            ha.main(["--test"])
        self.assertEqual(len(self.calls), 1)  # neither manual mode pinged
        self.assertEqual(sent, ["IMM health: test"])

    def test_main_still_pings_when_the_probe_raises(self):
        fa, _ = self._fake_alerter()

        def boom():
            raise RuntimeError("probe bug")
        with mock.patch.object(ha, "probe", boom), mock.patch.object(ha, "Alerter", fa):
            with self.assertRaises(RuntimeError):
                ha.main([])
        self.assertEqual(len(self.calls), 1)
        self.assertIn(b"probe failed", self.calls[0][1])


class TestShardCash(unittest.TestCase):
    """Jack 2026-10-15: "email alert me if a shard ever runs out of cash".
    The MLB MVPs sat on an unfunded shard 3 for two days with every order
    refused, so both a low balance and refused orders must alert. No test may
    reach Kalshi: every read goes through the fake `get` below."""

    REFUSED = ('{"error":{"code":"insufficient_shard_balance","message":"insufficient '
               'shard balance","details":"Exchange user not found."}}')
    CROSS = '{"error":{"code":"invalid_order","details":"post only cross"}}'

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm_shard_cash_")
        self.cash = {0: 28000.0, 1: 0.0, 2: 235.0, 3: 0.0}
        self.events = {"KXMLBWSMVP-26": 3, "KXMLBALCSMVP-26": 3, "KXGOOD-99DEC31": 0}
        self.markets = {}                # market ticker -> shard (the fallback read)
        self.reads, self.sent, self.state = [], [], {}
        self.down = False
        self.t = datetime(2026, 10, 15, 3, 0, tzinfo=timezone.utc).timestamp()
        sent = self.sent

        class FakeAlerter:
            def send_message(self, body, subject=""):
                sent.append((subject, body))
                return True
        self.alerter = FakeAlerter()

    def get(self, path, params=None):
        self.reads.append(path)
        if self.down:
            raise RuntimeError("kalshi unreachable")
        if path == "/portfolio/balance":
            return {"balance_breakdown": [{"exchange_index": n, "balance": f"{v:.4f}"}
                                          for n, v in self.cash.items()]}
        if path.startswith("/events/"):
            return {"event": {"exchange_index": self.events[path.split("/")[2]]}}
        if path.startswith("/markets/"):
            return {"market": {"exchange_index": self.markets[path.split("/")[2]]}}
        raise AssertionError(f"unexpected read {path}")

    def run_check(self, hours=0.0):
        self.t += hours * 3600
        now = datetime.fromtimestamp(self.t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return ha.check_shard_cash(self.alerter, self.state, now, get=self.get,
                                   status_dir=self.dir, now_ts=self.t)

    def log_path(self, day="2026-10-15"):
        return os.path.join(self.dir, f"orders_{day}.jsonl")

    def write(self, rows, day="2026-10-15", tail=""):
        with open(self.log_path(day), "a", encoding="utf-8", newline="") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
            f.write(tail)

    def reject(self, ticker, series, body=None):
        return {"kind": "reject", "ticker": ticker, "series": series,
                "event_ticker": ticker.rsplit("-", 1)[0], "book_side": "bid",
                "error_body": body or self.REFUSED, "http_status": 404}

    def mvp(self, n, series="KXMLBWSMVP"):
        return [self.reject(f"{series}-26-P{i}", series) for i in range(n)]

    def test_first_run_starts_at_the_end_and_unfunded_shards_stay_quiet(self):
        self.write(self.mvp(5))                       # history, before the first run
        self.assertEqual(self.run_check(), [])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.state["shard_cash"]["log"],
                         ["orders_2026-10-15.jsonl", os.path.getsize(self.log_path())])
        self.assertEqual(self.state["shard_cash"]["funded"], [0, 2])   # shards 1, 3: $0

    def test_refusals_on_an_unfunded_shard_alert_then_throttle(self):
        self.run_check()
        self.write(self.mvp(4) + self.mvp(1, "KXMLBALCSMVP")
                   + [self.reject("KXGOOD-99DEC31-A", "KXGOOD", self.CROSS)]
                   + [{"kind": "place", "ticker": "KXGOOD-99DEC31-A"}] * 2)
        self.run_check(hours=5 / 60)
        self.assertEqual(len(self.sent), 1)
        subj, body = self.sent[0]
        self.assertEqual(subj, "Kalshi shard 3 out of cash: $0.00")
        self.assertIn("since the last check: 5 (KXMLBWSMVP 4, KXMLBALCSMVP 1)", body)
        self.assertIn("'amount': 5000000, 'source_exchange_shard': 0, "
                      "'destination_exchange_shard': 3", body)
        self.assertEqual(self.reads.count("/events/KXMLBWSMVP-26"), 1)   # cached
        self.write(self.mvp(5))
        self.run_check(hours=1)
        self.assertEqual(len(self.sent), 1)           # inside the 6h window
        self.write(self.mvp(5))
        self.run_check(hours=ha.SHARD_REALERT_HOURS)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.reads.count("/events/KXMLBWSMVP-26"), 1)

    def test_a_four_part_ticker_falls_back_to_the_market_read(self):
        """2026-10-26: the orders log's event_ticker for a four-part ticker
        is the bot's own grouping, not Kalshi's event, so the event read
        404'd and the email said "an unknown shard". The market's own record
        names the shard."""
        t = "KXMLBSERIESHR-26TBMILWS-TBBWILLIAMSON15-1"
        self.cash[3] = 348.96
        self.markets[t] = 3
        self.run_check()
        self.write([self.reject(t, "KXMLBSERIESHR",
                                '{"error":{"code":"insufficient_balance",'
                                '"message":"insufficient balance"}}')] * 12)
        self.run_check(hours=5 / 60)
        self.assertEqual(len(self.sent), 1)
        subj, _body = self.sent[0]
        self.assertIn("shard 3", subj)
        self.assertNotIn("unknown", subj)
        self.assertEqual(self.reads.count(f"/markets/{t}"), 1)          # cached

    def test_funding_the_shard_sends_the_all_clear(self):
        self.run_check()
        self.write(self.mvp(3))
        self.run_check(hours=5 / 60)
        self.cash[3] = 1000.0
        self.run_check(hours=5 / 60)
        self.assertEqual([s for s, _ in self.sent],
                         ["Kalshi shard 3 out of cash: $0.00",
                          "Kalshi shard 3 cash OK again: $1,000.00"])
        self.assertEqual(self.state["shard_cash"]["alerts"], {})
        self.assertIn(3, self.state["shard_cash"]["funded"])

    def test_low_cash_on_a_funded_shard_alerts_with_hysteresis(self):
        self.run_check()                              # shard 2 funded at $235
        self.cash[2] = 50.0
        self.run_check(hours=5 / 60)
        self.assertEqual(self.sent[-1][0], "Kalshi shard 2 low on cash: $50.00 (floor $100)")
        self.cash[2] = 110.0                          # over the floor, under 1.25x
        self.run_check(hours=2)
        self.assertEqual(len(self.sent), 1)
        self.cash[2] = 130.0
        self.run_check(hours=5 / 60)
        self.assertEqual(self.sent[-1][0], "Kalshi shard 2 cash OK again: $130.00")
        self.cash[2] = 0.0                            # once funded, empty = out
        self.run_check(hours=5 / 60)
        self.assertEqual(self.sent[-1][0], "Kalshi shard 2 out of cash: $0.00")

    def test_shard_zero_floor_is_5000_and_names_a_donor(self):
        """Jack 2026-12-31: "Yes", to $1,000 -> $5,000 on the main shard."""
        self.cash[3] = 1000.0
        self.cash[0] = 5000.0                         # at the floor is not under it
        self.run_check()
        self.assertEqual(self.sent, [])
        self.cash[0] = 4999.0
        self.run_check(hours=5 / 60)
        subj, body = self.sent[-1]
        self.assertEqual(subj, "Kalshi shard 0 low on cash: $4,999.00 (floor $5,000)")
        self.assertIn("deposit to the account", body)
        self.assertIn("'source_exchange_shard': 3, 'destination_exchange_shard': 0", body)
        self.assertIn("back over $6,250", body)
        self.cash[0] = 6200.0                         # over the floor, not yet clear of it
        self.run_check(hours=5 / 60)
        self.assertEqual(self.sent[-1][0], subj)
        self.cash[0] = 6250.0                         # >= 1.25 x $5,000
        self.run_check(hours=5 / 60)
        self.assertEqual(self.sent[-1][0], "Kalshi shard 0 cash OK again: $6,250.00")

    def test_the_mirror_keeps_its_own_floor_and_the_environment_wins(self):
        """The mirror's account was planned with about $5k on shard 0, so the
        main account's $5,000 would alert on it from its first day."""
        env = {k: v for k, v in os.environ.items() if k != "IMM_SHARD_CASH_FLOORS"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(ha.shard_floors(), {0: 5000.0})
            with mock.patch.object(ha, "INSTANCE", "b"):
                self.assertEqual(ha.shard_floors(), {0: 1000.0})
        with mock.patch.dict(os.environ, {"IMM_SHARD_CASH_FLOORS": "0:2000,3:200"}):
            self.assertEqual(ha.shard_floors(), {0: 2000.0, 3: 200.0})

    def test_a_retired_shard_stays_quiet_and_its_open_alert_closes_without_an_email(self):
        """Jack 2026-12-06 on shard 1 (combos, $0 since 11/14): "its retired."
        Its LOW alert had re-sent 4 times a day for three weeks. A retired
        shard sends no LOW alert, and the one still open closes without an
        all-clear: the cash did not come back."""
        self.cash[1] = 500.0
        with mock.patch.dict(os.environ, {"IMM_SHARD_CASH_RETIRED": ""}):
            self.run_check()                              # shard 1 funded at $500
            self.cash[1] = 0.0
            self.run_check(hours=5 / 60)
        self.assertEqual(self.sent[-1][0], "Kalshi shard 1 out of cash: $0.00")
        self.assertIn("1", self.state["shard_cash"]["alerts"])
        n = len(self.sent)
        self.assertEqual(ha.shard_retired(), {1})         # the default retires shard 1
        self.run_check(hours=ha.SHARD_REALERT_HOURS)      # a reminder would be due
        self.assertEqual(len(self.sent), n)               # no reminder, no all-clear
        self.assertEqual(self.state["shard_cash"]["alerts"], {})
        self.run_check(hours=ha.SHARD_REALERT_HOURS)
        self.assertEqual(len(self.sent), n)
        self.assertIn(1, self.state["shard_cash"]["funded"])

    def test_orders_refused_on_a_retired_shard_still_alert_then_close_quietly(self):
        self.events["KXCOMBO-26"] = 1
        self.run_check()
        self.write([self.reject(f"KXCOMBO-26-P{i}", "KXCOMBO") for i in range(3)])
        self.run_check(hours=5 / 60)
        subj, body = self.sent[-1]
        self.assertEqual(subj, "Kalshi shard 1 is retired, but 3 bot orders were refused "
                               "for cash on it")
        self.assertIn("which bot still places orders on it", body)
        self.run_check(hours=1)                           # quiet, inside the window
        self.assertIn("1", self.state["shard_cash"]["alerts"])
        self.run_check(hours=ha.SHARD_REALERT_HOURS)      # quiet for the window
        self.assertEqual(self.state["shard_cash"]["alerts"], {})
        self.assertEqual(len(self.sent), 1)               # closed without an email

    def test_shard_retired_parses_the_env_list(self):
        self.assertEqual(ha.shard_retired("1,3"), {1, 3})
        self.assertEqual(ha.shard_retired(""), set())
        self.assertEqual(ha.shard_retired(" 2 ,x"), {2})

    def test_post_only_crosses_and_too_few_refusals_stay_quiet(self):
        self.run_check()
        self.write(self.mvp(ha.SHARD_REFUSAL_MIN - 1)
                   + [self.reject("KXGOOD-99DEC31-A", "KXGOOD", self.CROSS)] * 10)
        self.run_check(hours=5 / 60)
        self.assertEqual(self.sent, [])

    def test_an_unreadable_balance_is_swallowed_and_loses_nothing(self):
        self.run_check()
        self.write(self.mvp(5))
        self.down = True
        self.assertEqual(self.run_check(hours=5 / 60), [])    # no raise, no email
        self.assertEqual(self.sent, [])
        self.down = False
        self.run_check(hours=5 / 60)                  # the refusals are still there
        self.assertEqual([s for s, _ in self.sent], ["Kalshi shard 3 out of cash: $0.00"])

    def test_the_day_roll_finishes_yesterdays_log(self):
        self.t = datetime(2026, 10, 14, 23, 58, tzinfo=timezone.utc).timestamp()
        self.write(self.mvp(2), day="2026-10-14")
        self.run_check()                              # starts at the end of 10/14
        self.write(self.mvp(2), day="2026-10-14")
        self.write(self.mvp(2))                       # 10/15
        self.run_check(hours=5 / 60)
        self.assertIn("since the last check: 4 (KXMLBWSMVP 4)", self.sent[-1][1])
        self.assertEqual(self.state["shard_cash"]["log"],
                         ["orders_2026-10-15.jsonl", os.path.getsize(self.log_path())])

    def test_a_half_written_line_waits_for_its_newline(self):
        self.run_check()
        partial = json.dumps(self.reject("KXMLBWSMVP-26-PX", "KXMLBWSMVP"))
        self.write(self.mvp(3), tail=partial)
        self.run_check(hours=5 / 60)
        self.assertIn("since the last check: 3 (", self.sent[-1][1])
        self.assertEqual(self.state["shard_cash"]["log"][1],
                         os.path.getsize(self.log_path()) - len(partial))

    def test_transfer_command_is_the_one_jack_ran(self):
        cmd = ha.transfer_command(0, 3, 1000)
        self.assertTrue(cmd.startswith('python -c "import sys, json; sys.path.insert(0, r\''))
        self.assertIn("import kalshi_subaccount as ks; print(ks.client().post(path="
                      "'/portfolio/intra_exchange_instance_transfer', body=json.dumps("
                      "{'source': 'event_contract', 'destination': 'event_contract', "
                      "'amount': 10000000, 'source_exchange_shard': 0, "
                      "'destination_exchange_shard': 3})))\"", cmd)

    def test_main_runs_it_on_scheduled_runs_only(self):
        calls = []
        d = tempfile.mkdtemp(prefix="imm_health_main_")

        class FakeAlerter:
            enabled = True

            def __init__(self, tag, live):
                pass

            def send_message(self, body, subject=None):
                return True
        with mock.patch.object(ha, "probe", lambda: (True, "alive", "pid 1")), \
                mock.patch.object(ha, "Alerter", FakeAlerter), \
                mock.patch.object(ha, "heartbeat", lambda body="": True), \
                mock.patch.object(ha, "check_credit_staleness", lambda *a: None), \
                mock.patch.object(ha, "STATE_PATH", os.path.join(d, "state.json")), \
                mock.patch.object(ha, "check_shard_cash",
                                  lambda alerter, state, now, **kw: calls.append(now)):
            ha.main([])
            ha.main(["--status"])
            ha.main(["--test"])
        self.assertEqual(len(calls), 1)

    def test_the_shards_flag_is_a_dry_run(self):
        import io
        from contextlib import redirect_stdout
        self.state = {"shard_cash": {"log": ["orders_2026-10-15.jsonl", 0], "funded": [0, 2]}}
        self.write(self.mvp(5))
        state_path = os.path.join(self.dir, "state.json")
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(self.state, f)

        def saved():
            with open(state_path, encoding="utf-8") as f:
                return f.read()
        before = saved()
        buf = io.StringIO()
        with mock.patch.object(ha, "_kalshi_get", self.get), \
                mock.patch.object(ha, "STATE_PATH", state_path), \
                mock.patch.object(ha, "STATUS_DIR", self.dir), \
                mock.patch.object(ha, "Alerter", side_effect=AssertionError("no alerter")), \
                redirect_stdout(buf):
            self.assertEqual(ha.main(["--shards"]), 0)
        out = buf.getvalue()
        self.assertIn("shard cash: 0 = $28,000.00 | 1 = $0.00 | 2 = $235.00 | 3 = $0.00", out)
        self.assertIn("WOULD SEND: Kalshi shard 3 out of cash: $0.00", out)
        self.assertEqual(saved(), before)             # saved nothing


class TestMirrorInstance(unittest.TestCase):
    """THE MIRROR (Jack 2026-12-05). Run with IMM_INSTANCE=b the alerter
    watches the second account's bot: only its python, its task, its own
    account's shard cash, "[mirror b]" before every subject, and no outside
    ping (A's run pings for the box). A's run is unchanged (the cases above)."""

    def test_the_pid_query_counts_only_its_own_bots_python(self):
        # the rule of restart_imm.ps1's Get-ImmInstanceOf, over the same
        # command lines, run in PowerShell as the probe runs it
        import subprocess
        import test_imm_chain_instance as tc
        if not tc.PS:
            self.skipTest("needs Windows PowerShell")
        rows = [r for r in tc.CHAIN + tc.OTHERS if "python" in r[2]]
        d = tempfile.mkdtemp(prefix="imm_health_pid_")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, True))
        for inst in ("a", "b"):
            q = ha.pid_query(inst)
            self.assertIn("Win32_Process", q)         # the fixtures above key on it
            clause = q[q.index("Where-Object {") + len("Where-Object {"):q.index("} | Select-Object")]
            path = os.path.join(d, f"q_{inst}.ps1")
            with open(path, "w", encoding="utf-8-sig") as f:
                f.write("$rows = " + tc.procs_ps(rows) + "\n"
                        "$rows | Where-Object {" + clause + "} | ForEach-Object { Write-Output $_.ProcessId }\n")
            p = subprocess.run([tc.PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                "-File", path], capture_output=True, text=True, timeout=120)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(sorted(int(x) for x in p.stdout.split()),
                             sorted(r[0] for r in rows if r[4] == inst), inst)

    def test_the_pid_query_finds_a_bot_wmi_reads_empty(self):
        """THE COMMAND LINE WMI CAN'T READ (2026-12-17): a python whose access list is the live
        S4U bot's (12/16: query-limited, synchronize, terminate) lists through WMI with an empty
        command line. The real query, run as the probe runs it, still finds its pid; with the
        fallback off it finds nothing, as every probe did from 12/15 22:52Z. Instance "q", so
        no live bot's python can answer it."""
        if sys.platform != "win32" or not __import__("shutil").which("powershell"):
            self.skipTest("needs Windows PowerShell")
        import test_imm_proc_cmdline as pc
        child = pc.spawn(os.path.join(os.path.dirname(os.path.abspath(ha.__file__)), "incentive_mm.py"), "--instance", "q")
        self.addCleanup(pc.end, child)
        self.assertIsNone(pc.hide_like_the_s4u_bot(child.pid))
        self.assertEqual(ha._ps(ha.pid_query("q")), str(child.pid))
        with mock.patch.dict(os.environ, {"IMM_CMDLINE_FALLBACK": "0"}):
            self.assertEqual(ha._ps(ha.pid_query("q")), "")
        self.assertTrue(os.path.exists(ha.PROC_CMDLINE_PS1))

    def test_a_transfer_for_the_mirror_moves_the_mirrors_cash(self):
        a = ha.transfer_command(0, 3, 1000)
        with mock.patch.object(ha, "INSTANCE", "b"):
            b = ha.transfer_command(0, 3, 1000)
        self.assertNotIn("IMM_INSTANCE", a)
        self.assertEqual(b, a.replace("import sys, json; ",
                                      "import sys, json; import os; os.environ['IMM_INSTANCE'] = 'b'; ", 1))

    def test_the_mirrors_run_labels_every_email_and_never_pings(self):
        sent, pings = [], []
        d = tempfile.mkdtemp(prefix="imm_health_b_")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, True))

        class FakeAlerter:
            enabled = True

            def __init__(self, tag, live):
                pass

            def send_message(self, body, subject=None):
                sent.append((subject, body))
                return True

        def cash(alerter, state, now, **kw):
            alerter.send_message("cash", subject="Kalshi shard 3 out of cash: $0.00")
        with mock.patch.object(ha, "INSTANCE", "b"), \
                mock.patch.object(ha, "TASK", "KL incentive_mm b"), \
                mock.patch.object(ha, "probe", lambda: (False, "PROCESS GONE", "pid=NONE")), \
                mock.patch.object(ha, "Alerter", FakeAlerter), \
                mock.patch.object(ha, "heartbeat", lambda body="": pings.append(body) or True), \
                mock.patch.object(ha, "check_credit_staleness", lambda *a: None), \
                mock.patch.object(ha, "check_shard_cash", cash), \
                mock.patch.object(ha, "STATE_PATH", os.path.join(d, "state.json")):
            self.assertEqual(ha.main([]), 0)
            self.assertEqual(ha.main(["--test"]), 0)
        self.assertEqual(pings, [])
        self.assertEqual([s for s, _ in sent], ["[mirror b] Kalshi shard 3 out of cash: $0.00",
                                                "[mirror b] IMM DOWN: PROCESS GONE",
                                                "[mirror b] IMM health: test"])
        self.assertIn("incentive_mm (the mirror, instance b) looks DOWN", sent[1][1])
        self.assertIn("restarts 'KL incentive_mm b' when it sits in Ready", sent[1][1])


class TestWaveTrims(unittest.TestCase):
    """Jack 2026-12-09: "i want alerts when wave skill is trimming due to not enough cash". The
    bot logs a "shard cash fit:" line when it sizes an order down to 90% of its shard's free
    cash; the health alert reads those lines and emails for the wave list's markets. No test
    reaches Kalshi or the live run-logs: every read is the fake `get` and a temp dir."""

    T0 = datetime(2026, 12, 9, 13, 0, tzinfo=timezone.utc).timestamp()

    def setUp(self):
        # these tests predate the market $ cap (12/10): they run with it off; the cap's own tests
        # below stop this patch, so they run on the shipped default
        self._cap_off = mock.patch.object(ha, "MARKET_USD_CAP", 0.0)
        self._cap_off.start()
        self.addCleanup(self._cap_off.stop)
        self.dir = tempfile.mkdtemp(prefix="imm_wave_trim_")
        self.cash = {0: 5565.05, 1: 0.0, 2: 1893.59, 3: 176.02}
        self.down = False
        self.sent, self.state = [], {}
        self.t = self.T0
        self.wave = {"KXBTCEVENT-11DEC260300-T4400000": {}, "KXBTCEVENT-11DEC260300-T5050000": {},
                     "KXRPRESPRIMARY-28MS-TMAS": {}}
        self.write_wave()
        self.log = os.path.join(self.dir, "incentive-mm-2026-12-09.log")
        with open(self.log, "w", encoding="utf-8", newline="") as f:
            f.write("2026-12-09 12:00:00Z [IMM] cycle 1\n")
        sent = self.sent

        class FakeAlerter:
            def send_message(self, body, subject=""):
                sent.append((subject, body))
                return True
        self.alerter = FakeAlerter()

    def write_wave(self, raw=None):
        with open(os.path.join(self.dir, "post_vote_dead_books.json"), "w", encoding="utf-8") as f:
            f.write(raw if raw is not None else json.dumps({"markets": self.wave}))

    def get(self, path, params=None):
        if self.down:
            raise RuntimeError("kalshi unreachable")
        assert path == "/portfolio/balance", path
        return {"balance_breakdown": [{"exchange_index": n, "balance": f"{v:.4f}"}
                                      for n, v in self.cash.items()]}

    @staticmethod
    def line(ts, ticker="KXBTCEVENT-11DEC260300-T4400000", side="BID", want=3028, got=1959,
             px="87", shard=2, free=1894, cap=1704, tail=""):
        p = float(px)
        cost = lambda n: n * (p if side == "BID" else 100 - p) / 100
        when = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
        return (f"{when} [IMM] shard cash fit: {ticker} {side} {want}x -> {got}x @ {px}c "
                f"(${cost(want):,.0f} -> ${cost(got):,.0f}; one order may cost ${cap:,.0f}: "
                f"90% of shard {shard}'s ${free:,.0f} free{tail})\n")

    def append(self, *lines, path=None, partial=""):
        with open(path or self.log, "a", encoding="utf-8", newline="") as f:
            f.write("".join(lines) + partial)

    def run_check(self, hours=0.0, send=True):
        self.t += hours * 3600
        now = datetime.fromtimestamp(self.t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return ha.check_wave_trims(self.alerter, self.state, now, get=self.get,
                                   status_dir=self.dir, now_ts=self.t, send=send)

    def test_bot_log_line_parses(self):
        """Drift guard: the line the bot's own _shard_cash_fit logs is the line this reads."""
        import incentive_mm as imm
        q0 = imm.Quote("KXRPRESPRIMARY-28MS-TMAS", "bid", 5, 128048, price_exact=5.4)
        q1 = imm.Quote("KXRPRESPRIMARY-28MS-TMAS", "bid", 5, 92750, price_exact=5.4)
        fake = mock.Mock()
        fake.tag = "[IMM]"
        fake._cash_fit_stats = {"fitted": 0, "cycles": 0}
        fake._cash_fit_last = {}
        fake._ticker_shard = {"KXRPRESPRIMARY-28MS-TMAS": 0}
        fake._shard_cash = {0: 5565.05}
        logged = []
        with mock.patch.object(imm, "cash_fit_desired", lambda *a, **k: ([q1], [(q0, q1, 4000.0)])), \
                mock.patch.object(imm, "log", logged.append):
            imm.IncentiveMarketMaker._shard_cash_fit(fake, [q0], [], self.T0)
        self.assertEqual(len(logged), 1)
        fit = ha.parse_fit_line("2026-12-09 12:43:00Z " + logged[0])
        self.assertIsNotNone(fit, logged[0])
        self.assertEqual((fit["ticker"], fit["side"], fit["want"], fit["got"], fit["shard"]),
                         ("KXRPRESPRIMARY-28MS-TMAS", "bid", 128048, 92750, 0))
        self.assertAlmostEqual(fit["px"], 5.4)
        usd = lambda q: float(f"{imm.quote_cost_dollars(q):.0f}")
        self.assertEqual((fit["want_usd"], fit["got_usd"], fit["cap"], fit["free"]),
                         (usd(q0), usd(q1), 4000.0, 5565.0))
        self.assertIn("under a refused order's cost", logged[0])
        self.assertIsNone(ha.parse_fit_line("2026-12-09 12:43:00Z [IMM] shard cash pause: x"))

    def test_first_run_starts_at_the_end_then_alerts(self):
        self.append(self.line(self.t - 60))
        self.assertEqual(self.run_check(), [])            # history: no alert
        self.assertEqual(self.sent, [])
        self.append(self.line(self.t + 60), self.line(self.t + 61, "KXBTCEVENT-11DEC260300-T5050000",
                                                      "ASK", 2814, 2272, "25"))
        out = self.run_check(hours=0.05)
        self.assertEqual(len(out), 1)
        subj, body = self.sent[0]
        self.assertEqual(subj, "Wave orders trimmed for cash: shard 2, 2 sides ($1,894 free)")
        self.assertIn("2 sides on 2 wave markets, 4,231 of 5,842 contracts (72%)", body)
        self.assertIn("shard 2 needs about $2,927 free (the biggest order asked for, $2,634, / 90%); "
                      "it has $1,894 now.", body)
        self.assertIn("  KXBTCEVENT-11DEC260300-T4400000 bid 3,028 -> 1,959 @ 87c ($2,634 -> $1,704)\n"
                      "  KXBTCEVENT-11DEC260300-T5050000 ask 2,814 -> 2,272 @ 25c ($2,110 -> $1,704)",
                      body)
        self.assertIn("python kalshi_subaccount.py shard 1100 --from 0 --to 2", body)
        self.assertIn("you run this; nothing moves automatically", body)

    def test_off_list_small_cuts_and_noise_skipped(self):
        self.run_check()
        self.append(self.line(self.t + 1, "KXHIGHNY-26DEC09-B40"),             # not on the wave list
                    self.line(self.t + 2, want=2408, got=2400),                # 0.3% cut
                    "2026-12-09 13:00:03Z [IMM] shard cash pause: KXFOO refused\n",
                    "garbage shard cash fit: nothing parseable\n")
        self.assertEqual(self.run_check(hours=0.01), [])
        self.assertEqual(self.state["wave_trim"]["shards"], {})

    def test_reminder_only_with_new_trims(self):
        self.run_check()
        self.append(self.line(self.t + 1))
        self.assertEqual(len(self.run_check(hours=0.01)), 1)
        self.append(self.line(self.t + 60, want=3100, got=1959))
        self.assertEqual(self.run_check(hours=1), [])      # inside the 6 h re-alert window
        self.assertEqual(self.run_check(hours=5.5), [])    # 6.5 h on, but nothing new since
        self.append(self.line(self.t + 60, want=3200, got=1959))
        out = self.run_check(hours=0.1)
        self.assertEqual(len(out), 1)
        self.assertIn("1 side on 1 wave market", out[0][1])
        self.assertIn("3,200 -> 1,959", out[0][1])

    def test_all_clear_needs_quiet_and_cash(self):
        self.run_check()
        self.append(self.line(self.t + 1))
        self.run_check(hours=0.01)
        self.assertEqual(self.run_check(hours=3), [])      # quiet 3 h, still $1,894 < $2,927
        self.cash[2] = 3000.0
        out = self.run_check(hours=0.1)
        self.assertEqual([s for s, _ in out], ["Wave orders funded again: shard 2 ($3,000 free)"])
        self.assertIn("funds the biggest order trimmed ($2,634 at 90%)", out[0][1])
        self.assertEqual(self.state["wave_trim"]["shards"], {})
        self.assertEqual(len(self.sent), 2)

    def test_not_quiet_no_all_clear(self):
        self.run_check()
        self.append(self.line(self.t + 1))
        self.run_check(hours=0.01)
        self.cash[2] = 5000.0
        self.append(self.line(self.t + 3000, want=3300, got=1959))
        self.assertEqual(self.run_check(hours=1), [])      # a trim 10 min ago: not quiet
        self.assertIn("2", self.state["wave_trim"]["shards"])

    def test_forgotten_after_two_days_without_email(self):
        self.run_check()
        self.append(self.line(self.t + 1))
        self.run_check(hours=0.01)
        self.down = True                                   # cash unreadable: no all-clear
        self.assertEqual(self.run_check(hours=47), [])
        self.assertIn("2", self.state["wave_trim"]["shards"])
        self.assertEqual(self.run_check(hours=1.1), [])
        self.assertEqual(self.state["wave_trim"]["shards"], {})
        self.assertEqual(len(self.sent), 1)

    def test_shard0_says_deposit(self):
        self.run_check()
        self.append(self.line(self.t + 1, "KXRPRESPRIMARY-28MS-TMAS", "BID", 128048, 92750, "5.4",
                              shard=0, free=5565, cap=5009))
        out = self.run_check(hours=0.01)
        self.assertEqual(out[0][0], "Wave orders trimmed for cash: shard 0, 1 side ($5,565 free)")
        self.assertIn("Shard 0 is the main pool: deposit to the account", out[0][1])
        self.assertNotIn("kalshi_subaccount", out[0][1])

    def test_new_log_after_restart_and_partial_lines(self):
        self.run_check()
        self.append(self.line(self.t + 1), partial=self.line(self.t + 2, want=3333)[:40])
        out = self.run_check(hours=0.01)
        self.assertEqual(len(out), 1)
        self.assertNotIn("3,333", out[0][1])               # the half line waits
        new = os.path.join(self.dir, "incentive-mm-2026-12-10.log")
        self.append(self.line(self.t + 7 * 3600 - 60, "KXBTCEVENT-11DEC260300-T5050000", "ASK",
                              2814, 2272, "25"), path=new)
        os.utime(new, (self.t + 200, self.t + 200))
        os.utime(self.log, (self.t + 100, self.t + 100))
        self.run_check(hours=7)
        sides = self.state["wave_trim"]["shards"]["2"]["sides"]
        self.assertEqual(self.state["wave_trim"]["log"][0], "incentive-mm-2026-12-10.log")
        self.assertIn("KXBTCEVENT-11DEC260300-T5050000 ask", sides)

    def test_fails_quietly(self):
        self.run_check()
        self.write_wave("{not json")
        self.append(self.line(self.t + 1))
        self.assertEqual(self.run_check(hours=0.01), [])   # list unreadable: skipped, logged
        self.write_wave()
        self.down = True
        self.append(self.line(self.t + 100))
        out = self.run_check(hours=0.05)                   # balance down: still emails
        self.assertIn("($1,894 free at the last trim)", out[0][0])
        self.assertIn("the balance read failed this run", out[0][1])
        with mock.patch.object(ha, "new_fit_lines", side_effect=OSError("disk")):
            self.assertEqual(self.run_check(hours=1), [])  # never raises

    def test_switches(self):
        self.run_check()
        self.append(self.line(self.t + 1, want=2100, got=1959))   # a 6.7% cut
        with mock.patch.object(ha, "WAVE_TRIM_MIN_CUT", 0.10):
            self.assertEqual(self.run_check(hours=0.01), [])
        with mock.patch.object(ha, "WAVE_TRIM_ALERT", False):
            self.append(self.line(self.t + 100))
            self.assertEqual(self.run_check(hours=0.05), [])
        self.assertEqual(self.sent, [])

    def test_dry_run_sends_nothing(self):
        self.run_check()
        self.append(self.line(self.t + 1))
        out = self.run_check(hours=0.01, send=False)
        self.assertEqual(len(out), 1)
        self.assertEqual(self.sent, [])

    # ASKED UP TO THE MARKET $ CAP (Jack 2026-12-12: "i thought the cap is $2.5k, so why is it
    # trimming?", then "yes fix the email"). The bot's market $ cap runs after the cash fit, so
    # a fit line's ask can be far over $2,500. The lines below are the bot's own, 12/12.
    DE_KHAR = "KXDPRESPRIMARY-28DE-KHAR"
    TX_TMAS = "KXRPRESPRIMARY-28TX-TMAS"

    def live_cap(self):
        """Back to the shipped default: the bot's own MARKET_USD_CAP, $2,500."""
        self._cap_off.stop()
        self.assertEqual(ha.MARKET_USD_CAP, 2500.0)
        self.wave.update({self.DE_KHAR: {}, self.TX_TMAS: {}, "KXDPRESPRIMARY-28VA-MKEL": {},
                          "KXDPRESPRIMARY-28PA-ABES": {}})
        self.write_wave()
        self.cash[0] = 2234.0

    def test_cap_default_is_the_bots(self):
        self._cap_off.stop()
        import incentive_mm as imm
        self.assertEqual(ha.MARKET_USD_CAP, imm.MARKET_USD_CAP)
        self.assertEqual(ha.MARKET_USD_CAP, 2500.0)
        f = ha.parse_fit_line(self.line(self.T0, self.DE_KHAR, "BID", 121473, 41152, "5.9",
                                        shard=0, free=2698, cap=2428))
        c = ha.capped_fit(f)
        self.assertEqual((c["want"], c["want_usd"], c["got"], c["want_raw_usd"]),
                         (42372, 2500.0, 41152, 7167.0))
        self.assertEqual(ha.capped_fit(c), c)                  # twice changes nothing
        small = ha.parse_fit_line(self.line(self.T0, self.TX_TMAS, "BID", 42960, 38493, "5.5",
                                            shard=0, free=2352, cap=2117))
        self.assertIs(ha.capped_fit(small), small)             # under the cap: as it was
        va = ha.capped_fit(ha.parse_fit_line(self.line(self.T0, "KXDPRESPRIMARY-28VA-MKEL", "BID",
                                                       65109, 46252, "6", 0, 3063, 2757)))
        self.assertEqual((va["want"], va["got"]), (46252, 46252))  # rested past the cap: no cut
        with mock.patch.object(ha, "MARKET_USD_CAP", 0.0):
            self.assertIs(ha.capped_fit(f), f)                 # cap off: as it was

    def test_cap_is_the_series_own(self):
        """Jack 2026-12-18: $5,000 a strike on the FX and Treasury after-events ladders; FX $6,000 since 12/19"""
        self._cap_off.stop()
        fx, gold = "KXEURUSDEVENT-23DEC261100-T10475", "KXGOLDEVENT-23DEC261100-T4400"
        for t, want in ((fx, 6000.0), (gold, 2500.0)):
            f = ha.parse_fit_line(self.line(self.T0, t, "BID", 10000, 2000, "80", shard=0, free=1778, cap=1600))
            self.assertEqual(ha.capped_fit(f)["want_usd"], want)
        self.assertEqual(ha._own_caps([{"ticker": fx}, {"ticker": gold}]), {6000.0: {"KXEURUSDEVENT"}})
        body = ha._wave_trim_message(0, {"sides": {
            k: ha.capped_fit(ha.parse_fit_line(self.line(self.T0, t, "BID", 10000, 2000, "80", 0, 1778, 1600)))
            for k, t in (("a", fx), ("b", gold))}}, {0: 1778.0}, "now")
        text = "\n".join(str(x) for x in body)
        self.assertIn("up to the $2,500 market cap ($6,000 here on KXEURUSDEVENT)", text)
        # close to $1 the tuner steps a strike past its series' own (Jack 2026-12-19: "up to 8k")
        import incentive_mm as imm
        for usd, want in ((7500.0, 7500.0), (3000.0, 6000.0)):
            with mock.patch.dict(imm.PVD_MARKETS, {fx: {"usd_max": usd}, gold: {"usd_max": usd}}, clear=True):
                self.assertEqual((ha._market_cap_of(fx), ha._market_cap_of(gold)), (want, 2500.0))
        with mock.patch.object(ha, "MARKET_USD_CAP", 0.0):
            self.assertEqual(ha._market_cap_of(fx), 0.0)
            self.assertEqual(ha._own_caps([{"ticker": fx}]), {})

    def test_cap_only_real_cash_trims_are_named(self):
        """12/12: of these four 2028 primary bids only TX-TMAS was held under $2,500 by cash.
        DE-KHAR asked $7,167 and rested $2,428 (3% under the cap); PA-ABES and VA-MKEL rested
        over $2,500, so the cap cut them, not the cash."""
        self.live_cap()
        self.run_check()
        self.append(
            self.line(self.t + 1, self.DE_KHAR, "BID", 121473, 41152, "5.9", 0, 2698, 2428),
            self.line(self.t + 2, "KXDPRESPRIMARY-28PA-ABES", "BID", 72187, 66323, "5.4", 0,
                      4000, 3600),
            self.line(self.t + 3, "KXDPRESPRIMARY-28VA-MKEL", "BID", 65109, 46252, "6", 0,
                      3063, 2757),
            self.line(self.t + 4, self.TX_TMAS, "BID", 42960, 38493, "5.5", 0, 2352, 2117))
        out = self.run_check(hours=0.01)
        self.assertEqual(len(out), 1)
        subj, body = out[0]
        self.assertEqual(subj, "Wave orders trimmed for cash: shard 0, 1 side ($2,234 free)")
        self.assertIn("1 side on 1 wave market, 38,493 of 42,960 contracts (90%), $2,117 of "
                      "$2,363.", body)
        self.assertIn("shard 0 needs about $2,626 free (the biggest order asked for, $2,363, / "
                      "90%); it has $2,234 now.", body)
        self.assertIn("an ask counts up to the $2,500 market cap, which the bot applies after "
                      "this fit):\n  KXRPRESPRIMARY-28TX-TMAS bid 42,960 -> 38,493 @ 5.5c "
                      "($2,363 -> $2,117)", body)
        self.assertNotIn(self.DE_KHAR, body)
        self.assertNotIn("7,167", body)
        self.assertIn("Shard 0 is the main pool: deposit", body)

    def test_cap_fits_that_rest_the_cap_open_no_alert(self):
        """Fits the cap would have cut anyway (DE-KHAR 3% under it, PA-ABES over it) open no
        record: nothing waits on cash for them."""
        self.live_cap()
        self.run_check()
        self.append(
            self.line(self.t + 1, self.DE_KHAR, "BID", 121473, 41152, "5.9", 0, 2698, 2428),
            self.line(self.t + 2, "KXDPRESPRIMARY-28PA-ABES", "BID", 72187, 66323, "5.4", 0,
                      4000, 3600))
        self.assertEqual(self.run_check(hours=0.01), [])
        self.assertEqual(self.state["wave_trim"]["shards"], {})

    def test_cap_big_ask_named_at_the_cap_and_cleared_by_its_cash(self):
        """An ask over the cap that cash held well under it is named at $2,500, and the cash
        that clears it is $2,500 / 90%, not the bot's $7,167 ask / 90% ($7,963)."""
        self.live_cap()
        self.cash[0] = 1667.0
        self.run_check()
        self.append(self.line(self.t + 1, self.DE_KHAR, "BID", 121473, 25423, "5.9", 0, 1667,
                              1500))
        out = self.run_check(hours=0.01)
        self.assertEqual(len(out), 1)
        body = out[0][1]
        self.assertIn(f"  {self.DE_KHAR} bid 42,372 -> 25,423 @ 5.9c ($2,500 -> $1,500)", body)
        self.assertIn("shard 0 needs about $2,778 free (the biggest order asked for, $2,500, / "
                      "90%); it has $1,667 now.", body)
        self.cash[0] = 2800.0                                  # funds $2,520 an order
        out = self.run_check(hours=3)
        self.assertEqual([s for s, _ in out], ["Wave orders funded again: shard 0 ($2,800 free)"])
        self.assertIn("funds the biggest order trimmed ($2,500 at 90%)", out[0][1])
        self.assertEqual(self.state["wave_trim"]["shards"], {})

    def test_cap_sides_kept_from_before_the_fix_are_capped_again(self):
        """A record written before this fix holds the bot's raw ask ($7,167, biggest $7,167): the
        next run caps it, drops the side that is no trim under the cap, and clears on $2,800."""
        self.live_cap()
        self.run_check()
        raw = ha.parse_fit_line(self.line(self.t - 3 * 3600, self.DE_KHAR, "BID", 121473, 41152,
                                          "5.9", 0, 2698, 2428))
        tx = ha.parse_fit_line(self.line(self.t - 3 * 3600, self.TX_TMAS, "BID", 42960, 38493,
                                         "5.5", 0, 2352, 2117))
        self.state["wave_trim"]["shards"] = {"0": {
            "since": "2026-12-09T10:00:00Z", "last_ts": self.t - 3 * 3600,
            "sent_ts": self.t - 3 * 3600, "biggest": 7167.0,
            "sides": {f"{self.DE_KHAR} bid": raw, f"{self.TX_TMAS} bid": tx}}}
        self.cash[0] = 2500.0                                  # funds $2,250: not the $2,363 ask
        self.assertEqual(self.run_check(hours=0.01), [])
        rec = self.state["wave_trim"]["shards"]["0"]
        self.assertEqual(list(rec["sides"]), [f"{self.TX_TMAS} bid"])
        self.assertEqual(rec["biggest"], 2363.0)
        self.cash[0] = 2800.0
        out = self.run_check(hours=0.01)
        self.assertEqual([s for s, _ in out], ["Wave orders funded again: shard 0 ($2,800 free)"])

    def test_cap_old_record_with_no_trim_left_clears_on_the_capped_cash(self):
        """Every side of an old record falls away under the cap: its biggest ($7,167) is cut to
        the cap too, so $2,800 free clears it (it used to wait for $7,963)."""
        self.live_cap()
        self.run_check()
        raw = ha.parse_fit_line(self.line(self.t - 3 * 3600, self.DE_KHAR, "BID", 121473, 41152,
                                          "5.9", 0, 2698, 2428))
        self.state["wave_trim"]["shards"] = {"0": {
            "since": "2026-12-09T10:00:00Z", "last_ts": self.t - 3 * 3600,
            "sent_ts": self.t - 3 * 3600, "biggest": 7167.0,
            "sides": {f"{self.DE_KHAR} bid": raw}}}
        self.cash[0] = 2800.0
        out = self.run_check(hours=0.01)
        self.assertEqual([s for s, _ in out], ["Wave orders funded again: shard 0 ($2,800 free)"])
        self.assertIn("funds the biggest order trimmed ($2,500 at 90%)", out[0][1])


class FallbackBreakerTests(unittest.TestCase):
    """R-261211-01 (Jack 2026-12-13: "R-261211-01 do it"): the bot's cutoff breaker held 32 h
    on 12/11-12/13 with nothing said. Held an hour it emails, every 6 h after, an all-clear."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.path = os.path.join(td.name, "cutoff_fallback_seen.json")
        self.t0 = 1_800_000_000.0
        self.sent = []
        test = self

        class Alerter:
            def send_message(self, text, subject=None, **kw):
                test.sent.append((subject, text))
        self.alerter = Alerter()
        p = mock.patch.object(ha, "log", lambda *a, **k: None)
        p.start()
        self.addCleanup(p.stop)

    def write(self, tripped, at=None, counted=None):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"tripped": tripped, "tripped_at": at, "counted": counted,
                       "events": {}}, f)

    def run_at(self, minutes, state, send=True):
        return ha.check_fallback_breaker(self.alerter if send else None, state, "now",
                                         path=self.path, now_ts=self.t0 + minutes * 60,
                                         send=send)

    def test_held_an_hour_emails_then_every_six_hours_then_all_clear(self):
        names = [f"KXQ{i:02d}-28JUN30" for i in range(25)]
        self.write(True, self.t0, [25, 30, names])
        st = {}
        self.assertEqual(self.run_at(59, st), [])
        self.assertEqual(self.sent, [])
        self.run_at(61, st)
        self.assertEqual(len(self.sent), 1)
        subj, body = self.sent[0]
        self.assertEqual(subj, "IMM: ticker-date stand-down off for 1 h (cutoff breaker)")
        self.assertIn("25 of 30 ticker-dated events", body)
        self.assertIn("  KXQ00-28JUN30", body)
        self.assertIn("and 5 more", body)
        self.assertIn("python kalshi_reads.py events/KXQ00-28JUN30 --public", body)
        for m in (120, 300, 420):
            self.run_at(m, st)
        self.assertEqual(len(self.sent), 1)              # quiet for 6 h
        self.run_at(61 + 361, st)
        self.assertEqual(len(self.sent), 2)
        self.write(False)
        self.run_at(500, st)
        self.assertEqual(self.sent[-1][0],
                         "IMM: ticker-date stand-downs back on (cutoff breaker reset)")
        self.assertNotIn("fallback_breaker", st)
        self.run_at(510, st)
        self.assertEqual(len(self.sent), 3)

    def test_a_new_trip_is_a_new_alert_and_quiet_when_never_emailed(self):
        st = {}
        self.write(True, self.t0, [25, 30, []])
        self.run_at(30, st)
        self.write(False)
        self.run_at(40, st)                               # reset before an hour: no email at all
        self.assertEqual(self.sent, [])
        self.write(True, self.t0 + 3600, [25, 30, []])
        self.run_at(60 + 61, st)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("(not on the file)", self.sent[0][1])

    def test_dry_run_missing_file_and_switch(self):
        st = {}
        self.write(True, self.t0, [25, 30, ["KXA-28JUN30"]])
        msgs = self.run_at(90, st, send=False)
        self.assertEqual(len(msgs), 1)
        self.assertEqual((self.sent, st), ([], {}))     # a dry run sends and keeps nothing
        os.remove(self.path)
        self.assertEqual(self.run_at(90, st), [])
        self.write(True, self.t0, [25, 30, []])
        with mock.patch.object(ha, "FALLBACK_ALERT", False):
            self.assertEqual(self.run_at(90, st), [])
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertEqual(self.run_at(90, st), [])
        self.assertEqual(self.sent, [])


class CreditStalenessTests(unittest.TestCase):
    """R-261209-06 (Jack 2026-12-10: "do the housekeeping"; 2026-12-19: "Do audit fix and
    change reward ledger email"): the email states the ledger's age once it is over 30 days,
    and asks for nothing (Jack 12/18: never ask for a rewards statement paste)."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.path = os.path.join(td.name, "reward_credits.csv")

    def subjects(self, days_behind, state=None):
        today = datetime.now(timezone.utc).date()
        with open(self.path, "w", encoding="utf-8", newline="") as fh:
            fh.write("credit_date,amount\n" + f"{(today - timedelta(days=days_behind)).isoformat()},1.00\n")
        sent = []
        self.texts = []
        texts = self.texts

        class Alerter:
            def send_message(self, text, subject=None, **kw):
                sent.append(subject)
                texts.append(text)

        with mock.patch.object(ha, "CREDITS_PATH", self.path), mock.patch.object(ha, "log", lambda *a, **k: None):
            ha.check_credit_staleness(Alerter(), {} if state is None else state, "now")
        return sent

    def test_a_missing_day_is_quiet_past_three_days_alerts(self):
        self.assertEqual(ha.CREDIT_STALE_DAYS, 3)
        self.assertEqual(self.subjects(1), [])          # any evening, on the UTC date
        self.assertEqual(self.subjects(3), [])          # a day without credits, and a pull missed
        st = {}
        self.assertEqual(self.subjects(4, st), ["IMM reward ledger 4d stale"])
        self.assertEqual(self.subjects(4, st), [])      # once a day

    def test_the_email_names_the_pull_and_asks_for_nothing(self):
        self.subjects(4)
        body = self.texts[0]
        latest = (datetime.now(timezone.utc).date() - timedelta(days=4)).isoformat()
        self.assertIn("4 days old", body)
        self.assertIn(latest, body)
        self.assertIn("Nothing to do", body)
        self.assertIn("reward-recon-task.log", body)
        for ask in ("paste", "statement", "imm_reward_recon", "To refresh", "rewards page"):
            self.assertNotIn(ask.lower(), body.lower())
        self.assertIn("estimates", body)                # what the age means for the numbers

    def test_the_alert_already_sent_today_clears_under_the_new_bar(self):
        st = {"credit_alert_date": "2026-12-19"}
        self.assertEqual(self.subjects(1, st), [])
        self.assertNotIn("credit_alert_date", st)


if __name__ == "__main__":
    unittest.main(verbosity=2)
