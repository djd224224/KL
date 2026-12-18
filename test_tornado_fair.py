"""tornado_fair.py: the monthly tornado count fair (Jack 2026-12-17: "quote with fair").

Every test runs on made-up histories and canned SPC / NWS texts: nothing is read
from the network, and the only files written are under a temp directory."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import shutil
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime

import tornado_fair as tf

UTC = timezone.utc
A = 5                                # ages kept in the made-up histories


def hist(counts=None, states=None, first="2015-01-01", mature="2020-12-31", fill_states=True):
    """A History: `counts` {day: one count for every age, or the list}, `states`
    {day: [8 levels]}; with fill_states every other day's outlook is level 0."""
    cs = {}
    for d, v in (counts or {}).items():
        cs[d.isoformat()] = list(v) if isinstance(v, (list, tuple)) else [v] * (A + 2)
    st = {}
    if fill_states:
        d0, d1 = date.fromisoformat(first), date.fromisoformat(mature)
        for i in range((d1 - d0).days + 1):
            st[(d0 + timedelta(days=i)).isoformat()] = [0] * 8
    for d, v in (states or {}).items():
        st[d.isoformat()] = list(v)
    return tf.History({"A": A, "first": first, "mature": mature, "counts": cs, "states": st})


JUNE = tf.month_days(2021, 6)


def quiet(first_day, n=8):
    """Outlook states: level 0 at leads 1..n from `first_day`."""
    return {first_day + timedelta(days=i): (i + 1, 0) for i in range(n)}


RULE = "If the preliminary number of tornadoes in December 2026 is above {k}, then the market resolves to Yes."


def market(k=100, ticker=None, **over):
    m = {"ticker": ticker or f"KXTORNADO-26DEC-{k}", "event_ticker": "KXTORNADO-26DEC",
         "rules_primary": RULE.format(k=k), "strike_type": "greater", "floor_strike": k,
         "close_time": "2027-01-01T04:59:00Z"}
    m.update(over)
    return m


def pts(day_n, valid, sections, issued="1019 AM CST THU DEC 17 2026"):
    """One outlook points product: `sections` {name: [label lines]} for one day."""
    head = "PROBABILISTIC" if day_n == 1 else "CATEGORICAL"
    out = ["000", "WUUS01 KWNS 171621", f"PTSDY{day_n}", "",
           f"DAY {day_n} CONVECTIVE OUTLOOK AREAL OUTLINE", "NWS STORM PREDICTION CENTER NORMAN OK",
           issued, "", f"VALID TIME {valid}", "", f"{head} OUTLOOK POINTS DAY {day_n}", ""]
    for name, labels in sections.items():
        out += [f"... {name} ...", ""]
        for lb in labels:
            out += [f"{lb:6s} 25828247 27028128 27568045 27977954", "       28038009 28297991"]
        out += ["", "&&", ""]
    return "\n".join(out)


def d48(valid, by_day):
    out = ["000", "WUUS48 KWNS 170912", "PTSD48", "", "DAY 4-8 CONVECTIVE OUTLOOK AREAL OUTLINE",
           "NWS STORM PREDICTION CENTER NORMAN OK", "0310 AM CST THU DEC 17 2026", "",
           f"VALID TIME {valid}", ""]
    for n in range(4, 9):
        out += [f"SEVERE WEATHER OUTLOOK POINTS DAY {n}  ", "", "... ANY SEVERE ...", ""]
        for lb in by_day.get(n, []):
            out += [f"{lb}   30089326 30259488 31379553 32119548 33859473 34679391", "       34889247"]
        out += ["&&", ""]
    return "\n".join(out)


class TestMarket(unittest.TestCase):
    def test_the_live_rule_word_for_word(self):
        m = market(100)
        self.assertEqual(m["rules_primary"], "If the preliminary number of tornadoes in December 2026 "
                                              "is above 100, then the market resolves to Yes.")
        s = tf.parse_market(m)
        self.assertEqual((s["year"], s["month"], s["k"], s["event"]), (2026, 12, 100.0, "KXTORNADO-26DEC"))
        self.assertEqual(s["close"], datetime(2027, 1, 1, 4, 59, tzinfo=UTC))
        self.assertEqual(tf.parse_market(market(1250, rules_primary=RULE.format(k="1,250")))["k"], 1250.0)

    def test_anything_that_disagrees_is_not_priced(self):
        for bad in (market(100, strike_type="less"),                      # another shape
                    market(100, floor_strike=125),                        # the strike field
                    market(100, ticker="KXTORNADO-26DEC-125"),            # the ticker's strike
                    market(100, ticker="KXTORNADO-26NOV-100"),            # the ticker's month
                    market(100, ticker="KXTORNADO-27DEC-100"),            # the ticker's year
                    market(100, rules_primary="If the number of tornadoes is above 100"),
                    market(100, close_time=None),
                    market(100, ticker="KXTORNADOX-26DEC-100"),
                    market(100, ticker="KXTORNADO-26DEC")):
            self.assertIsNone(tf.parse_market(bad), bad)

    def test_month_helpers(self):
        self.assertEqual(len(tf.month_days(2026, 12)), 31)
        self.assertEqual(tf.month_days(2028, 2)[-1], date(2028, 2, 29))
        self.assertEqual(tf.next_month_first(2026, 12), date(2027, 1, 1))
        self.assertEqual(tf.next_month_first(2026, 6), date(2026, 7, 1))


class TestOutlookProducts(unittest.TestCase):
    ISSUED = datetime(2026, 12, 17, 16, 21, tzinfo=UTC)

    def test_day1_reads_the_tornado_probability(self):
        for labels, level in (([], 0), (["0.02"], 1), (["0.02", "0.05"], 2), (["0.02", "0.05", "0.10", "SIGN"], 3),
                              (["0.15"], 4), (["0.30"], 4), (["0.07"], 2)):
            got = tf.parse_pts(pts(1, "171630Z - 181200Z", {"TORNADO": labels, "HAIL": ["0.15"],
                                                            "CATEGORICAL": ["TSTM", "ENH"]}), self.ISSUED)
            self.assertEqual(got, {date(2026, 12, 17): (1, level)}, labels)

    def test_the_running_day_after_midnight(self):
        # the 01Z update is still the day that began at 12Z the day before
        got = tf.parse_pts(pts(1, "180100Z - 181200Z", {"TORNADO": ["0.05"]}),
                           datetime(2026, 12, 18, 0, 55, tzinfo=UTC))
        self.assertEqual(got, {date(2026, 12, 17): (1, 2)})

    def test_day2_and_day3_read_the_category(self):
        for labels, level in (([], 0), (["TSTM"], 0), (["TSTM", "MRGL"], 1), (["SLGT", "MRGL"], 2),
                              (["ENH"], 3), (["MDT"], 4), (["HIGH", "TSTM"], 4)):
            got = tf.parse_pts(pts(2, "181200Z - 191200Z", {"TORNADO": ["0.10"], "CATEGORICAL": labels}),
                               self.ISSUED)
            self.assertEqual(got, {date(2026, 12, 18): (2, level)}, labels)
        got = tf.parse_pts(pts(3, "191200Z - 201200Z", {"ANY SEVERE": ["0.15"], "CATEGORICAL": ["SLGT"]}),
                           self.ISSUED)
        self.assertEqual(got, {date(2026, 12, 19): (3, 2)})

    def test_day4_to_8(self):
        # 2026-12-17's own product: 15% areas on Day 6 and Day 7
        got = tf.parse_pts(d48("201200Z - 251200Z", {6: ["0.15"], 7: ["0.15"]}),
                           datetime(2026, 12, 17, 9, 12, tzinfo=UTC))
        self.assertEqual(got, {date(2026, 12, 20): (4, 0), date(2026, 12, 21): (5, 0),
                               date(2026, 12, 22): (6, 1), date(2026, 12, 23): (7, 1),
                               date(2026, 12, 24): (8, 0)})
        got = tf.parse_pts(d48("201200Z - 251200Z", {4: ["0.15", "0.30"]}),
                           datetime(2026, 12, 17, 9, 12, tzinfo=UTC))
        self.assertEqual(got[date(2026, 12, 20)], (4, 2))

    def test_a_valid_time_across_a_month_end(self):
        got = tf.parse_pts(d48("021200Z - 071200Z", {}), datetime(2026, 12, 30, 9, 30, tzinfo=UTC))
        self.assertEqual(sorted(got)[0], date(2027, 1, 2))
        got = tf.parse_pts(pts(1, "010100Z - 011200Z", {"TORNADO": []}),
                           datetime(2027, 1, 1, 0, 50, tzinfo=UTC))
        self.assertEqual(got, {date(2026, 12, 31): (1, 0)})

    def test_not_understood_raises(self):
        with self.assertRaises(ValueError):
            tf.parse_pts("nothing here", self.ISSUED)
        with self.assertRaises(ValueError):                          # no TORNADO section on Day 1
            tf.parse_pts(pts(1, "171630Z - 181200Z", {"CATEGORICAL": ["TSTM"]}), self.ISSUED)
        with self.assertRaises(ValueError):                          # a category this code does not know
            tf.parse_pts(pts(2, "181200Z - 191200Z", {"CATEGORICAL": ["XTRM"]}), self.ISSUED)
        with self.assertRaises(ValueError):                          # valid time nowhere near the issue
            tf.parse_pts(pts(1, "051630Z - 061200Z", {"TORNADO": []}), self.ISSUED)


class TestSimulate(unittest.TestCase):
    def test_a_finished_month_is_its_page(self):
        page = {d: 0 for d in JUNE}
        page[date(2021, 6, 10)] = 30
        r = tf.simulate(hist(), JUNE, page, date(2021, 7, 1), {}, date(2021, 7, 1), {},
                        [25, 30, 35], lags=(0,), n=200)
        self.assertEqual(r["p"], {25: 1.0, 30: 0.0, 35: 0.0})          # strictly more than K
        self.assertEqual((r["mean"], r["count_now"]), (30.0, 30))

    def test_a_day_on_the_page_grows_as_past_days_its_size_did(self):
        # 20 January days: 2 on their first page, 4 from age 3 on
        h = hist({date(2016, 1, i): [2, 2, 2, 4, 4, 4, 4] for i in range(1, 21)})
        page = {d: 0 for d in JUNE[:10]}
        page[date(2021, 6, 10)] = 2
        r = tf.simulate(h, JUNE, page, date(2021, 6, 11), {}, date(2021, 6, 11),
                        quiet(date(2021, 6, 11)), [3, 4], lags=(0,), n=300)
        self.assertEqual(r["p"], {3: 1.0, 4: 0.0})
        self.assertEqual((r["grown_days"], r["count_now"]), (1, 2))
        r = tf.simulate(h, JUNE, page, date(2021, 6, 11), {}, date(2021, 6, 11),
                        quiet(date(2021, 6, 11)), [1, 2], lags=(0,), n=300, use_growth=False)
        self.assertEqual(r["p"], {1: 1.0, 2: 0.0})                     # the alternative: frozen

    def test_a_coming_day_is_a_past_day_with_its_outlook(self):
        # 30 spring days (far enough back that no stretch drawn for late June holds one)
        special = [date(2017, 4, 20) + timedelta(days=i) for i in range(30)]
        h = hist({d: 10 for d in special}, {d: [2, 9, 9, 9, 9, 9, 9, 9] for d in special})
        page = {d: 0 for d in JUNE[:10]}
        states = quiet(date(2021, 6, 11))
        states[date(2021, 6, 11)] = (1, 2)
        r = tf.simulate(h, JUNE, page, date(2021, 6, 11), {}, date(2021, 6, 11), states,
                        [9, 10], lags=(0,), n=300)
        self.assertEqual(r["p"], {9: 1.0, 10: 0.0})
        self.assertEqual(r["pools"]["2021-06-11"], {"lead": 1, "level": 2, "n": 30, "season": 75})
        self.assertEqual((r["outlook_days"], r["climo_days"]), (8, 12))
        # without the outlooks the day is calendar history like the rest
        r = tf.simulate(h, JUNE, page, date(2021, 6, 11), {}, date(2021, 6, 11), states,
                        [9], lags=(0,), n=300, use_outlook=False)
        self.assertEqual((r["p"][9], r["climo_days"]), (0.0, 20))
        # leaving the pool's own year out leaves no past day: no fair
        with self.assertRaises(ValueError):
            tf.simulate(h, JUNE, page, date(2021, 6, 11), {}, date(2021, 6, 11), states, [9],
                        lags=(0,), n=50, skip_year=2017)

    def test_a_thin_pool_reaches_wider_in_the_calendar(self):
        special = [date(2017, 1, 1) + timedelta(days=i) for i in range(30)]       # January
        h = hist({d: 10 for d in special}, {d: [2, 9, 9, 9, 9, 9, 9, 9] for d in special})
        states = quiet(date(2021, 6, 11))
        states[date(2021, 6, 11)] = (1, 2)
        r = tf.simulate(h, JUNE, {d: 0 for d in JUNE[:10]}, date(2021, 6, 11), {}, date(2021, 6, 11),
                        states, [9], lags=(0,), n=100)
        self.assertEqual(r["pools"]["2021-06-11"]["season"], 400)
        self.assertEqual(r["p"][9], 1.0)

    def test_days_past_the_outlooks_come_as_one_past_stretch(self):
        y18 = [date(2018, 1, 1) + timedelta(days=i) for i in range(365)]
        r = tf.simulate(hist({d: 5 for d in y18}), JUNE, {}, date(2021, 6, 1), {}, date(2021, 6, 1), {},
                        [100, 149, 150], lags=(0,), n=6000)
        self.assertEqual(r["climo_days"], 30)
        self.assertAlmostEqual(r["p"][100], 1 / 6.0, delta=0.03)       # one year in six, whole
        self.assertAlmostEqual(r["p"][149], 1 / 6.0, delta=0.03)
        self.assertEqual(r["p"][150], 0.0)
        self.assertIn(r["p50"], (0,))

    def test_the_settlement_morning_decides_how_far_a_late_day_has_filled(self):
        # 20 January days: 3 on the first page, 6 on every later one
        h = hist({date(2016, 1, i): [3, 6, 6, 6, 6, 6, 6] for i in range(1, 21)})
        page = {d: 0 for d in JUNE}
        page[date(2021, 6, 30)] = 3
        args = (h, JUNE, page, date(2021, 7, 1), {}, date(2021, 7, 1), {}, [4])
        self.assertEqual(tf.simulate(*args, lags=(0,), n=200)["p"][4], 0.0)      # settled on the first page
        self.assertEqual(tf.simulate(*args, lags=(1,), n=200)["p"][4], 1.0)      # a day later
        self.assertAlmostEqual(tf.simulate(*args, lags=(0, 1), n=4000)["p"][4], 0.5, delta=0.04)

    def test_reports_already_in_are_a_floor(self):
        r = tf.simulate(hist(), JUNE, {d: 0 for d in JUNE[:10]}, date(2021, 6, 11),
                        {date(2021, 6, 11): 7}, date(2021, 6, 11), quiet(date(2021, 6, 11)),
                        [6, 7], lags=(0,), n=200)
        self.assertEqual((r["p"], r["count_now"]), ({6: 1.0, 7: 0.0}, 7))

    def test_a_finished_day_not_on_the_page_yet_grows_from_its_reports(self):
        # 12Z to 14Z: yesterday is over, the page has not been rebuilt
        h = hist({date(2016, 1, i): [2, 4, 4, 4, 4, 4, 4] for i in range(1, 21)})
        page = {d: 0 for d in JUNE[:9]}
        r = tf.simulate(h, JUNE, page, date(2021, 6, 10), {date(2021, 6, 10): 2, date(2021, 6, 11): 0},
                        date(2021, 6, 11), quiet(date(2021, 6, 11)), [3, 4], lags=(0,), n=200)
        self.assertEqual(r["p"], {3: 1.0, 4: 0.0})

    def test_probabilities_fall_with_the_strike(self):
        days = [date(2016, 1, 1) + timedelta(days=i) for i in range(0, 1800, 3)]
        h = hist({d: [1 + (i % 7), 2 + (i % 9), 3 + (i % 9), 3 + (i % 11), 4 + (i % 11), 4 + (i % 11),
                      5 + (i % 11)] for i, d in enumerate(days)})
        page = {d: (2 if d.day % 4 == 0 else 0) for d in JUNE[:10]}
        r = tf.simulate(h, JUNE, page, date(2021, 6, 11), {}, date(2021, 6, 11),
                        quiet(date(2021, 6, 11)), [10, 25, 50, 75, 100, 150], n=2000)
        ps = [r["p"][k] for k in (10, 25, 50, 75, 100, 150)]
        self.assertEqual(ps, sorted(ps, reverse=True))
        self.assertTrue(all(0.0 <= p <= 1.0 for p in ps))
        self.assertTrue(r["p10"] <= r["p50"] <= r["p90"])
        again = tf.simulate(h, JUNE, page, date(2021, 6, 11), {}, date(2021, 6, 11),
                            quiet(date(2021, 6, 11)), [10, 25, 50, 75, 100, 150], n=2000)
        self.assertEqual(again["p"], r["p"])                             # same inputs, same fair


class TestHistory(unittest.TestCase):
    def test_counts_by_age(self):
        h = hist({date(2016, 5, 1): [1, 2, 3, 4, 5, 6, 9]})
        # age -1 = a page built before the day ended: the day is not on it
        self.assertEqual([h.count(date(2016, 5, 1), a) for a in (-1, 0, 3, 5, 6, 40)], [0, 1, 4, 6, 9, 9])
        self.assertEqual(h.count(date(2016, 5, 2), 3), 0)                # a day not listed had none
        self.assertEqual(h.state(date(2016, 5, 1), 4), 0)
        self.assertIsNone(hist(fill_states=False).state(date(2016, 5, 1), 1))

    def test_a_bad_file_raises(self):
        with self.assertRaises(ValueError):
            hist({date(2016, 5, 1): [1, 2]})
        with self.assertRaises(ValueError):
            hist(first="2020-01-01", mature="2019-01-01")
        with self.assertRaises(KeyError):
            tf.History({"A": 5})

    def test_growth_pools_borrow_the_next_size_when_thin(self):
        counts = {date(2016, 1, i): [1, 1, 1, 1, 1, 1, 1] for i in range(1, 21)}
        counts.update({date(2016, 3, i): [40, 80, 80, 80, 80, 80, 80] for i in range(1, 4)})
        counts.update({date(2016, 4, i): [20, 30, 30, 30, 30, 30, 30] for i in range(1, 21)})
        h = hist(counts)
        self.assertEqual(len(h.growth_pool(0, 1, None)), 20)
        self.assertEqual(len(h.growth_pool(0, 50, None)), 23)            # 3 of its size + the 16-31s
        self.assertEqual(len(h.growth_pool(0, 50, 2016)), 0)

    def test_the_shipped_history(self):
        path = os.path.join(os.path.dirname(os.path.abspath(tf.__file__)), "tornado_fair_history.json")
        h = tf.load_history(path)
        self.assertEqual(h.A, 40)
        self.assertLessEqual(h.first, date(2016, 1, 1))
        self.assertGreaterEqual(h.mature, date(2026, 10, 31))
        self.assertGreater(len(h.counts), 1500)
        # every day of the span has an outlook state on file at some lead
        missing = [d for d in h.days if d not in h.states]
        self.assertLess(len(missing), 40, missing[:5])
        # counts never fall as a day ages (the rebuilt filter only adds or replaces)
        self.assertTrue(all(c[i] <= c[i + 1] for c in h.counts.values() for i in range(len(c) - 1)))


def canned(now, page_total=78, built="2026-12-17T14:08:33Z", live_rows=0, day1=(), d6=("0.15",),
           issued=None, live_status=200, daily=None):
    """A fetch for 2026-12-17's own inputs: the page at 78, a quiet Day 1, 15% on Days 6 and 7."""
    issued = issued or {"DY1": "2026-12-17T16:21:00+00:00", "DY2": "2026-12-17T06:00:00+00:00",
                        "DY3": "2026-12-17T08:28:00+00:00", "D48": "2026-12-17T09:12:00+00:00"}
    texts = {"DY1": pts(1, "171630Z - 181200Z", {"TORNADO": list(day1), "CATEGORICAL": ["TSTM"]}),
             "DY2": pts(2, "181200Z - 191200Z", {"CATEGORICAL": []}),
             "DY3": pts(3, "191200Z - 201200Z", {"CATEGORICAL": []}),
             "D48": d48("201200Z - 251200Z", {6: list(d6), 7: list(d6)})}
    daily = daily or {"1202": 1, "1203": 2, "1204": 9, "1205": 23, "1206": 39, "1210": 2, "1214": 2}
    calls = []

    def fetch(url):
        calls.append(url)
        if "/climo/summary/" in url:
            if built is None:
                return 404, {}, b""
            body = {"torn": page_total, "daily": {f"12{d:02d}": {"torn": daily.get(f"12{d:02d}", 0)}
                                                  for d in range(1, 17)}}
            lm = format_datetime(datetime.fromisoformat(built.replace("Z", "+00:00")), usegmt=True)
            return 200, {"Last-Modified": lm}, json.dumps(body).encode()
        if "_rpts_filtered_torn.csv" in url:
            if live_status != 200:
                return live_status, {}, b""
            rows = ["Time,F_Scale,Location,County,State,Lat,Lon,Comments"] + [
                f"19{i:02d},UNK,2 N TOWN,COUNTY,AL,33.1,-87.{i},A TORNADO (BMX)" for i in range(live_rows)]
            return 200, {}, "\n".join(rows).encode()
        for loc in texts:
            if url.endswith(f"/locations/{loc}"):
                return 200, {}, json.dumps({"@graph": [{"id": f"{loc}-{issued[loc]}",
                                                        "issuanceTime": issued[loc]}]}).encode()
            if f"/products/{loc}-" in url:
                return 200, {}, json.dumps({"productText": texts[loc]}).encode()
        raise AssertionError(url)
    fetch.calls = calls
    return fetch


NOW = datetime(2026, 12, 17, 17, 0, tzinfo=UTC)
DEC_MARKETS = [market(k) for k in (50, 100, 125, 150)]    # the page reads 78: 50 is long passed


def dec_hist():
    """Past late autumns: a quiet outlook is a quiet day; a 15% Day 6-8 area is 20 tornadoes
    (November days: no stretch of the calendar drawn for late December holds one)."""
    special = [date(y, 11, 1) + timedelta(days=i) for y in (2016, 2017, 2018) for i in range(12)]
    return hist({d: 20 for d in special},
                {d: [9, 9, 9, 9, 9, 1, 1, 1] for d in special}, mature="2025-12-31")


class TestBuild(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="tornado_fair_test_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        tf._pts_cache.clear()
        self._knobs = (tf.BIG_DAY, tf.BIG_HOLD_DAYS)
        tf.BIG_DAY, tf.BIG_HOLD_DAYS = 10, 10
        self.addCleanup(lambda: setattr(tf, "BIG_DAY", self._knobs[0]))
        self.addCleanup(lambda: setattr(tf, "BIG_HOLD_DAYS", self._knobs[1]))

    def build(self, now=NOW, markets=None, **kw):
        tf._pts_cache.clear()
        fetch = canned(now, **kw)
        out, events, why = tf.build(markets or DEC_MARKETS, now, fetch, dec_hist(),
                                    os.path.join(self.tmp, "rec"))
        return out, events, why, fetch

    def test_the_month_is_priced(self):
        out, events, why, _f = self.build()
        self.assertEqual(why, "")
        ev = events["KXTORNADO-26DEC"]
        self.assertEqual((ev["page_total"], ev["count_now"], ev["hold"]), (78, 78, ""))
        self.assertEqual(ev["outlook"]["2026-12-22"], [6, 1])
        self.assertEqual(ev["live"], {"2026-12-17": 0})
        # 78 on the page + two days drawn from the 15% pool (20 each): 118
        self.assertEqual({t: e["p"] for t, e in out.items()},
                         {"KXTORNADO-26DEC-50": 1.0, "KXTORNADO-26DEC-100": 1.0,
                          "KXTORNADO-26DEC-125": 0.0, "KXTORNADO-26DEC-150": 0.0})
        e = out["KXTORNADO-26DEC-100"]
        self.assertEqual((e["event"], e["fetched_at"], e["k"]), ("KXTORNADO-26DEC", "2026-12-17T17:00:00Z", 100.0))

    def test_holds(self):
        for kw, now, word in (
                ({"built": "2026-12-16T09:00:00Z"}, NOW, "last rebuilt"),                 # a stale page
                ({"day1": ("0.02", "0.05")}, NOW, "Day 1 tornado probability"),          # an active day
                ({"live_rows": 2}, NOW, "2 tornado report(s)"),
                ({"issued": {"DY1": "2026-12-17T16:21:00+00:00", "DY2": "2026-12-16T17:30:00+00:00",
                             "DY3": "2026-12-17T08:28:00+00:00", "D48": "2026-12-17T09:12:00+00:00"}},
                 NOW, "the DY2 outlook is from 12/16 17:30Z"),                             # no morning one
                ({"issued": {"DY1": "2026-12-17T05:55:00+00:00", "DY2": "2026-12-17T06:00:00+00:00",
                             "DY3": "2026-12-17T08:28:00+00:00", "D48": "2026-12-17T09:12:00+00:00"}},
                 NOW, "the DY1 outlook is from"),                                          # 11 h old
                ({"live_status": 500}, NOW, "unreadable"),
                ({"page_total": 80}, NOW, "unreadable")):                                  # total != its days
            out, events, why, _f = self.build(now=now, **kw)
            self.assertEqual(out, {}, kw)
            self.assertIn(word, why, kw)
            self.assertIn(word, events["KXTORNADO-26DEC"]["hold"])

    def test_a_big_day_holds_until_it_has_filled_in(self):
        # 12/06's 39 reports: 10 days old on 12/16 (held), 11 on 12/17 (priced)
        iss = {"DY1": "2026-12-16T16:21:00+00:00", "DY2": "2026-12-16T06:00:00+00:00",
               "DY3": "2026-12-16T08:28:00+00:00", "D48": "2026-12-16T09:12:00+00:00"}
        fetch = canned(None, built="2026-12-16T14:08:00Z", issued=iss)
        texts_now = datetime(2026, 12, 16, 17, 0, tzinfo=UTC)
        # the canned products are 12/17's; re-date them a day back
        orig = fetch

        def shifted(url):
            st, h, body = orig(url)
            if b"productText" in body:
                txt = json.loads(body)["productText"]
                for a, b in (("171630Z - 181200Z", "161630Z - 171200Z"), ("181200Z - 191200Z", "171200Z - 181200Z"),
                             ("191200Z - 201200Z", "181200Z - 191200Z"), ("201200Z - 251200Z", "191200Z - 241200Z")):
                    txt = txt.replace(a, b)
                body = json.dumps({"productText": txt}).encode()
            return st, h, body
        out, events, why = tf.build(DEC_MARKETS, texts_now, shifted, dec_hist(), "")
        self.assertEqual(out, {})
        self.assertIn("12/06 had 39 tornado reports 10 days ago", why)
        out, _e, why, _f = self.build()
        self.assertEqual((len(out), why), (4, ""))

    def test_the_morning_hold_starts_before_the_outlooks(self):
        iss = {"DY1": "2026-12-17T00:55:00+00:00", "DY2": "2026-12-16T17:30:00+00:00",
               "DY3": "2026-12-16T08:28:00+00:00", "D48": "2026-12-16T09:12:00+00:00"}
        base = canned(None, built="2026-12-16T14:08:00Z", issued=iss, d6=())

        def night(url):
            st, h, body = base(url)
            if b"productText" in body:
                txt = json.loads(body)["productText"]
                for a, b in (("171630Z - 181200Z", "170100Z - 171200Z"), ("181200Z - 191200Z", "171200Z - 181200Z"),
                             ("191200Z - 201200Z", "181200Z - 191200Z"), ("201200Z - 251200Z", "191200Z - 241200Z")):
                    txt = txt.replace(a, b)
                body = json.dumps({"productText": txt}).encode()
            return st, h, body
        tf.BIG_HOLD_DAYS = 5
        out, _e, why = tf.build(DEC_MARKETS, datetime(2026, 12, 17, 5, 0, tzinfo=UTC), night, dec_hist(), "")
        self.assertEqual((len(out), why), (4, ""))                       # 05:00Z: last evening's products
        tf._pts_cache.clear()
        out, _e, why = tf.build(DEC_MARKETS, datetime(2026, 12, 17, 5, 15, tzinfo=UTC), night, dec_hist(), "")
        self.assertEqual(out, {})
        self.assertIn("morning outlooks are not all in (DY1, DY2, DY3, D48)", why)

    def test_the_cutoff_and_rules_it_does_not_understand(self):
        late = datetime(2026, 12, 31, 3, 0, tzinfo=UTC)                  # 25 h 59 min before the close
        out, _e, why = tf.build(DEC_MARKETS + [market(175, strike_type="less")], late,
                                canned(late), dec_hist(), "")
        self.assertEqual(out, {})
        self.assertEqual(why, "inside 26 h of the close x4; rules not understood x1")
        out, _e, why, fetch = self.build(markets=[market(100, strike_type="less")])
        self.assertEqual((out, why, fetch.calls), ({}, "rules not understood x1", []))   # nothing read

    def test_the_running_days_report_file(self):
        # not there yet in the day's first hours: no reports; missing later: unreadable
        early = datetime(2026, 12, 17, 14, 30, tzinfo=UTC)
        out, _e, why, _f = self.build(now=early, live_status=404)
        self.assertEqual((len(out), why), (4, ""))
        out, _e, why, _f = self.build(live_status=404)
        self.assertEqual(out, {})
        self.assertIn("no report file for 2026-12-17", why)

    def test_write_files(self):
        path = os.path.join(self.tmp, "tornado_fair.json")
        n_ev, n_mk, why = tf.write_files(path, lambda p, q: {"markets": DEC_MARKETS}, NOW,
                                         canned(NOW), dec_hist())
        self.assertEqual((n_ev, n_mk, why), (1, 4, ""))
        with open(path, encoding="utf-8") as f:
            js = json.load(f)
        self.assertEqual(sorted(js["markets"]), sorted(m["ticker"] for m in DEC_MARKETS))
        self.assertEqual((js["listed"], js["why_not"]), (4, ""))
        for e in js["markets"].values():                                 # the rain loader's fields
            self.assertTrue({"p", "event", "fetched_at"} <= set(e))
        # the page is recorded once per rebuild, beside the file
        rec = os.path.join(self.tmp, "tornado_record", "tornado_page_2026.jsonl")
        tf._pts_cache.clear()
        tf.write_files(path, lambda p, q: {"markets": DEC_MARKETS}, NOW, canned(NOW), dec_hist())
        with open(rec, encoding="utf-8") as f:
            rows = [json.loads(x) for x in f]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["total"], rows[0]["month"], rows[0]["daily"]["2026-12-06"]), (78, "2026-12", 39))
        # a hold: the file is written with no markets and says why
        tf._pts_cache.clear()
        n_ev, n_mk, why = tf.write_files(path, lambda p, q: {"markets": DEC_MARKETS}, NOW,
                                         canned(NOW, live_rows=1), dec_hist())
        self.assertEqual((n_ev, n_mk), (0, 0))
        with open(path, encoding="utf-8") as f:
            js = json.load(f)
        self.assertEqual(js["markets"], {})
        self.assertIn("1 tornado report(s)", js["why_not"])

        # a failed Kalshi read: no new file
        def boom(p, q):
            raise RuntimeError("kalshi down")
        os.remove(path)
        with self.assertRaises(RuntimeError):
            tf.write_files(path, boom, NOW, canned(NOW), dec_hist())
        self.assertFalse(os.path.exists(path))

    def test_products_are_read_once(self):
        fetch = canned(NOW)
        tf.build(DEC_MARKETS, NOW, fetch, dec_hist(), "")
        n1 = sum(1 for u in fetch.calls if "/products/DY" in u or "/products/D48" in u)
        tf.build(DEC_MARKETS, NOW, fetch, dec_hist(), "")
        n2 = sum(1 for u in fetch.calls if "/products/DY" in u or "/products/D48" in u)
        self.assertEqual((n1, n2), (4, 4))                               # the lists again, the texts not

    def test_a_strike_just_passed_is_not_priced(self):
        # the page reads 78: "above 75" is passed by 3 -- the page can lose reports
        mk = [market(k) for k in (50, 75, 100)]
        out, events, why, _f = self.build(markets=mk)
        self.assertEqual(sorted(out), ["KXTORNADO-26DEC-100", "KXTORNADO-26DEC-50"])
        self.assertEqual(out["KXTORNADO-26DEC-50"]["p"], 1.0)
        self.assertEqual(why, "KXTORNADO-26DEC: the count (78) is within 3 over a strike x1")
        # passed by more than the margin: priced, at 1
        daily = {"1202": 1, "1203": 2, "1204": 9, "1205": 23, "1206": 39, "1210": 2, "1214": 3}
        out, _e, why, _f = self.build(markets=mk, page_total=79, daily=daily)
        self.assertEqual((out["KXTORNADO-26DEC-75"]["p"], why), (1.0, ""))
        self.assertEqual([tf.passed_margin(n) for n in (0, 78, 100, 101, 250)], [3, 3, 3, 4, 8])

    def test_one_simulation_per_change_of_the_inputs(self):
        calls = []
        real = tf.simulate

        def counted(*a, **k):
            calls.append(1)
            return real(*a, **k)
        tf._sim_cache.clear()
        self.addCleanup(tf._sim_cache.clear)
        h = dec_hist()
        tf.simulate = counted
        self.addCleanup(lambda: setattr(tf, "simulate", real))
        rec = os.path.join(self.tmp, "rec")
        a = tf.build(DEC_MARKETS, NOW, canned(NOW), h, rec)[0]
        b = tf.build(DEC_MARKETS, NOW + timedelta(minutes=3), canned(NOW), h, rec)[0]
        self.assertEqual(len(calls), 1)                         # the same inputs: the same draw
        self.assertEqual({t: e["p"] for t, e in a.items()}, {t: e["p"] for t, e in b.items()})
        self.assertNotEqual(a[next(iter(a))]["fetched_at"], b[next(iter(b))]["fetched_at"])
        tf._pts_cache.clear()
        tf.build(DEC_MARKETS, NOW, canned(NOW, d6=()), h, rec)   # the outlook changed
        self.assertEqual(len(calls), 2)
        tf._pts_cache.clear()
        tf.build(DEC_MARKETS, NOW, canned(NOW, d6=()), dec_hist(), rec)   # another history
        self.assertEqual(len(calls), 3)
        tf.build(DEC_MARKETS[:2], NOW, canned(NOW, d6=()), h, rec)        # other strikes
        self.assertEqual(len(calls), 4)

    def test_a_month_not_begun_has_no_page(self):
        jan = [dict(market(k), ticker=f"KXTORNADO-27JAN-{k}", event_ticker="KXTORNADO-27JAN",
                    rules_primary=RULE.format(k=k).replace("December 2026", "January 2027"),
                    close_time="2027-02-01T04:59:00Z") for k in (25, 50)]
        out, events, why, fetch = self.build(markets=jan)
        self.assertEqual(why, "")
        self.assertEqual(sorted(out), ["KXTORNADO-27JAN-25", "KXTORNADO-27JAN-50"])
        self.assertFalse(any("/climo/summary/" in u for u in fetch.calls))
        self.assertEqual(events["KXTORNADO-27JAN"]["count_now"], 0)


class TestSiblings(unittest.TestCase):
    """Jack 2026-12-17: "make sibling precip, snow, and tornado series autoquote too"."""

    SRC = ('The number of tornadoes will be determined by the "Storm Reports Legend" shown in the '
           'bottom left corner of the "Preliminary Report Summary."')

    def sib(self, k=100, series="KXTORNADOM", **over):
        m = market(k, ticker=f"{series}-26DEC-{k}", event_ticker=f"{series}-26DEC",
                   rules_secondary=self.SRC)
        m.update(over)
        return m

    def test_a_series_with_tornado_in_its_name(self):
        for s_ in ("KXTORNADO", "KXTORNADOM", "KXUSTORNADO", "KXTORNADOES2"):
            self.assertTrue(tf.is_series(s_), s_)
        for s_ in ("TORNADO", "KXHURRICANE", "KXTORNADO-26DEC", ""):
            self.assertFalse(tf.is_series(s_), s_)
        old = tf.SERIES_RE
        tf.SERIES_RE = None                                            # the switch
        try:
            self.assertFalse(tf.is_series("KXTORNADOM"))
            self.assertTrue(tf.is_series("KXTORNADO"))
        finally:
            tf.SERIES_RE = old

    def test_the_same_contract_under_another_name_is_priced(self):
        got = tf.parse_market(self.sib(125))
        self.assertEqual((got["event"], got["year"], got["month"], got["k"]),
                         ("KXTORNADOM-26DEC", 2026, 12, 125.0))
        # KXTORNADO itself is read as before, with or without the source sentence
        self.assertIsNotNone(tf.parse_market(market(125)))

    def test_another_contract_is_not(self):
        texas = RULE.format(k=100).replace("tornadoes in December", "tornadoes in Texas in December")
        year = "If the preliminary number of tornadoes in 2027 is above 1000, then the market resolves to Yes."
        for bad in (self.sib(rules_secondary=""),                      # rules that do not name SPC's page
                    self.sib(rules_secondary="Determined by the NCEI Storm Events Database."),
                    self.sib(rules_primary=texas),                     # a state's count
                    self.sib(rules_primary=year),                      # a year's count
                    self.sib(ticker="KXTORNADOM-27-100"),              # no month in the ticker
                    self.sib(series="KXTWISTERS")):                    # not the family's name
            self.assertIsNone(tf.parse_market(bad))

    def test_the_writer_reads_the_feed_s_siblings_and_only_them(self):
        asked = []

        def get_json(path, params):
            asked.append(params["series_ticker"])
            return {"markets": [self.sib()] if params["series_ticker"] == "KXTORNADOM" else []}
        out = tf.list_markets(get_json, ("kxtornadom", "KXHURRICANE", "KXTORNADO", "KXTORNADOM"))
        self.assertEqual(asked, ["KXTORNADO", "KXTORNADOM"])
        self.assertEqual(len(out), 1)

    def test_a_series_that_only_shares_the_name_is_reported_foreign(self):
        cash = {"ticker": "KXTORNADOCASH-27-Y", "rules_primary": "If Tornado Cash is delisted ..."}
        texas = self.sib(series="KXTORNADOTX", rules_primary="If the preliminary number of "
                         "tornadoes in Texas in December 2026 is above 10, then ...")
        self.assertEqual(tf.foreign_series([market(), self.sib(), cash, texas]),
                         ["KXTORNADOCASH", "KXTORNADOTX"])
        # the same sentence without SPC's page stays the family's -- held, not let go
        self.assertEqual(tf.foreign_series([self.sib(rules_secondary="")]), [])


if __name__ == "__main__":
    unittest.main()
