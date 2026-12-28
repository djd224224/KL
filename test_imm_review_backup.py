"""Tests for imm_review_backup.py (review R-261124-20): the moat's BigQuery
backup. A fake stands in for BigQuery; every test builds a synthetic run-logs
tree in a temp dir. Nothing calls Google, reads or writes the live tree."""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import imm_review as rv
import imm_review_backup as bk


class FakeBQ:
    """The BQ wrapper's methods over in-memory tables (rows as BigQuery stores them)."""

    def __init__(self, problem: str = ""):
        self.tables = {}
        self.problem = problem
        self.loads = []

    def dataset_problem(self):
        return self.problem

    def exists(self, t):
        return t in self.tables

    def line_stats(self, t):
        rows = self.tables[t]
        return len(rows), max((r["line"] for r in rows), default=0)

    def line_at(self, t, n):
        return next((r["raw"] for r in self.tables[t] if r["line"] == n), None)

    def day_tail_start(self, t, day):
        return max((r["line"] for r in self.tables[t] if r.get("day") != day), default=0) + 1

    def move_tail(self, t, first, now):
        side = self.tables.setdefault(t + bk.REPLACED_SUFFIX, [])
        side.extend(dict(r, replaced=now) for r in self.tables[t] if r["line"] >= first)
        self.tables[t] = [r for r in self.tables[t] if r["line"] < first]

    def newest_shas(self):
        out = {}
        for r in self.tables["files"]:          # appended in time order: the last per path is the newest
            out[r["path"]] = r["sha256"]
        return out

    def day_shas(self):
        return {r["day"]: r["sha256"] for r in self.tables["day_archive"]}

    def load(self, t, rows, schema, truncate):
        rows = [json.loads(json.dumps(r)) for r in rows]
        self.loads.append((t, len(rows), truncate))
        if truncate or t not in self.tables:
            self.tables[t] = []
        self.tables[t].extend(rows)
        return len(rows)

    def count(self, t):
        return len(self.tables[t]) if t in self.tables else None

    def read_lines(self, t):
        return sorted((r["line"], r["raw"]) for r in self.tables[t])

    def read_newest_files(self):
        newest = {}
        for r in self.tables.get("files", []):
            newest[r["path"]] = r
        return list(newest.values())

    def read_days(self):
        return list(self.tables["day_archive"])


LEDGER = '{"op":"create","id":"R-1","day":"2026-11-24"}\n{"op":"seen","id":"R-1","day":"2026-11-25"}\n'


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.status = os.path.join(self.root, "run-logs", "incentive-mm")
        self.review = os.path.join(self.status, "daily_review")
        os.makedirs(os.path.join(self.status, "dashboard", "cache", "day_archive"))
        rv.configure(status_dir=self.status, review_dir=self.review, repo=self.root)
        self.env = mock.patch.dict(os.environ, {"IMM_REVIEW_BQ_DATASET": "imm_review_test"})
        self.env.start()
        self.bq = FakeBQ()
        self.write("daily_review/ledger.jsonl", LEDGER)
        self.write("daily_review/moat/family_daily.csv", "day,family,net\n2026-11-24,A,1\n")
        self.write("daily_review/2026-11-25/review.md", "# V\n")
        self.write("daily_review/archive_totals_cache.json", "{}")                 # a cache: skipped
        self.write("daily_review/uncommitted_backups/x.py", "print(1)\n")           # skipped
        self.write("program_history.jsonl", '{"date":"2026-11-25","series":"KXA","total_reward_raw":1}\n')
        self.write("dashboard/cache/day_archive/2026-11-24.json", '{"m":{}}')
        self.write("daily_review/config_store/ab.gz", bytes(range(256)))            # binary

    def tearDown(self):
        self.env.stop()
        rv.configure()
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, rel, data):
        p = os.path.join(self.status, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(data if isinstance(data, bytes) else data.encode("utf-8"))

    def run_(self):
        return bk.run(bq=self.bq)

    def test_first_run_copies_everything(self):
        st = self.run_()
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["added"]["lines"]["ledger_lines"], 2)
        self.assertEqual(st["added"]["lines"]["program_history_lines"], 1)
        self.assertEqual(st["added"]["lines"]["changes_lines"], 0)                # no file, no table: quiet
        self.assertEqual(st["added"]["files"], 3)                                 # family_daily, review.md, ab.gz
        self.assertEqual(st["added"]["days_changed"], 1)
        paths = {r["path"] for r in self.bq.tables["files"]}
        self.assertNotIn("daily_review/ledger.jsonl", paths)                       # a log: line by line instead
        self.assertNotIn("daily_review/archive_totals_cache.json", paths)
        row = self.bq.tables["ledger_lines"][1]
        self.assertEqual((row["line"], row["op"], row["id"], row["day"]), (2, "seen", "R-1", "2026-11-25"))
        self.assertEqual(self.bq.tables["program_history_lines"][0]["id"], "KXA")
        state = rv._load_json(os.path.join(self.review, bk.STATE_NAME))
        self.assertTrue(state["ok"])
        self.assertEqual(state["totals"]["ledger_lines"], 2)

    def test_a_second_run_adds_only_what_changed(self):
        self.run_()
        st = self.run_()
        self.assertEqual((sum(st["added"]["lines"].values()), st["added"]["files"], st["added"]["days_changed"]),
                         (0, 0, 0))
        self.write("daily_review/ledger.jsonl", LEDGER + '{"op":"close","id":"R-1"}\n')
        self.write("daily_review/moat/family_daily.csv", "day,family,net\n2026-11-24,A,2\n")
        self.write("dashboard/cache/day_archive/2026-11-25.json", '{"m":{"a":1}}')
        st = self.run_()
        self.assertEqual((st["added"]["lines"]["ledger_lines"], st["added"]["files"], st["added"]["days_changed"]),
                         (1, 1, 1))
        self.assertEqual(len(self.bq.tables["day_archive"]), 2)                    # replaced as a whole set
        self.assertEqual(len(self.bq.tables["files"]), 4)                          # the old version stays

    def test_a_partial_last_line_waits(self):
        self.run_()
        self.write("daily_review/ledger.jsonl", LEDGER + '{"op":"cl')
        self.assertEqual(self.run_()["added"]["lines"]["ledger_lines"], 0)
        self.write("daily_review/ledger.jsonl", LEDGER + '{"op":"close"}\n')
        self.assertEqual(self.run_()["added"]["lines"]["ledger_lines"], 1)

    def test_a_truncated_or_rewritten_log_is_refused(self):
        self.run_()
        self.write("daily_review/ledger.jsonl", LEDGER.splitlines(True)[0])
        st = self.run_()
        self.assertFalse(st["ok"])
        self.assertIn("truncated or replaced", st["refused"][0])
        self.assertEqual(len(self.bq.tables["ledger_lines"]), 2)                   # the copy keeps every line
        self.write("daily_review/ledger.jsonl", LEDGER.splitlines(True)[0] + '{"op":"other"}\n')
        st = self.run_()
        self.assertIn("rewritten, not appended", st["refused"][0])
        os.remove(os.path.join(self.review, "ledger.jsonl"))
        self.assertIn("gone locally", self.run_()["refused"][0])

    # The program history's writer writes the newest UTC day's rows again on a
    # re-run (2026-12-27: a 20:53 ET run was copied, then the 07:53 run wrote
    # the day again and the backup refused the log; Jack 2026-12-28: "Yes").
    PH_OLD = '{"date":"2026-11-25","series":"KXA","n":1}\n{"date":"2026-11-25","series":"KXB","n":1}\n'

    def ph(self, *rows, run="2026-11-26T12:53:03+00:00"):
        # every row carries its run's time, as the writer's do: a day written again differs on every line
        return "".join(json.dumps({"date": d, "series": s, "n": n, "run_ts": run}, separators=(",", ":")) + "\n"
                       for d, s, n in rows)

    AGAIN = "2026-11-26T18:10:00+00:00"

    def ph_copy(self):
        return [(r["line"], r["raw"]) for r in sorted(self.bq.tables["program_history_lines"],
                                                      key=lambda r: r["line"])]

    def ph_file(self):
        with open(os.path.join(self.status, "program_history.jsonl"), "rb") as fh:
            return list(enumerate(fh.read().decode("utf-8").split("\n")[:-1], 1))

    def test_the_newest_day_written_again_replaces_that_day(self):
        first = self.ph(("2026-11-26", "KXA", 1), ("2026-11-26", "KXB", 1))
        self.write("program_history.jsonl", self.PH_OLD + first)
        self.run_()
        again = self.ph(("2026-11-26", "KXA", 2), ("2026-11-26", "KXB", 1), ("2026-11-26", "KXC", 5),
                        run=self.AGAIN)
        self.write("program_history.jsonl", self.PH_OLD + again)
        st = self.run_()
        self.assertTrue(st["ok"], st)
        self.assertEqual(st["refused"], [])
        self.assertEqual(st["added"]["lines"]["program_history_lines"], 3)
        self.assertEqual(len(st["replaced"]), 1)
        self.assertIn("2026-11-26 was written again: the copy's 2 line(s) for it (from line 3)", st["replaced"][0])
        self.assertEqual(self.ph_copy(), self.ph_file())                           # the copy is the file again
        side = self.bq.tables["program_history_lines" + bk.REPLACED_SUFFIX]
        self.assertEqual([(r["line"], r["raw"]) for r in side],                    # the old lines are kept
                         [(3, first.split("\n")[0]), (4, first.split("\n")[1])])
        self.assertTrue(all(r["replaced"] for r in side))
        self.assertTrue(bk.verify(bq=self.bq)["ok"])
        state = rv._load_json(os.path.join(self.review, bk.STATE_NAME))
        self.assertEqual(state["replaced"], st["replaced"])                        # on record, never silent
        # the next day appends as usual, and nothing more moves
        self.write("program_history.jsonl", self.PH_OLD + again + self.ph(("2026-11-27", "KXA", 2)))
        st = self.run_()
        self.assertEqual((st["ok"], st["replaced"], st["added"]["lines"]["program_history_lines"]), (True, [], 1))
        self.assertEqual(len(side), 2)

    def test_a_re_run_with_fewer_rows_replaces_the_day_too(self):
        self.write("program_history.jsonl", self.PH_OLD + self.ph(("2026-11-26", "KXA", 1), ("2026-11-26", "KXB", 1)))
        self.run_()
        self.write("program_history.jsonl", self.PH_OLD + self.ph(("2026-11-26", "KXA", 9), run=self.AGAIN))   # shorter
        st = self.run_()
        self.assertTrue(st["ok"], st)
        self.assertEqual(self.ph_copy(), self.ph_file())
        self.assertEqual(len(self.bq.tables["program_history_lines" + bk.REPLACED_SUFFIX]), 2)

    def test_a_first_day_written_again_replaces_the_whole_copy(self):
        self.write("program_history.jsonl", self.ph(("2026-11-26", "KXA", 1)))
        self.run_()
        self.write("program_history.jsonl", self.ph(("2026-11-26", "KXA", 1), run=self.AGAIN))   # only the time moved
        st = self.run_()
        self.assertTrue(st["ok"], st)
        self.assertIn("(from line 1)", st["replaced"][0])
        self.assertEqual(self.ph_copy(), self.ph_file())

    def test_a_rewrite_reaching_an_older_day_is_still_refused(self):
        day2 = self.ph(("2026-11-26", "KXA", 1), ("2026-11-26", "KXB", 1))
        self.write("program_history.jsonl", self.PH_OLD + day2)
        self.run_()
        before = self.ph_copy()
        cases = {
            # the line before the newest day changed as well
            "older": self.ph(("2026-11-25", "KXA", 1), ("2026-11-25", "KXB", 7)) + self.ph(("2026-11-26", "KXA", 2),
                                                                                         ("2026-11-26", "KXB", 2)),
            # the newest day's rows are gone: another day sits where they started
            "gone": self.PH_OLD + self.ph(("2026-11-27", "KXA", 1), ("2026-11-27", "KXB", 1)),
            # cut short inside an older day
            "short": self.PH_OLD.splitlines(True)[0],
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.write("program_history.jsonl", text)
                st = self.run_()
                self.assertFalse(st["ok"])
                self.assertEqual((len(st["refused"]), st["replaced"]), (1, []))
                self.assertIn("program_history_lines", st["refused"][0])
                self.assertEqual(self.ph_copy(), before)                           # the copy keeps every line
                self.assertNotIn("program_history_lines" + bk.REPLACED_SUFFIX, self.bq.tables)

    def test_only_the_program_history_may_replace_its_newest_day(self):
        self.assertEqual(bk.NEWEST_DAY_REWRITTEN, ("program_history_lines",))
        self.run_()
        # the ledger's newest day (2026-11-25, its last line) rewritten in place: refused as ever
        self.write("daily_review/ledger.jsonl", LEDGER.splitlines(True)[0] + '{"op":"other","id":"R-1","day":"2026-11-25"}\n')
        st = self.run_()
        self.assertFalse(st["ok"])
        self.assertIn("rewritten, not appended", st["refused"][0])
        self.assertEqual((st["replaced"], len(self.bq.tables["ledger_lines"])), ([], 2))
        self.assertNotIn("ledger_lines" + bk.REPLACED_SUFFIX, self.bq.tables)

    def test_a_dry_run_says_what_it_would_replace_and_moves_nothing(self):
        self.write("program_history.jsonl", self.PH_OLD + self.ph(("2026-11-26", "KXA", 1)))
        self.run_()
        before, loads = self.ph_copy(), list(self.bq.loads)
        self.write("program_history.jsonl", self.PH_OLD + self.ph(("2026-11-26", "KXA", 2), ("2026-11-26", "KXB", 2)))
        st = bk.run(dry=True, bq=self.bq)
        self.assertEqual((len(st["replaced"]), st["added"]["lines"]["program_history_lines"]), (1, 2))
        self.assertEqual((self.ph_copy(), self.bq.loads), (before, loads))
        self.assertNotIn("program_history_lines" + bk.REPLACED_SUFFIX, self.bq.tables)

    def test_the_real_wrapper_refuses_a_day_that_is_not_a_date(self):
        bq = bk.BQ.__new__(bk.BQ)                                                   # no client: the check is first
        bq.ds = "p.d"
        with self.assertRaises(ValueError):
            bq.day_tail_start("program_history_lines", "2026-11-26' OR 1=1 --")

    def test_a_reverted_file_gets_a_new_version(self):
        self.run_()
        fd = "daily_review/moat/family_daily.csv"
        self.write(fd, "B\n")
        self.run_()
        self.write(fd, "day,family,net\n2026-11-24,A,1\n")                          # back to the first content
        self.assertEqual(self.run_()["added"]["files"], 1)
        self.assertEqual(self.bq.newest_shas()["daily_review/" + fd[len("daily_review/"):]],
                         bk._sha(b"day,family,net\n2026-11-24,A,1\n"))

    def test_a_lost_day_is_refused(self):
        self.run_()
        os.remove(os.path.join(self.status, "dashboard", "cache", "day_archive", "2026-11-24.json"))
        st = self.run_()
        self.assertIn("gone locally", st["refused"][0])
        self.assertEqual(len(self.bq.tables["day_archive"]), 1)

    def test_a_dataset_problem_stops_everything(self):
        self.bq = FakeBQ(problem="dataset x not found")
        st = self.run_()
        self.assertFalse(st["ok"])
        self.assertEqual((st["errors"], self.bq.loads), (["dataset x not found"], []))

    def test_the_off_switch(self):
        with mock.patch.dict(os.environ, {"IMM_REVIEW_BQ": "0"}):
            st = self.run_()
        self.assertTrue(st["ok"] and st["off"])
        self.assertEqual(self.bq.loads, [])

    def test_a_non_live_folder_needs_its_own_dataset(self):
        # the live repo is elsewhere: this folder is a scratch copy (the launcher's -NoEmail tests)
        rv.configure(status_dir=self.status, review_dir=self.review, repo=os.path.join(self.root, "KL"))
        with mock.patch.dict(os.environ, {"IMM_REVIEW_BQ_DATASET": ""}):
            st = self.run_()
        self.assertFalse(st["ok"])
        self.assertIn("not the live one", st["errors"][0])
        self.assertEqual(self.bq.loads, [])
        self.assertFalse(os.path.exists(os.path.join(self.review, bk.STATE_NAME)))

    def test_dry_run_loads_nothing(self):
        st = bk.run(dry=True, bq=self.bq)
        self.assertEqual((st["added"]["lines"]["ledger_lines"], self.bq.loads), (2, []))
        self.assertFalse(os.path.exists(os.path.join(self.review, bk.STATE_NAME)))

    def test_restore_round_trip_and_verify(self):
        # the box writes its logs CRLF: a restore must give the same bytes back
        self.write("program_history.jsonl", '{"date":"2026-11-25","series":"KXA"}\r\n{"date":"2026-11-26"}\r\n')
        self.run_()
        self.assertEqual(self.bq.tables["program_history_lines"][0]["id"], "KXA")   # parsed through the \r
        self.assertTrue(bk.verify(bq=self.bq)["ok"])
        out_dir = os.path.join(self.root, "restored")
        out = bk.restore(out_dir, bq=self.bq)
        self.assertEqual(out["bad_sha"], [])
        for rel in ("daily_review/ledger.jsonl", "program_history.jsonl", "daily_review/moat/family_daily.csv",
                    "daily_review/2026-11-25/review.md", "daily_review/config_store/ab.gz",
                    "dashboard/cache/day_archive/2026-11-24.json"):
            with open(os.path.join(self.status, *rel.split("/")), "rb") as a, \
                    open(os.path.join(out_dir, *rel.split("/")), "rb") as b:
                self.assertEqual(a.read(), b.read(), rel)
        with self.assertRaises(SystemExit):
            bk.restore(os.path.join(self.status, "x"), bq=self.bq)               # never into the live run-logs
        self.write("daily_review/moat/family_daily.csv", "changed\n")
        v = bk.verify(bq=self.bq)
        self.assertFalse(v["ok"])
        self.assertIn("family_daily.csv", v["problems"][0])


if __name__ == "__main__":
    unittest.main()
