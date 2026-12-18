"""precip_amount_fair.py: the one-day precipitation AMOUNT fair (Jack 2026-12-17:
"quote with fair", KXNYEPRECIPNYC). Made-up records; nothing is read from the
network and the only files written are under a temp directory."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock
from datetime import date, datetime, timedelta, timezone

import precip_amount_fair as pa

UTC = timezone.utc
STATIONS = {"NYC": ("KNYC", 5), "LAX": ("KLAX", 8)}
# the live rule text, word for word (two spaces before "is")
RULES = ("If the total precipitation at Central Park (KNYC) in NYC on December 31, 2026  is strictly "
         "greater than 0.25 inches, then the market resolves to Yes.")
T = "KXNYEPRECIPNYC-31DEC26-31DEC26-T0P25"
NOW = datetime(2026, 12, 17, 18, 0, tzinfo=UTC)


def market(**over):
    m = {"ticker": T, "event_ticker": "KXNYEPRECIPNYC-31DEC26-31DEC26", "rules_primary": RULES,
         "strike_type": "greater", "floor_strike": 0.25, "close_time": "2027-01-01T04:59:00Z"}
    m.update(over)
    return m


def record(day, wet_every=5, amount=0.40, missing=()):
    """Daily values over the climatology's years: `amount` every `wet_every`-th day of the
    15-day stretch (by its offset), 0.0 otherwise."""
    out = {}
    for back in range(1, pa.CLIM_YEARS + 1):
        base = day.replace(year=day.year - back)
        for o in range(-pa.CLIM_HALF_DAYS, pa.CLIM_HALF_DAYS + 1):
            d = base + timedelta(days=o)
            out[d.isoformat()] = amount if (o + pa.CLIM_HALF_DAYS) % wet_every == 0 else 0.0
    for d in missing:
        out[d] = None
    return out


class TestMarket(unittest.TestCase):
    def test_the_live_market(self):
        s = pa.parse_market(market(), STATIONS)
        self.assertEqual((s["sid"], s["lst"], s["day"], s["x"], s["event"]),
                         ("KNYC", 5, date(2026, 12, 31), 0.25, "KXNYEPRECIPNYC-31DEC26-31DEC26"))
        # the reporting day ends at midnight local STANDARD time
        self.assertEqual(s["end"], datetime(2027, 1, 1, 5, 0, tzinfo=UTC))
        self.assertEqual(pa.ticker_day("31DEC26"), date(2026, 12, 31))       # day first
        self.assertIsNone(pa.ticker_day("31FEB27"))

    def test_anything_that_disagrees_is_not_priced(self):
        for bad in (market(strike_type="less"),
                    market(floor_strike=0.5),                                    # the strike field
                    market(ticker="KXNYEPRECIPNYC-31DEC26-31DEC26-T0P5"),        # the ticker's strike
                    market(ticker="KXNYEPRECIPNYC-30DEC26-30DEC26-T0P25"),       # the ticker's day
                    market(ticker="KXNYEPRECIPNYC-31DEC26-01JAN27-T0P25"),       # a span
                    market(ticker="KXOTHERPRECIP-31DEC26-31DEC26-T0P25"),        # not a listed series
                    market(ticker="KXNYEPRECIPNYC-31DEC26-T0P25"),
                    market(rules_primary=RULES.replace("(KNYC)", "(KZZZ)")),     # no such station row
                    market(rules_primary=RULES.replace("strictly greater", "greater")),
                    market(rules_primary=RULES.replace("total precipitation", "total new snowfall")),
                    # any rain at all is the rain-day family's contract, not this one
                    market(ticker="KXNYEPRECIPNYC-31DEC26-31DEC26-T0", floor_strike=0,
                           rules_primary=RULES.replace("0.25", "0"))):
            self.assertIsNone(pa.parse_market(bad, STATIONS), bad)

    def test_another_threshold_reads_its_own(self):
        s = pa.parse_market(market(ticker="KXNYEPRECIPNYC-31DEC26-31DEC26-T1", floor_strike=1,
                                   rules_primary=RULES.replace("0.25 inches", "1 inch")), STATIONS)
        self.assertEqual(s["x"], 1.0)


class TestClimatology(unittest.TestCase):
    def test_share_of_days_strictly_over(self):
        day = date(2026, 12, 31)
        daily = record(day, wet_every=5, amount=0.40)
        self.assertEqual(pa.amount_climatology(daily, day, 0.25), (0.2, 90, 450))
        # exactly the threshold is No
        self.assertEqual(pa.amount_climatology(record(day, amount=0.25), day, 0.25), (0.0, 0, 450))
        self.assertEqual(pa.amount_climatology(record(day, amount=0.26), day, 0.25)[1], 90)

    def test_a_missing_day_is_dropped_not_dry(self):
        day = date(2026, 12, 31)
        miss = [f"{y}-12-24" for y in range(1996, 2026)]                # each year's wettest slot
        p, over, n = pa.amount_climatology(record(day, missing=miss), day, 0.25)
        self.assertEqual((over, n), (60, 420))
        self.assertIsNone(pa.amount_climatology({}, day, 0.25))         # under CLIM_MIN_DAYS
        self.assertEqual(pa.parse_pcpn("T"), 0.0)
        self.assertIsNone(pa.parse_pcpn("M"))
        self.assertIsNone(pa.parse_pcpn("0.12A"))
        self.assertEqual(pa.parse_pcpn("0.31"), 0.31)

    def test_leap_day(self):
        day = date(2028, 2, 29)                  # Feb 28 in a common year, Feb 29 in a leap one
        d, daily = date(1997, 1, 1), {}
        while d < date(2028, 1, 1):
            daily[d.isoformat()] = 0.3 if (d.month, d.day) in ((2, 28), (2, 29)) else 0.0
            d += timedelta(days=1)
        self.assertEqual(pa.amount_climatology(daily, day, 0.25), (37 / 450.0, 37, 450))


class TestBuild(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="precip_amount_test_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.reads = []

    def fetch(self, sid, day):
        self.reads.append((sid, day))
        return record(day)

    def test_priced_on_the_climatology_past_the_forecast(self):
        out, clim, why = pa.build([market()], NOW, None, self.fetch, STATIONS)
        self.assertEqual(why, "")
        e = out[T]
        self.assertEqual((e["p"], e["over"], e["n"], e["layer"], e["station"], e["day"], e["x"]),
                         (0.2, 90, 450, "climatology", "KNYC", "2026-12-31", 0.25))
        self.assertEqual((e["event"], e["fetched_at"]),
                         ("KXNYEPRECIPNYC-31DEC26-31DEC26", "2026-12-17T18:00:00Z"))
        self.assertEqual(self.reads, [("KNYC", date(2026, 12, 31))])
        self.assertEqual(list(clim), ["KNYC|2026-12-31|0.25"])

    def test_not_priced_once_a_forecast_reaches_the_day(self):
        # the day ends 2027-01-01 05:00Z; 264 hours before that is 12/21 05:00Z
        edge = datetime(2026, 12, 21, 5, 0, tzinfo=UTC)
        out, _c, why = pa.build([market()], edge - timedelta(minutes=1), None, self.fetch, STATIONS)
        self.assertEqual((len(out), why), (1, ""))
        out, _c, why = pa.build([market()], edge, None, self.fetch, STATIONS)
        self.assertEqual((out, why), ({}, "inside the forecast's reach (11 days): no amount model yet x1"))
        out, _c, why = pa.build([market()], datetime(2027, 1, 1, 6, tzinfo=UTC), None, self.fetch, STATIONS)
        self.assertEqual((out, why), ({}, "its day is over x1"))

    def test_fails_closed(self):
        def boom(sid, day):
            raise RuntimeError("ACIS down")
        out, _c, why = pa.build([market()], NOW, None, boom, STATIONS)
        self.assertEqual(out, {})
        self.assertIn("KNYC: climatology unread (RuntimeError: ACIS down)", why)
        out, _c, why = pa.build([market()], NOW, None, lambda s, d: {}, STATIONS)
        self.assertEqual((out, why), ({}, "KNYC: under 150 days of record x1"))
        out, _c, why = pa.build([market(strike_type="less")], NOW, None, self.fetch, STATIONS)
        self.assertEqual((out, why, self.reads), ({}, "rules not understood x1", []))

    def test_the_climatology_is_kept_a_week(self):
        _o, clim, _w = pa.build([market()], NOW, None, self.fetch, STATIONS)
        out, clim2, _w = pa.build([market()], NOW + timedelta(days=3), clim, self.fetch, STATIONS)
        self.assertEqual((len(self.reads), out[T]["p"], clim2), (1, 0.2, clim))     # no second read
        # an ACIS failure inside the week costs nothing
        out, _c, why = pa.build([market()], NOW + timedelta(days=2), clim,
                                lambda s, d: (_ for _ in ()).throw(RuntimeError("down")), STATIONS)
        self.assertEqual((len(out), why), (1, ""))
        # a far market after the week: read again
        far = market(ticker="KXNYEPRECIPNYC-31JAN27-31JAN27-T0P25",
                     rules_primary=RULES.replace("December 31, 2026", "January 31, 2027"))
        _o, c0, _w = pa.build([far], NOW, None, self.fetch, STATIONS)
        pa.build([far], NOW + timedelta(days=8), c0, self.fetch, STATIONS)
        self.assertEqual(len(self.reads), 3)

    def test_write_files(self):
        path = os.path.join(self.tmp, "precip_amount_fair.json")
        got = pa.write_files(path, lambda p, q: {"markets": [market()]}, NOW, self.fetch, STATIONS)
        self.assertEqual(got, (1, 1, ""))
        with open(path, encoding="utf-8") as f:
            js = json.load(f)
        self.assertEqual(js["markets"][T]["p"], 0.2)
        self.assertTrue({"p", "event", "fetched_at"} <= set(js["markets"][T]))   # the rain loader's fields
        self.assertEqual((js["listed"], js["why_not"]), (1, ""))
        # the next pass reads the climatology from the file
        pa.write_files(path, lambda p, q: {"markets": [market()]}, NOW + timedelta(hours=1),
                       self.fetch, STATIONS)
        self.assertEqual(len(self.reads), 1)

        def boom(p, q):
            raise RuntimeError("kalshi down")
        os.remove(path)
        with self.assertRaises(RuntimeError):
            pa.write_files(path, boom, NOW, self.fetch, STATIONS)
        self.assertFalse(os.path.exists(path))

    def test_the_station_rows_are_the_rain_day_family_s(self):
        import rain_wknd_fair
        self.assertEqual(rain_wknd_fair.STATIONS["NYC"], ("KNYC", 5))
        self.assertEqual(pa.parse_market(market())["sid"], "KNYC")
        self.assertEqual(pa.SERIES, ("KXNYEPRECIPNYC",))


class TestSiblings(unittest.TestCase):
    """Jack 2026-12-17: "make sibling precip, snow, and tornado series autoquote too"."""

    XT = "KXXMASPRECIPCHI-25DEC27-25DEC27-T0P5"
    XRULES = ("If the total precipitation at Chicago O'Hare (KORD) in Chicago on December 25, 2027 "
              "is strictly greater than 0.5 inches, then the market resolves to Yes.")

    def sib(self, **over):
        m = {"ticker": self.XT, "event_ticker": "KXXMASPRECIPCHI-25DEC27-25DEC27",
             "rules_primary": self.XRULES, "strike_type": "greater", "floor_strike": 0.5,
             "close_time": "2027-12-26T05:59:00Z"}
        m.update(over)
        return m

    def test_a_series_named_like_this_one_is_the_family_s(self):
        for s_ in ("KXNYEPRECIPNYC", "KXXMASPRECIPCHI", "KXJULY4PRECIPDC"):
            self.assertTrue(pa.is_series(s_), s_)
        # other contracts' names: the precipitation-day counts, the rain lines, a period total
        for s_ in ("KXPRECIPDAYSWEEKDAYS", "KXPRECIPNIGHTSWEEKENDS", "KXRAINNYE", "KXRAINNYCM",
                   "KXSKPRECPERIOD", "KXNYEPRECIP", "PRECIPNYC", ""):
            self.assertFalse(pa.is_series(s_), s_)
        with mock.patch.object(pa, "SERIES_RE", None):                    # the switch
            self.assertFalse(pa.is_series("KXXMASPRECIPCHI"))
            self.assertTrue(pa.is_series("KXNYEPRECIPNYC"))

    def test_a_sibling_market_is_priced_on_the_same_terms(self):
        st = {"NYC": ("KNYC", 5), "ORD": ("KORD", 6)}
        got = pa.parse_market(self.sib(), st)
        self.assertEqual((got["sid"], got["lst"], got["day"], got["x"]),
                         ("KORD", 6, date(2027, 12, 25), 0.5))
        for bad in (self.sib(floor_strike=0.25),                          # the strike field
                    self.sib(ticker="KXXMASPRECIPCHI-24DEC27-24DEC27-T0P5"),      # the day
                    self.sib(ticker="KXRAINXMASCHI-25DEC27-25DEC27-T0P5"),        # another family's name
                    self.sib(rules_primary=self.XRULES.replace("(KORD)", "(KBUF)"))):  # no such station
            self.assertIsNone(pa.parse_market(bad, st))

    def test_the_writer_reads_the_feed_s_siblings_and_only_them(self):
        asked = []

        def get_json(path, params):
            asked.append(params["series_ticker"])
            return {"markets": [self.sib()] if params["series_ticker"] == "KXXMASPRECIPCHI" else []}
        out = pa.list_markets(get_json, ("kxxmasprecipchi", "KXRAINNYE", "KXNYEPRECIPNYC",
                                         "KXXMASPRECIPCHI"))
        self.assertEqual(asked, ["KXNYEPRECIPNYC", "KXXMASPRECIPCHI"])
        self.assertEqual([m["ticker"] for m in out], [self.XT])

    def test_a_station_of_the_dashboard_s_list_needs_no_hand_row(self):
        import twc_stations
        rows = [{"icao": "KORD", "name": "Chicago (O'Hare)", "tz": "America/Chicago"},
                {"icao": "KNYC", "name": "New York City", "tz": "America/New_York"},
                {"icao": "KBUF", "name": "Buffalo", "tz": "America/New_York"},
                {"icao": "PHNL", "name": "Honolulu", "tz": "Pacific/Honolulu"},
                {"icao": "KDJT", "name": "West Palm Beach", "tz": "America/New_York"}]
        with mock.patch.object(twc_stations, "stations", return_value=rows):
            st = pa._stations()
            self.assertEqual((st["BUF"], st["PHNL"]), (("KBUF", 5), ("PHNL", 10)))
            self.assertEqual(st["DJT"], ("KPBI", 5))                      # a hand row wins
            got = pa.parse_market(self.sib(rules_primary=self.XRULES.replace("(KORD)", "(KBUF)")))
            self.assertEqual(got["sid"], "KBUF")
            with mock.patch.object(pa, "AUTO_STATIONS", False):
                self.assertNotIn("BUF", pa._stations())
        with mock.patch.object(twc_stations, "stations", side_effect=RuntimeError("down")):
            self.assertIn("NYC", pa._stations())                          # the hand rows stand
            self.assertNotIn("BUF", pa._stations())

    def test_a_series_that_only_shares_the_name_is_reported_foreign(self):
        other = {"ticker": "KXMONTHPRECIPNYC-27JAN-T3", "rules_primary":
                 "If the total precipitation in New York City in January 2027 is above 3 inches..."}
        self.assertEqual(pa.foreign_series([market(), self.sib(), other]), ["KXMONTHPRECIPNYC"])
        # one market that reads as this contract keeps the series the family's, priced or not
        self.assertEqual(pa.foreign_series([other, dict(self.sib(), ticker="KXMONTHPRECIPNYC-X")]), [])
        tmp = tempfile.mkdtemp(prefix="pa_sib_")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        out = os.path.join(tmp, "p.json")
        pa.write_files(out, lambda p_, q: {"markets": [other] if q["series_ticker"] != "KXNYEPRECIPNYC"
                                           else [market()]},
                       now=NOW, fetch=lambda sid, day: record(day), stations=STATIONS,
                       extra_series=("KXMONTHPRECIPNYC",))
        with open(out, encoding="utf-8") as f:
            js = json.load(f)
        self.assertEqual(js["foreign_series"], ["KXMONTHPRECIPNYC"])
        self.assertEqual(list(js["markets"]), [T])


if __name__ == "__main__":
    unittest.main()
