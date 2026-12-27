"""Tests for imm_quote_gaps (the morning "IMM quotes and overrides" email).

Its own file: importing imm_quote_gaps applies the live launcher's env."""
import inspect
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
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
        # The rule is armed here, never inherited (2026-12-11): test_incentive_mm
        # turns it off for its own fixtures when it is IMPORTED, and
        # `python -m unittest` imports every module it is given before any test
        # runs, so in one process with it (either order) these two ran with the
        # rule off and failed, while each passed alone. Its own
        # TestFallbackCutoffs arms the rule the same way.
        # The off file is looked up at most every OFF_FILE_TTL_S: every call here.
        for p in (mock.patch.object(imm, "FALLBACK_CUTOFF_RULE", True),
                  mock.patch.object(imm, "OFF_FILE_TTL_S", 0.0),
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


class TestFarCpi(unittest.TestCase):
    """R-261209-05 (Jack 2026-12-10: "do the housekeeping"): the 12/10 04:18 ET scan,
    inside the 13:30Z CPI release's stand-aside (cpi_far_fair.json empty by design),
    read every far KXCPI / KXECONSTATCPI market as "blocklisted" -- 19 of the 12/09
    review's 20 top misses, under Jack's 11/11 CPI stop -- though the bot had quoted
    them off the far-CPI fair all day. The scan now asks the bot's own questions."""

    REL = datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)      # the 12/10 CPI release
    IN_WINDOW = datetime(2026, 12, 10, 9, 18, tzinfo=timezone.utc)  # the scan the 12/09 review read
    OUT = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
    FAR = "KXCPI-27MAY-T0.8"                     # releases 2027-06-10: 90+ days out
    FAR_CUT = datetime(2027, 3, 12, 12, 29, tzinfo=timezone.utc)   # close less 90 days
    NEAR = "KXCPI-27JAN-T0.2"                    # releases 2027-02-11: its cutoff was 11/13
    NEAR_CUT = datetime(2026, 11, 13, 13, 29, tzinfo=timezone.utc)
    WHY = "release stand-aside: 8h before to 6h after the 2026-12-10 13:30Z release"

    class _Bot:
        _blocked = staticmethod(g.imm.IncentiveMarketMaker._blocked)    # the bot's own

    def setUp(self):
        imm = g.imm
        self.tmp = tempfile.mkdtemp(prefix="imm_far_cpi_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "cpi_far_fair.json")
        for p in (mock.patch.dict(imm._cpi_far_state, {"mtime": 1.0, "markets": {}, "events": {}}),
                  mock.patch.object(imm, "CPI_FAR_SERIES", ("KXCPI", "KXECONSTATCPI")),
                  mock.patch.object(imm, "CPI_FAR_FILE", self.path),
                  mock.patch.object(g, "FAR_CPI", True)):
            p.start()
            self.addCleanup(p.stop)

    def put(self, gen, why="", releases=None):
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump({"generated_at": gen.isoformat(), "why_none": why, "markets": {},
                       "releases": [r.isoformat() for r in (releases or [self.REL])]}, fh)

    @staticmethod
    def meta(cutoff):
        return SimpleNamespace(cutoff=cutoff)

    def test_the_bot_blocks_an_unpriced_far_market_and_admits_a_priced_one(self):
        # what the scan's verdict stands on: _blocked reads cpi_far_priced
        self.assertTrue(self._Bot._blocked(self.FAR))
        real = g.imm.cpi_far_priced
        with g._far_cpi_priced_for(self.FAR):
            self.assertFalse(self._Bot._blocked(self.FAR))
            self.assertTrue(self._Bot._blocked(self.NEAR))        # only the one asked about
        self.assertIs(g.imm.cpi_far_priced, real)
        with self.assertRaises(ValueError), g._far_cpi_priced_for(self.FAR):
            raise ValueError("boom")
        self.assertIs(g.imm.cpi_far_priced, real)                # restored after a raise too

    def test_the_fair_state(self):
        self.assertEqual(g.far_cpi_fair_state(self.IN_WINDOW), {"pause": None, "why": "fair file missing"})
        self.put(self.IN_WINDOW - timedelta(minutes=5), self.WHY)
        st = g.far_cpi_fair_state(self.IN_WINDOW)
        self.assertEqual((st["pause"], st["why"]), (self.REL.timestamp(), self.WHY))
        # the writer's own window (cpi_far_fair.pause_now): 8 h before to 6 h after, end open
        self.assertIsNotNone(g.far_cpi_fair_state(self.REL - timedelta(hours=8))["pause"])
        self.assertIsNone(g.far_cpi_fair_state(self.REL - timedelta(hours=8, seconds=1))["pause"])
        self.assertIsNone(g.far_cpi_fair_state(self.REL + timedelta(hours=6))["pause"])
        # a current file that prices other markets, a stale one, a why with commas
        self.put(self.OUT - timedelta(minutes=10))
        self.assertEqual(g.far_cpi_fair_state(self.OUT), {"pause": None, "why": "not priced"})
        self.put(self.OUT - timedelta(hours=3))
        self.assertEqual(g.far_cpi_fair_state(self.OUT)["why"], "fair file 180 min old")
        self.put(self.OUT, "surface check: 2 problem(s), nothing priced -- a, b")
        self.assertNotIn(",", g.far_cpi_fair_state(self.OUT)["why"])

    def test_the_verdict(self):
        bot, far, near = self._Bot(), self.meta(self.FAR_CUT), self.meta(self.NEAR_CUT)
        paused, why = {"pause": self.REL.timestamp(), "why": self.WHY}, {"pause": None, "why": "fair file 120 min old"}
        self.assertEqual(g.far_cpi_verdict(bot, self.FAR, far, self.IN_WINDOW, paused), g.FAR_CPI_PAUSED)
        self.assertEqual(g.far_cpi_verdict(bot, self.FAR, far, self.OUT, why),
                         "far CPI: no fair (fair file 120 min old)")
        # inside 90 days Jack's CPI stop is the rule
        self.assertIsNone(g.far_cpi_verdict(bot, self.NEAR, near, self.IN_WINDOW, paused))
        buf = timedelta(minutes=g.imm.CUTOFF_SCREEN_BUFFER_MIN, seconds=-1)
        self.assertIsNone(g.far_cpi_verdict(bot, self.FAR, self.meta(self.OUT + buf),
                                            self.OUT, why))     # within the bot's cutoff-screen buffer
        self.assertIsNone(g.far_cpi_verdict(bot, self.FAR, None, self.OUT, why))           # no details read
        self.assertIsNone(g.far_cpi_verdict(bot, self.FAR, self.meta(None), self.OUT, why))
        self.assertIsNone(g.far_cpi_verdict(bot, "KXCPICOREYOY-27MAY-T3.0", far, self.OUT, why))  # not a far series
        with mock.patch.object(g.imm, "ENS_SKIP_MARKETS", frozenset({self.FAR})):
            self.assertIsNone(g.far_cpi_verdict(bot, self.FAR, far, self.OUT, why))        # another block holds it
        with mock.patch.object(g, "FAR_CPI", False):
            self.assertIsNone(g.far_cpi_verdict(bot, self.FAR, far, self.IN_WINDOW, paused))   # the kill switch
        # the labels stay out of the deliberate class (review "blocklist", ideas "blocklisted")
        for lab in (g.FAR_CPI_PAUSED, "far CPI: no fair (fair file 120 min old)"):
            self.assertNotIn("blocklist", lab)
            self.assertFalse(lab.startswith(("blocklisted", "frozen")))

    def rows(self):
        def row(t, cut, reason="blocklisted", pool=10.0):
            return {"ticker": t, "series": t.split("-")[0], "reason": reason, "pool": pool,
                    "meta": None if cut is None else self.meta(cut)}
        return [row(self.FAR, self.FAR_CUT), row("KXECONSTATCPI-27JUN10-E0.3", self.FAR_CUT, pool=4.0),
                row(self.NEAR, self.NEAR_CUT, pool=5.0),
                row("KXCPI-27FEB-T0.1", self.FAR_CUT, reason="under payout floor"),
                row("KXOPENSOURCESHARE-26DEC13-B40", self.FAR_CUT),
                row("KXCPI-27MAR-T0.9", None)]

    def test_the_release_window_drops_far_markets_and_keeps_the_stop(self):
        self.put(self.IN_WINDOW - timedelta(minutes=5), self.WHY)
        rows = self.rows()
        out = g.apply_far_cpi(self._Bot(), rows, self.IN_WINDOW)
        self.assertEqual(out, {"markets": 2, "pool": 14.0})
        self.assertEqual([r["reason"] for r in rows],
                         ["dead", "dead", "blocklisted", "under payout floor", "blocklisted", "blocklisted"])

    def test_outside_the_window_a_missing_fair_says_why(self):
        self.put(self.OUT - timedelta(hours=2), "")
        rows = self.rows()
        out = g.apply_far_cpi(self._Bot(), rows, self.OUT)
        self.assertEqual(out, {"markets": 0, "pool": 0.0})
        self.assertEqual(rows[0]["reason"], "far CPI: no fair (fair file 120 min old)")
        self.assertEqual([r["reason"] for r in rows[2:]],
                         ["blocklisted", "under payout floor", "blocklisted", "blocklisted"])

    def test_the_file_is_read_once_and_only_for_far_cpi_rows_and_the_kill_switch(self):
        self.put(self.IN_WINDOW, self.WHY)
        with mock.patch.object(g, "far_cpi_fair_state", wraps=g.far_cpi_fair_state) as st:
            g.apply_far_cpi(self._Bot(), self.rows(), self.IN_WINDOW)
            self.assertEqual(st.call_count, 1)
            g.apply_far_cpi(self._Bot(), self.rows()[3:5], self.IN_WINDOW)
            self.assertEqual(st.call_count, 1)                       # no blocked far CPI row: no read
            with mock.patch.object(g, "FAR_CPI", False):
                rows = self.rows()
                self.assertEqual(g.apply_far_cpi(self._Bot(), rows, self.IN_WINDOW), {"markets": 0, "pool": 0.0})
            self.assertEqual(st.call_count, 1)
        self.assertEqual([r["reason"] for r in rows][:3], ["blocklisted"] * 3)      # the pattern alone

    PCE = "KXPCEHEADYOY-28JAN27-B2.2"             # closes 2028-01-27
    PCE_CUT = datetime(2027, 10, 29, 13, 29, tzinfo=timezone.utc)
    PCE_REL = datetime(2027, 1, 28, 13, 30, tzinfo=timezone.utc)      # a PCE release

    def put_pce(self, gen, why):
        self.put(gen, why="")
        with open(self.path, encoding="utf-8") as fh:
            js = json.load(fh)
        js["pce"] = {"why_none": why, "release_months": {self.PCE_REL.isoformat(): "2026-12"}}
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(js, fh)

    def test_headline_pce_reads_its_own_block(self):
        """KXPCEHEADYOY (2026-12-27): the same path, stood aside at PCE releases too"""
        far = mock.patch.object(g.imm, "CPI_FAR_SERIES", ("KXCPI", "KXECONSTATCPI", g.imm.PCE_FAR_SERIES))
        far.start()
        self.addCleanup(far.stop)
        bot, meta = self._Bot(), self.meta(self.PCE_CUT)
        self.assertTrue(bot._blocked(self.PCE))                  # unpriced: blocked, as CPI is
        # at a PCE release: PCE is held, CPI is not
        at = self.PCE_REL - timedelta(hours=1)
        self.put_pce(at, "release stand-aside: 8h before to 6h after the PCE release")
        st = g.far_cpi_fair_state(at)
        self.assertEqual((st["pause"], st["why"]), (None, "not priced"))
        self.assertEqual(st["pce"]["pause"], self.PCE_REL.timestamp())
        self.assertEqual(g.far_cpi_verdict(bot, self.PCE, meta, at, st), g.FAR_PCE_PAUSED)
        self.assertEqual(g.far_cpi_verdict(bot, self.FAR, self.meta(self.PCE_CUT), at, st),
                         "far CPI: no fair (not priced)")
        # at a CPI release: both
        self.put_pce(self.IN_WINDOW, "")
        st = g.far_cpi_fair_state(self.IN_WINDOW)
        self.assertEqual((st["pause"], st["pce"]["pause"]), (self.REL.timestamp(),) * 2)
        # outside both: PCE's own reason; a stale file says its age for both
        self.put_pce(self.OUT, "no PCE trend, retrying")
        self.assertEqual(g.far_cpi_verdict(bot, self.PCE, meta, self.OUT, g.far_cpi_fair_state(self.OUT)),
                         "far PCE: no fair (no PCE trend; retrying)")
        self.put_pce(self.OUT - timedelta(hours=3), "")
        self.assertEqual(g.far_cpi_verdict(bot, self.PCE, meta, self.OUT, g.far_cpi_fair_state(self.OUT)),
                         "far PCE: no fair (fair file 180 min old)")
        # a file from before the block, or none at all: still a reason, never a crash
        self.put(self.OUT)
        self.assertEqual(g.far_cpi_verdict(bot, self.PCE, meta, self.OUT, g.far_cpi_fair_state(self.OUT)),
                         "far PCE: no fair (not priced)")
        os.remove(self.path)
        self.assertEqual(g.far_cpi_verdict(bot, self.PCE, meta, self.OUT, g.far_cpi_fair_state(self.OUT)),
                         "far PCE: no fair (fair file missing)")
        # the scan drops a PCE row at a PCE release and keeps CPI's
        self.put_pce(at, "release stand-aside")
        rows = [{"ticker": t, "series": t.split("-")[0], "reason": "blocklisted", "pool": 24.0,
                 "meta": meta} for t in (self.PCE, self.FAR)]
        self.assertEqual(g.apply_far_cpi(bot, rows, at), {"markets": 1, "pool": 24.0})
        self.assertEqual([r["reason"] for r in rows], ["dead", "far CPI: no fair (not priced)"])

    def test_the_scan_runs_it_before_the_dead_filter(self):
        src = inspect.getsource(g.classify_and_estimate)
        self.assertRegex(src, r"far_paused = apply_far_cpi\(bot, other_rows, now_utc\)\s*\n\s*"
                              r"rows = \[r for r in rows if r\[\"reason\"\] != \"dead\"\]")
        self.assertIn('"far_cpi_paused": far_paused["markets"]', src)


if __name__ == "__main__":
    unittest.main()
