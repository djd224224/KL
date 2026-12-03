"""index_touch_fair: the S&P 500 / Nasdaq-100 monthly high / low touch fair (2026-12-02).
No network: the watch runs on a fake Hyperliquid poster and a fake Kalshi reader. Does not
import incentive_mm (no sandbox needed)."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import math
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

import index_touch_fair as f

_REAL_GET_TEXT = f._get_text


def _no_network(url, timeout=10.0):
    raise OSError(f"network in a test: {url}")


def setUpModule():
    f._get_text = _no_network


def tearDownModule():
    f._get_text = _REAL_GET_TEXT


def _cboe_fixture(url):
    """Cboe's daily history file, closing VIX 19.26 / VXN 27.26 on Tue 12/01/2026."""
    close = {f.IMPLIED_URLS["SP500"]: "19.26", f.IMPLIED_URLS["NDX"]: "27.26"}[url]
    return "DATE,OPEN,HIGH,LOW,CLOSE" + chr(10) + f"12/01/2026,20,21,19,{close}" + chr(10)


UTC = timezone.utc


def utc(*a):
    return datetime(*a, tzinfo=UTC)


def _ncdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


class TestCalendar(unittest.TestCase):
    def test_sessions_skip_weekends_and_holidays_and_shorten_early_closes(self):
        # Wed 12/23/2026 22:00Z (17:00 ET) -> Mon 12/28 21:00Z (16:00 ET): Thu 12/24 closes at
        # 13:00 ET, Fri 12/25 is shut, the weekend has no session
        s = f.sessions(utc(2026, 12, 23, 22), utc(2026, 12, 28, 21))
        self.assertEqual([round(h, 2) for _g, h, _x in s], [3.5, 6.5])
        self.assertTrue(all(x for _g, _h, x in s))
        # the first gap is the part of the 12/23 16:00 -> 12/24 09:30 ET night still to come
        self.assertAlmostEqual(s[0][0], 16.5 / 17.5, places=3)
        self.assertEqual(s[1][0], 1.0)

    def test_a_running_session_has_no_gap_and_the_deadline_clips(self):
        # Wed 12/02/2026 15:00Z = 10:00 ET, deadline 18:00Z = 13:00 ET the same day
        s = f.sessions(utc(2026, 12, 2, 15), utc(2026, 12, 2, 18))
        self.assertEqual(len(s), 1)
        self.assertEqual(s[0][0], 0.0)
        self.assertFalse(s[0][2])
        self.assertAlmostEqual(s[0][1], 3.0, places=6)
        self.assertEqual(f.sessions(utc(2026, 12, 2, 18), utc(2026, 12, 2, 15)), [])

    def test_the_month_left_on_dec_2(self):
        # 03:30Z 12/02 to 12/31 16:00 ET: 21 sessions, one of them 12/24's half day
        s = f.sessions(utc(2026, 12, 2, 3, 30), utc(2026, 12, 31, 21))
        self.assertEqual(len(s), 21)
        self.assertEqual(sorted(h for _g, h, _x in s).count(3.5), 1)

    def test_release_windows(self):
        self.assertIn("08:25", f.release_window(utc(2026, 12, 2, 13, 30)))       # 08:30 ET Wed
        self.assertIn("09:25", f.release_window(utc(2026, 12, 2, 14, 30)))       # 09:30 ET
        self.assertIsNone(f.release_window(utc(2026, 12, 2, 16)))                # 11:00 ET
        self.assertIsNone(f.release_window(utc(2026, 12, 5, 13, 30)))            # Saturday
        self.assertIsNone(f.release_window(utc(2026, 12, 25, 13, 30)))           # Christmas
        self.assertIn("FOMC", f.release_window(utc(2026, 12, 9, 19, 10)))        # 14:10 ET 12/09
        self.assertIsNone(f.release_window(utc(2026, 12, 10, 19, 10)))
        # no 10:00 window since the 12/02 measurement
        self.assertIsNone(f.release_window(utc(2026, 12, 2, 15, 0)))             # 10:00 ET

    def test_time_of_day_blocks(self):
        b = f.tod_block
        self.assertEqual(b(utc(2026, 12, 2, 13, 30)), "data")      # 08:30 ET
        self.assertEqual(b(utc(2026, 12, 2, 14, 0)), "pre")        # 09:00 ET
        self.assertEqual(b(utc(2026, 12, 2, 14, 45)), "open")      # 09:45 ET
        self.assertEqual(b(utc(2026, 12, 2, 18, 0)), "mid")        # 13:00 ET
        self.assertEqual(b(utc(2026, 12, 2, 20, 45)), "close")     # 15:45 ET
        self.assertEqual(b(utc(2026, 12, 2, 23, 0)), "post")       # 18:00 ET
        self.assertEqual(b(utc(2026, 12, 3, 3, 0)), "overnight")   # 22:00 ET
        self.assertEqual(b(utc(2026, 12, 5, 16, 0)), "closed")     # Saturday
        self.assertEqual(b(utc(2026, 12, 25, 16, 0)), "closed")    # Christmas


class TestTouchProbs(unittest.TestCase):
    S = f.sessions(utc(2026, 12, 2, 3, 30), utc(2026, 12, 31, 21))

    def test_monotone_in_the_strike_and_one_through_it(self):
        ks = [7300, 7380, 7400, 7500, 7700, 7900]
        p = f.touch_probs(7375.0, ks, "max", 0.011, 0.4, self.S)
        self.assertEqual(p[0], 1.0)                    # already above the strike
        self.assertTrue(all(a > b for a, b in zip(p[1:], p[2:])), p)
        q = f.touch_probs(7375.0, [7450, 7300, 7000, 6800], "min", 0.011, 0.4, self.S)
        self.assertEqual(q[0], 1.0)
        self.assertTrue(all(a > b for a, b in zip(q[1:], q[2:])), q)

    def test_continuous_limit_matches_the_reflection_formula(self):
        # no overnight share: every session is monitored, nothing moves between them -- a
        # continuously watched driftless walk over the total variance
        sig, spot = 0.011, 7375.0
        n = len(self.S)
        tot = sig * math.sqrt(sum(h for _g, h, _x in self.S) / f.SESSION_H)
        for k in (7600.0, 7800.0):
            b = math.log(k / spot)
            refl = _ncdf(-b / tot - tot / 2) + math.exp(-b) * _ncdf(-b / tot + tot / 2)
            p = f.touch_probs(spot, [k], "max", sig, 0.0, self.S, n_paths=4000)[0]
            self.assertAlmostEqual(p, refl, delta=0.015, msg=(k, n))

    def test_gaps_seen_only_at_the_open_touch_less(self):
        p0 = f.touch_probs(7375.0, [7700.0], "max", 0.011, 0.0, self.S)[0]
        p4 = f.touch_probs(7375.0, [7700.0], "max", 0.011, 0.4, self.S)[0]
        self.assertLess(p4, p0)
        self.assertGreater(p4, p0 - 0.10)

    def test_min_mirrors_max(self):
        # the same log distance either way; driftless in PRICE means a log drift of -v/2, so
        # the low is a little likelier than the high (~1c here), never the other way
        up = f.touch_probs(100.0, [105.0], "max", 0.01, 0.3, self.S)[0]
        dn = f.touch_probs(100.0, [100.0 / 1.05], "min", 0.01, 0.3, self.S)[0]
        self.assertGreater(dn, up)
        self.assertLess(dn - up, 0.025)

    def test_drift_lifts_highs_and_lowers_lows(self):
        up0 = f.touch_probs(100.0, [104.0], "max", 0.01, 0.3, self.S)[0]
        dn0 = f.touch_probs(100.0, [96.0], "min", 0.01, 0.3, self.S)[0]
        up = f.touch_probs(100.0, [104.0], "max", 0.01, 0.3, self.S, drift_d=0.06 / 252)[0]
        dn = f.touch_probs(100.0, [96.0], "min", 0.01, 0.3, self.S, drift_d=0.06 / 252)[0]
        self.assertGreater(up, up0)
        self.assertLess(dn, dn0)
        self.assertLess(up - up0, 0.08)
        # 0 drift is the first version, bit for bit
        self.assertEqual(f.touch_probs(100.0, [104.0], "max", 0.01, 0.3, self.S, drift_d=0.0)[0], up0)

    def test_the_band_follows_the_time_of_day(self):
        # with a measured 15-minute sd the move is SHOCK_SD sds of a SHOCK_MIN-minute move;
        # without one, the daily sigma spread flat over the session
        self.assertAlmostEqual(f.shock_frac(0.01, 0.001), f.SHOCK_SD * 0.001 * math.sqrt(f.SHOCK_MIN / 15.0))
        self.assertAlmostEqual(f.shock_frac(0.01), f.SHOCK_SD * 0.01 * math.sqrt(f.SHOCK_MIN / 390.0))
        from zoneinfo import ZoneInfo
        et = ZoneInfo("America/New_York")
        rows = []
        for day in range(1, 31):
            dd = date(2026, 11, day)
            if not f.trading_day(dd):
                continue
            for hh, mm, rng in ((9, 30, 0.004), (13, 0, 0.002), (22, 0, 0.001)):
                t = datetime(2026, 11, day, hh, mm, tzinfo=et).astimezone(UTC)
                rows.append({"t": int(t.timestamp() * 1000), "o": "100", "h": str(100 + 100 * rng),
                             "l": "100", "c": "100"})
        prof = f.tod_profile(rows)
        k = math.sqrt(8.0 / math.pi)
        self.assertAlmostEqual(prof["open"]["sd15"], 0.004 / k)
        self.assertAlmostEqual(prof["mid"]["sd15"], 0.002 / k)
        self.assertAlmostEqual(prof["overnight"]["sd15"], 0.001 / k)
        self.assertNotIn("closed", prof)               # fewer than PROFILE_MIN_CANDLES

    def test_cboe_close(self):
        nl = chr(10)
        d, v = f.parse_cboe_close("DATE,OPEN,HIGH,LOW,CLOSE" + nl + "11/30/2026,20,21,19,20.5" + nl
                                  + "12/01/2026,21.37,21.41,19.10,19.26" + nl)
        self.assertEqual((d, v), (date(2026, 12, 1), 19.26))
        with self.assertRaises(ValueError):
            f.parse_cboe_close("<html>denied</html>")
        with self.assertRaises(ValueError):
            f.parse_cboe_close("DATE,CLOSE" + nl + "12/01/2026,0.5" + nl)

    def test_limits(self):
        self.assertEqual(f.limits(0.40, 0.38, 0.42), (37, 43))
        # a tail: the ask at least twice the fair
        self.assertEqual(f.limits(0.05, 0.045, 0.055), (3, 10))
        # nothing to bid under 1c of edge
        self.assertEqual(f.limits(0.005, 0.004, 0.006)[0], 0)
        self.assertEqual(f.limits(0.995, 0.99, 0.999)[1], 100)


def _hourly(closes, start=date(2026, 5, 4), on_frac=0.4):
    """1h candles on weekdays: a 09:00 ET candle (its open moves the night's part of the
    day's return) and a 15:00 ET candle (its close is the day's close)."""
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    rows, d, prev = [], start, closes[0]
    for c in closes[1:]:
        while not f.trading_day(d):
            d += timedelta(days=1)
        r = math.log(c / prev)
        o = prev * math.exp(r * on_frac)
        for hh, oo, cc in ((9, o, o), (15, c, c)):
            t = datetime(d.year, d.month, d.day, hh, 0, tzinfo=et).astimezone(UTC)
            rows.append({"t": int(t.timestamp() * 1000), "o": str(oo), "c": str(cc), "h": str(cc), "l": str(cc)})
        prev = c
        d += timedelta(days=1)
    return rows


class TestVol(unittest.TestCase):
    def test_sigma_and_overnight_share_from_hourly(self):
        import random
        rnd = random.Random(7)
        px, closes = 7000.0, [7000.0]
        for _ in range(150):
            px *= math.exp(rnd.gauss(0, 0.01))
            closes.append(px)
        v = f.vol_from_hourly(_hourly(closes))
        self.assertAlmostEqual(v["long_run"], 0.01, delta=0.0015)
        self.assertLess(abs(v["sigma"] - 0.01), 0.002)
        # 0.4 of each log return lands before the 09:00 open: share = .16 / (.16 + .36)
        self.assertAlmostEqual(v["on_share_measured"], 0.16 / 0.52, delta=0.01)
        with self.assertRaises(ValueError):
            f.vol_from_hourly(_hourly(closes[:20]))


class FakeHL:
    """metaAndAssetCtxs / candleSnapshot on fixed numbers."""

    def __init__(self, sp=7400.0, ndx=27000.0, hourly=None, ext=None):
        self.sp, self.ndx = sp, ndx
        self.hourly = hourly or []
        self.ext = ext or []

    def __call__(self, body, timeout=10.0):
        if body["type"] == "metaAndAssetCtxs":
            return [{"universe": [{"name": "xyz:SP500"}, {"name": "xyz:XYZ100"}, {"name": "xyz:GOLD"}]},
                    [{"midPx": str(self.sp)}, {"midPx": str(self.ndx)}, {"midPx": "4000"}]]
        iv = body["req"]["interval"]
        return self.hourly if iv == "1h" else self.ext


def _mk(t, k, close="2026-12-31T21:00:00Z", opened="2026-12-01T18:26:00Z"):
    s = t.split("-")[0]
    d = f.SERIES[s][1]
    m = {"ticker": t, "event_ticker": t.rsplit("-", 1)[0], "close_time": close, "open_time": opened,
         "strike_type": "greater" if d == "max" else "less"}
    m["floor_strike" if d == "max" else "cap_strike"] = k
    return m


class TestWatch(unittest.TestCase):
    NOW = utc(2026, 12, 2, 16, 0)            # Wed 11:00 ET, no window

    def _watch(self, hl, markets):
        import random
        rnd = random.Random(3)
        px, closes = 7300.0, [7300.0]
        for _ in range(150):
            px *= math.exp(rnd.gauss(0, 0.011))
            closes.append(px)
        hl.hourly = hl.hourly or _hourly(closes)
        return f.IndexTouchWatch(lambda path, params: {"markets": [m for m in markets
                                 if m["ticker"].startswith(params["series_ticker"] + "-")]},
                                 post=hl, get_text=_cboe_fixture)

    def test_prices_and_the_stand_aside_reasons(self):
        ext_t = int((self.NOW - timedelta(hours=3)).timestamp() * 1000)      # 08:00 ET: no session
        ses = int(utc(2026, 12, 1, 19, 0).timestamp() * 1000)               # 14:00 ET 12/01
        old = int(utc(2026, 11, 27, 15, 0).timestamp() * 1000)              # 10:00 ET 11/27
        hl = FakeHL(sp=7400.0, ndx=27000.0,
                    ext=[{"t": ses, "h": "7441", "l": "7390"}, {"t": old, "h": "7570", "l": "7300"},
                         {"t": ext_t, "h": "7400", "l": "7400"}])
        ms = [_mk("KXINXMAXMON-26DEC31-770000", 7700), _mk("KXINXMAXMON-26DEC31-741000", 7410),
              _mk("KXINXMAXMON-26DEC31-745000", 7450), _mk("KXINXMAXMON-26DEC31-760000", 7600),
              _mk("KXINXMAXMON-26DEC31-742000", 7420, close="2026-12-03T15:00:00Z"),
              _mk("KXINXMINMON-26DEC31-700000", 7000), _mk("KXNASDAQ100MINMON-26DEC31-2500000", 25000)]
        w = self._watch(hl, ms)
        snap = w.refresh(self.NOW.timestamp())
        mk = snap["markets"]
        far = mk["KXINXMAXMON-26DEC31-770000"]
        self.assertIsNone(far["why"])
        self.assertTrue(0.05 < far["p"] < 0.6, far)
        self.assertLessEqual(far["p_lo"], far["p"])
        self.assertGreaterEqual(far["p_hi"], far["p"])
        self.assertEqual((far["bid_max"], far["ask_min"]), f.limits(far["p"], far["p_lo"], far["p_hi"]))
        self.assertIn("within 0.3%", mk["KXINXMAXMON-26DEC31-741000"]["why"])
        # the 12/01 14:00 ET session high 7,441 (after the 18:26Z listing) is within 0.25% of
        # 7,450: possibly touched
        self.assertIn("possibly touched", mk["KXINXMAXMON-26DEC31-745000"]["why"])
        # the 11/27 high 7,570 is older than the 30 h lookback: 7,600 quotes
        self.assertIsNone(mk["KXINXMAXMON-26DEC31-760000"]["why"])
        self.assertIn("closes early", mk["KXINXMAXMON-26DEC31-742000"]["why"])
        lo = mk["KXINXMINMON-26DEC31-700000"]
        self.assertEqual(lo["dir"], "min")
        self.assertIsNone(lo["why"])
        self.assertIn("KXNASDAQ100MINMON-26DEC31-2500000", mk)
        self.assertEqual(snap["index"]["SP500"]["spot"], 7400.0)
        self.assertEqual(snap["errors"], [])
        # a status file in the standard fair shape
        d = tempfile.mkdtemp()
        f.write_status(os.path.join(d, "index_touch_fair.json"), snap)
        self.assertTrue(os.path.exists(os.path.join(d, "index_touch_fair.json")))

    def test_jump_hold_and_failed_reads(self):
        hl = FakeHL(sp=7400.0)
        w = self._watch(hl, [_mk("KXINXMAXMON-26DEC31-770000", 7700)])
        t0 = self.NOW.timestamp()
        w.refresh(t0)
        sig = w.vol["SP500"]["sigma"]
        hl.sp = 7400.0 * (1 + 0.5 * sig)       # > 0.35 daily sigma inside 5 min
        snap = w.refresh(t0 + 60)
        self.assertGreater(snap["index"]["SP500"]["hold_until"], t0 + 60)
        # a failed perp read keeps the last price and its timestamp (the gate's TTL fails it)

        def boom(body, timeout=10.0):
            if body["type"] == "metaAndAssetCtxs":
                raise OSError("down")
            return hl(body, timeout)
        w.post = boom
        snap = w.refresh(t0 + 120)
        self.assertEqual(snap["markets"]["KXINXMAXMON-26DEC31-770000"]["spot_ts"], t0 + 60)
        self.assertTrue(any("perps" in e for e in snap["errors"]))

    def test_the_sigma_source(self):
        from unittest import mock
        nl = chr(10)
        csv_ = {"SP500": "DATE,OPEN,HIGH,LOW,CLOSE" + nl + "12/01/2026,20,21,19,19.26" + nl,
                "NDX": "DATE,OPEN,HIGH,LOW,CLOSE" + nl + "12/01/2026,28,29,27,27.26" + nl}
        urls = {u: k for k, u in f.IMPLIED_URLS.items()}
        mk = [_mk("KXINXMAXMON-26DEC31-770000", 7700)]
        t0 = self.NOW.timestamp()
        # the default since 12/02 (Jack: "Yes, switch to VIX/VXN"): VIX x IMPLIED_K off Cboe's file
        self.assertEqual(f.VOL_SRC, "implied")
        reads = []
        w = self._watch(FakeHL(sp=7400.0), mk)
        w.get_text = lambda u: reads.append(u) or csv_[urls[u]]
        snap = w.refresh(t0)
        ix = snap["index"]["SP500"]
        self.assertAlmostEqual(ix["sigma_used"], round(f.IMPLIED_K * 19.26 / 100 / math.sqrt(252), 6))
        self.assertIn("VIX 19.26", ix["vol_src"])
        self.assertEqual(sorted(reads), sorted(f.IMPLIED_URLS.values()))     # one read an index
        self.assertFalse(any("implied" in e for e in snap["errors"]))
        # read again only after IMPLIED_REFRESH_SECS
        w.refresh(t0 + 20)
        self.assertEqual(len(reads), 2)
        # a read older than IMPLIED_MAX_AGE_D days falls back to realized x VOL_K
        later = (self.NOW + timedelta(days=f.IMPLIED_MAX_AGE_D + 2)).timestamp()
        w.implied_at = later            # no re-read
        ix = w.refresh(later)["index"]["SP500"]
        self.assertIn("realized", ix["vol_src"])
        self.assertAlmostEqual(ix["sigma_used"], round(f.VOL_K * w.vol["SP500"]["sigma"], 6))
        # a failed read: realized, the error in the snapshot, retried every IMPLIED_RETRY_SECS
        # (not every 20 s refresh -- a Cboe outage must not stall the refresher)
        calls = []

        def down(u):
            calls.append(u)
            raise OSError("cboe down")
        w3 = self._watch(FakeHL(sp=7400.0), mk)
        w3.get_text = down
        snap = w3.refresh(t0)
        ix = snap["index"]["SP500"]
        self.assertIn("realized", ix["vol_src"])
        self.assertAlmostEqual(ix["sigma_used"], round(f.VOL_K * w3.vol["SP500"]["sigma"], 6))
        self.assertTrue(any("implied: OSError" in e for e in snap["errors"]))
        self.assertEqual(len(calls), 2)
        w3.refresh(t0 + 20)
        w3.refresh(t0 + f.IMPLIED_RETRY_SECS - 1)
        self.assertEqual(len(calls), 2)
        w3.get_text = lambda u: calls.append(u) or csv_[urls[u]]
        snap = w3.refresh(t0 + f.IMPLIED_RETRY_SECS + 1)
        self.assertEqual(len(calls), 4)
        self.assertIn("VIX 19.26", snap["index"]["SP500"]["vol_src"])
        self.assertFalse(any("implied" in e for e in snap["errors"]))
        # IMM_INDEX_TOUCH_VOL_SRC=realized: realized x VOL_K and no Cboe read at all
        with mock.patch.object(f, "VOL_SRC", "realized"):
            reads2 = []
            w2 = self._watch(FakeHL(sp=7400.0), mk)
            w2.get_text = lambda u: reads2.append(u) or csv_[urls[u]]
            ix = w2.refresh(t0)["index"]["SP500"]
            self.assertAlmostEqual(ix["sigma_used"], round(f.VOL_K * w2.vol["SP500"]["sigma"], 6))
            self.assertIn("realized", ix["vol_src"])
            self.assertEqual(reads2, [])

    def test_no_sigma_no_fair(self):
        hl = FakeHL()
        hl.hourly = _hourly([7000.0 + i for i in range(10)])
        w = f.IndexTouchWatch(lambda p, q: {"markets": [_mk("KXINXMAXMON-26DEC31-770000", 7700)]
                                            if q["series_ticker"] == "KXINXMAXMON" else []}, post=hl)
        snap = w.refresh(self.NOW.timestamp())
        self.assertIn("err", snap["markets"]["KXINXMAXMON-26DEC31-770000"])


if __name__ == "__main__":
    unittest.main()
