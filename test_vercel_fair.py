"""Tests for vercel_fair (the pre-D Vercel gate's fair values)."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import math
import os
import statistics
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import vercel_fair as vf


def history(lab_metric, days, start=date(2026, 7, 20), base=20.0, step=None):
    """A synthetic export table: one (lab, metric) series of `days` values."""
    vals = {}
    for i in range(days):
        d = (start + timedelta(days=i)).isoformat()
        vals[d] = base + (step(i) if step else 0.0)
    return {lab_metric: vals}


class TestTickersAndStrikes(unittest.TestCase):
    def test_measured_day_by_series(self):
        self.assertEqual(vf.measured_day("KXOPENVREQ-28SEP26"), date(2026, 9, 28))
        self.assertEqual(vf.measured_day("KXOPENVREQ-05OCT26"), date(2026, 10, 5))
        # open-weights: YYMMMDD is the day AFTER D
        self.assertEqual(vf.measured_day("KXOPENSOURCESHARE-26SEP29"), date(2026, 9, 28))
        self.assertIsNone(vf.measured_day("KXOPENVREQ-31SEP26"))
        self.assertIsNone(vf.measured_day("KXFOO-28SEP26"))
        self.assertIsNone(vf.measured_day("KXOPENVREQ"))

    def test_event_ticker_round_trip(self):
        for ev in ("KXOPENVREQ-28SEP26", "KXANTHVSPEND-05OCT26", "KXOPENSOURCESHARE-26SEP29"):
            s = ev.split("-")[0]
            self.assertEqual(vf.event_ticker_for(s, vf.measured_day(ev)), ev)

    def test_strike_and_rounding_threshold(self):
        self.assertEqual(vf.strike_of("KXANTHVREQ-28SEP26-T5P5"), 5.5)
        self.assertEqual(vf.strike_of("KXOPENVREQ-28SEP26-T21"), 21.0)
        self.assertEqual(vf.strike_of("KXOPENSOURCESHARE-26SEP29-T67.5"), 67.5)
        self.assertIsNone(vf.strike_of("KXOPENVREQ-28SEP26-B21"))
        # strictly above K after rounding to 1 dp (half up)
        self.assertAlmostEqual(vf.yes_threshold(5.5), 5.55)
        self.assertAlmostEqual(vf.yes_threshold(21.0), 21.05)
        self.assertAlmostEqual(vf.yes_threshold(72.25), 72.25)


class TestFairModel(unittest.TestCase):
    def test_entry_uses_h_day_changes_widened(self):
        # alternating +1 / -1 day to day -> every 2-day change is 0, every
        # 1-day change +-1
        tab = history(("openai", "requests"), 80, step=lambda i: 1.0 if i % 2 else 0.0)
        dates = sorted(tab[("openai", "requests")])
        x = vf.series_values(tab, "KXOPENVREQ", dates)
        last = date.fromisoformat(dates[-1])
        e2 = vf.fair_entry(x, last + timedelta(days=2), last, widen=1.5)
        self.assertEqual(e2["h"], 2)
        self.assertEqual(set(e2["errs"]), {0.0})
        e1 = vf.fair_entry(x, last + timedelta(days=1), last, widen=1.5)
        self.assertEqual(set(e1["errs"]), {-1.5, 1.5})             # +-1 widened
        self.assertIsNone(vf.fair_entry(x, last, last, widen=1.5))  # h < 1
        short = {d: v for d, v in list(x.items())[-10:]}
        self.assertIsNone(vf.fair_entry(short, last + timedelta(days=2), last, 1.5))

    def test_p_yes_counts_the_sample(self):
        entry = {"x_l": 20.0, "errs": [-1.0, -0.5, 0.0, 0.5, 1.0] * 4}
        self.assertAlmostEqual(vf.p_yes(entry, 20.0), 8 / 20)   # needs >= 20.05
        self.assertAlmostEqual(vf.p_yes(entry, 19.0), 16 / 20)  # 19.0 is not > 19
        self.assertAlmostEqual(vf.p_yes(entry, 18.9), 0.99)     # all -> clipped
        self.assertAlmostEqual(vf.p_yes(entry, 25.0), 0.01)

    def test_open_weights_sum(self):
        tab = {("deepseek", "tokens"): {"2026-09-01": 30.0},
               ("zai", "tokens"): {"2026-09-01": 20.0},
               ("openai", "tokens"): {"2026-09-01": 40.0}}
        x = vf.series_values(tab, "KXOPENSOURCESHARE", ["2026-09-01"])
        self.assertEqual(x["2026-09-01"], 50.0)
        # baseten's Elephant-1 / Mammoth-1 count as open weights (2026-10-21)
        tab[("baseten", "tokens")] = {"2026-09-01": 0.5}
        x = vf.series_values(tab, "KXOPENSOURCESHARE", ["2026-09-01"])
        self.assertEqual(x["2026-09-01"], 50.5)
        # so does reflection's Beam 1.0 (Vercel's chart since D = 10/20)
        tab[("reflection", "tokens")] = {"2026-09-01": 6.0}
        x = vf.series_values(tab, "KXOPENSOURCESHARE", ["2026-09-01"])
        self.assertEqual(x["2026-09-01"], 56.5)

    def test_write_fair_file_keys_events_by_ticker(self):
        tab = {}
        for s, (lab, met) in vf.LAB_SERIES.items():
            tab.update(history((lab, met), 80, start=date(2026, 7, 10), base=20.0,
                               step=lambda i: (i % 5) * 0.3))
        for lab in vf.OPEN_WEIGHT_LABS[:2]:
            tab.update(history((lab, "tokens"), 80, start=date(2026, 7, 10), base=30.0))
        now = datetime(2026, 9, 27, 18, 0, tzinfo=timezone.utc)
        path = os.path.join(tempfile.mkdtemp(), "vf.json")
        with mock.patch.object(vf, "RUN_ANCHOR", False):     # the 9/27 model
            n, miss, mode = vf.write_fair_file(path, now=now, tab=tab)
        self.assertEqual((n, miss, mode), (8 * vf.HORIZON_DAYS, 0, "complete"))
        data = json.load(open(path, encoding="utf-8"))
        e = data["entries"]["KXOPENVREQ-28SEP26"]
        self.assertEqual((e["d"], e["last"], e["h"]), ("2026-09-28", "2026-09-26", 2))
        self.assertEqual(e["anchor"], "complete")
        self.assertIn("KXOPENSOURCESHARE-26SEP29", data["entries"])
        self.assertEqual(data["model"]["lab_widen"], vf.LAB_WIDEN)

    def test_fetch_uses_a_fresh_distinct_to(self):
        r = mock.Mock()
        r.json.return_value = {"rows": [
            {"date": "2026-09-26", "name": "openai", "metric": "requests", "share_percent": 18.9},
            {"date": "2026-09-26", "name": "openai", "metric": "imageCount", "share_percent": 50}]}
        r.raise_for_status.return_value = None
        now = datetime(2026, 9, 27, 18, 7, tzinfo=timezone.utc)
        with mock.patch.object(vf.requests, "get", return_value=r) as g:
            tab = vf.fetch_labs(now)
        params = g.call_args.kwargs["params"]
        self.assertEqual((params["dataset"], params["modality"]), ("labs", "all"))
        self.assertGreater(params["to"], "2026-09-27")            # a distinct cache key
        self.assertEqual(tab, {("openai", "requests"): {"2026-09-26": 18.9}})
        r.json.return_value = {"rows": []}
        with mock.patch.object(vf.requests, "get", return_value=r):
            with self.assertRaises(RuntimeError):
                vf.fetch_labs(now)

    def test_the_cache_key_turns_over_each_minute(self):
        # 2026-11-24 (Jack: "do 1 - 3"): the IMM reads every 60 s, so the
        # `to` cache key is per minute -- per 5 minutes before, and a faster
        # read inside the same slot got the cached copy
        r = mock.Mock()
        r.json.return_value = {"rows": [
            {"date": "2026-09-26", "name": "openai", "metric": "requests", "share_percent": 18.9}]}
        r.raise_for_status.return_value = None
        tos = []
        for hh, mm, ss in ((18, 7, 5), (18, 7, 55), (18, 8, 0), (18, 9, 0)):
            with mock.patch.object(vf.requests, "get", return_value=r) as g:
                vf.fetch_labs(datetime(2026, 9, 27, hh, mm, ss, tzinfo=timezone.utc),
                              days_back=1)
            tos.append(g.call_args.kwargs["params"]["to"])
        self.assertEqual(tos[0], tos[1])                     # the same minute
        self.assertEqual(len(set(tos)), 3)
        self.assertTrue(all(t > "2026-09-27" for t in tos))


NOW = datetime(2026, 9, 27, 18, 0, tzinfo=timezone.utc)     # tau = 1080 min


def lab_table(today_block=True, today_val=30.0):
    """80 days of history for every series (ending 9/26) + an optional
    running block for 9/27 (117 rows, like the export's)."""
    tab = {}
    for _s, (lab, met) in vf.LAB_SERIES.items():
        tab.update(history((lab, met), 80, start=date(2026, 7, 9), base=20.0,
                           step=lambda i: (i % 5) * 0.3))
    for lab in vf.OPEN_WEIGHT_LABS[:2]:
        tab.update(history((lab, "tokens"), 80, start=date(2026, 7, 9), base=30.0))
    if today_block:
        for i in range(39):
            for met in ("spend", "requests", "tokens"):
                tab.setdefault((f"lab{i}", met), {})["2026-09-27"] = 0.1
        for _s, (lab, met) in vf.LAB_SERIES.items():
            tab[(lab, met)]["2026-09-27"] = today_val
        for lab in vf.OPEN_WEIGHT_LABS[:2]:
            tab[(lab, "tokens")]["2026-09-27"] = today_val
    return tab


def calib(days=3, delta=-2.0, minute=1080.0):
    """Calibration days ending 9/26 with final - running = delta + (0,
    +0.5, -0.5, ...) at the pass a minute before `minute`."""
    out = {}
    for j in range(days):
        d = (date(2026, 9, 26) - timedelta(days=j)).isoformat()
        off = (0.0, 0.5, -0.5, 1.0, -1.0)[j % 5]
        fin = {s: 20.0 for s in vf.ALL_SERIES}
        run = {s: 20.0 - delta - off for s in vf.ALL_SERIES}
        out[d] = {"final": fin, "run": [(minute - 1.0, run), (minute + 30.0, dict(fin))]}
    return out


class TestRunningAnchor(unittest.TestCase):
    """Jack 2026-10-01: "yes anchor the fair on D-1's running share"."""

    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "vf.json")

    def _write(self, **kw):
        kw.setdefault("now", NOW)
        kw.setdefault("tab", lab_table())
        res = vf.write_fair_file(self.path, **kw)
        with open(self.path, encoding="utf-8") as f:
            return res, json.load(f)

    def test_run_entry_convolves_delta_and_k_day_changes(self):
        tab = history(("openai", "requests"), 80, step=lambda i: 1.0 if i % 2 else 0.0)
        dates = sorted(tab[("openai", "requests")])
        x = vf.series_values(tab, "KXOPENVREQ", dates)
        today = date.fromisoformat(dates[-1]) + timedelta(days=1)
        with mock.patch.object(vf, "RUN_WIDEN", 1.0):
            e1 = vf.run_entry(x, 25.0, [-1.0, 0.0, 1.0], today + timedelta(days=1),
                              today, widen=1.0)
            e2 = vf.run_entry(x, 25.0, [-1.0, 0.0, 1.0], today + timedelta(days=2),
                              today, widen=1.0)
        self.assertEqual((e1["x_l"], e1["h"], e1["calib_days"]), (25.0, 1, 3))
        # 1-day changes +-1, deltas -1/0/+1: every pairing
        self.assertEqual(set(e1["errs"]), {-2.0, -1.0, 0.0, 1.0, 2.0})
        self.assertEqual(e1["n"], len(e1["errs"]))
        self.assertEqual(set(e2["errs"]), {-1.0, 0.0, 1.0})    # 2-day changes 0
        # widening: delta about its mean, the changes about their median
        e3 = vf.run_entry(x, 25.0, [1.0, 2.0, 3.0], today + timedelta(days=2),
                          today, widen=1.0)
        self.assertEqual(set(e3["errs"]), {2.0 - 1.5, 2.0, 2.0 + 1.5})
        self.assertAlmostEqual(e3["delta_mean"], 2.0)
        self.assertIsNone(vf.run_entry(x, 25.0, [0.0, 1.0], today + timedelta(days=1),
                                       today, widen=1.0))     # < RUN_MIN_DAYS
        self.assertIsNone(vf.run_entry(x, 25.0, [0.0] * 3, today, today, 1.0))

    def test_writes_running_entries_past_the_start(self):
        # the running anchor's mechanics on the plain model: lab_table's 5-day
        # cycle is not a weekly one, and the weekday term (all series since
        # 2026-11-02) reads it as noise
        with mock.patch.object(vf, "DOW_SERIES", frozenset()), \
                mock.patch.object(vf, "LOG_SERIES", frozenset()):
            (n, miss, mode), data = self._write(calib=calib(delta=-2.0))
        self.assertEqual((n, miss, mode), (8 * vf.HORIZON_DAYS, 0, "run"))
        e = data["entries"]["KXOPENVREQ-28SEP26"]               # D-1 = today
        self.assertEqual((e["anchor"], e["last"], e["h"]), ("run", "2026-09-27@run", 1))
        self.assertEqual(e["x_l"], 30.0)                        # today's running share
        self.assertAlmostEqual(e["delta_mean"], -2.0)
        self.assertEqual(e["tau_min"], 1080.0)
        self.assertEqual(data["entries"]["KXOPENVREQ-29SEP26"]["h"], 2)
        # the fair follows the running share, not yesterday's 20-ish close
        self.assertGreater(vf.p_yes(e, 26.0), 0.9)
        # open-weights: the summed running token share of the open-weight labs
        self.assertEqual(data["entries"]["KXOPENSOURCESHARE-26SEP29"]["x_l"], 60.0)
        self.assertEqual(data["anchor"]["mode"], "run")
        self.assertEqual(data["anchor"]["delta_n"]["KXOPENVREQ"], 3)

    def test_complete_anchor_before_the_start(self):
        early = datetime(2026, 9, 27, 0, 40, tzinfo=timezone.utc)
        (n, miss, mode), data = self._write(now=early, tab=lab_table(today_block=False),
                                            calib={})
        self.assertEqual((n, mode), (8 * vf.HORIZON_DAYS, "complete"))
        e = data["entries"]["KXOPENVREQ-28SEP26"]
        self.assertEqual((e["anchor"], e["last"], e["h"]), ("complete", "2026-09-26", 2))

    def test_fails_closed_without_a_running_block_or_calibration(self):
        (n, miss, mode), data = self._write(tab=lab_table(today_block=False),
                                            calib=calib())
        self.assertEqual((n, miss, mode), (0, 8, "fail:block"))
        self.assertEqual(data["entries"], {})
        (n, miss, mode), _ = self._write(calib=calib(days=2))
        self.assertEqual((n, miss, mode), (0, 8, "fail:calib"))
        (n, miss, mode), _ = self._write(calib={})
        self.assertEqual((n, mode), (0, "fail:calib"))
        # no calibration pass within RUN_TAU_TOL_MIN of now
        (n, miss, mode), _ = self._write(calib=calib(minute=1080.0 + 60))
        self.assertEqual((n, mode), (0, "fail:calib"))
        # one series short of days: only it goes without
        c = calib()
        for day in c.values():
            for _m, vals in day["run"]:
                vals.pop("KXDEEPVREQ", None)
        (n, miss, mode), data = self._write(calib=c)
        self.assertEqual((n, miss, mode), (7 * vf.HORIZON_DAYS, 1, "run"))
        self.assertNotIn("KXDEEPVREQ-28SEP26", data["entries"])

    def test_kill_switch_keeps_the_complete_anchor(self):
        with mock.patch.object(vf, "RUN_ANCHOR", False):
            (n, miss, mode), data = self._write(calib={})
        self.assertEqual((n, mode), (8 * vf.HORIZON_DAYS, "complete"))
        self.assertEqual(data["entries"]["KXOPENVREQ-28SEP26"]["x_l"],
                         round(lab_table()[("openai", "requests")]["2026-09-26"], 4))

    def test_block_usable(self):
        self.assertTrue(vf.block_usable(117, 117))
        self.assertTrue(vf.block_usable(100, 120))
        self.assertFalse(vf.block_usable(20, 117))      # the first minutes of a day
        self.assertFalse(vf.block_usable(90, 120))      # < 80% of yesterday's
        self.assertFalse(vf.block_usable(50, 50))       # < RUN_MIN_ROWS


def logger_pass(t, blocks):
    return json.dumps({"t": t, "cache": "MISS", "age": "0", "labs": blocks},
                      separators=(",", ":"))


def block(openai_req, rows=117):
    b = {f"lab{i}|spend": 0.1 for i in range(rows - 1)}
    b["openai|requests"] = openai_req
    return b


class TestLoggerCalibration(unittest.TestCase):
    """load_calibration reads the vercel-logger's per-day export files."""

    def setUp(self):
        import gzip
        self.dir = tempfile.mkdtemp()
        vf._parsed_files.clear()
        # 9/25 (gzipped): a degenerate 00:05 block, then 20.0 at 06:00, 24.0 at 12:00
        with gzip.open(os.path.join(self.dir, "export_2026-09-25.jsonl.gz"), "wt",
                       encoding="utf-8") as f:
            f.write(logger_pass("2026-09-25T00:05:00+00:00",
                                {"2026-09-24": block(1.0), "2026-09-25": block(99.0, 10)}) + "\n")
            f.write(logger_pass("2026-09-25T06:00:10+00:00",
                                {"2026-09-24": block(1.0), "2026-09-25": block(20.0)}) + "\n")
            f.write(logger_pass("2026-09-25T12:00:00+00:00",
                                {"2026-09-24": block(1.0), "2026-09-25": block(24.0)}) + "\n")
        # 9/26 (plain): 9/25's block settles 22.0 by 02:00, revised 23.0 after 14:00
        with open(os.path.join(self.dir, "export_2026-09-26.jsonl"), "w",
                  encoding="utf-8") as f:
            f.write(logger_pass("2026-09-26T00:30:00+00:00",
                                {"2026-09-25": block(21.5), "2026-09-26": block(30.0)}) + "\n")
            f.write(logger_pass("2026-09-26T03:00:00+00:00",
                                {"2026-09-25": block(22.0), "2026-09-26": block(31.0)}) + "\n")
            f.write("not json\n")
            f.write(logger_pass("2026-09-26T15:00:00+00:00",
                                {"2026-09-25": block(23.0), "2026-09-26": block(32.0)}) + "\n")

    def test_finals_and_running_paths(self):
        cal = vf.load_calibration(date(2026, 9, 26), self.dir)
        self.assertEqual(list(cal), ["2026-09-25"])          # 9/26 has no next-day file
        c = cal["2026-09-25"]
        self.assertEqual(c["final"]["KXOPENVREQ"], 22.0)     # 02:00-14:00Z read
        self.assertEqual([round(m) for m, _v in c["run"]], [360, 720])   # degenerate block out
        self.assertEqual(vf.delta_samples(cal, "KXOPENVREQ", 365.0), [2.0])
        self.assertEqual(vf.delta_samples(cal, "KXOPENVREQ", 715.0), [-2.0])
        self.assertEqual(vf.delta_samples(cal, "KXOPENVREQ", 540.0), [])   # no pass near
        # the next day's file is today's: only its final window is read
        cal2 = vf.load_calibration(date(2026, 9, 27), self.dir)
        self.assertEqual(sorted(cal2), ["2026-09-25"])
        self.assertEqual(vf.load_calibration(date(2026, 9, 27), self.dir + "-missing"), {})

    def test_parse_skips_lines_outside_the_final_window(self):
        p = os.path.join(self.dir, "export_2026-09-26.jsonl")
        out = vf.parse_logger_day(p, date(2026, 9, 26), want_run=False)
        self.assertEqual(out["run"], [])
        self.assertEqual(out["prev_final"]["KXOPENVREQ"], 22.0)
        full = vf.parse_logger_day(p, date(2026, 9, 26), want_run=True)
        self.assertEqual([v["KXOPENVREQ"] for _m, v in full["run"]], [30.0, 31.0, 32.0])


def weekly_open(days=120, start=date(2026, 6, 1), weekday=60.0, weekend=75.0, wiggle=True):
    """An open-weights-like series: `weekday` Mon-Fri, `weekend` Sat/Sun, with
    an alternating +-0.5 wiggle so the change sample is not degenerate."""
    vals = {}
    for i in range(days):
        d = start + timedelta(days=i)
        v = weekend if d.weekday() >= 5 else weekday
        vals[d.isoformat()] = v + ((0.5 if i % 2 else -0.5) if wiggle else 0.0)
    return vals


class TestWeekdayAndMeanReversion(unittest.TestCase):
    """Jack 2026-10-05: "fix open-weight shares and Moonshot"."""

    def test_defaults(self):
        if os.environ.get("IMM_VERCEL_HORIZON_DAYS") is None:
            self.assertEqual(vf.HORIZON_DAYS, 4)
        # every series since the 2026-11-02 re-fit (GOOG / DEEP / ANTH requests
        # from 2026-10-11), Google / Anthropic requests in log space ("ship C3")
        self.assertEqual(vf.DOW_SERIES, frozenset(vf.ALL_SERIES))
        self.assertEqual(vf.LOG_SERIES, frozenset({"KXGOOGVREQ", "KXANTHVREQ"}))
        self.assertEqual(vf.MR_SERIES, frozenset({"KXMOONVSPEND"}))
        self.assertEqual(vf.SQRT_SERIES, frozenset({"KXMOONVSPEND"}))

    def test_lab_series_take_the_weekday_term(self):
        # Jack 2026-11-02 ("Re-fit weekday term", "ship C3"): every lab series
        # carries the weekday term; in log space the weekend effect is a
        # ratio, 75 / 60, in level space 15 pp
        x = weekly_open()
        fri = max(date.fromisoformat(d) for d in x if date.fromisoformat(d).weekday() == 4)
        x = {d: v for d, v in x.items() if d <= fri.isoformat()}
        sun = fri + timedelta(days=2)
        for s in sorted(set(vf.LAB_SERIES) - vf.SQRT_SERIES):
            e = vf.fair_entry(x, sun, fri, 1.0, s)
            log = s in vf.LOG_SERIES
            self.assertEqual(e["adj"]["space"], "log" if log else "level", msg=s)
            self.assertAlmostEqual(e["adj"]["dow"], math.log(75.0 / 60.0) if log else 15.0,
                                   delta=0.01 if log else 0.6, msg=s)
            self.assertAlmostEqual(e["x_l"] + statistics.median(e["errs"]), 75.0,
                                   delta=1.0, msg=s)
        self.assertEqual(sum(s in vf.LOG_SERIES for s in vf.LAB_SERIES), 2)
        # the env knobs restore the old plain series
        with mock.patch.object(vf, "DOW_SERIES", frozenset()), \
                mock.patch.object(vf, "LOG_SERIES", frozenset()):
            self.assertNotIn("adj", vf.fair_entry(x, sun, fri, 1.0, "KXOPENVREQ"))

    def test_a_shrinking_weekly_cycle_scales_in_log_space(self):
        # KXGOOGVREQ-02NOV26: a share that halves over the season with a
        # weekly cycle in proportion to it (Sat x0.82, Sun x0.95, Mon x1.05).
        # The level-space term keeps the Saturday dip in pp from when the share
        # was high, so a Saturday anchor priced Monday too high (12.25 off
        # 8.80 on 10/31; Monday settled 9.82); in log space the dip scales.
        start, mult = date(2026, 5, 1), {5: 0.82, 6: 0.95, 0: 1.05}
        x = {}
        for i in range(150):
            d = start + timedelta(days=i)
            wiggle = 1.0 + (0.01 if i % 2 else -0.01)
            x[d.isoformat()] = 18.0 * 0.5 ** (i / 150) * mult.get(d.weekday(), 1.0) * wiggle
        sat = max(date.fromisoformat(d) for d in x if date.fromisoformat(d).weekday() == 5)
        mon = sat + timedelta(days=2)
        truth = 18.0 * 0.5 ** ((mon - start).days / 150) * 1.05
        x = {d: v for d, v in x.items() if d <= sat.isoformat()}
        e = vf.fair_entry(x, mon, sat, 1.5, "KXGOOGVREQ")
        with mock.patch.object(vf, "LOG_SERIES", frozenset()):
            lvl = vf.fair_entry(x, mon, sat, 1.5, "KXGOOGVREQ")
        med = e["x_l"] + statistics.median(e["errs"])
        med_lvl = lvl["x_l"] + statistics.median(lvl["errs"])
        self.assertEqual((e["adj"]["space"], lvl["adj"]["space"]), ("log", "level"))
        self.assertGreater(med_lvl - truth, 0.3)             # the old overshoot
        self.assertLess(abs(med - truth), 0.5 * (med_lvl - truth))
        self.assertLess(abs(med - truth), 0.25)
        # a share at 0 is read at the floor, not a math error
        self.assertEqual(vf._space("KXGOOGVREQ")[0](0.0), math.log(vf.LOG_FLOOR))

    def test_dow_profile_of_a_weekly_pattern(self):
        z = weekly_open(wiggle=False)
        last = date.fromisoformat(max(z))
        prof = vf.dow_profile(z, last)
        self.assertAlmostEqual(prof[6] - prof[4], 15.0, places=6)     # Sun - Fri
        self.assertAlmostEqual(prof[0] - prof[4], 0.0, places=6)
        self.assertAlmostEqual(sum(prof.values()), 0.0, places=6)
        # without every weekday there is no profile
        short = {d: v for d, v in z.items() if d > (last - timedelta(days=8)).isoformat()}
        self.assertEqual(set(vf.dow_profile(short, last).values()), {0.0})

    def test_a_friday_anchor_prices_a_sunday_d(self):
        x = weekly_open()
        fri = max(date.fromisoformat(d) for d in x if date.fromisoformat(d).weekday() == 4)
        x = {d: v for d, v in x.items() if d <= fri.isoformat()}
        sun = fri + timedelta(days=2)
        e = vf.fair_entry(x, sun, fri, 1.0, vf.OPEN_SERIES)
        self.assertAlmostEqual(e["x_l"] + statistics.median(e["errs"]), 75.0, delta=1.0)
        self.assertEqual(e["adj"]["space"], "level")
        self.assertAlmostEqual(e["adj"]["dow"], 15.0, delta=0.6)
        with mock.patch.object(vf, "DOW_SERIES", frozenset()):
            old = vf.fair_entry(x, sun, fri, 1.0, vf.OPEN_SERIES)
        self.assertNotIn("adj", old)
        self.assertLess(old["x_l"] + statistics.median(old["errs"]), 66.0)
        # running anchor: Friday's running share, Thursday the last complete day
        xt = {d: v for d, v in x.items() if d < fri.isoformat()}
        with mock.patch.object(vf, "RUN_WIDEN", 1.0):
            r = vf.run_entry(xt, 60.0, [0.0, 0.0, 0.0], sun, fri, 1.0, vf.OPEN_SERIES)
        self.assertEqual((r["x_l"], r["h"]), (60.0, 2))
        self.assertAlmostEqual(r["x_l"] + statistics.median(r["errs"]), 75.0, delta=1.0)

    def test_moonshot_rebound_is_priced_in_sqrt_space(self):
        # a share that sits at 12 and drops to 2 for one day in every 5
        start = date(2026, 6, 1)
        vals = {(start + timedelta(days=i)).isoformat(): (2.0 if i % 5 == 0 else 12.0)
                for i in range(100)}
        last = start + timedelta(days=95)                       # a dip day
        x = {d: v for d, v in vals.items() if d <= last.isoformat()}
        d1 = last + timedelta(days=1)
        e = vf.fair_entry(x, d1, last, 1.5, "KXMOONVSPEND")
        self.assertEqual((e["x_l"], e["adj"]["space"]), (2.0, "sqrt"))
        self.assertLess(e["adj"]["mr_slope"], -0.5)
        self.assertGreater(e["x_l"] + statistics.median(e["errs"]), 8.0)
        self.assertGreaterEqual(min(e["x_l"] + v for v in e["errs"]), -1e-9)
        with mock.patch.object(vf, "MR_SERIES", frozenset()), \
                mock.patch.object(vf, "SQRT_SERIES", frozenset()), \
                mock.patch.object(vf, "DOW_SERIES", frozenset()):
            old = vf.fair_entry(x, d1, last, 1.5, "KXMOONVSPEND")
        self.assertNotIn("adj", old)
        self.assertLess(old["x_l"] + statistics.median(old["errs"]), 4.0)   # sticks at the dip
        self.assertLess(min(old["x_l"] + v for v in old["errs"]), 0.0)      # mass below zero
        # running anchor: the same rebound off a dipped running share
        with mock.patch.object(vf, "RUN_WIDEN", 1.0):
            r = vf.run_entry({d: v for d, v in x.items() if d < last.isoformat()}, 2.0,
                             [0.0, 0.0, 0.0], d1, last, 1.5, "KXMOONVSPEND")
        self.assertGreater(r["x_l"] + statistics.median(r["errs"]), 8.0)
        self.assertGreaterEqual(min(r["x_l"] + v for v in r["errs"]), -1e-9)

    def test_plain_series_are_unchanged(self):
        # a series with none of the terms (none since 2026-11-02 by default;
        # the env knobs can make one) is the plain h-day change sample
        tab = history(("openai", "requests"), 80, step=lambda i: (i % 7) * 0.4 + (i % 3) * 0.2)
        dates = sorted(tab[("openai", "requests")])
        x = vf.series_values(tab, "KXOPENVREQ", dates)
        last = date.fromisoformat(dates[-1])
        plain = (mock.patch.object(vf, "DOW_SERIES", frozenset()),
                 mock.patch.object(vf, "LOG_SERIES", frozenset()))
        for p in plain:
            p.start()
            self.addCleanup(p.stop)
        for h in (1, 2, 3):
            e = vf.fair_entry(x, last + timedelta(days=h), last, 1.5, "KXOPENVREQ")
            ch = vf.change_sample(x, last, h)
            med = statistics.median(ch)
            want = sorted(round(med + 1.5 * (c - med), 4) for c in ch)
            self.assertEqual(len(e["errs"]), len(want))
            for a, b in zip(e["errs"], want):
                self.assertAlmostEqual(a, b, places=4)
            self.assertNotIn("adj", e)

    def test_file_carries_the_model_and_the_adjustments(self):
        path = os.path.join(tempfile.mkdtemp(), "vf.json")
        with mock.patch.object(vf, "RUN_ANCHOR", False):
            n, miss, mode = vf.write_fair_file(path, now=NOW, tab=lab_table(today_block=False))
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual((n, miss, mode), (8 * vf.HORIZON_DAYS, 0, "complete"))
        m = data["model"]
        self.assertEqual((m["dow_series"], m["mr_series"], m["sqrt_series"], m["log_series"]),
                         (sorted(vf.ALL_SERIES), ["KXMOONVSPEND"], ["KXMOONVSPEND"],
                          ["KXANTHVREQ", "KXGOOGVREQ"]))
        self.assertEqual((m["season_days"], m["mr_trail_days"], m["open_widen"]),
                         (vf.SEASON_DAYS, vf.MR_TRAIL_DAYS, vf.OPEN_WIDEN))
        spaces = {ev: data["entries"][ev]["adj"]["space"] for ev in (
            "KXOPENSOURCESHARE-26SEP29", "KXMOONVSPEND-28SEP26", "KXOPENVREQ-28SEP26",
            "KXGOOGVREQ-28SEP26")}                                    # all carry it (11/02)
        self.assertEqual(spaces, {"KXOPENSOURCESHARE-26SEP29": "level",
                                  "KXMOONVSPEND-28SEP26": "sqrt",
                                  "KXOPENVREQ-28SEP26": "level", "KXGOOGVREQ-28SEP26": "log"})

    def test_history_read_covers_the_weekday_window(self):
        r = mock.Mock()
        r.json.return_value = {"rows": [
            {"date": "2026-09-26", "name": "openai", "metric": "requests", "share_percent": 18.9}]}
        r.raise_for_status.return_value = None
        now = datetime(2026, 9, 27, 18, 7, tzinfo=timezone.utc)
        with mock.patch.object(vf.requests, "get", return_value=r) as g:
            vf.fetch_labs(now)
        back = max(vf.HISTORY_DAYS, vf.SEASON_DAYS) + 10
        self.assertEqual(g.call_args.kwargs["params"]["from"],
                         (now.date() - timedelta(days=back)).isoformat())


class TestFetchTable(unittest.TestCase):
    def setUp(self):
        vf._hist.update(day=None, at=0.0, tab=None, chart=None)
        self.addCleanup(vf._hist.update, day=None, at=0.0, tab=None, chart=None)
        self.addCleanup(vf._chart_state.update, source="labs")

    def test_history_once_a_day_then_a_short_fresh_read(self):
        now = datetime(2026, 9, 27, 18, 0, tzinfo=timezone.utc)
        long_tab = {("openai", "requests"): {"2026-09-26": 20.0, "2026-09-27": 25.0},
                    ("zai", "tokens"): {"2026-09-27": 3.0}}
        short_tab = {("openai", "requests"): {"2026-09-26": 20.0, "2026-09-27": 26.0}}
        calls, chart_calls = [], []

        def fake(now_, timeout=30, days_back=None):
            calls.append(days_back)
            return long_tab if days_back is None else short_tab

        def fake_chart(now_, timeout=30, days_back=None):
            chart_calls.append(days_back)
            return ({"2026-09-26": 60.0, "2026-09-27": 61.0} if days_back is None
                    else {"2026-09-26": 60.5, "2026-09-27": 62.0})
        with mock.patch.object(vf, "fetch_labs", side_effect=fake), \
                mock.patch.object(vf, "fetch_weight_class", side_effect=fake_chart):
            t1 = vf.fetch_table(now)
            t2 = vf.fetch_table(now)
            vf._hist["at"] -= vf.HISTORY_REFRESH_SECS + 1
            vf.fetch_table(now)
            vf.fetch_table(now + timedelta(days=1))
        self.assertEqual(calls, [None, 1, None, None])
        self.assertEqual(chart_calls, [None, 1, None, None])     # the chart in step
        self.assertEqual(t1[("openai", "requests")]["2026-09-27"], 25.0)
        self.assertEqual(t2[("openai", "requests")]["2026-09-27"], 26.0)
        # today's block is exactly the fresh read's: a lab missing from it is gone
        self.assertNotIn("2026-09-27", t2[("zai", "tokens")])
        self.assertEqual(t1[vf.CHART_KEY], {"2026-09-26": 60.0, "2026-09-27": 61.0})
        self.assertEqual(t2[vf.CHART_KEY], {"2026-09-26": 60.5, "2026-09-27": 62.0})

    def test_the_chart_rereads_at_its_own_pace(self):
        # 2026-11-24: the export fresh at every refresh, the weight-class
        # chart at most every CHART_REFRESH_SECS, its last fresh read
        # standing in between; 0 reads it every refresh
        now = datetime(2026, 9, 27, 18, 0, tzinfo=timezone.utc)
        long_tab = {("openai", "requests"): {"2026-09-26": 20.0, "2026-09-27": 25.0}}
        short_tab = {("openai", "requests"): {"2026-09-26": 20.0, "2026-09-27": 26.0}}
        calls, chart_calls = [], []

        def fake(now_, timeout=30, days_back=None):
            calls.append(days_back)
            return long_tab if days_back is None else short_tab

        def fake_chart(now_, timeout=30, days_back=None, metric="tokens"):
            chart_calls.append(days_back)
            return {"2026-09-26": 60.0, "2026-09-27": 61.0 + len(chart_calls)}
        with mock.patch.object(vf, "fetch_labs", side_effect=fake), \
                mock.patch.object(vf, "fetch_weight_class", side_effect=fake_chart), \
                mock.patch.object(vf, "OPEN_SPECS", {vf.OPEN_SERIES: "tokens"}):
            vf.fetch_table(now)                               # the history: both
            t2 = vf.fetch_table(now)                          # fresh: both
            t3 = vf.fetch_table(now)                          # the chart reused
            day, at, last = vf._hist["chart_fresh"]["tokens"]
            vf._hist["chart_fresh"]["tokens"] = (day, at - vf.CHART_REFRESH_SECS - 1, last)
            t4 = vf.fetch_table(now)                          # due again
            with mock.patch.object(vf, "CHART_REFRESH_SECS", 0):
                vf.fetch_table(now)
                vf.fetch_table(now)
        self.assertEqual(calls, [None, 1, 1, 1, 1, 1])
        self.assertEqual(chart_calls, [None, 1, 1, 1, 1])
        self.assertEqual(t2[vf.CHART_KEY]["2026-09-27"], 63.0)
        self.assertEqual(t3[vf.CHART_KEY], t2[vf.CHART_KEY])
        self.assertEqual(t4[vf.CHART_KEY]["2026-09-27"], 64.0)
        self.assertEqual(t3[("openai", "requests")]["2026-09-27"], 26.0)
        self.assertEqual(vf.CHART_REFRESH_SECS, 300)

    def test_an_unreadable_chart_leaves_the_lab_sum(self):
        # Jack 2026-10-22 (the meta coverage gap): the chart is the default
        # source; a failed read drops it for the whole refresh
        now = datetime(2026, 9, 27, 18, 0, tzinfo=timezone.utc)
        labs = {("zai", "tokens"): {"2026-09-26": 3.0, "2026-09-27": 4.0}}
        with mock.patch.object(vf, "fetch_labs", return_value=labs), \
                mock.patch.object(vf, "fetch_weight_class", side_effect=RuntimeError("down")):
            tab = vf.fetch_table(now)
        self.assertNotIn(vf.CHART_KEY, tab)
        self.assertEqual(vf._chart_state["source"], "labs (chart unreadable: RuntimeError)")
        self.assertEqual(vf.open_source_of(tab, ["2026-09-26"]),
                         "labs (chart unreadable: RuntimeError)")
        self.assertEqual(vf.series_values(tab, vf.OPEN_SERIES, ["2026-09-26"]),
                         {"2026-09-26": 3.0})
        # IMM_VERCEL_OPEN_SOURCE=labs: no chart read at all
        with mock.patch.object(vf, "OPEN_SOURCE", "labs"), \
                mock.patch.object(vf, "fetch_labs", return_value=labs), \
                mock.patch.object(vf, "fetch_weight_class", side_effect=AssertionError):
            vf._hist.update(day=None, tab=None, chart=None)
            self.assertNotIn(vf.CHART_KEY, vf.fetch_table(now))
        self.assertEqual(vf._chart_state["source"], "labs")


class TestWeightClassChart(unittest.TestCase):
    """KXOPENSOURCESHARE off Vercel's own Open vs. Closed chart (2026-10-22)."""

    def tearDown(self):
        vf._chart_state.update(source="labs")

    def test_rows_parse_to_the_open_token_share(self):
        r = mock.Mock()
        r.json.return_value = [
            {"day": "2026-10-20T00:00:00.000Z", "metric": "tokens",
             "chef_values": [["Open Weights", 68.338], ["Closed Weights", 31.662]]},
            {"day": "2026-10-20T00:00:00.000Z", "metric": "requests",
             "chef_values": [["Open Weights", 40.0], ["Closed Weights", 60.0]]},
            {"day": "2026-10-21T00:00:00.000Z", "metric": "tokens",       # not in 100
             "chef_values": [["Closed Weights", 1.0], ["Open Weights", 3.0]]},
            {"day": "2026-10-22T00:00:00.000Z", "metric": "tokens", "chef_values": []}]
        r.raise_for_status.return_value = None
        now = datetime(2026, 10, 22, 14, 0, tzinfo=timezone.utc)
        with mock.patch.object(vf.requests, "get", return_value=r) as g:
            out = vf.fetch_weight_class(now, days_back=1)
        self.assertEqual(out, {"2026-10-20": 68.338, "2026-10-21": 75.0})
        self.assertEqual(g.call_args.kwargs["params"],
                         {"groupBy": "weightClass", "from": "2026-10-21", "to": "2026-10-22"})
        r.json.return_value = [{"day": "2026-10-20", "metric": "requests",
                                "chef_values": [["Open Weights", 1.0], ["Closed Weights", 1.0]]}]
        with mock.patch.object(vf.requests, "get", return_value=r):
            with self.assertRaises(RuntimeError):
                vf.fetch_weight_class(now)

    def test_the_open_series_reads_the_chart_all_or_nothing(self):
        tab = {("deepseek", "tokens"): {"2026-10-20": 30.0, "2026-10-21": 31.0},
               ("zai", "tokens"): {"2026-10-20": 20.0, "2026-10-21": 21.0},
               ("openai", "requests"): {"2026-10-20": 22.0, "2026-10-21": 23.0},
               vf.CHART_KEY: {"2026-10-20": 68.3, "2026-10-21": 68.8}}
        both = ["2026-10-20", "2026-10-21"]
        self.assertEqual(vf.series_values(tab, vf.OPEN_SERIES, both),
                         {"2026-10-20": 68.3, "2026-10-21": 68.8})
        self.assertEqual(vf.open_source_of(tab, both), "chart")
        # a day the chart lacks: the lab sum for every day, never a mix
        self.assertEqual(vf.series_values(tab, vf.OPEN_SERIES, both + ["2026-10-22"]),
                         {"2026-10-20": 50.0, "2026-10-21": 52.0, "2026-10-22": 0.0})
        self.assertEqual(vf.open_source_of(tab, both + ["2026-10-22"]),
                         "labs (the chart lacks 1 of the days)")
        # the lab series never read it
        self.assertEqual(vf.series_values(tab, "KXOPENVREQ", both),
                         {"2026-10-20": 22.0, "2026-10-21": 23.0})

    def test_write_fair_file_prices_the_open_series_off_the_chart(self):
        tab = {}
        for s, (lab, met) in vf.LAB_SERIES.items():
            tab.update(history((lab, met), 80, start=date(2026, 7, 10), base=20.0,
                               step=lambda i: (i % 5) * 0.3))
        for lab in vf.OPEN_WEIGHT_LABS[:2]:
            tab.update(history((lab, "tokens"), 80, start=date(2026, 7, 10), base=30.0,
                               step=lambda i: (i % 7) * 0.4))
        lab_sum = vf.series_values(tab, vf.OPEN_SERIES, sorted(tab[("deepseek", "tokens")]))
        now = datetime(2026, 9, 27, 18, 0, tzinfo=timezone.utc)
        out = {}
        for name, extra in (("labs", {}), ("chart", {vf.CHART_KEY: {
                d: v + 8.0 for d, v in lab_sum.items()}})):
            path = os.path.join(tempfile.mkdtemp(), "vf.json")
            with mock.patch.object(vf, "RUN_ANCHOR", False):
                vf.write_fair_file(path, now=now, tab={**tab, **extra})
            out[name] = json.load(open(path, encoding="utf-8"))
        self.assertEqual(out["labs"]["anchor"]["open_source"], "labs")
        self.assertEqual(out["chart"]["anchor"]["open_source"], "chart")
        ev = "KXOPENSOURCESHARE-26SEP29"
        lab_e, chart_e = out["labs"]["entries"][ev], out["chart"]["entries"][ev]
        self.assertAlmostEqual(chart_e["x_l"], lab_e["x_l"] + 8.0, places=6)
        self.assertEqual(chart_e["errs"], lab_e["errs"])      # a level shift moves no change
        self.assertEqual(out["chart"]["entries"]["KXOPENVREQ-28SEP26"],
                         out["labs"]["entries"]["KXOPENVREQ-28SEP26"])
        # the chart is not a lab row: the anchor's row counts are the export's
        self.assertEqual(out["chart"]["anchor"]["rows_last"], out["labs"]["anchor"]["rows_last"])


class TestDiscovery(unittest.TestCase):
    """Jack 2026-11-13: "let the vercel family be more generalized than a
    fixed list, so it automatically picks up stuff like this" (KXOSSPEND)."""

    LABS_URL = "https://vercel.com/ai-gateway/leaderboards/labs"
    OPEN_URL = ("https://vercel.com/ai-gateway/leaderboards/models?weights=open"
                "&range=2m&group=weights#")

    def setUp(self):
        saved = (dict(vf.LAB_SERIES), dict(vf.OPEN_SPECS), vf.ALL_SERIES, vf.DOW_SERIES)

        def restore():
            vf.LAB_SERIES.clear(); vf.LAB_SERIES.update(saved[0])
            vf.OPEN_SPECS.clear(); vf.OPEN_SPECS.update(saved[1])
            vf.ALL_SERIES, vf.DOW_SERIES = saved[2], saved[3]
        self.addCleanup(restore)
        self.addCleanup(vf._chart_state.update, source="labs", by_metric={})

    def obj(self, ticker, title, url):
        return {"ticker": ticker, "title": title,
                "settlement_sources": [{"name": "Vercel AI Gateway Leaderboards", "url": url}]}

    def test_spec_of_reads_the_source_and_title(self):
        self.assertEqual(vf.spec_of(self.obj("KXZAIVREQ", "Z.AI Vercel requests share",
                                             self.LABS_URL)), ("lab", "zai", "requests"))
        self.assertEqual(vf.spec_of(self.obj("KXMOONVSPEND", "Moonshot AI Vercel spend share",
                                             self.LABS_URL)), ("lab", "moonshotai", "spend"))
        self.assertEqual(vf.spec_of(self.obj("KXOSSPEND", "Open source share of spend",
                                             self.OPEN_URL + "spend")), ("open", "cost"))
        self.assertEqual(vf.spec_of(self.obj("KXOPENSOURCESHARE", "Open weights AI market share",
                                             self.OPEN_URL + "open-vs-closed")), ("open", "tokens"))
        # not Vercel, or a Vercel page it cannot price
        self.assertIsNone(vf.spec_of(self.obj("KXFOO", "Foo", "https://example.com/labs")))
        self.assertIsNone(vf.spec_of(self.obj("KXFOO", "Top model on Vercel",
                                              "https://vercel.com/ai-gateway/leaderboards/models")))
        self.assertIsNone(vf.spec_of(self.obj("KXFOO", "Something else", self.LABS_URL)))

    def test_discover_and_register(self):
        pages = [{"series": [self.obj("KXZAIVREQ", "Z.AI Vercel requests share", self.LABS_URL),
                             self.obj("KXOPENVREQ", "OpenAI Vercel requests share", self.LABS_URL),
                             {"ticker": "KXFED", "title": "Fed", "settlement_sources": []}],
                  "cursor": "c2"},
                 {"series": [self.obj("KXOSSPEND", "Open source share of spend",
                                      self.OPEN_URL + "spend")]}]
        calls = []

        def get_json(path, params):
            calls.append((path, dict(params)))
            return pages[len(calls) - 1]
        specs = vf.discover(get_json)
        self.assertEqual(calls[1][1], {"category": "Science and Technology", "cursor": "c2"})
        self.assertEqual(sorted(specs), ["KXOPENVREQ", "KXOSSPEND", "KXZAIVREQ"])
        self.assertEqual(vf.register(specs), ["KXOSSPEND", "KXZAIVREQ"])   # base kept
        self.assertEqual(vf.LAB_SERIES["KXZAIVREQ"], ("zai", "requests"))
        self.assertEqual(vf.OPEN_SPECS["KXOSSPEND"], "cost")
        self.assertIn("KXOSSPEND", vf.ALL_SERIES)
        self.assertIn("KXZAIVREQ", vf.DOW_SERIES)
        self.assertEqual(vf.register(specs), [])
        # its ticker dates D as DDMMMYY (only KXOPENSOURCESHARE is D + 1)
        self.assertEqual(vf.measured_day("KXOSSPEND-16NOV26"), date(2026, 11, 16))
        self.assertEqual(vf.event_ticker_for("KXOSSPEND", date(2026, 11, 16)), "KXOSSPEND-16NOV26")
        # specs survive a file round trip
        path = os.path.join(tempfile.mkdtemp(), "vs.json")
        vf.save_specs(path, specs)
        self.assertEqual(vf.load_specs(path), specs)
        self.assertEqual(vf.load_specs(path + ".missing"), {})

    def test_the_open_spend_series_reads_the_cost_chart_or_the_spend_lab_sum(self):
        vf.register({"KXOSSPEND": ("open", "cost")})
        tab = {("deepseek", "spend"): {"2026-11-12": 20.0, "2026-11-13": 21.0},
               ("zai", "spend"): {"2026-11-12": 15.0, "2026-11-13": 13.0},
               ("deepseek", "tokens"): {"2026-11-12": 50.0, "2026-11-13": 50.0},
               vf.chart_key("cost"): {"2026-11-12": 37.0, "2026-11-13": 34.0}}
        both = ["2026-11-12", "2026-11-13"]
        self.assertEqual(vf.series_values(tab, "KXOSSPEND", both),
                         {"2026-11-12": 37.0, "2026-11-13": 34.0})
        del tab[vf.chart_key("cost")]
        self.assertEqual(vf.series_values(tab, "KXOSSPEND", both),
                         {"2026-11-12": 35.0, "2026-11-13": 34.0})
        # the logger's running block: the spend lab sum
        self.assertEqual(vf.block_series({"deepseek|spend": 20.0, "zai|spend": 13.0,
                                          "deepseek|tokens": 50.0})["KXOSSPEND"], 33.0)

    def test_a_lab_named_differently_in_the_export_still_reads(self):
        vf.register({"KXMISTVREQ": ("lab", "mistral", "requests")})
        tab = {("mistralai", "requests"): {"2026-11-12": 2.0}}
        self.assertEqual(vf.series_values(tab, "KXMISTVREQ", ["2026-11-12"]), {"2026-11-12": 2.0})
        self.assertTrue(vf.series_has_data(tab, "KXMISTVREQ"))
        self.assertFalse(vf.series_has_data({}, "KXMISTVREQ"))

    def test_write_fair_file_prices_a_discovered_series(self):
        vf.register({"KXZAIVSPEND": ("lab", "zai", "spend"), "KXOSSPEND": ("open", "cost")})
        tab = {}
        for lab, met in list(vf.LAB_SERIES.values()) + [("deepseek", "spend")]:
            tab.update(history((lab, met), 80, start=date(2026, 7, 10), base=20.0,
                               step=lambda i: (i % 5) * 0.3))
        tab[vf.chart_key("cost")] = {d: v + 10.0 for d, v in tab[("deepseek", "spend")].items()}
        now = datetime(2026, 9, 27, 18, 0, tzinfo=timezone.utc)
        path = os.path.join(tempfile.mkdtemp(), "vf.json")
        with mock.patch.object(vf, "RUN_ANCHOR", False):
            vf.write_fair_file(path, now=now, tab=tab)
        data = json.load(open(path, encoding="utf-8"))
        self.assertIn("KXZAIVSPEND-28SEP26", data["entries"])
        self.assertIn("KXOSSPEND-28SEP26", data["entries"])
        self.assertEqual(data["anchor"]["open_sources"]["KXOSSPEND"], "chart")
        self.assertEqual(data["anchor"]["series"]["KXOSSPEND"], ["open", "cost"])


if __name__ == "__main__":
    unittest.main()
