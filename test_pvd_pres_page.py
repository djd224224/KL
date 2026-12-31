"""Every presidential market on one wave page (pvd_pres_page.py, Jack 2026-12-29)."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone

import imm_test_sandbox  # noqa: E402  (before anything that imports incentive_mm)
imm_test_sandbox.install()

import pvd_pres_page as p  # noqa: E402

NOW = datetime(2026, 12, 30, 2, 0, tzinfo=timezone.utc)
GO = datetime(2026, 11, 11, 12, 13, 9, tzinfo=timezone.utc)


class TestGroups(unittest.TestCase):
    def test_each_series_has_its_group(self):
        for want, series in {
            "Democratic primaries": ["KXDPRESPRIMARY"],
            "Republican primaries": ["KXRPRESPRIMARY"],
            "States: winning party": ["KXPRESSTATE"],
            "States: winning person": ["KXPRESSTATEPERSON"],
            "General election": ["KXPRESDISTRICT", "KXPOPVOTE", "KXNPVICSTATES", "KXTPPRESPCT", "KXTHIRDPARTYSTATEWIN",
                                 "POPVOTEMOV", "ECMOV", "KXECMOVD", "KXPOPVOTEMOVR", "KXPRESWINNERGEN", "KXPRESPARTY",
                                 "KXPRESPERSON", "KXDARKHORSEPRES"],
            "Nominations: delegates, debates, who runs": [
                "KXDPRESDELEGATE", "KXRPRESWINCOUNT", "KXDPRESPRIMWIN", "KXGOPDELMAJ", "KXDEMFIRSTWINNOM",
                "KXPRESNOMD", "KXVPRESNOMR", "KXPRESRUN", "KXPRESRUNBOTH2", "KXPRESDEBATECANDD", "KXDARKHORSENOMR",
                "KXFIRSTENDORSENOMD"],
        }.items():
            for s in series:
                self.assertEqual(p.group_of(s), want, s)

    def test_what_is_not_the_race_stays_off(self):
        for s in ("KXAPRPOTUS", "KXVHAPRPOTUS", "KXPRESSTOCKBANHOUSE", "KXPRESCRYPTOBANHOUSE", "KXSERBIAPRES",
                  "KXFRPRES1RDEPT1ST", "KXFRENCHPRES", "KXMOPRESPRIMARYLAW", "KXDEMSTATESWEEP", "KXTRUMPNOMNUM",
                  "KXBRSENATEPRES", "KXHOUSERACE", "KXJEFFRIESFIRST"):
            self.assertIsNone(p.group_of(s), s)

    def test_the_page_is_the_one_whose_wave_holds_the_primaries(self):
        with tempfile.TemporaryDirectory() as d:
            was, p.OFF_FILE = p.OFF_FILE, os.path.join(d, "off.txt")
            try:
                self.assertTrue(p.is_home({"KXDPRESPRIMARY", "KXPRESSTATE"}))
                self.assertFalse(p.is_home({"KXPRESSTATEPERSON"}))
                self.assertFalse(p.is_home(set()))
                open(p.OFF_FILE, "w").close()
                self.assertFalse(p.is_home({"KXDPRESPRIMARY"}))
            finally:
                p.OFF_FILE = was

    def test_the_table_sums_each_group_and_the_rest(self):
        row = {"active": True, "rest_ct": 10, "n_fills": 2, "pos_cost": 5.0, "day_trade": -3.0, "day_est": 1.0,
               "est": 4.0, "trade": -6.0, "rate": 0.5}
        rows = {"KXDPRESPRIMARY-A": dict(row, series="KXDPRESPRIMARY"),
                "KXDPRESPRIMARY-B": dict(row, series="KXDPRESPRIMARY", active=False),
                "ECMOV-A": dict(row, series="ECMOV", rest_ct=0),
                "KXJEFFRIESFIRST-A": dict(row, series="KXJEFFRIESFIRST")}
        got = p.group_table(rows)
        self.assertEqual([g["group"] for g in got], ["Democratic primaries", "General election", p.OTHER])
        d = got[0]
        self.assertEqual((d["markets"], d["listed"], d["quoted"], d["fills"]), (2, 1, 1, 4))
        self.assertEqual((d["est"], d["trade"], d["net"], d["day_net"], d["held"]), (8.0, -12.0, -4.0, -4.0, 10.0))
        self.assertEqual(got[1]["quoted"], 0)


class TestPrograms(unittest.TestCase):
    def setUp(self):
        self.was = dict(p._progs)
        p._progs.update(at=0.0, markets={}, unknown=[])

    def tearDown(self):
        p._progs.update(self.was)

    @staticmethod
    def prog(t, a, b, usd, kind="liquidity"):
        return {"market_ticker": t, "incentive_type": kind, "start_date": a, "end_date": b, "period_reward": usd * 10000}

    def test_the_pool_is_the_latest_periods_over_its_length(self):
        pages = [{"incentive_programs": [
            self.prog("ECMOV-X", "2026-12-24T00:00:00Z", "2026-12-30T00:00:00Z", 60),       # over
            self.prog("ECMOV-X", "2026-12-28T00:00:00Z", "2027-01-01T00:00:00Z", 80),
            self.prog("ECMOV-X", "2026-12-28T00:00:00Z", "2027-01-01T00:00:00Z", 20, "volume"),
            self.prog("KXAPRPOTUS-X", "2026-12-28T00:00:00Z", "2027-01-01T00:00:00Z", 80)], "next_cursor": "c"},
            {"incentive_programs": [self.prog("KXPRESNEWTHING-X", "2026-12-28T00:00:00Z", "2027-01-01T00:00:00Z", 5),
                                    self.prog("KXPRESSTOCKBANHOUSE-X", "2026-12-28T00:00:00Z", "2027-01-01T00:00:00Z", 5)]}]
        asked = []

        def read(path, params):
            asked.append(params.get("cursor"))
            return pages[len(asked) - 1]
        self.assertEqual(p.programs(read, NOW), {"ECMOV-X": ["2026-12-28T00:00:00Z", "2027-01-01T00:00:00Z", 20.0]})
        self.assertEqual(asked, [None, "c"])
        self.assertEqual(p.left_out(), ["KXPRESNEWTHING"])
        p.programs(read, NOW)                          # within PROGRAM_SECS: no new read
        self.assertEqual(len(asked), 2)

    def test_a_failed_read_keeps_the_last_one(self):
        p._progs.update(at=1.0, markets={"ECMOV-X": ["a", "b", 1.0]})

        def boom(path, params):
            raise RuntimeError("429")
        self.assertEqual(p.programs(boom, NOW), {"ECMOV-X": ["a", "b", 1.0]})


class TestTraded(unittest.TestCase):
    def test_filled_since_the_go_live_or_still_held(self):
        def fill(t, ts, n, side):
            return json.dumps({"ticker": t, "ts": ts, "count": n, "our_book_side": side})
        g = GO.timestamp()
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "fills_2026-11-10.jsonl"), "w", encoding="utf-8") as fh:
                fh.write("\n".join([fill("KXPRESRUN-HELD", g - 9, 5, "bid"), fill("KXPRESRUN-FLAT", g - 9, 5, "bid"),
                                    fill("KXPRESRUN-FLAT", g - 8, 5, "ask"), "torn {", fill("KXHOUSERACE-X", g + 5, 5, "bid")]))
            new = os.path.join(d, "fills_2026-11-12.jsonl")
            with open(new, "w", encoding="utf-8") as fh:
                fh.write(fill("ECMOV-X", g + 5, 5, "ask") + "\n" + fill("ECMOV-X", g + 6, 5, "bid") + "\n")
            self.assertEqual(p.traded(d, g), {"KXPRESRUN-HELD", "ECMOV-X"})
            with open(new, "a", encoding="utf-8") as fh:         # a log that grew is read again
                fh.write(fill("KXPRESRUN-FLAT", g + 7, 5, "bid") + "\n")
            self.assertEqual(p.traded(d, g), {"KXPRESRUN-HELD", "KXPRESRUN-FLAT", "ECMOV-X"})


class TestWhichMarketsJoin(unittest.TestCase):
    LIVE, OVER = "2027-01-01T05:00:00Z", "2026-12-27T05:00:00Z"

    def test_another_waves_market_joins_while_it_runs_or_has_a_number(self):
        listed = {"KXPRESSTATEPERSON-RUNS": {"stop": self.LIVE, "size": 200}, "KXPRESSTATEPERSON-EARNED": {"stop": self.OVER},
                  "KXPRESSTATEPERSON-FILLED": {"stop": self.OVER}, "KXPRESDISTRICT-EMPTY": {"stop": self.OVER},
                  "KXPRESDISTRICT-STOPPED": {"stop": self.LIVE, "stopped_at": "2026-12-01"}}
        got = p.others(listed, set(), {}, {"KXPRESSTATEPERSON-EARNED": [1.2, None, 0.0]}, {}, {"KXPRESSTATEPERSON-FILLED"}, NOW)
        self.assertEqual(set(got), {"KXPRESSTATEPERSON-RUNS", "KXPRESSTATEPERSON-EARNED", "KXPRESSTATEPERSON-FILLED"})
        self.assertIs(got["KXPRESSTATEPERSON-RUNS"], listed["KXPRESSTATEPERSON-RUNS"])

    def test_the_normal_path_gets_an_entry_from_its_program(self):
        hist = {}
        progs = {"ECMOV-28NOV07-X": ["2026-12-24T00:25:59Z", self.LIVE, 15.0], "KXDPRESPRIMARY-28AZ-X": ["a", self.LIVE, 9.0]}
        got = p.others({}, {"KXDPRESPRIMARY-28AZ-X"}, hist, {}, progs, {"KXPRESRUN-Y"}, NOW)
        self.assertEqual(set(got), {"ECMOV-28NOV07-X", "KXPRESRUN-Y"})
        e = got["ECMOV-28NOV07-X"]
        self.assertEqual((e["event"], e["stop"], e["pool_day"], e["kind"], e["src"]),
                         ("ECMOV-28NOV07", self.LIVE, 15.0, p.NORMAL_KIND, p.NORMAL_SRC))
        self.assertEqual((got["KXPRESRUN-Y"]["stop"], got["KXPRESRUN-Y"]["pool_day"]), (None, 0.0))
        # its program ends: the market stays on its last period, and that pool pays nothing more
        later = datetime(2027, 1, 2, tzinfo=timezone.utc)
        e = p.others({}, set(), hist, {}, {}, set(), later)["ECMOV-28NOV07-X"]
        self.assertEqual((e["stop"], e["pool_day"]), (self.LIVE, 0.0))

    def test_a_market_that_earned_on_the_page_stays(self):
        got = p.others({}, {"KXPRESSTATE-A"}, {"cum": {"ECMOV-X": 1.0, "KXPRESSTATE-A": 2.0, "KXJEFFRIESFIRST-1": 1.0}},
                       {}, {}, set(), NOW)
        self.assertEqual(set(got), {"ECMOV-X"})


class TestSeed(unittest.TestCase):
    def test_a_second_try_does_not_add_the_seed_twice(self):
        hist = {"cum": {"KXPRESSTATE-A": 5.0, "ECMOV-X": 9.0}}
        for _ in range(2):
            p.apply_seed(hist, {"ECMOV-X", "ECMOV-Y"}, {"ECMOV-X": [3.0, "2026-12-24T00:25:59Z", 1.0]})
        self.assertEqual(hist["cum"], {"KXPRESSTATE-A": 5.0, "ECMOV-X": 3.0, "ECMOV-Y": 0.0})
        self.assertEqual(hist["pcum"], {"ECMOV-X": ["2026-12-24T00:25:59Z", 1.0], "ECMOV-Y": [None, 0.0]})

    def test_the_charts_points_move_up_by_what_joined(self):
        pts = [[100, 10.0, -5.0, 5.0], [200, 11.0, -6.0, 5.0, 1.0, 0.0, 10.0, -6.0]]
        p.shift_series(pts, [{"kind": "live", "est": 2.0, "trade": -1.0}, {"kind": "normal", "est": 3.0, "trade": 0.5}])
        self.assertEqual(pts, [[100, 15.0, -5.5, 9.5], [200, 16.0, -6.5, 9.5, 1.0, 0.0, 12.0, -7.0]])

    def test_built_from_the_other_pages_and_the_bots_own_estimate(self):
        def put(path, obj):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(obj, fh)
        d27, d28 = (datetime(2026, 12, d, tzinfo=timezone.utc).timestamp() for d in (27, 28))
        with tempfile.TemporaryDirectory() as kl:
            logs = os.path.join(kl, "run-logs")
            home = os.path.join(logs, "pvd-watch-w1-home")
            put(os.path.join(home, "history.json"), {"cum": {"KXDPRESPRIMARY-A": 7.0}})
            put(os.path.join(logs, "pvd-watch-w2-person", "history.json"),
                {"cum": {"KXPRESSTATEPERSON-A": 2.0, "KXHOUSERACE-A": 9.0, "KXDPRESPRIMARY-A": 1.0},
                 "pcum": {"KXPRESSTATEPERSON-A": ["2026-12-23T00:00:00Z", 1.5]}})
            put(os.path.join(logs, "incentive-mm", "reward_est_cache.json"), {
                "cycle_log_2026-11-10.csv": {"markets": {"ECMOV-X": [50.0, 0, 1, 0, 0]}},              # before the go-live
                "cycle_log_2026-12-27.csv": {"markets": {"ECMOV-X": [4.0, d27, d28, 0, 0], "KXPRESSTATEPERSON-A": [9.0, d27, d28, 0, 0],
                                                         "KXDPRESPRIMARY-A": [9.0, d27, d28, 0, 0]}},
                "cycle_log_2026-12-28.csv": {"markets": {"ECMOV-X": [1.0, d28, d28 + 3600, 0, 0], "KXPRESRUN-A": [0.5, d28, d28, 0, 0]}}})
            got = p.build_seed(kl, home, GO, {"ECMOV-X": ["2026-12-27T18:00:00Z", "2027-01-01T05:00:00Z", 10.0]})
        # the period began three quarters of the way through 12/27: a quarter of that day's $4, all of 12/28's $1
        self.assertEqual(got["est"], {"KXPRESSTATEPERSON-A": [2.0, "2026-12-23T00:00:00Z", 1.5],
                                      "ECMOV-X": [5.0, "2026-12-27T18:00:00Z", 2.0], "KXPRESRUN-A": [0.5, None, 0.0]})
        self.assertEqual((got["waves"], got["normal"]), ({"pvd-watch-w2-person": 2.0}, 5.5))


if __name__ == "__main__":
    unittest.main()
