"""Tests for rain_monthly_fair.py (monthly rain fair values for
incentive_mm's KXRAIN<CITY>M gate, 2026-10-01). No network: rain_monthly's
fetches are mocked."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import rain_monthly as rm
import rain_monthly_fair as rmf

# MODEL GUIDANCE (2026-11-28) reads Open-Meteo: no test here touches it unless it says so
_NO_MODEL = mock.patch.object(rm, "fetch_model_days", lambda c, n: {})


def setUpModule():
    _NO_MODEL.start()


def tearDownModule():
    _NO_MODEL.stop()

NOW = datetime(2026, 10, 1, 22, 0, tzinfo=timezone.utc)
RULES = ("If the total precipitation at CLIORD in Chicago in Oct 2026 is strictly "
         "greater than {k} inches, then the market resolves to Yes.")


def market(ev, k, code="ORD", strike_type="greater"):
    return {"event_ticker": ev, "ticker": f"{ev}-{k}", "floor_strike": k,
            "strike_type": strike_type,
            "rules_primary": RULES.format(k=k).replace("CLIORD", f"CLI{code}")}


class TestStations(unittest.TestCase):

    def test_station_from_the_rules(self):
        self.assertEqual(rmf.station_code(RULES.format(k=3)), "ORD")
        self.assertEqual(rmf.station_code("total precipitation at CLIAUS in Austin"), "AUS")
        self.assertIsNone(rmf.station_code("total precipitation in Chicago"))
        self.assertIsNone(rmf.station_code(""))
        # KXRAINNYCM names the place, not a CLI product
        self.assertEqual(rmf.station_code(
            "If the total precipitation at Central Park, New York City in Oct 2026 "
            "is strictly greater than 2 inches"), "NYC")

    def test_station_table(self):
        # O'Hare for October's KXRAINCHIM; the verified July stations stay
        self.assertEqual(rmf.CLI_STATIONS["ORD"]["icao"], "KORD")
        self.assertEqual(rmf.CLI_STATIONS["ORD"]["net"], "IL_ASOS")
        self.assertEqual(rmf.CLI_STATIONS["AUS"]["icao"], "KAUS")
        self.assertEqual(rmf.CLI_STATIONS["MDW"]["icao"], "KMDW")
        self.assertEqual(rmf.CLI_STATIONS["SPG"]["icao"], "KSPG")
        for spec in rmf.CLI_STATIONS.values():
            for k in ("icao", "iem", "net", "lat", "lon", "tz"):
                self.assertIn(k, spec)
        # every code the October rules name (2026-10-01, "add all the
        # cities"), plus Central Park for KXRAINNYCM
        for code in ("AUS", "ORD", "CLL", "CMH", "DFW", "DEN", "HOU", "LAX", "LEX",
                     "MIA", "MKE", "PVD", "SEA", "SFO", "SPG", "NYC",
                     # the six November cities (2026-10-26)
                     "ATL", "BOS", "DCA", "IND", "MSP", "MSY"):
            self.assertIn(code, rmf.CLI_STATIONS, code)
            self.assertEqual(rmf.CLI_STATIONS[code]["icao"], "K" + code, code)
        self.assertEqual(rmf.CLI_STATIONS["LAX"]["tz"], "US/Pacific")
        self.assertEqual(rmf.CLI_STATIONS["CLL"]["net"], "TX_ASOS")
        self.assertEqual(rmf.CLI_STATIONS["DCA"]["net"], "VA_ASOS")
        self.assertEqual(rmf.CLI_STATIONS["MSY"]["tz"], "US/Central")
        self.assertEqual(len(rmf.SERIES), 22)

    def test_events_from_the_signed_reader(self):
        books = {"KXRAINCHIM": [market("KXRAINCHIM-26OCT", 3), market("KXRAINCHIM-26OCT", 4),
                                market("KXRAINCHIM-26OCT", 5, strike_type="between")],
                 "KXRAINAUSM": [market("KXRAINAUSM-26OCT", 1, code="AUS"),
                                market("KXRAINAUSM-26OCT", 2, code="ATT")]}
        calls = []

        def reader(path, params):
            calls.append((path, params["series_ticker"], params["status"]))
            return {"markets": books.get(params["series_ticker"], [])}
        with mock.patch.object(rmf, "SERIES", ("KXRAINCHIM", "KXRAINAUSM")), \
                mock.patch.object(rmf, "PERIOD_SERIES", ()):
            ev = rmf.fetch_events(reader)
        self.assertEqual(ev["KXRAINCHIM-26OCT"],
                         {"series": "KXRAINCHIM", "code": "ORD",
                          "strikes": {"KXRAINCHIM-26OCT-3": 3.0, "KXRAINCHIM-26OCT-4": 4.0}})
        self.assertIsNone(ev["KXRAINAUSM-26OCT"]["code"])        # codes disagree
        self.assertEqual(calls, [("/markets", "KXRAINCHIM", "open"),
                                 ("/markets", "KXRAINAUSM", "open")])


class TestObservations(unittest.TestCase):
    SPEC = rmf.CLI_STATIONS["ORD"]

    def _obs(self, row=None, err=False):
        def fake(url, post_body=None, tries=3):
            if err:
                raise RuntimeError("down")
            return {"data": [row or {}]}
        with mock.patch.object(rm, "http_json", side_effect=fake):
            return rmf.obs_state(self.SPEC, NOW)

    def test_wet_dry_and_unknown(self):
        t = (NOW - timedelta(minutes=9)).strftime("%Y-%m-%dT%H:%M:%SZ")
        o = self._obs({"utc_valid": t, "phour": 0.13, "wxcodes": "RA BR"})
        self.assertEqual((o["wet"], o["phour"]), (True, 0.13))
        self.assertTrue(self._obs({"utc_valid": t, "phour": 0, "wxcodes": "-TSRA"})["wet"])
        self.assertTrue(self._obs({"utc_valid": t, "phour": None, "wxcodes": "VCSH"})["wet"])
        self.assertFalse(self._obs({"utc_valid": t, "phour": 0, "wxcodes": "BR"})["wet"])
        self.assertFalse(self._obs({"utc_valid": t, "phour": 0, "wxcodes": ""})["wet"])
        old = (NOW - timedelta(minutes=rmf.OBS_MAX_AGE_MIN + 1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertIsNone(self._obs({"utc_valid": old, "phour": 0})["wet"])     # stale
        self.assertIsNone(self._obs({"phour": 0})["wet"])                       # no time
        self.assertIsNone(self._obs(err=True)["wet"])                           # feed down


class TestFair(unittest.TestCase):

    def test_prices_the_rungs_from_the_model(self):
        info = {"series": "KXRAINCHIM", "code": "ORD",
                "strikes": {"KXRAINCHIM-26OCT-1": 1.0, "KXRAINCHIM-26OCT-3": 3.0,
                            "KXRAINCHIM-26OCT-5": 5.0}}
        totals = sorted([0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0])
        seen = {}

        def mtd(key, y, m, now):
            seen["mtd"] = (key, y, m)
            return {"mtd": 0.97, "cli_mtd": 0.41, "cli_date": "2026-10-01", "stale": False,
                    "pday": 0.53, "notes": []}

        def sim(key, y, m, now, n_samples=None, rng=None):
            seen["sim"] = (key, n_samples)
            return {"totals": totals, "horizon_days": 3, "n_segments": 46}
        with mock.patch.object(rm, "effective_mtd", side_effect=mtd), \
                mock.patch.object(rm, "simulate_remaining", side_effect=sim):
            f = rmf.event_fair("KXRAINCHIM-26OCT", info, NOW, n_samples=500)
        self.assertEqual(seen["mtd"], ("CLIORD", 2026, 10))
        self.assertEqual(seen["sim"], ("CLIORD", 500))
        self.assertEqual(rm.STATIONS["CLIORD"]["icao"], "KORD")
        want = rm.price_rungs(0.97, totals, [1.0, 3.0, 5.0])
        self.assertEqual(f["p"], {"KXRAINCHIM-26OCT-1": round(want[1.0], 4),
                                  "KXRAINCHIM-26OCT-3": round(want[3.0], 4),
                                  "KXRAINCHIM-26OCT-5": round(want[5.0], 4)})
        self.assertEqual(f["boundary"], ["KXRAINCHIM-26OCT-1"])   # 0.97 vs 1.0
        self.assertEqual((f["model_days"], f["models"]), (0, []))   # a run that priced no day
        self.assertEqual((f["mtd"], f["stale_cli"], f["horizon_days"]), (0.97, False, 3))

    def test_a_month_not_started_has_no_to_date_reads(self):
        # Jack 2026-11-27: "fix the 4 cities with no fair" -- IEM's December
        # daily read 502'd for CLL / CMH / DFW / DEN at 12:37Z 11/27. Before
        # the month's 1st (the station's date) the to-date is 0 with no reads
        info = {"series": "KXRAINCHIM", "code": "ORD",
                "strikes": {"KXRAINCHIM-26DEC-1": 1.0, "KXRAINCHIM-26DEC-3": 3.0}}
        totals = sorted([0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0])
        sim = lambda key, y, m, now, n_samples=None, rng=None: {
            "totals": totals, "horizon_days": 4, "n_segments": 46}
        thanks = datetime(2026, 11, 27, 12, 37, tzinfo=timezone.utc)
        boom = mock.Mock(side_effect=RuntimeError("502 Server Error: Bad Gateway"))
        with mock.patch.object(rm, "effective_mtd", boom),                 mock.patch.object(rm, "simulate_remaining", side_effect=sim):
            f = rmf.event_fair("KXRAINCHIM-26DEC", info, thanks, n_samples=500)
            boom.assert_not_called()
            want = rm.price_rungs(0.0, totals, [1.0, 3.0])
            self.assertEqual(f["p"], {"KXRAINCHIM-26DEC-1": round(want[1.0], 4),
                                      "KXRAINCHIM-26DEC-3": round(want[3.0], 4)})
            self.assertEqual((f["mtd"], f["stale_cli"], f["boundary"]), (0.0, False, []))
            # 23:30 CST Nov 30 is still November in Chicago: no reads
            rmf.event_fair("KXRAINCHIM-26DEC", info,
                           datetime(2026, 12, 1, 5, 30, tzinfo=timezone.utc))
            boom.assert_not_called()
            # 00:30 CST Dec 1: the month's to-date is read (and here fails)
            with self.assertRaises(RuntimeError):
                rmf.event_fair("KXRAINCHIM-26DEC", info,
                               datetime(2026, 12, 1, 6, 30, tzinfo=timezone.utc))
            self.assertEqual(boom.call_count, 1)
            # the kill switch reads before the month too
            with mock.patch.object(rmf, "MONTHLY_BEFORE_NO_READ", False):
                with self.assertRaises(RuntimeError):
                    rmf.event_fair("KXRAINCHIM-26DEC", info, thanks)
            self.assertEqual(boom.call_count, 2)

    def test_unknown_station_or_month_is_no_fair(self):
        info = {"series": "KXRAINCHIM", "code": "XYZ", "strikes": {"KXRAINCHIM-26OCT-3": 3.0}}
        self.assertIsNone(rmf.event_fair("KXRAINCHIM-26OCT", info, NOW))
        info["code"] = "ORD"
        self.assertIsNone(rmf.event_fair("KXRAINCHIM-BAD", info, NOW))
        self.assertIsNone(rmf.event_fair("KXRAINCHIM-26OCT", dict(info, strikes={}), NOW))


class TestWriter(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rmf_")
        self.path = os.path.join(self.tmp, "fair.json")
        self.events = {"KXRAINCHIM-26OCT": {"series": "KXRAINCHIM", "code": "ORD",
                                            "strikes": {"KXRAINCHIM-26OCT-3": 3.0,
                                                        "KXRAINCHIM-26OCT-4": 4.0}},
                       "KXRAINAUSM-26OCT": {"series": "KXRAINAUSM", "code": None,
                                            "strikes": {"KXRAINAUSM-26OCT-1": 1.0}}}

    @staticmethod
    def fair(ev, info, now):
        return {"p": {t: 0.5 for t in info["strikes"]}, "boundary": ["KXRAINCHIM-26OCT-3"],
                "mtd": 2.97, "cli_mtd": 2.9, "cli_date": "2026-10-09", "stale_cli": False,
                "pday": 0.07, "notes": [], "horizon_days": 7, "n_segments": 46}

    def _write(self, now, wet):
        obs = {"wet": wet, "obs_time": now.isoformat(), "phour": 0.1 if wet else 0.0,
               "wx": "RA" if wet else ""}
        return rmf.write_fair_file(self.path, now=now, events=self.events,
                                   fair_fn=self.fair, obs_fn=lambda spec, n: obs)

    def _read(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_markets_state_missing_and_the_wet_memory(self):
        self.assertEqual(self._write(NOW, True), (1, 1))
        d = self._read()
        self.assertEqual(d["missing"], ["KXRAINAUSM-26OCT"])          # no station
        self.assertEqual(d["event_state"]["KXRAINAUSM-26OCT"]["error"], "no station")
        m = d["markets"]["KXRAINCHIM-26OCT-3"]
        self.assertEqual((m["event"], m["p"], m["boundary"]), ("KXRAINCHIM-26OCT", 0.5, True))
        self.assertFalse(d["markets"]["KXRAINCHIM-26OCT-4"]["boundary"])
        st = d["event_state"]["KXRAINCHIM-26OCT"]
        self.assertEqual((st["wet"], st["mtd"], st["last_wet_at"]), (True, 2.97, NOW.isoformat()))
        # 40 minutes later it is dry: the last wet observation is kept for
        # the gate's drying window
        later = NOW + timedelta(minutes=40)
        self._write(later, False)
        st = self._read()["event_state"]["KXRAINCHIM-26OCT"]
        self.assertEqual((st["wet"], st["last_wet_at"]), (False, NOW.isoformat()))
        self.assertEqual(self._read()["model"]["boundary_in"], rmf.BOUNDARY_IN)

    def test_the_model_guidance_rides_into_the_file(self):
        # Jack 2026-11-28: "Yes, build it" -- the event's state says how many days past
        # the NWS horizon a model run priced, and which runs; the model block its knobs
        base = self.fair

        def fair(ev, info, now):
            return dict(base(ev, info, now), model_days=8, models=["ecmwf_ifs025", "gfs_seamless"],
                        model_scale=0.65)
        rmf.write_fair_file(self.path, now=NOW, events=self.events, fair_fn=fair,
                            obs_fn=lambda spec, n: {"wet": False, "obs_time": NOW.isoformat(),
                                                    "phour": 0.0, "wx": ""})
        d = self._read()
        st = d["event_state"]["KXRAINCHIM-26OCT"]
        self.assertEqual((st["model_days"], st["models"], st["model_scale"]),
                         (8, ["ecmwf_ifs025", "gfs_seamless"], 0.65))
        self.assertEqual(d["model"]["model_guide"], rm.MODEL_GUIDE)
        self.assertEqual(d["model"]["model_guide_models"], list(rm.MODEL_GUIDE_MODELS))
        self.assertEqual(d["model"]["model_guide_weights"], [list(x) for x in rm.MODEL_GUIDE_WEIGHTS])
        self.assertEqual(d["model"]["model_guide_sigma"], rm.MODEL_GUIDE_SIGMA)
        self.assertEqual(d["model"]["model_guide_max_hours"], rm.MODEL_GUIDE_MAX_HOURS)
        self.assertEqual(d["model"]["model_guide_station_scale"], rm.MODEL_GUIDE_STATION_SCALE)
        self.assertEqual(d["model"]["model_guide_in_nws"], rm.MODEL_GUIDE_IN_NWS)

    def test_a_month_that_has_not_started_reads_dry(self):
        # Jack 2026-11-26 ("make sure ALL the rain month cities would be
        # picked up"): raining at O'Hare on Thanksgiving, the December event
        # reads dry -- November rain is not December's, and the December
        # programs end before Dec 1 -- while November's is wet and remembers
        # it; from Dec 1 (Chicago's date) the weather counts again
        ev = {"KXRAINCHIM-26NOV": {"series": "KXRAINCHIM", "code": "ORD",
                                   "strikes": {"KXRAINCHIM-26NOV-3": 3.0}},
              "KXRAINCHIM-26DEC": {"series": "KXRAINCHIM", "code": "ORD",
                                   "strikes": {"KXRAINCHIM-26DEC-3": 3.0}}}
        thanks = datetime(2026, 11, 26, 17, 35, tzinfo=timezone.utc)

        def write(now):
            obs = {"wet": True, "obs_time": now.isoformat(), "phour": 0.1, "wx": "RA"}
            rmf.write_fair_file(self.path, now=now, events=ev, fair_fn=self.fair,
                                obs_fn=lambda spec, n: obs)
            st = self._read()["event_state"]
            return st["KXRAINCHIM-26NOV"], st["KXRAINCHIM-26DEC"]
        # the kill switch: December reads the weather and remembers it
        with mock.patch.object(rmf, "MONTHLY_BEFORE_DRY", False):
            nov, dec = write(thanks)
        self.assertEqual((dec["wet"], dec["last_wet_at"]), (True, thanks.isoformat()))
        # the rule: dry, no observation, the remembered November rain dropped
        later = thanks + timedelta(minutes=10)
        nov, dec = write(later)
        self.assertEqual((dec["wet"], dec["obs_time"], dec["last_wet_at"]), (False, None, None))
        self.assertEqual((nov["wet"], nov["last_wet_at"]), (True, later.isoformat()))
        self.assertIn("KXRAINCHIM-26DEC-3", self._read()["markets"])
        # 23:30 CST Nov 30 (05:30Z Dec 1) is still November in Chicago
        nov, dec = write(datetime(2026, 12, 1, 5, 30, tzinfo=timezone.utc))
        self.assertEqual((dec["wet"], dec["last_wet_at"]), (False, None))
        # 00:30 CST Dec 1: December's own rain stands it aside
        dec1 = datetime(2026, 12, 1, 6, 30, tzinfo=timezone.utc)
        nov, dec = write(dec1)
        self.assertEqual((dec["wet"], dec["last_wet_at"]), (True, dec1.isoformat()))

    def test_a_failing_fair_is_missing_not_fatal(self):
        def boom(ev, info, now):
            raise RuntimeError("acis down")
        n = rmf.write_fair_file(self.path, now=NOW, events=self.events, fair_fn=boom,
                                obs_fn=lambda s, n: {"wet": False, "obs_time": None,
                                                     "phour": 0, "wx": ""})
        self.assertEqual(n, (0, 2))
        self.assertEqual(self._read()["markets"], {})

    def test_a_failed_read_keeps_the_last_fair_for_30_minutes(self):
        # the 11/27 12:37Z 502s: an event whose fair fails keeps the last
        # file's markets, fetched_at unchanged, inside CARRY_MAX_MIN (the
        # IMM's 30-minute staleness line); past it they are dropped
        obs = lambda s, n: {"wet": False, "obs_time": None, "phour": 0, "wx": ""}

        def boom(ev, info, now):
            raise RuntimeError("502 Server Error: Bad Gateway")
        rmf.write_fair_file(self.path, now=NOW, events=self.events, fair_fn=self.fair,
                            obs_fn=obs)
        later = NOW + timedelta(minutes=16)
        self.assertEqual(rmf.write_fair_file(self.path, now=later, events=self.events,
                                             fair_fn=boom, obs_fn=obs), (0, 2))
        d = self._read()
        self.assertEqual(sorted(d["markets"]), ["KXRAINCHIM-26OCT-3", "KXRAINCHIM-26OCT-4"])
        m = d["markets"]["KXRAINCHIM-26OCT-3"]
        self.assertEqual((m["p"], m["boundary"], m["fetched_at"]), (0.5, True, NOW.isoformat()))
        st = d["event_state"]["KXRAINCHIM-26OCT"]
        self.assertEqual((st["error"], st["carried"], st["mtd"], st["stale_cli"]),
                         ("no fair", 2, 2.97, False))
        self.assertEqual(d["missing"], ["KXRAINAUSM-26OCT", "KXRAINCHIM-26OCT"])
        self.assertNotIn("carried", d["event_state"]["KXRAINAUSM-26OCT"])   # no station
        # 31 minutes after the fetch: past the line, dropped
        rmf.write_fair_file(self.path, now=NOW + timedelta(minutes=31), events=self.events,
                            fair_fn=boom, obs_fn=obs)
        self.assertEqual(self._read()["markets"], {})
        # the kill switch drops them at once
        rmf.write_fair_file(self.path, now=NOW, events=self.events, fair_fn=self.fair,
                            obs_fn=obs)
        with mock.patch.object(rmf, "CARRY_MAX_MIN", 0):
            rmf.write_fair_file(self.path, now=later, events=self.events, fair_fn=boom,
                                obs_fn=obs)
        self.assertEqual(self._read()["markets"], {})

    def test_events_cached_for_an_hour(self):
        calls = []

        def reader(path, params):
            calls.append(params["series_ticker"])
            return {"markets": [market("KXRAINCHIM-26OCT", 3)]
                    if params["series_ticker"] == "KXRAINCHIM" else []}
        kw = dict(fair_fn=self.fair, obs_fn=lambda s, n: {"wet": False, "obs_time": None,
                                                          "phour": 0, "wx": ""})
        with mock.patch.object(rmf, "SERIES", ("KXRAINCHIM",)), \
                mock.patch.object(rmf, "PERIOD_SERIES", ()):
            rmf.write_fair_file(self.path, now=NOW, get_json=reader, **kw)
            rmf.write_fair_file(self.path, now=NOW + timedelta(minutes=30), get_json=reader, **kw)
            self.assertEqual(calls, ["KXRAINCHIM"])
            rmf.write_fair_file(self.path, now=NOW + timedelta(minutes=61), get_json=reader, **kw)
            self.assertEqual(calls, ["KXRAINCHIM", "KXRAINCHIM"])
            # a period series the bot's feed shows that the cached read
            # lacks: re-read at once, not at the hour
            rmf.write_fair_file(self.path, now=NOW + timedelta(minutes=62),
                                get_json=reader, period_series=["KXRAINNAPAM"], **kw)
            self.assertEqual(calls, ["KXRAINCHIM", "KXRAINCHIM", "KXRAINCHIM",
                                     "KXRAINNAPAM"])
            self.assertEqual(self._read()["events_series"], ["KXRAINCHIM", "KXRAINNAPAM"])
            rmf.write_fair_file(self.path, now=NOW + timedelta(minutes=63),
                                get_json=reader, period_series=["KXRAINNAPAM"], **kw)
            self.assertEqual(len(calls), 4)

    def test_a_restart_never_drops_a_series(self):
        # 11/27 13:58Z: the restarted bot's first pass passed no extra cities
        # (its programs feed had not refreshed yet) past the events hour, and
        # the 14 auto-enrolled cities fell out of the file for ten minutes.
        # Every series the last file carried is read along with this write's
        calls = []

        def reader(path, params):
            calls.append(params["series_ticker"])
            s = params["series_ticker"]
            return {"markets": [market("KXRAINCHIM-26OCT", 3)] if s == "KXRAINCHIM"
                    else [market("KXRAINPHXM-26OCT", 1, code="PHX")] if s == "KXRAINPHXM"
                    else []}
        kw = dict(fair_fn=self.fair, obs_fn=lambda s, n: {"wet": False, "obs_time": None,
                                                          "phour": 0, "wx": ""})
        with mock.patch.object(rmf, "SERIES", ("KXRAINCHIM",)), \
                mock.patch.object(rmf, "PERIOD_SERIES", ()):
            rmf.write_fair_file(self.path, now=NOW, get_json=reader,
                                monthly_series=["KXRAINPHXM"], **kw)
            self.assertEqual(calls, ["KXRAINCHIM", "KXRAINPHXM"])
            # the restart, past the hour, with no extras passed
            later = NOW + timedelta(minutes=61)
            rmf.write_fair_file(self.path, now=later, get_json=reader, **kw)
            self.assertEqual(calls[2:], ["KXRAINCHIM", "KXRAINPHXM"])
            d = self._read()
            self.assertIn("KXRAINPHXM-26OCT", d["events"])
            self.assertEqual(d["events_series"], ["KXRAINCHIM", "KXRAINPHXM"])
            # inside the hour the cache serves both, as before
            rmf.write_fair_file(self.path, now=later + timedelta(minutes=5),
                                get_json=reader, **kw)
            self.assertEqual(len(calls), 4)
            # the kill switch reads only what is passed
            with mock.patch.object(rmf, "SERIES_CARRY", False):
                rmf.write_fair_file(self.path, now=later + timedelta(minutes=70),
                                    get_json=reader, **kw)
            self.assertEqual(calls[4:], ["KXRAINCHIM"])
            self.assertNotIn("KXRAINPHXM-26OCT", self._read()["events"])

    def test_a_file_from_before_the_period_families_is_reread(self):
        # no events_series: the cache predates the period families, so the
        # first write re-reads Kalshi instead of waiting out the hour
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"events": self.events, "events_at": NOW.timestamp()}, f)
        calls = []

        def reader(path, params):
            calls.append(params["series_ticker"])
            return {"markets": []}
        with mock.patch.object(rmf, "SERIES", ("KXRAINCHIM",)), \
                mock.patch.object(rmf, "PERIOD_SERIES", ("KXRAINNAPAM",)):
            rmf.write_fair_file(self.path, now=NOW, get_json=reader, fair_fn=self.fair,
                                obs_fn=lambda s, n: {"wet": False, "obs_time": None,
                                                     "phour": 0, "wx": ""})
        self.assertEqual(calls, ["KXRAINCHIM", "KXRAINNAPAM"])


# ---------------------------------------------------------------------------
# PERIOD TOTALS (2026-10-04, "quote KXRAINNAPAM and similar families based on
# rain feed")
# ---------------------------------------------------------------------------
NAPA_RULES = ("If the total precipitation at KAPC in Napa in {when} is strictly "
              "greater than {k} inches, then the market resolves to Yes.")
NAPA_RULES2 = ("The total is the sum of The Weather Company's daily precipitation "
               "values at KAPC from {a} through {b}, inclusive, using its reporting "
               "days. If The Weather Company publishes a total for that exact "
               "period, that total takes precedence. Data: https://weather.com/kalshi.")


def napa_market(ev, k, a="November 1, 2026", b="March 31, 2027"):
    return {"event_ticker": ev, "ticker": f"{ev}-T{k}", "floor_strike": k,
            "strike_type": "greater",
            "rules_primary": NAPA_RULES.format(when="the period", k=k),
            "rules_secondary": NAPA_RULES2.format(a=a, b=b)}


class TestAutoStations(unittest.TestCase):
    """A station no row maps is resolved and checked like the hand rows (Jack
    2026-10-26: "Enroll and prevent this issue in the future"): NWS record,
    IEM currents, IEM CLI and ACIS, or no fair and a retry later."""

    NOW = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rmf_auto_")
        self.path = os.path.join(self.tmp, "fair.json")
        rmf.AUTO_STATIONS.clear()

    def tearDown(self):
        rmf.AUTO_STATIONS.clear()

    def feeds(self, ob_age_h=1, cli_age_d=1, record_from="1933-07-01",
              county="https://api.weather.gov/zones/county/AZC013"):
        now = self.NOW

        def get(url, tries=3):
            if "api.weather.gov/stations/KPHX" in url:
                return {"properties": {"timeZone": "America/Phoenix", "name": "Phoenix",
                                       "county": county}}
            if "api/1/currents.json" in url:
                self.assertIn("network=AZ_ASOS", url)
                t = (now - timedelta(hours=ob_age_h)).strftime("%Y-%m-%dT%H:%M:%SZ")
                return {"data": [{"utc_valid": t}]}
            if "json/cli.py" in url:
                return {"results": [{"valid": (now - timedelta(days=cli_age_d)).date().isoformat()}]}
            if "StnMeta" in url:
                return {"meta": [{"name": "PHOENIX AIRPORT", "ll": [-112.00365, 33.4278],
                                  "valid_daterange": [[record_from, "2026-10-25"]]}]}
            raise RuntimeError(f"unexpected {url}")
        return get

    def test_a_station_passing_every_check(self):
        row = rmf.resolve_station("PHX", self.NOW, get=self.feeds())
        self.assertEqual((row["icao"], row["iem"], row["net"], row["tz"], row["auto"]),
                         ("KPHX", "PHX", "AZ_ASOS", "America/Phoenix", True))
        self.assertEqual((row["lat"], row["lon"]), (33.4278, -112.00365))   # ACIS's

    def test_each_failing_check_says_which(self):
        for kw, word in ((dict(ob_age_h=12), "IEM observation"),
                         (dict(cli_age_d=30), "CLI"),
                         (dict(record_from="2015-01-01"), "ACIS"),
                         (dict(county=""), "zone")):
            with self.assertRaises(RuntimeError) as cm:
                rmf.resolve_station("PHX", self.NOW, get=self.feeds(**kw))
            self.assertIn(word, str(cm.exception), kw)

    def test_the_writer_maps_a_new_code_and_retries_a_failure(self):
        events = {"KXRAINPHXM-26NOV": {"series": "KXRAINPHXM", "code": "PHX",
                                       "strikes": {"KXRAINPHXM-26NOV-1": 1.0}},
                  "KXRAINQQQM-26NOV": {"series": "KXRAINQQQM", "code": "QQQ",
                                       "strikes": {"KXRAINQQQM-26NOV-1": 1.0}}}
        calls = []

        def resolve(code, now):
            calls.append(code)
            if code == "QQQ":
                raise RuntimeError("KQQQ: 404")
            return dict(rmf.resolve_station(code, now, get=self.feeds()))

        def write(now):
            return rmf.write_fair_file(
                self.path, now=now, events=events, resolve_fn=resolve,
                fair_fn=lambda ev, info, n: {"p": {t: 0.5 for t in info["strikes"]},
                                             "boundary": [], "mtd": 0.0, "cli_mtd": 0.0,
                                             "cli_date": None, "stale_cli": False,
                                             "pday": 0.0, "notes": [],
                                             "horizon_days": 30, "n_segments": 40},
                obs_fn=lambda spec, n: {"wet": False, "obs_time": None, "phour": 0.0,
                                        "wx": ""})
        self.assertEqual(write(self.NOW), (1, 1))
        with open(self.path, encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(d["auto_stations"]["PHX"]["net"], "AZ_ASOS")
        self.assertIn("KXRAINPHXM-26NOV-1", d["markets"])
        self.assertEqual(d["event_state"]["KXRAINQQQM-26NOV"]["error"], "no station")
        self.assertIn("404", d["unmapped"]["QQQ"]["why"])
        self.assertEqual(sorted(calls), ["PHX", "QQQ"])
        # an hour on: PHX comes from the file, QQQ waits out its retry
        self.assertEqual(write(self.NOW + timedelta(hours=1)), (1, 1))
        self.assertEqual(sorted(calls), ["PHX", "QQQ"])
        # past AUTO_RETRY_SECS: QQQ is tried again
        write(self.NOW + timedelta(seconds=rmf.AUTO_RETRY_SECS + 60))
        self.assertEqual(sorted(calls), ["PHX", "QQQ", "QQQ"])
        # a hand row always wins over an auto one
        self.assertIs(rmf.station_spec("ORD"), rmf.CLI_STATIONS["ORD"])

    def test_extra_monthly_series_are_read(self):
        s = rmf.all_series(period_series=["KXRAINNYCW"], monthly_series=["KXRAINPHXM"])
        self.assertEqual(s[:len(rmf.SERIES)], tuple(rmf.SERIES))
        self.assertEqual(s[len(rmf.SERIES)], "KXRAINPHXM")
        self.assertEqual(s[-1], "KXRAINNYCW")
        seen = []

        def reader(path, params):
            seen.append(params["series_ticker"])
            if params["series_ticker"] == "KXRAINPHXM":
                return {"markets": [dict(market("KXRAINPHXM-26NOV", 2, code="PHX"))]}
            return {"markets": []}
        ev = rmf.fetch_events(reader, monthly_series=["KXRAINPHXM"])
        self.assertIn("KXRAINPHXM", seen)
        self.assertEqual(ev["KXRAINPHXM-26NOV"]["code"], "PHX")


class TestPeriodShape(unittest.TestCase):

    def test_station_codes_of_the_period_rules(self):
        self.assertEqual(rmf.station_code(NAPA_RULES.format(when="Dec 2026", k=8)), "APC")
        self.assertEqual(rmf.station_code(
            "If the total precipitation at NYC in New York City in September 28-October 4, "
            "2026 is strictly greater than 2 inches"), "NYC")
        self.assertEqual(rmf.station_code(
            "If the total precipitation at Boston Logan Airport (KBOS; BOS on the TWC daily "
            "dashboard) in Boston in September 26-27, 2026 is strictly greater than 0.5"), "BOS")
        self.assertEqual(rmf.station_code(
            "at New York City (KNYC; NYC on the TWC daily dashboard) in New York City"), "NYC")
        # KXRAINONT's one-day market (2026-10-21) closes the parenthesis
        self.assertEqual(rmf.station_code(
            "If the total precipitation at Ontario International Airport (KONT) in Ontario, "
            "California in the Feb 27, 2027 reporting day is strictly greater than 0 "
            "inches, then the market resolves to Yes."), "ONT")
        # the monthlies' CLI code still wins first
        self.assertEqual(rmf.station_code(RULES.format(k=3)), "ORD")
        spec = rmf.CLI_STATIONS["APC"]
        self.assertEqual((spec["icao"], spec["iem"], spec["net"], spec["tz"]),
                         ("KAPC", "APC", "CA_ASOS", "US/Pacific"))
        spec = rmf.CLI_STATIONS["ONT"]
        self.assertEqual((spec["icao"], spec["iem"], spec["net"], spec["tz"]),
                         ("KONT", "ONT", "CA_ASOS", "US/Pacific"))

    def test_period_from_the_ticker_day_first(self):
        d = datetime.fromisoformat
        self.assertEqual(rmf.parse_period("KXRAINNAPAM-01NOV26-31MAR27"),
                         (d("2026-11-01").date(), d("2027-03-31").date()))
        self.assertEqual(rmf.parse_period("KXRAINNYCW-28SEP26-04OCT26-T2"),
                         (d("2026-09-28").date(), d("2026-10-04").date()))
        self.assertEqual(rmf.parse_period("KXRAINNAPAM-01OCT26-31OCT26"),
                         (d("2026-10-01").date(), d("2026-10-31").date()))
        # a one-day period (KXRAINONT, 2026-10-21)
        self.assertEqual(rmf.parse_period("KXRAINONT-27FEB27-27FEB27-T0"),
                         (d("2027-02-27").date(), d("2027-02-27").date()))
        for ev in ("KXRAINCHIM-26OCT", "KXRAINWKND-26OCT10-NYC", "KXRAIN-26OCT05",
                   "KXRAINNAPAM-31MAR27-01NOV26",            # backwards
                   "KXRAINNAPAM-01JAN26-31DEC27",            # past 400 days
                   "KXRAINNAPAM-31FEB27-01MAR27", "KXRAINNAPAM-X"):
            self.assertIsNone(rmf.parse_period(ev), ev)
        self.assertEqual(rmf.rules_period(NAPA_RULES2.format(
            a="November 1, 2026", b="March 31, 2027")),
            (d("2026-11-01").date(), d("2027-03-31").date()))
        self.assertIsNone(rmf.rules_period("from somewhere through nowhere"))

    def test_events_carry_the_period_and_a_disagreeing_rule_has_no_station(self):
        books = {"KXRAINNAPAM": [
            napa_market("KXRAINNAPAM-01NOV26-31MAR27", 10),
            napa_market("KXRAINNAPAM-01NOV26-31MAR27", 15),
            napa_market("KXRAINNAPAM-01DEC26-31DEC26", 8, "December 2, 2026",
                        "December 31, 2026")]}

        def reader(path, params):
            return {"markets": books.get(params["series_ticker"], [])}
        with mock.patch.object(rmf, "SERIES", ()), \
                mock.patch.object(rmf, "PERIOD_SERIES", ("KXRAINNAPAM",)):
            ev = rmf.fetch_events(reader)
        self.assertEqual(ev["KXRAINNAPAM-01NOV26-31MAR27"],
                         {"series": "KXRAINNAPAM", "code": "APC",
                          "start": "2026-11-01", "end": "2027-03-31",
                          "strikes": {"KXRAINNAPAM-01NOV26-31MAR27-T10": 10.0,
                                      "KXRAINNAPAM-01NOV26-31MAR27-T15": 15.0}})
        self.assertIsNone(ev["KXRAINNAPAM-01DEC26-31DEC26"]["code"])   # Dec 2 != 01DEC26
        self.assertEqual(rmf.all_series(["KXRAINNAPAM", "KXRAINSONM"])[-2:],
                         ("KXRAINNYCW", "KXRAINSONM"))


def _hist(years, start_md=(11, 1), ndays=151, per_day=0.1, missing=()):
    """{iso: value} for whole seasons starting on start_md of each year."""
    out = {}
    for y in years:
        d0 = datetime(y, *start_md).date()
        for i in range(ndays):
            d = d0 + timedelta(days=i)
            out[d.isoformat()] = None if d.isoformat() in missing else per_day * (y - 1990)
    return out


class TestPeriodModel(unittest.TestCase):
    D = staticmethod(lambda s: datetime.fromisoformat(s).date())

    def test_segments_align_by_calendar_day_across_the_new_year(self):
        hist = _hist(range(2000, 2003), missing={"2001-12-25", "2001-12-26",
                                                 "2001-12-27", "2001-12-28"})
        days = [self.D("2026-11-01") + timedelta(days=i) for i in range(151)]
        segs = rmf.period_segments(hist, days)
        # windows k years back from Nov 2026: 2025 .. back to the record's
        # first year; only the 2000 and 2002 seasons are whole (2001 lost 4
        # days, over max(1, 151 // 50) = 3), and 2003+ is outside the record
        self.assertEqual(sorted(round(sum(s), 2) for s in segs),
                         [round(151 * 1.0, 2), round(151 * 1.2, 2)])
        self.assertTrue(all(len(s) == 151 for s in segs))
        self.assertEqual(rmf.period_segments(hist, []), [[]])
        self.assertEqual(rmf.period_segments({}, days), [])
        # a target Feb 29 reads the year's Feb 28
        leap = [self.D("2028-02-29")]
        self.assertEqual(rmf.period_segments({"2027-02-28": 0.4}, leap), [[0.4]])

    def _station(self):
        rm.STATIONS["TWCAPC"] = dict(rmf.CLI_STATIONS["APC"], series="KXRAINNAPAM")
        return "TWCAPC"

    def test_to_date_before_the_period_is_zero_with_no_reads(self):
        key = self._station()
        with mock.patch.object(rm, "fetch_iem_daily") as daily, \
                mock.patch.object(rm, "fetch_pday") as pday:
            td = rmf.period_to_date(key, self.D("2026-11-01"), self.D("2027-03-31"), NOW)
        self.assertEqual((td["obs"], td["in_period"], td["stale"]), (0.0, False, False))
        daily.assert_not_called()
        pday.assert_not_called()

    def test_to_date_in_the_period(self):
        key = self._station()
        now = datetime(2026, 10, 5, 20, 0, tzinfo=timezone.utc)      # Oct 5, PDT
        iem = {"2026-10-01": 0.0, "2026-10-02": 0.31, "2026-10-04": 0.12}
        with mock.patch.object(rm, "fetch_iem_daily", return_value=iem) as daily, \
                mock.patch.object(rm, "fetch_pday", return_value=(0.05, "x")):
            # Oct 3 is unread at IEM; ACIS fills it
            td = rmf.period_to_date(key, self.D("2026-10-01"), self.D("2026-10-31"), now,
                                    hist={"2026-10-03": 0.2})
        daily.assert_called_once_with(key, 2026, 10)
        self.assertEqual((td["obs"], td["through"], td["missing"], td["stale"],
                          td["in_period"], td["pday"]),
                         (0.68, "2026-10-04", [], False, True, 0.05))
        # unread at both: one day is tolerated (counted 0) ...
        with mock.patch.object(rm, "fetch_iem_daily", return_value=iem), \
                mock.patch.object(rm, "fetch_pday", return_value=(0.0, "x")):
            td = rmf.period_to_date(key, self.D("2026-10-01"), self.D("2026-10-31"), now)
            self.assertEqual((td["obs"], td["missing"], td["stale"]),
                             (0.43, ["2026-10-03"], False))
            # ... unless it is the day the station was last seen wet (11:00
            # PDT Oct 3); a last wet reading on Oct 2 left Oct 3 dry
            td = rmf.period_to_date(key, self.D("2026-10-01"), self.D("2026-10-31"), now,
                                    last_wet_at="2026-10-03T18:00:00+00:00")
            self.assertTrue(td["stale"])
            td = rmf.period_to_date(key, self.D("2026-10-01"), self.D("2026-10-31"), now,
                                    last_wet_at="2026-10-02T18:00:00+00:00")
            self.assertFalse(td["stale"])
            # 03:00Z Oct 4 is still Oct 3 in Napa
            td = rmf.period_to_date(key, self.D("2026-10-01"), self.D("2026-10-31"), now,
                                    last_wet_at="2026-10-04T03:00:00Z")
            self.assertTrue(td["stale"])
        # two unread days are stale whatever the weather
        with mock.patch.object(rm, "fetch_iem_daily", return_value={"2026-10-01": 0.0}), \
                mock.patch.object(rm, "fetch_pday", return_value=(0.0, "x")):
            td = rmf.period_to_date(key, self.D("2026-10-01"), self.D("2026-10-31"), now)
        self.assertTrue(td["stale"])
        # wet today with no running total: the day's rain cannot be counted
        with mock.patch.object(rm, "fetch_iem_daily", return_value=dict(iem, **{"2026-10-03": 0})), \
                mock.patch.object(rm, "fetch_pday", return_value=(None, None)):
            td = rmf.period_to_date(key, self.D("2026-10-01"), self.D("2026-10-31"), now,
                                    last_wet_at="2026-10-05T19:00:00+00:00")
            self.assertTrue(td["stale"])
            td = rmf.period_to_date(key, self.D("2026-10-01"), self.D("2026-10-31"), now)
            self.assertFalse(td["stale"])
        # the period's first day: nothing past, today's total only
        with mock.patch.object(rm, "fetch_iem_daily") as daily, \
                mock.patch.object(rm, "fetch_pday", return_value=(0.2, "x")):
            td = rmf.period_to_date(key, self.D("2026-10-05"), self.D("2026-10-11"), now)
        daily.assert_not_called()
        self.assertEqual((td["obs"], td["through"]), (0.2, None))

    def test_simulation_without_a_forecast_is_the_smoothed_climatology(self):
        key = self._station()
        hist = {}
        for y, tot in ((2023, 10.0), (2024, 20.0)):
            d0, d1 = datetime(y, 11, 1).date(), datetime(y + 1, 3, 31).date()
            for i in range((d1 - d0).days + 1):    # 152 days across Feb 2024
                d = d0 + timedelta(days=i)
                # the target season has no Feb 29, so that day is never read
                hist[d.isoformat()] = 99.0 if (d.month, d.day) == (2, 29) else tot / 151
        with mock.patch.object(rm, "fetch_forecast_days", return_value={}), \
                mock.patch.object(rmf, "PERIOD_KERNEL_SIGMA", 0.0):
            sim = rmf.simulate_period(key, self.D("2026-11-01"), self.D("2027-03-31"), NOW,
                                      n_samples=400, rng=__import__("random").Random(1),
                                      hist=hist)
        self.assertEqual(sorted({round(t, 6) for t in sim["totals"]}), [10.0, 20.0])
        self.assertEqual((sim["n_segments"], sim["horizon_days"]), (2, 0))
        with mock.patch.object(rm, "fetch_forecast_days", return_value={}):
            sim = rmf.simulate_period(key, self.D("2026-11-01"), self.D("2027-03-31"), NOW,
                                      n_samples=20000, rng=__import__("random").Random(2),
                                      hist=hist)
        t = sim["totals"]
        self.assertAlmostEqual(sum(t) / len(t), 15.0, delta=0.2)     # mean-one kernel
        self.assertGreater(t[-1], 20.5)                              # smoothed tail
        self.assertLess(t[0], 9.5)
        with self.assertRaises(ValueError):
            rmf.simulate_period(key, self.D("2026-09-01"), self.D("2026-09-30"), NOW,
                                hist=hist)

    def test_simulation_injects_the_forecast_inside_the_period(self):
        key = self._station()
        now = datetime(2026, 10, 30, 18, 0, tzinfo=timezone.utc)
        hist = {f"2025-10-{d:02d}": 0.0 for d in range(1, 32)}
        fc = {"2026-10-30": {"qpf_in": 1.0, "pop": 0.99, "complete": True},
              "2026-10-31": {"qpf_in": 2.0, "pop": 0.99, "complete": True}}
        with mock.patch.object(rm, "fetch_forecast_days", return_value=fc), \
                mock.patch.object(rm, "FORECAST_WEIGHT", 1.0):
            sim = rmf.simulate_period(key, self.D("2026-10-01"), self.D("2026-10-31"), now,
                                      n_samples=4000, rng=__import__("random").Random(3),
                                      hist=hist)
        self.assertEqual(sim["horizon_days"], 1)                     # Oct 31
        self.assertIsNotNone(sim["fc_today"])                        # Oct 30's rest
        self.assertAlmostEqual(sum(sim["totals"]) / 4000, 3.0, delta=0.3)

    def test_forecast_days_are_drawn_as_draw_day_draws_them(self):
        """simulate_period takes each forecast day's chance and scale once;
        its totals stay those of one rm._draw_day call a day a sample."""
        import math
        import random
        key = self._station()
        hist = {f"{y}-10-{d:02d}": 0.01 * d * (y - 2020) for y in (2023, 2024, 2025)
                for d in range(1, 32)}
        fc = {f"2026-10-{d:02d}": {"qpf_in": q, "pop": p, "complete": True}
              for d, q, p in ((25, 0.4, 0.6), (26, 0.0, 0.0), (27, 0.001, 0.02),
                              (28, 1.5, 1.0), (29, 0.2, 0.3))}
        now = datetime(2026, 10, 25, 18, 0, tzinfo=timezone.utc)
        with mock.patch.object(rm, "fetch_forecast_days", return_value=fc),                 mock.patch.object(rm, "FORECAST_WEIGHT", 0.7):
            sim = rmf.simulate_period(key, self.D("2026-10-01"), self.D("2026-10-31"), now,
                                      n_samples=3000, rng=random.Random(5), hist=hist,
                                      kernel_sigma=0.0)
            rng, want = random.Random(5), []
            days = [self.D("2026-10-26") + timedelta(days=i) for i in range(6)]
            segs = rmf.period_segments(hist, days)
            for _ in range(3000):
                regime = math.exp(rng.gauss(0.0, rm.REGIME_SIGMA))
                total = rm._draw_day(fc["2026-10-25"], regime, rng)
                seg = segs[rng.randrange(len(segs))]
                past = seg[4] + seg[5]                       # Oct 30 and 31: no forecast
                for i in range(4):
                    if rng.random() < 0.7:
                        total += rm._draw_day(fc[days[i].isoformat()], regime, rng)
                    else:
                        past += seg[i]
                want.append(total + past)
        self.assertEqual(sim["horizon_days"], 4)
        for a, b in zip(sim["totals"], sorted(want)):
            self.assertAlmostEqual(a, b, places=9)

    def test_period_fair_end_to_end(self):
        info = {"series": "KXRAINNAPAM", "code": "APC", "start": "2026-10-01",
                "end": "2026-10-31", "last_wet_at": None,
                "strikes": {"KXRAINNAPAM-01OCT26-31OCT26-T1": 1.0,
                            "KXRAINNAPAM-01OCT26-31OCT26-T2": 2.0}}
        seen = {}

        def td(key, s, e, now, lw=None, hist=None):
            seen["td"] = (key, s.isoformat(), e.isoformat(), lw, hist)
            return {"obs": 0.97, "through": "2026-10-01", "stale": False, "missing": [],
                    "pday": 0.0, "notes": [], "in_period": True}

        def sim(key, s, e, now, n_samples=None, rng=None, hist=None):
            return {"totals": [0.0, 0.5, 1.5, 2.5], "horizon_days": 7, "n_segments": 28}
        with mock.patch.object(rmf, "period_history", return_value={"h": 1}), \
                mock.patch.object(rmf, "period_to_date", side_effect=td), \
                mock.patch.object(rmf, "simulate_period", side_effect=sim):
            f = rmf.event_fair("KXRAINNAPAM-01OCT26-31OCT26", info, NOW)
        self.assertEqual(seen["td"], ("TWCAPC", "2026-10-01", "2026-10-31", None, {"h": 1}))
        self.assertEqual(rm.STATIONS["TWCAPC"]["icao"], "KAPC")
        # 0.97 to date: T1 needs more than 0.03 (3 of 4 draws), T2 1.03 (2)
        self.assertEqual(f["p"], {"KXRAINNAPAM-01OCT26-31OCT26-T1": 0.75,
                                  "KXRAINNAPAM-01OCT26-31OCT26-T2": 0.5})
        self.assertEqual(f["boundary"], ["KXRAINNAPAM-01OCT26-31OCT26-T1"])
        self.assertEqual((f["mtd"], f["stale_cli"], f["in_period"], f["cli_date"]),
                         (0.97, False, True, "2026-10-01"))
        # an unknown station or a period already over: no fair
        self.assertIsNone(rmf.event_fair("E", dict(info, code="XYZ"), NOW))
        self.assertIsNone(rmf.event_fair("E", dict(info, end="2026-09-30"), NOW))

    def test_no_boundary_rung_before_the_period_starts(self):
        # KXRAINONT's one-day T0 (2026-10-21): a zero to-date sits on the
        # strike, but before the day nothing is measured, so it quotes; on
        # the day itself the rung is a boundary rung again
        info = {"series": "KXRAINONT", "code": "ONT", "start": "2027-02-27",
                "end": "2027-02-27", "last_wet_at": None,
                "strikes": {"KXRAINONT-27FEB27-27FEB27-T0": 0.0}}

        def td(key, s, e, now, lw=None, hist=None):
            return {"obs": 0.0, "through": None, "stale": False, "missing": [],
                    "pday": None, "notes": [], "in_period": now.date() >= s}

        def sim(key, s, e, now, n_samples=None, rng=None, hist=None):
            return {"totals": [0.0, 0.0, 0.0, 0.3], "horizon_days": 0, "n_segments": 28}
        with mock.patch.object(rmf, "period_history", return_value={}), \
                mock.patch.object(rmf, "period_to_date", side_effect=td), \
                mock.patch.object(rmf, "simulate_period", side_effect=sim):
            before = rmf.event_fair("KXRAINONT-27FEB27-27FEB27", info, NOW)
            on_the_day = rmf.event_fair("KXRAINONT-27FEB27-27FEB27", info,
                                        datetime(2027, 2, 27, 18, 0, tzinfo=timezone.utc))
        self.assertEqual(before["p"], {"KXRAINONT-27FEB27-27FEB27-T0": 0.25})
        self.assertEqual(before["boundary"], [])
        self.assertEqual(on_the_day["boundary"], ["KXRAINONT-27FEB27-27FEB27-T0"])


class TestPeriodWriter(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rmf_")
        self.path = os.path.join(self.tmp, "fair.json")
        self.events = {
            "KXRAINNAPAM-01NOV26-31MAR27": {
                "series": "KXRAINNAPAM", "code": "APC", "start": "2026-11-01",
                "end": "2027-03-31", "strikes": {"KXRAINNAPAM-01NOV26-31MAR27-T20": 20.0}},
            "KXRAINNAPAM-01OCT26-31OCT26": {
                "series": "KXRAINNAPAM", "code": "APC", "start": "2026-10-01",
                "end": "2026-10-31", "strikes": {"KXRAINNAPAM-01OCT26-31OCT26-T1": 1.0}}}
        self.infos = {}

    def fair(self, ev, info, now):
        self.infos[ev] = info
        return {"p": {t: 0.2 for t in info["strikes"]}, "boundary": [], "mtd": 0.0,
                "cli_mtd": None, "cli_date": None, "stale_cli": False, "pday": None,
                "notes": [], "horizon_days": 0, "n_segments": 28,
                "in_period": ev.endswith("31OCT26"), "missing_days": []}

    def test_only_an_open_period_reads_the_weather(self):
        obs_calls = []

        def obs(spec, now):
            obs_calls.append(spec["iem"])
            return {"wet": True, "obs_time": now.isoformat(), "phour": 0.1, "wx": "RA"}
        rmf.write_fair_file(self.path, now=NOW, events=self.events, fair_fn=self.fair,
                            obs_fn=obs)
        with open(self.path, encoding="utf-8") as f:
            d = json.load(f)
        season = d["event_state"]["KXRAINNAPAM-01NOV26-31MAR27"]
        october = d["event_state"]["KXRAINNAPAM-01OCT26-31OCT26"]
        # raining in Napa on Oct 1: the season (from Nov 1) reads dry, the
        # October event is wet and remembers it
        self.assertEqual((season["wet"], season["last_wet_at"], season["in_period"],
                          season["start"]), (False, None, False, "2026-11-01"))
        self.assertEqual((october["wet"], october["last_wet_at"], october["in_period"]),
                         (True, NOW.isoformat(), True))
        self.assertEqual(obs_calls, ["APC"])
        # the fair sees the last wet observation (the to-date's stale rule)
        self.assertEqual(self.infos["KXRAINNAPAM-01OCT26-31OCT26"]["last_wet_at"],
                         NOW.isoformat())
        self.assertIsNone(self.infos["KXRAINNAPAM-01NOV26-31MAR27"]["last_wet_at"])
        self.assertEqual(d["markets"]["KXRAINNAPAM-01NOV26-31MAR27-T20"]["p"], 0.2)
        self.assertEqual(d["model"]["period_kernel_sigma"], rmf.PERIOD_KERNEL_SIGMA)


if __name__ == "__main__":
    unittest.main()
