"""fear_fair.py (the KXFEAR fair, Jack 2026-12-15 "Build v1"): the model, the calendar, the
markets' reading, the holds and the recorder, on fakes (no network). Fixed clocks only."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import math
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

import fear_fair as ff

ET = ff.ET


def _et(y, m, d, hh=12, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=ET)


def _ms(dt):
    return dt.timestamp() * 1000.0


def _history(days=700, end=date(2026, 12, 14), level=30.0):
    """A CNN history body: a slow wave around `level` on weekdays, 00:00 UTC stamps, and
    an intraday point for today."""
    data = []
    d = end
    vals = []
    while len(vals) < days:
        if d.weekday() < 5:
            vals.append(d)
        d -= timedelta(days=1)
    vals.reverse()
    for i, day in enumerate(vals):
        y = level + 20.0 * math.sin(i / 15.0)
        data.append({"x": _ms(datetime(day.year, day.month, day.day, tzinfo=timezone.utc)), "y": y})
    data.append({"x": _ms(datetime(2026, 12, 15, 17, 3, tzinfo=timezone.utc)), "y": 31.0})
    return {"fear_and_greed_historical": {"data": data}}


def _live(score=23.8, sp_ts=None, ts="2026-12-15T12:09:01+00:00", vix=50.0):
    sp_ts = sp_ts if sp_ts is not None else _ms(_et(2026, 12, 14, 16, 53))
    return {"fear_and_greed": {"score": score, "rating": "extreme fear", "timestamp": ts,
                               "previous_close": 23.94},
            "market_momentum_sp500": {"score": 1.4, "timestamp": sp_ts, "data": []},
            "market_volatility_vix": {"score": vix, "timestamp": _ms(_et(2026, 12, 15, 6, 57))},
            "junk_bond_demand": {"score": 5.4, "timestamp": _ms(_et(2026, 12, 14, 20, 0))}}


def _market(ev, suffix, value, day_text):
    return {"ticker": f"{ev}-{suffix}", "event_ticker": ev, "custom_strike":
            {"Index": "Fear & Greed Index", "Value": value},
            "rules_primary": f"If the value at 4:00 PM ET on {day_text} is {value}, then the "
                             f"market resolves to Yes."}


MARKETS = [_market("KXFEAR-26DEC18", "XFEAR", "Extreme Fear", "Dec 18, 2026"),
           _market("KXFEAR-26DEC31", "XFEAR", "Extreme Fear", "Dec 31, 2026"),
           _market("KXFEAR-26DEC31", "FEAR", "Fear", "Dec 31, 2026"),
           _market("KXFEAR-26DEC31", "NEUT", "Neutral", "Dec 31, 2026"),
           _market("KXFEAR-26DEC31", "GREE", "Greed", "Dec 31, 2026"),
           _market("KXFEAR-26DEC31", "XGREE", "Extreme Greed", "Dec 31, 2026")]


class Fakes:
    def __init__(self, now):
        self.now = now
        self.perp = 7000.0
        self.ref = 7000.0
        self.cnn_live = _live()
        self.cnn_fail = False
        self.calls = []

    def clock(self):
        return self.now

    def get_json(self, path, params):
        self.calls.append(("kalshi", path))
        return {"markets": [dict(m) for m in MARKETS], "cursor": ""}

    def cnn_get(self, start):
        self.calls.append(("cnn", start))
        if self.cnn_fail:
            raise OSError("cnn down")
        return _history() if start == ff.HIST_START else self.cnn_live

    def post(self, body, timeout=10.0):
        if body.get("type") == "metaAndAssetCtxs":
            return [{"universe": [{"name": "xyz:SP500"}, {"name": "xyz:XYZ100"}]},
                    [{"midPx": str(self.perp)}, {"midPx": "26000"}]]
        start = body["req"]["startTime"] / 1000.0
        t0 = start - start % 900
        return [{"t": int((t0 + 900 * i) * 1000), "c": str(self.ref)}
                for i in range(int((self.now - t0) // 900) + 1)]


class TestModel(unittest.TestCase):
    def test_bucket_edges_are_cnns_labels(self):
        for y, b in ((0, 0), (24.99, 0), (25.0, 1), (44.99, 1), (45.0, 2), (54.99, 2),
                     (55.0, 3), (74.99, 3), (75.0, 4), (100, 4)):
            self.assertEqual(ff.bucket(y), b, y)
        self.assertEqual(ff.BUCKETS[0], "Extreme Fear")
        self.assertEqual(ff.BUCKET_OF_VALUE["extreme greed"], 4)

    def test_bucket_probs(self):
        p = ff.bucket_probs(23.8, 10.0)
        self.assertAlmostEqual(sum(p), 1.0, places=9)
        self.assertAlmostEqual(p[0], ff._phi((25 - 23.8) / 10.0), places=9)
        self.assertGreater(ff.bucket_probs(-50, 1.0)[0], 0.999999)
        self.assertGreater(ff.bucket_probs(150, 1.0)[4], 0.999999)

    def test_history_keeps_final_weekday_points_only(self):
        rows = ff.parse_history(_history(days=30), today=date(2026, 12, 15))
        self.assertEqual(len(rows), 30)
        self.assertEqual(rows[-1][0], date(2026, 12, 14))
        self.assertTrue(all(d.weekday() < 5 for d, _ in rows))
        # the in-progress day (today ET or later) is left out; an intraday stamp too
        self.assertEqual(len(ff.parse_history(_history(days=30), today=date(2026, 12, 14))), 29)
        body = {"fear_and_greed_historical": {"data": [
            {"x": _ms(datetime(2026, 12, 12, tzinfo=timezone.utc)), "y": 30},      # a Saturday
            {"x": _ms(datetime(2026, 12, 11, 5, tzinfo=timezone.utc)), "y": 30},   # not 00:00
            {"x": _ms(datetime(2026, 12, 10, tzinfo=timezone.utc)), "y": 130},     # out of range
            {"x": _ms(datetime(2026, 12, 9, tzinfo=timezone.utc)), "y": 33.5},
            {"x": "bad"}]}}
        self.assertEqual(ff.parse_history(body), [(date(2026, 12, 9), 33.5)])

    def test_moments_weight_by_level_and_interpolate(self):
        ys = [10.0 + 0.5 * i for i in range(200)]     # +0.5 a day, every level
        m, v = ff.moments(ys, 40.0, 4, bw=10.0)
        self.assertAlmostEqual(m, 2.0)
        self.assertAlmostEqual(v, 0.0, places=9)
        m, v = ff.moments(ys, 40.0, 2.5, bw=10.0)
        self.assertAlmostEqual(m, 1.25)
        self.assertEqual(ff.moments(ys, 40.0, 0.0), (0.0, 0.0))
        self.assertAlmostEqual(ff.moments(ys, 40.0, 0.4, bw=10.0)[0], 0.2)
        # a level the history never came near: no fair (the market reads an err)
        with self.assertRaises(ValueError):
            ff.moments([50.0] * 100, 5.0, 3, bw=2.0)
        # two regimes: days near the level win
        ys2 = [80.0 + 10.0 * (i % 2) if i < 200 else 20.0 + 2.0 * (i % 2) for i in range(400)]
        v_lo = ff.moments(ys2, 21.0, 1, bw=5.0)[1]
        v_hi = ff.moments(ys2, 85.0, 1, bw=5.0)[1]
        self.assertAlmostEqual(v_lo, 4.0, places=3)        # +/-2 a day near 21
        self.assertGreater(v_hi, 90.0)                       # +/-10 a day near 85

    def test_horizon_in_trading_days(self):
        d18 = date(2026, 12, 18)
        self.assertAlmostEqual(ff.trading_days_to(_et(2026, 12, 15, 7), d18), 4.0)
        self.assertAlmostEqual(ff.trading_days_to(_et(2026, 12, 15, 12, 45), d18), 3.5)
        self.assertAlmostEqual(ff.trading_days_to(_et(2026, 12, 15, 17), d18), 3.0)
        self.assertAlmostEqual(ff.trading_days_to(_et(2026, 12, 19, 12), date(2026, 12, 24)), 4.0)
        # Christmas is no trading day; Dec 24 closes at 13:00
        self.assertAlmostEqual(ff.trading_days_to(_et(2026, 12, 24, 20), date(2026, 12, 31)), 4.0)
        self.assertAlmostEqual(ff.trading_days_to(_et(2026, 12, 24, 10), date(2026, 12, 31)),
                               4.0 + 3.0 / 3.5)

    def test_hold_windows(self):
        h = ff.hold_reason
        self.assertIn("08:30 data", h(_et(2026, 12, 15, 8, 30)))
        self.assertIn("the open", h(_et(2026, 12, 15, 9, 35)))
        self.assertIsNone(h(_et(2026, 12, 15, 9, 40)))
        self.assertIsNone(h(_et(2026, 12, 15, 12)))
        self.assertIn("evening input updates", h(_et(2026, 12, 15, 15, 55)))
        self.assertIn("evening input updates", h(_et(2026, 12, 15, 20, 14)))
        self.assertIsNone(h(_et(2026, 12, 15, 20, 15)))
        self.assertIsNone(h(_et(2026, 12, 19, 16, 30)))        # a Saturday
        self.assertIsNone(h(_et(2026, 12, 25, 16, 30)))        # Christmas
        self.assertIn("12:55-20:15", h(_et(2026, 12, 24, 13, 30)))   # an early close
        self.assertIn("FOMC", h(_et(2026, 12, 9, 14, 0)))


class TestMarkets(unittest.TestCase):
    def test_print_day_and_rules(self):
        self.assertEqual(ff.ticker_print_day("KXFEAR-26DEC18"), date(2026, 12, 18))
        self.assertEqual(ff.ticker_print_day("KXFEAR-27JAN08"), date(2027, 1, 8))
        self.assertIsNone(ff.ticker_print_day("KXFEAR-26XYZ18"))
        self.assertIsNone(ff.ticker_print_day("KXFEAR-26FEB30"))
        p = ff.rules_print("If the value at 4:00 PM ET on Jan 8, 2027 is Extreme Greed, then ...")
        self.assertEqual(p, datetime(2027, 1, 8, 16, 0, tzinfo=ET))
        self.assertEqual(ff.rules_print("at 1:00 PM ET on Dec 24, 2026"),
                         datetime(2026, 12, 24, 13, 0, tzinfo=ET))
        self.assertIsNone(ff.rules_print("no date here"))

    def test_market_spec(self):
        s = ff.market_spec(MARKETS[1])
        self.assertEqual((s["event"], s["bucket"]), ("KXFEAR-26DEC31", 0))
        self.assertEqual(s["print_ts"], datetime(2026, 12, 31, 16, tzinfo=ET).timestamp())
        # the bucket from Kalshi's Value, the ticker's suffix as the fallback
        m = dict(MARKETS[4], custom_strike={})
        self.assertEqual(ff.market_spec(m)["bucket"], 3)
        m = dict(MARKETS[4], custom_strike={}, ticker="KXFEAR-26DEC31-ODD")
        self.assertIn("bucket unread", ff.market_spec(m)["err"])
        # a ticker date the rules contradict: not priced
        m = dict(MARKETS[1], rules_primary="If the value at 4:00 PM ET on Jan 7, 2027 is ...")
        self.assertIn("vs rules", ff.market_spec(m)["err"])
        # no time in the rules: 16:00 ET on the ticker date
        m = dict(MARKETS[1], rules_primary="")
        self.assertEqual(ff.market_spec(m)["print_ts"],
                         datetime(2026, 12, 31, 16, tzinfo=ET).timestamp())


class TestWatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.fk = Fakes(_et(2026, 12, 15, 12).timestamp())
        self.w = ff.FearWatch(self.fk.get_json, cnn_get=self.fk.cnn_get, post=self.fk.post,
                              record_dir=os.path.join(self.tmp, "rec"), clock=self.fk.clock)

    def test_a_read_prices_every_open_market(self):
        snap = self.w.refresh()
        self.assertEqual((snap["hold"], snap["hold_kind"], snap["errors"]), ("", "", []))
        mk = snap["markets"]
        self.assertEqual(len(mk), 6)
        far = [mk[f"KXFEAR-26DEC31-{s}"] for s in ("XFEAR", "FEAR", "NEUT", "GREE", "XGREE")]
        self.assertAlmostEqual(sum(e["p"] for e in far), 1.0, places=3)
        self.assertTrue(all(e["why"] == "" for e in far))
        self.assertAlmostEqual(far[0]["h"], 11 + 4 / 6.5, places=3)
        self.assertEqual(far[0]["center"], 23.8)            # the perp has not moved
        # the settling week is priced (the scorecard scores it) and stood aside
        near = mk["KXFEAR-26DEC18-XFEAR"]
        self.assertIn("p", near)
        self.assertIn("the settling week", near["why"])
        # 5 days before the Friday print: the Sunday before, 16:00 ET (Jack 2026-12-15)
        self.assertEqual(near["cutoff_ts"], datetime(2026, 12, 13, 16, tzinfo=ET).timestamp())
        self.assertEqual(ff.CUTOFF_DAYS, 5.0)
        # the scorecard's reader takes the file's markets -> ticker -> p
        import imm_fair_marks
        path = os.path.join(self.tmp, "fear_fair.json")
        ff.write_status(path, snap)
        with open(path, encoding="utf-8") as f:
            ext = imm_fair_marks.extract(json.load(f))
        self.assertEqual(set(ext), set(mk))
        self.assertEqual(imm_fair_marks.family_of_file(path), "fear")

    def test_the_perp_moves_the_center_then_holds(self):
        self.fk.perp = 7000.0 * math.exp(0.004)              # +0.40% since CNN's S&P read
        snap = self.w.refresh()
        self.assertEqual(snap["hold"], "")
        e = snap["markets"]["KXFEAR-26DEC31-XFEAR"]
        self.assertAlmostEqual(e["center"], 23.8 + 2.6 * 0.4, places=2)
        self.assertAlmostEqual(snap["perp"]["move_pct"], 0.4, places=3)
        self.fk.now += 400                                   # past the jump window
        self.fk.perp = 7000.0 * math.exp(-0.0101)            # -1.01%: CNN's score is behind
        snap = self.w.refresh()
        self.assertEqual(snap["hold_kind"], "perp_move")
        self.assertIn("since CNN's S&P read", snap["hold"])

    def test_jump_hold(self):
        self.w.refresh()
        self.fk.now += 60
        self.fk.perp = 7000.0 * math.exp(0.0036)             # 0.36% inside 5 min
        snap = self.w.refresh()
        self.assertEqual(snap["hold_kind"], "jump")
        self.assertGreater(snap["hold_until"], self.fk.now)
        self.fk.now += ff.JUMP_HOLD_SECS + ff.JUMP_WINDOW_SECS + 1
        self.fk.ref = self.fk.perp                           # CNN has caught up
        self.w.candle_at = 0.0
        snap = self.w.refresh()
        self.assertEqual(snap["hold_kind"], "")

    def test_cnn_down_fails_closed_after_five_minutes(self):
        self.w.refresh()
        self.fk.cnn_fail = True
        self.fk.now += 120
        snap = self.w.refresh()
        self.assertEqual(snap["hold"], "")                   # one missed read: still fresh
        self.assertTrue(any(x.startswith("cnn:") for x in snap["errors"]))
        self.fk.now += ff.CNN_MAX_AGE_S
        snap = self.w.refresh()
        self.assertEqual(snap["hold_kind"], "cnn")
        # never read at all
        w2 = ff.FearWatch(self.fk.get_json, cnn_get=self.fk.cnn_get, post=self.fk.post,
                          clock=self.fk.clock)
        snap = w2.refresh()
        self.assertEqual(snap["hold"], "no CNN read yet")
        self.assertEqual(snap["markets"]["KXFEAR-26DEC31-XFEAR"]["err"], "no CNN read")

    def test_no_perp_at_cnns_read(self):
        self.fk.cnn_live = _live(sp_ts=_ms(_et(2026, 12, 1, 16, 53)))   # older than the candles
        snap = self.w.refresh()
        self.assertEqual(snap["hold_kind"], "no_ref")

    def test_a_printed_market_is_not_priced(self):
        self.fk.now = _et(2026, 12, 31, 16, 1).timestamp()
        snap = self.w.refresh()
        self.assertEqual(snap["markets"]["KXFEAR-26DEC31-XFEAR"]["err"], "printed")

    def test_recorder_logs_changes_and_a_heartbeat(self):
        self.w.refresh()
        rec = os.path.join(self.tmp, "rec", "fear_2026-12-15.jsonl")
        with open(rec, encoding="utf-8") as f:
            rows = [json.loads(x) for x in f]
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["score"], r["previous_close"], r["perp"], r["changed"]),
                         (23.8, 23.94, 7000.0, True))
        self.assertEqual(r["comp"]["junk_bond_demand"][0], 5.4)
        self.fk.now += 61                                    # a new read, nothing changed
        self.w.refresh()
        self.fk.now += 61
        self.fk.cnn_live = _live(vix=55.0)                   # an input moved
        self.w.refresh()
        self.fk.now += ff.RECORD_HEARTBEAT_SECS + 1          # the heartbeat
        self.w.refresh()
        with open(rec, encoding="utf-8") as f:
            rows = [json.loads(x) for x in f]
        self.assertEqual([r["changed"] for r in rows], [True, True, False])
        self.assertEqual(rows[1]["comp"]["market_volatility_vix"][0], 55.0)

    def test_reads_are_paced(self):
        self.w.refresh()
        self.fk.now += 30
        self.w.refresh()
        kinds = [c for c in self.fk.calls]
        self.assertEqual(sum(1 for c in kinds if c == ("kalshi", "/markets")), 1)
        self.assertEqual(sum(1 for c in kinds if c == ("cnn", ff.HIST_START)), 1)
        self.assertEqual(sum(1 for c in kinds if c[0] == "cnn" and c[1] != ff.HIST_START), 1)
        self.fk.now += 31
        self.w.refresh()
        self.assertEqual(sum(1 for c in self.fk.calls if c[0] == "cnn" and c[1] != ff.HIST_START), 2)
        # the live read asks for the last week only (~3 KB), the history once
        self.assertIn(("cnn", "2026-12-08"), self.fk.calls)


if __name__ == "__main__":
    unittest.main()
