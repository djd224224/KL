"""fx_event_fair.py: the live FX + metals "after economic events" fair (Jack 2026-11-14: "after-
economic events can quote anytime not just when markets are shut, but need a fair value" ->
"Yes, build it"). No network: the Kalshi reads and the 24/7 sources are stand-ins, the kept
closes a temp file."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import importlib.util
import json
import math
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import fx_event_fair as fx

HERE = os.path.dirname(os.path.abspath(__file__))


def U(*a):
    return datetime(*a, tzinfo=timezone.utc)


CLOSE = {"KXUSDJPYEVENT": 159.686, "KXEURUSDEVENT": 1.1028, "KXAUDUSDEVENT": 0.6774,
         "KXUSDMXNEVENT": 18.523, "KXUSDCADEVENT": 1.4267, "KXGBPUSDEVENT": 1.3209,
         "KXGOLDEVENT": 3884.10, "KXSILVEREVENT": 48.75, "KXCOPPEREVENT": 6.15}


class Constants(unittest.TestCase):
    def test_the_model_is_wave_fairs(self):
        spec = importlib.util.spec_from_file_location("wf_c", os.path.join(HERE, "wave_fair.py"))
        wf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(wf)
        self.assertEqual(wf.VOL_D, fx.VOL_D)
        self.assertEqual(wf.VOL_D_1113, fx.VOL_D_1113)
        self.assertEqual(wf.RELEASE_SD, fx.RELEASE_SD)
        for s_, td in (("KXEURUSDEVENT", 5.66), ("KXUSDMXNEVENT", 1.4), ("KXGOLDEVENT", 0.7)):
            self.assertAlmostEqual(wf.sigma(s_, td), fx.sigma(s_, td), places=12)
        self.assertEqual(wf.PROXY, fx.PROXY)
        self.assertEqual(set(wf.MARGIN), set(fx.MARGIN))
        self.assertEqual(set(wf.CLOSE), set(fx.SERIES))
        self.assertEqual(wf.WEEKEND_GAP_DAYS, fx.WEEKEND_GAP_DAYS)
        self.assertEqual(wf.OPEN_HOURS_CUTOFF, fx.OPEN_HOURS_CUTOFF)
        for k, v in (("WEEKDAY_CUTOFF_H", fx.CUTOFF_H), ("WEEKEND_FLOOR", fx.WEEKEND_FLOOR),
                     ("WEEKDAY_FLOOR", fx.WEEKDAY_FLOOR)):
            if hasattr(wf, k):                   # wave_fair's weekday mode (11/14)
                self.assertEqual(getattr(wf, k), v, k)
        if hasattr(wf, "WEEKDAY_CUTOFF_H"):      # that version carries copper's 2c too (11/14 evening)
            self.assertEqual(wf.MARGIN, fx.MARGIN)


class OpenHours(unittest.TestCase):
    """Jack 2026-12-09: "pre-event cutoff shouldnt count when markets are shut. crypto markets are
    always live so its different" -- the 12 h cutoff counts FX's open hours, in both modes."""

    def test_the_table(self):
        spec = importlib.util.spec_from_file_location("wf_oh", os.path.join(HERE, "wave_fair.py"))
        wf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(wf)
        E = lambda *a: datetime(*a, tzinfo=fx.ET).astimezone(timezone.utc)    # noqa: E731
        for a, b, h in (
                (E(2026, 12, 11, 12), E(2026, 12, 13, 19, 50), 5 + 2 + 50 / 60),   # Fri noon -> USDJPY 13DEC
                (E(2026, 12, 11, 7, 50), E(2026, 12, 13, 19, 50), 12.0),           # ...its cut, from Friday 07:50
                (E(2026, 12, 12, 12), E(2026, 12, 13, 19, 50), 2 + 50 / 60),       # Saturday: the reopen on
                (E(2026, 12, 11, 9, 30), E(2026, 12, 14, 9, 30), 24.0),            # Fri -> Mon: one day
                (E(2026, 12, 9, 10), E(2026, 12, 9, 15), 5.0),                     # a weekday: calendar
                (E(2026, 10, 30, 12), E(2026, 11, 2, 12), 24.0),                   # the 11/01 fall-back's 49 h shut
                (E(2026, 12, 12, 1), E(2026, 12, 12, 20), 0.0),                    # inside the shut
                (E(2026, 12, 9, 15), E(2026, 12, 9, 10), 0.0),                     # b before a
                (E(2026, 12, 7, 9), E(2026, 12, 21, 9), 14 * 24 - 2 * 48)):        # two weekends
            self.assertAlmostEqual(fx.open_hours(a, b), h, places=9, msg=(a, b))
            self.assertAlmostEqual(wf.open_hours(a, b), h, places=9, msg=(a, b))

    def test_hours_to_measurement_and_the_switch(self):
        E = lambda *a: datetime(*a, tzinfo=fx.ET).astimezone(timezone.utc)    # noqa: E731
        a, b = E(2026, 12, 11, 12), E(2026, 12, 13, 19, 50)
        self.assertAlmostEqual(fx.hours_to_measurement(a, b), 5 + 2 + 50 / 60)
        with mock.patch.object(fx, "OPEN_HOURS_CUTOFF", False):        # IMM_FX_CUTOFF_OPEN_HOURS=0
            self.assertAlmostEqual(fx.hours_to_measurement(a, b), 55 + 50 / 60)


class MeasuredVol(unittest.TestCase):
    """Jack 2026-11-28: "fix vol on FX" -- the five pairs' diffusion cut to what they realized
    (the largest of the 1 / 3 / 5-day ratios), the release's jump added once, USD/MXN, metals
    and the S&P unchanged; the jump hold keeps the 11/13 vol; IMM_FX_VOL=1113 restores it all."""

    def test_the_table(self):
        self.assertEqual({s: fx.VOL_D[s] for s in fx.RELEASE_SD},
                         {"KXUSDJPYEVENT": .0042, "KXEURUSDEVENT": .0027, "KXAUDUSDEVENT": .0041,
                          "KXUSDCADEVENT": .0028, "KXGBPUSDEVENT": .0030})
        for s in ("KXUSDMXNEVENT", "KXGOLDEVENT", "KXSILVEREVENT", "KXCOPPEREVENT", "KXINXEVENT"):
            self.assertEqual(fx.VOL_D[s], fx.VOL_D_1113[s], s)
            self.assertNotIn(s, fx.RELEASE_SD)
        self.assertEqual(set(fx.VOL_D), set(fx.VOL_D_1113))
        for s, v in fx.RELEASE_SD.items():                    # 0.348 x the 11/13 vol
            self.assertAlmostEqual(v / fx.VOL_D_1113[s], 0.348, delta=0.01)

    def test_sigma_adds_the_release_once(self):
        self.assertAlmostEqual(fx.sigma("KXEURUSDEVENT", 4.0), math.sqrt(.0027 ** 2 * 4 + .0015 ** 2))
        self.assertAlmostEqual(fx.sigma("KXEURUSDEVENT", 0.0), .0015)
        self.assertAlmostEqual(fx.sigma("KXUSDMXNEVENT", 4.0), .0076 * 2)        # no release term
        self.assertAlmostEqual(fx.sigma("KXGOLDEVENT", 1.0), .0113)

    def test_the_t11075_bid(self):
        # KXEURUSDEVENT-03DEC260930-T11075 at 13:45Z 11/28: spot 1.0936-ish, 5.66 days -> 11.0c on
        # the 11/13 vol (our 6,508 bid sat at 11c), ~2.6c now against a 2x3 book
        S, K, td = 1.09355, 1.1075, 5.66
        old = fx._N(math.log(S / K) / (fx.VOL_D_1113["KXEURUSDEVENT"] * math.sqrt(td)))
        p, m, b, a = fx.strike_fair("KXEURUSDEVENT", S, K, td, False)
        self.assertAlmostEqual(100 * old, 11.0, delta=0.6)
        self.assertAlmostEqual(100 * p, 2.6, delta=0.4)
        self.assertEqual(b, fx.WEEKEND_FLOOR)                  # no bid over the 2c floor
        self.assertEqual(a, 3)

    def test_the_jump_hold_keeps_the_11_13_vol(self):
        s = "KXEURUSDEVENT"
        w = fx.FxEventWatch(None)
        w._jump(s, 0.0, 1.0)
        w._jump(s, 10.0, 1.0 + 0.30 * fx.VOL_D_1113[s])        # over 0.35 x the new vol, under the old
        self.assertNotIn(s, w.hold_until)
        w._jump(s, 20.0, 1.0 + 0.36 * fx.VOL_D_1113[s])
        self.assertIn(s, w.hold_until)

    def test_the_kill_switch(self):
        with mock.patch.dict(os.environ, {"IMM_FX_VOL": "1113"}):
            spec = importlib.util.spec_from_file_location("fx_1113", os.path.join(HERE, "fx_event_fair.py"))
            old = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(old)
        self.assertEqual(old.VOL_D, fx.VOL_D_1113)
        self.assertEqual(old.RELEASE_SD, {})
        self.assertAlmostEqual(old.sigma("KXEURUSDEVENT", 4.0), .0044 * 2)


class Calendar(unittest.TestCase):
    def test_the_shut_window_is_et_and_dst_aware(self):
        self.assertEqual(fx.fx_shut_window(U(2026, 11, 14, 12)), (U(2026, 11, 13, 22), U(2026, 11, 15, 22), True))
        self.assertEqual(fx.fx_shut_window(U(2026, 11, 15, 22))[2], False)
        self.assertEqual(fx.fx_shut_window(U(2026, 11, 20, 21, 59))[2], False)
        self.assertEqual(fx.fx_shut_window(U(2026, 7, 11, 12)), (U(2026, 7, 10, 21), U(2026, 7, 12, 21), True))
        self.assertEqual(fx.fx_shut_window(U(2027, 3, 13, 12)), (U(2027, 3, 12, 22), U(2027, 3, 14, 21), True))

    def test_trading_days(self):
        t0 = U(2026, 11, 13, 22)
        # the weekend: from the close, the gap always
        self.assertAlmostEqual(fx.trading_days(U(2026, 11, 16, 22), t0), 1.4 + 0.5)
        # a weekday: from now, the gap only across a weekend
        wed = U(2026, 11, 18, 15)
        self.assertAlmostEqual(fx.trading_days(U(2026, 11, 19, 15), t0, weekday_from=wed), 1.4)
        self.assertAlmostEqual(fx.trading_days(U(2026, 11, 23, 15), t0, weekday_from=wed), 3.0 * 1.4 + 0.5)

    def test_the_edge(self):
        # Jack 2026-11-18: "also 1c of edge is enough", then "0c edge is ok" -- the margin is
        # EDGE_C alone (0c by default), weekday or weekend, near the money or in the tails
        self.assertEqual(fx.EDGE_C, 0.0)
        p, m, b, a = fx.strike_fair("KXGOLDEVENT", 100.0, 100.0, 2.0, True)
        self.assertEqual((m, b, a), (0.0, 50, 50))                  # at the fair, both sides
        # KXUSDMXNEVENT-16DEC261015-T176000 on 11/18: a ~95.4c fair -- bids to 95c, asks from 96c
        p, m, b, a = fx.strike_fair("KXUSDMXNEVENT", 18.85, 17.60, 28.0, True)
        self.assertAlmostEqual(100 * p, 95.5, delta=1.5)
        self.assertEqual((b, a), (int(math.floor(100 * p)), int(math.ceil(100 * p))))
        with mock.patch.object(fx, "EDGE_C", 1.0):                   # "1c of edge" (the 23:27Z deploy)
            self.assertEqual(fx.strike_fair("KXGOLDEVENT", 100.0, 100.0, 2.0, True)[1:], (1.0, 49, 51))
        # a deep tail (fair ~0): no bid, an ask from the bottom
        b, a = fx.strike_fair("KXGOLDEVENT", 100.0, 140.0, 2.0, True)[2:]
        self.assertEqual(b, 0)
        self.assertLessEqual(a, 1)

    @mock.patch.object(fx, "EDGE_C", None)         # IMM_FX_EVENT_EDGE_C=off: the margin as built 11/14
    def test_the_margin(self):
        # at the money: the 2c base (every series, copper too since 11/14), + on a weekday the requote term
        p, m, b, a = fx.strike_fair("KXGOLDEVENT", 100.0, 100.0, 2.0, False)
        self.assertAlmostEqual(p, 0.5)
        self.assertAlmostEqual(m, 2.0)
        self.assertEqual((b, a), (48, 52))
        p, m, b, a = fx.strike_fair("KXGOLDEVENT", 100.0, 100.0, 2.0, True)
        rq = 100 * fx._phi(0) * fx.REQUOTE_SD * math.sqrt(fx.REQUOTE_MIN / 1440 * 7 / 5) / math.sqrt(2.0)
        self.assertAlmostEqual(m, 2.0 + rq)
        self.assertAlmostEqual(fx.strike_fair("KXCOPPEREVENT", 100.0, 100.0, 2.0, False)[1], 2.0)
        self.assertEqual(set(fx.MARGIN.values()), {2.0})      # Jack 11/14: "make copper and all metals/fx at the 2c margin"
        # a deep tail: floors 2c on the weekend, 0 on a weekday
        self.assertEqual(fx.strike_fair("KXGOLDEVENT", 100.0, 140.0, 2.0, False)[2:], (2, 2))
        self.assertEqual(fx.strike_fair("KXGOLDEVENT", 100.0, 140.0, 2.0, True)[2:], (0, 2))
        self.assertEqual(fx.strike_fair("KXGOLDEVENT", 140.0, 100.0, 2.0, False)[2:], (98, 98))
        self.assertEqual(fx.strike_fair("KXGOLDEVENT", 140.0, 100.0, 2.0, True)[2:], (98, 100))


def market(t, k, close):
    return {"ticker": t, "event_ticker": t.rsplit("-", 1)[0], "strike_type": "greater", "floor_strike": k,
            "close_time": close.strftime("%Y-%m-%dT%H:%M:%SZ")}


class Watch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.closes = os.path.join(self.tmp.name, "closes.json")
        self.write_closes()
        self.mids = {s: CLOSE[s] * 1.001 for s in CLOSE}        # each source 0.1% over its close
        self.fail = {}
        self.mk = [market("KXGOLDEVENT-23NOV261500-T388000", 3888.0, U(2026, 11, 23, 15)),
                   market("KXGOLDEVENT-18NOV262000-T388000", 3888.0, U(2026, 11, 18, 20)),
                   market("KXUSDJPYEVENT-23NOV261500-T15990", 159.9, U(2026, 11, 23, 15)),
                   dict(market("KXGOLDEVENT-23NOV261500-B388000", 3888.0, U(2026, 11, 23, 15)),
                        strike_type="between")]

    def tearDown(self):
        self.tmp.cleanup()

    def write_closes(self, close=None, refs=None, key="2026-11-13T22:00Z"):
        with open(self.closes, "w") as fh:
            json.dump({key: {"close": close if close is not None else CLOSE,
                             "venue_ref": refs if refs is not None else CLOSE}}, fh)

    def watch(self):
        def get_json(path, params):
            s = params["series_ticker"]
            return {"markets": [m for m in self.mk if m["ticker"].startswith(s + "-")]}
        return fx.FxEventWatch(get_json, closes_path=self.closes,
                               fetch=lambda: (dict(self.mids), dict(self.fail)),
                               vix=lambda ts: {"v": 20.0, "ts": ts - 900, "src": "yahoo"})

    def test_a_weekend_read(self):
        snap = self.watch().refresh(U(2026, 11, 14, 12).timestamp())
        self.assertEqual((snap["mode"], snap["close_at"], snap["model"]["floor"]), ("weekend", "2026-11-13T22:00Z", 2))
        g = snap["series"]["KXGOLDEVENT"]
        self.assertAlmostEqual(g["spot"], 3884.10 * 1.001)       # the close x the source's move since it
        e = snap["markets"]["KXGOLDEVENT-23NOV261500-T388000"]
        sig = 0.0113 * math.sqrt(fx.trading_days(U(2026, 11, 23, 15), U(2026, 11, 13, 22)))
        p = 0.5 * (1 + math.erf(math.log(3884.10 * 1.001 / 3888.0) / sig / math.sqrt(2)))
        self.assertAlmostEqual(e["p"], p, places=4)
        self.assertLess(e["margin"], 2.1)                         # near the money: ~the 2c base
        self.assertEqual((e["bid_max"], e["ask_min"]), (int(math.floor(100 * p - e["margin"])),
                                                        int(math.ceil(100 * p + e["margin"]))))
        self.assertIn("p", snap["markets"]["KXGOLDEVENT-18NOV262000-T388000"])   # 70 open-market h out
        self.assertIn("not an 'above' strike", snap["markets"]["KXGOLDEVENT-23NOV261500-B388000"]["err"])

    def test_every_strike_carries_a_risk_view_cut_ones_too(self):
        """Jack 2026-12-12: "build A at $3k" -- the bot's per-underlying group (und:GOLD) prices a
        held strike's move off its fair, a cut strike's too: a position held into the last 12 h
        still rides the price. The gate never reads it: the cut strike keeps its err, no p."""
        t = "KXGOLDEVENT-22NOV261950-T388000"
        self.mk.append(market(t, 3888.0, U(2026, 11, 23, 0, 50)))          # Sun 11/22 19:50 ET
        snap = self.watch().refresh(U(2026, 11, 20, 17).timestamp())       # Fri noon ET: cut
        spot = snap["series"]["KXGOLDEVENT"]["spot"]
        cut = snap["markets"][t]
        self.assertTrue(cut.get("cut"))
        self.assertNotIn("p", cut)
        r = cut["risk"]
        self.assertEqual(r["sig_d"], fx.VOL_D["KXGOLDEVENT"])
        self.assertLess(r["sd"], fx.sigma("KXGOLDEVENT", 1.0))              # under a day to go
        self.assertAlmostEqual(r["p"], 0.5 * (1 + math.erf(math.log(spot / 3888.0) / r["sd"] / math.sqrt(2))),
                               places=5)
        # a priced strike's view is its own fair and sigma
        e = snap["markets"]["KXGOLDEVENT-23NOV261500-T388000"]             # Mon 10:00 ET: priced
        self.assertIn("p", e)
        self.assertAlmostEqual(e["risk"]["p"], e["p"], places=4)
        self.assertAlmostEqual(e["risk"]["sd"], fx.sigma(e["series"], e["t_days"]), places=5)

    def test_the_cutoff_counts_open_market_hours(self):
        """Jack 2026-12-09: "pre-event cutoff shouldnt count when markets are shut". A strike
        measured Sunday 19:50 ET (USD/JPY's 13DEC shape): out from Friday 07:50 ET, all weekend."""
        t = "KXGOLDEVENT-22NOV261950-T388000"
        self.mk.append(market(t, 3888.0, U(2026, 11, 23, 0, 50)))          # Sun 11/22 19:50 ET
        # Friday noon ET (weekday): 5 + 2.83 = 7.8 open hours, 55.8 calendar -> cut
        e = self.watch().refresh(U(2026, 11, 20, 17).timestamp())["markets"][t]
        self.assertTrue(e.get("cut"))
        self.assertEqual(e["err"], "within 12 h of its measurement (open-market hours)")
        # Friday 07:00 ET: 12.8 open hours -> priced
        self.assertIn("p", self.watch().refresh(U(2026, 11, 20, 12).timestamp())["markets"][t])
        # Saturday 11/14 (weekend mode, the 11/13 close): a strike measured Sunday 11/15 19:50 ET
        # has 2.8 open hours left -> cut too (no weekend exemption)
        w = "KXGOLDEVENT-15NOV261950-T388000"
        self.mk.append(market(w, 3888.0, U(2026, 11, 16, 0, 50)))
        snap = self.watch().refresh(U(2026, 11, 14, 12).timestamp())
        self.assertEqual(snap["mode"], "weekend")
        self.assertTrue(snap["markets"][w].get("cut"))
        self.assertIn("p", snap["markets"]["KXGOLDEVENT-18NOV262000-T388000"])
        self.assertTrue(snap["model"]["cutoff_open_hours"])
        # IMM_FX_CUTOFF_OPEN_HOURS=0: calendar hours on weekdays, none on a weekend -- as before
        with mock.patch.object(fx, "OPEN_HOURS_CUTOFF", False):
            self.assertIn("p", self.watch().refresh(U(2026, 11, 20, 17).timestamp())["markets"][t])
            snap = self.watch().refresh(U(2026, 11, 14, 12).timestamp())
            self.assertIn("p", snap["markets"][w])
            self.assertFalse(snap["model"]["cutoff_open_hours"])
            e = self.watch().refresh(U(2026, 11, 15, 23).timestamp())["markets"][w]   # Sun 18:00 ET
            self.assertTrue(e.get("cut"))
            self.assertEqual(e["err"], "within 12 h of its measurement")

    @mock.patch.object(fx, "EDGE_C", None)         # the requote term is the 11/14 margin's
    def test_a_weekday_read_cuts_near_measurement_and_widens(self):
        now = U(2026, 11, 18, 15)                                 # Wed 10 AM ET
        snap = self.watch().refresh(now.timestamp())
        self.assertEqual((snap["mode"], snap["model"]["floor"]), ("weekday", 0))
        near = snap["markets"]["KXGOLDEVENT-18NOV262000-T388000"]   # 5 h to its measurement
        self.assertTrue(near.get("cut"))
        self.assertIn("within 12 h", near["err"])
        far = snap["markets"]["KXGOLDEVENT-23NOV261500-T388000"]
        wk = self.watch().refresh(U(2026, 11, 14, 12).timestamp())["markets"]["KXGOLDEVENT-23NOV261500-T388000"]
        self.assertGreater(far["margin"], wk["margin"] + 1.0)      # the requote term

    def test_the_sp500_prices_its_at_least_strikes(self):
        # KXINXEVENT (Jack 2026-11-19: "Build a fair, then list"): "at least" strikes off the
        # anchor wave_fair.py keeps (the index at a regular-hours bar, the perp at that minute)
        close = dict(CLOSE, KXINXEVENT=7322.28)
        refs = dict(CLOSE, KXINXEVENT=7326.35)
        self.write_closes(close=close, refs=refs)
        self.mids["KXINXEVENT"] = 7326.35 * 1.002                  # the perp +0.2% since the bar
        self.mk.append(dict(market("KXINXEVENT-24NOV261015-T735000", 7350.0, U(2026, 11, 24, 15, 15)),
                            strike_type="greater_or_equal"))
        self.mk.append(dict(market("KXINXEVENT-24NOV261015-B735000", 7350.0, U(2026, 11, 24, 15, 15)),
                            strike_type="between"))
        self.mk.append(dict(market("KXINXEVENT-20NOV261015-T735000", 7350.0, U(2026, 11, 20, 15, 15)),
                            strike_type="greater_or_equal"))
        now = U(2026, 11, 19, 3)                                    # Wed 10 PM ET
        snap = self.watch().refresh(now.timestamp())
        s = snap["series"]["KXINXEVENT"]
        self.assertAlmostEqual(s["spot"], 7322.28 * 1.002)
        e = snap["markets"]["KXINXEVENT-24NOV261015-T735000"]
        vd = 0.75 * 0.20 / math.sqrt(365)                           # the live VIX (20), not a typed-in vol
        self.assertEqual((s["vol_d"], s["vol_src"]), (round(vd, 6), "VIX 20.00 (yahoo) x0.75"))
        sig = round(vd, 6) * math.sqrt(fx.trading_days(U(2026, 11, 24, 15, 15), U(2026, 11, 13, 22), weekday_from=now))
        p = 0.5 * (1 + math.erf(math.log(7322.28 * 1.002 / 7350.0) / sig / math.sqrt(2)))
        self.assertAlmostEqual(e["p"], p, places=4)
        self.assertIn("not an 'above' strike", snap["markets"]["KXINXEVENT-24NOV261015-B735000"]["err"])
        # inside 12 h of its 10:15 measurement: nothing rests (Thu 11 PM ET for Friday's)
        late = self.watch().refresh(U(2026, 11, 20, 4).timestamp())
        self.assertTrue(late["markets"]["KXINXEVENT-20NOV261015-T735000"].get("cut"))
        self.assertIn("p", late["markets"]["KXINXEVENT-24NOV261015-T735000"])

    def test_no_close_kept_stands_the_series_aside(self):
        self.write_closes(close={s: v for s, v in CLOSE.items() if s != "KXGOLDEVENT"})
        snap = self.watch().refresh(U(2026, 11, 14, 12).timestamp())
        self.assertIn("no close kept", snap["markets"]["KXGOLDEVENT-23NOV261500-T388000"]["err"])
        self.assertIn("p", snap["markets"]["KXUSDJPYEVENT-23NOV261500-T15990"])
        # another weekend's closes only: nothing for this one
        self.write_closes(key="2026-11-06T22:00Z")
        snap = self.watch().refresh(U(2026, 11, 14, 12).timestamp())
        self.assertTrue(all("err" in e for e in snap["markets"].values()))

    def test_the_kept_closes_reload_when_their_file_changes(self):
        w = self.watch()
        self.write_closes(close={}, refs={})
        self.assertIn("err", w.refresh(U(2026, 11, 14, 12).timestamp())["markets"]["KXGOLDEVENT-23NOV261500-T388000"])
        time.sleep(0.02)
        self.write_closes()
        os.utime(self.closes, (time.time() + 5, time.time() + 5))
        self.assertIn("p", w.refresh(U(2026, 11, 14, 12, 0, 15).timestamp())["markets"]["KXGOLDEVENT-23NOV261500-T388000"])

    def test_a_failed_source_keeps_its_last_price_and_ages(self):
        w = self.watch()
        t1 = U(2026, 11, 14, 12).timestamp()
        w.refresh(t1)
        self.mids.pop("KXUSDJPYEVENT")
        self.fail["KXUSDJPYEVENT"] = "hl: URLError"
        snap = w.refresh(t1 + 60)
        e = snap["markets"]["KXUSDJPYEVENT-23NOV261500-T15990"]
        self.assertEqual(e["spot_ts"], t1)                         # the gate's TTL ages it out
        self.assertTrue(any("hl: URLError" in x for x in snap["errors"]))
        fresh = self.watch()
        self.assertIn("err", fresh.refresh(t1)["markets"]["KXUSDJPYEVENT-23NOV261500-T15990"])   # never read

    def test_a_jump_holds_the_series(self):
        w = self.watch()
        t1 = U(2026, 11, 14, 12).timestamp()
        w.refresh(t1)
        self.mids["KXGOLDEVENT"] *= 1 + 0.36 * fx.VOL_D["KXGOLDEVENT"]   # 0.4% in a minute
        snap = w.refresh(t1 + 60)
        self.assertAlmostEqual(snap["series"]["KXGOLDEVENT"]["hold_until"], t1 + 60 + fx.JUMP_HOLD_SECS)
        self.assertIsNone(snap["series"]["KXUSDJPYEVENT"]["hold_until"])
        self.mids["KXUSDJPYEVENT"] *= 1 + 0.3 * fx.VOL_D["KXUSDJPYEVENT"]  # under the bar: no hold
        self.assertIsNone(w.refresh(t1 + 75)["series"]["KXUSDJPYEVENT"]["hold_until"])


class Mids(unittest.TestCase):
    def test_one_call_a_source(self):
        calls = []

        def get(url, body=None):
            calls.append(url)
            if "hyperliquid" in url:
                names = ["xyz:GOLD", "xyz:SILVER", "xyz:COPPER", "xyz:JPY", "xyz:EUR", "xyz:GBP", "xyz:TSLA",
                         "xyz:SP500"]
                return [{"universe": [{"name": n} for n in names]},
                        [{"midPx": str(i + 1.5)} for i in range(len(names))]]
            if "kraken" in url:
                return {"error": [], "result": {"AUDUSD": {"b": ["0.6745"], "a": ["0.6747"]},
                                                "ZUSDZCAD": {"b": ["1.4305"], "a": ["1.4307"]}}}
            return {"payload": {"bid": "18.695", "ask": "18.705"}}
        mids, err = fx.fetch_mids(get)
        self.assertEqual(err, {})
        self.assertEqual(len(calls), 3)
        self.assertAlmostEqual(mids["KXGOLDEVENT"], 1.5)
        self.assertAlmostEqual(mids["KXUSDCADEVENT"], 1.4306)
        self.assertAlmostEqual(mids["KXAUDUSDEVENT"], 0.6746)
        self.assertAlmostEqual(mids["KXUSDMXNEVENT"], 18.70)

    def test_a_wide_book_is_not_a_price(self):
        # Bitso's weekend USD/MXN: the spread flickered 0.005% <-> 0.29% and the mid with it
        def get(url, body=None):
            if "hyperliquid" in url:
                return [{"universe": [{"name": "xyz:GOLD"}]}, [{"midPx": "3800"}]]
            if "kraken" in url:
                return {"error": [], "result": {"AUDUSD": {"b": ["0.6743"], "a": ["0.6749"]},
                                                "ZUSDZCAD": {"b": ["1.4300"], "a": ["1.4330"]}}}
            return {"payload": {"bid": "18.6760", "ask": "18.7230"}}
        mids, err = fx.fetch_mids(get)
        self.assertNotIn("KXUSDMXNEVENT", mids)
        self.assertIn("0.25% wide", err["KXUSDMXNEVENT"])
        self.assertNotIn("KXUSDCADEVENT", mids)                  # 0.21% wide
        self.assertAlmostEqual(mids["KXAUDUSDEVENT"], 0.6746)     # 0.09%: taken

    def test_a_wide_book_keeps_the_last_good_price(self):
        w = Watch("test_a_weekend_read")
        w.setUp()
        try:
            watch = w.watch()
            t1 = U(2026, 11, 14, 12).timestamp()
            watch.refresh(t1)
            w.mids.pop("KXUSDMXNEVENT")
            w.fail["KXUSDMXNEVENT"] = "bitso:usd_mxn book 0.25% wide"
            snap = watch.refresh(t1 + 30)
            self.assertEqual(snap["series"]["KXUSDMXNEVENT"]["mid_ts"], t1)
            self.assertIsNone(snap["series"]["KXUSDMXNEVENT"]["hold_until"])
        finally:
            w.tearDown()

    def test_a_source_down_fails_only_its_series(self):
        def get(url, body=None):
            if "kraken" in url:
                raise OSError("down")
            if "hyperliquid" in url:
                return [{"universe": [{"name": "xyz:GOLD"}]}, [{"midPx": "3800"}]]
            return {"payload": {"bid": "18.695", "ask": "18.705"}}
        mids, err = fx.fetch_mids(get)
        self.assertEqual(set(err), {"KXAUDUSDEVENT", "KXUSDCADEVENT", "KXSILVEREVENT", "KXCOPPEREVENT",
                                    "KXUSDJPYEVENT", "KXEURUSDEVENT", "KXGBPUSDEVENT", "KXINXEVENT"})
        self.assertEqual(set(mids), {"KXGOLDEVENT", "KXUSDMXNEVENT"})



class YieldEvents(unittest.TestCase):
    """THE YIELD EVENTS (Jack 2026-12-17: "KX30YRRATEEVENT-13JAN271315, KX2YRRATEEVENT-13JAN270845,
    why isnt it quoting? quote these with a fair. put on similar size to other market-waves"): a
    normal in bp off the bot's live CNBC yields -- sd^2 = the raw 60-day par sd^2 x business days
    + the release^2 + 1 bp of basis^2 -- held through the release windows and the tenor's freeze,
    standing aside on a stale quote or no read. Thu 2026-12-17 11:00 ET unless named."""

    NOW = U(2026, 12, 17, 16)                       # 11:00 ET, a weekday in the NY session
    T2 = U(2027, 1, 13, 13, 44)                     # the 2Y's close_time: 08:44 ET (Kalshi's)
    T30 = U(2027, 1, 13, 18, 14)                    # the 30Y's: 13:14 ET

    def setUp(self):
        self.mk = [market("KX2YRRATEEVENT-13JAN270845-T440", 4.40, self.T2),
                   market("KX2YRRATEEVENT-13JAN270845-T480", 4.80, self.T2),
                   market("KX30YRRATEEVENT-13JAN271315-T555", 5.55, self.T30),
                   dict(market("KX2YRRATEEVENT-13JAN270845-B440", 4.40, self.T2), strike_type="between")]
        self.yr = self.read(self.NOW.timestamp())

    @staticmethod
    def read(ts, q_age=30.0, sig=None, freeze=None):
        return {"read_at": ts, "quotes": {2: {"y": 4.817, "ts": ts - q_age}, 30: {"y": 5.373, "ts": ts - q_age}},
                "freeze_until": dict(freeze or {}), "sigma_bp": dict(sig if sig is not None else {2: 6.2823, 30: 5.0785})}

    def gj(self, path, params):
        s_ = params["series_ticker"]
        return {"markets": [m for m in self.mk if m["ticker"].startswith(s_ + "-")]}

    def watch(self, series=("KX2YRRATEEVENT", "KX30YRRATEEVENT"), yields="read"):
        def no_fx():
            raise AssertionError("a yield-only watch reads no 24/7 source")
        y = (lambda: self.yr) if yields == "read" else yields
        return fx.FxEventWatch(self.gj, lambda: list(series), closes_path=os.path.join(HERE, "no_such_closes.json"),
                               fetch=no_fx, yields=y)

    def test_business_days_skip_weekends_and_sifma_closes(self):
        # Thu 17:00 ET -> Wed 1/13 08:44 ET: 7 h + Fri + 4 + (12/25 out) 4 + (1/1 out) 5 + 2 + 8 h 44 m
        self.assertAlmostEqual(fx.business_days(U(2026, 12, 17, 22), self.T2), 16 + 7 / 24 + (8 + 44 / 60) / 24, places=9)
        self.assertAlmostEqual(fx.business_days(U(2026, 12, 19, 12), U(2026, 12, 21, 5)), 0.0)     # Sat -> Mon 00:00 ET
        self.assertEqual(fx.business_days(self.T2, self.NOW), 0.0)

    def test_the_strike_fair_is_a_normal_in_bp_off_the_raw_sd(self):
        td = fx.business_days(self.NOW, self.T2)
        self.assertAlmostEqual(td, 16 + 13 / 24 + (8 + 44 / 60) / 24, places=9)
        sd = math.sqrt(6.2823 ** 2 * td + 6.0 ** 2 + 1.0)            # unwidened: x1.0, not the gate's x1.25
        p = 0.5 * (1 + math.erf((4.817 - 4.40) * 100 / sd / math.sqrt(2)))
        got = fx.yield_strike_fair("KX2YRRATEEVENT", 4.817, 4.40, 6.2823, td)
        self.assertAlmostEqual(got[0], p, places=12)
        self.assertAlmostEqual(got[4], sd, places=12)
        self.assertEqual(got[1:4], (fx.EDGE_C, int(math.floor(100 * p)), int(math.ceil(100 * p))))   # 0c of edge
        self.assertAlmostEqual(100 * p, 94.3, delta=0.3)                # T440 on 12/17's 4.817%
        with mock.patch.object(fx, "EDGE_C", None):                     # the 11/14 margin: 2c + more
            self.assertGreater(fx.yield_strike_fair("KX2YRRATEEVENT", 4.817, 4.40, 6.2823, td)[1], 2.0)
        self.assertEqual(fx.YIELD_VOL_MULT, 1.0)

    def test_the_5y_and_10y_price_off_their_own_tenor(self):
        """Jack 2026-12-17: "make sure the other treasury markets in this family also quote": the 5Y
        and 10Y on US5Y / US10Y, their own release terms (6.6 / 4.9 bp, measured as the 2Y / 30Y's)."""
        self.assertEqual((fx.YIELD_SERIES["KX5YRRATEEVENT"], fx.YIELD_SERIES["KX10YRRATEEVENT"]), (5, 10))
        self.assertEqual((fx.YIELD_RELEASE_BP["KX5YRRATEEVENT"], fx.YIELD_RELEASE_BP["KX10YRRATEEVENT"]), (6.6, 4.9))
        self.assertEqual(set(fx.YIELD_RELEASE_BP), set(fx.YIELD_SERIES))
        t5, t10 = U(2027, 1, 13, 13, 44), U(2027, 1, 14, 13, 44)
        self.mk += [market("KX5YRRATEEVENT-13JAN270845-T420", 4.20, t5),
                    market("KX10YRRATEEVENT-14JAN270845-T470", 4.70, t10)]
        rd = self.read(self.NOW.timestamp())
        rd["quotes"].update({5: {"y": 4.301, "ts": self.NOW.timestamp() - 30},
                             10: {"y": 4.652, "ts": self.NOW.timestamp() - 30}})
        rd["sigma_bp"].update({5: 6.9, 10: 6.4})
        self.yr = rd
        snap = self.watch(series=("KX5YRRATEEVENT", "KX10YRRATEEVENT")).refresh(self.NOW.timestamp())
        for t, y, k, sig, rel, close in (("KX5YRRATEEVENT-13JAN270845-T420", 4.301, 4.20, 6.9, 6.6, t5),
                                         ("KX10YRRATEEVENT-14JAN270845-T470", 4.652, 4.70, 6.4, 4.9, t10)):
            td = fx.business_days(self.NOW, close)
            sd = math.sqrt(sig ** 2 * td + rel ** 2 + 1.0)
            e = snap["markets"][t]
            self.assertIsNone(e.get("err"), t)
            self.assertAlmostEqual(e["p"], 0.5 * (1 + math.erf((y - k) * 100 / sd / math.sqrt(2))), places=5)          # the read keeps 5 dp
        self.assertEqual((snap["series"]["KX5YRRATEEVENT"]["tenor"], snap["series"]["KX10YRRATEEVENT"]["tenor"]), ("US5Y", "US10Y"))
        # the read without a 5Y quote: its strikes stand aside, the 10Y's still price
        del rd["quotes"][5]
        snap = self.watch(series=("KX5YRRATEEVENT", "KX10YRRATEEVENT")).refresh(self.NOW.timestamp())
        self.assertIn("no CNBC quote for US5Y", snap["series"]["KX5YRRATEEVENT"]["err"])
        self.assertIn("err", snap["markets"]["KX5YRRATEEVENT-13JAN270845-T420"])
        self.assertIsNone(snap["markets"]["KX10YRRATEEVENT-14JAN270845-T470"].get("err"))

    def test_the_watch_prices_a_yield_off_the_injected_read(self):
        snap = self.watch().refresh(self.NOW.timestamp())
        s2 = snap["series"]["KX2YRRATEEVENT"]
        self.assertEqual((s2["spot"], s2["mid_ts"], s2["err"], s2["hold_until"], s2["tenor"], s2["sig_d_bp"]),
                         (4.817, self.NOW.timestamp(), None, None, "US2Y", 6.2823))
        e = snap["markets"]["KX2YRRATEEVENT-13JAN270845-T440"]
        td = fx.business_days(self.NOW, self.T2)
        p, _m, b, a, sd = fx.yield_strike_fair("KX2YRRATEEVENT", 4.817, 4.40, 6.2823, td)
        self.assertEqual((e["p"], e["bid_max"], e["ask_min"], e["spot"], e["spot_ts"], e["strike"]),
                         (round(p, 5), b, a, 4.817, self.NOW.timestamp(), 4.40))
        self.assertEqual(e["risk"], {"p": round(p, 6), "sd": round(sd, 4), "sig_d": 6.2823})    # bp: und:2YRRATE
        self.assertEqual(e["close_ts"], self.T2.timestamp())
        e30 = snap["markets"]["KX30YRRATEEVENT-13JAN271315-T555"]
        sd30 = math.sqrt(5.0785 ** 2 * fx.business_days(self.NOW, self.T30) + 3.7 ** 2 + 1.0)
        self.assertAlmostEqual(e30["p"], 0.5 * (1 + math.erf((5.373 - 5.55) * 100 / sd30 / math.sqrt(2))), places=5)
        self.assertIn("not an 'above' strike", snap["markets"]["KX2YRRATEEVENT-13JAN270845-B440"]["err"])
        # a floored sigma: never under YIELD_SIGMA_FLOOR_BP
        self.yr = self.read(self.NOW.timestamp(), sig={2: 1.0, 30: 5.0785})
        self.assertEqual(self.watch().refresh(self.NOW.timestamp())["series"]["KX2YRRATEEVENT"]["sig_d_bp"],
                         fx.YIELD_SIGMA_FLOOR_BP)

    def test_it_stands_aside_without_a_good_read(self):
        now = self.NOW.timestamp()
        cases = ((None, "no Treasury yield read"),
                 (self.read(now, sig={}), "no par-yield sigma read for US2Y yet"),
                 (dict(self.read(now), quotes={}), "no CNBC quote for US2Y"),
                 (self.read(now, q_age=11 * 60), "US2Y last traded 11m ago"))      # the session's 10 min
        for yr, why in cases:
            self.yr = yr
            snap = self.watch().refresh(now)
            self.assertIn(why, snap["series"]["KX2YRRATEEVENT"]["err"])
            e = snap["markets"]["KX2YRRATEEVENT-13JAN270845-T440"]
            self.assertNotIn("p", e)
            self.assertIn(why, e["err"])
        # off the session the quote may be 90 min old; a read that raises stands them aside too
        eve = U(2026, 12, 17, 23).timestamp()                     # 18:00 ET
        self.yr = self.read(eve, q_age=60 * 60)
        self.assertIsNone(self.watch().refresh(eve)["series"]["KX2YRRATEEVENT"]["err"])

        def boom():
            raise OSError("gone")
        snap = self.watch(yields=boom).refresh(now)
        self.assertIn("no Treasury yield read", snap["series"]["KX2YRRATEEVENT"]["err"])
        self.assertTrue(any("yields: OSError" in x for x in snap["errors"]))
        # the read's own time ages it out at the bot's gate (FX_EVENT_TTL_SECS): spot_ts = read_at
        self.yr = self.read(now - 200)
        self.assertEqual(self.watch().refresh(now)["markets"]["KX2YRRATEEVENT-13JAN270845-T440"]["spot_ts"], now - 200)

    def test_release_windows_and_the_freeze_hold_the_series(self):
        t = U(2026, 12, 23, 13, 30).timestamp()               # Wed 08:30 ET: the 08:25-08:45 window
        self.yr = self.read(t)
        s2 = self.watch().refresh(t)["series"]["KX2YRRATEEVENT"]
        self.assertEqual((s2["hold_until"], s2["hold_why"]), (U(2026, 12, 23, 13, 45).timestamp(),
                                                              "release window (to 08:45 ET)"))
        snap = self.watch().refresh(t)
        self.assertEqual(snap["markets"]["KX2YRRATEEVENT-13JAN270845-T440"]["hold_until"],
                         U(2026, 12, 23, 13, 45).timestamp())
        # the tenor's freeze (>= 3 bp in 10 min), alone or past the window's end
        self.yr = self.read(self.NOW.timestamp(), freeze={2: self.NOW.timestamp() + 300})
        snap = self.watch().refresh(self.NOW.timestamp())
        self.assertEqual(snap["series"]["KX2YRRATEEVENT"]["hold_until"], self.NOW.timestamp() + 300)
        self.assertIn("US2Y moving", snap["series"]["KX2YRRATEEVENT"]["hold_why"])
        self.assertIsNone(snap["series"]["KX30YRRATEEVENT"]["hold_until"])      # each tenor its own
        self.yr = self.read(t, freeze={2: t + 3600})
        self.assertEqual(self.watch().refresh(t)["series"]["KX2YRRATEEVENT"]["hold_until"], t + 3600)
        # 10:10 ET is past the 09:55-10:10 window; a Saturday has none
        self.assertIsNone(fx.release_window_end(U(2026, 12, 23, 15, 10)))
        self.assertEqual(fx.release_window_end(U(2026, 12, 23, 15, 0)), U(2026, 12, 23, 15, 10))
        self.assertIsNone(fx.release_window_end(U(2026, 12, 19, 13, 30)))

    def test_the_cutoff_counts_open_market_hours_and_keeps_the_risk_view(self):
        t = U(2027, 1, 13, 2).timestamp()                      # 21:00 ET the night before: 11.7 h left
        self.yr = self.read(t)
        e = self.watch().refresh(t)["markets"]["KX2YRRATEEVENT-13JAN270845-T440"]
        self.assertTrue(e.get("cut"))
        self.assertNotIn("p", e)
        self.assertEqual(set(e["risk"]), {"p", "sd", "sig_d"})
        t = U(2027, 1, 12, 13).timestamp()                     # 08:00 ET the day before: 24.7 h
        self.yr = self.read(t)
        self.assertIn("p", self.watch().refresh(t)["markets"]["KX2YRRATEEVENT-13JAN270845-T440"])

    def test_a_mixed_watch_prices_each_off_its_own_read(self):
        w = self.watch(series=("KX2YRRATEEVENT", "KXGOLDEVENT"))
        w._fetch = lambda: ({"KXGOLDEVENT": 3888.0}, {})
        snap = w.refresh(self.NOW.timestamp())
        self.assertIsNone(snap["series"]["KX2YRRATEEVENT"]["err"])
        self.assertIn("no close kept", snap["series"]["KXGOLDEVENT"]["err"])      # the FX path unchanged

    def test_the_read_from_the_bot_and_from_its_status_file(self):
        import treasury_fair as tf
        yw = tf.YieldWatch()
        read = 1797540000.0
        yw.set_sigma({2: 0.062823, 30: 0.050785, (10, 2): 0.03}, "2026-12-17")
        yw.update({2: {"y": 4.817, "ts": read - 30, "status": "REG_MKT", "realtime": True},
                   30: {"y": 5.373, "ts": read - 30, "status": "REG_MKT", "realtime": True}}, read)
        yw.freeze_until[2] = time.time() + 300
        got = fx.yields_from_watch(yw)
        self.assertEqual((got["read_at"], got["quotes"][2], got["quotes"][30]["y"]),
                         (read, {"y": 4.817, "ts": read - 30}, 5.373))
        self.assertAlmostEqual(got["sigma_bp"][2], 6.2823, places=9)            # raw: not x1.25
        self.assertEqual(set(got["sigma_bp"]), {2, 30})                            # tenors only, as read
        self.assertIsNone(fx.yields_from_watch(None))
        st = yw.status()
        self.assertEqual(st["sigma_raw_bp"], {"US2Y": 6.2823, "US30Y": 5.0785, "US10Y-US2Y": 3.0})
        self.assertEqual(st["sigma_bp"]["US2Y"], 7.85)                             # the gate's, unchanged
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "treasury_yield_state.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump(st, fh)
            back = fx.yields_from_status(p)
            self.assertEqual((back["read_at"], back["quotes"][2], back["sigma_bp"]),
                             (read, {"y": 4.817, "ts": read - 30}, {2: 6.2823, 30: 5.0785}))
            self.assertAlmostEqual(back["freeze_until"][2], yw.freeze_until[2], delta=1.0)
            self.assertIsNone(fx.yields_from_status(os.path.join(d, "missing.json")))
            st.pop("sigma_raw_bp")                     # a bot from before 12/17: no sigma, no fair
            with open(p, "w", encoding="utf-8") as fh:
                json.dump(st, fh)
            self.assertEqual(fx.yields_from_status(p)["sigma_bp"], {})

    def test_the_waves_fair_file(self):
        now = self.NOW.timestamp()
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "wave_fair_w1217-yields.json")
            gj = self.gj
            ser = ["KX2YRRATEEVENT", "KX30YRRATEEVENT"]
            with mock.patch("sys.stdout"):
                self.assertEqual(fx.main_fair_file(out, ser, gj, lambda: self.yr, now), 0)
            with open(out, encoding="utf-8") as fh:
                doc = json.load(fh)
            snap = self.watch().refresh(now)
            e = snap["markets"]["KX2YRRATEEVENT-13JAN270845-T440"]
            self.assertEqual(doc["fair"]["KX2YRRATEEVENT-13JAN270845-T440"], round(100 * e["p"], 2))
            self.assertEqual(sorted(doc["fair"]), sorted(t for t, v in snap["markets"].items() if "p" in v))
            self.assertEqual((doc["margin"], doc["floor"], doc["valid_until"]),
                             ({s_: 2.0 for s_ in ser}, 0, "2026-12-17T16:20:00Z"))
            zz = (4.817 - 4.40) * 100 / e["risk"]["sd"]
            self.assertAlmostEqual(doc["margin_extra"]["KX2YRRATEEVENT-13JAN270845-T440"],
                                   round(2.0 * 100 * math.exp(-zz * zz / 2) / math.sqrt(2 * math.pi)
                                         * 6.2823 * math.sqrt(18 / 1440) / e["risk"]["sd"], 2))
            # a held series gets no fair (nothing rests); a read too old fails its series
            self.yr = self.read(now, freeze={2: now + 300})
            with mock.patch("sys.stdout"):
                self.assertEqual(fx.main_fair_file(out, ser, gj, lambda: self.yr, now), 0)
            with open(out, encoding="utf-8") as fh:
                doc = json.load(fh)
            self.assertIn("KX2YRRATEEVENT", doc["held"])
            self.assertEqual({t.split("-")[0] for t in doc["fair"]}, {"KX30YRRATEEVENT"})
            self.yr = self.read(now - 200)
            with mock.patch("sys.stdout"):
                self.assertEqual(fx.main_fair_file(out, ser, gj, lambda: self.yr, now), 1)   # nothing written
                self.assertEqual(fx.main_fair_file(out, ["KXGOLDEVENT"], gj, lambda: self.yr, now), 2)
            with open(out, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh)["held"], doc["held"])                       # the last file stands


YAHOO = json.dumps({"chart": {"result": [{"meta": {"regularMarketPrice": 19.51, "regularMarketTime": 1797606211}}]}})
CBOE = "DATE,OPEN,HIGH,LOW,CLOSE\n12/16/2026,21.0,21.5,20.9,21.10\n12/17/2026,21.0,21.2,20.1,20.38\n"


class SpxLiveVix(unittest.TestCase):
    """THE S&P'S VOL FROM THE LIVE VIX (Jack 2026-12-18: "Build both fixes"): the KXINXEVENT fair
    prices on 0.75 x the VIX, read live, in place of the 1.25% a day typed in on 11/19 (VIX 24.6)."""

    NOW = U(2026, 12, 18, 15, 10).timestamp()           # Fri 10:10 ET
    T_ = "KXINXEVENT-07JAN271015-T760000"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.closes = os.path.join(self.tmp.name, "closes.json")
        with open(self.closes, "w") as fh:
            json.dump({"2026-12-11T22:00Z": {"close": {"KXINXEVENT": 7212.36}, "venue_ref": {"KXINXEVENT": 7207.4}}}, fh)
        self.vix, self.reads = 20.0, 0

    def text(self, yahoo=YAHOO, cboe=CBOE):
        def get(url):
            r = yahoo if "yahoo" in url else cboe
            if isinstance(r, Exception):
                raise r
            return r
        return get

    def read(self, ts):
        self.reads += 1
        if isinstance(self.vix, Exception):
            raise self.vix
        return {"v": self.vix, "ts": ts - 900, "src": "yahoo"}

    def watch(self):
        mk = [dict(market(self.T_, 7600.0, U(2027, 1, 7, 15, 15)), strike_type="greater_or_equal")]
        return fx.FxEventWatch(lambda p, q: {"markets": mk}, lambda: ["KXINXEVENT"], closes_path=self.closes,
                               fetch=lambda: ({"KXINXEVENT": 7207.4}, {}), vix=self.read)

    def test_the_vix_is_yahoos_last_print(self):
        self.assertEqual(fx.fetch_vix(self.NOW, self.text()), {"v": 19.51, "ts": 1797606211.0, "src": "yahoo"})

    def test_cboes_close_stands_in_and_junk_is_refused(self):
        old = json.dumps({"chart": {"result": [{"meta": {"regularMarketPrice": 19.5,
                                                         "regularMarketTime": self.NOW - 4.1 * 86400}}]}})
        junk = json.dumps({"chart": {"result": [{"meta": {"regularMarketPrice": 0.0, "regularMarketTime": self.NOW}}]}})
        for y in (OSError("down"), old, junk, "{}"):
            got = fx.fetch_vix(self.NOW, self.text(yahoo=y))
            self.assertEqual((got["v"], got["src"], got["ts"]), (20.38, "cboe close", U(2026, 12, 17, 21, 15).timestamp()))
        with self.assertRaises(ValueError):
            fx.fetch_vix(self.NOW, self.text(yahoo=old, cboe=OSError("down")))
        with self.assertRaises(ValueError):
            fx.fetch_vix(self.NOW + 5 * 86400, self.text(cboe=CBOE))

    def test_the_tails_thin_out_as_the_vix_falls(self):
        self.assertAlmostEqual(fx.spx_vol_d(20.0), 0.0078512, places=6)
        p = {}
        for v in (15.0, 20.0, 40.0):
            self.vix = v
            p[v] = self.watch().refresh(self.NOW)["markets"][self.T_]["p"]
        self.assertLess(p[15.0], p[20.0])
        self.assertLess(p[20.0], p[40.0])
        with mock.patch.object(fx, "SPX_VOL_SRC", "fixed"):
            w = self.watch()
            n = self.reads
            snap = w.refresh(self.NOW)
        self.assertEqual(self.reads, n)                              # the off switch reads nothing
        self.assertEqual(snap["series"]["KXINXEVENT"]["vol_d"], 0.0125)
        self.assertGreater(snap["markets"][self.T_]["p"], p[20.0] + 0.05)   # what the fixed vol overpaid

    def test_no_vix_stands_the_ladder_aside(self):
        self.vix = OSError("both down")
        snap = self.watch().refresh(self.NOW)
        s = snap["series"]["KXINXEVENT"]
        self.assertIsNone(s["spot"])
        self.assertIn("no live VIX", s["err"])
        self.assertEqual(snap["markets"][self.T_], {"series": "KXINXEVENT", "err": s["err"]})
        self.assertTrue(any("no live VIX" in x for x in snap["errors"]))

    def test_a_failed_read_keeps_the_last_vix_four_days(self):
        w = self.watch()
        w.refresh(self.NOW)
        w.refresh(self.NOW + 300)
        self.assertEqual(self.reads, 1)                              # every 10 min
        self.vix = OSError("down")
        self.assertIsNone(w.refresh(self.NOW + 700)["series"]["KXINXEVENT"]["err"])
        w.refresh(self.NOW + 730)
        self.assertEqual(self.reads, 2)                              # a failed one waits a minute
        w.refresh(self.NOW + 770)
        self.assertEqual(self.reads, 3)
        vd, why = w._spx_vol(self.NOW + 4.1 * 86400)
        self.assertIsNone(vd)
        self.assertIn("no live VIX", why)

    def test_the_groups_shock_never_shrinks_under_the_table(self):
        r = self.watch().refresh(self.NOW)["markets"][self.T_]["risk"]
        td = fx.trading_days(U(2027, 1, 7, 15, 15), U(2026, 12, 11, 22), weekday_from=U(2026, 12, 18, 15, 10))
        self.assertAlmostEqual(r["sd"], fx.spx_vol_d(20.0) * math.sqrt(td), places=5)
        self.assertEqual(r["sig_d"], 0.0125)
        self.vix = 60.0
        r = self.watch().refresh(self.NOW)["markets"][self.T_]["risk"]
        self.assertAlmostEqual(r["sig_d"], fx.spx_vol_d(60.0), places=5)     # a wild VIX widens it


class WeekendYieldHold(unittest.TestCase):
    """THE WEEKEND YIELD HOLD (Jack 2026-12-18: "Build both fixes"): Treasuries shut Fri 17:00 ET and
    the strikes rest on that quote; an S&P perp jump, or 0.6% from its price then, takes all the
    yield series off until Sun 18:00 ET."""

    FRI = U(2026, 12, 18, 21, 58).timestamp()                        # 16:58 ET, trading
    SAT = U(2026, 12, 19, 17).timestamp()                            # Sat noon ET
    REOPEN = U(2026, 12, 20, 23).timestamp()                         # Sun 18:00 ET
    SER = ("KX2YRRATEEVENT", "KX10YRRATEEVENT", "KXINXEVENT")
    T_ = "KX2YRRATEEVENT-13JAN270845-T480"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.closes = os.path.join(self.tmp.name, "closes.json")
        self.state = os.path.join(self.tmp.name, "fx_event_fair.json")
        self.keep(7200.0)
        self.px, self.q_ts = 7200.0, self.FRI

    def keep(self, ref):
        with open(self.closes, "w") as fh:
            json.dump({k: {"close": {"KXINXEVENT": 7205.0}, "venue_ref": {"KXINXEVENT": ref}}
                       for k in ("2026-12-11T22:00Z", "2026-12-18T22:00Z", "2026-12-25T22:00Z")}, fh)

    def watch(self, series=SER, state=None):
        mk = [market(self.T_, 4.80, U(2027, 1, 13, 13, 44))]

        def yields():
            return {"read_at": self.now, "quotes": {t: {"y": 4.8, "ts": self.q_ts} for t in (2, 10)},
                    "freeze_until": {}, "sigma_bp": {2: 6.3, 10: 6.0}}

        def fetch():
            if self.px is None:
                return {}, {"KXINXEVENT": "hl: OSError"}
            return {"KXINXEVENT": self.px}, {}
        w = fx.FxEventWatch(lambda p, q: {"markets": [m for m in mk if m["ticker"].startswith(q["series_ticker"] + "-")]},
                            lambda: list(series), closes_path=self.closes, fetch=fetch, yields=yields,
                            vix=lambda ts: {"v": 20.0, "ts": ts, "src": "yahoo"}, state_path=state)
        return w

    def step(self, w, ts, px="same", q_ts=None):
        self.now = ts
        if px != "same":
            self.px = px
        if q_ts is not None:
            self.q_ts = q_ts
        return w.refresh(ts)

    def held(self, snap, ts):
        """{yield series: why} held at ts (the S&P series is never the rule's)."""
        return {s: v.get("hold_why") for s, v in snap["series"].items()
                if "RRATE" in s and float(v.get("hold_until") or 0) > ts}

    def test_the_shut_window(self):
        for at, want in ((U(2026, 12, 18, 21, 59), None), (U(2026, 12, 18, 22), U(2026, 12, 20, 23)),
                         (U(2026, 12, 20, 22, 59), U(2026, 12, 20, 23)), (U(2026, 12, 20, 23), None),
                         # Christmas 2026 is a Friday: shut from its midnight to Sunday 18:00 ET
                         (U(2026, 12, 25, 5), U(2026, 12, 27, 23)), (U(2026, 12, 23, 12), None)):
            self.assertEqual(fx.yield_shut_end(at), want, at)

    def test_a_quiet_weekend_keeps_quoting(self):
        w = self.watch()
        self.step(w, self.FRI)
        for h in range(1, 48):                                       # 0.5% away, 0.2% an hour
            snap = self.step(w, self.FRI + 3600 * h, 7200.0 * (1 + 0.001 * (h % 6)))
            self.assertEqual(self.held(snap, self.FRI + 3600 * h), {}, h)
            self.assertIn("p", snap["markets"][self.T_])

    def test_point_six_percent_takes_them_off_to_the_reopen(self):
        w = self.watch()
        self.step(w, self.FRI)
        self.assertEqual(self.held(self.step(w, self.SAT, 7200.0 * 0.9941), self.SAT), {})     # -0.59%
        snap = self.step(w, self.SAT + 600, 7200.0 * 0.9939)                                   # -0.61%
        got = self.held(snap, self.SAT + 600)
        self.assertEqual(set(got), {"KX2YRRATEEVENT", "KX10YRRATEEVENT"})
        self.assertEqual(got["KX2YRRATEEVENT"],
                         "S&P -0.61% since the yields last traded; Treasuries shut to Sun 18:00 ET")
        self.assertEqual(snap["series"]["KX2YRRATEEVENT"]["hold_until"], self.REOPEN)
        self.assertIsNone(snap["series"]["KXINXEVENT"]["hold_until"])                          # the S&P quotes on
        back = self.step(w, self.SAT + 7200, 7200.0)                                           # it comes all the way back
        self.assertEqual(len(self.held(back, self.SAT + 7200)), 2)                             # ...they stay off
        end = self.step(w, self.REOPEN + 5)
        self.assertEqual(self.held(end, self.REOPEN + 5), {})
        self.assertIn("last traded", end["series"]["KX2YRRATEEVENT"]["err"])                   # Friday's quote: aside
        live = self.step(w, self.REOPEN + 600, q_ts=self.REOPEN + 590)
        self.assertIsNone(live["series"]["KX2YRRATEEVENT"]["err"])
        # ...and the stretch they were out (its stamp, the refreshes run here, the stale quote after
        # the reopen) is on file for the floor check: nothing is out now, so it stops growing
        self.assertEqual(live["yield_shut"], {"ref": 7200.0, "ref_ts": self.REOPEN + 600,
                                              "aside": [self.REOPEN + 5, self.REOPEN + 5]})

    def test_the_stretch_out_is_one_span_over_a_restart(self):
        w = self.watch()
        self.assertNotIn("aside", self.step(w, self.FRI)["yield_shut"])
        for i in range(5):
            snap = self.step(w, self.SAT + 300 * i, 7150.0)
        fx.write_status(self.state, snap)
        snap = self.step(self.watch(state=self.state), self.SAT + 1500, 7200.0)
        self.assertEqual(snap["yield_shut"]["aside"], [self.SAT, self.SAT + 1500])
        self.assertEqual(snap["yield_shut"]["hold_until"], self.REOPEN)

    def test_a_jump_takes_them_off_even_under_point_six(self):
        w = self.watch()
        self.step(w, self.FRI)
        self.step(w, self.SAT, 7215.0)
        snap = self.step(w, self.SAT + 60, 7215.0 * (1 - 0.0046))                              # -0.46% in a minute
        self.assertIn("S&P jump hold, -0.25% since", self.held(snap, self.SAT + 60)["KX10YRRATEEVENT"])
        self.assertEqual(len(self.held(self.step(w, self.SAT + 3600, 7215.0), self.SAT + 3600)), 2)

    def test_a_jump_the_yields_traded_through_is_not_the_weekends(self):
        w = self.watch()
        self.step(w, self.FRI, 7240.0)
        self.step(w, self.FRI + 60, 7200.0, q_ts=self.FRI + 55)                                # -0.55% at 16:59 ET
        for s in (130, 180, 240):                                                              # 17:00:10 on: still in its window
            snap = self.step(w, self.FRI + s)
            self.assertGreater(snap["series"]["KXINXEVENT"]["hold_until"], self.FRI + s)
            self.assertEqual(self.held(snap, self.FRI + s), {}, s)

    def test_a_restart_keeps_the_hold_and_the_price(self):
        w = self.watch()
        self.step(w, self.FRI)
        fx.write_status(self.state, self.step(w, self.SAT, 7150.0))                            # -0.69%: off
        w2 = self.watch(state=self.state)
        snap = self.step(w2, self.SAT + 90, 7201.0)
        self.assertEqual(len(self.held(snap, self.SAT + 90)), 2)
        # a restart before any move measures from the price kept, not the first one it reads
        w = self.watch()
        self.step(w, self.FRI)
        fx.write_status(self.state, self.step(w, self.SAT, 7220.0))
        self.keep(7160.0)
        self.assertEqual(self.held(self.step(self.watch(state=self.state), self.SAT + 90, 7230.0), self.SAT + 90), {})
        self.assertEqual(len(self.held(self.step(self.watch(state=self.state), self.SAT + 90, 7150.0), self.SAT + 90)), 2)

    def test_a_cold_start_on_a_weekend_uses_the_kept_anchor(self):
        self.q_ts = self.FRI
        self.assertEqual(self.held(self.step(self.watch(), self.SAT, 7230.0), self.SAT), {})
        self.assertEqual(len(self.held(self.step(self.watch(), self.SAT, 7150.0), self.SAT)), 2)
        self.keep(None)                                              # no anchor either: blind, so aside
        w = self.watch()
        snap = self.step(w, self.SAT, 7200.0)
        self.assertIn("no S&P price kept", self.held(snap, self.SAT)["KX2YRRATEEVENT"])
        self.assertNotIn("hold_until", snap["yield_shut"])           # not latched
        # a state file from another week is no reference
        with open(self.state, "w") as fh:
            json.dump({"yield_shut": {"ref": 7000.0, "ref_ts": self.FRI - 7 * 86400}}, fh)
        self.keep(7200.0)
        self.assertEqual(self.held(self.step(self.watch(state=self.state), self.SAT, 7200.0), self.SAT), {})

    def test_no_sp_price_stands_them_aside_until_it_is_back(self):
        w = self.watch()
        self.step(w, self.FRI)
        self.step(w, self.SAT, 7200.0)
        self.assertEqual(self.held(self.step(w, self.SAT + 170, None), self.SAT + 170), {})     # a 170 s old read stands
        snap = self.step(w, self.SAT + 200)
        self.assertIn("no live S&P price", self.held(snap, self.SAT + 200)["KX2YRRATEEVENT"])
        self.assertEqual(snap["series"]["KX2YRRATEEVENT"]["hold_until"], self.SAT + 260)
        self.assertEqual(self.held(self.step(w, self.SAT + 270, 7200.0), self.SAT + 270), {})

    def test_weekdays_the_switch_and_the_waves_own_watch(self):
        w = self.watch()
        self.step(w, U(2026, 12, 17, 16).timestamp(), 7200.0, q_ts=U(2026, 12, 17, 16).timestamp())
        t = U(2026, 12, 17, 17).timestamp()
        self.assertEqual(self.held(self.step(w, t, 7100.0, q_ts=t - 5), t), {})                 # Thu, trading: the freeze's job
        with mock.patch.object(fx, "YIELD_SHUT_GUARD", False):
            w = self.watch()
            self.step(w, self.FRI, 7200.0, q_ts=self.FRI)
            self.assertEqual(self.held(self.step(w, self.SAT, 7000.0), self.SAT), {})
        w = self.watch(series=("KX2YRRATEEVENT",))                                             # --fair-file: no S&P read
        self.assertEqual(self.held(self.step(w, self.SAT, 7000.0, q_ts=self.FRI), self.SAT), {})

    def test_a_torn_state_file_is_no_state(self):
        for body in ("", "[]", '{"yield_shut": 5}', '{"yield_shut": {"ref": "x"}}'):
            with open(self.state, "w") as fh:
                fh.write(body)
            self.assertEqual(self.watch(state=self.state).shut, {}, body)


if __name__ == "__main__":
    unittest.main()
