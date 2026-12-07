"""Tests for imm_quote_gaps (the morning "IMM quotes and overrides" email).

Its own file: importing imm_quote_gaps applies the live launcher's env."""
import inspect
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import imm_quote_gaps as g

NOW = datetime(2026, 10, 7, 11, 20, tzinfo=timezone.utc)


class TestOutsideReason(unittest.TestCase):
    """12/03: with the open-scan tier off, a series on the bot's scan exclusion list
    (KXDDR5, rejected 9/02) still reads as excluded, not as plain "not in allowlist"
    -- the 12/02 review offered DDR5 as a program nobody had decided on."""

    def test_the_exclusion_list_is_a_decision_with_the_tier_on_or_off(self):
        old = g.imm.SCAN_EXCLUDE_PREFIXES
        g.imm.SCAN_EXCLUDE_PREFIXES = ("KXDDR5", "KXBTC")
        try:
            for su in ("off", "allowlist_off", "excluded_family"):
                self.assertEqual(g.outside_reason(su, "KXDDR5MS"), "excluded family (open-scan)", su)
            self.assertEqual(g.outside_reason("off", "KXOAIPERSONALAGENT"), "not in allowlist")
            self.assertEqual(g.outside_reason("family_pending", "KXDDR5MS"), "not in allowlist")
        finally:
            g.imm.SCAN_EXCLUDE_PREFIXES = old

    def test_the_bots_own_list_holds_ddr5(self):
        self.assertTrue(any("KXDDR5MS".startswith(p) for p in g.imm.SCAN_EXCLUDE_PREFIXES))


class TestConfigGapLines(unittest.TestCase):
    """Jack 2026-10-07: "also resolve issues like this going forward" -- the
    live bot's hand-config gaps go under ACTION NEEDED, one line a series."""

    def test_one_line_per_series(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config_gaps.json")
            self.assertEqual(g.config_gap_lines(NOW, p), [])        # no file
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"updated_at": "2026-10-07T11:00:00Z", "gaps": {
                    "KXA-27": {"series": "KXA", "msg": "no date"},
                    "KXA-28": {"series": "KXA", "msg": "no date"},
                    "KXB-26": {"series": "KXB", "msg": "no election day"}}}, f)
            lines = g.config_gap_lines(NOW, p)
            self.assertIn("3 event(s) in 2 series", lines[0])
            self.assertIn("2026-10-07T11:00:00Z", lines[0])
            self.assertEqual(lines[1:], ["  KXA (+1 more): no date",
                                         "  KXB: no election day", ""])
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"gaps": {}}, f)
            self.assertEqual(g.config_gap_lines(NOW, p), [])
            with open(p, "w", encoding="utf-8") as f:
                f.write("{not json")
            self.assertEqual(g.config_gap_lines(NOW, p), [])


class _Meta:
    def __init__(self, ticker):
        self.ticker = ticker
        self.est_dollars_per_day = 0.0


class _BatchClient:
    """GET /markets/orderbooks: up to 100 tickers a call, books in the single
    read's shape; `fail_on` makes that call (1-based) raise; `drop` leaves
    tickers out of the answer."""
    markets_url = "/markets"

    def __init__(self, fail_on=None, drop=()):
        self.calls = []
        self.fail_on = fail_on
        self.drop = set(drop)

    def get(self, path, params=None):
        self.calls.append((path, list((params or {}).get("tickers") or [])))
        if self.fail_on and len(self.calls) == self.fail_on:
            raise RuntimeError("HTTP 503")
        return {"orderbooks": [{"ticker": t, "orderbook_fp": {"yes_dollars": [["0.4000", "10.00"]],
                                                              "no_dollars": []}}
                               for t in self.calls[-1][1] if t not in self.drop]}


class _Bot:
    """The scan bot's estimator: reads the candidate book through
    _read_candidate_book (a class method, like the real bot's); a batch book
    earns $1/day, a single read $0.50, so tests can tell the paths apart."""
    def __init__(self):
        self.single_reads = []

    def _read_candidate_book(self, ticker):
        self.single_reads.append(ticker)
        return {"orderbook": {"yes": [[40, 5]], "no": []}}

    def _estimate_candidate_yield(self, meta, _held):
        ob = self._read_candidate_book(meta.ticker)
        meta.est_dollars_per_day = 1.0 if "orderbook_fp" in ob else 0.5
        return True


def _rows(n, start=0):
    return [{"ticker": f"KXT-{i}", "meta": _Meta(f"KXT-{i}"), "reason": None, "est": None}
            for i in range(start, start + n)]


class TestFallbackMirror(unittest.TestCase):
    """P6 FALLBACK CUTOFFS (Jack 2026-12-04): build_meta, the offline mirror of
    the bot's cutoffs, names each cutoff's source and reads the live bot's
    fallback file (read-only), so a market the bot stood down reads stood down
    in the gap scans and the dashboard too, with its reason -- never as a gap
    nobody can explain."""

    T, EV = "KXFOO-27FEB01-T1", "KXFOO-27FEB01"

    class _Resolver:
        def resolve(self, series, ev):
            return None

    def setUp(self):
        imm = g.imm
        self.tmp = tempfile.mkdtemp(prefix="imm_fallback_mirror_")
        self._saved = (imm.FALLBACK_CUTOFF_FILE, dict(imm._fallback_file_state))
        imm.FALLBACK_CUTOFF_FILE = os.path.join(self.tmp, "cutoff_fallback_seen.json")
        imm._fallback_file_state.update(mtime=None, events={})
        self.bot = _Bot()
        self.bot.resolver = self._Resolver()
        # the off file is looked up at most every OFF_FILE_TTL_S: every call here
        for p in (mock.patch.object(imm, "OFF_FILE_TTL_S", 0.0),
                  mock.patch.object(imm, "_off_files", {})):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        imm = g.imm
        imm.FALLBACK_CUTOFF_FILE = self._saved[0]
        imm._fallback_file_state.clear()
        imm._fallback_file_state.update(self._saved[1])

    def _meta(self, exp=None):
        m = {"ticker": self.T, "event_ticker": self.EV, "status": "active",
             "close_time": "2027-02-02T00:00:00Z"}
        if exp:
            m["expected_expiration_time"] = exp
        info = {"start": NOW, "end": datetime(2026, 10, 14, tzinfo=timezone.utc),
                "dollars_per_day": 10.0, "target": 100.0, "df": 0.5}
        return g.build_meta(self.bot, self.T, info, m, NOW)

    def test_the_bots_stand_down_is_mirrored(self):
        imm = g.imm
        td = imm.parse_event_date(self.EV)
        meta = self._meta()
        self.assertEqual((meta.cutoff, meta.cutoff_src), (td, "ticker?"))   # not met yet
        with open(imm.FALLBACK_CUTOFF_FILE, "w", encoding="utf-8") as f:
            json.dump({"events": {self.EV: NOW.timestamp() - 600}}, f)
        meta = self._meta()
        self.assertEqual((meta.cutoff, meta.cutoff_src),
                         (imm.RELEASE_GUARD_UNKNOWN, imm.FALLBACK_STOOD_DOWN_SRC))
        old = imm.FALLBACK_CUTOFF_RULE
        imm.FALLBACK_CUTOFF_RULE = False                      # the kill switch
        try:
            self.assertEqual(self._meta().cutoff, td)
        finally:
            imm.FALLBACK_CUTOFF_RULE = old
        # ...and its file (landing review P6-4): this process reads it too
        off = os.path.join(imm.STATUS_DIR, imm.FALLBACK_RULE_OFF_NAME)
        with open(off, "w", encoding="utf-8") as f:
            f.write("off")
        try:
            self.assertEqual(self._meta().cutoff, td)
        finally:
            os.remove(off)
        self.assertEqual(self._meta().cutoff, imm.RELEASE_GUARD_UNKNOWN)   # back on
        # Kalshi's expiration corroborates the date: never a fallback
        meta = self._meta(exp="2027-02-01T15:00:00Z")
        self.assertEqual((meta.cutoff, meta.cutoff_src), (td, "ticker"))
        os.remove(imm.FALLBACK_CUTOFF_FILE)
        self.assertIsNone(imm.fallback_first_seen(self.EV))


    def test_the_breaker_and_the_next_refresh_are_mirrored(self):
        # r4 2026-12-05: the mirror stood down what the bot did not -- while
        # its BREAKER held, and from the minute of the first sighting
        imm = g.imm
        td = imm.parse_event_date(self.EV)

        def put(d):
            with open(imm.FALLBACK_CUTOFF_FILE, "w", encoding="utf-8") as f:
                json.dump(d, f)
            imm._fallback_file_state["mtime"] = None          # (a write in the same second)
        put({"tripped": True, "events": {self.EV: NOW.timestamp() - 3600}})
        self.assertEqual(self._meta().cutoff, td)              # the breaker holds
        put({"tripped": False, "events": {self.EV: NOW.timestamp() - 60}})
        self.assertEqual(self._meta().cutoff, td)              # met a minute ago: not yet
        put({"events": {self.EV: NOW.timestamp() - imm.UNIVERSE_REFRESH_SECS}})
        self.assertEqual(self._meta().cutoff, imm.RELEASE_GUARD_UNKNOWN)
        # a market in a window Jack set by hand (r4, A7): as the bot, not stood down
        with mock.patch.object(imm, "fallback_hand_listed", lambda t, ev: "its wave list"):
            self.assertEqual(self._meta().cutoff, td)


class TestScanArchive(unittest.TestCase):
    """R-261124-24 (Jack 2026-11-25: "Push and archive"): every scan is one line of
    gap_scans_<UTC date>.jsonl, so the review can add up the whole day."""

    def test_one_compact_line_a_scan_and_the_kill_switch(self):
        end = datetime(2026, 11, 26, 5, tzinfo=timezone.utc)
        rows = [{"event": "KXA-1", "series": "KXA", "n": 3, "n_est": 3, "pool": 12.345, "est": 1.23456,
                 "yld": None, "reason": "blocklisted", "end": end},
                {"event": "KXB-1", "series": "KXB", "n": 1, "n_est": 0, "pool": 5.0, "est": None,
                 "yld": None, "reason": "not read (budget)", "end": None}]
        ctx = {"programs": 10, "books_read": 4, "batch_error": "", "not_scalar": [1, 2]}
        with tempfile.TemporaryDirectory() as d:
            p = g.archive_scan(rows, ctx, NOW, source="email", path_dir=d)
            self.assertTrue(p.endswith("gap_scans_2026-10-07.jsonl"))
            g.archive_scan(rows, ctx, NOW, path_dir=d)
            with open(p, encoding="utf-8") as fh:
                lines = fh.read().splitlines()
            self.assertEqual(len(lines), 2)
            rec = json.loads(lines[0])
            self.assertEqual((rec["ts"], rec["source"]), ("2026-10-07T11:20:00Z", "email"))
            self.assertNotIn("not_scalar", rec["ctx"])                 # scalars only
            self.assertEqual(rec["rows"][0]["est"], 1.235)
            self.assertEqual(rec["rows"][0]["end"], end.timestamp())
            self.assertIsNone(rec["rows"][1]["est"])
            self.assertEqual(json.loads(lines[1])["source"], "scan")
            saved = g.ARCHIVE_SCANS
            g.ARCHIVE_SCANS = False
            try:
                self.assertIsNone(g.archive_scan(rows, ctx, NOW, path_dir=d))
            finally:
                g.ARCHIVE_SCANS = saved
            with open(p, encoding="utf-8") as fh:
                self.assertEqual(len(fh.read().splitlines()), 2)


class TestBatchBooks(unittest.TestCase):
    """R-261124-22 (Jack 2026-11-25: "Yes, all four"): every unquoted book is
    read 100 a call, and the scan bot's single read is only borrowed."""

    def test_fetch_books_keeps_the_single_read_shape(self):
        c = _BatchClient()
        got = g.fetch_books(c, ["A", "B"])
        self.assertEqual(c.calls, [("/markets/orderbooks", ["A", "B"])])
        self.assertEqual(set(got), {"A", "B"})
        self.assertEqual(set(got["A"]), {"orderbook_fp"})           # no "ticker" key

    def test_every_row_is_estimated_on_batch_books_and_the_read_is_restored(self):
        c, bot, rows = _BatchClient(), _Bot(), _rows(250)
        out = g.estimate_batched(c, bot, rows)
        self.assertEqual((out["calls"], out["books"], out["error"]), (3, 250, None))
        self.assertEqual([len(t) for _p, t in c.calls], [100, 100, 50])
        self.assertTrue(all(r["est"] == 1.0 and r["tried"] for r in rows))
        self.assertEqual(bot.single_reads, [])
        self.assertNotIn("_read_candidate_book", vars(bot))          # class method back in charge
        self.assertEqual(bot._estimate_candidate_yield(_Meta("X"), []), True)
        self.assertEqual(bot.single_reads, ["X"])

    def test_a_failed_call_leaves_the_rest_to_single_reads(self):
        c, bot, rows = _BatchClient(fail_on=2), _Bot(), _rows(250)
        out = g.estimate_batched(c, bot, rows)
        self.assertEqual((out["calls"], out["books"]), (2, 100))
        self.assertIn("HTTP 503", out["error"])
        self.assertTrue(all(r.get("tried") for r in rows[:100]))
        self.assertFalse(any(r.get("tried") for r in rows[100:]))
        self.assertNotIn("_read_candidate_book", vars(bot))

    def test_call_cap_and_missing_tickers(self):
        c, bot, rows = _BatchClient(drop={"KXT-3"}), _Bot(), _rows(150)
        out = g.estimate_batched(c, bot, rows, max_calls=1)
        self.assertEqual((out["calls"], out["books"]), (1, 99))
        self.assertFalse(rows[3].get("tried"))                     # not in the answer
        self.assertFalse(any(r.get("tried") for r in rows[100:]))   # past the cap
        self.assertEqual(bot.single_reads, [])

    def test_unreadable_book_is_labelled(self):
        class _NoBot(_Bot):
            def _estimate_candidate_yield(self, meta, _held):
                self._read_candidate_book(meta.ticker)
                return False
        rows = _rows(2)
        g.estimate_batched(_BatchClient(), _NoBot(), rows)
        self.assertEqual([r["reason"] for r in rows], ["book unreadable"] * 2)


class TestReleaseMapIsTheBots(unittest.TestCase):
    """R-261124-18 (2026-12-06): build_meta's cutoff call saved this process's few
    series over the live bot's release_pause_map.json, so the family watch's pass 6 saw
    reports leave and come back, and emailed each return as NEW. Only the bot writes it."""

    RULES = {"rules_secondary": "USDA NASS's Cattle, Including Calves - Inventory estimate for "
                                "South Dakota"}

    def test_inside_the_block_the_map_fills_but_is_not_written(self):
        imm = g.imm
        real = imm.save_release_pause_map
        with tempfile.TemporaryDirectory() as d, mock.patch.object(imm, "STATUS_DIR", d), \
                mock.patch.object(imm, "RELEASE_PAUSE", True), mock.patch.object(imm, "log"), \
                mock.patch.dict(imm._SERIES_RELEASE_SOURCES, clear=True):
            path = os.path.join(d, imm.RELEASE_PAUSE_MAP_FILE)
            with g._no_release_map_write():
                imm.note_release_sources("KXSDCATTLE", self.RULES)
            self.assertEqual(imm._SERIES_RELEASE_SOURCES["KXSDCATTLE"], ("nass_cattle",))
            self.assertFalse(os.path.exists(path))
            self.assertIs(imm.save_release_pause_map, real)              # restored after it
            with self.assertRaises(ValueError), g._no_release_map_write():
                raise ValueError("boom")
            self.assertIs(imm.save_release_pause_map, real)              # and after a raise
            imm.note_release_sources("KXMTCATTLE", self.RULES)           # outside it, as before
            self.assertTrue(os.path.exists(path))

    def test_build_meta_makes_its_cutoff_call_inside_the_block(self):
        src = inspect.getsource(g.build_meta)
        self.assertRegex(src, r"with _no_release_map_write\(\):[^\n]*\n\s*cutoff = "
                              r"imm\.apply_series_cutoff_adjustments\(")
        self.assertEqual(src.count("apply_series_cutoff_adjustments("), 1)


if __name__ == "__main__":
    unittest.main()
