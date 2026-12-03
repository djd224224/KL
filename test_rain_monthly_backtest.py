"""rain_monthly_backtest: scores the live fair on archived data (offline here, a synthetic station)."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import rain_monthly as rm
import rain_monthly_backtest as bt

SPEC = {"icao": "KZZZ", "lat": 40.0, "lon": -75.0, "tz": "US/Eastern"}


def dump(path: str, obj) -> None:
    with open(path, "w") as f:
        json.dump(obj, f)


def hourly(first: datetime, hours: int, fn):
    t = [first + timedelta(hours=h) for h in range(hours)]
    return [x.strftime("%Y-%m-%dT%H:%M") for x in t], [fn(x) for x in t]


class TestPieces(unittest.TestCase):
    def test_asof_is_2359_local_the_day_before(self):
        self.assertEqual(bt.asof_utc("US/Eastern", date(2026, 7, 5)), datetime(2026, 7, 5, 3, 59, tzinfo=timezone.utc))
        self.assertEqual(bt.asof_utc("US/Pacific", date(2026, 12, 1)), datetime(2026, 12, 1, 7, 59, tzinfo=timezone.utc))

    def test_quantile_matches_numpy_linear(self):
        self.assertAlmostEqual(bt.quantile([0.0, 1.0, 2.0, 10.0], 0.5), 1.5)
        self.assertAlmostEqual(bt.quantile([0.0, 1.0, 2.0, 10.0], 0.9), 7.6)

    def test_previous_runs_a_day_older_and_gfs_to_its_hours(self):
        times, _ = hourly(datetime(2026, 1, 1), 31 * 24, lambda x: 0)
        h = {"time": times}
        for m in ("gfs_seamless", "ecmwf_ifs025"):
            for k in range(1, 8):
                h[f"precipitation_previous_day{k}_{m}"] = [0.01 * k] * len(times)
        t = date(2026, 1, 12)
        days = [date(2026, 1, d) for d in range(12, 32)]
        with mock.patch.object(rm, "MODEL_GUIDE_MODELS", ("gfs_seamless", "ecmwf_ifs025")), \
                mock.patch.object(rm, "MODEL_GUIDE_MAX_HOURS", {"gfs_seamless": 114.0}):
            md = bt.model_days_previous(h, "US/Eastern", t, days, datetime(2026, 1, 12, tzinfo=timezone.utc))
        # day t + L comes from previous_day(L + 1): 24 hours x 0.01 x (L + 1); leads 0-6 only
        e = md["ecmwf_ifs025"]
        self.assertEqual(sorted(e), [f"2026-01-{d}" for d in range(12, 19)])
        for d, v in e.items():
            self.assertAlmostEqual(v, 0.24 * ((date.fromisoformat(d) - t).days + 1))
        # GFS: a local day must end within 114 h of 00Z on the 12th (Jan 15 ends 05Z on the 16th, 101 h)
        self.assertEqual(sorted(md["gfs_seamless"]), ["2026-01-12", "2026-01-13", "2026-01-14", "2026-01-15"])


class TestEndToEnd(unittest.TestCase):
    """A dry-July, wet-December station: history must be July's; a wet run must lift the fair."""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        c = self.d.name
        rows, d = [], date(1980, 1, 1)
        while d <= date(2025, 12, 31):
            v = 1.00 if d.month == 12 else (0.002 * (d.year - 1978) if d.month == 7 else 0.05)
            rows.append([d.isoformat(), f"{v:.3f}"])
            d += timedelta(days=1)
        dump(os.path.join(c, "hist_ZZZ_1980-01-01_2025-12-31.json"), {"data": rows})
        obs = [[(date(2026, 6, 26) + timedelta(days=i)).isoformat(), "0.20"] for i in range(36)]
        dump(os.path.join(c, "obs_ZZZ_2026-06-26_2026-07-31.json"), {"data": obs})
        times, vals = hourly(datetime(2026, 7, 5), 16 * 24, lambda x: 0.01)
        for m in ("gfs_seamless", "ecmwf_ifs025"):
            dump(os.path.join(c, f"run_ZZZ_{m}_2026-07-05.json"), {"time": times, "p": vals})

    def tearDown(self):
        self.d.cleanup()

    def test_scores_the_live_fair(self):
        arc = bt.Archive(self.d.name, offline=True)
        with mock.patch.dict(bt.SEASONS, {"warm": {"source": "single", "months": [(2026, 7)]}}), \
                mock.patch.object(bt, "OFFSETS", (4,)), \
                mock.patch.object(rm, "MODEL_GUIDE_MODELS", ("gfs_seamless", "ecmwf_ifs025")):
            cases = bt.build_cases("ZZZ", SPEC, "warm", arc)
            self.assertEqual(len(cases), 1)
            c = cases[0]
            # history is July's alone (no December 1.00 day) and the live year window
            self.assertTrue(all(max(v) < 0.2 for v in c["hist"].values()))
            self.assertEqual(max(c["hist"]), 2025)
            self.assertEqual((c["mtd"], c["now"]), (0.8, "2026-07-05T03:59:00+00:00"))   # Jul 1-4 observed
            self.assertEqual(c["y"], [1.0] * len(c["strikes"]))                         # a 6.2" month
            sc = bt.score_case(c, SPEC, 400)
        self.assertGreater(sc["model_days"], 5)
        self.assertGreater(sum(sc["on"]), sum(sc["off"]) + 0.5)                         # the wet run lifts it
        row = bt.case_row(c, sc)
        self.assertEqual((row["offset"], len(row["off"]), len(row["on"])), (4, len(c["strikes"]), len(c["strikes"])))
        self.assertNotIn("hist", row)
        self.assertLess(bt.brier([row], "on"), bt.brier([row], "off"))
        with self.assertRaises(ValueError):          # a score key would overwrite a case field
            bt.case_row(c, {"offset": 1})
        # the swapped fetchers are put back
        self.assertIs(rm.fetch_history.__name__, "fetch_history")
        self.assertIs(rm.fetch_model_days.__name__, "fetch_model_days")

    def test_offline_with_no_archive_is_no_case(self):
        arc = bt.Archive(os.path.join(self.d.name, "empty"), offline=True)
        self.assertEqual(bt.build_cases("ZZZ", SPEC, "warm", arc), [])


if __name__ == "__main__":
    unittest.main()
