"""Tests for memguard.py. Run by module name only:

    python -m unittest test_memguard

Sandboxed: every file lives in a temp dir; the processes are fake tables; the actuator
and the email sender are fakes, so nothing is demoted, stopped or emailed. The two real
checks: TestRealSnapshot reads this machine's process list (read-only), and
TestRealActuator demotes and stops a sleeping Python child that the test starts itself."""
import copy
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# every test module installs the sandbox (test_imm_test_sandbox, rule of 12/03): a write
# into the live run-logs is refused, and module paths that point there are swept to a temp
# folder at import
import imm_test_sandbox  # noqa: E402
imm_test_sandbox.install()

import memguard as M  # noqa: E402

APP = r"C:\Program Files\WindowsApps\Claude_18.35363.2.0_x64__pzs8sxrjxfjjc\app\claude.exe"
SESS = r"C:\Users\x\AppData\Local\Claude-Data\claude_pz\claude-code\2.1.335\b4d8\claude.exe"
WINGET = r"C:\Users\x\AppData\Local\Microsoft\WinGet\Packages\Anthropic.ClaudeCode_8w\claude.exe"
PYEXE = r"C:\Python312\python.exe"
T0 = datetime(2026, 12, 9, 3, 0, tzinfo=timezone.utc)


def P(pid, ppid, name, ct=1000.0, priv=10.0, exe="", cmd="", ws=None, peak=None, pc=32):
    return {"pid": pid, "ppid": ppid, "name": name, "ct": float(ct), "priv": float(priv),
            "peak": float(priv if peak is None else peak), "ws": float(priv / 2 if ws is None else ws),
            "exe": exe, "cmd": cmd, "pc": pc}


def py(pid, ppid, script, priv, ct=None, args="", peak=None):
    return P(pid, ppid, "python.exe", ct=ct if ct is not None else 1000.0 + pid / 1000.0,
             priv=priv, exe=PYEXE, cmd=f"{PYEXE} {script} {args}".strip(), peak=peak)


def box(*extra):
    """A box shaped like the real one (read 12/08): Task Scheduler's svchost -> wscript ->
    powershell -> cmd -> the IMM; sihost -> the desktop app -> its node utility -> a Claude
    Code session -> bash."""
    t = {}
    for r in (
        P(996, 0, "wininit.exe", ct=2),
        P(1368, 996, "services.exe", ct=3),
        P(2360, 1368, "svchost.exe", ct=4),          # Task Scheduler
        P(3048, 1368, "svchost.exe", ct=4),
        P(1104, 3048, "sihost.exe", ct=5),
        P(159300, 1104, "claude.exe", ct=10, exe=APP),
        P(164632, 159300, "claude.exe", ct=11, exe=APP),
        P(168912, 164632, "claude.exe", ct=20, exe=SESS),
        P(160192, 168912, "bash.exe", ct=30),
        P(157660, 2360, "wscript.exe", ct=40),
        P(90716, 157660, "powershell.exe", ct=41),
        P(176468, 90716, "cmd.exe", ct=42),
        P(179164, 176468, "python.exe", ct=43, priv=980, exe=PYEXE,
          cmd=PYEXE + r" C:\Users\jackd\Documents\KL\incentive_mm.py --live"),
    ):
        t[r["pid"]] = r
    for r in extra:
        t[r["pid"]] = r
    return t


def no_reads(*a, **k):
    raise AssertionError("a fake process table must never be read through psutil")


class FakeAct:
    def __init__(self, stop_ok=True, demote_ok=True):
        self.calls, self.stop_ok, self.demote_ok = [], stop_ok, demote_ok

    def demote(self, pid, ct):
        self.calls.append(("demote", pid))
        return self.demote_ok, "fake demote"

    def stop(self, pid, ct):
        self.calls.append(("stop", pid))
        return self.stop_ok, "fake stop"


class FakeMail:
    def __init__(self, rc=0):
        self.sent, self.rc = [], rc

    def __call__(self, subject, body):
        self.sent.append((subject, body))
        return self.rc


def mem(*frees):
    """A memory reader returning these free-RAM values in turn (the last one repeats)."""
    seq = list(frees)

    def read():
        v = seq.pop(0) if len(seq) > 1 else seq[0]
        return {"free_mb": v, "total_mb": 16057, "commit_mb": 40000, "limit_mb": 63000}
    return read


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="memguard_test_")
        for p in (mock.patch.object(M, "OUT_DIR", self.tmp),
                  mock.patch.object(M, "_read_field", no_reads),
                  mock.patch.object(M, "IMM_STATUS", os.path.join(self.tmp, "no_status.json")),
                  mock.patch.object(M, "read_kernel", lambda: None),    # never this machine's
                  mock.patch.dict(os.environ, {"MEMGUARD_KEEP_DAYS": "", "MEMGUARD_HURT_MIN": "",
                                               "MEMGUARD_HURT_YOUNG_MIN": ""})):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run1(self, table, free=500, now=T0, act=None, mail=None, mode=None, **kw):
        act = act if act is not None else FakeAct()
        mail = mail if mail is not None else FakeMail()
        ctx = mock.patch.object(M, "MODE", mode) if mode else mock.patch.object(M, "MODE", M.MODE)
        with ctx:
            row = M.run_once(now=now, snapshot=lambda: copy.deepcopy(table),
                             memory=free if callable(free) else mem(free), actuator=act, sender=mail,
                             own_pid=1, sleep=lambda s: None, **kw)
        return row, act, mail

    def rows(self, name="actions.jsonl"):
        return M.read_jsonl(os.path.join(self.tmp, name))

class WatchBase(Base):
    """The watch-mode behaviour (and the report written against it), pinned to the watch
    mode and the 12/08 limits these tests were written with: the module itself is armed
    since 2026-12-16 with the week's limits (TestThePlanAsStated)."""
    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(M, "MODE", "watch"),
                  mock.patch.object(M, "FREE_TRIGGER_MB", 1024),
                  mock.patch.object(M, "DEMOTE_MB", 2048),
                  mock.patch.object(M, "STOP_MB", 4096)):
            p.start()
            self.addCleanup(p.stop)


class TestThePlanAsStated(unittest.TestCase):
    def test_limits_mode_and_scope_are_the_plan_jack_approved(self):
        # Jack 2026-12-08 "Yes, build it": "When free memory falls under about 1 GB, any
        # Python job other than the bots that holds over about 2 GB drops to low priority.
        # ... Past about 4 GB it gets stopped ... Those limits are guesses for now. I'd set
        # them from a week of measured job sizes before switching it on".
        # Switched on 2026-12-16 from the week 12-09..12-16 (10,080 runs, 0 failed; MEASURED):
        # - stop 3072: largest session job that did not squeeze the box = 2.1 GB (free 832 MB,
        #   the IMM steady), rounded up; the two that did (5.3 GB, free 231 MB, IMM in RAM
        #   254 MB; 6.6 GB, free 213 MB, IMM 187 MB, vs a 541 MB median) are stopped.
        # - demote 1536: half of stop, the floor. What-if: 2 demoted + 2 stopped in 7 days.
        # - trigger 1024 kept: the one act while the box was comfortable was a demotion.
        self.assertEqual(M.MODE, "armed")
        self.assertEqual((M.FREE_TRIGGER_MB, M.DEMOTE_MB, M.STOP_MB), (1024, 1536, 3072))
        self.assertEqual(M.ELIGIBLE, ("session",))
        self.assertIn("incentive_mm.py", M.NEVER_TOUCH)
        self.assertIn("memguard.py", M.NEVER_TOUCH)

    def test_the_bot_hurt_email_as_recommended(self):
        # Jack 2026-12-09 "do 1" (R-261208-01 as recommended): email when the bot is hurt
        # -- its heartbeat 5+ min old while free RAM is under the trigger -- at most one an
        # hour, naming the Claude sessions; it acts on nothing
        self.assertEqual((M.HURT_MIN, M.HURT_EVERY_MIN), (5.0, 60))
        self.assertTrue(M.IMM_STATUS.endswith(os.path.join("incentive-mm", "status_incentive_mm.json")))

    def test_a_bots_first_minutes_are_not_a_stall(self):
        # Jack 2026-12-19 "Kxloxallaw and memory guard fix". On the guard's samples
        # 12/09-12/20 (14,010 runs, MEASURED) 6 of its 8 bot-hurt emails were a restarted
        # bot's first cycle (no heartbeat for 5.1-8.5 min; the oldest read inside a bot's
        # first 20 minutes was 507 s). A bot under 20 min from its start is judged at 10
        # min: the replay leaves 2 emails, both the running bot's 12/15 stalls, and a
        # 12/08-size start (14 min to its first cycle) still emails
        self.assertEqual((M.HURT_YOUNG_MIN, M.HURT_YOUNG_STALL_MIN), (20.0, 10.0))
        with mock.patch.dict(os.environ, {"MEMGUARD_HURT_YOUNG_MIN": ""}):
            for age_s in (306, 332, 341, 345, 356, 367, 380, 432, 488, 507, 508):   # the measured ones
                self.assertGreater(M.hurt_bound_s(M.HURT_MIN, age_s), age_s, age_s)
            self.assertEqual(M.hurt_bound_s(5.0, 0), 600.0)
            self.assertEqual(M.hurt_bound_s(5.0, 19 * 60 + 59), 600.0)
            self.assertEqual(M.hurt_bound_s(5.0, 20 * 60), 300.0)      # the running bot: unchanged
            self.assertEqual(M.hurt_bound_s(5.0, None), 300.0)         # age not read = an old bot
            self.assertEqual(M.hurt_bound_s(15.0, 60), 900.0)          # never under MEMGUARD_HURT_MIN
            self.assertLess(M.hurt_bound_s(5.0, 600), 14 * 60)         # the 12/08 start still emails


class TestScriptOf(unittest.TestCase):
    def test_command_lines(self):
        cases = {
            PYEXE + r" C:\scratch\candrep\replay.py --days 3": "replay.py",
            PYEXE + " -u -m unittest test_incentive_mm": "-m unittest",
            PYEXE + ' -c "import time; time.sleep(1)"': "-c",
            PYEXE + " -": "stdin",
            PYEXE + r" -X utf8 C:\a\b.py": "b.py",
            r'"C:\Program Files\Python\python.exe" "C:\my dir\x y.py" --q': "x y.py",
            r"C:\py.exe -3 run.py": "run.py",
            "": "?",
        }
        for cmd, want in cases.items():
            self.assertEqual(M.script_of(cmd), want, cmd)


class TestClassify(Base):
    def test_a_session_job_and_its_children(self):
        t = box(py(500, 160192, "replay.py", 3000), py(501, 500, "-c", 400), py(502, 501, "x.py", 50))
        self.assertEqual(M.classify(500, t), "session")
        self.assertEqual(M.classify(502, t), "session")
        self.assertEqual(M.job_root(502, t), 500)

    def test_the_bot_is_a_task(self):
        self.assertEqual(M.classify(179164, box()), "task")

    def test_an_orphan_and_a_reused_parent_pid(self):
        t = box(py(600, 99999, "imm_pvd_watch.py", 100),
                P(601, 160192, "bash.exe", ct=5000),            # started AFTER its "child"
                py(602, 601, "old.py", 100, ct=4000))
        self.assertEqual(M.classify(600, t), "orphan")
        self.assertEqual(M.classify(602, t), "orphan")

    def test_winget_cli_terminal_panel_and_jack_shell_are_not_sessions(self):
        t = box(P(700, 157660, "claude.exe", ct=50, exe=WINGET), P(701, 700, "bash.exe", ct=51),
                py(702, 701, "collect.py", 3000),
                P(710, 164632, "pwsh.exe", ct=60), py(711, 710, "mine.py", 3000),
                P(720, 1104, "explorer.exe", ct=6), P(721, 720, "windowsterminal.exe", ct=70),
                P(722, 721, "pwsh.exe", ct=71), py(723, 722, "mine.py", 3000))
        self.assertEqual(M.classify(702, t), "cli")
        self.assertEqual(M.classify(711, t), "app")
        self.assertEqual(M.classify(723, t), "user")

    def test_an_unreadable_claude_exe_is_not_a_session(self):
        t = box(P(800, 164632, "claude.exe", ct=21, exe=""), P(801, 800, "bash.exe", ct=22),
                py(802, 801, "x.py", 5000))
        self.assertEqual(M.classify(802, t), "cli")


class TestRule(Base):
    LIM = {"free_mb": 1024, "demote_mb": 2048, "stop_mb": 4096}

    def jobs(self, *extra):
        return M.build_jobs(box(*extra), own_pid=1)[1]

    def test_job_sums_and_protection(self):
        jobs = self.jobs(py(500, 160192, "replay.py", 3000, peak=3500),
                         py(501, 500, "-c", 1500, peak=1600))
        j = [x for x in jobs if x["root"] == 500][0]
        self.assertEqual((j["lin"], j["scr"], j["priv"], j["peak"], len(j["members"])),
                         ("session", "replay.py", 4500.0, 3500.0, 2))
        self.assertEqual(M.protection(["incentive_mm.py"]), "never")
        self.assertEqual(M.protection(["-m unittest", "crypto_touch_mm.py"]), "never")
        self.assertEqual(M.protection(["kl_ship.py", "-m unittest"]), "no_stop")
        self.assertEqual(M.protection(["test_gpu_mm.py", "-m unittest"]), "")

    def test_nothing_while_free_ram_is_at_or_over_the_trigger(self):
        jobs = self.jobs(py(500, 160192, "replay.py", 9000))
        self.assertEqual(M.decide(1024, jobs, self.LIM, {}), [])
        self.assertEqual(M.decide(None, jobs, self.LIM, {}), [])

    def test_demote_over_2gb_stop_past_4gb_largest_first(self):
        jobs = self.jobs(py(500, 160192, "small.py", 1500), py(501, 160192, "mid.py", 2500),
                         py(502, 160192, "big.py", 5000), py(503, 160192, "huge.py", 9200))
        acts = M.decide(700, jobs, self.LIM, {})
        self.assertEqual([(a["act"], a["job"]["scr"]) for a in acts],
                         [("stop", "huge.py"), ("stop", "big.py"), ("demote", "mid.py")])

    def test_only_session_jobs_and_never_the_bots_lands_or_itself(self):
        t = box(P(700, 157660, "claude.exe", ct=50, exe=WINGET), P(701, 700, "bash.exe", ct=51),
                py(702, 701, "collect.py", 9000),                       # cli
                py(703, 99999, "orphan.py", 9000),                      # orphan
                py(704, 160192, "incentive_mm.py", 9000, args="--replay"),
                py(705, 160192, "kl_ship.py", 1000, args="land abc"),
                py(706, 705, "-m unittest", 5000),                      # a land's tests
                py(1, 160192, "memguard.py", 9000, args="run"))          # itself (own_pid=1)
        t[179164]["priv"] = 9000.0                                      # the IMM (task)
        jobs = M.build_jobs(t, own_pid=1)[1]
        acts = M.decide(100, jobs, self.LIM, {})
        self.assertEqual([(a["act"], a["job"]["scr"]) for a in acts], [("demote", "kl_ship.py")])

    def test_a_demoted_job_is_not_demoted_again_but_a_new_child_is(self):
        t = box(py(500, 160192, "mid.py", 2500))
        done = {M.key_of(500, t[500]["ct"]): "x"}
        jobs = [j for j in M.build_jobs(t, 1)[1] if j["root"] == 500]
        self.assertEqual(M.decide(700, jobs, self.LIM, done), [])
        t2 = box(py(500, 160192, "mid.py", 2500), py(501, 500, "-c", 100))
        jobs = [j for j in M.build_jobs(t2, 1)[1] if j["root"] == 500]
        acts = M.decide(700, jobs, self.LIM, done)
        self.assertEqual([m[0] for m in acts[0]["members"]], [501])


class TestWatchMode(WatchBase):
    def test_records_what_it_would_do_once_per_job_and_never_acts(self):
        t = box(py(500, 160192, "replay.py", 9200), py(501, 160192, "mid.py", 2500))
        row, act, mail = self.run1(t, free=300)
        self.assertEqual(act.calls, [])
        self.assertEqual([(a["act"], a["scr"]) for a in row["acts"]],
                         [("would_stop", "replay.py"), ("would_demote", "mid.py")])
        self.assertEqual([(r["act"], r["scr"], r["mode"]) for r in self.rows()],
                         [("would_stop", "replay.py", "watch"), ("would_demote", "mid.py", "watch")])
        self.assertEqual(len(mail.sent), 1)                   # the announcement, once
        self.assertIn("measuring", mail.sent[0][0])
        # the next minute: the same would-acts in the row, no new action lines, no email
        row2, act2, mail2 = self.run1(t, free=300, now=T0 + timedelta(minutes=1))
        self.assertEqual(len(row2["acts"]), 2)
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(mail2.sent, [])
        # mid.py grows past 4 GB: a new line, would_stop
        t[501]["priv"] = 4500.0
        self.run1(t, free=300, now=T0 + timedelta(minutes=2))
        self.assertEqual([r["act"] for r in self.rows()][-1], "would_stop")
        self.assertEqual(self.rows()[-1]["scr"], "mid.py")

    def test_the_sample_row(self):
        t = box(py(500, 160192, "replay.py", 2500, args="--x"), py(501, 160192, "tiny.py", 20))
        row, _, _ = self.run1(t, free=900)
        samples = self.rows(f"samples_{T0:%Y-%m-%d}.jsonl")
        self.assertEqual(len(samples), 1)
        s = samples[0]
        self.assertEqual((s["mode"], s["free_mb"], s["lim"]["stop_mb"]), ("watch", 900, 4096))
        self.assertEqual(s["imm"]["pid"], 179164)
        self.assertEqual([(d["scr"], d["lin"]) for d in s["py"]],
                         [("replay.py", "session"), ("incentive_mm.py", "task")])
        self.assertNotIn("cmd", s["py"][1])                    # a task's command line isn't kept
        self.assertEqual([j["scr"] for j in s["jobs"]], ["replay.py"])
        self.assertEqual(s["py_rest"][0], 1)

    def test_a_dry_run_writes_and_sends_nothing(self):
        t = box(py(500, 160192, "replay.py", 9200))
        row, act, mail = self.run1(t, free=300, dry_run=True, mode="armed")
        self.assertEqual([a["act"] for a in row["acts"]], ["would_stop"])
        self.assertEqual((act.calls, mail.sent, os.listdir(self.tmp)), ([], [], []))

    def test_nothing_above_the_trigger(self):
        row, act, mail = self.run1(box(py(500, 160192, "replay.py", 9200)), free=1500)
        self.assertEqual((row["acts"], act.calls), ([], []))

    def test_still_in_watch_mode_after_the_week_says_so_once(self):
        t = box()
        due = T0 + timedelta(days=M.WATCH_REMIND_DAYS)
        _, _, mail = self.run1(t, free=3000)
        self.assertEqual([s for s, _ in mail.sent],
                         ["Memory guard is measuring (watch mode: it acts on nothing)"])
        _, _, mail = self.run1(t, free=3000, now=due - timedelta(minutes=1))
        self.assertEqual(mail.sent, [])
        _, _, mail = self.run1(t, free=3000, now=due)
        self.assertEqual(len(mail.sent), 1)
        subj, body = mail.sent[0]
        self.assertIn(f"still in watch mode after {M.WATCH_REMIND_DAYS} days", subj)
        self.assertIn("MEMORY GUARD", body)                 # the last week's report rides along
        _, _, mail = self.run1(t, free=3000, now=due + timedelta(days=1))
        self.assertEqual(mail.sent, [])

    def test_a_failed_reminder_is_tried_again_6_hours_later(self):
        t = box()
        self.run1(t, free=3000)
        due = T0 + timedelta(days=M.WATCH_REMIND_DAYS)
        tries = [len(self.run1(t, free=3000, now=due + timedelta(minutes=m), mail=FakeMail(rc=rc))[2].sent)
                 for m, rc in ((0, 1), (1, 1), (360, 1), (420, 0), (720, 0), (721, 0))]
        self.assertEqual(tries, [1, 0, 1, 0, 1, 0])

    def test_no_reminder_when_armed_or_off(self):
        t = box()
        self.run1(t, free=3000, mode="armed")
        _, _, mail = self.run1(t, free=3000, mode="armed", now=T0 + timedelta(days=10))
        self.assertEqual(mail.sent, [])
        open(os.path.join(self.tmp, "OFF"), "w").close()
        _, _, mail = self.run1(t, free=3000, now=T0 + timedelta(days=11))
        self.assertEqual([s for s, _ in mail.sent], ["Memory guard is OFF"])

    def test_the_week_counts_from_the_oldest_sample(self):
        # the live guard measured before this code was added: its first sample starts the clock
        with open(os.path.join(self.tmp, "samples_2026-12-07.jsonl"), "w", encoding="utf-8") as fh:
            fh.write("\n" + json.dumps({"at": "2026-12-07T03:00:00Z"}) + "\n")
        with open(os.path.join(self.tmp, "state.json"), "w", encoding="utf-8") as fh:
            json.dump({"announced": M.announce_key("watch")}, fh)
        _, _, mail = self.run1(box(), free=3000, now=T0 + timedelta(days=7, minutes=-1))
        self.assertEqual(mail.sent, [])
        self.assertEqual(M.load_state()["watch_since"], "2026-12-07T03:00:00Z")
        _, _, mail = self.run1(box(), free=3000, now=T0 + timedelta(days=7))
        self.assertEqual(len(mail.sent), 1)


def hb_at(dt):
    """A heartbeat reader: the IMM's last heartbeat at `dt`."""
    return lambda: dt.timestamp()


def sessions(*sizes):
    """Claude Code session processes (claude.exe under \\claude-code\\) of these sizes."""
    return [P(170000 + i, 164632, "claude.exe", ct=T0.timestamp() - 3600 * (i + 1), priv=mb, exe=SESS)
            for i, mb in enumerate(sizes)]


class TestBotHurt(Base):
    def hurt(self, mail):
        return [(s, b) for s, b in mail.sent if s.startswith("IMM stalled")]

    def test_a_stalled_imm_with_ram_short_emails_once_naming_the_sessions(self):
        t = box(*sessions(700, 650, 600), py(500, 160192, "replay.py", 1500))
        t[179164]["ct"] = (T0 - timedelta(hours=5)).timestamp()     # a running bot
        quiet = T0 - timedelta(minutes=7)
        row, act, mail = self.run1(t, free=300, heartbeat=hb_at(quiet))
        self.assertEqual(row["imm_stall_s"], 420.0)
        self.assertEqual(row["imm_age_s"], 18000.0)
        self.assertNotIn("kern", row)                               # the read gave nothing
        self.assertEqual(row["claude"], [6, 1980])        # 3 app/session in box() + 3 sessions
        sent = self.hurt(mail)
        self.assertEqual(len(sent), 1, mail.sent)
        subj, body = sent[0]
        self.assertEqual(subj, "IMM stalled 7 min with 300 MB free (bot up 5 h)")
        self.assertNotIn("Claude sessions hold", subj)
        self.assertIn("Claude Code sessions: 4 processes", body)   # box()'s one + three
        self.assertIn("The Claude app itself: 2 processes", body)
        self.assertIn("replay.py (pid 500", body)
        self.assertIn("The IMM (pid 179164): 1.0 GB private, 0.5 GB in RAM, up 5 h.", body)
        self.assertIn("Closing the Claude Code sessions and browser tabs you are not using", body)
        self.assertIn("only with a restart of the box", body)
        self.assertNotIn("Windows itself (no process shows it)", body)   # no kernel read, no line
        self.assertEqual(act.calls, [])                            # it acts on nothing
        self.assertEqual(row["hurt"]["rc"], 0)
        # the same stall a minute later: no second email
        row2, _, mail2 = self.run1(t, free=250, now=T0 + timedelta(minutes=1), heartbeat=hb_at(quiet))
        self.assertEqual(self.hurt(mail2), [])
        self.assertIn("already", row2["hurt"]["sent"])
        s = self.rows(f"samples_{T0:%Y-%m-%d}.jsonl")
        self.assertEqual([r.get("imm_stall_s") for r in s], [420.0, 480.0])

    def test_a_fresh_heartbeat_or_spare_ram_sends_nothing(self):
        for free, mins in ((300, 4), (1500, 20)):     # healthy; a wedge with RAM to spare
            row, _, mail = self.run1(box(*sessions(700)), free=free,
                                     heartbeat=hb_at(T0 - timedelta(minutes=mins)))
            self.assertEqual(self.hurt(mail), [], (free, mins))
            self.assertNotIn("hurt", row)

    def test_a_restarted_bot_gets_its_minutes_from_its_start(self):
        t = box(*sessions(700))
        t[179164]["ct"] = (T0 - timedelta(minutes=2)).timestamp()   # the IMM started 2 min ago
        row, _, mail = self.run1(t, free=200, heartbeat=hb_at(T0 - timedelta(minutes=30)))
        self.assertEqual(row["imm_stall_s"], 120.0)
        self.assertEqual(row["imm_age_s"], 120.0)
        self.assertEqual(self.hurt(mail), [])
        # no first heartbeat 6 and 9 min after its start: its first cycle, not a stall
        # (12/17 22:04:35Z: 508 s to the first heartbeat at 253-437 MB free)
        for mins in (4, 7):
            row, _, mail = self.run1(t, free=200, now=T0 + timedelta(minutes=mins),
                                     heartbeat=hb_at(T0 - timedelta(minutes=30)))
            self.assertEqual(self.hurt(mail), [], mins)
            self.assertNotIn("hurt", row)
        self.assertEqual(row["imm_stall_s"], 540.0)                # still measured
        # none 10 min after its start: that is a stall (12/08: 14 min to the first cycle)
        row, _, mail = self.run1(t, free=200, now=T0 + timedelta(minutes=8),
                                 heartbeat=hb_at(T0 - timedelta(minutes=30)))
        sent = self.hurt(mail)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "IMM stalled 10 min with 200 MB free (bot up 10 min)")
        self.assertIn("up 10 min.", sent[0][1])

    def test_a_young_bots_later_gap_waits_for_its_bound_too(self):
        # 12/17 22:13:24Z: 338 s without a heartbeat in the second cycle, 9-14 min after the
        # start. Under 10 min it is no stall while the bot is young; at 10 min it is one at
        # any age
        t = box(*sessions(700))
        t[179164]["ct"] = (T0 - timedelta(minutes=14)).timestamp()
        quiet = hb_at(T0 - timedelta(minutes=6))                    # its last heartbeat at minute 8
        row, _, mail = self.run1(t, free=300, heartbeat=quiet)
        self.assertEqual((row["imm_age_s"], row["imm_stall_s"]), (840.0, 360.0))
        self.assertEqual(self.hurt(mail), [])
        row, _, mail = self.run1(t, free=300, now=T0 + timedelta(minutes=3), heartbeat=quiet)
        self.assertEqual((row["imm_age_s"], row["imm_stall_s"]), (1020.0, 540.0))
        self.assertEqual(self.hurt(mail), [])
        row, _, mail = self.run1(t, free=300, now=T0 + timedelta(minutes=4), heartbeat=quiet)
        self.assertEqual(len(self.hurt(mail)), 1)

    def test_past_twenty_minutes_the_running_bots_rule_decides(self):
        # 6 min without a heartbeat: nothing from a bot 19 min old, an email from one 21 min old
        t = box(*sessions(700))
        t[179164]["ct"] = (T0 - timedelta(minutes=19)).timestamp()
        row, _, mail = self.run1(t, free=300, heartbeat=hb_at(T0 - timedelta(minutes=6)))
        self.assertEqual(self.hurt(mail), [])
        t[179164]["ct"] = (T0 - timedelta(minutes=21)).timestamp()
        row, _, mail = self.run1(t, free=300, heartbeat=hb_at(T0 - timedelta(minutes=6)))
        sent = self.hurt(mail)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "IMM stalled 6 min with 300 MB free (bot up 21 min)")

    def test_the_old_rule_is_one_env_away(self):
        t = box(*sessions(700))
        t[179164]["ct"] = (T0 - timedelta(minutes=6)).timestamp()
        with mock.patch.dict(os.environ, {"MEMGUARD_HURT_YOUNG_MIN": "0"}):
            self.assertEqual(M.hurt_young_min(), 0.0)
            row, _, mail = self.run1(t, free=200, heartbeat=hb_at(T0 - timedelta(minutes=30)))
        self.assertEqual(len(self.hurt(mail)), 1)                   # 6 min from its start: emailed
        for raw, want in (("", 20.0), ("junk", 20.0), ("-3", 0.0), ("45", 45.0)):
            with mock.patch.dict(os.environ, {"MEMGUARD_HURT_YOUNG_MIN": raw}):
                self.assertEqual(M.hurt_young_min(), want, raw)

    def test_what_windows_itself_holds_is_recorded_and_named(self):
        kern = {"paged": 5953, "nonpaged": 1424, "handles": 379749, "threads": 25831,
                "procs": 661, "up_d": 84.5}                         # read 2026-12-20, this box
        t = box(*sessions(700))
        t[179164]["ct"] = (T0 - timedelta(days=3)).timestamp()
        row, act, mail = self.run1(t, free=300, heartbeat=hb_at(T0 - timedelta(minutes=7)),
                                   kernel=lambda: dict(kern))
        self.assertEqual(row["kern"], kern)
        (subj, body), = self.hurt(mail)
        self.assertEqual(subj, "IMM stalled 7 min with 300 MB free (bot up 3 days, box up 84 days)")
        self.assertIn("- Windows itself (no process shows it): paged pool 5.8 GB (in RAM or paged "
                      "out), non-paged pool 1.4 GB (always in RAM), 379,749 handles; the box has "
                      "been up 84.5 days.", body)
        self.assertEqual(act.calls, [])
        s = self.rows(f"samples_{T0:%Y-%m-%d}.jsonl")
        self.assertEqual(s[-1]["kern"], kern)                       # in the sample on disk
        # a healthy minute records it too; a read that fails or raises costs nothing
        row, _, mail = self.run1(t, free=2000, now=T0 + timedelta(minutes=1),
                                 heartbeat=hb_at(T0 + timedelta(minutes=1)), kernel=lambda: dict(kern))
        self.assertEqual((row["kern"]["paged"], self.hurt(mail)), (5953, []))

        def boom():
            raise OSError("no psapi")
        for reader in (boom, lambda: None):
            row, _, mail = self.run1(t, free=2000, now=T0 + timedelta(minutes=2),
                                     heartbeat=hb_at(T0 + timedelta(minutes=2)), kernel=reader)
            self.assertNotIn("kern", row)
            self.assertNotIn("err", row)

    def test_the_report_splits_young_bots_and_prints_the_kernel(self):
        t = box(*sessions(700))
        t[179164]["ct"] = (T0 - timedelta(minutes=1)).timestamp()
        for i in range(12):          # a bot's first 12 minutes without a heartbeat
            k = {"paged": 5000 + 10 * i, "nonpaged": 1400, "handles": 300000 + 100 * i,
                 "threads": 20000, "procs": 600, "up_d": 84.0}
            self.run1(t, free=300, now=T0 + timedelta(minutes=i), heartbeat=hb_at(T0 - timedelta(hours=1)),
                      kernel=lambda k=k: dict(k), mail=FakeMail())
        out = []
        self.assertEqual(M.report(days=1, end=T0 + timedelta(minutes=20), out=out.append), 0)
        text = "\n".join(out)
        # 5+ min from its start with no heartbeat at minutes 4..11 = 8 runs; under the young
        # bot's 10 min at minutes 4..8 = 5; the email goes at minute 9 (10 min from its start)
        self.assertIn("IMM heartbeat 5+ min old: 8 runs (8 with free RAM under 1024 MB); bot-hurt emails 1", text)
        self.assertIn("of those, 5 were a bot under 20 min from its start (judged at 10 min, not a stall)", text)
        self.assertIn("Windows itself: paged pool 4.9 GB -> 5.0 GB, non-paged 1.4 GB -> 1.4 GB, "
                      "handles 300,000 -> 301,100 (first -> last run); the box has been up 84 days", text)

    def test_a_new_stall_inside_the_hour_waits_then_emails(self):
        t = box(*sessions(700))
        _, _, mail = self.run1(t, free=300, heartbeat=hb_at(T0 - timedelta(minutes=6)))
        self.assertEqual(len(self.hurt(mail)), 1)
        # recovered at T0+10, stalled again from T0+20
        row, _, mail = self.run1(t, free=300, now=T0 + timedelta(minutes=10), heartbeat=hb_at(T0 + timedelta(minutes=10)))
        self.assertNotIn("hurt", row)
        row, _, mail = self.run1(t, free=300, now=T0 + timedelta(minutes=30), heartbeat=hb_at(T0 + timedelta(minutes=20)))
        self.assertEqual(self.hurt(mail), [])
        self.assertIn("at most one an hour", row["hurt"]["sent"])
        row, _, mail = self.run1(t, free=300, now=T0 + timedelta(minutes=61), heartbeat=hb_at(T0 + timedelta(minutes=20)))
        self.assertEqual(len(self.hurt(mail)), 1)
        self.assertEqual(row["hurt"]["stall_min"], 41.0)

    def test_a_failed_send_is_tried_again_next_minute(self):
        t = box(*sessions(700))
        quiet = T0 - timedelta(minutes=6)
        _, _, mail = self.run1(t, free=300, heartbeat=hb_at(quiet), mail=FakeMail(rc=1))
        self.assertEqual(len(self.hurt(mail)), 1)
        _, _, mail = self.run1(t, free=300, now=T0 + timedelta(minutes=1), heartbeat=hb_at(quiet))
        self.assertEqual(len(self.hurt(mail)), 1)

    def test_its_off_switches_and_modes(self):
        quiet = hb_at(T0 - timedelta(minutes=8))
        with open(os.path.join(self.tmp, "HURT_OFF"), "w") as fh:
            fh.write("x")
        row, _, mail = self.run1(box(), free=300, heartbeat=quiet)
        self.assertEqual(self.hurt(mail), [])
        self.assertEqual(row["imm_stall_s"], 480.0)                 # still measured
        os.remove(os.path.join(self.tmp, "HURT_OFF"))
        with mock.patch.dict(os.environ, {"MEMGUARD_HURT_MIN": "0"}):
            _, _, mail = self.run1(box(), free=300, heartbeat=quiet)
        self.assertEqual(self.hurt(mail), [])
        with open(os.path.join(self.tmp, "OFF"), "w") as fh:     # the whole guard off
            fh.write("x")
        _, _, mail = self.run1(box(), free=300, heartbeat=quiet)
        self.assertEqual(self.hurt(mail), [])
        os.remove(os.path.join(self.tmp, "OFF"))
        row, _, mail = self.run1(box(), free=300, heartbeat=quiet, dry_run=True)
        self.assertEqual((self.hurt(mail), row["hurt"]["sent"]), ([], "would email"))
        _, act, mail = self.run1(box(), free=300, heartbeat=quiet, mode="armed")
        self.assertEqual((len(self.hurt(mail)), act.calls), (1, []))

    def test_no_imm_or_no_heartbeat_reads_nothing(self):
        t = box()
        del t[179164]
        row, _, mail = self.run1(t, free=200, heartbeat=hb_at(T0 - timedelta(hours=2)))
        self.assertNotIn("imm_stall_s", row)
        row, _, mail = self.run1(box(), free=200, heartbeat=lambda: None)
        self.assertNotIn("imm_stall_s", row)
        self.assertEqual(self.hurt(mail), [])

    def test_the_real_heartbeat_reader(self):
        p = os.path.join(self.tmp, "status.json")
        with mock.patch.object(M, "IMM_STATUS", p):
            self.assertIsNone(M.read_imm_heartbeat())                     # no file
            with open(p, "w") as fh:
                json.dump({"updated_at": "2026-12-09T12:14:26Z"}, fh)
            self.assertEqual(M.read_imm_heartbeat(),
                             datetime(2026, 12, 9, 12, 14, 26, tzinfo=timezone.utc).timestamp())
            with open(p, "w") as fh:
                fh.write("{broken")
            self.assertIsNone(M.read_imm_heartbeat())

    def test_the_report_counts_stalls_and_the_claude_app(self):
        for i in range(10):
            self.run1(box(*sessions(700, 600)), free=300, now=T0 + timedelta(minutes=i),
                      heartbeat=hb_at(T0 - timedelta(minutes=2)), mail=FakeMail())
        out = []
        self.assertEqual(M.report(days=1, end=T0 + timedelta(minutes=20), out=out.append), 0)
        text = "\n".join(out)
        self.assertIn("Claude app (claude.exe): median 5 processes", text)
        self.assertIn("IMM heartbeat 5+ min old: 7 runs (7 with free RAM under 1024 MB); bot-hurt emails 1", text)


class TestArmed(Base):
    def test_stops_the_job_children_first_and_emails(self):
        t = box(py(500, 160192, "replay.py", 3000, ct=2000), py(501, 500, "-c", 2000, ct=2001))
        row, act, mail = self.run1(t, free=mem(300, 2900), mode="armed")
        self.assertEqual(act.calls, [("stop", 501), ("stop", 500)])
        self.assertEqual(row["acts"][0]["act"], "stop")
        self.assertTrue(row["acts"][0]["ok"])
        self.assertEqual(row["free_after_mb"], 2900)
        subjects = [s for s, _ in mail.sent]
        self.assertTrue(any(s.startswith("Memory guard stopped replay.py (4.9 GB)") for s in subjects), subjects)
        self.assertTrue(any("ARMED" in s for s in subjects), subjects)      # the announcement
        body = [b for s, b in mail.sent if s.startswith("Memory guard stopped")][0]
        self.assertIn("pid 500", body)
        self.assertIn("The IMM (pid 179164)", body)
        line = self.rows()[0]
        self.assertEqual((line["act"], line["ok"], line["members"]), ("stop", True, [500, 501]))

    def test_demotes_once(self):
        t = box(py(500, 160192, "mid.py", 2500))
        row, act, _ = self.run1(t, free=300, mode="armed")
        self.assertEqual(act.calls, [("demote", 500)])
        row2, act2, _ = self.run1(t, free=300, mode="armed", now=T0 + timedelta(minutes=1))
        self.assertEqual(act2.calls, [])
        self.assertEqual(row2["acts"], [])

    def test_a_second_stop_waits_for_free_ram_to_be_read_again(self):
        t = box(py(500, 160192, "huge.py", 9000), py(501, 160192, "big.py", 5000))
        row, act, _ = self.run1(t, free=mem(200, 3000, 3000), mode="armed")
        self.assertEqual(act.calls, [("stop", 500)])
        self.assertEqual([a["act"] for a in row["acts"]], ["stop", "stop_skipped"])
        t2 = box(py(500, 160192, "huge.py", 9000), py(501, 160192, "big.py", 5000))
        row, act, _ = self.run1(t2, free=mem(200, 600, 900), mode="armed",
                                now=T0 + timedelta(minutes=5))
        self.assertEqual(act.calls, [("stop", 500), ("stop", 501)])

    def test_a_failed_stop_demotes_what_is_left_and_says_so(self):
        t = box(py(500, 160192, "huge.py", 9000))
        row, act, mail = self.run1(t, free=300, mode="armed", act=FakeAct(stop_ok=False))
        self.assertEqual(act.calls, [("stop", 500), ("demote", 500)])
        self.assertFalse(row["acts"][0]["ok"])
        body = [b for s, b in mail.sent if s.startswith("Memory guard stopped")][0]
        self.assertIn("NOT fully stopped", body)

    def test_the_off_file(self):
        open(os.path.join(self.tmp, "OFF"), "w").close()
        t = box(py(500, 160192, "huge.py", 9000))
        row, act, mail = self.run1(t, free=100, mode="armed")
        self.assertEqual((row["mode"], act.calls), ("off", []))
        self.assertEqual([a["act"] for a in row["acts"]], ["would_stop"])
        self.assertEqual([s for s, _ in mail.sent], ["Memory guard is OFF"])
        os.remove(os.path.join(self.tmp, "OFF"))
        row, act, mail = self.run1(t, free=100, mode="armed", now=T0 + timedelta(minutes=1))
        self.assertEqual(act.calls, [("stop", 500)])

    def test_a_broken_state_file_is_not_fatal(self):
        with open(os.path.join(self.tmp, "state.json"), "w", encoding="utf-8") as fh:
            json.dump({"demoted": {"bad": "x", "500:abc": "y", "7": "z"}, "would": "nonsense"}, fh)
        row, act, _ = self.run1(box(py(500, 160192, "mid.py", 2500)), free=300, mode="armed")
        self.assertEqual(act.calls, [("demote", 500)])
        with open(os.path.join(self.tmp, "state.json"), "w", encoding="utf-8") as fh:
            fh.write("{not json")
        row, act, _ = self.run1(box(py(501, 160192, "mid.py", 2500)), free=300, mode="armed",
                                now=T0 + timedelta(minutes=1))
        self.assertEqual(act.calls, [("demote", 501)])

    def test_the_daily_email_cap(self):
        st = {}
        mail = FakeMail()
        for i in range(M.MAX_EMAILS_PER_DAY + 3):
            M._email(st, T0, mail, f"s{i}", "b")
        self.assertEqual(len(mail.sent), M.MAX_EMAILS_PER_DAY)
        self.assertEqual(M._email(st, T0 + timedelta(days=1), mail, "next day", "b"), 0)

    def test_a_failed_announcement_is_tried_again(self):
        t = box()
        _, _, mail = self.run1(t, free=3000, mail=FakeMail(rc=1))
        _, _, mail2 = self.run1(t, free=3000, now=T0 + timedelta(minutes=1))
        _, _, mail3 = self.run1(t, free=3000, now=T0 + timedelta(minutes=2))
        self.assertEqual((len(mail.sent), len(mail2.sent), len(mail3.sent)), (1, 1, 0))


class TestFailures(Base):
    def test_failed_reads_email_once_after_the_streak_and_reset(self):
        def boom():
            raise OSError("read failed")
        mail = FakeMail()
        for i in range(M.FAIL_ALERT_RUNS + 2):
            row = M.run_once(now=T0 + timedelta(minutes=i), snapshot=boom, memory=mem(500),
                             actuator=FakeAct(), sender=mail, own_pid=1)
            self.assertIn("read failed", row["err"])
        self.assertEqual(len(mail.sent), 1)
        self.assertIn(f"{M.FAIL_ALERT_RUNS} failed runs in a row", mail.sent[0][0])
        self.run1(box(), free=3000, now=T0 + timedelta(hours=1), mail=FakeMail())
        st = M.load_state()
        self.assertEqual((st["fail_run"], st["fail_alerted"]), (0, False))
        samples = self.rows(f"samples_{T0:%Y-%m-%d}.jsonl")
        self.assertEqual(sum(1 for s in samples if s.get("err")), M.FAIL_ALERT_RUNS + 2)

    def test_main_exit_codes(self):
        with mock.patch.object(M, "run_once", return_value={"at": "x", "mode": "watch", "err": "e"}), \
                mock.patch.object(M, "prune_daily"), mock.patch.object(M, "raise_own_priority"), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(M.main(["run"]), 3)
        with mock.patch.object(M, "run_once", side_effect=RuntimeError("x")), \
                mock.patch.object(M, "raise_own_priority"), redirect_stdout(io.StringIO()), \
                mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(M.main(["run"]), 4)


class TestPrune(Base):
    def make(self, name, rows=2):
        with open(os.path.join(self.tmp, name), "w", encoding="utf-8") as fh:
            for i in range(rows):
                fh.write(json.dumps({"at": f"2026-10-01T00:0{i}:00Z"}) + "\n")

    def test_only_old_sample_files_go_each_recorded_first(self):
        for n in ("samples_2026-10-01.jsonl", "samples_2026-11-09.jsonl", "samples_2026-12-08.jsonl",
                  "actions.jsonl", "notes.txt"):
            self.make(n)
        out = M.prune(now=T0)
        self.assertEqual([r["file"] for r in out], ["samples_2026-10-01.jsonl"])
        self.assertEqual(sorted(os.listdir(self.tmp)),
                         ["actions.jsonl", "notes.txt", "pruned.jsonl", "samples_2026-11-09.jsonl",
                          "samples_2026-12-08.jsonl"])
        rec = self.rows("pruned.jsonl")[0]
        self.assertEqual((rec["file"], rec["rows"], rec["keep_days"]), ("samples_2026-10-01.jsonl", 2, 30))

    def test_dry_run_and_the_keep_setting(self):
        self.make("samples_2026-10-01.jsonl")
        self.assertTrue(M.prune(now=T0, dry_run=True)[0]["dry"])
        self.assertIn("samples_2026-10-01.jsonl", os.listdir(self.tmp))
        with mock.patch.dict(os.environ, {"MEMGUARD_KEEP_DAYS": "0"}):
            self.assertEqual(M.prune(now=T0), [])
        with mock.patch.dict(os.environ, {"MEMGUARD_KEEP_DAYS": "3"}):
            self.assertEqual(M.keep_days(), 7)
        self.assertEqual(os.listdir(self.tmp), ["samples_2026-10-01.jsonl"])

    def test_once_a_day(self):
        self.make("samples_2026-10-01.jsonl")
        M.prune_daily(now=T0)
        self.make("samples_2026-10-02.jsonl")
        M.prune_daily(now=T0 + timedelta(hours=3))
        self.assertIn("samples_2026-10-02.jsonl", os.listdir(self.tmp))
        M.prune_daily(now=T0 + timedelta(days=1))
        self.assertNotIn("samples_2026-10-02.jsonl", os.listdir(self.tmp))


class TestReport(WatchBase):
    def test_report_and_what_if(self):
        # an evening like 12/08: a 9.2 GB replay while free RAM sat at 76-700 MB
        for i in range(30):
            t = box(py(500, 160192, "replay.py", 9200 if i >= 10 else 2000, ct=5000),
                    py(501, 160192, "-m unittest", 900, ct=5001))
            self.run1(t, free=300 if i >= 10 else 1500, now=T0 + timedelta(minutes=i), mail=FakeMail())
        jobs = M.job_table(M.load_rows(1, end=T0 + timedelta(minutes=40)))
        self.assertEqual([(e["scr"], e["priv"], e["n"]) for e in jobs],
                         [("replay.py", 9200.0, 30), ("-m unittest", 900.0, 30)])
        self.assertEqual(M.what_if(jobs, 1024, 2048, 4096), (0, 1))
        self.assertEqual(M.what_if(jobs, 256, 2048, 4096), (0, 0))
        self.assertEqual(M.what_if(jobs, 1024, 2048, 10240), (1, 0))
        out = []
        self.assertEqual(M.report(days=1, end=T0 + timedelta(minutes=40), out=out.append), 0)
        text = "\n".join(out)
        self.assertIn("30 runs", text)
        self.assertIn("replay.py", text)
        self.assertIn("free < 1024 MB", text)
        self.assertIn("2/4 GB: 0/1", text)

    def test_no_samples(self):
        out = []
        self.assertEqual(M.report(days=7, end=T0, out=out.append), 1)

    def test_report_by_email_with_a_note(self):
        self.run1(box(py(500, 160192, "replay.py", 3000)), free=600, mail=FakeMail())
        note = os.path.join(self.tmp, "note.txt")
        with open(note, "w", encoding="utf-8") as fh:
            fh.write("Switched on: free < 768 MB, demote > 2 GB, stop > 5 GB.\n")
        sent = []
        with mock.patch.object(M, "send_email", side_effect=lambda s, b: sent.append((s, b)) or 0), \
                mock.patch.object(M, "utc_now", return_value=T0 + timedelta(minutes=5)), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(M.main(["report", "--days", "1"]), 0)
            self.assertEqual(sent, [])                          # no --email: printed only
            self.assertIn("replay.py", out.getvalue())
            self.assertEqual(M.main(["report", "--days", "1", "--email", "--note-file", note,
                                     "--subject", "Memory guard: switched on"]), 0)
            self.assertEqual(M.main(["report", "--days", "1", "--email"]), 0)
        self.assertEqual(sent[0][0], "Memory guard: switched on")
        self.assertTrue(sent[0][1].startswith("Switched on: free < 768 MB"))
        self.assertIn("MEMORY GUARD", sent[0][1])
        self.assertEqual(sent[1][0], "Memory guard: 1-day measurement (watch mode)")
        self.assertTrue(sent[1][1].startswith("MEMORY GUARD"))
        with mock.patch.object(M, "send_email", return_value=1), \
                mock.patch.object(M, "utc_now", return_value=T0 + timedelta(minutes=5)), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(M.main(["report", "--days", "1", "--email"]), 5)


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TestRealSnapshot(unittest.TestCase):
    def test_reads_this_process_like_psutil(self):
        import psutil
        snap = M.take_snapshot()
        me = snap[os.getpid()]
        p = psutil.Process()
        self.assertEqual(me["name"], p.name().lower())
        self.assertEqual(me["ppid"], p.ppid())
        self.assertLess(abs(me["ct"] - p.create_time()), 0.5)
        self.assertGreater(me["priv"], 1.0)
        self.assertGreater(len(snap), 20)
        self.assertIn(M.classify(os.getpid(), snap),
                      ("session", "app", "cli", "task", "user", "orphan", "system"))


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TestRealKernel(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_the_real_read_of_what_windows_holds(self):
        k = M.read_kernel()
        self.assertIsNotNone(k)
        self.assertEqual(sorted(k), ["handles", "nonpaged", "paged", "procs", "threads", "up_d"])
        self.assertGreater(k["paged"], 50)           # MB: any running Windows holds this much
        self.assertGreater(k["nonpaged"], 50)
        self.assertLess(k["paged"] + k["nonpaged"], 256 * 1024)
        self.assertGreater(k["handles"], 1000)
        self.assertGreater(k["threads"], k["procs"])
        self.assertGreaterEqual(k["up_d"], 0.0)
        json.dumps(k)                                # goes into the sample row as it is


class TestRealActuator(unittest.TestCase):
    """Demotes and stops a sleeping Python child that this test starts itself."""

    def test_demote_then_stop_own_child(self):
        import ctypes
        import psutil
        from ctypes import wintypes
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        try:
            p = psutil.Process(child.pid)
            ct = p.create_time()
            act = M.WinActuator()
            ok, detail = act.demote(child.pid, ct)
            self.assertTrue(ok, detail)
            self.assertEqual(p.nice(), psutil.IDLE_PRIORITY_CLASS)
            self.assertEqual(p.ionice(), psutil.IOPRIO_VERYLOW)
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.GetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                  wintypes.DWORD]
            k32.GetProcessInformation.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            h = k32.OpenProcess(0x0400, False, child.pid)        # PROCESS_QUERY_INFORMATION
            v = wintypes.ULONG(9)
            try:
                self.assertTrue(k32.GetProcessInformation(h, 0, ctypes.byref(v), 4))
            finally:
                k32.CloseHandle(h)
            self.assertEqual(v.value, 1)
            ok, detail = act.stop(child.pid, ct + 30.0)          # another process now: left alone
            self.assertIn("left alone", detail)
            self.assertIsNone(child.poll())
            ok, detail = act.demote(child.pid, ct + 30.0)
            self.assertFalse(ok)
            ok, detail = act.stop(child.pid, ct)
            self.assertTrue(ok, detail)
            self.assertIsNotNone(child.wait(timeout=10))
            self.assertEqual(act.stop(child.pid, ct), (True, "already gone"))
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
