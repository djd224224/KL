"""Tests for power_fair.py (Kalshi's monthly wholesale power prices). No network: the
operators' pages and Kalshi are handed in, and requests.get raises."""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()
import json
import math
import os
import shutil
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import power_fair as pf

UTC = timezone.utc
RULE = ("If the all-hours average real-time power price at {hub} is above ${k}/MWh in January 2027, "
        "then the market resolves to Yes.")
SEC = ("Period: January 1, 2027 at midnight EST to February 1, 2027 at midnight EST.\n"
       "Simple average of all applicable intervals.")


def market(series, k, close="2027-02-01T05:59:00Z", **kw):
    hub = pf.HUBS[series][0]
    return dict({"ticker": f"{series}-01JAN27-T{k}", "event_ticker": f"{series}-01JAN27",
                 "rules_primary": RULE.format(hub=hub, k=k), "rules_secondary": SEC,
                 "strike_type": "greater", "floor_strike": k, "close_time": close}, **kw)


def ercot_page(rows, hou=20.0, north=18.0, west=16.0, last4=None):
    """ERCOT's settlement point page: a header row, then a row an interval."""
    cells = lambda v: "<tr>" + "".join(f"<td>{x}</td>" for x in v) + "</tr>"  # noqa: E731
    out = ["<table><tr><th>Oper Day</th><th>Interval Ending</th><th>HB_BUSAVG</th><th>HB_HOUSTON</th>"
           "<th>HB_NORTH</th><th>HB_WEST</th></tr>"]
    for i in range(rows):
        h = last4 if last4 is not None and i >= rows - 4 else hou
        out.append(cells(["01/01/2027", i, 1, h, north, west]))
    return "".join(out) + "</table>"


def miso_line(v=30.0, n=24):
    return pf.MISO_ROW + ",".join(str(v) for _ in range(n))


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="pf_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        p = mock.patch.object(pf.requests, "get", side_effect=AssertionError("network"))
        p.start()
        self.addCleanup(p.stop)

    def days(self, upto, n=40, v=20.0):
        return {str(upto - timedelta(days=i)): [96, v, "final"] for i in range(1, n + 1)}


class TestModel(Base):
    def test_probability_falls_with_the_strike_and_ends_at_the_answer(self):
        ps = [pf.p_above(k, 25, 31) for k in (10, 20, 25, 30, 50, 100)]
        self.assertEqual(ps, sorted(ps, reverse=True))
        self.assertTrue(0.5 < ps[2] < 0.6)                  # the storm case lifts the middle
        self.assertEqual(pf.p_above(30, 25, 31, 31, 30.5), 1.0)
        self.assertEqual(pf.p_above(31, 25, 31, 31, 30.5), 0.0)

    def test_what_has_happened_counts(self):
        # 20 of 31 days at $40: a $20 strike is already past reach of the rest
        self.assertEqual(pf.p_above(20, 15, 31, 20, 40), 1.0)
        self.assertGreater(pf.p_above(30, 20, 31, 20, 40), pf.p_above(30, 20, 31))

    def test_the_storm_case_keeps_a_tail(self):
        with mock.patch.object(pf, "STORM_Q", 0.0):
            thin = pf.p_above(60, 20, 31)
        self.assertLess(thin, 0.001)
        self.assertGreater(pf.p_above(60, 20, 31), 0.015)

    def test_level_is_the_median_of_the_last_30_days(self):
        d = self.days(date(2027, 1, 1))
        self.assertEqual(pf.level_of(d, date(2027, 1, 1)), 20.0)
        d["2026-12-31"][1] = 900.0                          # one spike does not move it
        self.assertEqual(pf.level_of(d, date(2027, 1, 1)), 20.0)
        self.assertEqual(pf.level_of(self.days(date(2027, 1, 1), v=-3.0), date(2027, 1, 1)), pf.LEVEL_FLOOR)
        self.assertIsNone(pf.level_of(self.days(date(2027, 1, 1), n=19), date(2027, 1, 1)))

    def test_month_state_stops_at_the_first_gap(self):
        d = self.days(date(2027, 1, 6))
        st = pf.month_state(d, 2027, 1, date(2027, 1, 6), [0.5, 40.0])
        self.assertEqual((st["total"], st["done"], st["newest"]), (31, 5.5, "2027-01-05"))
        self.assertAlmostEqual(st["avg"], (5 * 20 + 0.5 * 40) / 5.5)
        del d["2027-01-03"]
        st = pf.month_state(d, 2027, 1, date(2027, 1, 6), [0.5, 40.0])
        self.assertEqual((st["done"], st["avg"]), (2.0, 20.0))   # ...and today's hours wait

    def test_fit_level_finds_the_level_that_made_the_ladder(self):
        lad = [(k, pf.p_above(k, 42, 31)) for k in (35, 45, 55, 80)]
        self.assertAlmostEqual(pf.fit_level(lad, 31), 42, places=3)
        self.assertIsNone(pf.fit_level(lad[:1], 31))

    def test_anchor_needs_hours_and_takes_the_median(self):
        now = 1_800_000_000
        hours = {now - 3600 * i: [(k, pf.p_above(k, 42, 31)) for k in (35, 45)] for i in range(1, 6)}
        hours[now - 3600] = [(k, pf.p_above(k, 90, 31)) for k in (35, 45)]   # one baited hour
        lvl, n = pf.anchor_level(hours, 31, now)
        self.assertEqual(n, 5)
        self.assertAlmostEqual(lvl, 42, places=3)
        self.assertEqual(pf.anchor_level(dict(list(hours.items())[:3]), 31, now), (None, 3))
        old = {t - 60 * 3600: v for t, v in hours.items()}
        self.assertEqual(pf.anchor_level(old, 31, now), (None, 0))


class TestRules(Base):
    def test_each_hub_reads_its_own_rule(self):
        for s in pf.HUBS:
            self.assertEqual(pf.parse_market(s, market(s, 65)), {"k": 65.0, "year": 2027, "month": 1}, s)

    def test_fails_closed_on_anything_else(self):
        s = "KXERCOTHOUM"
        good = market(s, 65)
        for bad in (dict(good, rules_primary=good["rules_primary"].replace("Houston", "North")),
                    dict(good, rules_primary=good["rules_primary"].replace("real-time", "day-ahead")),
                    dict(good, rules_primary=good["rules_primary"].replace("in January 2027", "for the week ending January 8, 2027")),
                    dict(good, rules_secondary="Peak hours only."),
                    dict(good, strike_type="less"), dict(good, floor_strike=60), dict(good, floor_strike=None),
                    dict(good, close_time="2027-01-20T05:59:00Z"), dict(good, close_time=None)):
            self.assertIn("err", pf.parse_market(s, bad))
        self.assertIn("err", pf.parse_market("KXPJMWESTW", good))


class TestPages(Base):
    def test_ercot_and_miso_pages(self):
        px = pf.parse_ercot(ercot_page(96, hou="1,020.50"))
        self.assertEqual((len(px["HB_HOUSTON"]), px["HB_HOUSTON"][0], px["HB_WEST"][0]), (96, 1020.5, 16.0))
        self.assertEqual(pf.parse_ercot("<html>down</html>"), {})
        self.assertEqual(pf.parse_miso("a\n" + miso_line(30.0) + "\nb"), [30.0] * 24)
        self.assertEqual(pf.parse_miso("nothing"), [])

    def test_update_days_reads_what_is_missing_and_says_who_answered(self):
        now = datetime(2027, 1, 3, 18, tzinfo=UTC)          # noon Central
        asked = []

        def get(url):
            asked.append(url)
            if "ercot" in url:
                return ercot_page(48 if "20270103" in url else 96)
            if "20270102" in url and "final" in url:
                return None                                 # not posted yet
            return miso_line()
        store = {}
        part, errs, ok = pf.update_days(store, now, date(2026, 12, 30), get)
        self.assertEqual((errs, ok), ([], {"ercot": True, "miso": True}))
        self.assertEqual(part["HB_HOUSTON"], [0.5, 20.0, 20.0])
        self.assertEqual(sorted(store["HB_HOUSTON"]), ["2026-12-30", "2026-12-31", "2027-01-01", "2027-01-02"])
        self.assertEqual(store["INDIANA"]["2027-01-02"][2], "prelim")
        # the next pass asks for today's page and the preliminary day's final file alone
        asked.clear()
        pf.update_days(store, now, date(2026, 12, 30), get)
        self.assertEqual(len(asked), 2)

    def test_a_dead_page_is_not_a_read(self):
        def get(url):
            raise OSError("down")
        part, errs, ok = pf.update_days({}, datetime(2027, 1, 3, 18, tzinfo=UTC), date(2027, 1, 1), get)
        self.assertEqual((part, ok), ({}, {"ercot": False, "miso": False}))
        self.assertTrue(errs)


class TestEvent(Base):
    EV = {"series": "KXERCOTHOUM", "year": 2027, "month": 1, "markets": {"a": 20.0, "b": 60.0}}
    PJM = {"series": "KXPJMWESTM", "year": 2027, "month": 1, "markets": {"a": 35.0, "b": 80.0}}

    def fair(self, now, ev=None, store=None, part=None, anchor=None):
        d = pf.central_date(now)
        store = {"HB_HOUSTON": self.days(d)} if store is None else store
        return pf.event_fair(ev or self.EV, store, part or {}, anchor, now)

    def test_ercot_prices_and_stops_three_days_before_the_end(self):
        r = self.fair(datetime(2027, 1, 10, 18, tzinfo=UTC))
        self.assertGreater(r["ps"]["a"], r["ps"]["b"])
        self.assertEqual((r["level"], r["days_done"]), (20.0, 9.0))
        self.assertIn("days left", self.fair(datetime(2027, 1, 30, 18, tzinfo=UTC))["why"])

    def test_ercot_stands_aside_on_old_days_or_a_spike(self):
        now = datetime(2027, 1, 10, 18, tzinfo=UTC)
        old = {"HB_HOUSTON": self.days(date(2027, 1, 6))}
        self.assertIn("newest price day", self.fair(now, store=old)["why"])
        self.assertIn("newest price day", self.fair(now, store={})["why"])
        self.assertIn("spike", self.fair(now, part={"HB_HOUSTON": [0.5, 60.0, 400.0]})["why"])
        self.assertIn("ps", self.fair(now, part={"HB_HOUSTON": [0.5, 60.0, 140.0]}))

    def test_pjm_needs_its_ladder_and_stops_a_week_before(self):
        now = datetime(2027, 1, 10, 18, tzinfo=UTC)
        a = {"level": 42.0, "hours": 10, "weeks": [38, 43]}
        r = self.fair(now, self.PJM, anchor=a)
        self.assertAlmostEqual(r["ps"]["a"], pf.p_above(35, 42, 31))
        self.assertIn("not read", self.fair(now, self.PJM)["why"])
        self.assertIn("far from", self.fair(now, self.PJM, anchor=dict(a, why="far from it"))["why"])
        self.assertIn("not public", self.fair(datetime(2027, 1, 26, tzinfo=UTC), self.PJM, anchor=a)["why"])


class TestFile(Base):
    NOW = datetime(2027, 1, 3, 18, tzinfo=UTC)

    def kalshi(self, level=42.0, weeks=("40", "43", "39")):
        def get(path, params):
            if path.endswith("candlesticks"):
                k = float(path.split("-T")[1].split("/")[0])
                p = pf.p_above(k, level, 31)
                c = [{"end_period_ts": params["end_ts"] - 3600 * i,
                      "yes_bid": {"close_dollars": f"{p - 0.02:.4f}"}, "yes_ask": {"close_dollars": f"{p + 0.02:.4f}"}}
                     for i in range(1, 9)]
                return {"candlesticks": c}
            s = params["series_ticker"]
            if params["status"] == "settled":
                return {"markets": [{"close_time": f"2026-12-{d}T22:00:00Z", "expiration_value": v}
                                    for d, v in zip((11, 18, 25), weeks)]}
            ks = (20, 65) if "ERCOT" in s else (35, 45, 80)
            return {"markets": [market(s, k) for k in ks] if s in ("KXERCOTHOUM", "KXPJMWESTM") else []}
        return get

    def pages(self, url):
        return ercot_page(48 if "20270103" in url else 96) if "ercot" in url else miso_line()

    def write(self, now=None, kalshi=None, pages=None):
        path = os.path.join(self.dir, "power_fair.json")
        r = pf.write_fair_file(path, now or self.NOW, kalshi or self.kalshi(), pages or self.pages)
        with open(path, encoding="utf-8") as f:
            return r, json.load(f)

    def test_writes_the_loaders_shape_and_keeps_its_days(self):
        r, js = self.write()
        self.assertEqual((r, js["errors"]), ((5, 0), []))
        m = js["markets"]["KXERCOTHOUM-01JAN27-T20"]
        self.assertEqual((m["event"], m["fetched_at"]), ("KXERCOTHOUM-01JAN27", "2027-01-03T18:00:00Z"))
        self.assertAlmostEqual(js["event_fair"]["KXPJMWESTM-01JAN27"]["level"], 42, delta=0.5)
        self.assertIn("2027-01-02", js["days"]["HB_HOUSTON"])
        # inside the page limit nothing is read again
        (ok, _m), js2 = self.write(self.NOW + timedelta(seconds=300),
                                   pages=mock.Mock(side_effect=AssertionError("read again")))
        self.assertEqual((ok, js2["errors"]), (5, []))

    def test_dead_pages_leave_the_fair_to_age_out(self):
        self.write()
        later = self.NOW + timedelta(hours=3)
        _r, js = self.write(later, pages=mock.Mock(side_effect=OSError("down")))
        self.assertEqual(js["markets"]["KXERCOTHOUM-01JAN27-T20"]["fetched_at"], "2027-01-03T18:00:00Z")
        self.assertEqual(js["markets"]["KXPJMWESTM-01JAN27-T35"]["fetched_at"], "2027-01-03T21:00:00Z")
        self.assertTrue(js["errors"])

    def test_a_pjm_level_far_from_its_last_weeks_prices_nothing(self):
        (ok, miss), js = self.write(kalshi=self.kalshi(weeks=("15", "16", "14")))
        self.assertEqual((ok, miss), (2, 1))
        self.assertIn("far from the last weeks'", js["event_fair"]["KXPJMWESTM-01JAN27"]["why"])

    def test_a_rule_it_cannot_read_takes_the_whole_event_out(self):
        get0 = self.kalshi()

        def get(path, params):
            js = get0(path, params)
            if params.get("series_ticker") == "KXERCOTHOUM" and js.get("markets"):
                js["markets"][0]["rules_secondary"] = "Peak hours only."
            return js
        (ok, miss), js = self.write(kalshi=get)
        self.assertEqual((ok, miss), (3, 1))


if __name__ == "__main__":
    unittest.main()
