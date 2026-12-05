"""imm_size_steps.py tests -- SIZE STEPS (P4; Jack 2026-12-03, "build P2, 4, 6": "You set a
ceiling per family. The bot steps toward it by x1.5 only while the change registry's 7-day
readout of the last step is positive, and steps back when it isn't"). Every test runs on a temp
status and review folder (configure() points imm_review there); nothing reads or writes the live
tree. The bot's half (size_step_mult) is tested in test_incentive_mm.TestSizeSteps."""
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()

import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from contextlib import redirect_stdout  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from unittest import mock  # noqa: E402

import imm_review as rv  # noqa: E402
import imm_size_steps as ss  # noqa: E402

T0 = datetime(2026, 12, 5, 9, 40, tzinfo=timezone.utc)      # Sat 04:40 ET, the review runner's hour
FAM = "Rotten Tomatoes"
RK0 = "step:rotten-tomatoes@2026-12-05T09:40Z"


class SizeStepTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.status = os.path.join(self.root, "run-logs", "incentive-mm")
        self.review = os.path.join(self.status, "daily_review")
        os.makedirs(self.status)
        rv.configure(status_dir=self.status, review_dir=self.review, repo=self.root)
        self.addCleanup(rv.configure)
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        for k in ("IMM_SIZE_CEILINGS_FILE", "IMM_SIZE_STEPS_FILE"):
            os.environ.pop(k, None)

    # ---- helpers
    def ceilings(self, table):
        with open(os.path.join(self.status, "size_ceilings.json"), "w", encoding="utf-8") as f:
            json.dump({"ceilings": table}, f)

    def fam(self, key=FAM):
        return ss.load_steps()["families"].get(key)

    def ops(self):
        p = rv.registry_path()
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            return [json.loads(x) for x in f]

    def readout(self, key, net, complete=True, day="2026-12-13"):
        """What collect writes when the step's 7 days are in (sec_registry)."""
        rv.registry_append({"op": "readout", "keys": [key], "group": key, "horizon": 7, "day": day,
                            "result": {"complete": complete, "after_days": 7 if complete else 4,
                                       "delta": {"net": net}, "call": "better" if net > 0 else "worse"}})

    # ---- the rule
    def test_no_ceiling_nothing_steps(self):
        self.assertEqual(ss.run(now=T0), ["no family has a size ceiling (size_ceilings.json): nothing to step"])
        self.assertFalse(os.path.exists(ss.steps_path()))
        self.assertEqual(self.ops(), [])
        # a ceiling of 1 or under, not a number, or an event ceiling alone: none
        self.ceilings({FAM: {"size": 1.0}, "KXRT": {"size": "x2"}, "Econ & rates": {"event": 3000}})
        self.assertEqual(ss.load_ceilings(), {})

    def test_the_first_step_is_x15_and_registered(self):
        self.ceilings({FAM: {"size": 2.25}})
        out = ss.run(now=T0)
        e = self.fam()
        self.assertEqual((e["mult"], e["key"]), (1.5, RK0))
        self.assertEqual([h["dir"] for h in e["history"]], ["up"])
        self.assertIn(f"{FAM}: x1 -> x1.5 (up: first step: the ceiling is set) [{RK0}]", out)
        reg = self.ops()
        self.assertEqual([o["op"] for o in reg], ["register", "live"])
        self.assertEqual((reg[0]["key"], reg[0]["kind"], reg[0]["scope"]["families"], reg[0]["registered"]),
                         (RK0, "size_step", [FAM], "2026-12-05"))
        st = rv.registry_state()
        self.assertAlmostEqual(st[RK0]["live_at"], T0.timestamp(), places=0)
        self.assertEqual(rv._split_day(st[RK0]).isoformat(), "2026-12-05")
        self.assertEqual(st[RK0]["scope"], {"families": [FAM], "basis": "the size step's family"})

    def test_it_waits_for_the_readout_then_steps_on_a_positive_one(self):
        self.ceilings({FAM: {"size": 3.0}})
        ss.run(now=T0)
        out = ss.run(now=T0 + timedelta(days=1))
        self.assertEqual(self.fam()["mult"], 1.5)
        self.assertIn(f"{FAM}: x1.5, the step's 7-day readout is due after 2026-12-12 [{RK0}]", out)
        self.assertEqual(len(self.ops()), 2)                         # waiting registers nothing
        self.readout(RK0, 12.5)
        ss.run(now=T0 + timedelta(days=8))
        e = self.fam()
        self.assertEqual(e["mult"], 2.25)
        self.assertTrue(e["history"][0]["read"]["positive"])
        self.assertIn("net +$12.50/day after vs before, positive (better)", e["history"][1]["why"])
        # positive again: x3 is the ceiling, not x3.375
        self.readout(e["key"], 3.0, day="2026-12-21")
        ss.run(now=T0 + timedelta(days=16))
        self.assertEqual(self.fam()["mult"], 3.0)
        # ...and at the ceiling it stays
        self.readout(self.fam()["key"], 1.0, day="2026-12-29")
        out = ss.run(now=T0 + timedelta(days=24))
        self.assertEqual(self.fam()["mult"], 3.0)
        self.assertIn(f"{FAM}: at its ceiling x3", out)
        self.assertEqual([h["dir"] for h in self.fam()["history"]], ["up", "up", "up"])

    def test_a_readout_not_positive_steps_back_and_holds_until_rearm(self):
        self.ceilings({FAM: {"size": 2.25}})
        ss.run(now=T0)
        self.readout(RK0, -4.0)
        ss.run(now=T0 + timedelta(days=8))
        e = self.fam()
        self.assertEqual((e["mult"], e["hold"], e["history"][-1]["dir"]), (1.0, "2026-12-13", "back"))
        self.assertIn("net -$4.00/day after vs before, not positive (worse)", e["history"][-1]["why"])
        self.assertFalse(e["history"][0]["read"]["positive"])
        # the step back is a change too: registered, read out at 7 days
        self.assertEqual([o["op"] for o in self.ops() if o["op"] in ("register", "live")],
                         ["register", "live", "register", "live"])
        out = ss.run(now=T0 + timedelta(days=9))
        self.assertEqual(self.fam()["mult"], 1.0)
        self.assertIn(f"{FAM}: held at x1 since 2026-12-13 (a step back); `rearm` to step again", out)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(ss.cmd_rearm(FAM), 0)
        ss.run(now=T0 + timedelta(days=10))
        self.assertEqual(self.fam()["mult"], 1.5)

    def test_an_incomplete_window_is_not_positive(self):
        self.ceilings({FAM: {"size": 2.25}})
        ss.run(now=T0)
        self.readout(RK0, 9.0, complete=False)
        ss.run(now=T0 + timedelta(days=8))
        e = self.fam()
        self.assertEqual((e["mult"], e["history"][-1]["dir"]), (1.0, "back"))
        self.assertIn("the window was not complete (4 of 7 days after)", e["history"][-1]["why"])

    def test_a_lowered_ceiling_takes_the_step_down_and_a_removed_one_drops_it(self):
        self.ceilings({FAM: {"size": 3.0}})
        ss.run(now=T0)
        self.readout(RK0, 5.0)
        ss.run(now=T0 + timedelta(days=8))
        self.assertEqual(self.fam()["mult"], 2.25)
        self.ceilings({FAM: {"size": 1.5}})
        ss.run(now=T0 + timedelta(days=9))
        e = self.fam()
        self.assertEqual((e["mult"], e["history"][-1]["dir"]), (1.5, "down"))
        out = ss.run(now=T0 + timedelta(days=10))
        self.assertIn(f"{FAM}: at its ceiling x1.5", out)
        self.ceilings({})
        out = ss.run(now=T0 + timedelta(days=11))
        self.assertIsNone(self.fam())
        self.assertIn(f"{FAM}: no ceiling any more -> step x1.5 dropped (the bot rests it at x1)", out)

    def test_a_series_key_and_a_dry_pass(self):
        self.ceilings({"KXRT": {"size": 2.25}})
        out = ss.run(dry=True, now=T0)
        self.assertIn("KXRT: x1 -> x1.5 (up: first step: the ceiling is set) [step:kxrt@2026-12-05T09:40Z]", out)
        self.assertFalse(os.path.exists(ss.steps_path()))
        self.assertEqual(self.ops(), [])
        ss.run(now=T0)
        self.assertEqual(self.ops()[0]["scope"], {"series": ["KXRT"], "basis": "the size step's series"})
        self.assertEqual(self.fam("KXRT")["mult"], 1.5)

    def test_the_files_follow_the_bot_env(self):
        os.environ["IMM_SIZE_CEILINGS_FILE"] = os.path.join(self.root, "c.json")
        os.environ["IMM_SIZE_STEPS_FILE"] = os.path.join(self.root, "s.json")
        with open(os.environ["IMM_SIZE_CEILINGS_FILE"], "w", encoding="utf-8") as f:
            json.dump({"ceilings": {FAM: {"size": 2.25}}}, f)
        ss.run(now=T0)
        with open(os.environ["IMM_SIZE_STEPS_FILE"], encoding="utf-8") as f:
            self.assertEqual(json.load(f)["families"][FAM]["mult"], 1.5)
        self.assertFalse(os.path.exists(os.path.join(self.status, "size_steps.json")))

    def test_show_and_rearm_from_the_command_line(self):
        self.ceilings({FAM: {"size": 2.25}})
        ss.run(now=T0)
        os.environ["IMM_STATUS_DIR"] = self.status
        os.environ["IMM_REVIEW_DIR"] = self.review
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(ss.main(["show"]), 0)
            self.assertEqual(ss.main(["rearm", FAM]), 1)             # not held
        txt = buf.getvalue()
        self.assertIn(f"{FAM}: ceiling x2.25, step x1.5", txt)
        self.assertIn("first step: the ceiling is set", txt)
        self.assertIn(f"{FAM}: not held", txt)


if __name__ == "__main__":
    unittest.main()


class TestLandingReviewFailClosed(unittest.TestCase):
    """The 12/04 landing review: a ceilings or steps file that will not read
    steps nothing and saves nothing (exit 1, which the review runner alerts),
    and IMM_SIZE_STEPS=0 -- here or in the bot's launcher -- takes no step."""
    REAL = staticmethod(ss.steps_off)

    def setUp(self):
        import tempfile
        import shutil
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.ceil = os.path.join(self.d, "size_ceilings.json")
        self.steps = os.path.join(self.d, "size_steps.json")
        for p in (mock.patch.object(ss, "ceilings_path", lambda: self.ceil),
                  mock.patch.object(ss, "steps_path", lambda: self.steps),
                  mock.patch.object(ss.rv, "configure", lambda *a, **k: None),
                  mock.patch.object(ss, "steps_off", lambda: None)):
            p.start()
            self.addCleanup(p.stop)

    def _write(self, p, raw):
        with open(p, "w", encoding="utf-8") as f:
            f.write(raw)

    def test_a_broken_file_exits_1_and_saves_nothing(self):
        for which, bad in ((self.ceil, "{not json"), (self.ceil, '{"ceilings": [1]}'),
                           (self.steps, "[1]"), (self.steps, '{"families": 5}')):
            self._write(self.ceil, '{"ceilings": {"Rotten Tomatoes": {"size": 2.25}}}')
            if os.path.exists(self.steps):
                os.remove(self.steps)
            self._write(which, bad)
            out = io.StringIO()
            with mock.patch.object(ss, "save_steps", mock.Mock()) as save, \
                    mock.patch.object(ss, "register", mock.Mock()) as reg, redirect_stdout(out):
                self.assertEqual(ss.main(["run"]), 1, (which, bad))
            save.assert_not_called()
            reg.assert_not_called()
            self.assertIn("nothing stepped, nothing saved", out.getvalue())

    def test_a_malformed_entry_registers_nothing(self):
        # r3 2026-12-05: one bad entry stopped the pass after the keys before
        # it were registered "live" -- steps the file never got
        self._write(self.ceil, '{"ceilings": {"A fam": {"size": 2.25}, "B fam": {"size": 2.25}}}')
        for bad in ('{"families": {"B fam": 5}}', '{"families": {"B fam": {"history": "x"}}}',
                    '{"families": {"B fam": {"history": [5]}}}',
                    '{"families": {"B fam": {"mult": 1.5, "history": [{"to": 1.5}]}}}',
                    '{"families": {"B fam": {"mult": 1.5, "history": [{"at": "soon"}]}}}'):
            self._write(self.steps, bad)
            out = io.StringIO()
            with mock.patch.object(ss, "save_steps", mock.Mock()) as save, \
                    mock.patch.object(ss.rv, "registry_append", mock.Mock()) as reg, \
                    mock.patch.object(ss.rv, "registry_state", lambda *a, **k: {}), \
                    redirect_stdout(out):
                self.assertEqual(ss.main(["run"]), 1, bad)
            save.assert_not_called()
            reg.assert_not_called()

    def test_moves_are_registered_only_after_the_save(self):
        self._write(self.ceil, '{"ceilings": {"A fam": {"size": 2.25}, "B fam": {"size": 2.25}}}')
        order = []
        with mock.patch.object(ss, "save_steps", lambda d: order.append("save")), \
                mock.patch.object(ss.rv, "registry_append", lambda row: order.append(row["op"])), \
                mock.patch.object(ss.rv, "registry_state", lambda *a, **k: {}), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(ss.main(["run"]), 0)
        self.assertEqual(order, ["save", "register", "live", "register", "live"])

        def fail(d):
            raise PermissionError("the bot holds it")
        order.clear()
        with mock.patch.object(ss, "save_steps", fail), \
                mock.patch.object(ss.rv, "registry_append", lambda row: order.append(row["op"])), \
                mock.patch.object(ss.rv, "registry_state", lambda *a, **k: {}), \
                redirect_stdout(io.StringIO()):
            with self.assertRaises(PermissionError):
                ss.run()
        self.assertEqual(order, [])                     # nothing registered for a step not saved

    def test_the_switch_off_takes_no_step(self):
        out = io.StringIO()
        with mock.patch.object(ss, "steps_off", lambda: "IMM_SIZE_STEPS=0 in the bot's launcher"), \
                mock.patch.object(ss, "run", mock.Mock()) as run, redirect_stdout(out):
            self.assertEqual(ss.main(["run"]), 0)
        run.assert_not_called()
        self.assertIn("no step taken", out.getvalue())

    def test_steps_off_reads_this_env_then_the_launcher(self):
        import imm_launcher_env
        real = type(self).REAL
        with mock.patch.dict(os.environ, {"IMM_SIZE_STEPS": "0"}):
            self.assertEqual(real(), "IMM_SIZE_STEPS=0 here")
        with mock.patch.dict(os.environ, {}):
            os.environ.pop("IMM_SIZE_STEPS", None)
            with mock.patch.object(imm_launcher_env, "launcher_env",
                                   lambda *a, **k: {"IMM_SIZE_STEPS": "0"}):
                self.assertEqual(real(), "IMM_SIZE_STEPS=0 in the bot's launcher")
            with mock.patch.object(imm_launcher_env, "launcher_env", lambda *a, **k: {}):
                self.assertIsNone(real())
