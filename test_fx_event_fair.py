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
                               fetch=lambda: (dict(self.mids), dict(self.fail)))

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
        sig = 0.0125 * math.sqrt(fx.trading_days(U(2026, 11, 24, 15, 15), U(2026, 11, 13, 22), weekday_from=now))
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


if __name__ == "__main__":
    unittest.main()
