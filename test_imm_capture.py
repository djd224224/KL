"""Tests for imm_capture.py: program capture speed, evidence section 5b of the
IMM daily review (Jack 2026-12-10: "focus on 1 and 3"). Every test writes its
own files in a temp dir; nothing reads the live run-logs."""

import json
import os
import shutil
import tempfile
import unittest
from datetime import date, datetime, time as dtime, timedelta, timezone

import imm_test_sandbox  # noqa: E402  never the live run-logs (2026-12-01)
imm_test_sandbox.install()  # before any KL import (2026-12-04)
import imm_capture as cp

DAY = date(2026, 11, 24)
END = datetime.combine(DAY + timedelta(days=1), dtime(0, 0), tzinfo=cp.ET).timestamp()


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fam(t: str) -> str:
    return "Fam " + t[:4]


class IterTopTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_every_entry_as_json_load_reads_it(self):
        obj = {"A-1": {"periods": [["2026-11-01T00:00:00Z", "2026-11-03T00:00:00Z", False]], "x": [1, {"y": "}"}]},
               "B,2": {"markets": {"T": {"491": 0.5}}}, "C": [], "D": "a \"quoted\" { brace"}
        for indent in (None, 1, 4):
            p = os.path.join(self.d, f"f{indent}.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump(obj, fh, indent=indent)
            self.assertEqual(list(cp.iter_top(p)), list(obj.items()))

    def test_an_empty_object_yields_nothing(self):
        p = os.path.join(self.d, "e.json")
        with open(p, "w") as fh:
            fh.write("{ }\n")
        self.assertEqual(list(cp.iter_top(p)), [])


class MeasureTests(unittest.TestCase):
    """The lag is whole hours from the start's hour to the first hour we earned inside
    the period; its cost is the lag x our rate over the first 24 hours we earned."""

    def test_lags_costs_never_and_young(self):
        h_end = int(END // 3600)
        h0 = h_end - 72                                    # 3 days before the window's end
        P = [{"t": "KXA-1", "s": h0 * 3600 + 600, "e": (h0 + 48) * 3600, "pool": 10.0, "first": True},
             {"t": "KXB-1", "s": h0 * 3600, "e": (h0 + 48) * 3600, "pool": 20.0, "first": True},
             {"t": "KXC-1", "s": h0 * 3600, "e": (h0 + 48) * 3600, "pool": 30.0, "first": False},
             {"t": "KXD-1", "s": (h_end - 2) * 3600, "e": (h_end + 48) * 3600, "pool": 40.0, "first": True},
             {"t": "KXE-1", "s": h0 * 3600, "e": (h0 + 10) * 3600, "pool": 50.0, "first": True}]
        H = {"KXA-1": {h0: 0.1, h0 + 1: 0.1},
             "KXB-1": {h0 - 5: 9.0, **{h0 + 5 + i: 0.24 for i in range(30)}},    # before the start: not this period
             "KXC-1": {},
             "KXE-1": {h0 + 12: 1.0}}                       # after its period ended: never earned in it
        rows = {r["t"]: r for r in cp.measure(P, H, END, fam)}
        self.assertEqual((rows["KXA-1"]["lag"], rows["KXA-1"]["cost"]), (0, 0.0))
        self.assertEqual(rows["KXB-1"]["lag"], 5)
        self.assertAlmostEqual(rows["KXB-1"]["cost"], 5 * 0.24)
        self.assertEqual((rows["KXC-1"]["lag"], rows["KXC-1"]["young"]), (None, False))
        self.assertEqual((rows["KXD-1"]["lag"], rows["KXD-1"]["young"]), (None, True))
        self.assertEqual((rows["KXE-1"]["lag"], rows["KXE-1"]["young"]), (None, False))
        self.assertEqual(rows["KXB-1"]["f"], "Fam KXB-")

    def test_the_early_rate_counts_hours_we_earned_nothing(self):
        h0 = int(END // 3600) - 100
        P = [{"t": "KXA-1", "s": h0 * 3600, "e": (h0 + 60) * 3600, "pool": 1.0, "first": True}]
        r = cp.measure(P, {"KXA-1": {h0 + 2: 2.4}}, END, fam)[0]          # one hour of 24 earned
        self.assertEqual(r["lag"], 2)
        self.assertAlmostEqual(r["cost"], 2 * 2.4 / 24)

    def test_a_short_period_takes_its_own_hours_for_the_rate(self):
        h0 = int(END // 3600) - 100
        P = [{"t": "KXA-1", "s": h0 * 3600, "e": (h0 + 4) * 3600, "pool": 1.0, "first": True}]
        r = cp.measure(P, {"KXA-1": {h0 + 2: 1.0, h0 + 3: 1.0}}, END, fam)[0]
        self.assertAlmostEqual(r["cost"], 2 * 2.0 / 2)


class FilesTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.start, self.end = cp.window(DAY)

    def write(self, name, obj):
        with open(os.path.join(self.d, name), "w", encoding="utf-8") as fh:
            json.dump(obj, fh)

    def seed(self):
        s_in = self.end - 3 * 86400
        h = int(s_in // 3600)
        self.write(cp.PROGRAMS_FILE, {
            "KXGOLDEVENT-26NOV2117-T4000": {"start": iso(s_in), "end": iso(s_in + 2 * 86400), "reward": 600000,
                                            "periods": [[iso(s_in), iso(s_in + 2 * 86400), False]],
                                            "period_rewards": [600000]},
            "KXRT-OLD-1": {"periods": [[iso(self.start - 86400 * 9), iso(self.start - 86400 * 2), True],
                                       [iso(s_in), iso(s_in + 86400), False]],
                           "period_rewards": [100000, 200000], "reward": 100000},
            "KXOUT-1": {"start": iso(self.start - 5), "end": iso(self.end), "reward": 10000},
            "KXNONE-1": {"start": iso(s_in), "end": iso(s_in + 86400), "reward": 50000}})
        self.write(cp.HOURLY_FILE, {
            "cycle_log_2026-11-21.csv": {"sig": "x", "markets": {"KXGOLDEVENT-26NOV2117-T4000": {str(h + 7): 0.5},
                                                                 "KXRT-OLD-1": {str(h): 1.0}}},
            "cycle_log_2026-11-22.csv": {"sig": "y", "markets": {"KXGOLDEVENT-26NOV2117-T4000": {str(h + 8): 0.5}}}})

    def test_periods_in_takes_the_window_and_each_periods_own_reward(self):
        self.seed()
        P = {p["t"]: p for p in cp.periods_in(os.path.join(self.d, cp.PROGRAMS_FILE), self.start, self.end)}
        self.assertEqual(sorted(P), ["KXGOLDEVENT-26NOV2117-T4000", "KXNONE-1", "KXRT-OLD-1"])   # KXOUT starts before
        self.assertEqual((P["KXRT-OLD-1"]["pool"], P["KXRT-OLD-1"]["first"]), (20.0, False))
        self.assertEqual((P["KXGOLDEVENT-26NOV2117-T4000"]["pool"], P["KXNONE-1"]["first"]), (60.0, True))

    def test_run_measures_and_renders(self):
        self.seed()
        out = cp.run(DAY, self.d, fam)
        c = out["captured"]
        self.assertEqual((out["periods"], c["n"], c["same_hour"]), (3, 2, 1))
        self.assertEqual(out["first"]["n"], 1)
        self.assertEqual(out["renewal"]["same_hour"], 1)
        self.assertAlmostEqual(c["cost"], 7 * 1.0 / 24, places=2)         # gold: 7 h at (0.5 + 0.5) / 24
        self.assertEqual(out["families"][0]["family"], "Fam KXGO")
        self.assertEqual(out["series"][0]["series"], "KXGOLDEVENT")
        self.assertEqual((out["never"]["n"], out["never"]["pool"]), (1, 5.0))
        lines = []
        cp.render(out, lines.append)
        md = "\n".join(lines)
        self.assertIn("## 5b. Program capture speed", md)
        self.assertIn("| Fam KXGO | 1 | 0% | 7 h | 7 h |", md)
        self.assertIn("KXGOLDEVENT (Fam KXGO): 1 periods, median 7 h", md)
        self.assertIn("1 start time(s) with a cost, 100% from", md)
        self.assertIn(": ONE-OFF", md)
        self.assertIn("The largest start day, 2026-11-22 (ET), carried $0 of it (100%); without it $0.00/day", md)
        self.assertIn("Never earned on: 1 periods, listed pool $5", md)
        self.assertIn("MODELLED", md)

    def test_one_start_time_is_named_a_one_off_and_the_book_line_nets_it_out(self):
        h0 = int(self.end // 3600) - 200
        P, H = [], {}
        for i in range(10):                                   # a batch of 10 at h0, each 6 h late
            t = f"KXWAVE-1-T{i}"
            P.append({"t": t, "s": h0 * 3600, "e": (h0 + 48) * 3600, "pool": 1.0, "first": True})
            H[t] = {h0 + 6 + k: 0.24 for k in range(24)}
        for j in range(4):                                    # four small 1 h lags, a day apart
            t = f"KXSLOW-{j}-T1"
            s = (h0 + 24 * (j + 1)) * 3600
            P.append({"t": t, "s": s, "e": s + 48 * 3600, "pool": 1.0, "first": True})
            H[t] = {int(s // 3600) + 1 + k: 0.24 for k in range(24)}
        out = cp.summarize(cp.measure(P, H, self.end, lambda t: t.split("-")[0]), DAY)
        ser = {x["series"]: x for x in out["series"]}
        self.assertEqual((ser["KXWAVE"]["starts"], ser["KXWAVE"]["top_share"]), (1, 1.0))
        self.assertEqual((ser["KXSLOW"]["starts"], ser["KXSLOW"]["top_share"]), (4, 0.25))
        c = out["captured"]
        self.assertAlmostEqual(c["top_day_cost"], 10 * 6 * 0.24, places=2)
        self.assertAlmostEqual(c["without_top_day"], round(4 * 0.24 / 28, 2), places=2)
        lines = []
        cp.render(out, lines.append)
        md = "\n".join(lines)
        wave = next(x for x in lines if x.startswith("- KXWAVE"))
        slow = next(x for x in lines if x.startswith("- KXSLOW"))
        self.assertTrue(wave.endswith(": ONE-OFF"), wave)
        self.assertNotIn("ONE-OFF", slow)
        self.assertIn("4 start time(s) with a cost, 25% from", slow)
        self.assertIn("| KXWAVE | 10 | 0% | 6 h | 6 h | $14 | $0.51 | 1 | 100% (", md)

    def test_missing_files_say_so(self):
        out = cp.run(DAY, self.d, fam)
        self.assertEqual(out, {"missing": [cp.PROGRAMS_FILE, cp.HOURLY_FILE]})
        lines = []
        cp.render(out, lines.append)
        self.assertIn("not measured: reward_programs.json, reward_est_hourly_cache.json missing", "\n".join(lines))

    def test_off_and_error_render(self):
        for v, want in (({}, "not collected (IMM_REVIEW_CAPTURE=0"), ({"error": "ValueError: x"}, "ERROR: ValueError: x")):
            lines = []
            cp.render(v, lines.append)
            self.assertIn(want, "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
