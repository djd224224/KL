"""Tests for yt_weekly_fair (the YouTube weekly artist-views pilot's fair)."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import yt_weekly_fair as yf

RATE = 100_000.0                     # views per hour per video (3 videos)
NOW = datetime(2026, 10, 8, 18, 0, tzinfo=timezone.utc)    # Thursday
EV = "KXYTVIEWSW-KAT26OCT11"
WEEK_END = date(2026, 10, 11)


def write_snaps(path, start, end, artist="KATSEYE", vids=("a", "b", "c"), mode="w"):
    """Hourly snapshots: every video gains RATE views an hour."""
    t = start
    with open(path, mode, encoding="utf-8") as f:
        while t <= end:
            ts = t.timestamp()
            for i, v in enumerate(vids):
                f.write(json.dumps({"ts": ts, "artist": artist, "id": v,
                                    "views": int(1e6 * (i + 1) + RATE * (ts - 1.7e9) / 3600)}) + "\n")
            t += timedelta(hours=1)


def write_chart(path, upto=date(2026, 10, 4), value=7_200_000):
    chart = {}
    d = date(2026, 8, 25)
    while d <= upto:
        chart[d.isoformat()] = value
        d += timedelta(days=1)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"chart": {"KATSEYE": chart}}, f)


def markets(strikes=(6.5, 7.0, 7.5, 8.0, 8.5), revealed=()):
    out = []
    for k in strikes:
        out.append({"ticker": f"{EV}-{k:.1f}M", "floor_strike": k * 1e6, "status": "active",
                    "close_time": "2026-10-13T14:00:00Z"})
    for k, v, ct in revealed:
        out.append({"ticker": f"{EV}-{k:.1f}M", "floor_strike": k * 1e6, "status": "finalized",
                    "result": "yes", "expiration_value": str(v), "close_time": ct})
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.snap = os.path.join(self.dir, "snaps.jsonl")
        self.chart = os.path.join(self.dir, "chart.json")
        self.out = os.path.join(self.dir, "fair.json")
        yf.reset_snapshots()
        yf._settled_tried.clear()
        write_snaps(self.snap, datetime(2026, 9, 20, tzinfo=timezone.utc),
                    NOW - timedelta(minutes=30))
        write_chart(self.chart)
        self.patches = [mock.patch.object(yf, "ARTISTS", {"KAT": "KATSEYE"}),
                        mock.patch.object(yf, "N_SIM", 2000)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        yf.reset_snapshots()

    def fair(self, ms=None, now=NOW):
        series, last = yf.load_snapshots(self.snap)
        chart = yf.load_chart(self.chart)
        return yf.event_fair(EV, ms if ms is not None else markets(), series.get("KATSEYE", {}),
                             last, chart.get("KATSEYE", {}), "KATSEYE", now.timestamp())


class TestTickersAndSnapshots(Base):
    def test_parse(self):
        self.assertEqual(yf.parse_event(EV), ("KAT", WEEK_END))
        self.assertEqual(yf.parse_event("KXYTVIEWSW-YE26OCT11"), ("YE", WEEK_END))
        self.assertIsNone(yf.parse_event("KXYTVIEWSW-KAT26XXX11"))
        self.assertIsNone(yf.parse_event("KXYTVIEWSHIGH-KAT26NOV"))
        self.assertEqual(yf.strike_key(f"{EV}-13.25M"), "13.25M")
        self.assertEqual(yf.strike_views("13.25M"), 13_250_000)
        self.assertIsNone(yf.strike_key(f"{EV}-B13"))

    def test_incremental_read_and_window(self):
        series, last = yf.load_snapshots(self.snap)
        self.assertEqual(set(series["KATSEYE"]), {"a", "b", "c"})
        self.assertAlmostEqual(last, (NOW - timedelta(hours=1)).timestamp())   # hourly from 00:00Z
        off = yf._snap["files"][self.snap]["offset"]
        # the next pass appends: only it is read, and an unknown artist is skipped
        write_snaps(self.snap, NOW + timedelta(minutes=30), NOW + timedelta(minutes=30), mode="a")
        write_snaps(self.snap, NOW + timedelta(minutes=30), NOW + timedelta(minutes=30),
                    artist="Taylor Swift", mode="a")
        series, last2 = yf.load_snapshots(self.snap)
        self.assertGreater(yf._snap["files"][self.snap]["offset"], off)
        self.assertNotIn("Taylor Swift", series)
        self.assertAlmostEqual(last2, (NOW + timedelta(minutes=30)).timestamp())
        # a full window of 3 videos at RATE/h
        T0, T1 = yf.window_bounds(date(2026, 10, 5))
        self.assertAlmostEqual(yf.api_window(series["KATSEYE"], T0, T1), 3 * RATE * 24, delta=1)
        # a window the snapshots do not cover
        self.assertIsNone(yf.api_window(series["KATSEYE"], T0 - 40 * 86400, T0 - 39 * 86400))


class TestTwoFeeds(Base):
    """The collector's file (to 10/18) and the pilot feed's (yt_pilot_feed.py)
    merged per video."""

    def setUp(self):
        super().setUp()
        self.feed = os.path.join(self.dir, "feed.jsonl")

    def test_default_files_include_the_feed(self):
        if not os.environ.get("IMM_YTW_SNAP_FILES"):
            self.assertEqual(yf.SNAP_FILES, [yf.SNAP_FILE, yf.FEED_SNAP_FILE])

    def test_merged_in_time_order_and_the_feed_outlives_the_collector(self):
        # the collector: hourly at :00 to 17:00Z; the feed: :30 from 12:30Z to 19:30Z
        write_snaps(self.feed, NOW - timedelta(hours=5, minutes=30), NOW + timedelta(hours=1, minutes=30))
        series, last = yf.load_snapshots([self.snap, self.feed])
        nfiles = len(yf._snap["files"])
        t = series["KATSEYE"]["a"][0]
        self.assertEqual(t, sorted(set(t)))
        self.assertEqual(nfiles, 2)
        self.assertAlmostEqual(last, (NOW + timedelta(hours=1, minutes=30)).timestamp())
        self.assertIn((NOW - timedelta(minutes=90)).timestamp(), t)     # feed 16:30
        self.assertIn((NOW - timedelta(hours=1)).timestamp(), t)        # collector 17:00
        # a window past the collector's last snapshot comes from the feed alone
        T0, T1 = (NOW - timedelta(hours=4)).timestamp(), (NOW + timedelta(hours=1)).timestamp()
        self.assertAlmostEqual(yf.api_window(series["KATSEYE"], T0, T1), 3 * RATE * 5, delta=1)
        # the collector's later pass (older than the feed's last) slots in; a
        # time already held is not doubled
        n = len(t)
        write_snaps(self.snap, NOW, NOW, mode="a")
        write_snaps(self.feed, NOW + timedelta(minutes=30), NOW + timedelta(minutes=30), mode="a")
        series, last2 = yf.load_snapshots([self.snap, self.feed])
        t = series["KATSEYE"]["a"][0]
        self.assertEqual(len(t), n + 1)
        self.assertEqual(t, sorted(t))
        self.assertEqual(series["KATSEYE"]["a"][1], sorted(series["KATSEYE"]["a"][1]))   # views too
        self.assertEqual(last2, last)
        by_file = yf.snapshot_files()
        self.assertEqual(by_file["snaps.jsonl"], NOW.isoformat(timespec="seconds"))
        self.assertEqual(by_file["feed.jsonl"],
                         (NOW + timedelta(hours=1, minutes=30)).isoformat(timespec="seconds"))

    def test_a_feed_file_not_there_yet_is_read_once_it_appears(self):
        series, last = yf.load_snapshots([self.snap, self.feed])
        self.assertAlmostEqual(last, (NOW - timedelta(hours=1)).timestamp())
        self.assertIsNone(yf.snapshot_files()["feed.jsonl"])
        write_snaps(self.feed, NOW + timedelta(minutes=10), NOW + timedelta(minutes=10))
        series, last = yf.load_snapshots([self.snap, self.feed])
        self.assertAlmostEqual(last, (NOW + timedelta(minutes=10)).timestamp())
        # the fair is fresh off the feed alone once the collector stops
        n, miss, status = yf.write_fair_file(
            self.out, now=NOW + timedelta(hours=2), snap_path=[self.snap, self.feed],
            chart_path=self.chart, reads=(lambda: [EV], lambda ev: markets()))
        self.assertEqual((n, status), (1, "ok"))
        with open(self.out, encoding="utf-8") as f:
            self.assertEqual(sorted(json.load(f)["api_last_by_file"]), ["feed.jsonl", "snaps.jsonl"])


class TestEventFair(Base):
    def test_days_strikes_and_monotone_fair(self):
        e, new = self.fair()
        self.assertEqual(new, {})
        self.assertAlmostEqual(e["ratio"], 1.0, places=3)     # chart 7.2M = API 7.2M
        kinds = {d: v[0] for d, v in e["days"].items()}
        self.assertEqual(kinds["2026-10-05"], "complete")
        self.assertEqual(kinds["2026-10-07"], "complete")     # window ended 15:00Z today
        self.assertEqual(kinds["2026-10-08"], "partial")
        self.assertEqual(kinds["2026-10-11"], "future")
        self.assertAlmostEqual(e["days"]["2026-10-06"][1], 7.2e6, delta=1e4)
        p = {k: s["p"] for k, s in e["strikes"].items()}
        self.assertGreater(p["6.5M"], 0.95)
        self.assertTrue(p["6.5M"] >= p["7.0M"] >= p["7.5M"] >= p["8.0M"] >= p["8.5M"])
        self.assertLess(p["8.5M"], p["7.5M"])
        # holds: strikes within 1.5 spacings (0.75M) of a recent unprinted estimate
        self.assertTrue(e["strikes"]["7.0M"]["hold"])
        self.assertTrue(e["strikes"]["7.5M"]["hold"])
        self.assertEqual(e["strikes"]["8.5M"]["hold"], "")
        self.assertEqual(e["k_min_open"], 6.5e6)

    def test_revealed_print_floors_the_max_and_is_matched(self):
        # a print of 7.6M closed the 6.0M strike YES at 10/07 06:00Z: 30h after
        # 10/05 ended, near 10/05's nowcast -> it is 10/05's print
        ms = markets(revealed=[(6.0, 7_600_000, "2026-10-07T06:00:00Z")])
        e, new = self.fair(ms)
        self.assertEqual(e["m_pub"], 7_600_000)
        self.assertEqual(e["strikes"]["7.5M"]["p"], 1.0)
        self.assertEqual(new, {date(2026, 10, 5): 7_600_000})
        self.assertEqual(e["days"]["2026-10-05"][0], "print")
        # a value far from every nowcast is a floor but no day's print
        ms = markets(revealed=[(6.0, 12_000_000, "2026-10-07T06:00:00Z")])
        e, new = self.fair(ms)
        self.assertEqual(new, {})
        self.assertEqual(e["strikes"]["8.5M"]["p"], 1.0)

    def test_old_unprinted_days_are_capped_at_the_lowest_open_strike(self):
        # only 10/05 is old enough (> 50h) to have printed: with every strike
        # far above it, a capped 10/05 adds nothing and the fair falls -- while
        # Kalshi closed crossed strikes early (EARLY_CLOSE_CAP)
        ms = markets(strikes=(7.4, 7.6))
        with mock.patch.object(yf, "EARLY_CLOSE_CAP", True):
            e, _ = self.fair(ms)
            with mock.patch.object(yf, "PUBLISHED_AFTER_H", 1e9):
                e2, _ = self.fair(ms)
        self.assertLessEqual(e["strikes"]["7.6M"]["p"], e2["strikes"]["7.6M"]["p"])

    def test_no_early_close_cap_by_default(self):
        # Jack 2026-10-30: from the 26OCT11 week every strike closes at the
        # event's close, so an old day with no revealed print is not capped
        # (the cap would hold it under the lowest strike)
        self.assertFalse(yf.EARLY_CLOSE_CAP)
        ms = markets(strikes=(7.4, 7.6))
        e, _ = self.fair(ms)
        with mock.patch.object(yf, "PUBLISHED_AFTER_H", 1e9):
            e2, _ = self.fair(ms)
        self.assertEqual(e["strikes"]["7.6M"]["p"], e2["strikes"]["7.6M"]["p"])

    def test_fails_closed(self):
        # no ratio: the chart history is older than RATIO_MAX_AGE_DAYS
        write_chart(self.chart, upto=date(2026, 9, 10))
        e, _ = self.fair()
        self.assertIsNone(e)
        # no open strike
        write_chart(self.chart)
        e, _ = self.fair(markets(strikes=()))
        self.assertIsNone(e)


class TestWriteFairFile(Base):
    def reads(self):
        return (lambda: [EV, "KXYTVIEWSW-ARI26OCT11", "KXYTVIEWSW-KAT26XXX11"],
                lambda ev: markets(revealed=[(6.0, 7_600_000, "2026-10-07T06:00:00Z")]))

    def test_writes_pilot_events_and_saves_matched_prints(self):
        n, miss, status = yf.write_fair_file(self.out, now=NOW, reads=self.reads(),
                                             snap_path=self.snap, chart_path=self.chart)
        self.assertEqual((n, miss, status), (1, 0, "ok"))
        with open(self.out, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(list(data["entries"]), [EV])          # ARI is not a pilot artist
        self.assertIn("fetched_at", data["entries"][EV])
        self.assertEqual(yf.load_chart(self.chart)["KATSEYE"]["2026-10-05"], 7_600_000)

    def test_a_settled_weeks_max_keeps_the_ratio(self):
        # Jack 2026-10-30: "Yes, fix it" -- Kalshi stopped revealing day prints
        # with the 26OCT11 week, the chart aged out and every event went
        # without a fair; the last settled week's max ("7.3M") becomes the
        # print of its biggest API day and the fair is back
        write_chart(self.chart, upto=date(2026, 9, 10))          # no ratio left
        calls = []
        settled = [{"ticker": f"KXYTVIEWSW-KAT26OCT04-{k:.1f}M", "floor_strike": k * 1e6,
                    "status": "finalized", "result": "yes" if k < 7.3 else "no",
                    "expiration_value": "7.3M"} for k in (6.5, 7.0, 7.5)]

        def event_markets(ev):
            calls.append(ev)
            return markets() if ev == EV else settled if ev == "KXYTVIEWSW-KAT26OCT04" else []
        reads = (lambda: [EV], event_markets)
        n, miss, status = yf.write_fair_file(self.out, now=NOW, reads=reads,
                                             snap_path=self.snap, chart_path=self.chart)
        self.assertEqual((n, miss, status), (1, 0, "ok"))
        chart = yf.load_chart(self.chart)["KATSEYE"]
        self.assertEqual(chart["2026-09-28"], 7_300_000)      # equal API days: the first
        with open(self.out, encoding="utf-8") as f:
            e = json.load(f)["entries"][EV]
        self.assertAlmostEqual(e["ratio"], 7.3 / 7.2, places=3)
        self.assertEqual(sorted(set(calls) - {EV}), ["KXYTVIEWSW-KAT26OCT04",
                                                      "KXYTVIEWSW-KAT26SEP20",
                                                      "KXYTVIEWSW-KAT26SEP27"])
        # ten minutes on: the week with a print is not asked again, and the two
        # that gave nothing wait out SETTLED_RETRY_SECS
        calls.clear()
        yf.write_fair_file(self.out, now=NOW + timedelta(minutes=10), reads=reads,
                           snap_path=self.snap, chart_path=self.chart)
        self.assertEqual(set(calls), {EV})

    def test_settled_week_max(self):
        def mk(results, value=None, ks=(19.0, 20.0, 21.0)):
            return [{"ticker": f"X-{k:.1f}M", "floor_strike": k * 1e6, "result": r,
                     "expiration_value": value if value is not None else r.capitalize()}
                    for k, r in zip(ks, results)]
        self.assertEqual(yf.settled_week_max(mk(("yes", "no", "no"), "19.7M")), (19_700_000, "value"))
        self.assertEqual(yf.settled_week_max(mk(("yes", "yes", "yes"), "7251561"))[0], 7_251_561)
        # 'Yes' / 'No' only: the bracket's midpoint, when it is narrow
        self.assertEqual(yf.settled_week_max(mk(("yes", "no", "no"))), (19_500_000, "bracket 19-20M"))
        self.assertIsNone(yf.settled_week_max(mk(("yes", "no"), ks=(10.0, 20.0))))   # too wide
        self.assertIsNone(yf.settled_week_max(mk(("yes", "yes", "yes"))))            # one-sided
        self.assertIsNone(yf.settled_week_max(mk(("yes", "", "no"))))                # unsettled
        self.assertIsNone(yf.settled_week_max([]))
        for v, x in (("19.7M", 19.7e6), ("7,251,561", 7251561), ("950K", 950e3), ("Yes", None),
                     ("", None), (None, None), ("12.5", 12.5)):
            self.assertEqual(yf.parse_views(v), x, v)

    def test_stale_snapshots_write_nothing(self):
        later = NOW + timedelta(seconds=yf.API_STALE_SECS + 3600)
        n, miss, status = yf.write_fair_file(self.out, now=later, reads=self.reads(),
                                             snap_path=self.snap, chart_path=self.chart)
        self.assertEqual((n, status), (0, "stale_api"))
        with open(self.out, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["entries"], {})


if __name__ == "__main__":
    unittest.main()
