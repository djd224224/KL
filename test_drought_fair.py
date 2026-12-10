"""Tests for drought_fair (the drought family's fair writer, 2026-12-10)."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import shutil
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

import drought_fair as d

# Kalshi's own rules text (2026-12-10)
KS = ("If the highest U.S. Drought Monitor category anywhere in Kansas during Mar 1 to May 31, 2027 "
      "is exactly D2, the market resolves to Yes.")
KS_NONE = ("If the qualifying U.S. Drought Monitor maps for Mar 1 to May 31, 2027 show all of Kansas "
           "below D0, the market resolves to Yes.")
AUS_NONE = ("If the qualifying U.S. Drought Monitor maps for Jun 1 to Aug 31, 2027 show all of the USDM "
            "urban area for Austin, TX below D0, the market resolves to Yes.")
AUS_D3 = ("If the highest U.S. Drought Monitor category anywhere in the USDM urban area for Austin, TX "
          "during Jun 1 to Aug 31, 2027 is exactly D3, the market resolves to Yes.")
URBAN = ("If any part of the USDM urban area for Austin, TX reaches D2 or worse during Jun 1 to Aug 31, "
         "2027, the market resolves to Yes.")
CORN = "If any part of Iowa reaches D3 or worse during Jun 1 to Aug 31, 2027, the market resolves to Yes."

NOW = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)      # Thu 13:00 ET, the 12/08 map out


def mk(ticker, rules):
    return {"ticker": ticker, "event_ticker": "-".join(ticker.split("-")[:3]), "rules_primary": rules}


def rows(cat_of, end=date(2026, 12, 8), name=("stateAbbreviation", "KS")):
    """Weekly USDM rows (Tuesdays) from 2000-01-04 to `end`, category cat_of(map date)."""
    out, t = [], d.FIRST_MAP
    while t <= end:
        k = cat_of(t)
        pct = {c: (10.0 if i + 1 <= k else 0.0) for i, c in enumerate(("d0", "d1", "d2", "d3", "d4"))}
        out.append(dict({"mapDate": t.isoformat() + "T00:00:00", name[0]: name[1], "none": 90.0}, **pct))
        t += timedelta(days=7)
    return out


def year_cat(t):
    """Each year's maps one category all year (2000 -> D0, 2001 -> D1 ... 2004 -> D4, 2005 -> NONE)."""
    return (t.year - 1999) % 6


class TestContract(unittest.TestCase):
    def test_the_three_shapes(self):
        k = d.parse_market(mk("KXDROUGHTKS-01MAR27-31MAY27-D2", KS))
        self.assertEqual(k, {"kind": "exact", "k": 3, "area": "Kansas", "urban": False,
                             "s": date(2027, 3, 1), "e": date(2027, 5, 31)})
        n = d.parse_market(mk("KXDROUGHTKS-01MAR27-31MAY27-NONE", KS_NONE))
        self.assertEqual((n["kind"], n["k"], n["area"]), ("exact", 0, "Kansas"))
        n = d.parse_market(mk("KXDROUGHTAUS-01JUN27-31AUG27-NONE", AUS_NONE))
        self.assertEqual((n["kind"], n["k"], n["area"], n["urban"]), ("exact", 0, "Austin, TX", True))
        x = d.parse_market(mk("KXDROUGHTAUS-01JUN27-31AUG27-D3", AUS_D3))
        self.assertEqual((x["kind"], x["k"], x["area"], x["urban"]), ("exact", 4, "Austin, TX", True))
        u = d.parse_market(mk("KXDROUGHTURBAN-01JUN27-31AUG27-D2-AUS", URBAN))
        self.assertEqual((u["kind"], u["k"], u["area"], u["urban"], u["s"], u["e"]),
                         ("atleast", 3, "Austin, TX", True, date(2027, 6, 1), date(2027, 8, 31)))
        c = d.parse_market(mk("KXDROUGHTCORN-01JUN27-31AUG27-D3-IA", CORN))
        self.assertEqual((c["kind"], c["k"], c["area"], c["urban"]), ("atleast", 4, "Iowa", False))

    def test_fails_closed(self):
        self.assertIsNone(d.parse_market(mk("KXDROUGHTKS-01MAR27-30APR27-D2", KS)))   # ticker vs rules
        self.assertIsNone(d.parse_market(mk("KXDROUGHTKS-27-D2", KS)))
        self.assertIsNone(d.parse_market(mk("KXDROUGHTKS-01MAR27-31MAY27-D2",
                                            "If Kansas is in drought on May 31, 2027, Yes.")))
        self.assertIsNone(d.parse_market(mk("KXDROUGHTKS-01MAR27-31MAY27-D2", "")))

    def test_areas(self):
        self.assertEqual(d.area_key("Kansas", False), ("State", "20", "KS"))
        self.assertEqual(d.area_key("Austin, TX", True), ("UrbanArea", "04384", "Austin, TX"))
        self.assertEqual(d.area_key("San Antonio, TX", True)[1], "78580")
        self.assertEqual(d.area_key("Oklahoma City, OK", True)[1], "65080")
        self.assertIsNone(d.area_key("Tulsa, OK", True))            # a city not on file: no fair
        self.assertIsNone(d.area_key("Upper Midwest", False))
        self.assertEqual(len({v[0] for v in d.STATES.values()}), len(d.STATES))


class TestData(unittest.TestCase):
    def test_window_weeks(self):
        maps = d.weekly(rows(lambda t: 0))
        maps = {t: 0 for t in (date(2027, 5, 25) + timedelta(days=7 * i) for i in range(16))}
        self.assertEqual(d.window_max(maps, date(2027, 6, 1), date(2027, 8, 31)), 0)
        maps[date(2027, 5, 25)] = 5         # the week of May 25-31 starts before the window
        maps[date(2027, 8, 31)] = 5         # Aug 31 - Sep 6 ends after it
        self.assertEqual(d.window_max(maps, date(2027, 6, 1), date(2027, 8, 31)), 0)
        maps[date(2027, 8, 24)] = 4         # Aug 24-30: the last whole week
        self.assertEqual(d.window_max(maps, date(2027, 6, 1), date(2027, 8, 31)), 4)
        del maps[date(2027, 7, 6)]          # a missing week: no outcome
        self.assertIsNone(d.window_max(maps, date(2027, 6, 1), date(2027, 8, 31)))

    def test_map_category(self):
        self.assertEqual(d.map_category({"d0": 0, "d1": 0, "d2": 0, "d3": 0, "d4": 0}), 0)
        self.assertEqual(d.map_category({"d0": 100, "d1": 58.96, "d2": 0, "d3": 0, "d4": 0}), 2)
        self.assertEqual(d.map_category({"d0": 30.3, "d1": 9.4, "d2": 1.09, "d3": 0, "d4": 0}), 3)
        self.assertEqual(d.map_category({"d0": 1, "d1": 1, "d2": 1, "d3": 1, "d4": 0.01}), 5)

    def test_expected_map(self):
        et = lambda *a: datetime(*a, tzinfo=d.ET).astimezone(timezone.utc)   # noqa: E731
        self.assertEqual(d.expected_map(et(2026, 12, 10, 7, 59)), date(2026, 12, 1))
        self.assertEqual(d.expected_map(et(2026, 12, 10, 8, 0)), date(2026, 12, 8))   # 30 min before 08:30
        self.assertEqual(d.expected_map(et(2026, 12, 9, 20, 0)), date(2026, 12, 1))
        self.assertEqual(d.expected_map(et(2026, 12, 14, 9, 0)), date(2026, 12, 8))
        self.assertEqual(d.expected_map(et(2026, 12, 15, 9, 0)), date(2026, 12, 8))   # Tue: not out yet


class TestModel(unittest.TestCase):
    def test_climatology_and_analogs(self):
        maps = d.weekly(rows(year_cat))
        latest = date(2026, 12, 8)                       # 2026 -> D2 all year (x_now = 3)
        s, e = date(2027, 6, 1), date(2027, 8, 31)
        years = list(range(2000, 2027))
        clim, n = d.analog_dist(maps, s, e, latest, 0.0, 0.0, years)
        self.assertEqual(n, 26)                          # 2000's map at the lead is before the data
        self.assertAlmostEqual(sum(clim), 1.0)
        self.assertAlmostEqual(clim[3], 5 / 26)          # 2002, 2008, 2014, 2020 and summer 2026
        sharp, _ = d.analog_dist(maps, s, e, latest, 5.0, 0.0, years)
        # the years whose map at the lead (the December before) matched today's D2:
        # in this pattern the year after a D2 year is a D3 year
        self.assertGreater(sharp[4], 0.95)
        for lam in (0.0, 0.5, 2.0):
            dist, _ = d.analog_dist(maps, s, e, latest, lam, d.PRIOR, years)
            self.assertAlmostEqual(sum(dist), 1.0)
            self.assertTrue(all(p > 0 for p in dist))     # the prior: no category impossible
        self.assertAlmostEqual(d.p_market(clim, "exact", 3), clim[3])
        self.assertAlmostEqual(d.p_market(clim, "atleast", 3), sum(clim[3:]))

    def test_live_dist_uses_past_windows_only(self):
        maps = d.weekly(rows(year_cat))
        dist, info = d.outcome_dist(maps, date(2027, 6, 1), date(2027, 8, 31), date(2026, 12, 8))
        self.assertEqual((info["lead_days"], info["x_now"], info["lam"], info["n_years"]),
                         (175, "D2", 0.5, 26))
        self.assertAlmostEqual(sum(dist), 1.0)

    def test_shipped_constants(self):
        self.assertEqual(d.PRIOR, 2.0)
        lams = [lam for _, lam in d.LAM_BY_LEAD]
        self.assertEqual(lams, sorted(lams, reverse=True))   # today's map matters less further out
        self.assertEqual(d.lam_for(83), 1.0)
        self.assertEqual(d.lam_for(175), 0.5)
        self.assertEqual(d.lam_for(400), 0.25)
        self.assertEqual(d.CUTOFF_DAYS, 14.0)

    def test_backtest_runs(self):
        out = d.backtest({"KS": rows(year_cat)}, [0.0, 1.0], [2.0], [(4, 5)])
        self.assertEqual(len(out), 2)
        self.assertTrue(all(r["n"] > 0 and r["logloss"] > 0 for r in out))


class TestBuild(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.calls = []

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def fetch_to(self, end, name=None):
        def fetch(kind, aoi, s, e):
            self.calls.append((kind, aoi, s))
            nm = name or (("urbanArea", "Austin, TX") if kind == "UrbanArea" else ("stateAbbreviation", "KS"))
            return [r for r in rows(year_cat, end=end, name=nm)
                    if date.fromisoformat(r["mapDate"][:10]) >= s]
        return fetch

    MARKETS = [mk("KXDROUGHTKS-01MAR27-31MAY27-D2", KS), mk("KXDROUGHTKS-01MAR27-31MAY27-NONE", KS_NONE),
               mk("KXDROUGHTURBAN-01JUN27-31AUG27-D2-AUS", URBAN),
               mk("KXDROUGHTTX-01JUN27-31AUG27-D2-TUL", URBAN.replace("Austin, TX", "Tulsa, OK"))]

    def test_prices_and_caches(self):
        out, areas, why = d.build(self.MARKETS, NOW, self.fetch_to(date(2026, 12, 8)), self.dir)
        self.assertEqual(sorted(out), sorted(m["ticker"] for m in self.MARKETS[:3]))
        self.assertEqual(why, "no area code for Tulsa, OK x1")
        e = out["KXDROUGHTKS-01MAR27-31MAY27-D2"]
        self.assertEqual((e["event"], e["kind"], e["k"], e["window"], e["map"], e["lead_days"]),
                         ("KXDROUGHTKS-01MAR27-31MAY27", "exact", "D2", ["2027-03-01", "2027-05-31"],
                          "2026-12-08", 83))
        self.assertEqual(e["fetched_at"], "2026-12-10T18:00:00Z")
        self.assertEqual(len(self.calls), 2)                    # one full read an area
        self.calls.clear()
        d.build(self.MARKETS, NOW, self.fetch_to(date(2026, 12, 8)), self.dir)
        self.assertEqual(self.calls, [])                        # the cache has this week's map

    def test_holds_until_the_new_map(self):
        out, _, why = d.build(self.MARKETS[:1], NOW, self.fetch_to(date(2026, 12, 1)), self.dir)
        self.assertEqual(out, {})                               # Thursday: 12/08 should be out
        self.assertEqual(why, "Kansas: map 2026-12-08 not in yet x1")
        self.calls.clear()
        out, _, _ = d.build(self.MARKETS[:1], NOW, self.fetch_to(date(2026, 12, 8)), self.dir)
        self.assertEqual(len(out), 1)                           # in: priced again
        self.assertEqual(self.calls[0][2], date(2026, 11, 10))  # re-read from 3 weeks before the cache's end

    def test_cutoff_and_a_wrong_area(self):
        late = NOW.replace(year=2027, month=2, day=16)          # Mar 1 is 13 days out
        out, _, why = d.build(self.MARKETS[:1], late, self.fetch_to(date(2027, 2, 9)), self.dir)
        self.assertEqual((out, why), ({}, "window starts inside the cutoff x1"))
        out, areas, why = d.build(self.MARKETS[:1], NOW, self.fetch_to(date(2026, 12, 8),
                                                                     ("stateAbbreviation", "KY")), self.dir)
        self.assertEqual(out, {})
        self.assertIn("not KS", areas["Kansas"]["note"])

    def test_write_files(self):
        def get_json(path, params):
            if path == "/series":
                return {"series": [{"ticker": "KXDROUGHTKS"}, {"ticker": "KXRAINNYCM"},
                                   {"ticker": "KXDROUGHTURBAN"}]}
            return {"markets": [m for m in self.MARKETS if m["ticker"].startswith(params["series_ticker"] + "-")],
                    "cursor": ""}
        out = os.path.join(self.dir, "drought_fair.json")
        n_ev, n_mk, why = d.write_files(out, get_json, NOW, self.fetch_to(date(2026, 12, 8)), self.dir)
        self.assertEqual((n_ev, n_mk, why), (2, 3, ""))
        with open(out, encoding="utf-8") as f:
            js = json.load(f)
        self.assertEqual((js["expected_map"], js["listed"]), ("2026-12-08", 3))
        for t, e in js["markets"].items():
            self.assertTrue(0.0 <= e["p"] <= 1.0)
            self.assertTrue(e["event"] and e["fetched_at"] and e["window"])
        with self.assertRaises(RuntimeError):                   # no drought series: no file
            d.write_files(out, lambda p, q: {"series": []}, NOW, self.fetch_to(date(2026, 12, 8)), self.dir)


if __name__ == "__main__":
    unittest.main()
