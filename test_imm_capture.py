"""Tests for imm_capture.py: program capture speed, evidence section 5b of the
IMM daily review (Jack 2026-12-10: "focus on 1 and 3"). Every test writes its
own files in a temp dir; nothing reads the live run-logs."""

import gzip
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock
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


class FamilySeriesTests(unittest.TestCase):
    """R-261210-13: after the book-wide list, each family's own series over $1/day (at most
    five) and the rest of the family in one figure. The family is the ticker's second part."""

    BLOCK = "Each family's own series over $1/day"

    def setUp(self):
        self.h0 = int(END // 3600) - 300
        self.P, self.H = [], {}

    def add(self, series, family, starts, lag, rate):
        """`starts` periods a day apart, each `lag` hours late at `rate` $ an hour."""
        for j in range(starts):
            t, s = f"{series}-{family}-T{len(self.P)}", self.h0 + 24 * j
            self.P.append({"t": t, "s": s * 3600, "e": (s + 48) * 3600, "pool": 1.0, "first": True})
            self.H[t] = {s + lag + k: rate for k in range(24)}

    def book(self):
        """A launch night that fills the book-wide list, and a family of small recurring lags."""
        for i in range(cp.TOP_SERIES + 1):
            self.add(f"KXNIGHT{i:02d}", "Launch", 1, 10, 10.0 + i)
        self.add("KXSLOWA", "Slow", 5, 2, 4.0)                        # $40
        self.add("KXSLOWB", "Slow", 4, 2, 4.0)                        # $32
        self.add("KXSLOWC", "Slow", 4, 1, 7.0)                        # $28: $1.00/day, not over it
        self.add("KXSLOWD", "Slow", 3, 1, 0.5)
        self.add("KXSLOWA", "Tiny", 2, 1, 1.0)                        # fam_of reads the ticker: one series, two families

    def out(self):
        rows = cp.measure(self.P, self.H, END, lambda t: t.split("-")[1])
        for r in rows:
            r["held"] = {"absent:never": r["lag"] * 3600.0}
        return cp.summarize(rows, DAY)

    def lines(self, out):
        got = []
        cp.render(out, got.append)
        return got

    def test_a_family_below_the_book_wide_cut_gets_its_own_rows(self):
        self.book()
        out = self.out()
        self.assertEqual({x["family"] for x in out["series"]}, {"Launch"})
        fs = {x["family"]: x for x in out["family_series"]}
        self.assertEqual(list(fs), ["Launch", "Slow"])                # the table's order; Tiny has none over $1/day
        self.assertEqual([x["series"] for x in fs["Slow"]["series"]], ["KXSLOWA", "KXSLOWB"])
        self.assertEqual([x["series"] for x in fs["Launch"]["series"]],
                         [x["series"] for x in out["series"][:cp.FAMILY_SERIES]])
        got = self.lines(out)
        i = next(k for k, x in enumerate(got) if x.startswith(self.BLOCK))
        self.assertTrue(got[i - 1].startswith("- KXNIGHT01 (Launch)"), got[i - 1])     # under the book-wide list
        self.assertEqual(got[i + 1], got[i - cp.TOP_SERIES])          # a line reads as it does there
        self.assertIn(": ONE-OFF; held by never a candidate (100%)", got[i + 1])
        slow = next(x for x in got if x.startswith("- KXSLOWA"))
        self.assertIn("- KXSLOWA (Slow): 5 periods, median 2 h, max 2 h, cost $40 ($1.43/day); "
                      "5 start time(s) with a cost, 20% from", slow)
        self.assertNotIn("ONE-OFF", slow)
        self.assertIn("  - Slow, its 2 other series: 7 periods, cost $30 ($1.05/day)", got)

    def test_a_familys_lines_sum_to_its_row(self):
        self.book()
        out = self.out()
        fams = {x["family"]: x for x in out["families"]}
        self.assertEqual(len(out["family_series"]), 2)
        for x in out["family_series"]:
            o, row = x["others"], fams[x["family"]]
            self.assertAlmostEqual(sum(s["cost"] for s in x["series"]) + o["cost"], row["cost"], places=2)
            self.assertAlmostEqual(sum(s["cost_day"] for s in x["series"]) + o["cost_day"], row["cost_day"], delta=0.03)
            self.assertEqual(sum(s["n"] for s in x["series"]) + o["n"], row["n"])

    def test_no_remainder_line_when_every_series_is_shown(self):
        self.add("KXONE", "Solo", 3, 5, 4.0)
        out = self.out()
        self.assertEqual(out["family_series"][0]["others"], {"series": 0, "n": 0, "cost": 0, "cost_day": 0.0})
        self.assertNotIn("other series", "\n".join(self.lines(out)))

    def test_the_switch_leaves_the_section_as_it_was(self):
        self.book()
        on = self.out()
        with mock.patch.dict(os.environ, {cp.FAMILY_SERIES_ENV: "0"}):
            off = self.out()
        self.assertEqual(off, {k: v for k, v in on.items() if k != "family_series"})
        a, b = self.lines(on), self.lines(off)
        i = next(k for k, x in enumerate(a) if x.startswith(self.BLOCK))
        n = 1 + sum(len(x["series"]) + 1 for x in on["family_series"])
        self.assertEqual(a[:i] + a[i + n:], b)

    def test_nothing_over_a_dollar_a_day_adds_nothing(self):
        self.add("KXSLOWC", "Slow", 4, 1, 7.0)
        self.add("KXSLOWD", "Slow", 3, 1, 0.5)
        out = self.out()
        self.assertGreater(out["families"][0]["cost_day"], cp.FAMILY_SERIES_MIN_DAY)
        self.assertNotIn("family_series", out)
        self.assertNotIn(self.BLOCK, "\n".join(self.lines(out)))

    def test_a_dear_family_spread_thin_shows_its_costliest(self):
        # Carbon Arc, AI & tech and Company KPIs cost over $2/day with no series over $1/day
        for i in range(cp.FAMILY_ALWAYS + 2):
            self.add(f"KXTHIN{i}", "Thin", 4, 1, 5.0 + i / 10)
        out = self.out()
        row = out["families"][0]
        self.assertGreater(row["cost_day"], cp.FAMILY_ALWAYS_DAY)
        x, = out["family_series"]
        self.assertEqual(len(x["series"]), cp.FAMILY_ALWAYS)
        self.assertTrue(all(0 < s["cost_day"] <= cp.FAMILY_SERIES_MIN_DAY for s in x["series"]), x["series"])
        self.assertEqual(x["others"]["series"], 2)
        self.assertGreaterEqual(min(s["cost"] for s in x["series"]) + 0.01, x["others"]["cost"] / 2)
        self.assertAlmostEqual(sum(s["cost"] for s in x["series"]) + x["others"]["cost"], row["cost"], places=1)


def bot_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()       # the bot's own format


class HeldTests(unittest.TestCase):
    """R-261212-12: each late period's lag split by what the bot's own sinks say held it.
    One synthetic UTC day: the selection refreshes every 10 min (at :05, :15, ...), a
    restart at S+45 min, the rows stop at S+175 min; the next UTC day has no file."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        d0 = DAY - timedelta(days=5)
        self.S = datetime.combine(d0, dtime(12, 0), tzinfo=timezone.utc).timestamp()
        self.d0 = d0
        M = 60
        S = self.S
        ev = []

        def row(ts, t, dec, run, **kw):
            r = {"ticker": t, "decision": dec, "prev": None, **kw}
            r["ts"] = bot_ts(ts)
            r["run_id"], r["config_hash"] = run, "c1"
            return r
        refresh = [S - 115 * M + 600 * i for i in range(30)]              # S-115m .. S+175m
        for x in refresh:
            run = "r1" if x < S + 45 * M else "r2"
            ev.append(row(x, "KXDUMMY-1", "selected", run))
            if x == S - 55 * M:                                          # the state before the start
                ev += [row(x, "KXA-1", "payout_floor", run), row(x, "KXC-1", "selected", run),
                       row(x, "KXD-1", "selected", run), row(x, "KXF-1", "selected", run),
                       row(x, "KXE-1", "cutoff", run, cutoff_src="stop:its wave list's stop")]
            if x == S + 25 * M:
                ev.append(row(x, "KXA-1", "selected", run))
            if x == S + 45 * M:                                          # r2's first refresh: no B, no D
                ev += [row(x, "KXA-1", "selected", run), row(x, "KXC-1", "selected", run),
                       row(x, "KXE-1", "cutoff", run, cutoff_src="stop:its wave list's stop"),
                       row(x, "KXF-1", "selected", run)]
        self.assertIn(S + 45 * M, refresh)
        with open(os.path.join(self.d, f"selection_events_{d0.isoformat()}.jsonl"), "w", encoding="utf-8") as fh:
            for r in sorted(ev, key=lambda r: r["ts"]):
                fh.write(json.dumps(r, default=str) + "\n")

        def g(ts, kind, t, guard, run):
            r = {"ts": bot_ts(ts), "kind": kind, "ticker": t, "prev": None, "guard": guard, "inputs": {},
                 "ext_bid": 1, "ext_ask": 2}
            if kind == "cycle":
                r = {"ts": bot_ts(ts), "kind": "cycle", "n_managed": 3, "counts": {}}
            r["run_id"], r["config_hash"] = run, "c1"
            return r
        gs = [g(S - 30 * M, "enter", "KXC-1", "league_live", "r1"),
              g(S + 45 * M, "cycle", None, None, "r2"),                       # the restart: C's guard ends
              g(S + 60 * M, "enter", "KXA-1", "vercel_fair", "r2"),
              g(S + 75 * M, "snapshot", "KXA-1", "vercel_fair", "r2"),        # the hourly snapshot: no change
              g(S + 90 * M, "clear", "KXA-1", None, "r2")]
        with gzip.open(os.path.join(self.d, f"guard_skips_{d0.isoformat()}.jsonl.gz"), "wt", encoding="utf-8") as fh:
            for r in gs:
                fh.write(json.dumps(r, default=str) + "\n")
        H = int(S // 3600)
        nxt = datetime.combine(d0 + timedelta(days=1), dtime(1, 0), tzinfo=timezone.utc).timestamp()
        self.rows = [{"t": "KXA-1", "s": S, "lag": 3}, {"t": "KXB-1", "s": S, "lag": 2},
                     {"t": "KXC-1", "s": S, "lag": 1}, {"t": "KXD-1", "s": S, "lag": 1},
                     {"t": "KXE-1", "s": S, "lag": 1}, {"t": "KXF-1", "s": S + 2 * 3600, "lag": 3},
                     {"t": "KXG-1", "s": nxt, "lag": 2}, {"t": "KXH-1", "s": S, "lag": 0}]
        for r in self.rows:
            r.update(series=r["t"].split("-")[0], f="Fam " + r["t"][:3], cost=float(r["lag"]))
        self.assertEqual(H * 3600, S)

    def mins(self, r):
        return {k: round(v / 60, 2) for k, v in r["held"].items() if v >= 1}

    def test_every_state_on_its_own_timeline(self):
        scan = cp.attribute(self.rows, self.d)
        self.assertEqual((scan["periods"], scan["events_files"], scan["guard_files"], scan["resets"]), (7, 1, 1, 1))
        self.assertEqual(scan["days_missing"], [(self.d0 + timedelta(days=1)).isoformat()])
        R = {r["t"]: r for r in self.rows}
        # before the first refresh after the start; under the floor; picked; a guard (enter, snapshot, clear)
        self.assertEqual(self.mins(R["KXA-1"]), {"pass_wait": 5, "sel:payout_floor": 20, "selected": 35 + 90,
                                                 "guard:vercel_fair": 30})
        # never named before the restart: no record; the restart named every candidate: not one
        self.assertEqual(self.mins(R["KXB-1"]), {"pass_wait": 5, "no_data": 40, "absent:never": 75})
        # a guard from the old run ends at the restart, which re-enters only what it still holds
        self.assertEqual(self.mins(R["KXC-1"]), {"guard:league_live": 45, "selected": 15})
        # a tracked market the new run's first refresh does not name is no candidate from then
        self.assertEqual(self.mins(R["KXD-1"]), {"selected": 45, "absent:restart": 15})
        # a cutoff keeps the stop the bot names for it
        self.assertEqual(self.mins(R["KXE-1"]), {"pass_wait": 5, "sel:cutoff:its wave list's stop": 55})
        # the rows stop at S+175 min: 45 min later the bot reads as down
        self.assertEqual(self.mins(R["KXF-1"]), {"selected": 100, "no_pass": 80})
        # no file for the day
        self.assertEqual(self.mins(R["KXG-1"]), {"no_data": 120})
        self.assertNotIn("held", R["KXH-1"])                               # on time: nothing to split

    def test_a_market_that_left_the_candidates_keeps_its_last_decision(self):
        # R-261229-18: "not a selection candidate" was one label for three things
        S, M = self.S, 60
        p = os.path.join(self.d, f"selection_events_{self.d0.isoformat()}.jsonl")
        with open(p, encoding="utf-8") as fh:
            ev = [json.loads(x) for x in fh]

        def add(mins, t, dec, prev=None, **kw):
            at = S + mins * M
            ev.append({"ticker": t, "decision": dec, "prev": prev, **kw, "ts": bot_ts(at),
                       "run_id": "r1" if mins < 45 else "r2", "config_hash": "c1"})
        add(-55, "KXI-1", "cutoff", cutoff_src="stop:its wave list's stop")
        add(5, "KXI-1", "gone", "cutoff")                 # its stop is on the row before, not on this one
        add(15, "KXJ-1", "gone", "selected")              # left on a row from before the read began ...
        add(105, "KXJ-1", "selected", "gone")             # ... and came back
        with open(p, "w", encoding="utf-8") as fh:
            for r in sorted(ev, key=lambda r: r["ts"]):
                fh.write(json.dumps(r) + "\n")
        rows = [{"t": t, "s": S, "lag": 2, "series": t.split("-")[0], "f": "x", "cost": 2.0}
                for t in ("KXI-1", "KXJ-1")]
        cp.attribute(rows, self.d)
        # the restart 40 min later does not name it either: it had left already, for the same reason
        self.assertEqual(self.mins(rows[0]), {"pass_wait": 5, "absent:gone:cutoff:its wave list's stop": 115})
        self.assertEqual(self.mins(rows[1]), {"pass_wait": 5, "no_data": 10, "absent:gone:selected": 90,
                                              "selected": 15})
        self.assertEqual([cp._reason(k) for k in ("absent:gone:cutoff:its wave list's stop", "absent:gone:selected")],
                         ["left the candidates; the last decision on it was cutoff (its wave list's stop)",
                          "left the candidates; the last decision on it was selected"])
        self.assertEqual(cp._reason("absent:gone:selected", True), "left after selected")
        # the three together keep the old label's total
        for r in rows:
            r["held"] = {"absent:never": 1.0, "absent:restart": 1.0, "absent:gone:selected": 1.0, "selected": 1.0}
        hs = cp.held_summary(rows, 2)
        self.assertEqual(hs["absent"], {"cost_day": 1.5, "share": 0.75})
        L = []
        cp._render_held({"held": dict(hs, scan={"events_files": 1})}, L.append)
        md = "\n".join(L)
        self.assertIn("- Not a selection candidate, whichever way: $1.50/day (75%).", md)
        self.assertIn("| never a candidate up to then (not enrolled, not allowed, or stopped before the screen) |", md)
        self.assertIn("| a candidate until a restart whose first refresh did not name it |", md)

    def test_the_cost_is_shared_by_time_and_rendered(self):
        cp.attribute(self.rows, self.d)
        cap = [dict(r, lag=r["lag"], same=0) for r in self.rows]
        hs = cp.held_summary(cap, 28)
        by = {x["reason"]: x for x in hs["reasons"]}
        self.assertAlmostEqual(by["guard:vercel_fair"]["cost"], 3.0 * 30 / 180, places=2)
        self.assertAlmostEqual(by["no_data"]["cost"], 2.0 * 40 / 120 + 2.0, places=2)
        self.assertEqual(by["no_data"]["periods"], 1)                      # KXG; KXB is mostly not a candidate
        self.assertAlmostEqual(sum(x["cost"] for x in hs["reasons"]), 13.0, places=1)
        named = 1 - (by["no_data"]["cost"] + by["selected"]["cost"]) / 13.0
        self.assertAlmostEqual(hs["named_share"], round(named, 3), places=2)
        self.assertEqual(cp._top_reason([r for r in self.rows if r["t"] == "KXE-1"]),
                         {"reason": "sel:cutoff:its wave list's stop", "share": round(55 / 60, 3)})
        out = {"window": {"days": 28, "from": "a", "to": "b"}, "periods": 8,
               "captured": {"n": 8, "same_hour": 1, "cost": 13.0, "cost_day": 0.46},
               "families": [{"family": "Fam KXA", "n": 1, "same_hour": 0, "cost": 3.0, "cost_day": 0.11,
                             "starts": 1, "top_share": 1.0, "top_start": "x",
                             "held_by": cp._top_reason([self.rows[0]])}],
               "series": [{"series": "KXE", "family": "Fam KXE", "n": 1, "cost": 1.0, "cost_day": 0.04,
                           "starts": 1, "top_share": 1.0, "top_start": "x",
                           "held_by": cp._top_reason([self.rows[4]])}],
               "held": dict(hs, scan={"events_files": 1, "guard_files": 1, "secs": 0.1, "resets": 1,
                                      "days_missing": ["2026-11-20"]})}
        lines = []
        cp.render(out, lines.append)
        md = "\n".join(lines)
        self.assertIn("Why it waited (R-261212-12; IMM_REVIEW_CAPTURE_GUARDS=0 turns it off)", md)
        self.assertIn("| guard: vercel_fair | 0 | $0 | $0.02 | 4% | KXA $0.02 |", md)
        self.assertIn("| selection: cutoff (its wave list's stop) |", md)
        self.assertIn("Largest one's share | Mostly held by |", md)
        self.assertIn("| 100% (x) | selected, no guard (69%) |", md)
        ser = next(x for x in lines if x.startswith("- KXE"))
        self.assertTrue(ser.endswith("; held by selection: cutoff (its wave list's stop) (92%)"), ser)
        self.assertIn("no selection_events file for 2026-11-20", md)

    def test_the_switch_and_a_failure_leave_the_lag_standing(self):
        fs = FilesTests("test_run_measures_and_renders")
        fs.d, (fs.start, fs.end) = self.d, cp.window(DAY)
        fs.seed()
        out = cp.run(DAY, self.d, fam)
        self.assertEqual(out["held"]["scan"]["periods"], 1)                 # gold, 7 h late; no rows that day
        with mock.patch.dict(os.environ, {cp.GUARDS_ENV: "0"}):
            off = cp.run(DAY, self.d, fam)
        self.assertNotIn("held", off)
        self.assertEqual(off["captured"], out["captured"])
        with mock.patch.object(cp, "attribute", side_effect=ValueError("boom")):
            bad = cp.run(DAY, self.d, fam)
        self.assertEqual(bad["held"], {"scan": {"error": "ValueError: boom"}})
        self.assertEqual(bad["captured"], out["captured"])
        lines = []
        cp.render(bad, lines.append)
        self.assertIn("- Why it waited: ERROR ValueError: boom (the lag above stands", "\n".join(lines))
        empty = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, empty, True)
        for n in (cp.PROGRAMS_FILE, cp.HOURLY_FILE):
            shutil.copy(os.path.join(self.d, n), empty)
        none = cp.run(DAY, empty, fam)
        self.assertEqual(none["held"], {"scan": {"periods": 1, "missing": "no selection_events_*.jsonl"}})
        lines = []
        cp.render(none, lines.append)
        self.assertIn("Why it waited: not read, no selection_events_*.jsonl in the status dir", "\n".join(lines))

    def test_field_reads_a_row_without_parsing_it(self):
        line = json.dumps({"ticker": "KXA-1", "decision": None, "inputs": {"run_id": "x"}, "run_id": "r9"}).encode()
        self.assertEqual(cp._field(line, b'"ticker": "'), "KXA-1")
        self.assertIsNone(cp._field(line, b'"decision": "'))                 # null
        self.assertIsNone(cp._field(line, b'"guard": "'))                    # missing
        self.assertEqual(cp._field(line, b'"run_id": "', last=True), "r9")
        self.assertEqual(cp._field(line, b'"run_id": "'), "x")


if __name__ == "__main__":
    unittest.main()
