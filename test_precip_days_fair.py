"""precip_days_fair: the weekday-precipitation count writer (2026-11-29)."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import precip_days_fair as pdf

# never the live run-logs (the 2026-11-29 rule, imm_test_sandbox's for the bot's
# modules): this module's cache and fair file point at a scratch folder at import
_TMP = tempfile.mkdtemp(prefix="precip_days_test_")
pdf.HIST_DIR = os.path.join(_TMP, "hist")
pdf.PRECIP_DAYS_FILE = os.path.join(_TMP, "precip_days_fair.json")
_patches = []


def setUpModule():
    # THE BLEND FROM NOAA (2026-12-16): no test reads NOAA unless it passes its own
    p = mock.patch.object(pdf, "fetch_nbe_noaa", side_effect=RuntimeError("no network in tests"))
    p.start()
    _patches.append(p)


def tearDownModule():
    while _patches:
        _patches.pop().stop()

RULES = ("If Each Yes contract pays according to a Directional linear payout from $0.00 at 7 "
         "qualifying days to $1.00 at 22 days, capped at $0.00–$1.00 and rounded down once "
         "to $0.01 based on the number of qualifying weekdays (between December 1, 2026 and "
         "June 1, 2027, inclusive). A date qualifies when the precipitation recorded at the "
         "designated station for West Palm Beach (President Donald J. Trump International "
         "Airport, KDJT) from 9 AM to 5 PM local time is above 0.01 inches. Each No contract "
         "pays $1.00 minus the Yes payout. Then the market resolves to Yes.")
T = "KXPRECIPDAYSWEEKDAYS-01DEC26-01JUN27-WPB"


def market(ticker=T, rules=RULES, floor="7", cap="22"):
    return {"ticker": ticker, "event_ticker": ticker.rsplit("-", 1)[0], "rules_primary": rules,
            "custom_strike": {"scalar_floor": floor, "scalar_cap": cap}}


def spec(**kw):
    s, why = pdf.parse_market(market())
    assert s is not None, why
    s.update(kw)
    return s


class TestParse(unittest.TestCase):
    def test_the_contract(self):
        s, why = pdf.parse_market(market())
        self.assertEqual(why, "")
        self.assertEqual((s["floor"], s["cap"], s["y0"], s["y1"]), (7.0, 22.0, 0.0, 1.0))
        self.assertEqual((s["start"], s["end"]), ("2026-12-01", "2027-06-01"))
        self.assertEqual((s["station"], s["iem"], s["tz"]), ("KDJT", "DJT", "America/New_York"))
        self.assertEqual((s["h0"], s["h1"], s["thr"]), (9, 17, 0.01))

    def test_rejections(self):
        self.assertIn("custom strike", pdf.parse_market(market(cap="23"))[1])
        self.assertIn("station KXYZ is not on file", pdf.parse_market(market(rules=RULES.replace("KDJT", "KXYZ")))[1])
        self.assertIn("not a", pdf.parse_market(market(rules="Will it rain?"))[1])

    def test_every_station_has_a_zone(self):
        import pytz
        for icao, (iem, tz) in pdf.STATIONS.items():
            pytz.timezone(tz)
            self.assertEqual(len(iem), 3, icao)

    def test_payout_is_linear_capped_and_rounded_down(self):
        s = spec()
        self.assertEqual(pdf.payout(s, 7), 0.0)
        self.assertEqual(pdf.payout(s, 3), 0.0)
        self.assertEqual(pdf.payout(s, 22), 1.0)
        self.assertEqual(pdf.payout(s, 30), 1.0)
        self.assertEqual(pdf.payout(s, 14.5), 0.5)
        self.assertEqual(pdf.payout(s, 8), 0.06)        # 1/15 = 0.0667, down to the cent
        self.assertEqual(pdf.payout(s, 10), 0.2)


def rows_text(rows):
    return "station,valid,p01i\n" + "".join(f"DJT,{t:%Y-%m-%d %H:%M},{v}\n" for t, v in rows)


class TestMeasure(unittest.TestCase):
    def test_the_window_takes_the_readings_after_9_through_5(self):
        d = datetime(2026, 12, 2)
        rows = [(d.replace(hour=8, minute=53), "0.50"), (d.replace(hour=9, minute=0), "0.50"),
                (d.replace(hour=17, minute=53), "0.50")]
        rows += [(d.replace(hour=h, minute=53), "0.00") for h in range(9, 17)]
        sums = pdf.day_sums(pdf.parse_hourly(rows_text(rows)), 9, 17)
        self.assertEqual(sums[d.date()], (0.0, 8, 0))
        rows.append((d.replace(hour=12, minute=53), "T"))           # a trace: 0
        rows.append((d.replace(hour=14, minute=53), "0.01"))
        sums = pdf.day_sums(pdf.parse_hourly(rows_text(rows)), 9, 17)
        self.assertEqual(sums[d.date()][0], 0.01)
        self.assertEqual(pdf.day_state(sums[d.date()]), 0)          # 0.01 is not above 0.01
        rows.append((d.replace(hour=15, minute=53), "0.01"))
        sums = pdf.day_sums(pdf.parse_hourly(rows_text(rows)), 9, 17)
        self.assertEqual(pdf.day_state(sums[d.date()]), 1)          # 0.02

    def test_a_top_of_the_hour_reporter_and_missing_hours(self):
        d = datetime(2026, 12, 2)
        rows = [(d.replace(hour=h), "0.00") for h in range(10, 18)]    # 10:00 .. 17:00
        sums = pdf.day_sums(pdf.parse_hourly(rows_text(rows)), 9, 17)
        self.assertEqual(sums[d.date()], (0.0, 8, 0))
        rows = [(d.replace(hour=h, minute=53), "0.00") for h in range(9, 16)]    # 16:53 missing
        sums = pdf.day_sums(pdf.parse_hourly(rows_text(rows)), 9, 17)
        self.assertEqual(sums[d.date()], (0.0, 7, 1))
        self.assertIsNone(pdf.day_state(sums[d.date()]))             # dry so far: uncertain
        rows.append((d.replace(hour=11, minute=53), "0.05"))         # a later correction wins
        sums = pdf.day_sums(pdf.parse_hourly(rows_text(rows)), 9, 17)
        self.assertEqual(pdf.day_state(sums[d.date()]), 1)           # wet whatever is missing
        self.assertIsNone(pdf.day_state(None))

    def test_observed_counts_the_closed_windows(self):
        s = spec()
        sums = {date(2026, 12, 1): (0.05, 8, 0), date(2026, 12, 2): (0.0, 8, 0),
                date(2026, 12, 3): (0.03, 5, 0)}
        o = pdf.observed_from_sums(s, sums, datetime(2026, 12, 3, 13, 53))
        self.assertEqual((o["counted"], o["through"], o["next"], o["today_hit"]),
                         (1, "2026-12-02", "2026-12-03", True))
        o = pdf.observed_from_sums(s, sums, datetime(2026, 12, 3, 16, 53))
        self.assertEqual((o["counted"], o["through"], o["next"]), (2, "2026-12-03", "2026-12-04"))
        # the weekend is skipped: Friday Dec 4 counted -> Monday Dec 7 next
        sums[date(2026, 12, 4)] = (0.0, 8, 0)
        o = pdf.observed_from_sums(s, sums, datetime(2026, 12, 6, 12, 53))
        self.assertEqual((o["counted"], o["next"]), (2, "2026-12-07"))
        # an uncertain weekday is counted apart
        sums[date(2026, 12, 2)] = (0.0, 6, 2)
        o = pdf.observed_from_sums(s, sums, datetime(2026, 12, 6, 12, 53))
        self.assertEqual((o["counted"], o["uncertain"]), (2, 1))
        self.assertEqual(o["uncertain_days"], ["2026-12-02"])
        # DAILY RESOLVE: a dry official day settles it; a wet or missing one does not
        o = pdf.observed_from_sums(s, sums, datetime(2026, 12, 6, 12, 53), {"2026-12-02": 0.01})
        self.assertEqual((o["counted"], o["uncertain"], o["resolved"]), (2, 0, 1))
        o = pdf.observed_from_sums(s, sums, datetime(2026, 12, 6, 12, 53), {"2026-12-02": 0.25})
        self.assertEqual((o["uncertain"], o["resolved"]), (1, 0))
        o = pdf.observed_from_sums(s, sums, datetime(2026, 12, 6, 12, 53), {"2026-12-02": None})
        self.assertEqual(o["uncertain"], 1)
        # a weekday already wet stays wet whatever its daily says
        o = pdf.observed_from_sums(s, sums, datetime(2026, 12, 6, 12, 53), {"2026-12-01": 0.0})
        self.assertEqual(o["counted"], 2)

    def test_parse_pcpn(self):
        self.assertEqual([pdf.parse_pcpn(v) for v in ("T", "0.00", "0.25", "M", "S", "0.10A", None)],
                         [0.0, 0.0, 0.25, None, None, None, None])


def hist_of(seasons, wet_weekday=1, uncertain=0):
    """{season: states}: every `wet_weekday` (0 Monday) wet, the first
    `uncertain` weekdays of a season uncertain."""
    out = {}
    for season in seasons:
        a, b = pdf.season_bounds(date(2026, 12, 1), date(2027, 6, 1), season)
        st = {}
        for k, d in enumerate(pdf.weekdays(a, b)):
            st[d.isoformat()] = None if k < uncertain else int(d.weekday() == wet_weekday)
        out[season] = st
    return out


class TestClimatology(unittest.TestCase):
    def test_rest_counts_scale_and_drop(self):
        s = spec()
        h = hist_of(range(2010, 2026))
        rc = pdf.rest_counts(s, h, date(2026, 12, 1), seasons=15)
        self.assertEqual([y for y, _ in rc], list(range(2025, 2010, -1)))
        n_now = len(pdf.weekdays(date(2026, 12, 1), date(2027, 6, 1)))
        for y, c in rc:
            a, b = pdf.season_bounds(date(2026, 12, 1), date(2027, 6, 1), y)
            q = sum(1 for d in pdf.weekdays(a, b) if d.weekday() == 1)
            self.assertAlmostEqual(c, q * n_now / len(pdf.weekdays(a, b)))
        # the rest from March on
        rc = pdf.rest_counts(s, h, date(2027, 3, 1), seasons=3)
        self.assertEqual(len(rc), 3)
        self.assertTrue(all(10 <= c <= 15 for _, c in rc), rc)
        # a season past MAX_UNCERTAIN_DAYS is dropped, not replaced
        h[2025] = hist_of([2025], uncertain=pdf.MAX_UNCERTAIN_DAYS + 1)[2025]
        rc = pdf.rest_counts(s, h, date(2026, 12, 1), seasons=3)
        self.assertEqual([y for y, _ in rc], [2024, 2023])
        # past the window: nothing left
        self.assertEqual({c for _, c in pdf.rest_counts(s, h, date(2027, 6, 2), seasons=3)}, {0.0})


class TestDailyResolve(unittest.TestCase):
    def test_a_dry_official_day_settles_an_uncertain_weekday(self):
        st = {"2010-12-01": None, "2010-12-02": None, "2010-12-03": 1, "2010-12-06": None, "2010-12-07": 0}
        daily = {"2010-12-01": 0.0, "2010-12-02": 0.4, "2010-12-03": 0.0, "2010-12-07": 0.9}
        out = pdf.resolve_states(st, daily)
        self.assertEqual(out, {"2010-12-01": 0, "2010-12-02": None, "2010-12-03": 1,
                               "2010-12-06": None, "2010-12-07": 0})
        self.assertEqual(st["2010-12-01"], None)                 # the input is left alone

    def test_station_daily_is_read_once_and_kept(self):
        d = tempfile.mkdtemp()
        calls = []

        def daily(icao, d0, d1):
            calls.append((icao, d0, d1))
            return {"2025-12-01": 0.1}
        with mock.patch.object(pdf, "HIST_DIR", d):
            got = pdf.station_daily("KSEA", date(2026, 6, 1), daily=daily, now_ts=1000.0)
            self.assertEqual(got, {"2025-12-01": 0.1})
            pdf.station_daily("KSEA", date(2026, 6, 1), daily=daily, now_ts=2000.0)
            self.assertEqual(len(calls), 1)
            # a later season end, or past the TTL, reads again
            pdf.station_daily("KSEA", date(2027, 6, 1), daily=daily, now_ts=3000.0)
            pdf.station_daily("KSEA", date(2027, 6, 1), daily=daily,
                              now_ts=3000.0 + pdf.DAILY_HIST_TTL_DAYS * 86400 + 1)
            self.assertEqual(len(calls), 3)
            # a failed read: {} and nothing cached over the good file
            def bad(*a):
                raise RuntimeError("down")
            self.assertEqual(pdf.station_daily("KBOS", date(2027, 6, 1), daily=bad, now_ts=1.0), {})


class TestForecast(unittest.TestCase):
    def test_window_p_raw_needs_the_whole_window(self):
        ws = datetime(2026, 12, 2, 14, tzinfo=timezone.utc)
        we = datetime(2026, 12, 2, 22, tzinfo=timezone.utc)
        per = [(datetime(2026, 12, 3, 0, tzinfo=timezone.utc), 0.5)]
        self.assertAlmostEqual(pdf.window_p_raw(per, ws, we), 1 - 0.5 ** (8 / 12))
        self.assertIsNone(pdf.window_p_raw(per, ws - timedelta(hours=4), we))
        per.append((datetime(2026, 12, 2, 12, tzinfo=timezone.utc), 0.2))
        p = pdf.window_p_raw(per, ws - timedelta(hours=4), we)
        self.assertAlmostEqual(p, 1 - (0.8 ** (2 / 12)) * (0.5 ** (10 / 12)))   # 10-12Z, 12-22Z

    def test_recalibrate_and_the_horizon(self):
        table = [(24.0, 0.0, 1.0), (72.0, -0.5, 0.8)]
        self.assertAlmostEqual(pdf.recalibrate(0.3, 10.0, table), 0.3, places=6)
        self.assertLess(pdf.recalibrate(0.3, 30.0, table), 0.3)
        self.assertIsNone(pdf.recalibrate(0.3, 80.0, table))
        self.assertIsNone(pdf.recalibrate(0.3, 1.0, []))

    def test_the_shipped_table_reaches_eleven_days(self):
        # Jack 2026-11-30: "Yes extend it to 11" -- the NBE's days 6-11 beat the
        # climatology in both folds (precip_days_backtest --calibrate)
        his = [hi for hi, _a, _b in pdf.FORECAST_RECAL]
        self.assertEqual(his, sorted(his))
        self.assertEqual(his[-1], 270.0)
        self.assertEqual(pdf.FORECAST_MAX_LEAD_H, his[-1])
        self.assertEqual(pdf.FORECAST_RECAL[:5], [
            (24.0, -0.2811, 1.2752), (48.0, -0.7383, 1.2323), (72.0, -0.2195, 1.2407),
            (96.0, -0.6498, 1.1107), (132.0, -0.3422, 1.0782)])       # the 11/29 rows, unchanged
        for lead in (140.0, 200.0, 255.0):
            self.assertIsNotNone(pdf.recalibrate(0.3, lead))
        self.assertIsNone(pdf.recalibrate(0.3, 270.0))
        # a 01Z run whose periods reach Dec 12 prices the weekdays to Dec 11
        s = spec()
        rt = datetime(2026, 12, 1, 1, tzinfo=timezone.utc)
        per = [(datetime(2026, 12, 1, 12, tzinfo=timezone.utc) + timedelta(hours=12 * k), 0.4)
               for k in range(22)]
        fc = pdf.forecast_days(s, date(2026, 12, 1), rt, per, rt)
        self.assertEqual(fc[-1][0], date(2026, 12, 11))
        self.assertEqual(len(fc), 9)                       # Dec 1-4, 7-11
        self.assertGreater(fc[-1][2], 132.0)

    def test_forecast_days_stop_at_the_runs_reach(self):
        s = spec()
        rt = datetime(2026, 12, 1, 1, tzinfo=timezone.utc)
        per = [(datetime(2026, 12, d, h, tzinfo=timezone.utc), 0.4)
               for d in range(1, 5) for h in (0, 12)]
        table = [(200.0, 0.0, 1.0)]
        fc = pdf.forecast_days(s, date(2026, 12, 1), rt, per, rt, table)
        # Dec 1-3 covered (their 14-22Z windows end by the Dec 4 00Z period); Dec 4 not
        self.assertEqual([d.isoformat() for d, _p, _l in fc], ["2026-12-01", "2026-12-02", "2026-12-03"])
        self.assertAlmostEqual(fc[0][2], 13.0)            # 14Z - 01Z
        self.assertEqual(pdf.forecast_days(s, date(2026, 12, 1), None, per, rt, table), [])

    def test_poisson_binomial_and_the_expected_payout(self):
        d = pdf.poisson_binomial([0.5, 0.5])
        self.assertEqual(d, [0.25, 0.5, 0.25])
        s = spec(floor=0.0, cap=10.0)
        f = pdf.fair_payout(s, 2, [], [5.0, 5.0])
        self.assertEqual((f["p"], f["mean_n"]), (0.7, 7.0))
        f = pdf.fair_payout(s, 2, [1.0], [5.0, 7.0])
        self.assertEqual(f["p"], 0.9)                     # 8 and 10 days


class TestMarketFair(unittest.TestCase):
    NOW = datetime(2026, 12, 2, 3, tzinfo=timezone.utc)

    def _per(self, rt, p=0.3):
        return [(rt + timedelta(hours=12 * k), p) for k in range(1, 15)]

    def test_fails_closed(self):
        s = spec()
        h = hist_of(range(2010, 2026))
        obs = {"counted": 1, "uncertain": 0, "next": "2026-12-02", "through": "2026-12-01"}
        rt = self.NOW - timedelta(hours=2)
        table = [(132.0, 0.0, 1.0)]
        row, why = pdf.market_fair(s, h, obs, rt, self._per(rt), self.NOW, table=table)
        self.assertEqual(why, "")
        self.assertEqual(row["counted"], 1)
        self.assertGreaterEqual(len(row["forecast"]), 3)
        self.assertEqual(row["clim_seasons"], min(pdf.CLIM_SEASONS, 16))
        self.assertIn("no NBE run", pdf.market_fair(s, h, obs, None, [], self.NOW)[1])
        old = self.NOW - timedelta(hours=pdf.NBE_MAX_AGE_HOURS + 1)
        self.assertIn("old", pdf.market_fair(s, h, obs, old, self._per(old), self.NOW, table=table)[1])
        self.assertIn("uncertain", pdf.market_fair(
            s, h, dict(obs, uncertain=pdf.MAX_OPEN_UNCERTAIN + 1), rt, self._per(rt), self.NOW,
            table=table)[1])
        self.assertIn("seasons of history", pdf.market_fair(
            s, hist_of(range(2020, 2026)), obs, rt, self._per(rt), self.NOW, table=table)[1])

    def test_the_forecast_moves_the_fair_and_an_already_wet_day_counts(self):
        s = spec(floor=20.0, cap=40.0)          # ~26 expected: inside the range
        h = hist_of(range(2010, 2026))
        obs = {"counted": 1, "uncertain": 0, "next": "2026-12-02", "through": "2026-12-01"}
        rt = self.NOW - timedelta(hours=2)
        table = [(132.0, 0.0, 1.0)]
        dry = pdf.market_fair(s, h, obs, rt, self._per(rt, 0.01), self.NOW, table=table)[0]
        wet = pdf.market_fair(s, h, obs, rt, self._per(rt, 0.99), self.NOW, table=table)[0]
        self.assertGreater(wet["mean_n"], dry["mean_n"] + 2)
        self.assertGreater(wet["p"], dry["p"])
        hit = pdf.market_fair(s, h, dict(obs, today_hit=True), rt, self._per(rt, 0.01),
                              self.NOW, table=table)[0]
        self.assertEqual(hit["forecast"][0][1], 1.0)
        # the climatology alone when the run reaches no weekday
        none = pdf.market_fair(s, h, obs, rt, self._per(rt), self.NOW, table=[])[0]
        self.assertEqual((none["forecast"], none["rest_from"]), ([], "2026-12-02"))


def daily_record(en_rate=0.3, rate=0.2, first=1980, last=2025):
    """{ISO: inches}: every season's weekdays wet (0.10 in) at `rate`, a strong
    El Nino season's at `en_rate` -- the k-th weekday of a season wet when
    k mod 10 < 10 x the rate."""
    out = {}
    for season in range(first, last + 1):
        a, b = pdf.season_bounds(date(2026, 12, 1), date(2027, 6, 1), season)
        r = en_rate if season in pdf.ENSO_SEASONS else rate
        for k, d in enumerate(pdf.weekdays(a, b)):
            out[d.isoformat()] = 0.10 if (k % 10) < round(10 * r) else 0.0
    return out


class TestElNinoTilt(unittest.TestCase):
    def test_the_factor_its_half_strength_and_the_held_out_season(self):
        s = spec()
        dl = daily_record()
        t = pdf.enso_factor(s, dl, date(2026, 12, 1))
        self.assertAlmostEqual(t["raw"], 0.3 / (0.2 * 40 / 46 + 0.3 * 6 / 46), places=2)
        self.assertAlmostEqual(t["factor"], 1 + pdf.ENSO_SHRINK * (t["raw"] - 1), places=3)   # each rounded
        self.assertEqual((t["en"], t["seasons"]), (6, 46))
        # the backtest's held-out season leaves the record
        self.assertEqual(pdf.enso_factor(s, dl, date(2026, 12, 1), exclude=(2015,))["en"], 5)
        # too few El Nino seasons on record: none
        short = daily_record(first=2010)                  # 2015, 2023 only
        self.assertIsNone(pdf.enso_factor(s, short, date(2026, 12, 1)))
        # past the window: none
        self.assertIsNone(pdf.enso_factor(s, dl, date(2027, 6, 2)))
        # a season with too many missing days drops out
        holey = dict(dl)
        a, b = pdf.season_bounds(date(2026, 12, 1), date(2027, 6, 1), 1990)
        for d in pdf.weekdays(a, b)[:pdf.ENSO_MAX_MISSING + 1]:
            holey[d.isoformat()] = None
        self.assertEqual(pdf.enso_factor(s, holey, date(2026, 12, 1))["seasons"], 45)

    def test_the_fair_takes_the_tilt_in_a_named_season_only(self):
        s = spec(floor=20.0, cap=40.0)
        h = hist_of(range(2012, 2026))
        obs = {"counted": 0, "uncertain": 0, "next": "2026-12-01", "through": None}
        now = datetime(2026, 11, 30, tzinfo=timezone.utc)
        base = pdf.market_fair(s, h, obs, None, [], now, require_nbe=False)[0]
        wet = pdf.market_fair(s, h, obs, None, [], now, require_nbe=False,
                              daily_long=daily_record())[0]
        self.assertGreater(wet["enso_factor"], 1.0)
        self.assertGreater(wet["mean_n"], base["mean_n"])
        self.assertGreater(wet["p"], base["p"])
        self.assertIsNone(base["enso_factor"])
        with mock.patch.object(pdf, "ENSO_ON_SEASONS", ()):
            off = pdf.market_fair(s, h, obs, None, [], now, require_nbe=False,
                                  daily_long=daily_record())[0]
        self.assertEqual((off["enso_factor"], off["p"]), (None, base["p"]))


class TestPriorOff(unittest.TestCase):
    def test_the_shipped_prior_is_off(self):
        """Jack 2026-11-30: "Yes, turn it off" -- The Weather Company's hourly
        readings are this measure, and Portland's range rests on bad 2008-10
        readings."""
        self.assertEqual(pdf.PRIOR_W0, 1.0)
        self.assertEqual(pdf.prior_weight(0.0), 1.0)
        h = hist_of(range(2012, 2026))
        s = spec(floor=20.0, cap=40.0)                       # middle 30, ~26 rainy
        obs0 = {"counted": 0, "uncertain": 0, "next": "2026-12-01", "through": None}
        row = pdf.market_fair(s, h, obs0, None, [], datetime(2026, 11, 30, tzinfo=timezone.utc),
                              require_nbe=False)[0]
        self.assertGreater(row["prior_k"], 1.0)              # still reported
        self.assertEqual((row["prior_w"], row["p"]), (1.0, row["p_model"]))


class TestPrior(unittest.TestCase):
    """THE PRIOR's mechanism, switched on as it was 11/30 (PRIOR_W0 0.5)."""

    def setUp(self):
        p = mock.patch.object(pdf, "PRIOR_W0", 0.5)
        p.start()
        self.addCleanup(p.stop)

    def test_the_weight_rises_to_the_model_by_a_third_of_the_season(self):
        self.assertEqual(pdf.prior_weight(0.0), pdf.PRIOR_W0)
        self.assertAlmostEqual(pdf.prior_weight(pdf.PRIOR_FULL_AT / 2), (1 + pdf.PRIOR_W0) / 2)
        self.assertEqual(pdf.prior_weight(pdf.PRIOR_FULL_AT), 1.0)
        self.assertEqual(pdf.prior_weight(0.9), 1.0)

    def _clim(self, s, h):
        full = pdf.rest_counts(s, h, date.fromisoformat(s["start"]))
        return sum(r for _s, r in full) / len(full)

    def test_the_prior_moves_the_rests_level_only(self):
        s = spec(floor=20.0, cap=40.0)                       # middle 30
        h = hist_of(range(2012, 2026))                       # ~26 rainy weekdays a season
        c = self._clim(s, h)
        self.assertAlmostEqual(pdf.prior_k(s, h), 30.0 / c, places=6)
        obs0 = {"counted": 0, "uncertain": 0, "next": "2026-12-01", "through": None}
        row, why = pdf.market_fair(s, h, obs0, None, [], datetime(2026, 11, 30, tzinfo=timezone.utc),
                                   require_nbe=False)
        self.assertEqual(why, "")
        self.assertEqual(row["prior_w"], pdf.PRIOR_W0)
        level = pdf.PRIOR_W0 + (1 - pdf.PRIOR_W0) * 30.0 / c
        rest = [r for _s, r in pdf.rest_counts(s, h, date(2026, 12, 1))]
        self.assertEqual(row["p"], pdf.fair_payout(s, 0, [], [r * level for r in rest])["p"])
        self.assertEqual(row["p_model"], pdf.fair_payout(s, 0, [], rest)["p"])
        self.assertGreater(row["p"], row["p_model"])         # pulled toward the middle
        self.assertAlmostEqual(row["mean_n"], c * level, places=1)
        # the counted weekdays are not blended: 5 wet in the first week
        obs = {"counted": 5, "uncertain": 0, "next": "2026-12-08", "through": "2026-12-07"}
        row, why = pdf.market_fair(s, h, obs, None, [], datetime(2026, 12, 8, tzinfo=timezone.utc),
                                   require_nbe=False)
        w = pdf.prior_weight(5 / 131)
        rest = [r for _s, r in pdf.rest_counts(s, h, date(2026, 12, 8))]
        self.assertEqual(row["p"], pdf.fair_payout(
            s, 5, [], [r * (w + (1 - w) * 30.0 / c) for r in rest])["p"])
        old_blend = w * row["p_model"] + (1 - w) * 0.5
        self.assertGreater(abs(row["p"] - old_blend), 0.01)
        # a third of the way in: the model alone
        obs = {"counted": 9, "uncertain": 0, "next": "2027-02-15", "through": "2027-02-12"}
        row, why = pdf.market_fair(s, h, obs, None, [], datetime(2027, 2, 13, tzinfo=timezone.utc),
                                   require_nbe=False)
        self.assertEqual((row["prior_w"], row["p"]), (1.0, row["p_model"]))
        self.assertGreater(row["elapsed"], pdf.PRIOR_FULL_AT)

    def test_a_range_on_the_climatology_leaves_the_fair_and_the_tilt_whole(self):
        h = hist_of(range(2012, 2026))
        c = self._clim(spec(), h)
        s = spec(floor=c - 10.0, cap=c + 10.0)
        self.assertAlmostEqual(pdf.prior_k(s, h), 1.0, places=9)
        obs0 = {"counted": 0, "uncertain": 0, "next": "2026-12-01", "through": None}
        now = datetime(2026, 11, 30, tzinfo=timezone.utc)
        row = pdf.market_fair(s, h, obs0, None, [], now, require_nbe=False)[0]
        self.assertEqual(row["p"], row["p_model"])
        wet = pdf.market_fair(s, h, obs0, None, [], now, require_nbe=False,
                              daily_long=daily_record())[0]
        self.assertGreater(wet["enso_factor"], 1.0)
        self.assertEqual(wet["p"], wet["p_model"])           # the tilt is not shrunk
        self.assertAlmostEqual(wet["mean_n"], c * wet["enso_factor"], places=1)

    def test_k_is_clamped_and_needs_history(self):
        h = hist_of(range(2012, 2026))
        self.assertEqual(pdf.prior_k(spec(floor=60.0, cap=80.0), h), pdf.PRIOR_K_BOUNDS[1])
        self.assertEqual(pdf.prior_k(spec(floor=0.0, cap=4.0), h), pdf.PRIOR_K_BOUNDS[0])
        self.assertIsNone(pdf.prior_k(spec(), {}))
        dry = hist_of(range(2012, 2026), wet_weekday=9)       # never wet
        self.assertIsNone(pdf.prior_k(spec(), dry))
        obs0 = {"counted": 0, "uncertain": 0, "next": "2026-12-01", "through": None}
        row = pdf.market_fair(spec(floor=0.0, cap=4.0), dry, obs0, None, [],
                              datetime(2026, 11, 30, tzinfo=timezone.utc), require_nbe=False)[0]
        self.assertEqual((row["prior_k"], row["p"]), (None, row["p_model"]))


class TestWriteFile(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        for p in (mock.patch.object(pdf, "HIST_DIR", os.path.join(self.dir, "hist")),
                  mock.patch.object(pdf, "IEM_GAP_SECS", 0.0),
                  mock.patch.object(pdf, "FORECAST_RECAL", [(132.0, 0.0, 1.0)])):
            p.start()
            self.addCleanup(p.stop)
        self.calls = []
        self.drop = set()             # (date, hour) readings the station lost
        self.wet = {(1, 10)}          # (weekday, hour) readings of 0.05 in: Tuesday 10:53
        self.daily_calls = []
        self.daily_vals = {}

    def daily(self, icao, d0, d1):
        self.daily_calls.append((icao, d0, d1))
        return {k: v for k, v in self.daily_vals.items() if d0.isoformat() <= k <= d1.isoformat()}

    def fetch(self, iem, tz, d0, d1):
        """Every Tuesday 0.05 in at 10:53 (self.wet), else dry, hourly at :53."""
        self.calls.append((iem, d0, d1))
        rows = []
        d = datetime(d0.year, d0.month, d0.day)
        stop = datetime(d1.year, d1.month, d1.day, 23)
        while d <= stop:
            for h in range(24):
                t = d.replace(hour=h, minute=53)
                if t > self.last:
                    break
                if (t.date(), h) in self.drop:
                    continue
                rows.append((t, "0.05" if (t.weekday(), h) in self.wet else "0.00"))
            d += timedelta(days=1)
        return rows_text(rows)

    def nbe(self, icao):
        """A whole run (A WHOLE RUN): 21 periods, 12 hours apart."""
        rt = self.now - timedelta(hours=3)
        return rt, [(rt + timedelta(hours=12 * k), 0.2) for k in range(1, 22)]

    def test_end_to_end(self):
        self.now = datetime(2026, 12, 3, 23, 30, tzinfo=timezone.utc)     # Thu 18:30 ET
        self.last = datetime(2026, 12, 3, 17, 53)
        path = os.path.join(self.dir, "precip_days_fair.json")
        bad = market(ticker=T.replace("WPB", "XXX"), rules="Will it rain?")
        ok, miss = pdf.write_fair_file(path, now=self.now, markets_in={"KXPRECIPDAYSWEEKDAYS": [market(), bad]},
                                       fetch=self.fetch, nbe=self.nbe, daily=self.daily)
        self.assertEqual((ok, miss), (1, 1))
        with open(path, encoding="utf-8") as f:
            js = json.load(f)
        row = js["markets"][T]
        # Tue Dec 1 wet, Wed Dec 2 / Thu Dec 3 dry: 1 counted through Dec 3, Fri next
        self.assertEqual((row["counted"], row["through"], row["next"]), (1, "2026-12-03", "2026-12-04"))
        self.assertEqual((row["tz"], row["h0"], row["window"]), ("America/New_York", 9, ["2026-12-01", "2027-06-01"]))
        self.assertTrue(row["forecast"])
        self.assertEqual(row["clim_seasons"], min(pdf.CLIM_SEASONS, 2026 - pdf.FIRST_SEASON))
        # one Tuesday in five: ~26 of ~130 weekdays; the range's middle (14.5)
        # clamps THE PRIOR's k, reported, and the prior is off (11/30)
        self.assertEqual(row["prior_k"], pdf.PRIOR_K_BOUNDS[0])
        self.assertAlmostEqual(row["mean_n"], 26.2, delta=1.5)
        self.assertEqual(row["p"], row["p_model"])
        self.assertIn("not a", js["missing"][bad["ticker"]])
        # the past seasons are cached: a second pass reads only this season
        n = len(self.calls)
        self.now += timedelta(minutes=20)
        pdf.write_fair_file(path, now=self.now, fetch=self.fetch, nbe=self.nbe,
                            markets_in={"KXPRECIPDAYSWEEKDAYS": [market()]})
        self.assertEqual(len(self.calls), n + 1)
        # ...and that read is incremental: from OBS_REREAD_DAYS before the next weekday
        self.assertEqual(self.calls[-1][1], max(date(2026, 12, 1),
                                                date(2026, 12, 4) - timedelta(days=pdf.OBS_REREAD_DAYS)))
        with open(path, encoding="utf-8") as f:
            row2 = json.load(f)["markets"][T]
        self.assertEqual((row2["counted"], row2["next"]), (1, "2026-12-04"))

    def test_an_uncertain_weekday_is_settled_by_its_daily_total(self):
        self.now = datetime(2026, 12, 3, 23, 30, tzinfo=timezone.utc)
        self.last = datetime(2026, 12, 3, 17, 53)
        self.drop = {(date(2026, 12, 2), 13)}                   # Wed 13:53 lost on a dry day
        self.daily_vals = {"2026-12-02": 0.0}
        path = os.path.join(self.dir, "precip_days_fair.json")
        kw = dict(markets_in={"KXPRECIPDAYSWEEKDAYS": [market()]}, fetch=self.fetch,
                  nbe=self.nbe, daily=self.daily)
        self.assertEqual(pdf.write_fair_file(path, now=self.now, **kw), (1, 0))
        with open(path, encoding="utf-8") as f:
            row = json.load(f)["markets"][T]
        self.assertEqual((row["counted"], row["uncertain"], row["resolved"]), (1, 0, 1))
        # one read of the station's daily history (DAILY RESOLVE in the past
        # seasons), one for this season's uncertain weekday
        self.assertEqual(self.daily_calls, [("KDJT", date(pdf.DAILY_FIRST_SEASON, 12, 1), date(2026, 6, 1)),
                                            ("KDJT", date(2026, 12, 2), date(2026, 12, 2))])
        # read once: the next pass reuses it
        self.now += timedelta(minutes=20)
        pdf.write_fair_file(path, now=self.now, **kw)
        self.assertEqual(len(self.daily_calls), 2)

    def test_genuinely_uncertain_weekdays_past_the_limit_fail_closed(self):
        self.now = datetime(2026, 12, 4, 23, 30, tzinfo=timezone.utc)      # Fri 18:30 ET
        self.last = datetime(2026, 12, 4, 17, 53)
        # three dry-so-far weekdays each lose a reading on days the station
        # did see rain (outside the window, or in the lost hour)
        self.drop = {(date(2026, 12, d), 13) for d in (2, 3, 4)}
        self.daily_vals = {f"2026-12-0{d}": 0.3 for d in (2, 3, 4)}
        path = os.path.join(self.dir, "precip_days_fair.json")
        kw = dict(markets_in={"KXPRECIPDAYSWEEKDAYS": [market()]}, fetch=self.fetch,
                  nbe=self.nbe, daily=self.daily)
        self.assertEqual(pdf.write_fair_file(path, now=self.now, **kw), (0, 1))
        with open(path, encoding="utf-8") as f:
            self.assertIn("uncertain", json.load(f)["missing"][T])
        # one such day is within the limit: priced, counted at the climatology's rate
        self.drop = {(date(2026, 12, 2), 13)}
        self.now += timedelta(hours=25)                       # past the obs TTL and a full re-read
        self.last = datetime(2026, 12, 5, 17, 53)
        self.assertEqual(pdf.write_fair_file(path, now=self.now, **kw), (1, 0))

    def test_a_stale_reading_fails_closed(self):
        self.now = datetime(2026, 12, 3, 23, 30, tzinfo=timezone.utc)
        self.last = datetime(2026, 12, 3, 12, 53)                            # 5.6h old
        path = os.path.join(self.dir, "precip_days_fair.json")
        ok, miss = pdf.write_fair_file(path, now=self.now, markets_in={"KXPRECIPDAYSWEEKDAYS": [market()]},
                                       fetch=self.fetch, nbe=self.nbe, daily=self.daily)
        self.assertEqual((ok, miss), (0, 1))
        with open(path, encoding="utf-8") as f:
            self.assertIn("old", json.load(f)["missing"][T])

    def test_before_the_season_no_reading_is_needed(self):
        self.now = datetime(2026, 11, 30, 22, 0, tzinfo=timezone.utc)
        self.last = datetime(2026, 11, 30, 16, 53)
        path = os.path.join(self.dir, "precip_days_fair.json")
        ok, miss = pdf.write_fair_file(path, now=self.now, markets_in={"KXPRECIPDAYSWEEKDAYS": [market()]},
                                       fetch=self.fetch, nbe=self.nbe, daily=self.daily)
        self.assertEqual((ok, miss), (1, 0))
        with open(path, encoding="utf-8") as f:
            row = json.load(f)["markets"][T]
        self.assertEqual((row["counted"], row["next"]), (0, "2026-12-01"))

    def noaa_rows(self, run, p, n=21):
        """nbm_text's rows of a run: 12-hour periods ending at 00Z/12Z, the
        first 12-24 hours out."""
        base = run.replace(hour=run.hour // 12 * 12, minute=0) + timedelta(hours=12)
        return [{"runtime": f"{run:%Y-%m-%d %H:%M}", "p12": round(p * 100),
                 "ftime": f"{base + timedelta(hours=12 * k):%Y-%m-%d %H:%M}"}
                for k in range(1, n + 1)]

    def test_the_blend_from_noaa_first_the_iem_behind_it(self):
        """THE BLEND FROM NOAA (Jack 2026-12-16: "yes build it"): NOAA's
        newest update is the run; the IEM is asked only for a station NOAA did
        not give, and never replaces a newer run with an older one."""
        self.now = datetime(2026, 12, 3, 20, 40, tzinfo=timezone.utc)
        self.last = datetime(2026, 12, 3, 15, 53)
        path = os.path.join(self.dir, "precip_days_fair.json")
        iem_run = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)     # the 07Z content, late
        upd = datetime(2026, 12, 3, 19, tzinfo=timezone.utc)
        iem_calls, noaa_calls = [], []

        def iem(icao):
            iem_calls.append(icao)
            return iem_run, [(iem_run + timedelta(hours=12 * k), 0.2) for k in range(1, 22)]

        def noaa(run, p=0.6):
            def fn(icaos, now):
                noaa_calls.append(list(icaos))
                return run, {s: self.noaa_rows(run, p) for s in icaos}, "by range"
            return fn
        kw = dict(markets_in={"KXPRECIPDAYSWEEKDAYS": [market()]}, fetch=self.fetch,
                  nbe=iem, daily=self.daily)

        def write(minutes, **more):
            self.now += timedelta(minutes=minutes)
            res = pdf.write_fair_file(path, now=self.now, **dict(kw, **more))
            with open(path, encoding="utf-8") as f:
                return res, json.load(f)
        (ok, miss), js = write(0, noaa=noaa(upd))
        self.assertEqual((ok, miss), (1, 0))
        self.assertEqual(js["markets"][T]["nbe_run"], upd.isoformat())
        self.assertEqual((js["nbe"]["KDJT"]["runtime"], js["nbe"]["KDJT"]["src"]),
                         (upd.isoformat(), "noaa"))
        self.assertEqual((iem_calls, noaa_calls), ([], [["KDJT"]]))
        self.assertEqual((js["nbe_noaa"]["cycle"], js["nbe_noaa"]["stations"]),
                         (upd.isoformat(), 1))
        self.assertEqual(js["model"]["nbe_noaa_hours"], [1, 7, 13, 19])
        n_noaa = js["markets"][T]["mean_n"]
        # NOAA down past the IEM's TTL: the IEM is read, its older run not kept
        def down(icaos, now):
            raise ConnectionError("S3 down")
        (ok, miss), js = write(pdf.NBE_TTL_SECS / 60 + 1, noaa=down)
        self.assertEqual(iem_calls, ["KDJT"])
        self.assertEqual((ok, js["markets"][T]["nbe_run"]), (1, upd.isoformat()))
        self.assertEqual(js["nbe"]["KDJT"]["runtime"], upd.isoformat())
        self.assertIn("S3 down", js["nbe_noaa"]["error"])
        # ...and the TTL counts from that read: not asked again the next pass
        write(5, noaa=down)
        self.assertEqual(iem_calls, ["KDJT"])
        # a later update replaces it
        nxt = upd + timedelta(hours=6)
        (ok, miss), js = write(60, noaa=noaa(nxt, 0.3))
        self.assertEqual(js["markets"][T]["nbe_run"], nxt.isoformat())
        self.assertLess(js["markets"][T]["mean_n"], n_noaa)         # a drier run, fewer days
        # off: the IEM alone (a fresh file)
        os.remove(path)
        iem_calls.clear()
        with mock.patch.object(pdf.nbm_text, "ENABLE", False):
            (ok, miss), js = write(1, noaa=noaa(nxt))
        self.assertEqual((iem_calls, js["markets"][T]["nbe_run"]), (["KDJT"], iem_run.isoformat()))
        self.assertFalse(js["model"]["nbe_noaa"])

    def test_a_partly_loaded_noaa_run_is_not_taken(self):
        """A run that does not reach NBE_MIN_REACH_H (an NBX not read) is no
        run: the IEM's stands in."""
        self.now = datetime(2026, 12, 3, 20, 40, tzinfo=timezone.utc)
        self.last = datetime(2026, 12, 3, 15, 53)
        path = os.path.join(self.dir, "precip_days_fair.json")
        upd = datetime(2026, 12, 3, 19, tzinfo=timezone.utc)
        iem_run = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
        short = lambda icaos, now: (upd, {s: self.noaa_rows(upd, 0.6, n=14) for s in icaos}, "x")
        pdf.write_fair_file(path, now=self.now, markets_in={"KXPRECIPDAYSWEEKDAYS": [market()]},
                            fetch=self.fetch, daily=self.daily, noaa=short,
                            nbe=lambda icao: (iem_run, [(iem_run + timedelta(hours=12 * k), 0.2)
                                                        for k in range(1, 22)]))
        with open(path, encoding="utf-8") as f:
            js = json.load(f)
        self.assertEqual(js["markets"][T]["nbe_run"], iem_run.isoformat())

    def test_a_partly_loaded_run_is_not_kept(self):
        """2026-11-30 ~13:30Z: IEM served the 12Z run's last 6 periods at KSPG
        and KCLE while it was still loading the rest."""
        self.now = datetime(2026, 12, 3, 23, 30, tzinfo=timezone.utc)
        self.last = datetime(2026, 12, 3, 17, 53)
        path = os.path.join(self.dir, "precip_days_fair.json")
        rt1 = self.now - timedelta(hours=3)
        rt2 = rt1 + timedelta(hours=12)
        whole1 = [(rt1 + timedelta(hours=12 * k), 0.2) for k in range(1, 22)]
        whole2 = [(rt2 + timedelta(hours=12 * k), 0.6) for k in range(1, 22)]
        read = {}
        kw = dict(markets_in={"KXPRECIPDAYSWEEKDAYS": [market()]}, fetch=self.fetch,
                  nbe=lambda icao: read["run"], daily=self.daily)
        logs = []

        def write(minutes):
            self.now += timedelta(minutes=minutes)
            self.last += timedelta(minutes=minutes)
            res = pdf.write_fair_file(path, now=self.now, **kw)
            with open(path, encoding="utf-8") as f:
                return res, json.load(f)

        def partial_logs():
            return [m for m in logs if "partly loaded" in m]

        with mock.patch.object(pdf, "_log", logs.append):
            # the first read is partial: no run kept, so no fair in season
            read["run"] = (rt1, whole1[-6:])
            (ok, miss), js = write(0)
            self.assertEqual((ok, miss), (0, 1))
            self.assertIn("no NBE run", js["missing"][T])
            self.assertNotIn("runtime", js["nbe"]["KDJT"])
            self.assertIn("first period ends", partial_logs()[0])
            # the next pass reads again and gets the whole run
            read["run"] = (rt1, whole1)
            (ok, miss), js = write(5)
            self.assertEqual((ok, miss), (1, 0))
            row = js["markets"][T]
            self.assertEqual(row["nbe_run"], rt1.isoformat())
            self.assertTrue(row["forecast"])
            self.assertNotIn("partial", js["nbe"]["KDJT"])
            # an hour on the next run reads partial: the whole one stands, logged once
            read["run"] = (rt2, whole2[-6:])
            for minutes in (61, 5):
                (ok, miss), js = write(minutes)
                row = js["markets"][T]
                self.assertEqual((ok, row["nbe_run"]), (1, rt1.isoformat()))
                self.assertTrue(row["forecast"])
                self.assertTrue(js["nbe"]["KDJT"]["partial"].startswith(rt2.isoformat()))
            self.assertEqual(len(partial_logs()), 2)
            self.assertIn("keeping the 12-03T20:30 run", partial_logs()[1])
            # once IEM has all of it, it is read and kept
            read["run"] = (rt2, whole2)
            (ok, miss), js = write(5)
            self.assertEqual(js["markets"][T]["nbe_run"], rt2.isoformat())
            self.assertNotIn("partial", js["nbe"]["KDJT"])
            self.assertEqual(len(partial_logs()), 2)


    def test_the_nights_series_end_to_end(self):
        """THE DAY SET (2026-12-01): a weekend-nights market priced from its own
        Fri-Sun 5-10 PM counts and history, no NBE read; the same station's
        weekday market beside it keeps its forecast and its cache names."""
        self.now = datetime(2026, 12, 6, 4, 0, tzinfo=timezone.utc)      # Sat Dec 5 23:00 ET
        self.last = datetime(2026, 12, 5, 22, 53)
        self.wet = {(1, 10), (5, 19)}                                     # + Saturdays 19:53
        nbe_calls = []

        def nbe(icao):
            nbe_calls.append(icao)
            return self.nbe(icao)
        path = os.path.join(self.dir, "precip_days_fair.json")
        kw = dict(fetch=self.fetch, nbe=nbe, daily=self.daily)
        ok, miss = pdf.write_fair_file(path, now=self.now,
                                       markets_in={"KXPRECIPNIGHTSWEEKENDS": [nights_market()]}, **kw)
        self.assertEqual((ok, miss), (1, 0))
        with open(path, encoding="utf-8") as f:
            row = json.load(f)["markets"][NT]
        # Fri Dec 4 dry, Sat Dec 5 wet at 19:53 (the Tuesday's 10:53 is no night): 1 counted, Sunday next
        self.assertEqual((row["counted"], row["through"], row["next"]), (1, "2026-12-05", "2026-12-06"))
        self.assertEqual((row["days"], row["h0"], row["h1"], row["tz"]), ([4, 5, 6], 17, 22, "America/New_York"))
        self.assertEqual(row["window"], ["2026-12-01", "2027-06-01"])
        self.assertEqual((row["forecast"], row["nbe_run"], nbe_calls), ([], None, []))
        self.assertIn("uncalibrated window", row["forecast_off"])
        self.assertEqual(row["clim_seasons"], min(pdf.CLIM_SEASONS, 2026 - pdf.FIRST_SEASON))
        # one Saturday in each Fri-Sun: 1 + a third of the ~77 nights left
        rest = len(pdf.eligible_days(date(2026, 12, 6), date(2027, 6, 1), FRI_SUN))
        self.assertAlmostEqual(row["mean_n"], 1 + rest / 3, delta=1.0)
        a, b = date(2026, 12, 1), date(2027, 6, 1)
        self.assertTrue(os.path.exists(pdf.hist_path("DJT", 2025, 17, 22, a, b, FRI_SUN)))
        self.assertFalse(os.path.exists(pdf.hist_path("DJT", 2025, 9, 17, a, b)))
        # the weekday market beside it: the forecast layer, the old cache names
        ok, miss = pdf.write_fair_file(
            path, now=self.now + timedelta(minutes=1),
            markets_in={"KXPRECIPDAYSWEEKDAYS": [market()], "KXPRECIPNIGHTSWEEKENDS": [nights_market()]}, **kw)
        self.assertEqual((ok, miss, nbe_calls), (2, 0, ["KDJT"]))
        with open(path, encoding="utf-8") as f:
            js = json.load(f)
        wk = js["markets"][T]
        self.assertEqual((wk["days"], wk["counted"], wk["next"]), ([0, 1, 2, 3, 4], 1, "2026-12-07"))
        self.assertIsNone(wk["forecast_off"])
        self.assertTrue(wk["forecast"])
        self.assertTrue(os.path.exists(pdf.hist_path("DJT", 2025, 9, 17, a, b)))
        self.assertEqual(js["markets"][NT]["p"], row["p"])
        self.assertEqual(sorted(js["obs"]), ["DJT|2026-12-01|2027-06-01|17-22|d456",
                                             "DJT|2026-12-01|2027-06-01|9-17"])

    def test_a_joined_series_is_priced_like_a_named_one(self):
        """AUTO-ENROLL end to end: the weather listing -> the nights series
        joins -> its markets priced beside the named series; the kill switch
        takes them out at the next pass."""
        self.now = datetime(2026, 12, 6, 4, 0, tzinfo=timezone.utc)
        self.last = datetime(2026, 12, 5, 22, 53)
        self.wet = {(1, 10), (5, 19)}
        listing = {"series": [
            {"ticker": "KXPRECIPDAYSWEEKDAYS", "contract_url": "https://a/PRECIPDAYSSCALAR.pdf"},
            {"ticker": "KXPRECIPNIGHTSWEEKENDS", "contract_url": "https://a/PRECIPDAYSSCALAR.pdf"},
            {"ticker": "KXHIGHNY", "contract_url": "https://a/LOCALTEMPERATURE.pdf"}]}
        mk = {"KXPRECIPDAYSWEEKDAYS": [market()], "KXPRECIPNIGHTSWEEKENDS": [nights_market()]}
        reads = []

        def get_json(p, params):
            reads.append((p, params.get("series_ticker")))
            return listing if p == "/series" else {"markets": mk.get(params.get("series_ticker"), [])}
        path = os.path.join(self.dir, "precip_days_fair.json")
        kw = dict(get_json=get_json, fetch=self.fetch, nbe=self.nbe, daily=self.daily)
        self.assertEqual(pdf.write_fair_file(path, now=self.now, **kw), (2, 0))
        with open(path, encoding="utf-8") as f:
            js = json.load(f)
        self.assertEqual(sorted(js["series"]), ["KXPRECIPNIGHTSWEEKENDS"])
        self.assertEqual(js["series"]["KXPRECIPNIGHTSWEEKENDS"]["sample"], NT)
        self.assertEqual(js["discovered_at"], self.now.timestamp())
        self.assertEqual((js["markets"][NT]["series"], js["markets"][NT]["days"]),
                         ("KXPRECIPNIGHTSWEEKENDS", [4, 5, 6]))
        self.assertEqual((js["markets"][T]["series"], js["markets"][T]["days"]),
                         ("KXPRECIPDAYSWEEKDAYS", [0, 1, 2, 3, 4]))
        self.assertNotIn(("/markets", "KXHIGHNY"), reads)
        # IMM_PRECIP_DAYS_AUTO=0: the joined series leaves at the next pass
        self.now += timedelta(minutes=5)
        self.last += timedelta(minutes=5)
        with mock.patch.object(pdf, "AUTO_ENABLE", False):
            self.assertEqual(pdf.write_fair_file(path, now=self.now, **kw), (1, 0))
        with open(path, encoding="utf-8") as f:
            js = json.load(f)
        self.assertEqual((js["series"], sorted(js["markets"])), ({}, [T]))


class TestWholeRun(unittest.TestCase):
    RT = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)

    def run_(self, ks, first_h=24):
        return [(self.RT + timedelta(hours=first_h + 12 * k), 0.2) for k in ks]

    def test_what_a_whole_run_looks_like(self):
        self.assertIsNone(pdf.nbe_partial(self.RT, self.run_(range(21))))             # live: +24h .. +264h
        self.assertIsNone(pdf.nbe_partial(self.RT, self.run_(range(21), first_h=23)))  # the archive's
        self.assertIn("first period ends 204h", pdf.nbe_partial(self.RT, self.run_(range(15, 21))))
        self.assertIn("last period ends 132h", pdf.nbe_partial(self.RT, self.run_(range(10))))
        self.assertIn("24h gap", pdf.nbe_partial(self.RT, self.run_([k for k in range(21) if k != 8])))
        self.assertEqual(pdf.nbe_partial(self.RT, []), "no periods")


# ---------------------------------------------------------------------------
# THE DAY SET (2026-12-01): KXPRECIPNIGHTSWEEKENDS, the template's weekend nights
NIGHTS_RULES = ("If Each Yes contract pays according to a Directional linear payout from $0.00 at 3 "
                "qualifying days to $1.00 at 14 days, capped at $0.00–$1.00 and rounded down once "
                "to $0.01 based on the number of qualifying weekend nights (Fridays, Saturdays and "
                "Sundays from December 1, 2026 through June 1, 2027, inclusive). A date qualifies "
                "when the precipitation recorded at the designated station for West Palm Beach "
                "(President Donald J. Trump International Airport, KDJT) from 5 PM to 10 PM local "
                "time is above 0.01 inches. Each No contract pays $1.00 minus the Yes payout. Then "
                "the market resolves to Yes.")
NT = "KXPRECIPNIGHTSWEEKENDS-01DEC26-01JUN27-WPB"
FRI_SUN = (4, 5, 6)


def nights_market(ticker=NT, rules=NIGHTS_RULES, floor="3", cap="14"):
    return market(ticker=ticker, rules=rules, floor=floor, cap=cap)


def nights_spec(**kw):
    s, why = pdf.parse_market(nights_market())
    assert s is not None, why
    s.update(kw)
    return s


def hist_days(seasons, days, wet=(5,)):
    """{season: states} over the eligible days `days` of each season's
    window: a day wet when its weekday is in `wet` (Saturdays)."""
    out = {}
    for season in seasons:
        a, b = pdf.season_bounds(date(2026, 12, 1), date(2027, 6, 1), season)
        out[season] = {d.isoformat(): int(d.weekday() in wet) for d in pdf.eligible_days(a, b, days)}
    return out


class TestDaySet(unittest.TestCase):
    def test_the_nights_contract(self):
        s, why = pdf.parse_market(nights_market())
        self.assertEqual(why, "")
        self.assertEqual(s["days"], [4, 5, 6])
        self.assertEqual((s["h0"], s["h1"], s["thr"]), (17, 22, 0.01))
        self.assertEqual((s["start"], s["end"]), ("2026-12-01", "2027-06-01"))
        self.assertEqual((s["floor"], s["cap"], s["y0"], s["y1"]), (3.0, 14.0, 0.0, 1.0))
        self.assertEqual((s["station"], s["iem"], s["tz"]), ("KDJT", "DJT", "America/New_York"))

    def test_the_weekday_contract_is_mon_fri(self):
        s, why = pdf.parse_market(market())
        self.assertEqual((why, s["days"]), ("", [0, 1, 2, 3, 4]))

    def test_other_lists_of_days(self):
        rules = NIGHTS_RULES.replace("weekend nights (Fridays, Saturdays and Sundays from",
                                     "weekend days (Saturdays, Sundays, and Mondays from")
        self.assertEqual(pdf.parse_market(nights_market(rules=rules))[0]["days"], [0, 5, 6])
        rules = NIGHTS_RULES.replace("Fridays, Saturdays and Sundays from", "Saturdays or Sundays between") \
            .replace("2026 through", "2026 and")
        self.assertEqual(pdf.parse_market(nights_market(rules=rules))[0]["days"], [5, 6])

    def test_a_day_set_it_cannot_read_whole_is_no_market(self):
        def parse(rules):
            return pdf.parse_market(nights_market(rules=rules))
        # a range of days, not a list
        s, why = parse(NIGHTS_RULES.replace("Fridays, Saturdays and Sundays", "Mondays through Fridays"))
        self.assertIsNone(s)
        self.assertIn("day set", why)
        # no days named under a noun other than "weekdays"
        s, why = parse(NIGHTS_RULES.replace("Fridays, Saturdays and Sundays from", "from"))
        self.assertIsNone(s)
        self.assertIn("day set", why)
        # a word that is not a day
        s, why = parse(NIGHTS_RULES.replace("Sundays from", "holidays from"))
        self.assertIsNone(s)
        self.assertIn("day set", why)
        # a weekend day under "weekdays"
        s, why = pdf.parse_market(market(rules=RULES.replace("weekdays (between", "weekdays (Saturdays between")))
        self.assertIsNone(s)
        self.assertIn("day set", why)
        # no dates
        s, why = parse(NIGHTS_RULES.replace("from December 1, 2026 through June 1, 2027, inclusive", "this winter"))
        self.assertIsNone(s)
        self.assertIn("inclusive", why)

    def test_the_day_set_filter_over_a_fortnight(self):
        a, b = date(2026, 12, 1), date(2026, 12, 14)          # Tue .. Mon
        self.assertEqual([d.day for d in pdf.eligible_days(a, b, FRI_SUN)], [4, 5, 6, 11, 12, 13])
        self.assertEqual([d.day for d in pdf.weekdays(a, b)], [1, 2, 3, 4, 7, 8, 9, 10, 11, 14])
        self.assertEqual(pdf.eligible_days(a, b, pdf.WEEKDAYS), pdf.weekdays(a, b))
        states = {d.isoformat(): int(d.weekday() == 5) for d in pdf.eligible_days(a, b, FRI_SUN)}
        states["2026-12-11"] = None
        self.assertEqual(pdf.count_window(states, a, b, FRI_SUN), (2, 6, 1))
        # the weekday default reads the same states as missing weekdays
        self.assertEqual(pdf.count_window(states, a, b), (0, 10, 9))

    def test_rest_counts_honor_the_day_set(self):
        s = nights_spec()
        h = hist_days(range(2012, 2026), FRI_SUN)             # every Saturday wet
        rc = pdf.rest_counts(s, h, date(2026, 12, 1), seasons=14)
        self.assertEqual([y for y, _ in rc], list(range(2025, 2011, -1)))
        n_now = len(pdf.eligible_days(date(2026, 12, 1), date(2027, 6, 1), FRI_SUN))
        for y, c in rc:
            a, b = pdf.season_bounds(date(2026, 12, 1), date(2027, 6, 1), y)
            ds = pdf.eligible_days(a, b, FRI_SUN)
            q = sum(1 for d in ds if d.weekday() == 5)
            self.assertAlmostEqual(c, q * n_now / len(ds))
            self.assertTrue(24 <= c <= 28, (y, c))
        rc = pdf.rest_counts(s, h, date(2027, 3, 1), seasons=3)
        self.assertTrue(all(12 <= c <= 14 for _, c in rc), rc)
        # the weekday series' days over the same history: every season too
        # uncertain (its Mondays-Thursdays missing), none kept
        self.assertEqual(pdf.rest_counts(spec(), h, date(2026, 12, 1), seasons=14), [])

    def test_season_states_keep_the_day_sets_days(self):
        d = tempfile.mkdtemp()

        def fetch(iem, tz, d0, d1):
            rows, day = [], d0
            while day <= d1:
                for hr in range(17, 22):
                    v = "0.05" if (day.weekday() == 5 and hr == 19) else "0.00"
                    rows.append((datetime(day.year, day.month, day.day, hr, 53), v))
                day += timedelta(days=1)
            return rows_text(rows)
        a, b = date(2026, 12, 1), date(2027, 6, 1)
        with mock.patch.object(pdf, "HIST_DIR", d):
            st = pdf.season_states("DJT", "America/New_York", 17, 22, a, b, 2025, fetch=fetch, days=FRI_SUN)
            self.assertEqual({date.fromisoformat(k).weekday() for k in st}, set(FRI_SUN))
            self.assertEqual(sum(st.values()), sum(1 for k in st if date.fromisoformat(k).weekday() == 5))
            with open(pdf.hist_path("DJT", 2025, 17, 22, a, b, FRI_SUN), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["days"], [4, 5, 6])

    def test_the_weekday_cache_names_are_unchanged(self):
        a, b = date(2026, 12, 1), date(2027, 6, 1)
        self.assertEqual(os.path.basename(pdf.hist_path("DJT", 2025, 9, 17, a, b)),
                         "DJT_2025_1201-0601_09-17.json")
        self.assertEqual(pdf.hist_path("DJT", 2025, 9, 17, a, b, [4, 3, 2, 1, 0]),
                         pdf.hist_path("DJT", 2025, 9, 17, a, b))
        self.assertEqual(os.path.basename(pdf.hist_path("DJT", 2025, 17, 22, a, b, FRI_SUN)),
                         "DJT_2025_1201-0601_17-22_d456.json")
        # a Fri-Sun 9-5 series would not read the weekday series' file
        self.assertNotEqual(pdf.hist_path("DJT", 2025, 9, 17, a, b, FRI_SUN),
                            pdf.hist_path("DJT", 2025, 9, 17, a, b))
        # the writer's cache key: the weekday series' as before
        self.assertEqual(pdf.market_key(spec()), "DJT|2026-12-01|2027-06-01|9-17")
        self.assertEqual(pdf.market_key(nights_spec()), "DJT|2026-12-01|2027-06-01|17-22|d456")
        # a spec cached before the day set was parsed is the weekday series'
        old = spec()
        del old["days"]
        self.assertEqual(pdf.spec_days(old), pdf.WEEKDAYS)

    def test_observed_counts_the_nights(self):
        s = nights_spec()
        sums = {date(2026, 12, 1): (0.5, 5, 0),               # a wet Tuesday: no night
                date(2026, 12, 4): (0.05, 5, 0), date(2026, 12, 5): (0.0, 5, 0)}
        o = pdf.observed_from_sums(s, sums, datetime(2026, 12, 3, 21, 53))
        self.assertEqual((o["counted"], o["through"], o["next"]), (0, None, "2026-12-04"))
        o = pdf.observed_from_sums(s, sums, datetime(2026, 12, 4, 19, 53))      # Friday mid-window
        self.assertEqual((o["counted"], o["next"], o["today_hit"]), (0, "2026-12-04", True))
        o = pdf.observed_from_sums(s, sums, datetime(2026, 12, 5, 21, 53))      # Saturday's last reading
        self.assertEqual((o["counted"], o["through"], o["next"]), (1, "2026-12-05", "2026-12-06"))
        # Sunday read with no readings: uncertain; Friday Dec 11 next
        o = pdf.observed_from_sums(s, sums, datetime(2026, 12, 7, 12, 53))
        self.assertEqual((o["next"], o["uncertain_days"]), ("2026-12-11", ["2026-12-06"]))

    def test_the_forecast_layer_is_off_for_the_nights(self):
        s = nights_spec()
        self.assertTrue(pdf.forecast_off_why(s).startswith("off: uncalibrated window"))
        self.assertIsNone(pdf.forecast_off_why(spec()))
        self.assertIsNotNone(pdf.forecast_off_why(spec(days=[4, 5, 6])))    # 9-5 on other days
        self.assertIsNotNone(pdf.forecast_off_why(spec(h1=18)))
        self.assertIsNotNone(pdf.forecast_off_why(spec(thr=0.1)))
        h = hist_days(range(2012, 2026), FRI_SUN)
        obs = {"counted": 2, "uncertain": 0, "next": "2026-12-06", "through": "2026-12-05"}
        now = datetime(2026, 12, 6, 3, tzinfo=timezone.utc)
        rt = now - timedelta(hours=2)
        per = [(rt + timedelta(hours=12 * k), 0.9) for k in range(1, 22)]
        table = [(270.0, 0.0, 1.0)]
        # no run, an old one, a fresh wet one: the same fair, from the counted nights + the climatology
        rows = [pdf.market_fair(s, h, obs, r, p, now, table=table)
                for r, p in ((None, []), (now - timedelta(days=5), per), (rt, per))]
        for row, why in rows:
            self.assertEqual(why, "")
            self.assertEqual((row["forecast"], row["nbe_run"], row["rest_from"]), ([], None, "2026-12-06"))
            self.assertTrue(row["forecast_off"].startswith("off: uncalibrated window"))
            self.assertEqual(row["p"], rows[0][0]["p"])
        rest = [r for _y, r in pdf.rest_counts(s, h, date(2026, 12, 6))]
        self.assertEqual(rows[0][0]["p"], pdf.fair_payout(s, 2, [], rest)["p"])
        self.assertAlmostEqual(rows[0][0]["mean_n"], 2 + sum(rest) / len(rest), places=1)
        # the weekday series keeps its forecast layer
        wobs = {"counted": 1, "uncertain": 0, "next": "2026-12-07", "through": "2026-12-04"}
        wk, why = pdf.market_fair(spec(), hist_of(range(2010, 2026)), wobs, rt, per, now, table=table)
        self.assertEqual(why, "")
        self.assertTrue(wk["forecast"])
        self.assertIsNone(wk["forecast_off"])
        self.assertEqual(wk["nbe_run"], rt.isoformat())


class TestDiscover(unittest.TestCase):
    """AUTO-ENROLL (2026-12-01, snow_days_fair's): the template's other series
    join on their contract; a fake weather listing, no network."""
    T0 = 1.8e9

    def setUp(self):
        self.listing = {"series": [
            {"ticker": "KXPRECIPDAYSWEEKDAYS", "contract_url": "https://a/PRECIPDAYSSCALAR.pdf"},
            {"ticker": "KXPRECIPNIGHTSWEEKENDS", "contract_url": "https://a/PRECIPDAYSSCALAR.pdf"},
            {"ticker": "KXPRECIPSEAM", "contract_url": "https://a/RAINM.pdf"},                   # a monthly total
            {"ticker": "KXNEWWETCOUNT", "contract_terms_url": "https://a/PRECIPDAYSSCALAR.pdf"},  # nothing open yet
            {"ticker": "KXHIGHNY", "contract_url": "https://a/LOCALTEMPERATURE.pdf"}]}          # not a candidate
        sea = NIGHTS_RULES.replace("West Palm Beach (President Donald J. Trump International Airport, KDJT)",
                                   "Seattle (Seattle-Tacoma International Airport, KSEA)").replace(
            "at 3 qualifying days to $1.00 at 14 days", "at 13 qualifying days to $1.00 at 27 days")
        self.markets = {
            "KXPRECIPNIGHTSWEEKENDS": [nights_market(),
                                       nights_market(ticker=NT.replace("WPB", "SEA"), rules=sea,
                                                     floor="13", cap="27")],
            "KXPRECIPDAYSWEEKDAYS": [market()],
            "KXPRECIPSEAM": [market(ticker="KXPRECIPSEAM-26DEC-T3",
                                    rules="Will Seattle get more than 3 inches of precipitation in December 2026?")],
            "KXNEWWETCOUNT": []}
        self.reads = []

    def get_json(self, path, params):
        self.reads.append((path, params.get("series_ticker") or params.get("category")))
        if path == "/series":
            return self.listing
        return {"markets": self.markets.get(params.get("series_ticker"), [])}

    def market_reads(self):
        return {s for p, s in self.reads if p == "/markets"}

    def test_a_nights_series_joins_a_non_scalar_one_is_rejected(self):
        joined, rejected, at = pdf.discover({}, self.T0, self.get_json)
        self.assertEqual(joined, {"KXPRECIPNIGHTSWEEKENDS": {"sample": NT, "at": self.T0}})
        self.assertIn("not a", rejected["KXPRECIPSEAM"]["why"])
        self.assertEqual(rejected["KXNEWWETCOUNT"]["why"], pdf.NO_OPEN_MARKET)
        self.assertEqual(at, self.T0)
        self.assertIn(("/series", "Climate and Weather"), self.reads)
        # the named series and a non-candidate are never read
        self.assertEqual(self.market_reads(), {"KXPRECIPNIGHTSWEEKENDS", "KXPRECIPSEAM", "KXNEWWETCOUNT"})
        old = {"series": joined, "rejected": rejected, "discovered_at": at}
        # within DISCOVER_SECS: the file's verdicts, no read
        self.reads.clear()
        self.assertEqual(pdf.discover(old, self.T0 + 60, self.get_json), (joined, rejected, at))
        self.assertEqual(self.reads, [])
        # the next listing: verdicts wait RETRY_SECS, a series with nothing open is read again
        j2, _r2, at2 = pdf.discover(old, self.T0 + pdf.DISCOVER_SECS, self.get_json)
        self.assertEqual((j2, at2), (joined, self.T0 + pdf.DISCOVER_SECS))
        self.assertEqual(self.market_reads(), {"KXNEWWETCOUNT"})
        # one market that does not parse is left out alone (Jack 2026-12-19; it rejected
        # the series whole until then)...
        bad = NT.replace("WPB", "XXX")
        self.markets["KXPRECIPNIGHTSWEEKENDS"].append(nights_market(ticker=bad, rules="Will it rain?"))
        j3, r3, _ = pdf.discover(old, self.T0 + pdf.RETRY_SECS, self.get_json)
        self.assertEqual(j3["KXPRECIPNIGHTSWEEKENDS"]["sample"], NT)
        self.assertEqual(list(j3["KXPRECIPNIGHTSWEEKENDS"]["skipped"]), [bad])
        self.assertNotIn("KXPRECIPNIGHTSWEEKENDS", r3)
        # ... but a series most of whose markets do not parse is not this contract
        for k in range(2):
            self.markets["KXPRECIPNIGHTSWEEKENDS"].append(
                nights_market(ticker=NT.replace("WPB", f"YY{k}"), rules="Will it rain?"))
        j4, r4, _ = pdf.discover(old, self.T0 + pdf.RETRY_SECS, self.get_json)
        self.assertNotIn("KXPRECIPNIGHTSWEEKENDS", j4)
        self.assertIn("-XXX", r4["KXPRECIPNIGHTSWEEKENDS"]["why"])

    def test_an_older_classifiers_rejection_is_read_again_at_once(self):
        # 2026-12-19: KXPRECIPNIGHTSWEEKENDS was out on KCAE for RETRY_SECS at a time
        old = {"series": {}, "discovered_at": self.T0, "rejected": {
            "KXPRECIPNIGHTSWEEKENDS": {"at": self.T0, "why": "station KCAE has no IEM id / time zone on file"},
            "KXGONE": {"at": self.T0, "why": "not a scalar"},
            "KXNEWWETCOUNT": {"at": self.T0, "why": pdf.NO_OPEN_MARKET}}}
        joined, rejected, at = pdf.discover(old, self.T0 + 60, self.get_json)
        self.assertEqual(list(joined), ["KXPRECIPNIGHTSWEEKENDS"])
        self.assertNotIn("KXGONE", rejected)                  # Kalshi lists it no more: no verdict kept
        self.reads.clear()
        old = {"series": joined, "rejected": rejected, "discovered_at": at}
        self.assertEqual(pdf.discover(old, at + 60, self.get_json), (joined, rejected, at))
        self.assertEqual(self.reads, [])                      # this classifier's verdicts wait as before

    def test_the_kill_switch_and_an_empty_listing(self):
        joined, rejected, at = pdf.discover({}, self.T0, self.get_json)
        old = {"series": joined, "rejected": rejected, "discovered_at": at}
        with mock.patch.object(pdf, "AUTO_ENABLE", False):
            self.assertEqual(pdf.discover(old, self.T0 + 1e6, self.get_json)[0], {})
        self.listing = {"series": []}
        with self.assertRaises(RuntimeError):
            pdf.discover(old, self.T0 + 1e6, self.get_json)


CAE_T = NT.replace("WPB", "CAE")
CAE_RULES = NIGHTS_RULES.replace("West Palm Beach (President Donald J. Trump International Airport, KDJT)",
                                 "Columbia, SC (Columbia Metropolitan Airport, KCAE)")
CAE_CLOSE = "2027-05-31T01:50:00Z"          # Kalshi's: Sunday May 30, 9:50 PM EDT
TWC = [{"icao": "KCAE", "name": "Columbia", "tz": "America/New_York"}]


def cae(close=CAE_CLOSE, rules=CAE_RULES):
    return dict(nights_market(ticker=CAE_T, rules=rules), close_time=close)


class TestNewCity(unittest.TestCase):
    """ONE CITY, NOT THE SERIES (Jack 2026-12-19: "Yes, and fix the root issue for next
    time"): Columbia, SC, with no row in STATIONS, took the 32 other cities dark."""

    def stations(self, rows):
        import twc_stations
        p = mock.patch.object(twc_stations, "stations", lambda *a, **k: list(rows))
        p.start()
        self.addCleanup(p.stop)

    def test_a_station_from_the_dashboards_list(self):
        self.assertNotIn("KCAE", pdf.STATIONS)
        self.stations(TWC)
        s, why = pdf.parse_market(cae())
        self.assertEqual((why, s["station"], s["iem"], s["tz"], s["auto"]),
                         ("", "KCAE", "CAE", "America/New_York", True))
        self.assertNotIn("auto", pdf.parse_market(nights_market())[0])       # a hand row, unchanged

    def test_the_hand_rows_win_and_read_no_list(self):
        import twc_stations
        with mock.patch.object(twc_stations, "stations", side_effect=AssertionError("read")):
            self.assertEqual(pdf.parse_market(nights_market())[0]["iem"], "DJT")

    def test_fails_closed(self):
        self.stations(TWC)
        # a zone the market's own close does not fit, either way; no close to check it on
        for close, bit in (("2027-05-31T02:50:00Z", "does not fit"), ("2027-05-31T00:50:00Z", "does not fit"),
                           (None, "no close time"), ("soon", "no close time")):
            s, why = pdf.parse_market(cae(close))
            self.assertIsNone(s)
            self.assertIn(bit, why)
        self.assertIsNone(pdf.parse_market(cae(rules=CAE_RULES.replace("KCAE", "KZZZ")))[0])
        with mock.patch.object(pdf, "AUTO_STATIONS", False):
            self.assertIn("no IEM id", pdf.parse_market(cae())[1])
        self.stations([])
        self.assertIn("could not be read", pdf.parse_market(cae())[1])

    def _write(self, path, markets, now, fetch=None, **kw):
        return pdf.write_fair_file(path, now=now, markets_in=markets, daily=lambda *a: {},
                                   fetch=fetch or (lambda iem, tz, a, b: rows_text([])),
                                   nbe=lambda icao: (None, []), **kw)

    def test_the_file_names_the_city_it_cannot_read_and_keeps_naming_it(self):
        self.stations([])                                     # the list is down: Columbia cannot be read
        d = tempfile.mkdtemp()
        path = os.path.join(d, "f.json")
        now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
        s = "KXPRECIPNIGHTSWEEKENDS"
        with mock.patch.object(pdf, "HIST_DIR", os.path.join(d, "h")), \
                mock.patch.object(pdf, "IEM_GAP_SECS", 0.0), mock.patch.object(pdf, "_log") as lg:
            self._write(path, {s: [nights_market(), cae()]}, now)
            js = pdf._read_json(path)
            self.assertEqual((list(js["specs"]), list(js["unread"])), ([NT], [CAE_T]))
            self.assertIn("KCAE", js["missing"][CAE_T])
            self.assertEqual(sum("stands aside alone" in str(c) for c in lg.call_args_list), 1)
            # a pass that does not read the markets again still names it
            old = dict(js, series={s: {"sample": NT, "at": now.timestamp()}},
                       discovered_at=now.timestamp(), specs_at=now.timestamp())
            with open(path, "w", encoding="utf-8") as f:
                json.dump(old, f)

            def no_read(p, q):
                raise AssertionError("read")
            pdf.write_fair_file(path, now=now + timedelta(minutes=5), get_json=no_read,
                                fetch=lambda iem, tz, a, b: rows_text([]), nbe=lambda icao: (None, []),
                                daily=lambda *a: {})
            self.assertEqual(list(pdf._read_json(path)["unread"]), [CAE_T])
            # the list is back: the city reads, and while it has no fair row it still stands aside
            self.stations(TWC)
            self._write(path, {s: [nights_market(), cae()]}, now + timedelta(hours=1))
            js = pdf._read_json(path)
            self.assertIn(CAE_T, js["specs"])
            self.assertIn("dashboard's list", js["unread"][CAE_T])
            self.assertNotIn(NT, js["unread"])                # (a hand station without one quotes on the book)


if __name__ == "__main__":
    unittest.main()
