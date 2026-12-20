"""Tests for snow_days_fair (the KXSNOWDAYS fair-value writer, 2026-11-14:
Jack "KXSNOWDAYS-01DEC26-01APR27, KXRAINTHANKSGIVING-26NOV26 (and rain/snow
markets generally) should have fair value calculations and auto-quoted when
they come online")."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import math
import os
import shutil
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import snow_days_fair as s

UTC = timezone.utc
ATL_RULES = (
    "If Each Yes contract pays according to a Directional linear payout from $0.00 at 0 "
    "qualifying days to $1.00 at 4 days, capped at $0.00–$1.00 and rounded down once "
    "to $0.01 based on the number of days between December 1, 2026 and April 1, 2027 with "
    "at least 0.1 inches of official daily snowfall in Atlanta (Hartsfield-Jackson Atlanta "
    "International Airport, KATL). Each No contract pays $1.00 minus the Yes payout. Then "
    "the market resolves to Yes.")
SEC = ("Days run midnight–midnight in EST (UTC-05:00), fixed standard time; dates are "
       "inclusive. Trace snow counts as zero.")


def market(city="ATL", floor=0, cap=4, rules=ATL_RULES, sec=SEC):
    return {"ticker": f"KXSNOWDAYS-01DEC26-01APR27-{city}",
            "event_ticker": "KXSNOWDAYS-01DEC26-01APR27",
            "rules_primary": rules.replace("at 0 qualifying", f"at {floor} qualifying")
                                  .replace("at 4 days", f"at {cap} days"),
            "rules_secondary": sec,
            "custom_strike": {"scalar_floor": str(floor), "scalar_cap": str(cap),
                              "statistic": "Qualifying snow days"}}


def history(counts_by_year, thr=0.1, missing=()):
    """ACIS-shaped daily snowfall: `n` snowy days (at `thr`) from each Dec 1."""
    daily = {}
    for y, n in counts_by_year.items():
        d0 = date(y, 12, 1)
        for k in range((date(y + 1, 4, 1) - d0).days + 1):
            d = d0 + timedelta(days=k)
            daily[d.isoformat()] = thr if k < n else ("T" if k % 3 else "0.0")
    for d in missing:
        daily[d] = "M"
    return {k: s.parse_snow(v) for k, v in daily.items()}


def setUpModule():
    global _NET
    _NET = [mock.patch.object(s.requests, "get", side_effect=RuntimeError("no network")),
            mock.patch.object(s.requests, "post", side_effect=RuntimeError("no network")),
            # THE BLEND FROM NOAA (2026-12-16): its reader's own session, not requests.get
            mock.patch.object(s, "fetch_nbe_noaa", side_effect=RuntimeError("no network"))]
    for p in _NET:
        p.start()


def tearDownModule():
    for p in _NET:
        p.stop()


class TestContract(unittest.TestCase):
    def test_reads_the_scalar_from_its_rules(self):
        spec, why = s.parse_market(market())
        self.assertEqual(why, "")
        self.assertEqual(spec, {"floor": 0.0, "cap": 4.0, "y0": 0.0, "y1": 1.0,
                                "start": "2026-12-01", "end": "2027-04-01", "thr": 0.1,
                                "station": "KATL", "city": "Atlanta", "utc_off": -5.0})
        # a 1-inch city, Chicago's range, Central time
        chi = market("CHI", 6, 16, ATL_RULES.replace("0.1 inches", "1 inch")
                     .replace("Atlanta (Hartsfield-Jackson Atlanta International Airport, KATL)",
                              "Chicago (Chicago O'Hare International Airport, KORD)"),
                     SEC.replace("EST (UTC-05:00)", "CST (UTC-06:00)"))
        spec, _ = s.parse_market(chi)
        self.assertEqual((spec["thr"], spec["station"], spec["floor"], spec["cap"],
                          spec["utc_off"]), (1.0, "KORD", 6.0, 16.0, -6.0))

    def test_anything_else_is_not_the_contract(self):
        for m, bit in ((dict(market(), rules_primary="Will it snow in Atlanta?"), "scalar"),
                       (dict(market(), custom_strike={"scalar_floor": "1",
                                                      "scalar_cap": "4"}), "custom strike"),
                       (dict(market(), rules_secondary="Days run whenever."), "midnight"),
                       (market(rules=ATL_RULES.replace(", KATL", "")), "K-station")):
            spec, why = s.parse_market(m)
            self.assertIsNone(spec)
            self.assertIn(bit, why)
        self.assertEqual(s.classify([])[1], "no open market")
        self.assertEqual(s.classify([market()])[0], {"sample": market()["ticker"]})

    def test_one_city_it_cannot_read_is_left_out_alone(self):
        # Jack 2026-12-19, "fix the root issue for next time": one new city, not its series
        odd = dict(market("HNL"), ticker="KXSNOWDAYS-01DEC26-01APR27-HNL",
                   rules_primary=ATL_RULES.replace("KATL", "PHNL"))
        got, why = s.classify([odd, market()])
        self.assertEqual((why, got["sample"], list(got["skipped"])), ("", market()["ticker"], [odd["ticker"]]))
        odd2 = dict(odd, ticker=odd["ticker"].replace("-HNL", "-ANC"))
        got, why = s.classify([odd, odd2, market()])          # most of them: not this contract
        self.assertIsNone(got)
        self.assertIn("K-station", why)

    def test_payout_is_linear_capped_and_rounded_down(self):
        spec = s.parse_market(market(floor=11, cap=31))[0]
        self.assertEqual([s.payout(spec, n) for n in (0, 11, 12, 21, 30, 31, 40)],
                         [0.0, 0.0, 0.05, 0.5, 0.95, 1.0, 1.0])
        spec = s.parse_market(market(floor=0, cap=3))[0]
        self.assertEqual(s.payout(spec, 1), 0.33)              # 0.333 rounds DOWN

    def test_season_counts_drop_a_season_missing_more_than_three_days(self):
        h = history({2023: 2, 2024: 5}, missing=["2024-12-25", "2025-01-02", "2025-01-03",
                                                 "2025-02-01"])
        got = s.season_counts(h, date(2026, 12, 1), date(2027, 4, 1), 0.1, seasons=3)
        self.assertEqual(got, [(2023, 2)])     # 2025 is not in the record, 2024 drops
        # a trace is no snow; a day under the threshold doesn't count
        h = history({2025: 3}, thr=0.5)
        self.assertEqual(s.season_counts(h, date(2026, 12, 1), date(2027, 4, 1), 1.0,
                                         seasons=1), [(2025, 0)])

    def test_fair_is_the_mean_payout(self):
        spec = s.parse_market(market())[0]
        counts = [(y, n) for y, n in zip(range(2025, 1985, -1), [0, 1, 2, 4, 8] * 8)]
        f = s.fair_from_counts(spec, counts)
        self.assertEqual(f["p"], round((0 + 0.25 + 0.5 + 1 + 1) / 5, 4))
        self.assertEqual((f["seasons"], f["n_med"]), (40, 2))

    def test_the_fair_reads_the_last_ten_calendar_seasons(self):
        """Jack 2026-11-15 "Yes, last 10": a dropped season is not replaced
        by an older one."""
        counts = [(y, 9) for y in range(2025, 2015, -1)] + [(y, 0) for y in range(2015, 1985, -1)]
        got = s.recent_counts(counts, date(2026, 12, 1))
        self.assertEqual([y for y, _n in got], list(range(2025, 2015, -1)))
        gap = [c for c in counts if c[0] != 2024]
        self.assertEqual(len(s.recent_counts(gap, date(2026, 12, 1))), 9)


class TestWrite(unittest.TestCase):
    NOW = datetime(2026, 11, 15, 1, 30, tzinfo=UTC)

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "snow_days_fair.json")
        self.calls = []

    def fetch(self, sid, start, end):
        self.calls.append(sid)
        if sid == "KHOU":
            return history({y: 0 for y in range(2010, 2026)})     # 16 seasons: short
        if sid == "IAHthr":
            return history({y: (1 if y % 10 == 0 else 0) for y in range(1980, 2026)})
        return history({y: y % 5 for y in range(1980, 2026)})

    def read(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_prices_each_city_and_reads_history_once(self):
        hou = market("HOU", 0, 2, ATL_RULES.replace(
            "Atlanta (Hartsfield-Jackson Atlanta International Airport, KATL)",
            "Houston (Houston William P. Hobby Airport, KHOU)"),
            SEC.replace("EST (UTC-05:00)", "CST (UTC-06:00)"))
        bad = dict(market("XXX"), rules_primary="Will it snow?")
        ok, miss = s.write_fair_file(self.path, now=self.NOW,
                                     markets_in={"KXSNOWDAYS": [market(), hou, bad]},
                                     fetch=self.fetch)
        self.assertEqual((ok, miss), (2, 1))
        d = self.read()
        atl = d["markets"]["KXSNOWDAYS-01DEC26-01APR27-ATL"]
        self.assertEqual((atl["sid"], atl["seasons"], atl["seasons_all"], atl["event"],
                          atl["fetched_at"]),
                         ("KATL", 10, 40, "KXSNOWDAYS-01DEC26-01APR27", self.NOW.isoformat()))
        # counts 0..4 in turn on a 0-4 range: mean payout (0+.25+.5+.75+1)/5
        self.assertEqual((atl["p"], atl["p_all"]), (0.5, 0.5))
        # Houston's Hobby record is short: the Houston Area record stands in
        hou_f = d["markets"]["KXSNOWDAYS-01DEC26-01APR27-HOU"]
        self.assertEqual((hou_f["sid"], hou_f["p"]), ("IAHthr", 0.05))
        self.assertIn("scalar", d["missing"]["KXSNOWDAYS-01DEC26-01APR27-XXX"])
        n = len(self.calls)
        s.write_fair_file(self.path, now=self.NOW + timedelta(minutes=15),
                          markets_in={"KXSNOWDAYS": [market(), hou]}, fetch=self.fetch)
        self.assertEqual(len(self.calls), n)                  # the file's history

    def test_no_fair_once_the_season_starts_or_without_history(self):
        """With the in-season layer off (IMM_SNOW_DAYS_IN_SEASON=0) the file is
        the pre-season one: no fair from the window's first local day."""
        start = datetime(2026, 12, 1, 5, tzinfo=UTC)        # 00:00 EST Dec 1
        s.write_fair_file(self.path, now=start - timedelta(minutes=1),
                          markets_in={"KXSNOWDAYS": [market()]}, fetch=self.fetch)
        self.assertIn("KXSNOWDAYS-01DEC26-01APR27-ATL", self.read()["markets"])
        with mock.patch.object(s, "IN_SEASON", False):
            s.write_fair_file(self.path, now=start, markets_in={"KXSNOWDAYS": [market()]},
                              fetch=self.fetch)
        d = self.read()
        self.assertEqual(d["markets"], {})
        self.assertIn("season started", d["missing"]["KXSNOWDAYS-01DEC26-01APR27-ATL"])
        os.remove(self.path)
        s.write_fair_file(self.path, now=self.NOW, markets_in={"KXSNOWDAYS": [market()]},
                          fetch=lambda sid, a, b: {})
        self.assertIn("no history", self.read()["missing"]["KXSNOWDAYS-01DEC26-01APR27-ATL"])

    def test_a_snowy_past_does_not_lift_a_thin_decade(self):
        """The fair follows the last 10 seasons; under 8 of them complete -> no fair."""
        def fetch(sid, start, end):
            return history({y: (0 if y >= 2016 else 4) for y in range(1980, 2026)})
        s.write_fair_file(self.path, now=self.NOW, markets_in={"KXSNOWDAYS": [market()]},
                          fetch=fetch)
        atl = self.read()["markets"]["KXSNOWDAYS-01DEC26-01APR27-ATL"]
        self.assertEqual((atl["p"], atl["seasons"]), (0.0, 10))
        self.assertEqual(atl["p_all"], 0.75)               # 30 of 40 seasons at the cap
        os.remove(self.path)

        def gappy(sid, start, end):
            # 2016-2018 missing whole winters: 7 of the last 10 complete
            return history({y: 1 for y in range(1980, 2026) if y not in (2016, 2017, 2018)})
        s.write_fair_file(self.path, now=self.NOW, markets_in={"KXSNOWDAYS": [market()]},
                          fetch=gappy)
        d = self.read()
        self.assertEqual(d["markets"], {})
        self.assertIn("7 of the last 10 seasons complete (need 8)",
                      d["missing"]["KXSNOWDAYS-01DEC26-01APR27-ATL"])

    def test_discovery_enrolls_a_snow_series_on_this_contract_only(self):
        calls = []

        def get_json(path, params):
            calls.append((path, params.get("series_ticker")))
            if path == "/series":
                return {"series": [{"ticker": t} for t in (
                    "KXSNOWDAYS", "KXSNOWDAYSB", "KXCHISNOWM", "KXBEAVERSNOW",
                    "KXSNOWCITIES", "KXRAINNYC")]}
            if params.get("series_ticker") == "KXSNOWDAYSB":
                return {"markets": [market("BOS", 11, 31)]}
            if params.get("series_ticker") == "KXSNOWCITIES":
                return {"markets": [dict(market(), ticker="KXSNOWCITIES-26-NYC",
                                         rules_primary="Will NYC see more snow than Boston?")]}
            return {"markets": [market()]}
        ok, _miss = s.write_fair_file(self.path, now=self.NOW, get_json=get_json,
                                      fetch=self.fetch)
        d = self.read()
        self.assertEqual(sorted(d["series"]), ["KXSNOWDAYSB"])
        self.assertIn("KXSNOWCITIES", d["rejected"])
        # the other snow families' and the named series are never read here
        read = {t for p, t in calls if p == "/markets"}
        self.assertEqual(read, {"KXSNOWDAYS", "KXSNOWDAYSB", "KXSNOWCITIES"})
        self.assertEqual(ok, 2)


    def test_a_series_listed_before_its_markets_open_is_read_at_the_next_pass(self):
        # 2026-11-26 (KXSNOWCHRISTMAS): a series Kalshi lists before its
        # markets open is not held out for RETRY_SECS
        calls, opened = [], {"KXSNOWDAYSB": False}

        def get_json(path, params):
            calls.append((path, params.get("series_ticker")))
            if path == "/series":
                return {"series": [{"ticker": t} for t in ("KXSNOWDAYSB", "KXSNOWCITIES")]}
            if params.get("series_ticker") == "KXSNOWCITIES":
                return {"markets": [dict(market(), ticker="KXSNOWCITIES-26-NYC",
                                         rules_primary="Will NYC see more snow than Boston?")]}
            return {"markets": [market("BOS", 11, 31)] if opened["KXSNOWDAYSB"] else []}
        ts = self.NOW.timestamp()
        found, rej, at = s.discover({}, ts, get_json)
        self.assertEqual(found, {})
        self.assertEqual(rej["KXSNOWDAYSB"]["why"], s.NO_OPEN_MARKET)
        self.assertIn("KXSNOWCITIES", rej)
        opened["KXSNOWDAYSB"] = True
        calls.clear()
        old = {"series": found, "rejected": rej, "discovered_at": at}
        found, rej, _ = s.discover(old, ts + s.DISCOVER_SECS + 1, get_json)
        self.assertEqual(sorted(found), ["KXSNOWDAYSB"])
        self.assertNotIn("KXSNOWDAYSB", rej)
        # the real rejection waits RETRY_SECS as before
        self.assertEqual({t for p, t in calls if p == "/markets"}, {"KXSNOWDAYSB"})



ATL_T = "KXSNOWDAYS-01DEC26-01APR27-ATL"


def hist_offsets(offs, thr=0.1):
    """Every 1980-2025 season snows on the window's days `offs` (from Dec 1)."""
    daily = {}
    for y in range(1980, 2026):
        d0 = date(y, 12, 1)
        for k in range((date(y + 1, 4, 1) - d0).days + 1):
            daily[(d0 + timedelta(days=k)).isoformat()] = thr if k in offs else 0.0
    return daily


def blend_rows(runtime, step, n, pop_key, snow_key, pop=0, psn=0, snow=0.0, wet_at=None):
    """An IEM mos.json run: n periods `step` hours apart; `wet_at` (an index)
    carries pop/psn/snow, the rest dry."""
    rows = []
    for i in range(1, n + 1):
        ft = runtime + timedelta(hours=step * i)
        wet = wet_at is None or i == wet_at
        rows.append({"runtime_utc": runtime.strftime("%Y-%m-%dT%H:%M:00.000"),
                     "ftime_utc": ft.strftime("%Y-%m-%dT%H:%M:00.000"),
                     pop_key: pop if wet else 0, "psn": psn if wet else 0,
                     snow_key: snow if wet else 0.0})
    return rows


# a climate report issued 01:30 EST Dec 10, after Dec 9 ended
AFTER = "2026-12-10T06:30:00+00:00"


class TestInSeason(unittest.TestCase):
    """Jack 2026-12-02: "Do this task here" -- the in-season fair: counted so
    far + the guarded days at 0 + the last ten seasons' rest, quoted only
    while THE SNOW GUARD holds."""
    NOW = datetime(2026, 12, 10, 15, tzinfo=UTC)           # 10:00 EST Dec 10

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "snow_days_fair.json")
        self.season = {(date(2026, 12, 1) + timedelta(days=k)).isoformat(): 0.0
                       for k in range(9)}                    # Dec 1 .. Dec 9, dry
        self.run = self.NOW - timedelta(hours=1)
        self.nbs = blend_rows(self.run, 6, 12, "p06", "s06")
        self.nbe = blend_rows(self.run, 12, 22, "p12", "s12")        # 11 days
        self.reports = {"ATL": [(self.NOW - timedelta(minutes=8), "", 0.0, 50.0)]}
        self.reads = []
        self.cli = {}                      # the climate reports: {day: (snow, issued)}

    def write(self, now=None, **kw):
        def observe(sid, a, b):
            self.reads.append(("season", sid, a, b))
            return dict(self.season)
        return s.write_fair_file(
            self.path, now=now or self.NOW, markets_in={"KXSNOWDAYS": [market()]},
            fetch=kw.get("fetch") or (lambda sid, a, b: hist_offsets({5, 40, 70})),
            observe=observe,
            blend=lambda icao: {"nbs": self.nbs, "nbe": self.nbe},
            asos=lambda iems, since, now: self.reports, cli=self.read_cli)

    def read_cli(self, icao, years):
        self.reads.append(("cli", icao, tuple(years)))
        if isinstance(self.cli, Exception):
            raise self.cli
        return dict(self.cli)

    def cli_reads(self):
        return [r for r in self.reads if r[0] == "cli"]

    def read(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_counted_plus_the_guarded_days_plus_the_rest(self):
        """The 12/02 fair (today and the next two days held at 0, no forecast
        days): IMM_SNOW_DAYS_GUARD_DAYS=3, IMM_SNOW_DAYS_FORECAST_DAYS=0."""
        with mock.patch.object(s, "GUARD_DAYS", 3), mock.patch.object(s, "FORECAST_DAYS", 0):
            self.write()
            row = self.read()["markets"][ATL_T]
            # every season snows Dec 6, Jan 10, Feb 9; the rest starts Dec 13
            # (today and two days guarded), so 2 of 3 lie ahead and nothing
            # counted yet: 2 of a 0-4 range
            self.assertEqual((row["phase"], row["counted"], row["through"], row["rest_from"],
                              row["guarded"], row["p"]),
                             ("in", 0, "2026-12-09", "2026-12-13", ["2026-12-10", "2026-12-12"],
                              0.5))
            self.assertEqual(row["seasons"], 10)
            self.assertNotIn("forecast", row)
            # a snow day this season counts
            self.season["2026-12-03"] = 0.4
            self.reports = {"ATL": [(self.NOW + timedelta(minutes=112), "", 0.0, 52.0)]}
            self.write(now=self.NOW + timedelta(hours=2))
            self.assertEqual(self.read()["markets"][ATL_T]["counted"], 1)
            self.assertEqual(self.read()["markets"][ATL_T]["p"], 0.75)

    def test_today_guarded_then_ten_forecast_days_then_the_rest(self):
        """Jack 2026-12-03: "why not count them but stand aside if snow is
        forecast on the current day" / "can you not look out further than 3
        days for real forecast?" -- today at 0 under the guard, Dec 11-20 at
        their chances off the extended run, the rest from Dec 21."""
        self.assertEqual((s.GUARD_DAYS, s.FORECAST_DAYS), (1, 10))
        self.write()
        row = self.read()["markets"][ATL_T]
        self.assertEqual((row["phase"], row["counted"], row["through"], row["guarded"],
                          row["rest_from"]),
                         ("in", 0, "2026-12-09", ["2026-12-10", "2026-12-10"], "2026-12-21"))
        self.assertEqual([d for d, _p in row["forecast"]],
                         [(date(2026, 12, 11) + timedelta(days=k)).isoformat() for k in range(10)])
        # a dry run: day 1 well under 1%, day 10 nearer its climatology (the
        # far run says less), so the fair is the rest's 2 of a 0-4 range plus
        # a sliver
        fc = [p for _d, p in row["forecast"]]
        self.assertLess(fc[0], 0.01, fc)
        self.assertTrue(all(p < 0.03 for p in fc) and fc[0] < fc[-1], fc)
        self.assertTrue(0.5 <= row["p"] < 0.56, row["p"])
        self.assertEqual(row["forecast_run"], self.run.isoformat())
        self.assertEqual(self.read()["model"]["forecast_days"], 10)

    def test_a_storm_coming_is_priced_not_stood_aside(self):
        dry = (self.write(), self.read()["markets"][ATL_T]["p"])[1]
        # 3 in of snow at 90% on Dec 12 (the extended run's 5th period, 14Z-02Z):
        # tomorrow-plus-one is priced, the market still quotes
        self.nbe = blend_rows(self.run, 12, 22, "p12", "s12", pop=90, psn=100, snow=30.0,
                              wet_at=5)
        self.write(now=self.NOW + timedelta(minutes=31))
        row = self.read()["markets"][ATL_T]
        p12 = dict(row["forecast"])["2026-12-12"]
        self.assertGreater(p12, 0.8, row["forecast"])
        self.assertGreater(row["p"] - dry, 0.15)                  # a day is 25c in Atlanta
        self.assertGreater(row["forecast_days"], 0.8)
        # no fresh extended run (the short range still covers today): no fair
        self.nbe = blend_rows(self.NOW - timedelta(hours=31), 12, 22, "p12", "s12")
        self.write(now=self.NOW + timedelta(minutes=62))
        d = self.read()
        self.assertNotIn(ATL_T, d["markets"])
        self.assertIn("no fresh extended Blend run", d["missing"][ATL_T])

    def test_the_00z_run_leaves_tomorrow_to_the_12z_run(self):
        """The NBE text comes at 00Z and 12Z, its first period 24 h out: at
        22:00 EST the 00Z run starts at 12Z tomorrow, so tomorrow is priced off
        the 12Z run before it (fetch_blend reads both), the days after off the
        00Z run. The dry run on 12/03 01:45Z lost 11 of 23 cities to this."""
        now = datetime(2026, 12, 11, 3, tzinfo=UTC)                # 22:00 EST Dec 10
        r12 = datetime(2026, 12, 10, 12, tzinfo=UTC)
        r00 = datetime(2026, 12, 11, 0, tzinfo=UTC)
        self.nbs = blend_rows(now - timedelta(hours=1), 6, 12, "p06", "s06")
        self.reports = {"ATL": [(now - timedelta(minutes=8), "", 0.0, 50.0)]}
        dry00 = blend_rows(r00, 12, 22, "p12", "s12")[1:]          # periods to Dec 12 00Z ..
        # the 00Z run alone reaches Dec 11 only from 12Z: no forecast days
        self.nbe = dry00
        self.write(now=now)
        self.assertIn("12-11 00Z covers no day from 2026-12-11", self.read()["missing"][ATL_T])

        def storm(rows, ft):
            for r in rows:
                if r["ftime_utc"].startswith(ft):
                    r.update(p12=90, psn=100, s12=30.0)
            return rows
        # the 12Z run: 3 in at 90% on Dec 11 (12Z-00Z) and on Dec 15, which
        # the newer 00Z run sees dry
        run12 = storm(storm(blend_rows(r12, 12, 22, "p12", "s12")[1:], "2026-12-12T00:00"),
                      "2026-12-16T00:00")
        self.nbe = dry00 + run12
        self.write(now=now + timedelta(minutes=31))
        row = self.read()["markets"][ATL_T]
        fc = dict(row["forecast"])
        self.assertEqual(sorted(fc), [(date(2026, 12, 11) + timedelta(days=k)).isoformat()
                                      for k in range(10)])
        self.assertGreater(fc["2026-12-11"], 0.8, fc)                 # the 12Z run, lead 1
        self.assertLess(fc["2026-12-15"], 0.05, fc)                   # the 00Z run's dry day
        self.assertEqual((row["forecast_run"], row["rest_from"]), (r00.isoformat(), "2026-12-21"))

    def test_fetch_blend_reads_the_extended_run_before_the_newest(self):
        r00 = datetime(2026, 12, 11, 0, tzinfo=UTC)
        calls = []

        class Resp:
            status_code = 200

            def __init__(self, data):
                self.data = data

            def json(self):
                return {"data": self.data}

            def raise_for_status(self):
                pass

        class Http:
            def get(self, url, params=None, **kw):
                calls.append(dict(params))
                if params["model"] == "NBS":
                    return Resp(blend_rows(r00, 6, 2, "p06", "s06"))
                if "runtime" in params:
                    return Resp(blend_rows(r00 - timedelta(hours=12), 12, 3, "p12", "s12"))
                return Resp(blend_rows(r00, 12, 3, "p12", "s12"))

        class Down(Http):
            def get(self, url, params=None, **kw):
                if "runtime" in params:
                    raise RuntimeError("IEM down")
                return super().get(url, params=params, **kw)
        with mock.patch.object(s, "IEM_GAP_SECS", 0), mock.patch.object(s, "_log"):
            got = s.fetch_blend("KATL", http=Http())
            self.assertEqual([c.get("runtime") for c in calls], [None, None, "2026-12-10T12:00Z"])
            self.assertEqual(sorted({r["runtime_utc"][:13] for r in got["nbe"]}),
                             ["2026-12-10T12", "2026-12-11T00"])
            # a failed read of it leaves the newest
            got = s.fetch_blend("KATL", http=Down())
            self.assertEqual({r["runtime_utc"][:13] for r in got["nbe"]}, {"2026-12-11T00"})
            # no forecast days: no extra read
            del calls[:]
            with mock.patch.object(s, "FORECAST_DAYS", 0):
                s.fetch_blend("KATL", http=Http())
            self.assertEqual(len(calls), 2)

    def test_fetch_blend_reads_noaas_updates_first(self):
        """THE BLEND FROM NOAA (Jack 2026-12-16: "yes build it"): the extended
        runs are NOAA's newest update and the one NBE_PRIOR_H before it; the
        IEM gives the NBS, and the NBE only when NOAA fails."""
        upd = datetime(2026, 12, 11, 13, tzinfo=UTC)
        calls, asked = [], []

        class Resp:
            status_code = 200

            def __init__(self, data):
                self.data = data

            def json(self):
                return {"data": self.data}

            def raise_for_status(self):
                pass

        class Http:
            def get(self, url, params=None, **kw):
                calls.append(dict(params))
                if params["model"] == "NBS":
                    return Resp(blend_rows(upd, 6, 2, "p06", "s06"))
                return Resp(blend_rows(datetime(2026, 12, 11, 12, tzinfo=UTC), 12, 3, "p12", "s12"))

        def noaa(icaos, now=None, cycle=None):
            asked.append((list(icaos), cycle))
            run = cycle or upd
            return run, {i: blend_rows(run, 12, 3, "p12", "s12") for i in icaos}, "by range"
        with mock.patch.object(s, "IEM_GAP_SECS", 0), mock.patch.object(s, "_log"):
            got = s.fetch_blend("KATL", http=Http(), noaa=noaa)
            self.assertEqual([c["model"] for c in calls], ["NBS"])
            self.assertEqual(asked, [(["KATL"], None), (["KATL"], upd - timedelta(hours=12))])
            self.assertEqual(sorted({r["runtime_utc"][:13] for r in got["nbe"]}),
                             ["2026-12-11T01", "2026-12-11T13"])
            self.assertEqual(s._blend_periods(got["nbe"], "p12", "s12", 12)[0], upd)
            # the prior update failing leaves the newest
            def no_prior(icaos, now=None, cycle=None):
                if cycle is not None:
                    raise ConnectionError("S3 down")
                return noaa(icaos, now, cycle)
            got = s.fetch_blend("KATL", http=Http(), noaa=no_prior)
            self.assertEqual({r["runtime_utc"][:13] for r in got["nbe"]}, {"2026-12-11T13"})
            # NOAA down, not posted, or without the station: the IEM's NBE
            for bad in (lambda icaos, now=None, cycle=None: (_ for _ in ()).throw(
                            ConnectionError("S3 down")),
                        lambda icaos, now=None, cycle=None: (None, {}, "no update cycle posted"),
                        lambda icaos, now=None, cycle=None: (upd, {}, "by range")):
                del calls[:]
                got = s.fetch_blend("KATL", http=Http(), noaa=bad)
                self.assertEqual([c["model"] for c in calls][:2], ["NBS", "NBE"])
                self.assertIn("2026-12-11T12", {r["runtime_utc"][:13] for r in got["nbe"]})
            # off: the IEM alone, NOAA not asked
            del calls[:], asked[:]
            with mock.patch.object(s.nbm_text, "ENABLE", False):
                s.fetch_blend("KATL", http=Http(), noaa=noaa)
            self.assertEqual((asked, [c["model"] for c in calls][:2]), ([], ["NBS", "NBE"]))

    def test_the_day_chances(self):
        # the fit's lead off each run: the 13Z (and 12Z) run on Dec 10 prices
        # Dec 11 at lead 1, east and west; the 00Z run after reads Dec 12 as
        # lead 2 (1.54, rounded up: the cautious side)
        east, west, d = {"utc_off": -5.0}, {"utc_off": -8.0}, date(2026, 12, 11)
        for spec in (east, west):
            self.assertEqual(s.run_lead(spec, datetime(2026, 12, 10, 13, tzinfo=UTC), d), 1)
            self.assertEqual(s.run_lead(spec, datetime(2026, 12, 10, 12, tzinfo=UTC), d), 1)
            self.assertEqual(s.run_lead(spec, datetime(2026, 12, 10, 13, tzinfo=UTC),
                                        d + timedelta(days=9)), 10)
            self.assertEqual(s.run_lead(spec, datetime(2026, 12, 11, 0, tzinfo=UTC),
                                        d + timedelta(days=1)), 2)
        # the climatology: half a day of prior over the +-15 day window
        prior = [[5, 40, 70]] * 10
        self.assertAlmostEqual(s.clim_rate(prior, 10, 122), 10.5 / 261)   # offsets 0-25
        self.assertAlmostEqual(s.clim_rate(prior, 100, 122), 0.5 / 311)
        # more chance of snow, more snow, a nearer day -> a higher chance
        c = 0.07
        self.assertLess(s.day_chance(1, c, 0.1, 0.0, 0.1), s.day_chance(1, c, 0.6, 0.0, 0.1))
        self.assertLess(s.day_chance(1, c, 0.6, 0.0, 0.1), s.day_chance(1, c, 0.6, 1.0, 0.1))
        self.assertGreater(s.day_chance(1, c, 0.9, 1.0, 0.1), s.day_chance(10, c, 0.9, 1.0, 0.1))
        # a 1 in threshold needs more snow for the same chance
        self.assertGreater(s.day_chance(2, c, 0.6, 0.5, 0.1), s.day_chance(2, c, 0.6, 0.5, 1.0))
        # FORECAST ALONE (2026-12-15): no climatology term ...
        self.assertEqual(s.day_chance(3, 0.01, 0.4, 0.2, 0.1), s.day_chance(3, 0.5, 0.4, 0.2, 0.1))
        a, g, h = s.FORECAST_COEF_ALONE[3]
        z = a + g * s._logit(0.4) + h * math.log1p(0.2 / 0.1)
        self.assertAlmostEqual(s.day_chance(3, 0.5, 0.4, 0.2, 0.1), 1 / (1 + math.exp(-z)), places=12)
        self.assertEqual(sorted(s.FORECAST_COEF_ALONE), list(range(1, 11)))
        # ... IMM_SNOW_DAYS_CLIM_INPUT=1: the 12/03 model, the climatology an input
        with mock.patch.object(s, "CLIM_INPUT", True):
            self.assertLess(s.day_chance(3, 0.01, 0.4, 0.2, 0.1), s.day_chance(3, 0.5, 0.4, 0.2, 0.1))
        # independent days; the mixture with no forecast days is the counts' fair
        pmf = s.poisson_binomial([0.5, 0.2, 0.9])
        self.assertAlmostEqual(sum(pmf), 1.0)
        self.assertAlmostEqual(sum(k * v for k, v in enumerate(pmf)), 1.6)
        spec = {"floor": 0.0, "cap": 4.0, "y0": 0.0, "y1": 1.0}
        rests = [0, 1, 2, 2, 3, 5]
        self.assertEqual(s.fair_from_mixture(spec, 1, [1.0], rests)["p"],
                         s.fair_from_counts(spec, [(2000 + i, 1 + r) for i, r in
                                                   enumerate(rests)])["p"])
        f = s.fair_from_mixture(spec, 0, [0.5, 0.5], [2])            # 2 or 3 days
        self.assertEqual((f["p"], f["mean_n"], f["n_med"], f["n_p90"]), (0.625, 2.5, 2, 3))

    def test_yesterday_must_be_read(self):
        self.season.pop("2026-12-09")
        self.write()
        d = self.read()
        self.assertNotIn(ATL_T, d["markets"])
        self.assertIn("no official snowfall yet for 2026-12-09", d["missing"][ATL_T])

    def test_a_day_acis_has_not_posted_is_read_from_the_climate_report(self):
        """ACIS lags the NWS daily climate report by hours (12/03: Dec 2
        still missing at 12 of 23 stations at 12:24Z, their CLIs out
        05:53Z-11:50Z): the day comes from the market station's CLI once a
        report issued after the day ended has it."""
        cases = [
            ((0.0, AFTER), 0, None),
            ((0.4, AFTER), 1, None),                            # a snow day counts
            ((0.05, AFTER), 0, None),                           # under the 0.1 in line
            # the day's own afternoon report (16:30 EST Dec 9) is a partial day
            ((0.4, "2026-12-09T21:30:00+00:00"), None, "no official snowfall yet for 2026-12-09"),
            ((None, AFTER), None, "no official snowfall yet for 2026-12-09"),      # 'M'
            ((0.0, ""), None, "no official snowfall yet for 2026-12-09"),  # no issue time
        ]
        for entry, counted, why in cases:
            self.setUp()
            self.season.pop("2026-12-09")
            self.cli = {"2026-12-09": entry, "2026-12-08": (5.0, AFTER)}
            self.write()
            d = self.read()
            self.assertEqual(self.cli_reads(), [("cli", "KATL", (2026,))], entry)
            if why:
                self.assertNotIn(ATL_T, d["markets"], entry)
                self.assertIn(why, d["missing"][ATL_T], entry)
                continue
            row = d["markets"][ATL_T]
            # ACIS's own Dec 8 (0.0) stands over the report's 5.0
            self.assertEqual((row["counted"], row["through"], row["cli_days"]),
                             (counted, "2026-12-09", ["2026-12-09"]), entry)
        # once ACIS posts, its number wins and the report is not read
        self.setUp()
        self.cli = {"2026-12-09": (0.4, AFTER)}
        self.write()
        row = self.read()["markets"][ATL_T]
        self.assertEqual(row["counted"], 0)
        self.assertNotIn("cli_days", row)
        self.assertEqual(self.cli_reads(), [])

    def test_the_climate_report_is_read_again_after_its_ttl(self):
        self.season.pop("2026-12-09")
        self.write()                                          # no report yet
        self.assertIn("no official snowfall yet for 2026-12-09", self.read()["missing"][ATL_T])
        self.assertEqual(len(self.cli_reads()), 1)
        self.cli = {"2026-12-09": (0.0, AFTER)}
        self.write(now=self.NOW + timedelta(minutes=15))      # inside CLI_TTL_SECS
        self.assertEqual(len(self.cli_reads()), 1)
        self.assertNotIn(ATL_T, self.read()["markets"])
        self.write(now=self.NOW + timedelta(minutes=31))
        self.assertEqual(len(self.cli_reads()), 2)
        self.assertEqual(self.read()["markets"][ATL_T]["cli_days"], ["2026-12-09"])
        # settled: no more reads while ACIS is still short
        self.write(now=self.NOW + timedelta(minutes=62))
        self.assertEqual(len(self.cli_reads()), 2)
        self.assertIn(ATL_T, self.read()["markets"])
        # a failed read: the city waits
        self.setUp()
        self.season.pop("2026-12-09")
        self.cli = RuntimeError("IEM down")
        with mock.patch.object(s, "_log") as lg:
            self.write()
        self.assertIn("no official snowfall yet", self.read()["missing"][ATL_T])
        self.assertTrue(any("climate report KATL failed" in str(c) for c in lg.call_args_list))
        # IMM_SNOW_DAYS_CLI_FILL=0: ACIS only
        self.setUp()
        self.season.pop("2026-12-09")
        self.cli = {"2026-12-09": (0.0, AFTER)}
        with mock.patch.object(s, "CLI_FILL", False):
            self.write()
        self.assertNotIn(ATL_T, self.read()["markets"])
        self.assertEqual(self.cli_reads(), [])

    def test_fetch_cli_reads_each_day_and_when_it_was_issued(self):
        calls = []

        class Resp:
            status_code = 200

            def __init__(self, data):
                self.data = data

            def json(self):
                return {"results": self.data}

            def raise_for_status(self):
                pass

        class Http:
            def get(self, url, params=None, **kw):
                calls.append(dict(params))
                return Resp([
                    {"valid": "2026-12-02", "snow": 0.4, "product": "202612030553-KPHI-CDUS41-CLIPHL"},
                    {"valid": "2026-12-03", "snow": "T", "product": "202612032130-KPHI-CDUS41-CLIPHL"},
                    {"valid": "2026-12-04", "snow": "M", "product": "x"}])
        with mock.patch.object(s, "IEM_GAP_SECS", 0):
            got = s.fetch_cli("KPHL", [2026, 2026], http=Http())
        self.assertEqual(calls, [{"station": "KPHL", "year": 2026}])
        self.assertEqual(got, {"2026-12-02": (0.4, "2026-12-03T05:53:00+00:00"),
                               "2026-12-03": (0.0, "2026-12-03T21:30:00+00:00"),
                               "2026-12-04": (None, "")})
        east = {"utc_off": -5.0}
        self.assertTrue(s.cli_final(east, "2026-12-02", got["2026-12-02"]))    # 00:53 EST Dec 3
        self.assertFalse(s.cli_final(east, "2026-12-03", got["2026-12-03"]))   # 16:30 EST Dec 3
        self.assertFalse(s.cli_final(east, "2026-12-04", got["2026-12-04"]))
        # midnight is local STANDARD time: 23:59 PST Dec 2 is still Dec 2
        west = {"utc_off": -8.0}
        self.assertFalse(s.cli_final(west, "2026-12-02", (0.0, "2026-12-03T07:59:00+00:00")))
        self.assertTrue(s.cli_final(west, "2026-12-02", (0.0, "2026-12-03T08:00:00+00:00")))
        # ACIS's own number stands; only a day it has not posted is filled
        merged, filled = s.cli_fill(east, {"2026-12-01": 0.0, "2026-12-02": None},
                                    {"2026-12-01": (5.0, "2026-12-02T06:00:00+00:00"),
                                     "2026-12-02": list(got["2026-12-02"])})
        self.assertEqual((merged, filled), ({"2026-12-01": 0.0, "2026-12-02": 0.4}, ["2026-12-02"]))

    def test_the_snow_guard(self):
        cases = [
            ("nbs", dict(pop=40, psn=50, wet_at=3), "snow possible"),     # 50% snow tonight (psn)
            ("nbs", dict(pop=0, psn=0, snow=0.2, wet_at=2), "snow possible"),
            # tomorrow (Dec 11 14Z-20Z) is a forecast day since 12/03: priced, no trip
            ("nbs", dict(pop=0, psn=0, snow=0.2, wet_at=5), None),
            ("nbe", dict(pop=30, psn=80, wet_at=4), None),     # NBS covers it: no trip
            ("obs", ("-SN BR", 0.01, 31.0), "-SN BR reported"),
            ("obs", ("RA", 0.02, 34.0), "precipitation at 34F"),
            ("obs", ("RA", 0.02, 41.0), None),                 # rain at 41F: no snow
            ("stale_obs", None, "no ASOS report"),
            ("stale_blend", None, "does not reach"),
        ]
        for kind, arg, want in cases:
            self.setUp()
            if kind == "nbs":
                self.nbs = blend_rows(self.run, 6, 12, "p06", "s06", **arg)
            elif kind == "nbe":
                self.nbe = blend_rows(self.run, 12, 20, "p12", "s12", **arg)
            elif kind == "obs":
                self.reports["ATL"].insert(0, (self.NOW - timedelta(hours=3),) + arg)
            elif kind == "stale_obs":
                self.reports = {"ATL": [(self.NOW - timedelta(hours=3), "", 0.0, 50.0)]}
            elif kind == "stale_blend":
                old = self.NOW - timedelta(days=2)
                self.nbs = blend_rows(old, 6, 12, "p06", "s06")
                self.nbe = blend_rows(old, 12, 4, "p12", "s12")
            self.write()
            d = self.read()
            if want is None:
                self.assertIn(ATL_T, d["markets"], (kind, arg, d["missing"].get(ATL_T)))
            else:
                self.assertNotIn(ATL_T, d["markets"], (kind, arg))
                self.assertIn(want, d["missing"][ATL_T], (kind, arg))
                self.assertIn("snow guard", d["missing"][ATL_T])

    def test_the_guard_reads_psn_as_the_plain_chance_of_snow(self):
        # PSN PLAIN (2026-12-15): psn is the chance of snow itself since NBM v4.1;
        # PoP 30%, psn 10% is a 10% chance of snow (it read 3% as PoP x psn,
        # under GUARD_P: Nashville's 17% on 12/15 read clear)
        self.nbs = blend_rows(self.run, 6, 12, "p06", "s06", pop=30, psn=10, wet_at=3)
        self.write()
        d = self.read()
        self.assertNotIn(ATL_T, d["markets"])
        self.assertIn("NBS 10%", d["missing"][ATL_T])
        with mock.patch.object(s, "PSN_PLAIN", False):           # IMM_SNOW_DAYS_PSN_PLAIN=0
            self.write(now=self.NOW + timedelta(minutes=1))
        self.assertIn(ATL_T, self.read()["markets"])
        rows = blend_rows(self.run, 12, 2, "p12", "s12", pop=30, psn=10)
        rows[1]["psn"] = None                                    # a missing psn reads as snow
        risks = [r for _a, _b, r, _s in s._blend_runs(rows, "p12", "s12", 12)[0][1]]
        self.assertEqual([round(x, 6) for x in risks], [0.1, 0.3])
        risks = [r for _a, _b, r, _s in s._blend_runs(rows, "p12", "s12", 12, plain=False)[0][1]]
        self.assertEqual([round(x, 6) for x in risks], [0.03, 0.3])

    def test_the_extended_blend_covers_past_the_short_range(self):
        # the guard reads to the end of today: a 6h short range leaves the
        # extended run the rest of it (Dec 10 20Z - Dec 11 05Z)
        self.nbs = blend_rows(self.run, 6, 1, "p06", "s06")        # 6h only
        self.write()
        self.assertIn(ATL_T, self.read()["markets"])
        self.nbe = blend_rows(self.run, 12, 22, "p12", "s12", pop=20, psn=60, wet_at=1)
        self.write(now=self.NOW + timedelta(hours=1))
        self.assertIn("NBE", self.read()["missing"][ATL_T])

    def test_an_old_history_entry_is_read_again_for_its_days(self):
        pre = datetime(2026, 11, 20, tzinfo=UTC)
        calls = []

        def fetch(sid, a, b):
            calls.append(sid)
            return hist_offsets({5, 40, 70})
        self.write(now=pre, fetch=fetch)
        d = self.read()
        for h in d["hist"].values():
            h.pop("qdays", None)                          # the file before 12/02
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(d, f)
        n = len(calls)
        self.write(fetch=fetch)
        self.assertEqual(len(calls), n + 1)
        self.assertIn(ATL_T, self.read()["markets"])
        self.assertTrue(all("qdays" in h for h in self.read()["hist"].values()))

    def test_the_season_read_is_kept_once_complete(self):
        self.write()
        n = sum(1 for r in self.reads if r[0] == "season")
        self.write(now=self.NOW + timedelta(minutes=15))
        self.assertEqual(sum(1 for r in self.reads if r[0] == "season"), n)
        self.assertEqual(self.reads[0][3], date(2026, 12, 9))      # through yesterday

if __name__ == "__main__":
    unittest.main()
