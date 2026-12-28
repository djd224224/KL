#!/usr/bin/env python3
"""Tests for imm_reward_recon.py and the digest's capacity section.

The reconciliation is only worth having if it fails LOUDLY: a parser that
silently drops rows, or a merge that silently duplicates them, produces a
number that looks authoritative and is wrong. Most of what is asserted here is
that behaviour, not the happy path.
"""

import contextlib
import io
import os
import sys
import json
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import imm_reward_recon as rec  # noqa: E402


def _statement(body, header=True):
    """Write a statement paste to a temp file and return its path."""
    head = ("Aug 2026\n$12.00\n\nLifetime rewards\n$50.00\n\n") if header else ""
    fh = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                     encoding="utf-8")
    fh.write(head + body)
    fh.close()
    return fh.name


CREDIT = ("Liquidity Incentive for event {ev}\n{d}\n${a}\nLiquidity\n")


class TestStatementParsing(unittest.TestCase):
    def test_parses_a_normal_credit_block(self):
        p = _statement(CREDIT.format(ev="KXTEMPDCH-26AUG0213", d="Aug 3, 2026", a="4.83")
                       + CREDIT.format(ev="KXTEMPDCH-26AUG0213", d="Aug 3, 2026", a="3.98"))
        try:
            rows, bad = rec.parse_statement(p)
        finally:
            os.unlink(p)
        self.assertEqual(bad, [])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], ("2026-08-03", "KXTEMPDCH-26AUG0213", 4.83, "Liquidity"))

    def test_header_lines_are_not_mistaken_for_credits(self):
        p = _statement(CREDIT.format(ev="KXA-26AUG01", d="Aug 3, 2026", a="1.00"))
        try:
            rows, bad = rec.parse_statement(p)
            totals = rec.statement_totals(p)
        finally:
            os.unlink(p)
        self.assertEqual(len(rows), 1)
        self.assertEqual(totals["lifetime"], 50.00)
        self.assertEqual(totals["month"], ("Aug 2026", 12.00))

    def test_volume_incentives_are_captured_too(self):
        # The lifetime total includes them; dropping them makes the ledger
        # fail its own reconciliation by a few cents and look broken.
        p = _statement("Volume Incentive for event KXLAYOFFSYINFO-26\n"
                       "Mar 21, 2026\n$0.31\nVolume\n")
        try:
            rows, bad = rec.parse_statement(p)
        finally:
            os.unlink(p)
        self.assertEqual(bad, [])
        self.assertEqual(rows, [("2026-03-21", "KXLAYOFFSYINFO-26", 0.31, "Volume")])

    def test_amounts_with_thousands_separators(self):
        p = _statement(CREDIT.format(ev="KXA-26AUG01", d="Aug 3, 2026", a="1,234.56"))
        try:
            rows, _bad = rec.parse_statement(p)
        finally:
            os.unlink(p)
        self.assertEqual(rows[0][2], 1234.56)

    def test_malformed_credit_is_reported_not_swallowed(self):
        """A UI format change must surface as a loud count. Silently returning
        a short ledger would understate reward and look like a real drop."""
        p = _statement("Liquidity Incentive for event KXA-26AUG01\n"
                       "3 August 2026\n$4.83\nLiquidity\n")
        try:
            rows, bad = rec.parse_statement(p)
        finally:
            os.unlink(p)
        self.assertEqual(rows, [])
        self.assertEqual(len(bad), 1)


class TestLedgerMerge(unittest.TestCase):
    A = ("2026-08-03", "KXA-26AUG01", 2.50, "Liquidity")
    B = ("2026-08-03", "KXB-26AUG01", 1.00, "Liquidity")

    def test_re_pasting_the_same_statement_is_idempotent(self):
        merged, added = rec.merge_ledger([self.A, self.B], [self.A, self.B])
        self.assertEqual(added, 0)
        self.assertEqual(sorted(merged), sorted([self.A, self.B]))

    def test_identical_credits_on_one_day_are_kept(self):
        """An event pays once per MARKET, so the same amount legitimately
        repeats within a day. Set-dedup here would delete real money."""
        merged, added = rec.merge_ledger([], [self.A, self.A, self.A])
        self.assertEqual(added, 3)
        self.assertEqual(merged.count(self.A), 3)

    def test_overlapping_statements_take_the_max_count(self):
        merged, added = rec.merge_ledger([self.A, self.A], [self.A, self.A, self.A])
        self.assertEqual(merged.count(self.A), 3)
        self.assertEqual(added, 1)

    def test_new_events_are_appended(self):
        merged, added = rec.merge_ledger([self.A], [self.B])
        self.assertEqual(added, 1)
        self.assertEqual(sorted(merged), sorted([self.A, self.B]))


class TestPayoutFloorModel(unittest.TestCase):
    def test_floor_is_a_dollar(self):
        # Measured, not chosen: across all 2,720 LIQUIDITY credits on the
        # 2026-08-04 statement the minimum is exactly $1.00 and none is below.
        # (The statement's single VOLUME incentive is $0.31 — different
        # program, not floored — hence 2,721 ledger rows but 2,720 here.)
        self.assertEqual(rec.PAYOUT_FLOOR, 1.00)

    def test_inception_matches_the_bot_going_live(self):
        self.assertEqual(rec.IMM_INCEPTION, "2026-07-12")


class TestPerPeriodFloor(unittest.TestCase):
    """The $1 floor is per market PER PROGRAM PERIOD (Jack 2026-09-27: "The $1
    minimum payout is applied to each market's whole history rather than per
    program period ... fix this")."""

    def test_overlaps_merge_but_a_relisting_is_a_new_period(self):
        got = rec.merge_periods([
            ("2026-09-10T16:49:00Z", "2026-09-22T16:49:00Z", True),
            ("2026-09-22T16:49:00Z", "2026-09-23T16:49:00Z", False),   # re-listed
            ("2026-09-22T20:00:00Z", "2026-09-24T00:00:00Z", False),   # overlaps it
            ("2026-09-25T00:00:00Z", "2026-09-25T00:00:00Z", False),   # empty: dropped
        ])
        self.assertEqual(got, [["2026-09-10T16:49:00Z", "2026-09-22T16:49:00Z", True],
                               ["2026-09-22T16:49:00Z", "2026-09-24T00:00:00Z", False]])

    def test_a_boundary_hour_is_apportioned(self):
        h0 = 1000 * 3600.0
        per, out = rec.split_by_period({1000: 1.2}, [(h0, h0 + 900.0), (h0 + 900.0, h0 + 7200.0)])
        self.assertAlmostEqual(per[0], 0.3)
        self.assertAlmostEqual(per[1], 0.9)
        self.assertAlmostEqual(out, 0.0)
        per, out = rec.split_by_period({1000: 1.0, 1005: 2.0}, [(h0, h0 + 3600.0)])
        self.assertEqual((per, out), ([1.0], 2.0))

    def test_an_hour_a_period_only_partly_covers_belongs_to_it(self):
        # a program starting at :30 accrues only from :30, so the whole hour
        # bucket is that period's -- splitting it by clock time left half of
        # it "outside" as a sub-$1 fragment the floor then threw away
        h0 = 1000 * 3600.0
        per, out = rec.split_by_period({1000: 0.8, 1001: 0.9},
                                       [(h0 + 1800.0, h0 + 5400.0)])
        self.assertAlmostEqual(per[0], 1.7)
        self.assertEqual(out, 0.0)
        paid, n = rec.floored_accrual(1.7, {1000: 0.8, 1001: 0.9},
                                      [(h0 + 1800.0, h0 + 5400.0)])[:2]
        self.assertEqual((round(paid, 6), n), (1.7, 1))

    def test_the_floor_applies_per_period(self):
        periods = [(i * 7200.0, (i + 1) * 7200.0) for i in range(4)]
        four_small = {2 * i: 0.60 for i in range(4)}          # $0.60 in each period
        self.assertEqual(rec.floored_accrual(2.40, four_small, periods)[:2], (0.0, 0))
        paid, n, per, out = rec.floored_accrual(1.90, {0: 1.50, 2: 0.40}, periods[:2])
        self.assertEqual((round(paid, 6), n), (1.50, 1))
        # without program metadata or hourly data: the lifetime test, as before
        self.assertEqual(rec.floored_accrual(2.40, four_small, None)[:2], (2.40, 1))
        self.assertEqual(rec.floored_accrual(0.90, None, periods)[:2], (0.0, 0))

    def test_accrual_in_no_known_period_is_floored_on_its_own(self):
        paid, n, per, out = rec.floored_accrual(3.0, {0: 0.5, 100: 2.5}, [(0.0, 3600.0)])
        self.assertEqual((round(paid, 6), n, round(out, 6)), (2.5, 1, 2.5))

    def test_kill_switch_restores_the_lifetime_test(self):
        hours = {0: 0.6, 2: 0.6, 4: 0.6, 6: 0.6}
        periods = [(i * 7200.0, (i + 1) * 7200.0) for i in range(4)]
        with mock.patch.object(rec, "FLOOR_PER_PERIOD", False):
            self.assertEqual(rec.floored_accrual(2.40, hours, periods)[:2], (2.40, 1))

    def test_hourly_scan_adds_up_to_the_totals(self):
        # four cycles 30s apart across an hour boundary; each interval accrues
        # frac 0.1 x pool 86400/day x 30s = $3.00
        fh = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False,
                                         encoding="utf-8", newline="")
        fh.write("ts,ticker,a,b,c,d,e,est_frac,sides,f,g,pool,h\n")
        for ts in ("10:59:00", "10:59:30", "11:00:00", "11:00:30"):
            fh.write(f"2026-09-27T{ts}Z,KXA-26SEP27-T1,0,0,0,0,0,0.1,2,0,0,86400,0\n")
        fh.close()
        hourly = {}
        tot = rec._scan_cycle_log(fh.name, 900.0, hourly=hourly)
        os.unlink(fh.name)
        self.assertAlmostEqual(tot["KXA-26SEP27-T1"][0], 9.0)
        hrs = hourly["KXA-26SEP27-T1"]
        self.assertAlmostEqual(sum(hrs.values()), 9.0)
        self.assertEqual(sorted(round(v, 6) for v in hrs.values()), [3.0, 6.0])
        # without the dict the scan is exactly what it was
        self.assertEqual(rec._scan_cycle_log.__defaults__, (None,))


class TestCompressedCycleLogs(unittest.TestCase):
    """R-261124-03: imm_log_retention gzips cycle logs older than 35 days in
    place. The estimates must read them the same, and the per-file caches
    must carry over (a rescan of every old day would cost the 7:00 jobs
    minutes)."""

    def setUp(self):
        import time
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        for name, val in (("STATUS_DIR", d), ("EST_CACHE", os.path.join(d, "reward_est_cache.json")),
                          ("HOURLY_CACHE", os.path.join(d, "reward_est_hourly_cache.json"))):
            p = mock.patch.object(rec, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.paths = []
        for day, frac in (("2026-10-01", 0.1), ("2026-10-02", 0.2)):
            path = os.path.join(d, f"cycle_log_{day}.csv")
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write("ts,ticker,a,b,c,d,e,est_frac,sides,f,g,pool,h\n")
                for ts in ("10:59:00", "10:59:30", "11:00:00", "11:00:30"):
                    f.write(f"{day}T{ts}Z,KXA-26OCT27-T1,0,0,0,0,0,{frac},2,0,0,86400,0\n")
            old = time.time() - 40 * 86400
            os.utime(path, (old, old))
            self.paths.append(path)

    def tearDown(self):
        self.tmp.cleanup()

    def _both(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            est = rec.rebuild_estimates()
            hourly = rec.rebuild_hourly()
        return est, hourly, out.getvalue()

    def test_a_compressed_day_reads_the_same_and_is_not_rescanned(self):
        import imm_log_retention as ret
        est0, hr0, log0 = self._both()
        self.assertIn("scanned cycle_log_2026-10-01.csv", log0)
        self.assertAlmostEqual(est0["KXA-26OCT27-T1"]["est"], 27.0)      # 9 + 18
        self.assertEqual(ret.compress_file(self.paths[0])["action"], "compressed")
        self.assertFalse(os.path.exists(self.paths[0]))
        est1, hr1, log1 = self._both()
        self.assertEqual((est1, hr1), (est0, hr0))
        self.assertNotIn("scanned", log1)                    # both caches carried over
        os.remove(rec.EST_CACHE)
        os.remove(rec.HOURLY_CACHE)
        est2, hr2, log2 = self._both()                       # a cold cache reads the .gz itself
        self.assertEqual((est2, hr2), (est0, hr0))
        self.assertIn("scanned cycle_log_2026-10-01.csv", log2)

    def test_the_hourly_read_serves_the_totals_too(self):
        """One read of a day's log, not two (0.9 GB a day in late December)."""
        est0, hr0, _log = self._both()
        os.remove(rec.EST_CACHE)
        os.remove(rec.HOURLY_CACHE)
        real, reads = rec._scan_cycle_log, []

        def scan(path, *a, **k):
            reads.append(os.path.basename(path))
            return real(path, *a, **k)
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(rec, "_scan_cycle_log", scan):
            self.assertEqual(rec.rebuild_hourly(), hr0)
            self.assertEqual(rec.rebuild_estimates(), est0)
            self.assertEqual(reads, ["cycle_log_2026-10-01.csv", "cycle_log_2026-10-02.csv"])
            self.assertEqual(rec._SCANNED, {})
            # another job's hourly read: the totals come from its cache, no log is read
            os.remove(rec.EST_CACHE)
            again = rec.rebuild_estimates()
            self.assertEqual(len(reads), 2)
        t = "KXA-26OCT27-T1"
        self.assertAlmostEqual(again[t]["est"], est0[t]["est"], places=5)
        self.assertEqual((again[t]["first"], again[t]["last"]),
                         (rec._ts("2026-10-01T10:00:00Z"), rec._ts("2026-10-02T12:00:00Z")))

    def test_the_hourly_cache_is_rewritten_a_day_at_a_time(self):
        _est, hr0, _log = self._both()
        with open(rec.HOURLY_CACHE, encoding="utf-8") as f:
            cache = json.load(f)
        self.assertEqual(sorted(cache), ["cycle_log_2026-10-01.csv", "cycle_log_2026-10-02.csv"])
        # a day whose log is gone stays; a day whose log changed is read again
        cache["cycle_log_2026-09-30.csv"] = {"sig": "1:1", "markets": {"KXOLD-1": {"1": 2.0}}}
        cache["cycle_log_2026-10-02.csv"]["sig"] = "0:0"
        cache["cycle_log_2026-10-02.csv"]["markets"] = {"KXWRONG-1": {"1": 9.0}}
        with open(rec.HOURLY_CACHE, "w", encoding="utf-8") as f:
            json.dump(cache, f)
        _est, hr1, log = self._both()
        self.assertEqual(hr1, hr0)
        self.assertEqual(log.count("scanned"), 1)
        with open(rec.HOURLY_CACHE, encoding="utf-8") as f:
            back = json.load(f)
        self.assertEqual(back["cycle_log_2026-09-30.csv"], cache["cycle_log_2026-09-30.csv"])
        self.assertIn("KXA-26OCT27-T1", back["cycle_log_2026-10-02.csv"]["markets"])

    def test_the_daily_job_leaves_a_log_the_bot_is_writing_alone(self):
        """The 07:10 digest read today's log; the 07:50 job needs it only to
        midnight in New York, and a 0.5 GB read slows the live bot."""
        _est, hr0, _log = self._both()
        with open(self.paths[1], "a", encoding="utf-8", newline="") as f:
            f.write("2026-10-02T11:01:00Z,KXA-26OCT27-T1,0,0,0,0,0,0.2,2,0,0,86400,0\n")
        hour, out = rec._ts("2026-10-02T11:00:00Z"), io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(rec.rebuild_hourly(read_to=hour), hr0)
            est = rec.rebuild_estimates()
        self.assertNotIn("scanned", out.getvalue())
        self.assertAlmostEqual(est["KXA-26OCT27-T1"]["est"], 27.0, places=5)
        # not read that far yet, or asked for the whole day: read again, both caches
        for read_to in (hour + 3600, None):
            with open(rec.HOURLY_CACHE, encoding="utf-8") as f:
                cache = json.load(f)
            cache["cycle_log_2026-10-02.csv"]["sig"] = "0:0"
            with open(rec.HOURLY_CACHE, "w", encoding="utf-8") as f:
                json.dump(cache, f)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                rec.rebuild_hourly(read_to=read_to)
                est = rec.rebuild_estimates()
            self.assertEqual(out.getvalue().count("scanned"), 1)
            self.assertAlmostEqual(est["KXA-26OCT27-T1"]["est"], 33.0, places=5)

    def test_a_cut_hourly_cache_costs_only_the_days_past_the_cut(self):
        _est, hr0, _log = self._both()
        with open(rec.HOURLY_CACHE, encoding="utf-8") as f:
            txt = f.read()
        with open(rec.HOURLY_CACHE, "w", encoding="utf-8") as f:
            f.write(txt[:-9])
        _est, hr1, log = self._both()
        self.assertEqual(hr1, hr0)
        self.assertEqual(log.count("scanned"), 1)
        with open(rec.HOURLY_CACHE, encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)), 2)
        self.assertEqual(rec.rebuild_hourly(max_date="2026-10-01"),
                         {t: {h: v for h, v in hs.items() if h < _h("2026-10-02T00:00:00Z")}
                          for t, hs in hr0.items()})


def _h(iso):
    """UTC hour index of an ISO time (the hourly cache's key)."""
    from datetime import datetime as _dt
    return int(_dt.fromisoformat(iso.replace("Z", "+00:00")).timestamp() // 3600)


class _FakePrograms:
    """GET /incentive_programs by status, one list per page, cursor = page
    number; records every call."""

    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def get(self, path, params=None):
        params = dict(params or {})
        self.calls.append((path, params))
        pages = self.pages.get(params.get("status")) or [[]]
        i = int(params.get("cursor") or 0)
        batch = pages[i] if i < len(pages) else []
        return {"incentive_programs": batch,
                "next_cursor": str(i + 1) if i + 1 < len(pages) else None}


def _prog(ticker, start, end, paid=False):
    return {"market_ticker": ticker, "incentive_type": "liquidity",
            "start_date": start, "end_date": end, "paid_out": paid}


class TestUnpaidEstimate(unittest.TestCase):
    """Jack 2026-09-28: "also include an estimated portfolio value after
    earnings are paid out". Earned-but-uncredited reward = the floored
    accrual of periods still running or ended since 00:00 ET yesterday."""

    NOW = None

    def setUp(self):
        from datetime import datetime as _dt, timezone as _tz
        self.now = _dt(2026, 9, 28, 11, 0, tzinfo=_tz.utc)        # 7am EDT
        # since = 00:00 EDT Sep 27 = 04:00Z
        self.cache = {
            "KXAAA-26SEP29-T1": {"periods": [["2026-09-27T10:00:00Z", "2026-09-29T00:00:00Z", False]]},
            "KXBBB-26SEP27-T1": {"periods": [["2026-09-26T20:00:00Z", "2026-09-27T20:00:00Z", False]]},
            "KXCCC-26SEP26-T1": {"periods": [["2026-09-25T00:00:00Z", "2026-09-26T23:00:00Z", False]]},
            "KXDDD-26SEP30-T1": {"periods": [["2026-09-27T00:00:00Z", "2026-09-30T00:00:00Z", False]]},
            "KXGGG-26SEP29-T1": {"periods": [["2026-09-20T00:00:00Z", "2026-09-21T00:00:00Z", False],
                                              ["2026-09-27T06:00:00Z", "2026-09-29T00:00:00Z", False]]},
            "KXFOOMENTION-26SEP29-A": {"start": "2026-09-27T00:00:00Z",
                                       "end": "2026-09-29T00:00:00Z", "paid": False},
        }
        self.hourly = {
            "KXAAA-26SEP29-T1": {_h("2026-09-27T12:00:00Z"): 1.0, _h("2026-09-27T13:00:00Z"): 1.0,
                                 _h("2026-09-27T14:00:00Z"): 1.0},
            "KXBBB-26SEP27-T1": {_h("2026-09-27T10:00:00Z"): 2.0},
            "KXCCC-26SEP26-T1": {_h("2026-09-26T12:00:00Z"): 5.0},
            "KXDDD-26SEP30-T1": {_h("2026-09-27T12:00:00Z"): 0.6},
            "KXEEE-26SEP30-T1": {_h("2026-09-27T12:00:00Z"): 4.0},
            "KXEARNINGSMENTIONZZZ-26OCT01-X": {_h("2026-09-27T20:00:00Z"): 1.5},
            "KXGGG-26SEP29-T1": {_h("2026-09-20T12:00:00Z"): 10.0, _h("2026-09-27T12:00:00Z"): 1.2},
            "KXFOOMENTION-26SEP29-A": {_h("2026-09-27T12:00:00Z"): 2.0},
            "KXLATE-26SEP30-T1": {_h("2026-09-27T12:00:00Z"): 5.0},
        }
        self.calib = {"post_amendment": {"realization_factor": 1.1, "by_family": {
            "EARNINGS-MENTION": {"events": 44, "realization_factor": 1.2},
            "OTHER MENTION": {"events": 10, "realization_factor": 1.8}}}}
        self.client = _FakePrograms({
            "active": [[_prog("KXEEE-26SEP30-T1", "2026-09-27T00:00:00Z", "2026-09-30T00:00:00Z", paid=True),
                        _prog("KXEARNINGSMENTIONZZZ-26OCT01-X", "2026-09-27T18:00:00Z", "2026-09-30T00:00:00Z")]],
            "closed": [[]],
            # newest start first: page 1 reaches back past the fetch horizon, so
            # page 2 (a running program nobody should read) is never requested
            "settled": [[_prog("KXBBB-26SEP27-T1", "2026-09-26T20:00:00Z", "2026-09-27T20:00:00Z")],
                        [_prog("KXOLD-26SEP01-T1", "2026-09-01T00:00:00Z", "2026-09-02T00:00:00Z")],
                        [_prog("KXLATE-26SEP30-T1", "2026-08-20T00:00:00Z", "2026-09-30T00:00:00Z")]],
        })

    def _run(self):
        with mock.patch.object(rec, "load_programs", return_value=self.cache), \
                mock.patch.object(rec, "PROGRAM_CACHE", os.path.join(
                    tempfile.gettempdir(), "no_such_program_cache.json")):
            return rec.unpaid_estimate(self.client, now_utc=self.now,
                                       calib=self.calib, hourly=self.hourly)

    def test_running_and_recently_ended_periods_count(self):
        est = self._run()
        # counted: AAA 3.00 (running), BBB 2.00 (ended 9/27 20:00Z, after
        # since), GGG 1.20 (its current period only), FOOMENTION 2.00 (older
        # single-window cache record), EARNINGS 1.50 (fresh active read)
        self.assertAlmostEqual(est["raw"], 9.70)
        self.assertEqual(est["market_periods"], 5)
        self.assertEqual(est["markets"], 5)
        self.assertEqual(est["since"], "2026-09-27T04:00:00+00:00")

    def test_family_factors_and_the_thin_family_fallback(self):
        est = self._run()
        # EARNINGS-MENTION has 44 settled events -> its own 1.2; OTHER
        # MENTION has 10 -> the overall 1.1, not its 1.8; the rest -> 1.1
        self.assertAlmostEqual(est["total"], round(8.2 * 1.1 + 1.5 * 1.2, 2))
        self.assertAlmostEqual(est["by_family"]["EARNINGS-MENTION"][1], 1.80)
        self.assertAlmostEqual(est["by_family"]["OTHER MENTION"][1], 2.20)

    def test_excluded_periods(self):
        est = self._run()
        fams = est["by_family"]
        # CCC ended before 00:00 ET yesterday, DDD is under the $1 floor, EEE
        # is flagged paid_out, KXLATE sits past the paging horizon
        self.assertAlmostEqual(sum(v[0] for v in fams.values()), 9.70)
        settled_calls = [c for c in self.client.calls if c[1].get("status") == "settled"]
        self.assertEqual(len(settled_calls), 2)

    def test_since_moves_with_the_knob(self):
        with mock.patch.object(rec, "UNPAID_SINCE_DAYS", 2):
            est = self._run()
        # 00:00 ET Sep 26 -> CCC's period (ended 9/26 23:00Z) now counts
        self.assertAlmostEqual(est["raw"], 14.70)


class TestOneCentMinimum(unittest.TestCase):
    """Kalshi's 2026-12-15 filing: a period under the $0.01 minimum is scored, floored and paid by
    the Reward Day (payout_floor.py; dormant until its date is set)."""

    AT = datetime(2027, 1, 5, 5, 0, tzinfo=timezone.utc)

    def _on(self, **kw):
        p = mock.patch.object(rec.payout_floor, "_sw", rec.payout_floor.Switch(self.AT, **kw))
        p.start()
        self.addCleanup(p.stop)

    def _hour(self, days):
        return _h((self.AT + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"))

    def _periods(self, *spans):
        t0 = self.AT.timestamp()
        return [(t0 + a * 86400.0, t0 + b * 86400.0) for a, b in spans]

    def test_each_reward_day_is_floored_and_rounded_by_itself(self):
        hours = {self._hour(-2): 0.40, self._hour(0.5): 0.309, self._hour(1.5): 0.008, self._hour(2.5): 0.25}
        periods = self._periods((-3, 0), (0, 3))
        total = sum(hours.values())
        self.assertEqual(rec.floored_accrual(total, hours, periods)[:2], (0.0, 0))      # today's rule
        self._on()
        paid, n, per, out = rec.floored_accrual(total, hours, periods)
        self.assertAlmostEqual(paid, 0.30 + 0.25)          # the earlier period still needs $1.00
        self.assertEqual((n, len(per), out), (2, 2, 0.0))
        self.assertAlmostEqual(per[1], 0.567)

    def test_only_the_last_reward_days_are_still_unpaid(self):
        end = (self.AT + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
        start = self.AT.strftime("%Y-%m-%dT%H:%M:%SZ")
        hourly = {"KXDAY-27JAN12-T1": {self._hour(0.5): 0.50, self._hour(1.4): 0.40,
                                       self._hour(2.5): 0.30, self._hour(3.2): 0.20}}

        def run():
            with mock.patch.object(rec, "load_programs", return_value={}), \
                    mock.patch.object(rec, "PROGRAM_CACHE", os.path.join(
                        tempfile.gettempdir(), "no_such_program_cache.json")):
                return rec.unpaid_estimate(
                    _FakePrograms({"active": [[_prog("KXDAY-27JAN12-T1", start, end)]],
                                   "closed": [[]], "settled": [[]]}),
                    now_utc=self.AT + timedelta(days=3.5),
                    calib={"post_amendment": {"realization_factor": 1.0, "by_family": {}}}, hourly=hourly)
        est = run()
        self.assertAlmostEqual(est["raw"], 1.40)           # one period of $1.40, unpaid to its end
        self._on()
        est = run()
        self.assertAlmostEqual(est["raw"], 0.50)           # the two ended over a day ago are cash
        self.assertEqual((est["market_periods"], est["markets"]), (2, 1))


class TestUnpaidPaidFlags(unittest.TestCase):
    """2026-11-18: the 7am digest counted $4.1k Kalshi had paid that morning
    (the Nov 11-18 weekly periods) as still to come. Their paid flag came from
    the Nov 15 cache, because the fresh read stopped ~4 days back and the
    lists page newest START first. The read now reaches the start of every
    cached period that ended inside the window."""

    def setUp(self):
        self.now = datetime(2026, 9, 28, 11, 0, tzinfo=timezone.utc)  # since 9/27 04:00Z
        self.cache = {
            # ended inside the window; the statement-time cache says unpaid
            "KXWEEK-26SEP27-T1": {"periods": [["2026-09-08T04:00:00Z", "2026-09-27T08:00:00Z", False]]},
            "KXRUN-26SEP30-T1": {"periods": [["2026-09-27T05:00:00Z", "2026-09-30T00:00:00Z", False]]},
        }
        self.hourly = {
            "KXWEEK-26SEP27-T1": {_h("2026-09-27T06:00:00Z"): 3.0},
            "KXRUN-26SEP30-T1": {_h("2026-09-27T12:00:00Z"): 2.0},
        }
        self.calib = {"post_amendment": {"realization_factor": 1.0, "by_family": {}}}

    def _client(self, week_paid):
        # newest start first; page 1 already reaches back past the old horizon
        # (cache age 10d -> 9/17 11:00Z), so the old read never saw page 2
        return _FakePrograms({
            "active": [[_prog("KXRUN-26SEP30-T1", "2026-09-27T05:00:00Z", "2026-09-30T00:00:00Z")]],
            "closed": [[]],
            "settled": [
                [_prog("KXOTHER-26SEP27-T1", "2026-09-26T00:00:00Z", "2026-09-27T00:00:00Z")],
                [_prog("KXOTHER-26SEP17-T1", "2026-09-16T00:00:00Z", "2026-09-17T00:00:00Z")],
                [_prog("KXWEEK-26SEP27-T1", "2026-09-08T04:00:00Z", "2026-09-27T08:00:00Z",
                       paid=week_paid)],
                [_prog("KXOLD-26SEP01-T1", "2026-09-01T00:00:00Z", "2026-09-02T00:00:00Z")],
                [_prog("KXNEVER-26AUG20-T1", "2026-08-20T00:00:00Z", "2026-08-21T00:00:00Z")],
            ]})

    def _run(self, client):
        with mock.patch.object(rec, "load_programs", return_value=self.cache), \
                mock.patch.object(rec, "PROGRAM_CACHE", os.path.join(
                    tempfile.gettempdir(), "no_such_program_cache.json")):
            return rec.unpaid_estimate(client, now_utc=self.now,
                                       calib=self.calib, hourly=self.hourly)

    def _settled_pages(self, client):
        return len([c for c in client.calls if c[1].get("status") == "settled"])

    def test_a_period_paid_since_the_cache_was_written_is_skipped(self):
        client = self._client(week_paid=True)
        est = self._run(client)
        self.assertAlmostEqual(est["raw"], 2.0)          # KXRUN only
        self.assertEqual(est["market_periods"], 1)
        # reads back to KXWEEK's start less a day (9/7 04:00Z): stops on page 4
        self.assertEqual(self._settled_pages(client), 4)

    def test_a_period_kalshi_has_not_paid_still_counts(self):
        est = self._run(self._client(week_paid=False))
        self.assertAlmostEqual(est["raw"], 5.0)          # KXWEEK 3 + KXRUN 2

    def test_the_lookback_is_capped(self):
        client = self._client(week_paid=True)
        with mock.patch.object(rec, "UNPAID_LOOKBACK_MAX_DAYS", 5):
            est = self._run(client)
        # 5 days before since (9/22) is inside the old horizon: no extra pages,
        # so KXWEEK keeps the cache's stale flag
        self.assertEqual(self._settled_pages(client), 2)
        self.assertAlmostEqual(est["raw"], 5.0)


class TestEventRollup(unittest.TestCase):
    def test_market_ticker_rolls_to_its_event(self):
        self.assertEqual(rec.event_of("KXTEMPDCH-26AUG0213-T75.99"),
                         "KXTEMPDCH-26AUG0213")
        self.assertEqual(rec.event_of("KXRAIN-26AUG03-DEN"), "KXRAIN-26AUG03")
        self.assertEqual(rec.series_of("KXTEMPDCH-26AUG0213-T75.99"), "KXTEMPDCH")

    def _known(self, *events):
        return mock.patch.multiple(rec, _LEDGER_EVENTS=set(events), _EXTRA_EVENTS=set())

    def test_strikes_containing_dashes_still_roll_up(self):
        # a dashed strike under a 2-part event: right once the event is known
        with self._known("KXA-26AUG01"):
            self.assertEqual(rec.event_of("KXA-26AUG01-T5.315-X"), "KXA-26AUG01")

    def test_three_part_events_join_their_credits(self):
        """Jack 2026-11-15: "Yes, fix recon". The election waves' 4-part
        markets belong to 3-part events; the old two-part rule filed them
        under a phantom KXSENATENOM-SCD that is never credited."""
        with self._known("KXSENATENOM-SCD-28", "KXSPAINMOV-26NOV29"):
            self.assertEqual(rec.event_of("KXSENATENOM-SCD-28-BBRO"),
                             "KXSENATENOM-SCD-28")
            # the longest known prefix wins; a known 2-part event still holds
            self.assertEqual(rec.event_of("KXSPAINMOV-26NOV29-PSOE-5"),
                             "KXSPAINMOV-26NOV29")
            # three parts: the old rule, whatever is known
            self.assertEqual(rec.event_of("KXRAIN-26AUG03-DEN"), "KXRAIN-26AUG03")

    def test_unknown_four_part_ticker_drops_its_last_part(self):
        # incentive_mm's rule: fits most uncredited wave markets
        with self._known():
            self.assertEqual(rec.event_of("KXHOUSERACE-AR02-28-D"),
                             "KXHOUSERACE-AR02-28")
            self.assertEqual(rec.event_of("KXA-26AUG01-T5.315-X"),
                             "KXA-26AUG01-T5.315")

    def test_events_registered_by_a_caller_join_too(self):
        with self._known():
            rec.add_known_events(["KXBRPRES2MOVD-BRPRES26LULA", None, ""])
            self.assertEqual(rec.event_of("KXBRPRES2MOVD-BRPRES26LULA-2-5"),
                             "KXBRPRES2MOVD-BRPRES26LULA")

    def test_writing_the_ledger_refreshes_the_join(self):
        d = tempfile.mkdtemp()
        with self._known(), \
                mock.patch.object(rec, "STATUS_DIR", d), \
                mock.patch.object(rec, "LEDGER_PATH", os.path.join(d, "reward_credits.csv")):
            self.assertEqual(rec.event_of("KXGOVNOM-VTR-28-PSCO-X"), "KXGOVNOM-VTR-28-PSCO")
            rec.write_ledger([("2026-11-15", "KXGOVNOM-VTR-28", 1.25, "Liquidity")])
            self.assertEqual(rec.event_of("KXGOVNOM-VTR-28-PSCO-X"), "KXGOVNOM-VTR-28")

    def test_reconcile_joins_a_wave_market_to_its_credits(self):
        t = 1794700000.0
        est = {"KXSENATENOM-SCD-28-BBRO": {"est": 2.0, "first": t, "last": t,
                                            "cycles": 10, "two_sided": 10},
               "KXSENATENOM-SCD-28-JDOE": {"est": 0.5, "first": t, "last": t,
                                            "cycles": 10, "two_sided": 10}}
        ledger = [("2026-11-15", "KXSENATENOM-SCD-28", 2.4, "Liquidity")]
        with self._known(), \
                mock.patch.object(rec, "load_ledger", return_value=ledger), \
                mock.patch.object(rec, "rebuild_estimates", return_value=est), \
                mock.patch.object(rec, "load_programs", return_value={}), \
                mock.patch.object(rec, "FLOOR_PER_PERIOD", False):
            rows, _ = rec.reconcile(now_utc=datetime(2026, 11, 15, 16, tzinfo=timezone.utc))
        by = {r["event"]: r for r in rows}
        self.assertEqual(set(by), {"KXSENATENOM-SCD-28"})      # no phantom event
        r = by["KXSENATENOM-SCD-28"]
        self.assertTrue(r["imm"])                              # credits count as IMM's
        self.assertAlmostEqual(r["est"], 2.5)
        self.assertAlmostEqual(r["credited"], 2.4)
        self.assertEqual(r["mkts"], 2)


class TestDigestCapacity(unittest.TestCase):
    """Jack 2026-08-04: "add quoted events / total cap, and actuals vs any
    other caps. so i know how close i am to getting capped"."""

    def setUp(self):
        import send_imm_digest as dg
        self.dg = dg

    UNIVERSE = (
        "2026-08-05 00:53:41Z [IMM] universe: 4232 program markets -> 847 "
        "candidates -> 495 selected across 43/75 events (0 forced quote-all "
        "@ ~$8321, total ~$9412 ladder collateral, $5177 inventory reserve); "
        "skips {'one_sided': 43, 'cutoff': 60, 'budget': 12}")

    def test_parses_the_selection_gate_line(self):
        import re
        m = None
        for m in self.dg._UNIVERSE_RE.finditer(self.UNIVERSE):
            pass
        self.assertIsNotNone(m, "universe line must parse")
        self.assertEqual(int(m.group(2)), 847)      # candidates
        self.assertEqual(int(m.group(4)), 43)       # events used
        self.assertEqual(int(m.group(5)), 75)       # event cap
        self.assertEqual(float(m.group(7)), 9412)   # ladder collateral
        self.assertEqual(float(m.group(8)), 5177)   # inventory reserve

    def test_launcher_env_parses(self):
        self.assertTrue(self.dg.LAUNCHER_ENV,
                        "launcher $ProbeEnv did not parse — caps would be wrong")
        self.assertIn("IMM_COLLATERAL_BUDGET", self.dg.LAUNCHER_ENV)

    def test_note_reports_whether_the_caps_ACTUALLY_took_effect(self):
        """The section is misleading on defaults ($1,000 budget / 35 events vs
        the live $50,000 / 75). Counting parsed env vars is not enough: if
        anything imported incentive_mm before the env was applied, the vars
        parse fine and the constants stay at defaults. So the note is driven by
        comparing the live constants to the launcher values."""
        note = self.dg.capacity_note()
        mismatches = self.dg.capacity_config_mismatches()
        if mismatches:
            # e.g. running after test_incentive_mm has already imported the
            # module — the note MUST say so rather than claim "mirrored"
            self.assertIn("do NOT match", note)
            self.assertNotIn("verified", note)
        else:
            self.assertIn("verified", note)
            self.assertGreaterEqual(self.dg.imm.COLLATERAL_BUDGET, 20000)
            self.assertGreaterEqual(self.dg.imm.MAX_MARKETS, 50)

    def test_mismatch_is_detected_not_papered_over(self):
        saved = dict(self.dg.LAUNCHER_ENV)
        try:
            self.dg.LAUNCHER_ENV["IMM_COLLATERAL_BUDGET"] = "999999"
            bad = self.dg.capacity_config_mismatches()
            self.assertTrue(any(v == "IMM_COLLATERAL_BUDGET" for v, _w, _g in bad))
            self.assertIn("do NOT match", self.dg.capacity_note())
        finally:
            self.dg.LAUNCHER_ENV.clear()
            self.dg.LAUNCHER_ENV.update(saved)

    def test_note_shouts_when_the_mirror_fails(self):
        saved = dict(self.dg.LAUNCHER_ENV)
        try:
            self.dg.LAUNCHER_ENV.clear()
            self.assertIn("DEFAULTS", self.dg.capacity_note())
        finally:
            self.dg.LAUNCHER_ENV.update(saved)

    def test_note_checks_the_env_against_the_running_bots_record(self):
        # 2026-11-30: every mirror missed env_overrides.txt (IMM_SNOW_DAYS_SIZE_MULT=10); the
        # note now compares this process's env with the bot's own newest config_history row
        import imm_launcher_env
        meta = {"run_id": "r1", "ts": "2026-12-01T00:27:07+00:00", "path": "x"}
        same = {n: os.environ[n] for n in self.dg.LAUNCHER_ENV if n.startswith("IMM_") and n in os.environ}
        with mock.patch.object(imm_launcher_env, "bot_record", return_value=(meta, same)), \
                mock.patch.object(self.dg, "capacity_config_mismatches", return_value=[]):
            note = self.dg.capacity_note()
        self.assertIn("verified); the env matches the running bot's own record (run r1, started "
                      "2026-12-01 00:27Z)", note)
        self.assertFalse(note.startswith("!!"), note)
        with mock.patch.object(imm_launcher_env, "bot_record",
                               return_value=(meta, dict(same, IMM_SNOW_DAYS_SIZE_MULT="99"))), \
                mock.patch.object(self.dg, "capacity_config_mismatches", return_value=[]):
            note = self.dg.capacity_note()
        self.assertTrue(note.startswith("!! caps mirrored from the live launcher"), note)
        self.assertIn("IMM_SNOW_DAYS_SIZE_MULT: bot 99", note)
        with mock.patch.object(imm_launcher_env, "bot_record", side_effect=OSError("disk")), \
                mock.patch.object(self.dg, "capacity_config_mismatches", return_value=[]):
            self.assertIn("the env could not be checked against the bot (OSError)", self.dg.capacity_note())


class TestCalibrationSeries(unittest.TestCase):
    """The dashboard's paid rate per family is credited / RAW estimate on
    settled post-amendment events, rolled up from these per-series rows."""

    def test_post_amendment_series_carry_the_raw_estimate(self):
        d = tempfile.mkdtemp()
        cut = rec._ts(rec.AMENDMENT_CUTOVER + "+00:00")
        rows = [
            {"event": "KXA-1", "series": "KXA", "credited": 6.0, "est": 10.0, "est_floor": 8.0,
             "settled_any": True, "first": cut + 60, "imm": True},
            {"event": "KXA-2", "series": "KXA", "credited": 2.0, "est": 3.0, "est_floor": 2.5,
             "settled_any": True, "first": cut + 120, "imm": True},
            # quoted before the estimator rewrite: not calibration evidence
            {"event": "KXA-0", "series": "KXA", "credited": 50.0, "est": 1.0, "est_floor": 1.0,
             "settled_any": True, "first": cut - 3600, "imm": True},
            # not settled yet: no evidence either
            {"event": "KXB-1", "series": "KXB", "credited": 0.0, "est": 9.0, "est_floor": 9.0,
             "settled_any": False, "first": cut + 60, "imm": True},
        ]
        summary = {"lifetime": 58.0, "since_imm": 58.0, "imm_credit": 58.0,
                   "settled_credited": 58.0, "settled_est_floor": 11.5, "series": {}}
        with mock.patch.object(rec, "STATUS_DIR", d), \
                mock.patch.object(rec, "CALIB_PATH", os.path.join(d, "reward_calibration.json")):
            pay = rec.write_calibration(summary, rows, [])
        ser = pay["post_amendment"]["series"]
        self.assertEqual(ser["KXA"], {"credited": 8.0, "est": 13.0, "est_floor": 10.5, "n": 2})
        self.assertNotIn("KXB", ser)
        # the existing keys the digest reads are unchanged
        self.assertIn("by_family", pay["post_amendment"])
        self.assertAlmostEqual(pay["post_amendment"]["realization_factor"], round(8.0 / 10.5, 4))


class TestLedgerHorizon(unittest.TestCase):
    """Credits exist only as pasted statements. The 9/29 calibration counted
    the 9/27-28 NFL ladders as settled -- programs ended, paid_out set -- on a
    ledger last pasted 9/27, so they read $0 credited against $144 modelled
    and took the dashboard's Sports & awards paid rate from ~0.9 to 0.28."""

    NOW = datetime(2026, 10, 2, 13, 0, tzinfo=timezone.utc)   # ledger still at 9/27
    LEDGER = [("2026-09-27", "KXWEEK-26SEP26", 2.50, "Liquidity"),
              ("2026-09-25", "KXRAIN-26SEP24", 3.00, "Liquidity"),
              ("2026-09-20", "KXMLBGAME-26SEP20", 9.00, "Liquidity")]  # another bot's

    def setUp(self):
        p = mock.patch.object(rec, "CREDIT_LAG_DAYS", 1.0)   # the default, whatever the env
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def _prog(start, end):
        return {"start": start, "end": end, "paid": True, "periods": [[start, end, True]]}

    @staticmethod
    def _est(first, last, est):
        return {"est": est, "first": rec._ts(first), "last": rec._ts(last),
                "cycles": 100, "two_sided": 100}

    def _reconcile(self, ledger=None):
        est = {
            # ended 00:00 ET 9/25, credited 9/25
            "KXRAIN-26SEP24-T1": self._est("2026-09-24T12:00:00Z", "2026-09-25T03:00:00Z", 3.2),
            # the bug: Sunday night's ladder, paid out, its credit not pasted yet
            "KXNFLLADDERREC-26SEP27BUFMIA-T50": self._est(
                "2026-09-25T16:00:00Z", "2026-09-28T00:20:00Z", 6.0),
            # ended 16:00 ET 9/26, credited the next day: inside the 1-day lag
            "KXWEEK-26SEP26-T1": self._est("2026-09-25T12:00:00Z", "2026-09-26T19:00:00Z", 2.4),
            # no program record: judged on its last quote, 9/28
            "KXAPP-26SEP28-T1": self._est("2026-09-24T12:00:00Z", "2026-09-28T12:00:00Z", 5.0),
        }
        progs = {
            "KXRAIN-26SEP24-T1": self._prog("2026-09-24T04:00:00Z", "2026-09-25T04:00:00Z"),
            "KXNFLLADDERREC-26SEP27BUFMIA-T50": self._prog(
                "2026-09-25T16:00:00Z", "2026-09-28T00:30:00Z"),
            "KXWEEK-26SEP26-T1": self._prog("2026-09-25T12:00:00Z", "2026-09-26T20:00:00Z"),
        }
        with mock.patch.object(rec, "load_ledger",
                               return_value=self.LEDGER if ledger is None else ledger),                 mock.patch.object(rec, "rebuild_estimates", return_value=est),                 mock.patch.object(rec, "load_programs", return_value=progs),                 mock.patch.object(rec, "rebuild_hourly", return_value={}):
            rows, led = rec.reconcile(now_utc=self.NOW)
        return {r["event"]: r for r in rows}, led

    def test_cutoff_is_the_end_of_the_day_a_lag_before_the_last_credit(self):
        # ledger through 9/27, 1-day lag -> programs ended by 00:00 EDT 9/27
        self.assertEqual(rec.ledger_cutoff(self.LEDGER), rec._ts("2026-09-27T04:00:00Z"))
        self.assertEqual(rec.ledger_cutoff(self.LEDGER, lag_days=2),
                         rec._ts("2026-09-26T04:00:00Z"))
        self.assertIsNone(rec.ledger_cutoff([]))

    def test_a_program_that_ended_after_the_last_paste_is_not_settled(self):
        rows, _ = self._reconcile()
        nfl = rows["KXNFLLADDERREC-26SEP27BUFMIA"]
        self.assertEqual(nfl["credited"], 0.0)
        self.assertFalse(nfl["settled_any"])
        self.assertTrue(nfl["after_ledger"])
        self.assertTrue(rows["KXRAIN-26SEP24"]["settled_any"])
        self.assertTrue(rows["KXWEEK-26SEP26"]["settled_any"])
        self.assertFalse(rows["KXWEEK-26SEP26"]["after_ledger"])
        # the clock-only branch (3 days since the last quote) obeys it too
        self.assertFalse(rows["KXAPP-26SEP28"]["settled_any"])
        self.assertTrue(rows["KXAPP-26SEP28"]["after_ledger"])
        # credits on an event IMM never quoted are attribution, as before
        self.assertTrue(rows["KXMLBGAME-26SEP20"]["settled_any"])

    def test_the_lag_is_a_knob(self):
        with mock.patch.object(rec, "CREDIT_LAG_DAYS", 2.0):
            rows, _ = self._reconcile()
        self.assertFalse(rows["KXWEEK-26SEP26"]["settled_any"])
        self.assertTrue(rows["KXRAIN-26SEP24"]["settled_any"])

    def test_an_empty_ledger_settles_nothing_imm_quoted(self):
        rows, _ = self._reconcile(ledger=[])
        self.assertFalse(any(r["settled_any"] for r in rows.values()))

    def test_the_calibration_the_dashboard_reads_leaves_them_out(self):
        rows, led = self._reconcile()
        d = tempfile.mkdtemp()
        with mock.patch.object(rec, "STATUS_DIR", d),                 mock.patch.object(rec, "CALIB_PATH", os.path.join(d, "reward_calibration.json")),                 contextlib.redirect_stdout(io.StringIO()) as out:
            pay = rec.write_calibration(rec.report(list(rows.values()), led),
                                        list(rows.values()), led)
        self.assertEqual(set(pay["post_amendment"]["series"]), {"KXRAIN", "KXWEEK"})
        self.assertNotIn("KXNFLLADDERREC", pay["series"])
        self.assertEqual((pay["ledger_through"], pay["settled_cutoff"]),
                         ("2026-09-27", "2026-09-27T04:00:00Z"))
        self.assertIn("2 events ended later", out.getvalue())


class TestPeriodRewards(unittest.TestCase):
    """Each period's OWN reward (2026-12-05). The cache kept one `reward` a
    market, the first program read for it, and every period was priced at it:
    on 12/05 every week of KXTOURCANCEL-LOOP-12DEC26-T10 read 1,700,000 ($170,
    its December program); every earlier week paid $100 or $85.
    `period_rewards` records what each period pays, beside `periods`
    (_cache_periods and _period_bounds unpack a period as exactly
    (start, end, paid), so a 4th element would break them)."""

    def test_a_relisting_keeps_its_own_reward_and_overlaps_add(self):
        spans, rewards = rec.merge_period_rewards([
            ("2026-11-12T05:00:00Z", "2026-11-19T05:00:00Z", 1000000),
            ("2026-11-19T05:00:00Z", "2026-11-26T05:00:00Z", 1000000),   # re-listed
            ("2026-12-06T05:00:00Z", "2026-12-12T04:59:00Z", 1700000),   # re-listed at more
            ("2026-12-08T00:00:00Z", "2026-12-10T00:00:00Z", 300000),    # overlaps it: adds
            ("2026-12-20T00:00:00Z", "2026-12-20T00:00:00Z", 999),       # empty: dropped
        ])
        self.assertEqual(spans, [["2026-11-12T05:00:00Z", "2026-11-19T05:00:00Z"],
                                 ["2026-11-19T05:00:00Z", "2026-11-26T05:00:00Z"],
                                 ["2026-12-06T05:00:00Z", "2026-12-12T04:59:00Z"]])
        self.assertEqual(rewards, [1000000, 1000000, 2000000])

    def test_the_spans_are_merge_periods_own(self):
        progs = [("2026-09-10T16:49:00Z", "2026-09-22T16:49:00Z", 5),
                 ("2026-09-22T16:49:00Z", "2026-09-23T16:49:00Z", 7),
                 ("2026-09-22T20:00:00Z", "2026-09-24T00:00:00Z", 11),
                 ("2026-09-22T20:00:00Z", "2026-09-24T00:00:00Z", 13)]   # a 2nd program, same window
        spans, rewards = rec.merge_period_rewards(progs)
        self.assertEqual(spans, [p[:2] for p in rec.merge_periods((a, b, False) for a, b, _r in progs)])
        self.assertEqual(rewards, [5, 31])

    def test_a_program_without_a_reward_leaves_its_period_unknown(self):
        _spans, rewards = rec.merge_period_rewards([
            ("2026-10-01T00:00:00Z", "2026-10-02T00:00:00Z", None),
            ("2026-10-03T00:00:00Z", "2026-10-05T00:00:00Z", "400000"),
            ("2026-10-04T00:00:00Z", "2026-10-06T00:00:00Z", None),
            ("2026-10-07T00:00:00Z", "2026-10-08T00:00:00Z", "400000")])
        self.assertEqual(rewards, [None, None, 400000.0])

    def test_refresh_writes_each_periods_reward_and_the_rest_as_before(self):
        def prog(pid, t, a, b, reward, paid=False, kind="liquidity"):
            p = {"market_ticker": t, "incentive_type": kind, "start_date": a,
                 "end_date": b, "period_reward": reward, "paid_out": paid}
            if pid:
                p["id"] = pid
            return p
        T = "KXTOURCANCEL-LOOP-12DEC26-T10"
        week1 = prog("p1", T, "2026-11-12T05:00:00Z", "2026-11-19T05:00:00Z", 1000000, paid=True)
        week2 = prog("p2", T, "2026-11-19T05:00:00Z", "2026-11-26T05:00:00Z", 1000000)
        week4 = prog("p4", T, "2026-12-06T05:00:00Z", "2026-12-12T04:59:00Z", 1700000)
        boost = prog(None, T, "2026-12-08T00:00:00Z", "2026-12-10T00:00:00Z", 300000)   # no id
        volume = prog("v1", T, "2026-12-01T00:00:00Z", "2026-12-02T00:00:00Z", 50, kind="volume")
        client = _FakePrograms({
            None: [[week4, week1], [week2, boost, volume]],    # every program, two pages
            "active": [[week4, boost]],                         # read again: counted once
            "settled": [[week1]], "closed": [[]]})
        fake_imm = types.ModuleType("incentive_mm")
        fake_imm.build_client = lambda: client
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(sys.modules, {"incentive_mm": fake_imm}), \
                mock.patch.object(rec, "STATUS_DIR", d), \
                mock.patch.object(rec, "PROGRAM_CACHE", os.path.join(d, "reward_programs.json")), \
                mock.patch.object(rec, "PROGRAM_HISTORY", os.path.join(d, "program_history.jsonl")), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            rec.refresh_programs()
            with open(os.path.join(d, "reward_programs.json"), encoding="utf-8") as f:
                cache = json.load(f)
        r = cache[T]
        # as before: `reward` is the first program read; periods merge the overlap
        self.assertEqual(r["reward"], 1700000)
        self.assertEqual((r["start"], r["end"], r["paid"]),
                         ("2026-11-12T05:00:00Z", "2026-12-12T04:59:00Z", True))
        self.assertEqual(r["periods"], [["2026-11-12T05:00:00Z", "2026-11-19T05:00:00Z", True],
                                        ["2026-11-19T05:00:00Z", "2026-11-26T05:00:00Z", False],
                                        ["2026-12-06T05:00:00Z", "2026-12-12T04:59:00Z", False]])
        self.assertEqual(set(r), {"start", "end", "paid", "reward", "periods", "period_rewards"})
        # new: what each period pays (the boost, read twice and without an id, once)
        self.assertEqual(r["period_rewards"], [1000000, 1000000, 2000000])
        self.assertIn("period rewards: 1 markets have a period paying other than their `reward`",
                      out.getvalue())
        # the readers that unpack a period as (start, end, paid) read it as before
        self.assertEqual(rec._cache_periods(r), [tuple(p) for p in r["periods"]])
        self.assertEqual(len(rec._period_bounds(r)), 3)


def _reference_by_market(rows):
    """reward_programs.json as refresh_programs built it before 12/05: one dict
    of record dicts, json.dump'ed whole. Kept to prove the compact writer
    writes the same bytes."""
    by_market, records, programs = {}, {}, {}
    for p in rows:
        t = p.get("market_ticker") or ""
        if (p.get("incentive_type") or "liquidity") == "liquidity" \
                and p.get("start_date") and p.get("end_date"):
            k = (p["start_date"], p["end_date"])
            w = records.setdefault(t, {})
            w[k] = w.get(k, False) or bool(p.get("paid_out"))
            programs.setdefault(t, {})[p.get("id") or (k, p.get("period_reward"))] = (
                p["start_date"], p["end_date"], p.get("period_reward"))
        cur = by_market.get(t)
        r = {"start": p.get("start_date"), "end": p.get("end_date"),
             "paid": bool(p.get("paid_out")), "reward": p.get("period_reward")}
        if cur is None:
            by_market[t] = r
        else:
            cur["paid"] = cur["paid"] or r["paid"]
            if r["end"] and (not cur["end"] or r["end"] > cur["end"]):
                cur["end"] = r["end"]
            if r["start"] and (not cur["start"] or r["start"] < cur["start"]):
                cur["start"] = r["start"]
    for t, w in records.items():
        by_market[t]["periods"] = rec.merge_periods((a, b, paid) for (a, b), paid in w.items())
        spans, rewards = rec.merge_period_rewards(programs[t].values())
        if spans == [q[:2] for q in by_market[t]["periods"]]:
            by_market[t]["period_rewards"] = rewards
    return by_market


class _EndlessPrograms:
    """A list that never ends: one row a page, a new cursor every time (or
    always `same` when given), and pages listed in `fail` raise `times` times."""

    def __init__(self, same=None, fail=(), times=10 ** 6, pages=None):
        self.same, self.fail, self.times, self.pages = same, set(fail), times, pages
        self.calls = []
        self.raised = {}

    def get(self, path, params=None):
        params = dict(params or {})
        self.calls.append(params)
        if params.get("status"):
            return {"incentive_programs": [], "next_cursor": None}
        i = int(params.get("cursor") or 0) if self.same is None else len(self.calls) - 1
        if i + 1 in self.fail and self.raised.get(i + 1, 0) < self.times:
            self.raised[i + 1] = self.raised.get(i + 1, 0) + 1
            raise RuntimeError(f"HTTP 503 on page {i + 1}")
        last = self.pages is not None and i + 1 >= self.pages
        return {"incentive_programs": [_prog(f"KXEND-{i}", "2026-09-01T00:00:00Z",
                                             "2026-09-08T00:00:00Z")],
                "next_cursor": None if last else (self.same or str(i + 1))}


class TestProgramReadComplete(unittest.TestCase):
    """The program read goes to the END of Kalshi's list (2026-12-05). Each
    status stopped at 200 pages of 1,000 (80 before 09/27), so on every run
    since at least 10/03 the file held no program that started before ~09/26
    and the log said only "200000 rows". A read that cannot finish writes
    nothing: the last complete file and program history stay."""

    BEFORE = {"KXOLD-26SEP30-T1": {"start": "2026-09-01T00:00:00Z", "end": "2026-09-30T00:00:00Z",
                                   "paid": True, "reward": 100,
                                   "periods": [["2026-09-01T00:00:00Z", "2026-09-30T00:00:00Z", True]]}}

    def refresh(self, client, before=None, **knobs):
        """refresh_programs against `client` in a temp status dir holding
        `before` -> (return value, cache on disk, program history on disk, log)."""
        fake_imm = types.ModuleType("incentive_mm")
        fake_imm.build_client = lambda: client
        knobs = dict({"PROGRAM_PAGE_PACE_SECS": 0.0, "PROGRAM_PAGE_RETRY_SECS": 0.0}, **knobs)
        with tempfile.TemporaryDirectory() as d:
            cache = os.path.join(d, "reward_programs.json")
            hist = os.path.join(d, "program_history.jsonl")
            if before is not None:
                with open(cache, "w", encoding="utf-8") as f:
                    json.dump(before, f)
            with contextlib.ExitStack() as st:
                st.enter_context(mock.patch.dict(sys.modules, {"incentive_mm": fake_imm}))
                st.enter_context(mock.patch.object(rec, "STATUS_DIR", d))
                st.enter_context(mock.patch.object(rec, "PROGRAM_CACHE", cache))
                st.enter_context(mock.patch.object(rec, "PROGRAM_HISTORY", hist))
                for k, v in knobs.items():
                    st.enter_context(mock.patch.object(rec, k, v))
                out = st.enter_context(contextlib.redirect_stdout(io.StringIO()))
                ret = rec.refresh_programs()
            got = h = self.text = None
            if os.path.exists(cache):
                with open(cache, encoding="utf-8") as f:
                    self.text = f.read()
                got = json.loads(self.text)
            if os.path.exists(hist):
                with open(hist, encoding="utf-8") as f:
                    h = f.read()
        return ret, got, h, out.getvalue()

    def test_every_page_is_read_past_the_old_200_page_cap(self):
        pages = [[_prog(f"KXLONG-{i}", "2026-09-01T00:00:00Z", "2026-09-08T00:00:00Z")]
                 for i in range(250)]
        client = _FakePrograms({None: pages})
        ret, got, hist, out = self.refresh(client, before=self.BEFORE)
        self.assertEqual(len(got), 250)                       # 200 pages read 200
        self.assertEqual(ret, len(got))                       # the markets written
        self.assertNotIn("KXOLD-26SEP30-T1", got)             # rewritten whole, as before
        self.assertIn("programs status=None: 250 rows in 250 page(s), 250 markets", out)
        self.assertEqual(len(client.calls), 250 + 2)          # + one page each: active, closed
        # "settled" is not a status Kalshi filters on (12/05: the full list again)
        self.assertEqual({p.get("status") for _path, p in client.calls}, {None, "active", "closed"})
        self.assertIn('"series": "KXLONG"', hist)
        self.assertNotIn("FAILED", out)

    def test_a_list_that_never_ends_writes_nothing(self):
        ret, got, hist, out = self.refresh(_EndlessPrograms(), before=self.BEFORE,
                                           PROGRAM_MAX_PAGES=5)
        self.assertIsNone(ret)
        self.assertEqual(got, self.BEFORE)                    # the last complete read stays
        self.assertIsNone(hist)                               # and no day of history from a part
        # "FAILED" is what the daily review's task-log scan flags (imm_review.TASK_LOG_ERR)
        self.assertIn("! program read FAILED, status=None: stopped at the 5-page cap with the "
                      "list not ended (raise IMM_PROGRAM_MAX_PAGES): reward_programs.json and the "
                      "program history NOT rewritten; the last complete read stays", out)

    def test_a_repeated_cursor_writes_nothing(self):
        ret, got, _h, out = self.refresh(_EndlessPrograms(same="c1"), before=self.BEFORE)
        self.assertIsNone(ret)
        self.assertEqual(got, self.BEFORE)
        self.assertIn("program read FAILED, status=None: the list repeated a cursor after page 2", out)

    def test_a_page_that_fails_is_tried_again(self):
        client = _EndlessPrograms(fail={2}, times=PAGE_FAILS_ONCE, pages=3)
        ret, got, _h, out = self.refresh(client, before=self.BEFORE)
        self.assertEqual(sorted(got), ["KXEND-0", "KXEND-1", "KXEND-2"])
        self.assertEqual(client.raised, {2: 1})
        self.assertNotIn("FAILED", out)

    def test_a_page_that_keeps_failing_writes_nothing(self):
        client = _EndlessPrograms(fail={2}, pages=3)
        ret, got, _h, out = self.refresh(client, before=self.BEFORE)
        self.assertIsNone(ret)
        self.assertEqual(got, self.BEFORE)
        self.assertEqual(client.raised, {2: rec.PROGRAM_PAGE_TRIES})
        self.assertIn("program read FAILED, status=None page 2 failed 4 times (HTTP 503 on page 2)", out)

    def test_with_no_file_yet_a_failed_read_still_writes_nothing(self):
        ret, got, hist, _out = self.refresh(_EndlessPrograms(), PROGRAM_MAX_PAGES=3)
        self.assertEqual((ret, got, hist), (None, None, None))

    def test_pages_are_paced(self):
        client = _FakePrograms({None: [[_prog("KXP-1", "2026-09-01T00:00:00Z", "2026-09-08T00:00:00Z")]] * 3})
        with mock.patch.object(rec.time, "sleep") as slept:
            self.refresh(client, PROGRAM_PAGE_PACE_SECS=0.25)
        self.assertEqual([c.args for c in slept.call_args_list], [(0.25,), (0.25,)])   # pages 2 and 3


    def test_the_file_is_the_bytes_the_dict_of_records_dumped(self):
        """12/05: each market is held as one short list and the file written a
        market at a time (the complete list is ~350k markets). The file must be
        the bytes json.dump wrote from the dict of record dicts, and the program
        history the same rows."""
        def prog(pid, t, a, b, reward, paid=False, kind="liquidity"):
            p = {"market_ticker": t, "incentive_type": kind, "start_date": a,
                 "end_date": b, "period_reward": reward, "paid_out": paid}
            if pid:
                p["id"] = pid
            return p
        A, B = "2026-09-01T00:00:00Z", "2026-09-08T00:00:00Z"
        C, D = "2026-09-08T00:00:00Z", "2026-09-15T00:00:00Z"
        none_pages = [
            [prog("a1", "KXA-1", C, D, 1700000),                          # read first: `reward`
             prog("a2", "KXA-1", A, B, 1000000, paid=True),
             prog("v1", "KXA-1", "2026-08-01T00:00:00Z", "2026-12-31T00:00:00Z", 50, kind="volume"),
             prog("b1", "KXB-1", A, B, 5, kind="volume"),                # no liquidity: no periods
             prog("c1", "KXC-1", None, B, 7),                            # no start: no period
             prog("c2", "KXC-1", A, D, "400000"),
             prog(None, "", A, B, None)],                                # no ticker, no reward
            [prog(None, "KXD-1", A, D, 2.5),                             # no id, read twice: once
             prog(None, "KXD-1", A, D, 2.5),
             prog("d3", "KXD-1", A, D, 2.5),                             # an id, same window: adds
             prog("d4", "KXD-1", "2026-09-05T00:00:00Z", "2026-09-20T00:00:00Z", 1.0),
             prog("e1", "KX\u00c9-1", A, B, 3),                          # escaped as json.dump does
             prog("f1", "KXF-1", A, D, 9)]]
        active = [[prog("a1", "KXA-1", C, D, 1700000, paid=True),         # paid since the first read
                   prog("f1", "KXF-1", A, B, 9)]]                        # its window moved: unaligned
        closed = [[prog("a2", "KXA-1", A, B, 1000000, paid=True),
                   prog("g1", "KXG-1", A, B, 0, paid=True)]]              # only in a status list
        client = _FakePrograms({None: none_pages, "active": active, "closed": closed})
        ret, got, hist, out = self.refresh(client)
        want = _reference_by_market([p for page in none_pages + active + closed for p in page])
        dumped = io.StringIO()
        json.dump(want, dumped)
        self.assertEqual(self.text, dumped.getvalue())
        self.assertEqual(ret, 8)
        self.assertEqual(got["KXD-1"]["period_rewards"], [6.0])
        self.assertEqual(got["KXA-1"]["periods"], [[A, B, True], [C, D, True]])
        self.assertNotIn("period_rewards", got["KXF-1"])
        self.assertIn("program periods: 1 markets span more than one period", out)
        self.assertIn("period rewards: 3 markets have a period paying other than their `reward`; "
                      "1 left without period_rewards (periods did not align)", out)
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(rec, "PROGRAM_HISTORY", os.path.join(d, "h.jsonl")), \
                contextlib.redirect_stdout(io.StringIO()):
            rec._append_program_history(want)
            with open(os.path.join(d, "h.jsonl"), encoding="utf-8") as f:
                ref = f.read()

        def rows(txt):
            return [{k: v for k, v in json.loads(x).items() if k != "run_ts"}
                    for x in txt.splitlines()]
        self.assertEqual(rows(hist), rows(ref))
        self.assertEqual({r["read"] for r in rows(hist)}, {"complete"})   # the review's supply basis
        self.assertEqual(len(rows(hist)), 8)          # one a series, the empty ticker's too


class TestLoadProgramsSelective(unittest.TestCase):
    """load_programs(markets) decodes only those markets' records (2026-12-05:
    the file holds every program Kalshi lists, ~350k markets and ~75 MB, about
    1 KB a market once decoded; reconcile and unpaid_estimate want only the
    markets the IMM accrued on)."""

    DOC = {"KXA-1": {"start": "2026-09-01T00:00:00Z", "end": "2026-09-08T00:00:00Z", "paid": True,
                     "reward": 5, "periods": [["2026-09-01T00:00:00Z", "2026-09-08T00:00:00Z", True]],
                     "period_rewards": [5]},
           "KXA-10": {"start": None, "end": None, "paid": False, "reward": None},
           "KXB-26DEC31-T1.5": {"start": "2026-12-01T00:00:00Z", "end": "2026-12-31T00:00:00Z",
                                "paid": False, "reward": 200000, "periods": []}}

    def load(self, text, markets=None):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "reward_programs.json")
            if text is not None:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
            with mock.patch.object(rec, "PROGRAM_CACHE", path):
                return rec.load_programs(markets)

    def test_the_wanted_markets_as_json_load_reads_them(self):
        for text in (json.dumps(self.DOC), json.dumps(self.DOC, indent=1)):
            self.assertEqual(self.load(text), self.DOC)
            self.assertEqual(self.load(text, {"KXA-1", "KXB-26DEC31-T1.5", "KXNOPE-1"}),
                             {t: self.DOC[t] for t in ("KXA-1", "KXB-26DEC31-T1.5")})
            self.assertEqual(self.load(text, ["KXA-10"]), {"KXA-10": self.DOC["KXA-10"]})
            self.assertEqual(self.load(text, ()), {})

    def test_no_file_or_a_bad_one_reads_empty(self):
        for markets in (None, {"KXA-1"}):
            self.assertEqual(self.load(None, markets), {})
            self.assertEqual(self.load("not json", markets), {})

    def test_reconcile_reads_only_the_markets_it_estimates(self):
        est = {"KXA-1": {"est": 2.0, "first": 1.0, "last": 2.0, "cycles": 1, "two_sided": 1}}
        with mock.patch.object(rec, "load_ledger", return_value=[]), \
                mock.patch.object(rec, "rebuild_estimates", return_value=est), \
                mock.patch.object(rec, "rebuild_hourly", return_value={}), \
                mock.patch.object(rec, "load_programs", return_value={}) as lp:
            rec.reconcile(now_utc=datetime(2026, 12, 5, tzinfo=timezone.utc))
        self.assertEqual([set(c.args[0]) for c in lp.call_args_list], [{"KXA-1"}])

    def test_unpaid_reads_only_the_markets_that_accrued(self):
        hourly = {"KXA-1": {490000: 1.0}, "KXB-26DEC31-T1.5": {490001: 2.0}}
        with mock.patch.object(rec, "load_programs", return_value={}) as lp, \
                mock.patch.object(rec, "PROGRAM_CACHE", os.path.join(
                    tempfile.gettempdir(), "no_such_program_cache.json")):
            rec.unpaid_estimate(_FakePrograms({}), now_utc=datetime(2026, 12, 5, tzinfo=timezone.utc),
                                calib={}, hourly=hourly)
        self.assertEqual([set(c.args[0]) for c in lp.call_args_list], [set(hourly)])


class _FakeCredits:
    """GET /portfolio/credit_history: newest first, `page` rows at a time."""

    def __init__(self, credits, page=2, fail_at=None):
        self.credits = sorted(credits, key=lambda c: c["created_time"], reverse=True)
        self.page, self.fail_at, self.calls = page, fail_at, []

    def get(self, path, params=None):
        params = dict(params or {})
        self.calls.append((path, params))
        if self.fail_at == len(self.calls):
            raise OSError("503")
        rows = [c for c in self.credits
                if rec._ts(c["created_time"]) >= params.get("min_ts", 0)]
        i = int(params.get("cursor") or 0)
        return {"credits": rows[i:i + self.page],
                "cursor": str(i + self.page) if i + self.page < len(rows) else ""}


def _credit(cid, when, event="KXA-26DEC20", amount="1.50", reason=None, **kw):
    return dict({"credit_id": cid, "type": "incentive", "status": "applied",
                 "amount_dollars": amount, "created_time": when,
                 "reason": reason or f"Liquidity Incentive for event {event}"}, **kw)


class TestCreditPull(unittest.TestCase):
    """Jack 2026-12-26 "Yes" to "Should I set up the daily pull of real
    rewards?": the ledger is read from Kalshi's own credit list, not pasted."""

    def setUp(self):
        d = tempfile.mkdtemp()
        for name, val in (("STATUS_DIR", d), ("LEDGER_PATH", os.path.join(d, "reward_credits.csv")),
                          ("CALIB_PATH", os.path.join(d, "reward_calibration.json"))):
            p = mock.patch.object(rec, name, val)
            p.start()
            self.addCleanup(p.stop)

    def pull(self, credits, **kw):
        api, out = _FakeCredits(credits, **kw), io.StringIO()
        with contextlib.redirect_stdout(out):
            added = rec.pull_credits(get=api.get)
        return added, api, out.getvalue()

    def test_every_page_is_read_and_a_repeat_changes_nothing(self):
        credits = [_credit(str(i), f"2026-12-2{i}T12:00:00Z") for i in range(5)]
        credits.append(_credit("5", "2026-12-24T12:00:00Z"))   # same day, event, amount: a 2nd market
        added, api, out = self.pull(credits)
        self.assertEqual((added, len(api.calls)), (6, 3))
        self.assertNotIn("min_ts", api.calls[0][1])            # an empty ledger: the whole history
        self.assertEqual(rec.load_ledger().count(("2026-12-24", "KXA-26DEC20", 1.5, "Liquidity")), 2)
        self.assertIn("6 new ($9.00)", out)
        credits.append(_credit("6", "2026-12-25T12:00:00Z", amount="2.00"))
        added, api, out = self.pull(credits)
        self.assertEqual(added, 1)
        self.assertIn("1 new ($2.00); ledger 7 credits through 2026-12-25", out)
        # from 00:00 in New York, 7 days before the ledger's last credit
        self.assertEqual(api.calls[0][1]["min_ts"], rec._ts("2026-12-17T05:00:00Z"))
        self.assertEqual(self.pull(credits)[0], 0)
        self.assertEqual(len(rec.load_ledger()), 7)

    def test_a_row_that_slides_onto_the_next_page_counts_once(self):
        a, b, c = (_credit(x, f"2026-12-2{x}T12:00:00Z") for x in "321")
        pages = iter([{"credits": [a, b], "cursor": "p2"}, {"credits": [b, c], "cursor": ""}])
        rows = rec.fetch_credits(get=lambda path, params: next(pages))
        self.assertEqual([r["credit_id"] for r in rows], ["3", "2", "1"])

    def test_a_read_that_stops_early_writes_nothing(self):
        credits = [_credit(str(i), f"2026-12-2{i}T12:00:00Z") for i in range(5)]
        with self.assertRaises(OSError):
            self.pull(credits, fail_at=2)
        self.assertFalse(os.path.exists(rec.LEDGER_PATH))
        for answer, why in (({"error": "x"}, "no `credits` list"),
                            ({"credits": [{"type": "incentive"}]}, "without an id"),
                            ({"credits": [], "cursor": "same"}, "the cursor repeated")):
            with self.assertRaisesRegex(rec.CreditPullError, why):
                rec.pull_credits(get=lambda path, params, a=answer: a)
        with mock.patch.object(rec, "CREDIT_PULL_MAX_PAGES", 2), \
                self.assertRaisesRegex(rec.CreditPullError, "still going after 2 pages"):
            self.pull(credits)
        self.assertFalse(os.path.exists(rec.LEDGER_PATH))

    def test_a_credit_is_dated_in_new_york_summer_and_winter(self):
        rows, _left = rec.credit_rows([
            _credit("1", "2026-07-02T03:59:59.123456Z"), _credit("2", "2026-07-02T04:00:00Z"),
            _credit("3", "2026-12-02T04:59:59Z"), _credit("4", "2026-12-02T05:00:00Z")])
        self.assertEqual([r[0] for r in rows], ["2026-07-01", "2026-07-02", "2026-12-01", "2026-12-02"])

    def test_only_rewards_paid_enter_the_ledger(self):
        rows, left = rec.credit_rows([
            _credit("1", "2026-12-02T12:00:00Z"),
            _credit("2", "2026-12-02T12:00:00Z", reason="Volume Incentive for event KXV-26", amount="0.31"),
            _credit("3", "2026-12-02T12:00:00Z", type="interest"),
            _credit("4", "2026-12-02T12:00:00Z", status="pending"),
            _credit("5", "2026-12-02T12:00:00Z", reason="referral", amount="25.00")])
        self.assertEqual(rows, [("2026-12-02", "KXA-26DEC20", 1.5, "Liquidity"),
                                ("2026-12-02", "KXV-26", 0.31, "Volume")])
        self.assertEqual(dict(left), {"type interest": 1, "incentive, status pending": 1,
                                      "incentive, reason not a reward's: referral": 1})

    def test_a_ledger_row_kalshi_does_not_list_stops_the_merge(self):
        """Its date or title read another way would count that money twice."""
        old = [("2026-12-20", "KXA-26DEC20", 1.5, "Liquidity"),
               ("2026-12-01", "KXOLD-26", 9.0, "Liquidity")]     # before the overlap: not checked
        rec.write_ledger(old)
        moved = [_credit("1", "2026-12-21T12:00:00Z")]
        with self.assertRaisesRegex(rec.CreditPullError, r"1 ledger credits since 2026-12-13 \(\$1\.50\)"):
            self.pull(moved)
        self.assertEqual(sorted(rec.load_ledger()), sorted(old))
        self.assertEqual(self.pull(moved + [_credit("0", "2026-12-20T12:00:00Z")])[0], 1)

    def run_main(self, *args, fails=(), **patches):
        """main() with its steps faked: (exit code, the steps run, the output)."""
        ran, out = [], io.StringIO()

        def step(name, ret=None):
            def run(*a, **k):
                ran.append(name)
                if name in fails:
                    raise OSError(f"{name} 503")
                return ret
            return run
        with mock.patch.multiple(rec, refresh_programs=step("programs"), pull_credits=step("credits"),
                                 reconcile=step("reconcile", ([], [])), report=step("report", {}),
                                 write_calibration=step("calibration"), **patches), \
                contextlib.redirect_stdout(out):
            rc = rec.main(list(args))
        return rc, ran, out.getvalue()

    def test_the_daily_job_pulls_then_calibrates_and_one_failure_stops_no_other(self):
        cal = ["reconcile", "report", "calibration"]
        self.assertEqual(self.run_main("--refresh-programs")[:2], (0, ["programs", "credits"] + cal))
        rc, ran, out = self.run_main("--refresh-programs", fails=("credits",))
        self.assertEqual((rc, ran), (1, ["programs", "credits"]))
        self.assertIn("credit pull FAILED, ledger unchanged: OSError: credits 503", out)
        rc, ran, out = self.run_main("--refresh-programs", fails=("programs",))
        self.assertEqual((rc, ran), (1, ["programs", "credits"] + cal))
        self.assertIn("program refresh FAILED: OSError: programs 503", out)
        self.assertEqual(self.run_main("--pull-credits")[:2], (0, ["credits"]))
        self.assertEqual(self.run_main("--pull-credits", "--report")[:2], (0, ["credits"] + cal))

    def test_the_kill_switch_leaves_the_program_refresh_alone(self):
        rc, ran, out = self.run_main("--refresh-programs", CREDIT_PULL=False)
        self.assertEqual((rc, ran), (0, ["programs"]))
        self.assertIn("the pull is off", out)


class TestRecentPay(unittest.TestCase):
    """Paid against estimated, each period beside the credits that paid it: on
    12/26 a day's pay set beside the same day's accrual read 3% short, and the
    same money matched by period read 2.6% over."""

    A = ("2026-12-18T05:00:00Z", "2026-12-20T05:00:00Z")
    B = ("2026-12-20T05:00:00Z", "2026-12-21T17:00:00Z")

    def bounds(self):
        return [(rec._ts(a), rec._ts(b)) for a, b in (self.A, self.B)]

    def test_each_period_is_paid_on_its_own_and_only_over_the_minimum(self):
        hours = {_h(self.A[0]): 1.25, _h(self.A[0]) + 30: 1.0, _h(self.B[0]): 0.6}
        self.assertEqual(rec.paid_units(hours, self.bounds()), [(rec._ts(self.A[1]), 2.25)])
        hours[_h(self.B[0]) + 5] = 0.5
        self.assertEqual([(e, round(v, 6)) for e, v in rec.paid_units(hours, self.bounds())],
                         [(rec._ts(self.A[1]), 2.25), (rec._ts(self.B[1]), 1.1)])

    def test_the_units_add_up_to_the_floored_accrual(self):
        hours = {_h(self.A[0]) + i: 0.07 * (i % 5) for i in range(84)}
        got = rec.paid_units(hours, self.bounds())
        paid, _n, _per, _out = rec.floored_accrual(sum(hours.values()), hours, self.bounds())
        self.assertAlmostEqual(sum(v for _e, v in got), paid, places=6)

    def test_reconcile_puts_a_period_on_the_day_after_its_last(self):
        """Ends 00:00 in New York 12/20: 12/19 was its last day, paid 12/20.
        Ends 12:00 on 12/21: paid 12/22."""
        t = "KXA-26DEC21-T1"
        hours = {_h(self.A[0]): 2.0, _h(self.B[0]): 3.0}
        progs = {t: {"start": self.A[0], "end": self.B[1], "paid": True,
                     "periods": [[*self.A, True], [*self.B, True]]}}
        ledger = [("2026-12-20", "KXA-26DEC21", 2.10, "Liquidity"),
                  ("2026-12-22", "KXA-26DEC21", 2.40, "Liquidity"),
                  ("2026-12-22", "KXB-26DEC21", 7.00, "Liquidity"),       # never quoted by this bot
                  ("2026-12-22", "KXA-26DEC21", 0.40, "Volume"),
                  ("2026-11-24", "KXA-26DEC21", 5.00, "Liquidity")]       # before the 28 days
        est = {t: {"est": 5.0, "first": rec._ts(self.A[0]), "last": rec._ts(self.B[1]),
                   "cycles": 9, "two_sided": 9}}
        with mock.patch.object(rec, "load_ledger", return_value=ledger), \
                mock.patch.object(rec, "rebuild_hourly", return_value={t: hours}), \
                mock.patch.object(rec, "rebuild_estimates", return_value=est), \
                mock.patch.object(rec, "load_programs", return_value=progs):
            rec.reconcile(now_utc=datetime(2026, 12, 23, tzinfo=timezone.utc))
        self.assertEqual(rec.LAST_DUE, {("KXA-26DEC21", "2026-12-20"): [2.0, 1],
                                        ("KXA-26DEC21", "2026-12-22"): [3.0, 1]})
        got = rec.recent_pay(ledger, rec.LAST_DUE, {"KXA-26DEC21"})
        self.assertEqual((got["from"], got["to"], got["days"]), ("2026-11-25", "2026-12-22", 28))
        self.assertEqual((got["paid"], got["est"], got["ratio"], got["n_paid"], got["n_est"]),
                         (4.5, 5.0, 0.9, 2, 2))
        self.assertEqual(got["series"], {"KXA": {"paid": 4.5, "est": 5.0, "n_paid": 2, "n_est": 2}})
        # by credit date, every day of the window, a day nothing was due or paid too
        self.assertEqual((len(got["by_day"]), min(got["by_day"]), max(got["by_day"])), (28, "2026-11-25", "2026-12-22"))
        self.assertEqual({d: v for d, v in got["by_day"].items() if v["n_paid"] or v["n_est"]}, {
            "2026-12-20": {"paid": 2.1, "est": 2.0, "n_paid": 1, "n_est": 1},
            "2026-12-22": {"paid": 2.4, "est": 3.0, "n_paid": 1, "n_est": 1}})
        self.assertEqual(got["by_day"]["2026-12-21"], {"paid": 0.0, "est": 0.0, "n_paid": 0, "n_est": 0})

    def test_the_events_furthest_apart_are_named_each_way(self):
        ledger = [("2026-12-22", "KXA-1", 1.0, "Liquidity"), ("2026-12-22", "KXB-1", 9.0, "Liquidity"),
                  ("2026-12-22", "KXC-1", 3.0, "Liquidity")]
        due = {("KXA-1", "2026-12-22"): [4.0, 2], ("KXC-1", "2026-12-22"): [3.2, 1]}
        got = rec.recent_pay(ledger, due, {"KXA-1", "KXB-1", "KXC-1"})
        self.assertEqual([r["event"] for r in got["events_paid_less"]], ["KXA-1"])
        self.assertEqual([r["event"] for r in got["events_paid_more"]], ["KXB-1"])
        self.assertIsNone(rec.recent_pay([], {}, set()))

    def test_the_newest_pay_day_and_the_last_week_are_totals_only(self):
        """Jack 2026-12-28: "Build all" -- the dashboard's scoreboard reads these."""
        ledger = [("2026-12-22", "KXA-1", 1.0, "Liquidity"), ("2026-12-20", "KXA-1", 2.0, "Liquidity"),
                  ("2026-12-10", "KXA-1", 8.0, "Liquidity")]
        due = {("KXA-1", "2026-12-22"): [1.5, 1], ("KXA-1", "2026-12-20"): [2.5, 2],
               ("KXA-1", "2026-12-10"): [9.0, 1]}
        self.assertEqual(rec.recent_short(ledger, due, {"KXA-1"}), [
            {"days": 1, "from": "2026-12-22", "to": "2026-12-22", "paid": 1.0, "est": 1.5, "n_paid": 1, "n_est": 1,
             "ratio": 0.6667},
            {"days": 7, "from": "2026-12-16", "to": "2026-12-22", "paid": 3.0, "est": 4.0, "n_paid": 2, "n_est": 3,
             "ratio": 0.75}])
        self.assertEqual(rec.recent_short([], {}, set()), [])
        self.assertEqual(rec.RECENT_SHORT_DAYS, (1, 7))


PAGE_FAILS_ONCE = 1


if __name__ == "__main__":
    unittest.main()
