"""Tests for cpi_far_fair (the far CPI wave's fair writer, 2026-12-08)."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import cpi_far_fair as c

NOW = datetime(2026, 12, 8, 23, 0, tzinfo=timezone.utc)


def steady(end="2026-10", months=40, level=330.0, mom=0.25):
    """A headline index rising `mom`% a month, ending at `end`."""
    out, m = {}, c.month_add(end, -(months - 1))
    v = level
    for _ in range(months):
        out[m] = round(v, 3)
        v *= 1 + mom / 100.0
        m = c.month_add(m, 1)
    return out


def mk(ticker, event, strike, st="greater", close="2027-12-10T13:29:00Z", rules=""):
    d = {"ticker": ticker, "event_ticker": event, "strike_type": st,
         "floor_strike": strike, "close_time": close, "rules_primary": rules}
    if st == "between":
        d["cap_strike"] = strike
    return d


MARKETS = {
    "KXCPI": [mk("KXCPI-27NOV-T0.2", "KXCPI-27NOV", 0.2),
              mk("KXCPI-27NOV-T-0.1", "KXCPI-27NOV", -0.1),
              mk("KXCPI-26NOV-T0.2", "KXCPI-26NOV", 0.2, close="2026-12-10T13:29:00Z"),
              mk("KXCPI-27JAN-T0.2", "KXCPI-27JAN", 0.2, close="2027-02-10T13:29:00Z")],
    "KXECONSTATCPI": [mk(f"KXECONSTATCPI-27AUG11-E{k:.1f}", "KXECONSTATCPI-27AUG11", k,
                         st="between", close="2027-08-11T12:29:00Z",
                         rules=f"If the CPI month-over-month for Jul 2027 is exactly {k:.1f}%, ...")
                      for k in [x / 10 for x in range(-5, 10)]],
}


def get_all(path, params):
    return MARKETS.get(params["series_ticker"], [])


class TestModel(unittest.TestCase):
    def test_t_cdf(self):
        # scipy.stats.t.cdf(z, 4.7) at these points
        for z, want in ((-5, 0.00243318), (-1, 0.18298776), (0, 0.5),
                        (0.4, 0.64665826), (3, 0.98373036)):
            self.assertAlmostEqual(c.t_cdf(z, 4.7), want, places=7)
        self.assertAlmostEqual(c.t_cdf(1.96, 1e6), 0.9750021, places=5)   # ~normal

    def test_greater_and_exact(self):
        mu = 0.25
        self.assertAlmostEqual(c.p_market("greater", 0.2, mu),
                               1 - c.cdf(0.25, mu), places=12)
        bins = [c.p_market("exact", k / 10, mu) for k in range(-30, 40)]
        self.assertAlmostEqual(sum(bins), 1.0, places=3)
        # "above K" = the sum of the exact bins past K
        self.assertAlmostEqual(c.p_market("greater", 0.2, mu),
                               sum(c.p_market("exact", k / 10, mu) for k in range(3, 200)), places=4)
        # fat tails: the t's 1% tail is further out than a normal with its spread
        self.assertGreater(1 - c.cdf(mu + 0.75, mu), 0.009)

    def test_trend(self):
        last, mu = c.trend(steady(mom=0.25))
        self.assertEqual(last, "2026-10")
        self.assertAlmostEqual(mu, 0.25, places=3)
        sa = steady(mom=0.25)
        del sa["2023-10"]                       # the base month missing: borrow the one before
        self.assertAlmostEqual(c.trend(sa)[1], 0.25, places=3)
        self.assertEqual(c.trend({}), (None, None))

    def test_data_month(self):
        self.assertEqual(c.data_month("KXCPI", "KXCPI-27NOV"), "2027-11")
        self.assertEqual(c.data_month("KXECONSTATCPI", "KXECONSTATCPI-27AUG11",
                                      "If the CPI month-over-month for Jul 2027 is exactly 0.1%"),
                         "2027-07")
        self.assertEqual(c.data_month("KXECONSTATCPI", "KXECONSTATCPI-27JAN13"), "2026-12")
        # rules that disagree with the ticker price nothing
        self.assertIsNone(c.data_month("KXECONSTATCPI", "KXECONSTATCPI-27AUG11",
                                       "CPI month-over-month for Jun 2027"))
        self.assertIsNone(c.data_month("KXCPI", "KXCPI-27NOV11"))
        self.assertIsNone(c.data_month("KXECONSTATCPI", "KXECONSTATCPI-27AUG"))


class TestWrite(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.out = os.path.join(self.dir, "cpi_far_fair.json")
        self.wave = os.path.join(self.dir, "wave_fair.json")
        self.calls = 0

    def bls(self, now):
        self.calls += 1
        return steady(mom=0.25)

    def run_at(self, now, bls=None):
        return c.write_files(self.out, self.wave, get_all, now=now, bls_fn=bls or self.bls)

    def test_scope_files_and_cache(self):
        n_ev, n_mk, why = self.run_at(NOW)
        self.assertEqual(why, "")
        d = json.load(open(self.out))
        # 3M+: the November 2027 and the July 2027 events; not KXCPI-26NOV (2 days)
        # nor KXCPI-27JAN (64 days)
        self.assertEqual(sorted(d["events"]), ["KXCPI-27NOV", "KXECONSTATCPI-27AUG11"])
        self.assertEqual((n_ev, n_mk), (2, 17))
        self.assertEqual(d["events"]["KXECONSTATCPI-27AUG11"]["month"], "2027-07")
        m = d["markets"]["KXCPI-27NOV-T0.2"]
        self.assertEqual(m["event"], "KXCPI-27NOV")
        self.assertAlmostEqual(m["p"], c.p_market("greater", 0.2, d["mu36"]), places=3)
        self.assertGreater(d["markets"]["KXCPI-27NOV-T-0.1"]["p"], 0.85)
        w = json.load(open(self.wave))
        self.assertEqual(w["floor"], c.FLOOR_C)
        self.assertEqual((c.MARGIN_C, c.FLOOR_C), (0.0, 1))
        self.assertEqual(w["margin"], {"KXCPI": c.MARGIN_C, "KXECONSTATCPI": c.MARGIN_C})
        self.assertAlmostEqual(w["fair"]["KXCPI-27NOV-T0.2"], m["p"] * 100, places=1)
        self.assertGreater(w["valid_until"], w["at"])
        self.assertIn("2026-12-10T13:30:00+00:00", d["releases"])
        # the BLS read is cached: a run an hour later reads nothing
        self.run_at(NOW + timedelta(hours=1))
        self.assertEqual(self.calls, 1)
        self.run_at(NOW + timedelta(hours=c.BLS_REFRESH_HOURS + 0.1))
        self.assertEqual(self.calls, 2)

    def test_release_stand_aside(self):
        rel = datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)
        self.run_at(rel - timedelta(minutes=c.PAUSE_BEFORE_MIN + 1))
        self.assertTrue(json.load(open(self.out))["markets"])
        for at in (rel - timedelta(minutes=c.PAUSE_BEFORE_MIN - 1),
                   rel + timedelta(minutes=c.PAUSE_AFTER_MIN - 1)):
            n_ev, n_mk, why = self.run_at(at)
            self.assertEqual((n_ev, n_mk), (0, 0))
            self.assertIn("release stand-aside", why)
            self.assertEqual(json.load(open(self.wave))["fair"], {})
            self.assertEqual(json.load(open(self.out))["markets"], {})

    def test_a_release_needs_its_month_in_the_read(self):
        # after the 12/10 release (November 2026's print), with KXCPI-26NOV still
        # listed, a read that ends in October prices nothing and is retried
        after = datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc) + timedelta(
            minutes=c.PAUSE_AFTER_MIN + 5)
        self.run_at(after - timedelta(days=1, minutes=1))      # cached October read
        calls = self.calls
        n_ev, n_mk, why = self.run_at(after)
        self.assertEqual(n_mk, 0)
        self.assertIn("2026-11 print is out", why)
        self.assertEqual(self.calls, calls + 1)                 # retried
        n_ev, n_mk, why = self.run_at(after + timedelta(minutes=c.BLS_RETRY_MIN + 1),
                                      bls=lambda now: steady(end="2026-11"))
        self.assertEqual(why, "")
        self.assertGreater(n_mk, 0)

    def test_no_bls_no_fair(self):
        def boom(now):
            raise RuntimeError("down")
        n_ev, n_mk, why = self.run_at(NOW, bls=boom)
        self.assertEqual((n_mk, why), (0, "no BLS trend"))
        self.assertEqual(json.load(open(self.wave))["fair"], {})


if __name__ == "__main__":
    unittest.main()
