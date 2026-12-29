"""Tests for snow_monthly_fair.py (monthly snowfall fair values for
incentive_mm's KX<CITY>SNOWM gate, 2026-10-04 "build the snow feed"). No
network: the feeds are mocked."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import json
import os
import random
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import rain_monthly as rm
import rain_monthly_fair as rmf
import snow_monthly_fair as smf

NBM_ROWS = smf.nbm_rows                                        # setUpModule stands it down
NOW = datetime(2026, 10, 4, 22, 0, tzinfo=timezone.utc)
DEC = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)       # 12:00 CST
RULES = ("If the total snowfall in {place} in {month} 2026 is strictly greater "
         "than {k} inches, then the market resolves to Yes.")


def market(ev, k, place="Chicago (O'Hare)", month="December"):
    return {"event_ticker": ev, "ticker": f"{ev}-{k}", "floor_strike": k,
            "strike_type": "greater",
            "rules_primary": RULES.format(place=place, month=month, k=k)}


def setUpModule():
    """No test reads the blend from NOAA, the IEM or the live cache."""
    p = mock.patch.object(smf, "nbm_rows", return_value=[])
    p.start()
    unittest.addModuleCleanup(p.stop)


class TestStations(unittest.TestCase):

    def test_station_from_the_rules_place_and_month(self):
        ev = "KXCHISNOWM-26DEC"
        self.assertEqual(smf.station_code(RULES.format(
            place="Chicago (O'Hare)", month="December", k=8), ev), "ORD")
        for place, code in (("Boston", "BOS"), ("Washington DC", "DCA"), ("Denver", "DEN"),
                            ("Detroit", "DTW"), ("Milwaukee", "MKE"),
                            ("Minneapolis", "MSP"), ("New York City", "NYC"),
                            ("Philadelphia", "PHL"), ("Pittsburgh", "PIT"),
                            ("Seattle", "SEA"), ("Trenton", "TTN"),
                            # Kalshi's own wording for Charlotte carries the state
                            ("Charlotte, NC", "CLT"), ("Charlotte", "CLT")):
            self.assertEqual(smf.station_code(RULES.format(
                place=place, month="December", k=8), ev), code, place)
        # the live KXCLTSNOWM-26DEC-1 rule, word for word (2026-12-17)
        self.assertEqual(smf.station_code(
            "If the total snowfall in Charlotte, NC in December 2026 is strictly "
            "greater than 1 inches, then the market resolves to Yes.",
            "KXCLTSNOWM-26DEC"), "CLT")
        # a bare "Chicago" is two stations; an unknown city; another month
        for rules in (RULES.format(place="Chicago", month="December", k=8),
                      RULES.format(place="Buffalo", month="December", k=8),
                      RULES.format(place="Boston", month="November", k=8), ""):
            self.assertIsNone(smf.station_code(rules, ev), rules)
        self.assertIsNone(smf.station_code(RULES.format(
            place="Boston", month="December", k=8), "KXBOSSNOWM-X"))

    def test_station_table(self):
        for code in ("BOS", "ORD", "DCA", "DEN", "DTW", "MKE", "MSP", "NYC", "PHL", "PIT",
                     "SEA", "TTN", "CLT"):
            spec = smf.SNOW_STATIONS[code]
            self.assertEqual(spec["icao"], "K" + code)
            for k in ("iem", "net", "lat", "lon", "tz"):
                self.assertIn(k, spec)
        # Denver's airport snow record starts 2006: history from the
        # threaded Denver Area record, settlement still the airport's CLI
        self.assertEqual(smf.SNOW_STATIONS["DEN"]["acis"], "DENthr")
        # Trenton's airport snowfall starts 1998: the threaded Trenton Area record
        self.assertEqual(smf.SNOW_STATIONS["TTN"]["acis"], "TTNthr")
        self.assertNotIn("acis", smf.SNOW_STATIONS["ORD"])
        # Charlotte's airport record is whole (1939 on): its own history
        self.assertNotIn("acis", smf.SNOW_STATIONS["CLT"])
        self.assertEqual(smf.SNOW_STATIONS["CLT"]["net"], "NC_ASOS")
        self.assertEqual(len(smf.SERIES), 10)

    def test_events(self):
        books = {"KXCHISNOWM": [market("KXCHISNOWM-26DEC", 2), market("KXCHISNOWM-26DEC", 4)],
                 "KXBOSSNOWM": [market("KXBOSSNOWM-26DEC", 2, place="Boston"),
                                market("KXBOSSNOWM-26DEC", 4, place="Chicago (O'Hare)")]}

        def reader(path, params):
            return {"markets": books.get(params["series_ticker"], [])}
        ev = smf.fetch_events(reader, series=("KXCHISNOWM", "KXBOSSNOWM"))
        self.assertEqual(ev["KXCHISNOWM-26DEC"],
                         {"series": "KXCHISNOWM", "code": "ORD",
                          "strikes": {"KXCHISNOWM-26DEC-2": 2.0, "KXCHISNOWM-26DEC-4": 4.0}})
        self.assertIsNone(ev["KXBOSSNOWM-26DEC"]["code"])          # disagree


def _cli(rows):
    return {"results": rows}


class TestToDate(unittest.TestCase):
    SPEC = smf.SNOW_STATIONS["ORD"]

    def _td(self, rows, now=DEC, last_snow_at=None):
        with mock.patch.object(rm, "cached_get_json", return_value=_cli(rows)):
            return smf.snow_to_date(self.SPEC, 2026, 12, now, last_snow_at)

    def test_reads_the_latest_report_and_its_issue_time(self):
        rows = [{"valid": "2026-11-30", "snow_month": 3.0, "snow": 0,
                 "product": "202612010635-KLOT-CDUS43-CLIORD"},
                {"valid": "2026-12-09", "snow_month": 4.1, "snow": "T",
                 "product": "202612100636-KLOT-CDUS43-CLIORD"}]
        td = self._td(rows)
        self.assertEqual((td["mtd"], td["cli_date"], td["stale"]), (4.1, "2026-12-09", False))
        self.assertEqual(td["cli_issued"], "2026-12-10T06:36:00+00:00")
        self.assertEqual(smf._issued("junk"), None)

    def test_snow_after_the_report_is_stale_until_a_later_one(self):
        rows = [{"valid": "2026-12-09", "snow_month": 4.1, "snow": 0,
                 "product": "202612100636-KLOT-CDUS43-CLIORD"}]
        td = self._td(rows, last_snow_at="2026-12-10T09:00:00+00:00")
        self.assertEqual((td["stale"], td["why"]),
                         (True, "snow since the last climate report"))
        # snow before the report was issued is in it
        self.assertFalse(self._td(rows, last_snow_at="2026-12-10T05:00:00+00:00")["stale"])
        # snow last month is not this month's business
        self.assertFalse(self._td(rows, last_snow_at="2026-11-20T05:00:00+00:00")["stale"])

    def test_no_report_yet_old_report_and_no_total(self):
        dec1 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        td = self._td([], now=dec1)
        self.assertEqual((td["mtd"], td["stale"]), (0.0, False))
        td = self._td([], now=dec1, last_snow_at="2026-12-01T09:00:00+00:00")
        self.assertEqual((td["mtd"], td["stale"]), (0.0, True))
        old = [{"valid": "2026-12-07", "snow_month": 2.0, "snow": 0,
                "product": "202612080636-KLOT-CDUS43-CLIORD"}]
        self.assertTrue(self._td(old)["stale"])                      # 54h old
        none = [{"valid": "2026-12-09", "snow_month": "M", "snow": "M",
                 "product": "202612100636-KLOT-CDUS43-CLIORD"}]
        td = self._td(none)
        self.assertEqual((td["stale"], td["why"]),
                         (True, "the climate report has no month total"))


class TestObservations(unittest.TestCase):
    SPEC = smf.SNOW_STATIONS["MSP"]

    def _obs(self, row):
        with mock.patch.object(rm, "http_json", return_value={"data": [row]}):
            return smf.obs_state(self.SPEC, NOW)

    def test_snowing(self):
        t = (NOW - timedelta(minutes=9)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for wx in ("-SN", "SN BR", "BLSN", "SHSN", "PL", "-FZRA UP", "SG"):
            self.assertTrue(self._obs({"utc_valid": t, "wxcodes": wx, "tmpf": 30})["wet"], wx)
        # rain is not snow unless it falls at 35F or below
        self.assertFalse(self._obs({"utc_valid": t, "wxcodes": "-RA", "phour": 0.05,
                                    "tmpf": 41})["wet"])
        self.assertTrue(self._obs({"utc_valid": t, "wxcodes": "", "phour": 0.05,
                                   "tmpf": 34})["wet"])
        self.assertFalse(self._obs({"utc_valid": t, "wxcodes": "BR", "tmpf": 20})["wet"])
        old = (NOW - timedelta(minutes=smf.OBS_MAX_AGE_MIN + 1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertIsNone(self._obs({"utc_valid": old, "wxcodes": "SN"})["wet"])


class TestFair(unittest.TestCase):
    INFO = {"series": "KXCHISNOWM", "code": "ORD",
            "strikes": {"KXCHISNOWM-26DEC-2": 2.0, "KXCHISNOWM-26DEC-4": 4.0}}

    def test_future_month_is_climatology_on_the_snow_record(self):
        seen = {}

        def hist(key, now, elem="pcpn"):
            seen["hist"] = (key, elem)
            return {"h": 1}

        def sim(key, s, e, now, n_samples=None, rng=None, hist=None, element=None,
                kernel_sigma=None, extra_fc=None):
            self.assertEqual(extra_fc, {})                       # December is out of reach
            seen["sim"] = (key, s.isoformat(), e.isoformat(), hist, element, kernel_sigma)
            return {"totals": [0.0, 1.0, 3.0, 5.0], "horizon_days": 0, "n_segments": 46}
        with mock.patch.object(rmf, "period_history", side_effect=hist), \
                mock.patch.object(rmf, "simulate_period", side_effect=sim), \
                mock.patch.object(smf, "snow_to_date") as td:
            f = smf.event_fair("KXCHISNOWM-26DEC", self.INFO, NOW)
        td.assert_not_called()                                   # no reads in October
        self.assertEqual(seen["hist"], ("SNOWORD", "snow"))
        self.assertEqual(seen["sim"], ("SNOWORD", "2026-12-01", "2026-12-31", {"h": 1},
                                       "snowfallAmount", smf.KERNEL_SIGMA))
        self.assertEqual(rm.STATIONS["SNOWORD"]["icao"], "KORD")
        self.assertEqual(f["p"], {"KXCHISNOWM-26DEC-2": 0.5, "KXCHISNOWM-26DEC-4": 0.25})
        self.assertEqual((f["mtd"], f["stale_cli"], f["in_period"]), (0.0, False, False))

    def test_in_month_uses_the_report_and_its_staleness(self):
        def td(spec, y, m, now, last=None):
            return {"mtd": 1.95, "cli_date": "2026-12-09", "cli_issued": "x", "stale": True,
                    "why": "snow since the last climate report", "notes": []}
        with mock.patch.object(rmf, "period_history", return_value={}), \
                mock.patch.object(rmf, "simulate_period",
                                  return_value={"totals": [0.0, 1.0, 3.0],
                                                "horizon_days": 7, "n_segments": 46}), \
                mock.patch.object(smf, "snow_to_date", side_effect=td):
            f = smf.event_fair("KXCHISNOWM-26DEC", self.INFO, DEC)
        # 1.95 to date: T2 needs > 0.05 (2 of 3), T4 > 2.05 (1 of 3); T2 is
        # within the 0.1" boundary of the to-date
        self.assertEqual(f["p"], {"KXCHISNOWM-26DEC-2": round(2 / 3, 4),
                                  "KXCHISNOWM-26DEC-4": round(1 / 3, 4)})
        self.assertEqual(f["boundary"], ["KXCHISNOWM-26DEC-2"])
        self.assertEqual((f["stale_cli"], f["stale_why"], f["in_period"]),
                         (True, "snow since the last climate report", True))

    def test_no_station_no_month_or_month_over(self):
        self.assertIsNone(smf.event_fair("KXCHISNOWM-26DEC", dict(self.INFO, code=None), NOW))
        self.assertIsNone(smf.event_fair("KXCHISNOWM-BAD", self.INFO, NOW))
        self.assertIsNone(smf.event_fair("KXCHISNOWM-26SEP", self.INFO, NOW))

    def test_snowfall_history_and_kernel_through_the_rain_machinery(self):
        # two Decembers, 4" and 10", no forecast: raw atoms, then the kernel
        key = "SNOWORD"
        rm.STATIONS[key] = dict(smf.SNOW_STATIONS["ORD"], series="KXCHISNOWM")
        hist = {}
        for y, tot in ((2024, 4.0), (2025, 10.0)):
            for d in range(1, 32):
                hist[f"{y}-12-{d:02d}"] = tot / 31
        with mock.patch.object(rm, "fetch_forecast_days", return_value={}) as fc:
            sim = rmf.simulate_period(key, datetime(2026, 12, 1).date(),
                                      datetime(2026, 12, 31).date(), NOW, n_samples=300,
                                      rng=random.Random(1), hist=hist,
                                      element="snowfallAmount", kernel_sigma=0.0)
        fc.assert_called_once_with(key, NOW, element="snowfallAmount")
        self.assertEqual(sorted({round(t, 6) for t in sim["totals"]}), [4.0, 10.0])


def blend(run, windows):
    """NBE rows: a run and its 12-hour windows [(end, s12 tenths, p12 %)]."""
    return [{"runtime_utc": run.strftime("%Y-%m-%dT%H:%M:%S.000"),
             "ftime_utc": e.strftime("%Y-%m-%dT%H:%M:%S.000"), "s12": s_, "p12": p}
            for e, s_, p in windows]


class TestBlend(unittest.TestCase):
    """NOAA's blend on the days the NWS grid does not reach (Jack 2026-12-28)."""
    RUN = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    ORD = smf.SNOW_STATIONS["ORD"]
    INFO = TestFair.INFO

    def rows(self, n=20, **by_end):
        """The run's n windows, 1.2" at 60% each unless `by_end` ("d13h12") says."""
        out = []
        for i in range(n):
            e = self.RUN + timedelta(hours=24 + 12 * i)
            out.append((e, *by_end.get(e.strftime("d%dh%H"), (12, 60))))
        return blend(self.RUN, out)

    def test_whole_local_days_in_inches(self):
        d, run = smf.nbm_days(self.ORD, DEC, self.rows(d13h12=(0, 90), d14h00=(24, 30)))
        self.assertEqual(run, "2026-12-10T12:00:00+00:00")
        # the first window begins 00Z on the 11th, 18:00 CST on the 10th: the 11th
        # is whole; the last ends 12Z on the 20th, 06:00 CST: the 20th is not
        self.assertEqual(sorted(d), [f"2026-12-{k}" for k in range(11, 20)])
        self.assertAlmostEqual(d["2026-12-11"]["qpf_in"], 2.4)
        # the 13th CST, 06Z on the 13th to 06Z on the 14th: 6 hours of the window
        # to 12Z (0"), all of the one to 00Z on the 14th (2.4"), 6 hours of the
        # next (1.2")
        self.assertAlmostEqual(d["2026-12-13"]["qpf_in"], 2.4 + 0.6)
        self.assertEqual((d["2026-12-13"]["pop"], d["2026-12-13"]["complete"]), (0.9, True))

    def test_missing_windows_leave_their_days_out(self):
        for bad in ((-99, 40), (None, 40), ("", 40), (5, None), (5, -99)):
            d, _ = smf.nbm_days(self.ORD, DEC, self.rows(d14h00=bad))
            self.assertNotIn("2026-12-13", d, bad)
            self.assertIn("2026-12-14", d, bad)
            self.assertTrue(all(v["qpf_in"] >= 0 for v in d.values()))

    def test_an_old_run_no_run_and_the_days_knob(self):
        late = self.RUN + timedelta(hours=smf.NBM_MAX_AGE_H + 1)
        self.assertEqual(smf.nbm_days(self.ORD, late, self.rows()),
                         ({}, "2026-12-10T12:00:00+00:00"))
        self.assertEqual(smf.nbm_days(self.ORD, DEC, []), ({}, None))
        with mock.patch.object(smf, "NBM_DAYS", 3):
            self.assertEqual(sorted(smf.nbm_days(self.ORD, DEC, self.rows())[0]),
                             ["2026-12-11", "2026-12-12", "2026-12-13"])
        # rows of an earlier run in the same answer are not this run's
        old = [dict(r, runtime_utc="2026-12-10T00:00:00.000", s12=500) for r in self.rows()]
        self.assertEqual(smf.nbm_days(self.ORD, DEC, old + self.rows()),
                         smf.nbm_days(self.ORD, DEC, self.rows()))

    def test_snow_with_next_to_no_chance_reads_the_grids_floor(self):
        d, _ = smf.nbm_days(self.ORD, DEC, self.rows(d13h12=(1, 0), d14h00=(1, 5), d14h12=(0, 0)))
        self.assertEqual(d["2026-12-13"]["pop"], 0.2)

    def test_the_short_day_of_the_spring_clock_change_is_whole(self):
        run = datetime(2027, 3, 12, 12, 0, tzinfo=timezone.utc)
        rows = blend(run, [(run + timedelta(hours=24 + 12 * i), 1, 50) for i in range(8)])
        d, _ = smf.nbm_days(self.ORD, run + timedelta(hours=6), rows)
        self.assertEqual(d["2027-03-14"]["hours"], 23)

    def _event(self, now, rows, **kw):
        with mock.patch.object(rmf, "period_history", return_value={}), \
                mock.patch.object(smf, "nbm_rows", return_value=rows) as rd, \
                mock.patch.object(smf, "snow_to_date", return_value={
                    "mtd": 0.0, "cli_date": None, "cli_issued": None, "stale": False,
                    "why": None, "notes": []}), \
                mock.patch.object(rmf, "simulate_period", return_value={
                    "totals": [0.0], "horizon_days": 9, "n_segments": 46,
                    "extra_days": 6}) as sim:
            f = smf.event_fair("KXCHISNOWM-26DEC", self.INFO, now)
        return f, rd, sim.call_args.kwargs["extra_fc"]

    def test_the_fair_draws_them_and_says_so(self):
        f, rd, extra = self._event(DEC, self.rows())
        rd.assert_called_once_with("KORD", DEC)
        self.assertEqual(sorted(extra), [f"2026-12-{k}" for k in range(11, 20)])
        self.assertEqual((f["nbm_days"], f["nbm_run"]), (6, "2026-12-10T12:00:00+00:00"))

    def test_off_and_out_of_reach_read_nothing(self):
        with mock.patch.object(smf, "NBM_ON", False):
            f, rd, extra = self._event(DEC, self.rows())
        rd.assert_not_called()
        self.assertEqual((extra, f["nbm_run"]), ({}, None))
        f, rd, extra = self._event(datetime(2026, 11, 19, 18, 0, tzinfo=timezone.utc), self.rows())
        rd.assert_not_called()                              # December 1 is 12 days off
        _, rd, _ = self._event(datetime(2026, 11, 20, 18, 0, tzinfo=timezone.utc), self.rows())
        rd.assert_called_once()                             # 11

    def test_through_the_simulator_the_grid_wins_and_the_history_keeps_the_rest(self):
        key = "SNOWORD"
        rm.STATIONS[key] = dict(self.ORD, series="KXCHISNOWM")
        hist = {f"{y}-12-{k:02d}": 1.0 for y in (2023, 2024, 2025) for k in range(1, 32)}
        grid = {"2026-12-10": {"qpf_in": 0.0, "pop": 0.0, "complete": True},
                "2026-12-11": {"qpf_in": 0.0, "pop": 0.0, "complete": True},
                "2026-12-12": {"qpf_in": 9.0, "pop": 0.9, "complete": False}}

        def sim(**kw):
            with mock.patch.object(rm, "fetch_forecast_days", return_value=grid):
                return rmf.simulate_period(key, datetime(2026, 12, 1).date(),
                                           datetime(2026, 12, 31).date(), DEC, n_samples=200,
                                           rng=random.Random(3), hist=hist,
                                           element="snowfallAmount", kernel_sigma=0.0, **kw)
        # the 11th by the grid, 20 days of 1" history
        self.assertEqual({round(t, 6) for t in sim()["totals"]}, {20.0})
        self.assertEqual(sim()["extra_days"], 0)
        dry = {f"2026-12-{k}": {"qpf_in": 0.0, "pop": 0.0, "complete": True} for k in (12, 13)}
        s = sim(extra_fc=dict(dry, **{
            "2026-12-10": {"qpf_in": 50.0, "pop": 0.99, "complete": True},      # today
            "2026-12-11": {"qpf_in": 50.0, "pop": 0.99, "complete": True},      # the grid's
            "2026-12-14": {"qpf_in": 50.0, "pop": 0.99, "complete": False}}))   # a part day
        self.assertEqual({round(t, 6) for t in s["totals"]}, {18.0})
        self.assertEqual((s["horizon_days"], s["extra_days"]), (3, 2))
        self.assertEqual(sim(extra_fc={})["totals"], sim()["totals"])


class TestBlendRead(unittest.TestCase):
    """nbm_rows: NOAA's run, the IEM's copy behind it, its cache and a failed
    read (the module's stand-in off)."""

    def setUp(self):
        self.read = NBM_ROWS
        noaa = mock.patch.object(smf.nbm_text, "station_rows", return_value=(None, {}, "none"))
        self.noaa = noaa.start()
        self.addCleanup(noaa.stop)
        for p in (mock.patch.object(rm, "CACHE_DIR", tempfile.mkdtemp(prefix="smf_nbm_")),
                  mock.patch.dict(smf._NBM_HOLD, clear=True),
                  mock.patch.dict(smf._NOAA_ROWS, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def run_at(hours_ago):
        t = (DEC - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%S.000")
        return [{"runtime_utc": t, "ftime_utc": t, "s12": 1, "p12": 2}]

    def test_noaas_run_first_every_station_in_one_read(self):
        new = self.run_at(5)
        self.noaa.return_value = (DEC, {"KORD": new, "KBOS": self.run_at(5)}, "cached")
        with mock.patch.object(rm, "http_json") as get:
            self.assertEqual(self.read("KORD", DEC), new)
        get.assert_not_called()
        asked = self.noaa.call_args.args[0]
        self.assertLessEqual({s["icao"] for s in smf.SNOW_STATIONS.values()}, set(asked))

    def test_a_failed_noaa_read_keeps_its_last_run_and_waits(self):
        new = self.run_at(5)
        self.noaa.return_value = (DEC, {"KORD": new}, "cached")
        self.read("KORD", DEC)
        self.noaa.side_effect = RuntimeError("503")
        with mock.patch.object(rm, "http_json") as get, mock.patch.object(smf, "_log") as log:
            for m in (10, 20, 30):
                self.assertEqual(self.read("KORD", DEC + timedelta(minutes=m)), new)
            self.assertEqual((self.noaa.call_count, log.call_count), (2, 1))       # held
            self.read("KORD", DEC + timedelta(minutes=10, seconds=smf.NBM_RETRY_SECS))
            self.assertEqual(self.noaa.call_count, 3)
        get.assert_not_called()

    def test_the_iems_copy_without_noaas_and_the_newer_of_the_two_when_late(self):
        with mock.patch.object(rm, "http_json", return_value={"data": self.run_at(14)}) as get:
            self.assertEqual(self.read("KORD", DEC), self.run_at(14))              # NOAA gives none
            for age, want in ((20, 14), (13, 13), (5, 5)):
                self.noaa.return_value = (DEC, {"KORD": self.run_at(age)}, "cached")
                self.assertEqual(self.read("KORD", DEC), self.run_at(want), age)
            get.assert_called_once()                                               # its cache
            with mock.patch.object(smf.nbm_text, "ENABLE", False):
                self.assertEqual(self.read("KORD", DEC), self.run_at(14))

    def test_one_read_then_the_cache_then_the_last_good_one(self):
        good = {"data": [{"runtime_utc": "a", "ftime_utc": "b", "s12": 1, "p12": 2, "tmp": 30}]}
        want = [{"runtime_utc": "a", "ftime_utc": "b", "s12": 1, "p12": 2}]
        with mock.patch.object(rm, "http_json", return_value=good) as get:
            self.assertEqual(self.read("KORD", DEC), want)
            self.assertEqual(self.read("KORD", DEC), want)
        get.assert_called_once()
        self.assertIn("station=KORD&model=NBE", get.call_args.args[0])
        path = rm._cache_path("snownbm_KORD")
        os.utime(path, (1, 1))                                    # the cache has aged out
        for answer in ({"side_effect": RuntimeError("429")}, {"return_value": {"data": []}}):
            smf._NBM_HOLD.clear()
            with mock.patch.object(rm, "http_json", **answer) as get, \
                    mock.patch.object(smf, "_log") as log:
                self.assertEqual(self.read("KORD", DEC), want)
                self.assertEqual(self.read("KORD", DEC + timedelta(minutes=10)), want)
                self.assertEqual((get.call_count, log.call_count), (1, 1))     # held
                self.read("KORD", DEC + timedelta(seconds=smf.NBM_RETRY_SECS))
                self.assertEqual(get.call_count, 2)

    def test_no_read_and_no_cache_is_no_rows(self):
        with mock.patch.object(rm, "http_json", side_effect=RuntimeError("down")), \
                mock.patch.object(smf, "_log"):
            self.assertEqual(self.read("KBOS", DEC), [])


class TestWriter(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="smf_")
        self.path = os.path.join(self.tmp, "snow.json")
        self.events = {"KXCHISNOWM-26DEC": {"series": "KXCHISNOWM", "code": "ORD",
                                            "strikes": {"KXCHISNOWM-26DEC-8": 8.0}},
                       "KXBOSSNOWM-26DEC": {"series": "KXBOSSNOWM", "code": None,
                                            "strikes": {"KXBOSSNOWM-26DEC-8": 8.0}}}
        self.infos = {}

    def fair(self, ev, info, now):
        self.infos[ev] = info
        return {"p": {t: 0.3 for t in info["strikes"]}, "boundary": [], "mtd": 0.0,
                "cli_mtd": None, "cli_date": None, "cli_issued": None,
                "stale_cli": False, "stale_why": None, "notes": [], "horizon_days": 0,
                "nbm_days": 6, "nbm_run": "2026-12-10T12:00:00+00:00",
                "n_segments": 46, "in_period": now.month == 12}

    def _read(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_october_reads_dry_december_reads_the_snow(self):
        calls = []

        def obs(spec, now):
            calls.append(now)
            return {"wet": True, "obs_time": now.isoformat(), "phour": 0.1, "wx": "SN"}
        self.assertEqual(smf.write_fair_file(self.path, now=NOW, events=self.events,
                                             fair_fn=self.fair, obs_fn=obs), (1, 1))
        d = self._read()
        st = d["event_state"]["KXCHISNOWM-26DEC"]
        self.assertEqual((st["wet"], st["last_wet_at"]), (False, None))
        self.assertEqual(calls, [])                               # no read in October
        self.assertEqual(d["event_state"]["KXBOSSNOWM-26DEC"]["error"], "no station")
        self.assertEqual(d["markets"]["KXCHISNOWM-26DEC-8"]["p"], 0.3)
        # in December it snows: wet, remembered, and handed to the fair
        smf.write_fair_file(self.path, now=DEC, events=self.events, fair_fn=self.fair,
                            obs_fn=obs)
        st = self._read()["event_state"]["KXCHISNOWM-26DEC"]
        self.assertEqual((st["wet"], st["last_wet_at"]), (True, DEC.isoformat()))
        self.assertEqual(self.infos["KXCHISNOWM-26DEC"]["last_wet_at"], DEC.isoformat())
        self.assertEqual(self._read()["model"]["kernel_sigma"], smf.KERNEL_SIGMA)
        self.assertEqual(self._read()["model"]["nbm_days_max"], smf.NBM_DAYS)
        self.assertEqual((st["nbm_days"], st["nbm_run"]), (6, "2026-12-10T12:00:00+00:00"))

    def test_events_hourly_and_at_once_for_a_new_feed_series(self):
        calls = []

        def reader(path, params):
            calls.append(params["series_ticker"])
            return {"markets": [market("KXCHISNOWM-26DEC", 8)]
                    if params["series_ticker"] == "KXCHISNOWM" else []}
        kw = dict(fair_fn=self.fair, obs_fn=lambda s, n: {"wet": False, "obs_time": None,
                                                          "phour": 0, "wx": ""})
        with mock.patch.object(smf, "SERIES", ("KXCHISNOWM",)):
            smf.write_fair_file(self.path, now=NOW, get_json=reader, **kw)
            smf.write_fair_file(self.path, now=NOW + timedelta(minutes=30),
                                get_json=reader, **kw)
            self.assertEqual(calls, ["KXCHISNOWM"])
            smf.write_fair_file(self.path, now=NOW + timedelta(minutes=31), get_json=reader,
                                extra_series=("KXBUFSNOWM",), **kw)
            self.assertEqual(calls, ["KXCHISNOWM", "KXCHISNOWM", "KXBUFSNOWM"])
            self.assertEqual(self._read()["events_series"], ["KXCHISNOWM", "KXBUFSNOWM"])
            smf.write_fair_file(self.path, now=NOW + timedelta(minutes=62), get_json=reader,
                                extra_series=("KXBUFSNOWM",), **kw)
            self.assertEqual(len(calls), 3)                       # read at +31
            smf.write_fair_file(self.path, now=NOW + timedelta(minutes=92), get_json=reader,
                                extra_series=("KXBUFSNOWM",), **kw)
            self.assertEqual(len(calls), 5)                       # the hour


# ---- AUTO STATIONS (Jack 2026-12-17: "make sibling precip, snow, and tornado series
# autoquote too"): made-up dashboard rows, IEM records and climate reports
TWC = [{"icao": "KSLC", "name": "Salt Lake City", "tz": "America/Denver"},
       {"icao": "KORD", "name": "Chicago (O'Hare)", "tz": "America/Chicago"},
       {"icao": "KMDW", "name": "Chicago (Midway)", "tz": "America/Chicago"},
       {"icao": "KCLT", "name": "Charlotte", "tz": "America/New_York"},
       {"icao": "KSGF", "name": "Springfield", "tz": "America/Chicago"},
       {"icao": "PHNL", "name": "Honolulu", "tz": "Pacific/Honolulu"}]
IEM = {"SLC": [{"id": "SLC", "state": "UT", "network": "WFO", "online": True,
                "latitude": 40.77, "longitude": -111.95, "name": "Salt Lake City"},
               {"id": "SLC", "state": "UT", "network": "UT_ASOS", "online": True,
                "latitude": 40.78, "longitude": -111.97, "name": "SALT LAKE CITY INTL"}],
       "SGF": [{"id": "SGF", "state": "MO", "network": "MO_ASOS", "online": True,
                "latitude": 37.24, "longitude": -93.39, "name": "SPRINGFIELD"}]}


def _reports(*rows):
    """Climate report rows (valid, snow, snow_month), oldest first."""
    return [{"valid": v, "snow": s_, "snow_month": m} for v, s_, m in rows]


GOOD_CLI = _reports(("2026-12-08", 0.4, 5.4), ("2026-12-09", "T", 5.4), ("2026-12-10", "M", "M"))


class TestAutoStations(unittest.TestCase):
    def setUp(self):
        for d in (smf.AUTO_SPECS, smf.AUTO_UNRESOLVED, smf._AUTO_PLACE):
            d.clear()
            self.addCleanup(d.clear)
        p = mock.patch.object(smf, "AUTO_STATIONS", True)
        p.start()
        self.addCleanup(p.stop)
        self.cli = GOOD_CLI
        self._real = smf.resolve_station          # (one test swaps the module's)

    def resolve(self, place, secondary="", now=DEC, iem=None):
        return self._real(place, secondary, now, rows=TWC,
                                   iem_fn=lambda c: (IEM if iem is None else iem).get(c, []),
                                   cli_fn=lambda icao, y: self.cli)

    def test_a_city_on_the_dashboard_list_with_every_check_passing(self):
        spec, why = self.resolve("Salt Lake City")
        self.assertEqual(why, "")
        self.assertEqual({k: spec[k] for k in ("code", "icao", "iem", "net", "lat", "lon", "tz", "auto")},
                         {"code": "SLC", "icao": "KSLC", "iem": "SLC", "net": "UT_ASOS",
                          "lat": 40.78, "lon": -111.97, "tz": "America/Denver", "auto": True})
        # the market's own station sentence, when it has one, must name the same station
        self.assertIsNotNone(self.resolve(
            "Salt Lake City", "The weather station for this market is Salt Lake City "
            "International Airport, Utah (KSLC; NWS climate report CLISLC).")[0])
        spec, why = self.resolve("Salt Lake City", "... (KOGD; NWS climate report CLIOGD).")
        self.assertIsNone(spec)
        self.assertIn("KOGD", why)

    def test_a_hand_row_wins(self):
        spec, why = self.resolve("Charlotte, NC")                 # no IEM row needed
        self.assertEqual((spec["code"], spec["name"], spec.get("auto")),
                         ("CLT", "Charlotte Douglas Intl", None))
        spec, why = self.resolve("Charlotte, SC")                 # ...but its state is checked
        self.assertIsNone(spec)
        self.assertIn("is in NC", why)

    def test_a_station_the_list_no_longer_names_is_resolved_again(self):
        import twc_stations
        calls = []

        def res(place, secondary, now):
            calls.append(place)
            return self.resolve(place)
        self.assertEqual(smf.auto_code("Salt Lake City", "", DEC, res), "SLC")
        with mock.patch.object(twc_stations, "stations", return_value=TWC):
            self.assertEqual(smf.auto_code("Salt Lake City", "", DEC, res), "SLC")
        with mock.patch.object(twc_stations, "stations", return_value=[]):      # unreadable
            self.assertEqual(smf.auto_code("Salt Lake City", "", DEC, res), "SLC")
        self.assertEqual(calls, ["Salt Lake City"])
        moved = [dict(r, icao="KOGD") if r["icao"] == "KSLC" else r for r in TWC]
        with mock.patch.object(twc_stations, "stations", return_value=moved):
            self.assertIsNone(smf.auto_code(
                "Salt Lake City", "", DEC,
                lambda p_, s_, n: self._real(p_, s_, n, rows=moved, iem_fn=lambda c: [],
                                             cli_fn=lambda i, y: GOOD_CLI)))
        self.assertNotIn("SLC", smf.AUTO_SPECS)
        self.assertIn("Salt Lake City", smf.AUTO_UNRESOLVED)

    def test_what_stands_aside(self):
        for place, word in (("Chicago", "no one station"),         # O'Hare and Midway
                            ("Buffalo", "no one station"),         # not on the list
                            ("Honolulu", "outside the lower 48"),
                            ("Springfield, IL", "is in MO")):      # the list's is Missouri's
            spec, why = self.resolve(place)
            self.assertIsNone(spec, place)
            self.assertIn(word, why)
        self.assertIsNone(smf.resolve_station("Salt Lake City", "", DEC, rows=[])[0])   # no list
        # the IEM does not have it as one online ASOS station
        off = {"SLC": [dict(IEM["SLC"][1], online=False)]}
        self.assertIn("no one online ASOS", self.resolve("Salt Lake City", iem=off)[1])
        self.assertIn("no one online ASOS", self.resolve("Salt Lake City", iem={})[1])

        def boom(code):
            raise RuntimeError("down")
        self.assertIn("could not be read", smf.resolve_station(
            "Salt Lake City", "", DEC, rows=TWC, iem_fn=boom, cli_fn=lambda i, y: GOOD_CLI)[1])

    def test_the_climate_report_must_carry_snowfall(self):
        # an afternoon's preliminary report has none: an earlier one of the window is enough
        self.assertIsNotNone(self.resolve("Salt Lake City")[0])
        self.cli = _reports(("2026-12-08", "M", "M"), ("2026-12-09", "M", "M"))
        self.assertIn("carry no snowfall", self.resolve("Salt Lake City")[1])
        self.cli = _reports(("2026-11-20", 0.4, 5.4))             # weeks old
        self.assertIn("no climate report in the last", self.resolve("Salt Lake City")[1])
        self.cli = []
        self.assertIn("no climate report in the last", self.resolve("Salt Lake City")[1])

    def test_resolved_once_and_retried_only_after_a_while(self):
        calls = []

        def res(place, secondary, now):
            calls.append(place)
            return (None, "nope") if place == "Buffalo" else self.resolve(place)
        self.assertEqual(smf.auto_code("Salt Lake City", "", DEC, res), "SLC")
        self.assertEqual(smf.auto_code("Salt Lake City", "", DEC, res), "SLC")
        self.assertEqual(smf.AUTO_SPECS["SLC"]["place"], "Salt Lake City")
        self.assertIsNone(smf.auto_code("Buffalo", "", DEC, res))
        self.assertIsNone(smf.auto_code("Buffalo", "", DEC + timedelta(hours=1), res))
        self.assertEqual(calls, ["Salt Lake City", "Buffalo"])
        self.assertEqual(smf.AUTO_UNRESOLVED["Buffalo"]["why"], "nope")
        smf.auto_code("Buffalo", "", DEC + timedelta(seconds=smf.AUTO_RETRY_SECS + 60), res)
        self.assertEqual(calls.count("Buffalo"), 2)
        # a resolver that blows up is a place that stands aside, never an error
        self.assertIsNone(smf.auto_code("Denver West", "", DEC, lambda *a: 1 / 0))
        with mock.patch.object(smf, "AUTO_STATIONS", False):
            self.assertIsNone(smf.auto_code("Salt Lake City", "", DEC, res))
            self.assertIsNone(smf.station_spec("SLC"))            # off: hand rows only
        self.assertEqual(smf.station_spec("SLC")["icao"], "KSLC")
        self.assertEqual(smf.station_spec("ORD")["icao"], "KORD")

    def test_a_new_city_series_is_priced_and_survives_a_restart(self):
        tmp = tempfile.mkdtemp(prefix="smf_auto_")
        path = os.path.join(tmp, "snow.json")

        def reader(_path, params):
            s_ = params["series_ticker"]
            return {"markets": [market("KXSLCSNOWM-26DEC", 8, place="Salt Lake City")]
                    if s_ == "KXSLCSNOWM" else
                    [market("KXBUFSNOWM-26DEC", 8, place="Buffalo")] if s_ == "KXBUFSNOWM" else []}
        seen = []

        def fair(ev, info, now):
            seen.append((ev, info["code"], smf.station_spec(info["code"])["icao"]))
            return {"p": {t: 0.3 for t in info["strikes"]}, "boundary": [], "mtd": 0.0,
                    "cli_mtd": None, "cli_date": None, "cli_issued": None, "stale_cli": False,
                    "stale_why": None, "notes": [], "horizon_days": 0, "n_segments": 46,
                    "in_period": True}
        kw = dict(fair_fn=fair, obs_fn=lambda s, n: {"wet": False, "obs_time": None,
                                                     "phour": 0, "wx": ""})
        with mock.patch.object(smf, "SERIES", ()), \
                mock.patch.object(smf, "resolve_station",
                                  side_effect=lambda p, s, n: self.resolve(p)):
            self.assertEqual(smf.write_fair_file(path, now=DEC, get_json=reader,
                                                 extra_series=("KXSLCSNOWM", "KXBUFSNOWM"), **kw),
                             (1, 1))
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(seen, [("KXSLCSNOWM-26DEC", "SLC", "KSLC")])
        self.assertEqual(d["markets"]["KXSLCSNOWM-26DEC-8"]["p"], 0.3)
        self.assertEqual(d["event_state"]["KXBUFSNOWM-26DEC"]["error"], "no station")
        self.assertEqual(d["auto_stations"]["SLC"]["icao"], "KSLC")
        self.assertIn("Buffalo", d["auto_unresolved"])
        # a new process: the resolved station comes back from the file, with no lookup
        for dd in (smf.AUTO_SPECS, smf.AUTO_UNRESOLVED, smf._AUTO_PLACE):
            dd.clear()
        with mock.patch.object(smf, "SERIES", ()), \
                mock.patch.object(smf, "resolve_station", side_effect=AssertionError("no lookup")):
            self.assertEqual(smf.write_fair_file(path, now=DEC + timedelta(minutes=5),
                                                 get_json=reader,
                                                 extra_series=("KXSLCSNOWM", "KXBUFSNOWM"), **kw),
                             (1, 1))
        self.assertEqual(seen[-1], ("KXSLCSNOWM-26DEC", "SLC", "KSLC"))

    def test_an_auto_station_needs_a_long_snowfall_record(self):
        smf.AUTO_SPECS["SLC"] = dict(self.resolve("Salt Lake City")[0])
        info = {"series": "KXSLCSNOWM", "code": "SLC", "strikes": {"KXSLCSNOWM-26DEC-2": 2.0}}

        def sim(n):
            return lambda *a, **k: {"totals": [0.0, 1.0, 3.0, 5.0], "horizon_days": 0,
                                    "n_segments": n}
        with mock.patch.object(rmf, "period_history", return_value={}), \
                mock.patch.object(rmf, "simulate_period", side_effect=sim(smf.AUTO_MIN_SEGMENTS)):
            self.assertEqual(smf.event_fair("KXSLCSNOWM-26DEC", info, NOW)["p"],
                             {"KXSLCSNOWM-26DEC-2": 0.5})
        with mock.patch.object(rmf, "period_history", return_value={}), \
                mock.patch.object(rmf, "simulate_period",
                                  side_effect=sim(smf.AUTO_MIN_SEGMENTS - 1)):
            with self.assertRaises(ValueError):
                smf.event_fair("KXSLCSNOWM-26DEC", info, NOW)
            # a hand row's short record is the hand row's business (Denver: 34)
            self.assertIsNotNone(smf.event_fair(
                "KXCHISNOWM-26DEC", {"series": "KXCHISNOWM", "code": "ORD",
                                     "strikes": {"KXCHISNOWM-26DEC-2": 2.0}}, NOW))


if __name__ == "__main__":
    unittest.main()
