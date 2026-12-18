"""wave_fair.py: the Friday-close reference and the per-source fallback (no network)."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import importlib.util, json, math, os, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("wave_fair_t", os.path.join(HERE, "wave_fair.py"))
wf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wf)
NOW = datetime(2026, 11, 14, 2, 0, tzinfo=timezone.utc)


def ok(ref=1.0, cur=1.01):
    return lambda sym, starts=None, need_ref=True: (ref if need_ref else None, cur)


def boom(sym, starts=None, need_ref=True):
    raise OSError("down")


class WaveFairTests(unittest.TestCase):
    def test_ref_is_the_median_of_the_four_close_bars(self):
        bars = {t: v for t, v in zip(wf.REF_STARTS, [1.42793, 1.42792, 1.42711, 1.42791])}
        self.assertAlmostEqual(wf._ref(bars), 1.427915)
        bars[wf.T0] = 9.9                                  # a bar after the close is ignored
        self.assertAlmostEqual(wf._ref(bars), 1.427915)

    def test_ref_needs_two_bars(self):
        with self.assertRaises(ValueError):
            wf._ref({wf.REF_STARTS[0]: 1.0})

    def test_every_series_has_a_source(self):
        self.assertEqual(set(wf.PROXY), set(wf.CLOSE))

    def test_all_sources_up(self):
        live, failed = wf.live_moves({}, NOW, {"hl": ok(), "kraken": ok(), "bitso": ok()})
        self.assertEqual(failed, {})
        self.assertEqual(len(live), 9)
        self.assertAlmostEqual(live["KXGOLDEVENT"]["ratio"], 1.01)

    def test_a_failed_source_reuses_a_fresh_previous_price(self):
        prev = {"at": (NOW - timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "live": {"KXUSDMXNEVENT": {"src": "bitso:usd_mxn", "ref": 18.54, "now": 18.6, "ratio": 1.003}}}
        live, failed = wf.live_moves(prev, NOW, {"hl": ok(), "kraken": ok(), "bitso": boom})
        self.assertEqual(failed, {})
        self.assertAlmostEqual(live["KXUSDMXNEVENT"]["ratio"], 1.003)
        self.assertIn("from_prev", live["KXUSDMXNEVENT"])

    def test_a_failed_source_with_a_stale_previous_price_gets_no_fair(self):
        prev = {"at": (NOW - timedelta(minutes=60)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "live": {"KXUSDMXNEVENT": {"ratio": 1.003}}}
        live, failed = wf.live_moves(prev, NOW, {"hl": ok(), "kraken": ok(), "bitso": boom})
        self.assertEqual(set(failed), {"KXUSDMXNEVENT"})
        self.assertNotIn("KXUSDMXNEVENT", live)

    def test_bad_prices_count_as_a_failure(self):
        live, failed = wf.live_moves({}, NOW, {"hl": ok(), "kraken": ok(ref=0.0), "bitso": ok()})
        self.assertEqual(set(failed), {"KXAUDUSDEVENT", "KXUSDCADEVENT"})

    def test_weekend_hours_add_no_trading_time(self):
        sat = datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc)
        self.assertAlmostEqual(wf.trading_days(sat), 0.02 + wf.WEEKEND_GAP_DAYS)

    def test_a_later_weekend_counts_from_its_own_close(self):
        t0 = datetime(2026, 11, 20, 22, 0, tzinfo=timezone.utc)
        mon = datetime(2026, 11, 23, 22, 0, tzinfo=timezone.utc)      # Sun 22:00Z open + 24 h
        self.assertAlmostEqual(wf.trading_days(mon, t0), 7 / 5 + wf.WEEKEND_GAP_DAYS)


def U(*a):
    return datetime(*a, tzinfo=timezone.utc)


class WeekendRollTests(unittest.TestCase):
    """2026-11-14 (Jack: "default to running the wave for elections, after economic events, and
    things of similar shapes to what's been run on waves so far"): each weekend's close rolls by
    itself, checked against the 24/7 source's own price at the close."""

    def test_the_shut_window_is_et_and_dst_aware(self):
        self.assertEqual(wf.fx_shut_window(U(2026, 11, 14, 12)), (U(2026, 11, 13, 22), U(2026, 11, 15, 22), True))
        self.assertEqual(wf.fx_shut_window(U(2026, 11, 15, 22)), (U(2026, 11, 13, 22), U(2026, 11, 15, 22), False))
        self.assertEqual(wf.fx_shut_window(U(2026, 11, 20, 21, 59))[2], False)        # Fri 4:59 PM ET
        self.assertEqual(wf.fx_shut_window(U(2026, 11, 20, 22)), (U(2026, 11, 20, 22), U(2026, 11, 22, 22), True))
        self.assertEqual(wf.fx_shut_window(U(2026, 7, 11, 12)), (U(2026, 7, 10, 21), U(2026, 7, 12, 21), True))
        # 2027-03-14 springs forward: Fri 5 PM EST to Sun 5 PM EDT
        self.assertEqual(wf.fx_shut_window(U(2027, 3, 13, 12)), (U(2027, 3, 12, 22), U(2027, 3, 14, 21), True))
        self.assertEqual(wf.fx_next_window(U(2026, 11, 18, 12)), (U(2026, 11, 20, 22), U(2026, 11, 22, 22)))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "closes.json")
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def fetch(self, vals):
        def f(kind):
            def g(sym, t0):
                self.calls.append(sym)
                v = vals.get(sym)
                if v is None:
                    raise ValueError("not settled yet")
                return v
            return g
        return {"kalshi": f("kalshi"), "yahoo": f("yahoo")}

    def test_the_1113_weekend_keeps_the_closes_entered_by_hand(self):
        close, src, failed = wf.weekend_closes(wf.T0, {}, fetch=self.fetch({}), path=self.path)
        self.assertEqual(close, wf.CLOSE_1113)
        self.assertEqual((failed, self.calls), ({}, []))

    def test_a_new_weekend_fetches_checks_and_keeps_its_closes(self):
        t0 = U(2026, 11, 20, 22)
        vals = {"KXGOLDW": 3900.0, "KXSILVERW": 49.0, "KXCOPPERW": 6.2, "JPY=X": 158.0, "EURUSD=X": 1.10,
                "AUDUSD=X": 0.67, "MXN=X": 18.4, "CAD=X": 1.42, "GBPUSD=X": 1.33}
        ref = {s: vals[sym] * 1.001 for s, (_k, sym) in wf.CLOSE_SRC.items()}     # venues 0.1% away: fine
        ref["KXCOPPEREVENT"] = 6.2 * 1.02                                          # 2% away: refused
        del ref["KXUSDCADEVENT"]                                                   # no venue price: refused
        close, src, failed = wf.weekend_closes(t0, ref, fetch=self.fetch(vals), path=self.path)
        self.assertEqual(set(close), set(wf.CLOSE) - {"KXCOPPEREVENT", "KXUSDCADEVENT"} - set(wf.SESSION_ANCHOR))
        self.assertEqual(close["KXGOLDEVENT"], 3900.0)
        self.assertEqual(src["KXUSDJPYEVENT"], "yahoo:JPY=X")
        self.assertIn("off the 24/7 source", failed["KXCOPPEREVENT"])
        self.assertIn("no 24/7 price", failed["KXUSDCADEVENT"])
        # the next run fetches only the two still missing
        self.calls.clear()
        ref["KXCOPPEREVENT"] = 6.2
        ref["KXUSDCADEVENT"] = 1.42
        close, src, failed = wf.weekend_closes(t0, ref, fetch=self.fetch(vals), path=self.path)
        self.assertEqual(sorted(self.calls), ["CAD=X", "KXCOPPERW"])
        self.assertEqual((set(close), failed), (set(wf.CLOSE) - set(wf.SESSION_ANCHOR), {}))

    def test_metals_before_kalshi_settles_get_no_fair_yet(self):
        t0 = U(2026, 11, 20, 22)
        vals = {"JPY=X": 158.0}
        close, src, failed = wf.weekend_closes(t0, {"KXUSDJPYEVENT": 158.0, "KXGOLDEVENT": 3900.0},
                                               fetch=self.fetch(vals), path=self.path)
        self.assertEqual(set(close), {"KXUSDJPYEVENT"})
        self.assertIn("not settled yet", failed["KXGOLDEVENT"])

    def test_weekday_time_counts_from_now_with_the_gap_only_across_a_weekend(self):
        wed = U(2026, 11, 18, 15)
        self.assertAlmostEqual(wf.trading_days(U(2026, 11, 19, 15), wf.T0, weekday_from=wed), 1.4)
        # Wed 15:00Z -> Fri 22:00Z (2.29 d) + Sun 22:00Z -> Mon 15:00Z (0.71 d), x 7/5, + the gap
        self.assertAlmostEqual(wf.trading_days(U(2026, 11, 23, 15), wf.T0, weekday_from=wed), 3.0 * 1.4 + 0.5)
        # off the hour: steps to whole hours, so the Friday close cuts at 17:00 ET exactly
        self.assertAlmostEqual(wf.trading_days(U(2026, 11, 20, 23), wf.T0, weekday_from=U(2026, 11, 20, 21, 30)),
                               0.5 / 24 * 1.4)          # 21:30-22:00Z only, no gap


class WeekdayFairTests(unittest.TestCase):
    """Jack 2026-11-14: "after-economic events can quote anytime not just when markets are shut,
    but need a fair value": while FX and metals trade the fair prices from now, widens by its
    staleness, stands aside near a strike's measurement and rests nothing without a fair."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.saved = (wf.FETCH, wf.CLOSE_FETCH, wf.CLOSES_FILE, wf.ANCHOR_FETCH)
        wf.CLOSES_FILE = os.path.join(self.tmp.name, "closes.json")
        wf.ANCHOR_FETCH = {}                     # no S&P anchor: the FX series alone
        self.need_ref = []

        def venue(sym, starts=None, need_ref=True):
            self.need_ref.append(need_ref)
            s = next(k for k, (_src, v) in wf.PROXY.items() if v == sym)
            return (wf.CLOSE_1113[s] if need_ref else None), wf.CLOSE_1113[s] * 1.001
        wf.FETCH = {"hl": venue, "kraken": venue, "bitso": venue}
        wf.CLOSE_FETCH = {}
        self.out = os.path.join(self.tmp.name, "fair.json")

    def tearDown(self):
        wf.FETCH, wf.CLOSE_FETCH, wf.CLOSES_FILE, wf.ANCHOR_FETCH = self.saved
        self.tmp.cleanup()

    def markets(self, now):
        k = round(wf.CLOSE_1113["KXGOLDEVENT"] * 1.001, 2)
        z = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")     # noqa: E731
        rows = [{"ticker": "KXGOLDEVENT-SOON-T", "floor_strike": k, "strike_type": "greater",
                 "close_time": z(now + timedelta(hours=6))},
                {"ticker": "KXGOLDEVENT-MON-T", "floor_strike": k, "strike_type": "greater",
                 "close_time": z(U(2026, 11, 23, 15))},
                {"ticker": "KXGOLDEVENT-MON-FAR", "floor_strike": round(k * 1.10, 2), "strike_type": "greater",
                 "close_time": z(U(2026, 11, 23, 15))}]
        return lambda s: rows if s == "KXGOLDEVENT" else []

    def run_main(self, now):
        rc = wf.main(self.out, True, now=now, list_markets=self.markets(now))
        self.assertEqual(rc, 0)
        with open(self.out) as fh:
            return json.load(fh)

    def test_a_weekday_fair(self):
        now = U(2026, 11, 18, 15)                                   # Wed 10 AM ET
        doc = self.run_main(now)
        self.assertEqual((doc["mode"], doc["floor"], doc["valid_until"]), ("weekday", 0, "2026-11-18T15:20:00Z"))
        self.assertNotIn("KXGOLDEVENT-SOON-T", doc["fair"])         # 6 h to its measurement: nothing rests
        self.assertAlmostEqual(doc["fair"]["KXGOLDEVENT-MON-T"], 50.0, delta=0.05)
        # 2 sd of 18 min of trading over the sigma to Monday: ~4.9c at the money
        self.assertAlmostEqual(doc["margin_extra"]["KXGOLDEVENT-MON-T"], 4.87, delta=0.1)
        self.assertLess(doc["margin_extra"]["KXGOLDEVENT-MON-FAR"], 0.2)   # 10% out: ~0
        self.assertEqual(doc["close_at"], "2026-11-13T22:00Z")

    def test_the_venues_own_close_is_kept_so_a_weekday_reads_only_the_price_now(self):
        self.run_main(U(2026, 11, 18, 15))
        self.assertTrue(all(self.need_ref))                          # the first run read the close bars
        with open(wf.CLOSES_FILE) as fh:
            book = json.load(fh)
        self.assertEqual(set(book["2026-11-13T22:00Z"]["venue_ref"]), set(wf.CLOSE) - set(wf.SESSION_ANCHOR))
        self.assertEqual(book["2026-11-13T22:00Z"]["close"], wf.CLOSE_1113)
        self.need_ref.clear()
        self.run_main(U(2026, 11, 18, 15, 15))
        self.assertEqual(set(self.need_ref), {False})               # ...the next only the price now

    def test_the_weekend_is_unchanged(self):
        now = U(2026, 11, 14, 12)                                    # Sat
        doc = self.run_main(now)
        self.assertEqual((doc["mode"], doc["floor"], doc["margin_extra"]), ("weekend", 2, {}))
        self.assertEqual(doc["valid_until"], "2026-11-14T12:45:00Z")
        # the cutoff counts open-market hours (Jack 2026-12-09): measured Saturday 18:00Z, inside
        # the shut, SOON-T has none left -- cut; MON-T (16.5 open hours) is priced
        self.assertNotIn("KXGOLDEVENT-SOON-T", doc["fair"])
        self.assertIn("KXGOLDEVENT-MON-T", doc["fair"])
        self.assertEqual((doc["cutoff_h"], doc["cutoff_open_hours"]), (12.0, True))
        saved = wf.OPEN_HOURS_CUTOFF
        wf.OPEN_HOURS_CUTOFF = False                                 # IMM_FX_CUTOFF_OPEN_HOURS=0
        try:
            doc = self.run_main(now)
        finally:
            wf.OPEN_HOURS_CUTOFF = saved
        self.assertIn("KXGOLDEVENT-SOON-T", doc["fair"])             # no weekday cutoff on a weekend
        self.assertEqual((doc["cutoff_h"], doc["cutoff_open_hours"]), (None, False))

    def test_the_cutoff_counts_open_market_hours(self):
        """Jack 2026-12-09: "pre-event cutoff shouldnt count when markets are shut. crypto markets
        are always live so its different"."""
        from zoneinfo import ZoneInfo
        et = ZoneInfo("America/New_York")
        E = lambda *a: datetime(*a, tzinfo=et).astimezone(timezone.utc)     # noqa: E731
        sun = E(2026, 12, 13, 19, 50)                                # USDJPY 13DEC's measurement
        self.assertTrue(wf.cut_now(E(2026, 12, 11, 12), sun, True))      # Fri noon: 7.8 open h
        self.assertFalse(wf.cut_now(E(2026, 12, 11, 7), sun, True))      # Fri 07:00: 12.8
        self.assertTrue(wf.cut_now(E(2026, 12, 12, 12), sun, False))     # Saturday: 2.8
        self.assertFalse(wf.cut_now(E(2026, 12, 12, 12), E(2026, 12, 14, 10), False))   # Monday 10:00: 17
        saved = wf.OPEN_HOURS_CUTOFF
        wf.OPEN_HOURS_CUTOFF = False                                 # calendar hours, weekdays only
        try:
            self.assertFalse(wf.cut_now(E(2026, 12, 11, 12), sun, True))
            self.assertFalse(wf.cut_now(E(2026, 12, 12, 12), sun, False))
            self.assertTrue(wf.cut_now(E(2026, 12, 13, 17), sun, True))
        finally:
            wf.OPEN_HOURS_CUTOFF = saved

    def test_a_weekday_without_live_prices_writes_nothing(self):
        rc = wf.main(self.out, False, now=U(2026, 11, 18, 15), list_markets=self.markets(U(2026, 11, 18, 15)))
        self.assertEqual(rc, 1)
        self.assertFalse(os.path.exists(self.out))


class SessionAnchorTests(unittest.TestCase):
    """KXINXEVENT (Jack 2026-11-19: "Build a fair, then list"): the S&P 500 strikes' kept close is
    the latest regular-hours ^GSPC 5-min bar and the SP500 perp's bar at the same minute."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "closes.json")
        self.t0 = U(2026, 11, 13, 22)
        # Wed 11/18: bars to the 15:55 ET bar (20:55Z), Yahoo's trailing 16:00 point, then nothing
        self.bars = [(U(2026, 11, 18, 20, 50), 7330.0), (U(2026, 11, 18, 20, 55), 7322.28),
                     (U(2026, 11, 18, 21, 0), 7323.63)]
        self.perp = {U(2026, 11, 18, 20, 50): 7333.0, U(2026, 11, 18, 20, 55): 7326.35}
        self.hl_calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def fetch(self):
        def hl_bar(coin, start):
            self.hl_calls.append((coin, start))
            if start not in self.perp:
                raise ValueError("no bar")
            return self.perp[start]
        return {"yahoo_bars": lambda sym, now: list(self.bars), "hl_bar": hl_bar}

    def book(self):
        with open(self.path) as fh:
            return json.load(fh)["2026-11-13T22:00Z"]

    def test_the_latest_regular_hours_bar_and_the_perp_at_it(self):
        out, failed = wf.session_anchors(self.t0, U(2026, 11, 19, 3), fetch=self.fetch(), path=self.path)
        self.assertEqual(failed, {})
        self.assertEqual(out["KXINXEVENT"][:2], (7322.28, 7326.35))       # the 15:55 bar, not the 16:00 point
        self.assertEqual(self.hl_calls, [("xyz:SP500", U(2026, 11, 18, 20, 55))])
        wk = self.book()
        self.assertEqual((wk["close"]["KXINXEVENT"], wk["venue_ref"]["KXINXEVENT"]), (7322.28, 7326.35))
        self.assertIn("^GSPC 5m bar 2026-11-18T20:55Z", wk["source"]["KXINXEVENT"])

    def test_a_bar_in_progress_is_not_an_anchor(self):
        now = U(2026, 11, 18, 21, 0, 30)                  # 30 s after the 15:55 bar ended
        out, _f = wf.session_anchors(self.t0, now, fetch=self.fetch(), path=self.path)
        self.assertEqual(out["KXINXEVENT"][:2], (7330.0, 7333.0))

    def test_a_perp_far_off_the_index_is_refused(self):
        self.perp[U(2026, 11, 18, 20, 55)] = 7322.28 * 1.01
        out, failed = wf.session_anchors(self.t0, U(2026, 11, 19, 3), fetch=self.fetch(), path=self.path)
        self.assertEqual(out, {})
        self.assertIn("off the index", failed["KXINXEVENT"])

    def test_a_failed_read_keeps_the_weeks_anchor(self):
        wf.session_anchors(self.t0, U(2026, 11, 19, 3), fetch=self.fetch(), path=self.path)
        out, failed = wf.session_anchors(self.t0, U(2026, 11, 19, 4), fetch={}, path=self.path)
        self.assertEqual((out, failed), ({}, {}))
        self.assertEqual(self.book()["close"]["KXINXEVENT"], 7322.28)

    def test_the_fx_closes_and_the_anchor_share_the_week(self):
        wf.session_anchors(self.t0, U(2026, 11, 19, 3), fetch=self.fetch(), path=self.path)
        close, _src, failed = wf.weekend_closes(wf.T0, {}, fetch={}, path=self.path)
        self.assertEqual(close, dict(wf.CLOSE_1113, KXINXEVENT=7322.28))   # the hand closes still apply
        self.assertEqual(failed, {})

    def test_a_weekday_fair_for_an_at_least_strike(self):
        saved = (wf.FETCH, wf.CLOSE_FETCH, wf.CLOSES_FILE, wf.ANCHOR_FETCH)
        live_vols = wf.live_vols
        try:
            wf.live_vols = lambda now: live_vols(now, fetch=lambda ts: {"v": 20.0, "ts": ts, "src": "yahoo"})
            wf.CLOSES_FILE, wf.ANCHOR_FETCH, wf.CLOSE_FETCH = self.path, self.fetch(), {}
            mids = dict(wf.CLOSE_1113, KXINXEVENT=7326.35 * 1.002)
            wf.FETCH = {k: (lambda sym, starts=None, need_ref=True:
                            ((mids[next(s for s, (_x, v) in wf.PROXY.items() if v == sym)] if need_ref else None),
                             mids[next(s for s, (_x, v) in wf.PROXY.items() if v == sym)]))
                        for k in ("hl", "kraken", "bitso")}
            now = U(2026, 11, 19, 3)
            rows = [{"ticker": "KXINXEVENT-24NOV261015-T735000", "floor_strike": 7350, "strike_type":
                     "greater_or_equal", "close_time": "2026-11-24T15:15:00Z"}]
            out = os.path.join(self.tmp.name, "fair.json")
            self.assertEqual(wf.main(out, True, now=now, list_markets=lambda s: rows if s == "KXINXEVENT" else []), 0)
            with open(out) as fh:
                doc = json.load(fh)
            self.assertAlmostEqual(doc["spot"]["KXINXEVENT"], 7322.28 * 1.002, places=3)
            vd = 0.75 * 0.20 / math.sqrt(365)            # the live VIX's, as the bot (Jack 2026-12-18)
            sig = vd * math.sqrt(wf.trading_days(U(2026, 11, 24, 15, 15), wf.T0, weekday_from=now))
            self.assertAlmostEqual(doc["fair"]["KXINXEVENT-24NOV261015-T735000"],
                                   100 * wf.N(math.log(7322.28 * 1.002 / 7350) / sig), delta=0.01)
            self.assertAlmostEqual(doc["vol_d"]["KXINXEVENT"], vd)
            self.assertEqual(doc["vol_d"]["KXGOLDEVENT"], wf.VOL_D["KXGOLDEVENT"])

            def down(_ts):
                raise ValueError("yahoo: OSError; cboe: OSError")
            wf.live_vols = lambda now: live_vols(now, fetch=down)        # no VIX: no S&P fair this run
            wf.main(out, True, now=now, list_markets=lambda s: rows if s == "KXINXEVENT" else [])
            with open(out) as fh:
                doc = json.load(fh)
            self.assertEqual(doc["fair"], {})
            self.assertIn("no live VIX", doc["failed"]["KXINXEVENT"])
        finally:
            wf.live_vols = live_vols
            wf.FETCH, wf.CLOSE_FETCH, wf.CLOSES_FILE, wf.ANCHOR_FETCH = saved


class FxAnchorTests(unittest.TestCase):
    """Jack 2026-11-23 "Yes, build it": while FX trades every FX pair re-anchors to the median
    venue / Yahoo ratio of its last 6 complete 5-min bars (none in the 5 PM ET roll), so Kraken's
    USD/CAD book falling apart at the 11/20 close (its close refused, 3.04% off Yahoo) costs the
    weekend only."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "closes.json")
        self.t0 = U(2026, 11, 20, 22)                     # Fri 11/20 close; reopen Sun 11/22 22:00Z
        self.now = U(2026, 11, 23, 21, 20)                # Mon 4:20 PM ET: the 21:15 bar in progress
        b0 = U(2026, 11, 23, 20, 40)
        self.ybars = [(b0 + timedelta(minutes=5 * k), 1.4360 + k / 1e5) for k in range(8)]   # 20:40 .. 21:15
        self.c_last = 1.4360 + 6 / 1e5                     # the 21:10 bar
        self.vratio = {t: 0.9994 for t, _c in self.ybars}
        self.vratio[b0] = 0.5                             # 20:40: seven bars back, not used
        self.vratio[b0 + timedelta(minutes=15)] = 0.95    # 20:55: one stray bar, the median holds
        self.vratio[b0 + timedelta(minutes=35)] = 0.5     # 21:15: in progress, not used
        self.vcalls = []
        # the Friday the week starts from: AUD kept, USD/CAD refused (no close)
        with open(self.path, "w") as fh:
            json.dump({"2026-11-20T22:00Z": {"close": {"KXAUDUSDEVENT": 0.66230}, "source": {"KXAUDUSDEVENT":
                       "yahoo:AUDUSD=X"}, "venue_ref": {"KXAUDUSDEVENT": 0.66133, "KXUSDCADEVENT": 1.391655}}}, fh)

    def tearDown(self):
        self.tmp.cleanup()

    def fetch(self, syms=("CAD=X", "AUDUSD=X")):
        def ybars(sym, now):
            if sym not in syms:
                raise ValueError("no chart")
            k = 1.0 if sym == "CAD=X" else 0.4612
            return [(t, c * k) for t, c in self.ybars]

        def vbars(src, sym, starts):
            self.vcalls.append((src, sym, tuple(starts)))
            k = 1.0 if sym == "USDCAD" else 0.4612
            return {t: c * k * self.vratio[t] for t, c in self.ybars if t in starts}
        return {"yahoo_bars": ybars, "venue_bars": vbars}

    def book(self):
        with open(self.path) as fh:
            return json.load(fh)["2026-11-20T22:00Z"]

    def test_the_median_of_the_last_six_complete_bars_and_the_venue_at_them(self):
        out, failed = wf.fx_anchors(self.t0, self.now, fetch=self.fetch(), path=self.path)
        c, r, why = out["KXUSDCADEVENT"]
        self.assertAlmostEqual(c, self.c_last)                          # the 21:10 bar, not the 21:15 in progress
        self.assertAlmostEqual(r / c, 0.9994)                           # the 0.95 stray bar leaves it alone
        self.assertIn("kraken:USDCAD", why)
        self.assertIn(("kraken", "USDCAD", tuple(U(2026, 11, 23, 20, 45) + timedelta(minutes=5 * k)
                                                 for k in range(6))), self.vcalls)
        self.assertIn("KXEURUSDEVENT", failed)                          # no chart for it here: kept as it was
        wk = self.book()
        self.assertAlmostEqual(wk["close"]["KXUSDCADEVENT"], self.c_last)
        self.assertAlmostEqual(wk["venue_ref"]["KXUSDCADEVENT"], self.c_last * 0.9994)
        # AUD's Friday values are kept under "friday"; USD/CAD had none to keep
        self.assertEqual(wk["friday"]["close"], {"KXAUDUSDEVENT": 0.66230})
        self.assertEqual(wk["friday"]["venue_ref"], {"KXAUDUSDEVENT": 0.66133})

    def test_a_venue_far_off_yahoo_is_refused_and_the_weeks_last_anchor_stands(self):
        wf.fx_anchors(self.t0, self.now, fetch=self.fetch(), path=self.path)
        self.vratio = {t: 0.97 for t in self.vratio}                   # the venue's book collapses
        out, failed = wf.fx_anchors(self.t0, self.now + timedelta(minutes=15), fetch=self.fetch(), path=self.path)
        self.assertNotIn("KXUSDCADEVENT", out)
        self.assertIn("-3.00% off yahoo:CAD=X", failed["KXUSDCADEVENT"])
        self.assertAlmostEqual(self.book()["venue_ref"]["KXUSDCADEVENT"], self.c_last * 0.9994)
        self.assertEqual(self.book()["friday"]["close"], {"KXAUDUSDEVENT": 0.66230})   # not re-recorded

    def test_the_5pm_roll_is_left_out(self):
        b0 = U(2026, 11, 23, 21, 20)                      # 4:20-5:15 PM ET
        self.ybars = [(b0 + timedelta(minutes=5 * k), 1.4360 + k / 1e5) for k in range(12)]
        self.vratio = {t: (1.004 if wf._in_roll(t) else 0.9994) for t, _c in self.ybars}
        out, _f = wf.fx_anchors(self.t0, U(2026, 11, 23, 22, 20), fetch=self.fetch(), path=self.path)
        c, r, why = out["KXUSDCADEVENT"]
        self.assertIn("5m bar 2026-11-23T21:50Z", why)                  # 4:50 PM ET: the last bar before the roll
        self.assertAlmostEqual(r / c, 0.9994)

    def test_no_anchor_on_a_weekend_before_three_bars_or_with_the_switch_off(self):
        self.assertEqual(wf.fx_anchors(self.t0, U(2026, 11, 21, 12), fetch=self.fetch(), path=self.path), ({}, {}))
        # Sunday 5:27 PM ET: the 5:00-5:10 bars are the roll, two bars since
        self.ybars = [(U(2026, 11, 22, 22, m), 1.4361) for m in (0, 5, 10, 15, 20)]
        self.vratio = {t: 0.9994 for t, _c in self.ybars}
        out, failed = wf.fx_anchors(self.t0, U(2026, 11, 22, 22, 27), fetch=self.fetch(), path=self.path)
        self.assertEqual(out, {})
        self.assertIn("2 complete Yahoo 5-min bar(s)", failed["KXUSDCADEVENT"])
        saved = wf.FX_ANCHOR_ON
        try:
            wf.FX_ANCHOR_ON = False
            self.assertEqual(wf.fx_anchors(self.t0, self.now, fetch=self.fetch(), path=self.path), ({}, {}))
        finally:
            wf.FX_ANCHOR_ON = saved

    def test_the_weekday_fair_prices_usdcad_from_the_anchor(self):
        saved = (wf.FETCH, wf.CLOSE_FETCH, wf.CLOSES_FILE, wf.ANCHOR_FETCH)
        try:
            wf.CLOSES_FILE, wf.ANCHOR_FETCH = self.path, self.fetch(syms=("CAD=X",))
            wf.CLOSE_FETCH = {"yahoo": lambda sym, t0: (_ for _ in ()).throw(ValueError("refetch")),
                              "kalshi": lambda sym, t0: (_ for _ in ()).throw(ValueError("not settled"))}
            mid = self.c_last * 0.9994 * 1.001                         # Kraken now: 0.1% over the anchor
            wf.FETCH = {k: (lambda sym, starts=None, need_ref=True: (None if not need_ref else 1.0, mid))
                        for k in ("hl", "kraken", "bitso")}
            rows = [{"ticker": "KXUSDCADEVENT-25NOV261100-T14400", "floor_strike": 1.44, "strike_type": "greater",
                     "close_time": "2026-11-25T16:00:00Z"}]
            out = os.path.join(self.tmp.name, "fair.json")
            rc = wf.main(out, True, now=self.now, list_markets=lambda s: rows if s == "KXUSDCADEVENT" else [])
            self.assertEqual(rc, 0)
            with open(out) as fh:
                doc = json.load(fh)
            self.assertNotIn("KXUSDCADEVENT", doc["failed"])
            self.assertAlmostEqual(doc["spot"]["KXUSDCADEVENT"], self.c_last * 1.001, places=6)
            self.assertIn("KXUSDCADEVENT-25NOV261100-T14400", doc["fair"])
        finally:
            wf.FETCH, wf.CLOSE_FETCH, wf.CLOSES_FILE, wf.ANCHOR_FETCH = saved

    def test_a_new_weekend_close_keeps_the_weeks_other_keys(self):
        wf.fx_anchors(self.t0, self.now, fetch=self.fetch(), path=self.path)
        close, _src, _f = wf.weekend_closes(self.t0, {"KXEURUSDEVENT": 1.0967},
                                            fetch={"yahoo": lambda sym, t0: 1.0970, "kalshi": lambda sym, t0: 1.0},
                                            path=self.path)
        self.assertAlmostEqual(close["KXUSDCADEVENT"], self.c_last)     # the anchor, not refetched
        self.assertIn("friday", self.book())                             # the write kept it


class HolidayWeeklyTests(unittest.TestCase):
    """Jack 2026-12-10 "Yes, build it": Kalshi struck Thanksgiving Friday's weekly metals at
    19:45Z, not the 22:00Z close, so the 11/27 weekend kept no metals close and the metals had no
    fair to 12/04. The week's weekly struck within WEEKLY_EARLY_DAYS before the close now counts,
    with the 24/7 source's price at its own strike as the kept reference."""
    T0 = U(2026, 11, 27, 22)
    AT = U(2026, 11, 27, 19, 45)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "closes.json")
        self.bars_asked = []

    def tearDown(self):
        self.tmp.cleanup()

    def bars(self, level=4010.0):
        def f(src, sym, starts):
            self.bars_asked.append((src, sym, starts[-1]))
            return {t: level for t in starts}
        return f

    @staticmethod
    def get(events, values):
        def g(path, params):
            if path == "/events":
                return {"events": [{"event_ticker": t, "strike_date": d} for t, d in events]}
            return {"markets": [{"expiration_value": values.get(params["event_ticker"])}]}
        return g

    def test_the_weekly_is_the_latest_struck_in_the_four_days_to_the_close(self):
        g = self.get([("KXGOLDW-26NOV2714", "2026-11-27T19:45:00Z"), ("KXGOLDW-26NOV2017", "2026-11-20T22:00:00Z")],
                     {"KXGOLDW-26NOV2714": "4012.5", "KXGOLDW-26NOV2017": "3990"})
        self.assertEqual(wf.fetch_kalshi_weekly("KXGOLDW", self.T0, get=g), (4012.5, self.AT))
        # a normal week: the one struck at the close (the later Thanksgiving one is not its week)
        self.assertEqual(wf.fetch_kalshi_weekly("KXGOLDW", U(2026, 11, 20, 22), get=g), (3990.0, U(2026, 11, 20, 22)))
        # before this week's settles, last week's is not this week's close
        with self.assertRaises(ValueError):
            wf.fetch_kalshi_weekly("KXGOLDW", U(2026, 12, 4, 22), get=g)

    def test_an_early_close_is_checked_and_kept_against_the_venue_at_its_strike(self):
        fetch = {"kalshi": lambda sym, t0: (4012.5, self.AT) if sym == "KXGOLDW" else 1 / 0,
                 "yahoo": lambda sym, t0: 1 / 0}
        close, src, failed = wf.weekend_closes(self.T0, {"KXGOLDEVENT": 4100.0}, fetch=fetch, path=self.path,
                                               bars=self.bars())
        self.assertEqual(close, {"KXGOLDEVENT": 4012.5})
        self.assertIn("struck 2026-11-27T19:45Z", src["KXGOLDEVENT"])
        self.assertEqual(self.bars_asked, [("hl", "xyz:GOLD", self.AT - timedelta(minutes=5))])
        with open(self.path) as fh:
            wk = json.load(fh)["2026-11-27T22:00Z"]
        self.assertEqual(wk["venue_ref"]["KXGOLDEVENT"], 4010.0)    # the strike's, not the 4100 at the close
        self.assertEqual(wk["close"]["KXGOLDEVENT"], 4012.5)

    def test_an_early_close_far_off_the_venue_at_its_strike_is_refused(self):
        fetch = {"kalshi": lambda sym, t0: (4012.5, self.AT), "yahoo": lambda sym, t0: 1 / 0}
        close, _src, failed = wf.weekend_closes(self.T0, {"KXGOLDEVENT": 4012.5}, fetch=fetch, path=self.path,
                                                bars=self.bars(4012.5 * 1.01))
        self.assertNotIn("KXGOLDEVENT", close)
        self.assertIn("off the 24/7 source", failed["KXGOLDEVENT"])
        self.assertIn("its strike 11-27 19:45Z", failed["KXGOLDEVENT"])

    def test_no_bars_reader_is_a_failure_not_a_network_read(self):
        saved = wf.ANCHOR_FETCH
        try:
            wf.ANCHOR_FETCH = {}
            close, _src, failed = wf.weekend_closes(self.T0, {}, fetch={"kalshi": lambda sym, t0: (4012.5, self.AT),
                                                                        "yahoo": lambda sym, t0: 1 / 0}, path=self.path)
        finally:
            wf.ANCHOR_FETCH = saved
        self.assertEqual(close, {})
        self.assertIn("no 24/7 bars reader", failed["KXGOLDEVENT"])

    def test_the_weekend_prices_gold_from_the_strike_from_its_first_run(self):
        saved = (wf.FETCH, wf.CLOSE_FETCH, wf.CLOSES_FILE, wf.ANCHOR_FETCH)
        asked = []

        def venue(sym, starts=None, need_ref=True):
            asked.append((sym, need_ref))
            if sym == "xyz:GOLD":
                return (4100.0 if need_ref else None), 4120.0      # 4100 at the 22:00Z close
            return (1.0 if need_ref else None), 1.0
        try:
            wf.CLOSES_FILE = self.path
            wf.ANCHOR_FETCH = {"venue_bars": self.bars()}            # 4010 at the 19:45Z strike
            wf.CLOSE_FETCH = {"kalshi": lambda sym, t0: (4012.5, self.AT) if sym == "KXGOLDW" else 1 / 0,
                              "yahoo": lambda sym, t0: 1 / 0}
            wf.FETCH = {"hl": venue, "kraken": venue, "bitso": venue}
            rows = [{"ticker": "KXGOLDEVENT-01DEC261000-T4000", "floor_strike": 4000, "strike_type": "greater",
                     "close_time": "2026-12-01T15:00:00Z"}]
            out = os.path.join(self.tmp.name, "fair.json")
            for now in (U(2026, 11, 28, 12), U(2026, 11, 28, 12, 15)):
                asked.clear()
                self.assertEqual(wf.main(out, True, now=now,
                                         list_markets=lambda s: rows if s == "KXGOLDEVENT" else []), 0)
                with open(out) as fh:
                    doc = json.load(fh)
                self.assertEqual(doc["mode"], "weekend")
                self.assertAlmostEqual(doc["spot"]["KXGOLDEVENT"], 4012.5 * 4120.0 / 4010.0, places=6)
                self.assertAlmostEqual(doc["live"]["KXGOLDEVENT"]["ref"], 4010.0)
                self.assertIn("KXGOLDEVENT-01DEC261000-T4000", doc["fair"])
                self.assertNotIn("KXGOLDEVENT", doc["failed"])
            # the second run reads only gold's price now: its reference is the kept one at the strike
            self.assertEqual([n for s, n in asked if s == "xyz:GOLD"], [False])
        finally:
            wf.FETCH, wf.CLOSE_FETCH, wf.CLOSES_FILE, wf.ANCHOR_FETCH = saved


if __name__ == "__main__":
    unittest.main()
