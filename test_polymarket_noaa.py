"""Unit tests for polymarket_noaa.py (NOAA's file is a made-up one)
-- run: python -m unittest test_polymarket_noaa"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import math
import os
import re
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import polymarket_fair as pf
import polymarket_noaa as pn

RUN = datetime(2026, 12, 30, 23, 0, tzinfo=timezone.utc)
NOW = datetime(2026, 12, 31, 0, 10, tzinfo=timezone.utc)         # 19:10 in New York, the evening before
HOURS = [4 + 3 * i for i in range(23)]                           # 03Z, 06Z, ... after a 23Z run
DSM = "tc-temp-dsmhigh-2026-12-31-"
LGA = "windcli-wind-daily-klga-2026-12-31-"
NYC, BUF = ("snowcli-snow-daily-2026-12-31-" + s for s in ("knyc", "kbuf"))


def utc(h):
    return (RUN + timedelta(hours=h)).hour


def numbers(snow=40, gust=20, high=45):
    """One station's rows, {name: 24 values, None = blank}."""
    six = [utc(h) % 6 == 0 for h in HOURS]
    return {"TXN": [(high if utc(h) == 0 else high - 15) if utc(h) % 12 == 0 else None for h in HOURS],
            "XND": [3 if utc(h) % 12 == 0 else None for h in HOURS],
            "TMP": [high - 12 for _ in HOURS], "GST": [gust for _ in HOURS], "GSD": [3 for _ in HOURS],
            "PSN": [90 for _ in HOURS], "P06": [snow if s else None for s in six], "Q06": [snow // 10 if s else None for s in six],
            "S06": [snow // 40 if s else None for s in six]}


def block(station, rows=None, run=RUN):
    line = lambda name, vals: f" {name} " + "".join("   " if v is None else f"{v:3d}" for v in vals)      # noqa: E731
    head = f" {station:8}NBM V4.3 NBS GUIDANCE   {run.month:2d}/{run.day:02d}/{run.year}  {run:%H}00 UTC"
    return "\n".join([head, " DT /DEC 31", line("UTC", map(utc, HOURS)), line("FHR", HOURS),
                      *(line(k, v) for k, v in (rows or numbers()).items()), "", ""]).encode()


class Http:
    """NOAA's bucket with one run in it, read by byte range."""
    def __init__(self, data, run=RUN, code=206):
        self.data, self.url, self.code, self.reads = data, pn.URL.format(run), code, 0

    def get(self, url, headers, timeout):
        self.reads += 1
        if url != self.url:
            return mock.Mock(status_code=404)
        a, b = map(int, re.match(r"bytes=(\d+)-(\d+)$", headers["Range"]).groups())
        return mock.Mock(status_code=self.code, content=self.data[a:b + 1], headers={"Content-Range": f"bytes {a}-{b}/{len(self.data)}"})


STATIONS = sorted({"KDSM", "KLGA", "KNYC", *(f"K{a}{b}{c}" for a in "ABCDEFGHIJLMNOPRST" for b in "AEIOU" for c in "BDGKNR")})
FILE = b"\n".join(block(s) for s in STATIONS) + b"\n".join(block(s) for s in ("ZZZ1", "AAA1") * 30)      # the last part is in no order


class TestText(unittest.TestCase):
    def test_a_station(self):
        rows = {"TMP": [-5, None, 100, -99] + [7] * 19, "GST": [None] * 23}
        name, run, got = pn.parse(block("KDSM", rows))
        self.assertEqual((name, run), ("KDSM", RUN))
        self.assertEqual(got["TMP"][:3], [(4, -5), (10, 100), (16, 7)])          # a blank and NOAA's "none" are no number
        self.assertEqual(got["GST"], [])

    def test_every_station_is_found_from_nothing_and_from_its_last_place(self):
        for s in STATIONS[::37] + [STATIONS[0], STATIONS[-1], "KDSM"]:
            http = Http(FILE)
            data, at = pn.find_block(http, RUN, len(FILE), s)
            self.assertEqual((pn.parse(data)[0], at), (s, FILE.index(f" {s} ".encode())))
            http.reads = 0
            self.assertEqual(pn.find_block(http, RUN, len(FILE), s, at + 900), (data, at))
            self.assertEqual(http.reads, 1)
            self.assertEqual(pn.find_block(http, RUN, len(FILE), s, 0), (data, at))                # it stands far from there now

    def test_one_it_does_not_have(self):
        for s in ("KDSA", "KAAA", "KZZZ"):
            self.assertIsNone(pn.find_block(Http(FILE), RUN, len(FILE), s), s)

    def test_the_newest_run(self):
        self.assertEqual(pn.newest_run(Http(FILE), NOW), (RUN, len(FILE)))
        self.assertEqual(pn.newest_run(Http(FILE), RUN + timedelta(hours=pn.RUNS_BACK, minutes=50))[0], RUN)
        self.assertIsNone(pn.newest_run(Http(FILE), RUN + timedelta(hours=pn.RUNS_BACK + 1)))
        with self.assertRaises(OSError):
            pn.newest_run(Http(FILE, code=503), NOW)


class TestModels(unittest.TestCase):
    H0 = 7                                                       # Des Moines's day starts at 06Z

    def rows(self, **kw):
        return pn.parse(block("KDSM", numbers(**kw)))[2]

    def ps(self, station, what, cuts, **kw):
        edges = [(None, cuts[0])] + [(a + 1, b) for a, b in zip(cuts, cuts[1:])] + [(cuts[-1] + 1, None)]
        return [pn.chance((station, what, a, b), self.rows(**kw), self.H0) for a, b in edges]

    def test_t6(self):
        self.assertEqual(pn._t6(0), 0.5)
        self.assertAlmostEqual(pn._t6(1.943), 0.95, places=3)    # the table's 5% and 1%
        self.assertAlmostEqual(pn._t6(-3.143), 0.01, places=3)

    def test_the_ranges_of_a_day_add_up(self):
        for ps in (self.ps("KDSM", "high", (39, 41, 43, 45, 47)), *(self.ps(s, "gust", (14, 19, 24, 29, 34)) for s in pn.GUST)):
            self.assertAlmostEqual(sum(ps), 1.0)
            self.assertGreaterEqual(min(ps), 0.0)
            self.assertGreater(max(ps), 0.2)

    def test_the_forecast_moves_the_day(self):
        above = lambda **kw: pn.chance(("KDSM", "high", 45, None), self.rows(**kw), self.H0)           # noqa: E731
        self.assertLess(above(high=40), 0.15)
        self.assertGreater(above(high=50), 0.85)
        blown = lambda **kw: pn.chance(("KLGA", "gust", 30, None), self.rows(**kw), self.H0)           # noqa: E731
        self.assertLess(blown(gust=10), 0.08)                    # knots
        self.assertGreater(blown(gust=30), 0.75)
        snows = [pn.chance(("KNYC", "snow", None, None), self.rows(snow=p), self.H0 - 1) for p in (0, 10, 30, 60, 95)]
        self.assertEqual(snows, sorted(snows))
        self.assertTrue(snows[0] < 0.07 and snows[-1] > 0.9, snows)                       # 4.4% of such days had some

    def test_a_warm_midnight_counts(self):
        rows = self.rows()
        was = pn.chance(("KDSM", "high", 48, None), rows, self.H0)
        rows["TMP"][1] = (self.H0, 55)                           # the day begins warmer than its afternoon will be
        self.assertGreater(pn.chance(("KDSM", "high", 48, None), rows, self.H0), was + 0.3)

    def test_between_two_columns(self):
        row = [(4, 10), (7, 16)]
        self.assertEqual([pn.at(row, h) for h in (1, 4, 5, 7, 9)], [10, 10, 12, 16, 16])

    def test_the_fits(self):
        self.assertEqual({pf._NOAA_TEMPS[k][0] for k in pf._NOAA_TEMPS}, set(pn.HIGH))
        self.assertEqual({s.upper() for s in pf._GUSTS}, set(pn.GUST))
        for (b, s, z) in pn.GUST.values():
            self.assertEqual((len(b), len(s), list(z)), (5, 3, sorted(z)))
        self.assertTrue(all(math.isfinite(x) for x in pn.SNOW) and len(pn.SNOW) == len(pn.snow_x(self.rows(), 6)))


class TestChild(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.slugs = [DSM + "lt40f", DSM + "gte40lt41f", LGA + "20to24", NYC, BUF]

    def go(self, http, now=NOW, slugs=None):
        pf.write_json(os.path.join(self.root, "noaa_in.json"), {"slugs": slugs or self.slugs})
        said = pn.child(self.root, http, lambda: now)
        with open(os.path.join(self.root, "noaa.json"), encoding="utf-8") as f:
            return said, json.load(f)

    def test_a_pass(self):
        http = Http(FILE)
        said, got = self.go(http)
        self.assertEqual(said, "4 markets with a fair, 1 events without, run 12-30 23Z")
        self.assertEqual((sorted(got["markets"]), got["out"]), (sorted(self.slugs[:4]), {BUF: "no forecast for that airport"}))
        self.assertEqual((got["run"], got["generated_at"]), (RUN.isoformat(), NOW.isoformat()))
        rows = pn.parse(block("KX"))[2]
        self.assertEqual(got["markets"][DSM + "gte40lt41f"],
                         {"p": round(pn.chance(("KDSM", "high", 40, 41), rows, 7), 4), "event": "tc-temp-dsmhigh-2026-12-31"})
        self.assertEqual(got["markets"][LGA + "20to24"]["p"], round(pn.chance(("KLGA", "gust", 20, 24), rows, 6), 4))
        self.assertEqual(got["markets"][NYC]["p"], round(pn.chance(("KNYC", "snow", None, None), rows, 6), 4))
        first, http.reads = http.reads, 0
        self.assertEqual(self.go(http, slugs=self.slugs[:4])[1]["markets"], got["markets"])
        self.assertLessEqual(http.reads, 2 + 3)                  # it knows where the three stand
        self.assertGreater(first, 2 + 3)

    def test_the_bot_takes_it_in(self):
        _, got = self.go(Http(FILE))
        book = pf.FairBook(self.root, [].append)
        book.load_noaa()
        self.assertEqual({s: f.p for s, f in book._noaa.items()}, {s: m["p"] for s, m in got["markets"].items()})
        self.assertEqual({(f.source, f.ts) for f in book._noaa.values()}, {("noaa", NOW.timestamp())})
        self.assertEqual(book._noaa_out, {BUF: "no forecast for that airport"})

    def test_only_what_pays_now(self):
        said, got = self.go(Http(FILE), now=NOW - timedelta(hours=8))
        self.assertEqual((said, got["markets"], got["out"]), ("no run", {}, {}))

    def test_no_run_and_no_number(self):
        _, got = self.go(Http(FILE, run=RUN - timedelta(days=1)))
        self.assertEqual((got["markets"], set(got["out"].values()), got["run"]), ({}, {"NOAA has posted no new forecast"}, None))
        bare = b"\n".join(block(s, {"TMP": [30] * 23}) for s in STATIONS)
        _, got = self.go(Http(bare), slugs=self.slugs[:4])
        self.assertEqual((got["markets"], set(got["out"].values())), ({}, {"the forecast lacks a number"}))


if __name__ == "__main__":
    unittest.main()
