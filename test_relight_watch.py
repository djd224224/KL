"""relight_watch.new_waves: a registry wave the 24/7 wave check added inside the
window is reported with its listed markets (2026-11-11: the +803 program jump of
w1111-statenom read as "0 listed"). Temp files only."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import relight_watch as rw


class NewWaves(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="relight-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        reg = {"waves": {
            "w-old": {"series": ["KXOLD"], "added": "2026-11-11T12:13:09Z", "note": "hand"},
            "w-new": {"series": ["KXSENATENOM"], "near": ["KXGOVNOM"], "added": "2026-11-11T16:08:15Z",
                      "note": "auto: 803 new programs"}}}
        lst = {"markets": {"KXSENATENOM-ALD-28-DJON": {"est_usd_day": 17.27},
                           "KXGOVNOM-AK-28-R": {"est_usd_day": 2.5},
                           "KXOLD-28-A": {"est_usd_day": 9.0}}}
        self.reg, self.lst = os.path.join(self.tmp, "waves.json"), os.path.join(self.tmp, "pvd.json")
        json.dump(reg, open(self.reg, "w", encoding="utf-8"))
        json.dump(lst, open(self.lst, "w", encoding="utf-8"))

    def test_window(self):
        with mock.patch.object(rw, "REGISTRY", self.reg), mock.patch.object(rw, "LIST", self.lst):
            got = rw.new_waves("2026-11-11 16:01:14Z")
            self.assertEqual([(w["name"], w["markets"], w["usd_day"]) for w in got], [("w-new", 2, 19.77)])
            self.assertEqual(got[0]["series"], ["KXGOVNOM", "KXSENATENOM"])
            self.assertEqual(rw.new_waves("2026-11-11 16:08:15Z"), [])      # added AT since: an older check's
            self.assertEqual(len(rw.new_waves("2026-11-11 00:00:00Z")), 2)
        with mock.patch.object(rw, "REGISTRY", os.path.join(self.tmp, "absent.json")):
            self.assertEqual(rw.new_waves("0000"), [])


# the waves task's log of the 11/18 05:00Z pass, as it was (no "taking" line for
# w1111-elec2028: it fell out of the tail) and around it a pass that had one
ELEC_OLD = """===== Wed 11/18/2026  0:00:19.33 pass 7: registry waves
== wave w1111-elec2028 main 2026-11-18T05:00:21Z: scan (write)
    2026-11-18 05:07:10Z   RELIT  KXRPRESPRIMARY-28CO-MRUB live last None book 17x21 size 200/200
    2026-11-18 05:07:10Z   RELIT  KXDPRESPRIMARY-28VA-JOSS live last None book 24x27 size 200/200
    2026-11-18 05:07:11Z WROTE 975 entries -> C:\\KL\\post_vote_dead_books.json (now 6159 listed)
== wave w1111-elec2028 main: tune
    WROTE 2026-11-18T05:07:12Z 4 series since 2026-11-09T16:40:00Z: 976 live entries
== wave w1111-pol main 2026-11-18T05:07:32Z: scan (write)
    2026-11-18 05:07:37Z programs 5869 | election family: 2 listed for this period
    2026-11-18 05:07:43Z scored 1 clearing $1.10 | skipped {'no book': 0, 'no quotable side': 0, 'under bar': 0} | taking 1 by ROI (extended 0, relit 1, new 0), new at risk if filled $192 (budget $400,000), ~$2/day; 0 over budget
    2026-11-18 05:07:43Z   RELIT  KXDCSTATEHOODHOUSE-26NOV-27JUL01 live last 44.0
    2026-11-18 05:07:44Z WROTE 1 entries -> C:\\KL\\post_vote_dead_books.json (now 6159 listed)
"""
# the same pass once the task log keeps the summary lines (pvd_waves.run_lines)
ELEC_NEW = ELEC_OLD.replace(
    "    2026-11-18 05:07:10Z   RELIT  KXRPRESPRIMARY-28CO-MRUB",
    "    2026-11-18 05:00:24Z programs 5869 | election family: 1 listed for this period\n"
    "    2026-11-18 05:07:10Z scored 975 clearing $1.10 | skipped {'no book': 0, 'no quotable side': 0, "
    "'under bar': 1} | taking 975 by ROI (extended 0, relit 975, new 0), new at risk if filled $231,130 "
    "(budget $400,000), ~$600/day; 0 over budget\n"
    "    2026-11-18 05:07:10Z   RELIT  KXRPRESPRIMARY-28CO-MRUB")


class LeftOutFiles(unittest.TestCase):
    """Jack 2026-12-08 ("which 43 denied?", then "yes fix both"): a registry wave's pass names the
    markets it left out in left_out_<wave>_<group>.json; the watch attaches the file of each wave
    pass in the window, and not one older than the pass (a pass that did not write it)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="relight-left-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def put(self, name, group, at):
        doc = {"at": at, "bar": 1.1, "skipped": {"under bar": 1}, "markets": [{"t": "KXA-1", "why": "under bar"}]}
        json.dump(doc, open(os.path.join(self.tmp, f"left_out_{name}_{group}.json"), "w", encoding="utf-8"))

    def test_each_wave_pass_gets_its_fresh_file(self):
        self.put("w1111-elec2028", "main", "2026-12-08T13:17:30Z")
        self.put("w1114-cryptoev", "main", "2026-12-08T11:00:00Z")         # an older pass's: not this one
        takes = [{"ts": "2026-12-08 13:02:10Z", "where": "waves task / wave w1111-elec2028 main"},
                 {"ts": "2026-12-08 13:17:40Z", "where": "waves task / wave w1111-elec2028 main"},
                 {"ts": "2026-12-08 13:17:50Z", "where": "waves task / wave w1114-cryptoev main"},
                 {"ts": "2026-12-08 13:18:00Z", "where": "waves task / wave w1111-statenom near"},   # no file
                 {"ts": "2026-12-08 13:19:00Z", "where": "election scan / pass 1: 2028"}]           # not a wave
        got = rw.left_out_for(takes, self.tmp)
        self.assertEqual(list(got), ["waves task / wave w1111-elec2028 main"])
        self.assertEqual(got["waves task / wave w1111-elec2028 main"]["markets"][0]["t"], "KXA-1")
        self.assertEqual(rw._minus_min("2026-12-08 00:05:00Z", 15), "2026-12-07 23:50:00Z")
        # judged against the wave's LATEST pass: a file from the 13:02 pass is older than the 13:47 one
        self.put("w1111-elec2028", "main", "2026-12-08T13:02:00Z")
        later = takes[:1] + [dict(takes[1], ts="2026-12-08 13:47:40Z")]
        self.assertEqual(rw.left_out_for(later, self.tmp), {})


class ScanCounts(unittest.TestCase):
    """Jack 2026-11-18: "i didnt get an email and text confirming the relight" -- the
    05:28Z alert said "4 markets listed" for the 976-market w1111-elec2028 relight."""

    def counts(self, text):
        tmp = tempfile.mkdtemp(prefix="relight-scan-")
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "waves-task.log")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        with mock.patch.object(rw, "LOGS", [path]):
            return rw.scan("2026-11-18 04:50:00Z")[0]

    def test_a_pass_whose_summary_line_fell_out_still_counts(self):
        takes = self.counts(ELEC_OLD)
        self.assertEqual([(t["where"], t["taken"], t["relit"], t.get("unsplit"), t.get("now_listed"))
                          for t in takes],
                         [("waves task / wave w1111-elec2028 main", 975, 0, 975, 6159),
                          ("waves task / wave w1111-pol main", 1, 1, None, 6159)])

    def test_a_pass_with_its_summary_line_is_counted_once(self):
        takes = self.counts(ELEC_NEW)
        self.assertEqual([(t["where"], t["taken"], t["relit"], t.get("unsplit"), t.get("now_listed"), t["usd_day"])
                          for t in takes],
                         [("waves task / wave w1111-elec2028 main", 975, 975, None, 6159, 600.0),
                          ("waves task / wave w1111-pol main", 1, 1, None, 6159, 2.0)])
        self.assertEqual((takes[0]["bar"], takes[0].get("sized")), (1.10, None))

    def test_the_bar_and_the_size_up_count_are_read(self):
        # the 20:02Z 11/18 FX pass, the first with the size-up to the bar
        line = ("    2026-11-18 05:07:10Z scored 201 clearing $1.10 | skipped {'no book': 0, 'no quotable side': 0, "
                "'under bar': 1} | taking 201 by ROI (extended 0, relit 0, new 201), new at risk if filled $26,665 "
                "(budget $700,000), ~$76/day; 0 over budget; 12 clear the bar only at the cheap-side tier size "
                "(tiers 2:10,5:5); 189 only at the bank max 300 x up to 2 (x1 87, x1.25 56, x1.5 43, x1.75 2, x2 1)\n")
        t = self.counts("== wave w1113-fxmetals main 2026-11-18T05:00:21Z: scan (write)\n" + line)[0]
        self.assertEqual((t["taken"], t["skipped"]["under bar"], t["bar"], t["sized"], t["bank_max"], t["sized_cap"]),
                         (201, 1, 1.10, 189, 300, 2.0))


class HeldOverBudget(unittest.TestCase):
    """Jack 2026-12-02: "Yes, both", after "why didnt i get email for relight of the upcoming US elections markets?": the 11/25 05:00Z relight of KXRPRESPRIMARY listed 162 and held 94 over
    the scan budget; the alert said "0 mkts denied", and the 05:15Z passes that held them again
    ("taking 0 ... 94 over budget") were never read."""

    LOG = ("== wave w1111-elec2028 main 2026-11-25T05:00:30Z: scan (write)\n"
           "    2026-11-25 05:02:23Z scored 256 clearing $1.10 | skipped {'no book': 0, 'no quotable side': 0, "
           "'under bar': 0} | taking 162 by ROI (extended 0, relit 162, new 0), new at risk if filled $99,549 "
           "(budget $400,000), ~$195/day; 94 over budget\n"
           "    2026-11-25 05:02:24Z WROTE 162 entries -> C:\\KL\\post_vote_dead_books.json (now 7779 listed)\n"
           "== wave w1111-elec2028 main 2026-11-25T05:15:30Z: scan (write)\n"
           "    2026-11-25 05:16:19Z scored 94 clearing $1.10 | skipped {'no book': 0, 'no quotable side': 0, "
           "'under bar': 0} | taking 0 by ROI (extended 0, relit 0, new 0), new at risk if filled $0 "
           "(budget $400,000), ~$0/day; 94 over budget\n")

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="relight-held-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.log = os.path.join(self.tmp, "waves-task.log")
        self.state = os.path.join(self.tmp, "state.json")
        self.out = os.path.join(self.tmp, "out.json")

    def run_main(self, text, since):
        with open(self.log, "w", encoding="utf-8") as fh:
            fh.write(text)
        argv = ["relight_watch.py", "--since", since, "--update-state", "--json", self.out]
        with mock.patch.object(rw, "LOGS", [self.log]), mock.patch.object(rw, "STATE", self.state), \
                mock.patch.object(rw, "new_waves", lambda *a, **k: []), mock.patch("sys.argv", argv), \
                mock.patch("builtins.print"):
            rc = rw.main()
        return rc, json.load(open(self.out, encoding="utf-8"))

    def test_the_held_count_is_read_with_its_budget(self):
        held = {}
        with mock.patch.object(rw, "LOGS", [self.log]):
            with open(self.log, "w", encoding="utf-8") as fh:
                fh.write(self.LOG)
            takes = rw.scan("2026-11-25 04:50:00Z", held)[0]
        self.assertEqual([(t["taken"], t.get("over_budget"), t.get("budget")) for t in takes],
                         [(162, 94, 400000.0), (0, 94, 400000.0)])
        self.assertEqual(held, {"waves task / wave w1111-elec2028 main": 94})

    def test_held_markets_alert_once_even_with_nothing_listed(self):
        held_only = self.LOG.split("== wave w1111-elec2028 main 2026-11-25T05:15:30Z")[1]
        held_only = "== wave w1111-elec2028 main 2026-11-25T05:15:30Z" + held_only
        rc, out = self.run_main(held_only, "2026-11-25 05:10:00Z")
        self.assertEqual((rc, out["listed"], out["held"]),
                         (3, 0, {"waves task / wave w1111-elec2028 main": 94}))
        # the next pass holds the same 94: no second alert
        again = held_only.replace("05:15:30Z", "05:30:30Z").replace("05:16:19Z", "05:31:20Z")
        rc, out = self.run_main(again, "2026-11-25 05:20:00Z")
        self.assertEqual((rc, out["held_new"]), (0, {}))
        # cleared, then held again: alerts again
        cleared = again.replace("94 over budget", "0 over budget").replace("05:31:20Z", "05:46:20Z")
        self.assertEqual(self.run_main(cleared, "2026-11-25 05:40:00Z")[0], 0)
        self.assertEqual(self.run_main(again.replace("05:31:20Z", "06:01:20Z"), "2026-11-25 05:50:00Z")[0], 3)


class StaleHeldCount(unittest.TestCase):
    """Jack 2026-12-18, of "RELIGHT: 51 events (762 mkts) listed ... 11 held over budget": 10 were the
    2028 wave's; 1 was the election scan's count from its last pass, 2026-12-12 12:07Z. Switched off
    that day, it never ran again to clear it."""

    OLD = ("    2026-12-12 12:07:39Z scored 1 clearing $1.10 | skipped {'no book': 0} | taking 0 by ROI "
           "(extended 0, relit 0, new 0), new at risk if filled $0 (budget $300,000), ~$0/day; 1 over budget\n")
    WAVE = ("== wave w1111-elec2028 main 2026-12-18T05:00:30Z: scan (write)\n"
            "    2026-12-18 05:06:15Z scored 772 clearing $1.10 | skipped {'no book': 3} | taking 762 by ROI "
            "(extended 0, relit 762, new 0), new at risk if filled $1,577,761 (budget $2,000,000), ~$1,385/day; "
            "10 over budget\n")
    E, W = "election scan / election scan", "waves task / wave w1111-elec2028 main"
    setUp = HeldOverBudget.setUp

    def run_two(self, old_text, state_held):
        """main() over an election-scan log and a waves log, from a state that kept `state_held`."""
        scan_log = os.path.join(self.tmp, "scan-task.log")
        with open(scan_log, "w", encoding="utf-8") as fh:
            fh.write(old_text)
        with open(self.log, "w", encoding="utf-8") as fh:
            fh.write(self.WAVE)
        with open(self.state, "w", encoding="utf-8") as fh:
            json.dump({"last_ts": "2026-12-18 04:50:00Z", "last_programs": 9000, "held": state_held}, fh)
        argv = ["relight_watch.py", "--update-state", "--json", self.out]
        with mock.patch.object(rw, "LOGS", [self.log, scan_log]), mock.patch.object(rw, "STATE", self.state), \
                mock.patch.object(rw, "new_waves", lambda *a, **k: []), mock.patch("sys.argv", argv), \
                mock.patch("builtins.print"):
            rw.main()
        return json.load(open(self.out, encoding="utf-8")), json.load(open(self.state, encoding="utf-8"))

    def test_a_count_from_a_scan_that_stopped_days_ago_is_dropped(self):
        out, st = self.run_two(self.OLD, {self.E: 1})
        self.assertEqual(out["held"], {self.W: 10})
        self.assertEqual(out["held_dropped"], {self.E: {"held": 1, "last_pass": "2026-12-12 12:07:39Z"}})
        self.assertEqual(st["held"], {self.W: 10})          # gone from the state too: it never comes back

    def test_a_count_whose_scan_left_the_logs_is_dropped(self):
        out, _st = self.run_two("", {self.E: 1})
        self.assertEqual((out["held"], out["held_dropped"][self.E]["last_pass"]), ({self.W: 10}, None))

    def test_a_count_from_a_recent_pass_is_kept(self):
        # the election scan ran 61 min before the newest pass: no pass since the last check, kept
        out, st = self.run_two(self.OLD.replace("2026-12-12 12:07:39Z", "2026-12-18 04:05:00Z"), {self.E: 1})
        self.assertEqual((out["held"], out["held_dropped"]), ({self.W: 10, self.E: 1}, {}))
        self.assertEqual(st["held"], {self.W: 10, self.E: 1})
        # ...and 121 min before: dropped
        out, _st = self.run_two(self.OLD.replace("2026-12-12 12:07:39Z", "2026-12-18 03:05:00Z"), {self.E: 1})
        self.assertEqual(out["held"], {self.W: 10})

    def test_live_held(self):
        lp = {"a": "2026-12-18 05:06:15Z", "b": "2026-12-18 03:06:15Z", "c": "2026-12-18 03:06:14Z"}
        now, dropped = rw.live_held({"a": 4, "b": 2, "c": 3, "d": 5, "z": 0}, {"a": 0}, lp)
        self.assertEqual(now, {"a": 0, "b": 2, "z": 0})      # a: this check's count; b: exactly 120 min, kept
        self.assertEqual(dropped, {"c": {"held": 3, "last_pass": "2026-12-18 03:06:14Z"},
                                   "d": {"held": 5, "last_pass": None}})
        self.assertEqual(rw.live_held({"a": 4}, {}, {}), ({}, {"a": {"held": 4, "last_pass": None}}))

    def test_scan_gives_each_labels_newest_pass_at_any_time(self):
        with open(self.log, "w", encoding="utf-8") as fh:
            fh.write(self.OLD + self.WAVE)
        held, last = {}, {}
        with mock.patch.object(rw, "LOGS", [self.log]):
            rw.scan("2026-12-18 04:50:00Z", held, last)
        self.assertEqual(held, {self.W: 10})                 # only passes since the check set a count
        self.assertEqual(last, {"waves task / waves task": "2026-12-12 12:07:39Z", self.W: "2026-12-18 05:06:15Z"})


if __name__ == "__main__":
    unittest.main()
