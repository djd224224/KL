"""Tests for cpi_far_fair (the far CPI wave's fair writer, 2026-12-08)."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import tempfile
import unittest
import unittest.mock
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
        self.assertEqual((c.MARGIN_C, c.FLOOR_C), (0.0, 0))
        self.assertEqual(d["months"], ["2027-07", "2027-11"])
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

    def test_a_release_whose_event_has_closed_still_counts(self):
        # 2026-12-10 (Jack: "Yes, fix all three"): KXCPI-26NOV closed at 13:29Z and left
        # the open list; the 6 h after the November print stood aside from nothing (the
        # bot quoted far CPI 25 min after it) and the fair kept the October print. Here
        # Kalshi is read as it answers: "open" lists only what has not closed, and a
        # read by close time lists the closed ones too.
        rel = datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)
        reads = []

        def kalshi_at(now):
            def ga(path, params):
                reads.append(dict(params))
                rows = MARKETS.get(params["series_ticker"], [])
                if params.get("status") == "open":
                    return [m for m in rows if c._ts(m["close_time"]) > now.timestamp()]
                lo, hi = params.get("min_close_ts"), params.get("max_close_ts")
                return [m for m in rows if lo <= c._ts(m["close_time"]) <= hi]
            return ga

        def run(now, bls=None):
            return c.write_files(self.out, self.wave, kalshi_at(now), now=now, bls_fn=bls or self.bls)

        run(rel - timedelta(days=1, minutes=1))                    # the October read, cached
        calls = self.calls
        n_ev, n_mk, why = run(rel + timedelta(minutes=25))         # 25 min after: stands aside
        self.assertEqual(n_mk, 0)
        self.assertIn("release stand-aside", why)
        self.assertIn("2026-12-10 13:30Z release", why)
        d = json.load(open(self.out))
        self.assertIn("2026-12-10T13:30:00+00:00", d["releases"])
        self.assertEqual(d["release_months"]["2026-12-10T13:30:00+00:00"], "2026-11")
        self.assertTrue(any("min_close_ts" in p for p in reads))
        self.assertEqual(self.calls, calls + 1)                    # the read is retried
        after = rel + timedelta(minutes=c.PAUSE_AFTER_MIN + 5)
        n_ev, n_mk, why = run(after)                               # past the 6 h: the print is due
        self.assertEqual(n_mk, 0)
        self.assertIn("2026-11 print is out", why)
        n_ev, n_mk, why = run(after + timedelta(minutes=c.BLS_RETRY_MIN + 1),
                              bls=lambda now: steady(end="2026-11"))
        self.assertEqual(why, "")
        self.assertGreater(n_mk, 0)
        self.assertEqual(json.load(open(self.out))["last_print"], "2026-11")

    def test_the_release_on_file_counts_when_the_closed_read_fails(self):
        rel = datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)

        def ga_at(now, closed_ok):
            def ga(path, params):
                if "min_close_ts" in params and not closed_ok:
                    raise RuntimeError("Kalshi down")
                rows = MARKETS.get(params["series_ticker"], [])
                return [m for m in rows if c._ts(m["close_time"]) > now.timestamp()]
            return ga

        before = rel - timedelta(days=1)
        c.write_files(self.out, self.wave, ga_at(before, True), now=before, bls_fn=self.bls)
        self.assertEqual(json.load(open(self.out))["release_months"]["2026-12-10T13:30:00+00:00"],
                         "2026-11")                                # seen while open, kept
        at = rel + timedelta(hours=1)
        n_ev, n_mk, why = c.write_files(self.out, self.wave, ga_at(at, False), now=at, bls_fn=self.bls)
        self.assertEqual(n_mk, 0)
        self.assertIn("release stand-aside", why)
        # kept RELEASE_KEEP_DAYS, then dropped
        late = rel + timedelta(days=c.RELEASE_KEEP_DAYS + 1)
        c.write_files(self.out, self.wave, ga_at(late, False), now=late, bls_fn=self.bls)
        self.assertNotIn("2026-12-10T13:30:00+00:00", json.load(open(self.out))["release_months"])

    def test_no_bls_no_fair(self):
        def boom(now):
            raise RuntimeError("down")
        n_ev, n_mk, why = self.run_at(NOW, bls=boom)
        self.assertEqual((n_mk, why), (0, "no BLS trend"))
        self.assertEqual(json.load(open(self.wave))["fair"], {})


def bins(event, close, month_words, ks=range(-5, 10)):
    return [mk(f"{event}-E{k / 10:.1f}", event, k / 10, st="between", close=close,
               rules=f"If the CPI month-over-month for {month_words} is exactly {k / 10:.1f}%, ...")
            for k in ks]


def ladder(event, close, ks=range(-5, 10)):
    return [mk(f"{event}-T{k / 10:.1f}", event, k / 10, close=close) for k in ks]


# July and August 2027 in both series (KXCPI-27JUL = KXECONSTATCPI-27AUG11, released
# together), and a February 2027 pair split across the 90-day line on purpose
SURFACE = {
    "KXCPI": (ladder("KXCPI-27JUL", "2027-08-11T12:29:00Z")
              + ladder("KXCPI-27AUG", "2027-09-14T12:29:00Z")
              + ladder("KXCPI-27FEB", "2027-02-26T13:29:00Z")),          # 80 days
    "KXECONSTATCPI": (bins("KXECONSTATCPI-27AUG11", "2027-08-11T12:29:00Z", "Jul 2027")
                      + bins("KXECONSTATCPI-27SEP14", "2027-09-14T12:29:00Z", "Aug 2027")
                      + bins("KXECONSTATCPI-27MAR10", "2027-03-20T13:29:00Z", "Feb 2027")),  # 101
}


class TestOneSurface(unittest.TestCase):
    """Jack 2026-12-08: "they should all also have awareness of each other such
    that neighboring months shouldnt be out of sync. or two markets on the same
    month should be internally consistent\""""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.out = os.path.join(self.dir, "cpi_far_fair.json")
        self.wave = os.path.join(self.dir, "wave_fair.json")

    def run_it(self):
        r = c.write_files(self.out, self.wave,
                          lambda path, params: SURFACE.get(params["series_ticker"], []),
                          now=NOW, bls_fn=lambda now: steady(mom=0.25))
        with open(self.out) as f:
            return r, json.load(f)

    @staticmethod
    def surf(d):
        out = {}
        for t, x in d["markets"].items():
            i = d["events"][x["event"]]
            out.setdefault((i["month"], i["kind"]), {})[round(x["strike"], 1)] = x["p"]
        return out

    def test_a_month_is_one_distribution_for_both_series(self):
        (n_ev, n_mk, why), d = self.run_it()
        self.assertEqual(why, "")
        self.assertEqual(d["months"], ["2027-07", "2027-08"])
        S = self.surf(d)
        for m in ("2027-07", "2027-08"):
            L, B = S[(m, "greater")], S[(m, "exact")]
            n = 0
            for k, p in B.items():
                if round(k - 0.1, 1) in L and k in L:
                    self.assertAlmostEqual(p, L[round(k - 0.1, 1)] - L[k], delta=0.0002)
                    n += 1
            self.assertEqual(n, 14)
            self.assertLessEqual(sum(B.values()), 1.0)
            ks = sorted(L)
            self.assertTrue(all(L[a] >= L[b] for a, b in zip(ks, ks[1:])))
        # neighbors: the same strike, the same fair (the trend carries no month signal)
        for kind in ("greater", "exact"):
            self.assertEqual(S[("2027-07", kind)], S[("2027-08", kind)])
        # the wave file: no floor lifting a bid over its fair
        with open(self.wave) as f:
            w = json.load(f)
        self.assertEqual(w["floor"], 0)
        self.assertLess(w["fair"]["KXECONSTATCPI-27AUG11-E-0.5"], 1.0)

    def test_a_month_is_in_or_out_as_one(self):
        # KXCPI-27FEB is 80 days out, its twin KXECONSTATCPI-27MAR10 101: the
        # month's release is the earlier close, so both are out
        (n_ev, n_mk, why), d = self.run_it()
        self.assertNotIn("2027-02", d["months"])
        self.assertFalse([t for t in d["markets"] if "27FEB" in t or "27MAR10" in t])
        self.assertEqual(n_ev, 4)

    def test_an_inconsistent_surface_prices_nothing(self):
        # a model that moved August 0.1 point off July: neighbors 4c+ apart
        real = c.month_mu
        with unittest.mock.patch.object(c, "month_mu",
                                        lambda m, mu: real(m, mu) + (0.1 if m == "2027-08" else 0)):
            (n_ev, n_mk, why), d = self.run_it()
        self.assertEqual((n_ev, n_mk), (0, 0))
        self.assertTrue(why.startswith("surface check:"), why)
        self.assertIn("2027-07", why)
        with open(self.wave) as f:
            self.assertEqual(json.load(f)["fair"], {})
        # inside NEIGHBOR_MAX_C it prices
        with unittest.mock.patch.object(c, "month_mu",
                                        lambda m, mu: real(m, mu) + (0.005 if m == "2027-08" else 0)):
            (n_ev, n_mk, why), d = self.run_it()
        self.assertEqual(why, "")
        self.assertEqual(n_mk, 60)

    def test_the_checks(self):
        info = {"L": {"month": "2027-07", "kind": "greater"},
                "B": {"month": "2027-07", "kind": "exact"}}

        def m(ev, k, p):
            return (f"{ev}{k}", {"event": ev, "strike": k, "p": p})
        ok = dict([m("L", 0.1, 0.70), m("L", 0.2, 0.54), m("B", 0.2, 0.16)])
        self.assertEqual(c.surface_check(ok, info), [])
        bad = dict(ok, **dict([m("B", 0.2, 0.20)]))              # a bin off its ladder difference
        self.assertIn("exactly 0.2", c.surface_check(bad, info)[0])
        bad = dict(ok, **dict([m("L", 0.2, 0.71)]))              # the ladder rising
        self.assertTrue(any("above 0.2" in x for x in c.surface_check(bad, info)))
        bad = dict([m("B", 0.1, 0.6), m("B", 0.2, 0.5)])         # bins over 1
        self.assertIn("sum", c.surface_check(bad, info)[0])
        self.assertTrue(c.surface_check(dict([m("L", 0.1, 1.2)]), info))


class TestPaged(unittest.TestCase):
    """the bot's fair thread reads Kalshi through its own signed reader
    (incentive_mm fair_reader): every page by cursor, else kalshi_reads"""

    def test_pages_by_cursor(self):
        calls = []

        def get_json(path, params):
            calls.append(dict(params))
            if params.get("cursor") == "c2":
                return {"markets": [{"ticker": "B"}], "cursor": ""}
            return {"markets": [{"ticker": "A"}], "cursor": "c2"}
        got = c.paged(get_json)("/markets", {"series_ticker": "KXCPI", "status": "open"})
        self.assertEqual([m["ticker"] for m in got], ["A", "B"])
        self.assertEqual([x.get("cursor") for x in calls], [None, "c2"])
        self.assertTrue(all(x["limit"] == 1000 and x["series_ticker"] == "KXCPI" for x in calls))

    def test_a_failed_read_falls_back_to_kalshi_reads(self):
        def get_json(path, params):
            raise RuntimeError("401")
        with unittest.mock.patch.object(c, "_get_all_default",
                                        lambda path, params: [{"ticker": "Z"}]) as _:
            got = c.paged(get_json)("/markets", {"series_ticker": "KXCPI"})
        self.assertEqual(got, [{"ticker": "Z"}])

    def test_a_reader_that_never_ends_falls_back(self):
        with unittest.mock.patch.object(c, "_get_all_default", lambda path, params: []):
            got = c.paged(lambda path, params: {"markets": [{"ticker": "A"}], "cursor": "x"},
                          max_pages=3)("/markets", {})
        self.assertEqual(got, [])



# THE YEAR OVER YEAR (Jack 2026-12-11, of the 11 KXCPIYOY events the wave check held:
# "yes quote nov'27"): KXCPIYOY-27NOV only, off the unadjusted index.
NOW_Y = datetime(2026, 12, 11, 23, 0, tzinfo=timezone.utc)      # latest print November 2026


def yoy_ladder(event, close="2027-12-10T13:29:00Z", ks=range(18, 33)):
    return [mk(f"{event}-T{k / 10:.1f}", event, k / 10, close=close,
               rules=f"If the CPI increases by more than {k / 10:.1f}% in the twelve months ending ...")
            for k in ks]


YOY = {
    "KXCPI": ladder("KXCPI-27NOV", "2027-12-10T13:29:00Z"),
    "KXCPIYOY": (yoy_ladder("KXCPIYOY-27NOV") + yoy_ladder("KXCPIYOY-27OCT", "2027-11-10T13:29:00Z")
                 + yoy_ladder("KXCPIYOY-27JAN", "2027-02-10T13:29:00Z")),
}


def seasonal_nsa(end="2026-11", months=60, level=330.0, mom=0.25):
    """An unadjusted index: the adjusted trend times a calendar-month pattern."""
    sa = steady(end=end, months=months, level=level, mom=mom)
    pat = {1: 0.996, 2: 0.998, 3: 1.001, 4: 1.002, 5: 1.003, 6: 1.003, 7: 1.002, 8: 1.001,
           9: 1.000, 10: 0.999, 11: 0.998, 12: 0.997}
    return sa, {m: round(v * pat[int(m[5:])], 3) for m, v in sa.items()}


# KXCPI-26DEC, the December 2026 change, on 2026-12-27: {K: ("above K%" bid, ask)}
DEC_BOOK = {-0.3: (0.98, 0.99), -0.2: (0.87, 0.88), -0.1: (0.42, 0.43), 0.0: (0.07, 0.08),
            0.1: (0.02, 0.03), 0.2: (0.01, 0.02), 0.3: (0.00, 0.01)}


def quoted(event, book, close="2027-01-13T13:29:00Z"):
    return [dict(mk(f"{event}-T{k:.1f}", event, k, close=close),
                 yes_bid_dollars=f"{b:.4f}", yes_ask_dollars=f"{a:.4f}") for k, (b, a) in book.items()]


class TestYearOverYear(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.out = os.path.join(self.dir, "cpi_far_fair.json")
        self.sa, self.nsa = seasonal_nsa()
        self.calls = 0

    def both(self, now):
        self.calls += 1
        return self.sa, self.nsa

    def run_at(self, now=NOW_Y, markets=YOY, bls=None):
        r = c.write_files(self.out, None, lambda path, params: markets.get(params["series_ticker"], []),
                          now=now, bls_fn=bls or self.both)
        with open(self.out) as f:
            return r, json.load(f)

    @unittest.mock.patch.object(c, "YOY_BLEND", False)     # the trend alone, until 2026-12-27
    def test_the_centre_and_the_fairs(self):
        last, mu = c.trend(self.sa)
        self.assertEqual(last, "2026-11")
        centre, n, why = c.yoy_centre("2027-11", self.sa, self.nsa, mu, last)
        self.assertEqual((n, why), (12, ""))
        self.assertAlmostEqual(centre, ((1 + mu / 100) ** 12 - 1) * 100, places=9)   # a whole year
        self.assertAlmostEqual(centre, 3.0416, places=3)
        loc, scale = c.YOY_ERR[12]
        self.assertEqual((loc, scale, c.YOY_DF), (0.023, 1.429, 4.0))
        p = c.p_yoy(2.2, centre, 12)
        self.assertAlmostEqual(p, 1 - c.t_cdf((2.25 - centre - loc) / scale, 4.0), places=12)
        self.assertAlmostEqual(p, 0.70, delta=0.01)           # not the naive model's 0.85
        # fewer months unprinted: the printed part and last year's pattern over L -> T
        sa2, nsa2 = seasonal_nsa(end="2027-01", months=62)
        last2, mu2 = c.trend(sa2)
        c10, n10, why10 = c.yoy_centre("2027-11", sa2, nsa2, mu2, last2)
        self.assertEqual((n10, why10), (10, ""))
        want = ((nsa2["2027-01"] / nsa2["2026-11"]) * (1 + mu2 / 100) ** 10
                * (nsa2["2026-11"] / nsa2["2026-01"]) / (sa2["2026-11"] / sa2["2026-01"]) - 1) * 100
        self.assertAlmostEqual(c10, want, places=9)
        self.assertAlmostEqual(c10, 3.0416, delta=0.01)       # the pattern cancels on a steady index
        self.assertLess(c.YOY_ERR[10][1], c.YOY_ERR[12][1])
        # outside 1-12 months, or an index missing: no centre
        self.assertIsNone(c.yoy_centre("2027-12", self.sa, self.nsa, mu, last)[0])
        self.assertIsNone(c.yoy_centre("2026-11", self.sa, self.nsa, mu, last)[0])
        self.assertEqual(c.yoy_centre("2027-11", self.sa, {}, mu, last)[2], "no index for 2026-11")

    def test_the_whole_family_3m_out(self):
        # Jack 2026-12-11: "yes quote the whole upcoming family that is 3M+ out, as part of the
        # CPI far-out family": every KXCPIYOY event the far rule passes
        self.assertEqual(c.YOY_EVENTS, ("ALL",))
        far = dict(YOY, KXCPIYOY=YOY["KXCPIYOY"] + yoy_ladder("KXCPIYOY-27DEC", "2028-01-12T13:29:00Z"))
        (n_ev, n_mk, why), d = self.run_at(markets=far)
        self.assertEqual(why, "")
        # 27NOV (12 months unprinted) and 27OCT (11) price; 27JAN is inside 90 days of its
        # close; 27DEC is 13 months unprinted (past the error fit): no fair, so not admitted
        self.assertEqual(sorted(d["events"]), ["KXCPI-27NOV", "KXCPIYOY-27NOV", "KXCPIYOY-27OCT"])
        self.assertEqual((d["events"]["KXCPIYOY-27OCT"]["n"], d["events"]["KXCPIYOY-27NOV"]["n"]), (11, 12))
        self.assertEqual(d["model"]["yoy_events"], ["ALL"])
        self.assertEqual(c.surface_check(d["markets"], d["events"]), [])
        self.assertFalse(any(t.startswith(("KXCPIYOY-27JAN", "KXCPIYOY-27DEC")) for t in d["markets"]))
        # one more month unprinted, a wider error
        self.assertLess(d["events"]["KXCPIYOY-27OCT"]["scale"], d["events"]["KXCPIYOY-27NOV"]["scale"])
        self.assertTrue(c.yoy_event_on("KXCPIYOY-29MAR"))

    def test_only_nov_27_and_its_own_ladder(self):
        with unittest.mock.patch.object(c, "YOY_EVENTS", ("KXCPIYOY-27NOV",)):
            (n_ev, n_mk, why), d = self.run_at()
            self.assertFalse(c.yoy_event_on("KXCPIYOY-27OCT"))
        self.assertEqual(why, "")
        # named events only: KXCPIYOY-27OCT is not named; 27JAN is inside 90 days
        self.assertEqual(sorted(d["events"]), ["KXCPI-27NOV", "KXCPIYOY-27NOV"])
        self.assertEqual(n_mk, 15 + 15)
        e = d["events"]["KXCPIYOY-27NOV"]
        self.assertEqual((e["kind"], e["month"], e["n"], e["scale"]), ("yoy", "2027-11", 12, 1.085))
        ks = sorted((m["strike"], m["p"]) for m in d["markets"].values() if m["event"] == "KXCPIYOY-27NOV")
        self.assertTrue(all(a[1] >= b[1] for a, b in zip(ks, ks[1:])))
        self.assertAlmostEqual(dict(ks)[2.2], c.p_yoy(2.2, e["centre"], 12), places=4)
        self.assertEqual(d["bls_nsa"], self.nsa)
        # the month's two ladders never mix (one "above" ladder at 1.8% would read rising)
        self.assertEqual(c.surface_check(d["markets"], d["events"]), [])
        # the named list widened: 27OCT prices with its 11 months
        with unittest.mock.patch.object(c, "YOY_EVENTS", ("KXCPIYOY-27NOV", "KXCPIYOY-27OCT")):
            (n_ev, n_mk, why), d = self.run_at()
        self.assertEqual(d["events"]["KXCPIYOY-27OCT"]["n"], 11)
        # an empty list prices no year over year
        with unittest.mock.patch.object(c, "YOY_EVENTS", ()):
            (n_ev, n_mk, why), d = self.run_at()
        self.assertEqual(sorted(d["events"]), ["KXCPI-27NOV"])

    def test_a_rising_yoy_ladder_prices_nothing(self):
        (n_ev, n_mk, why), d = self.run_at()
        mk_ = dict(d["markets"])
        mk_["KXCPIYOY-27NOV-T3.2"] = dict(mk_["KXCPIYOY-27NOV-T3.2"], p=0.99)
        bad = c.surface_check(mk_, d["events"])
        self.assertEqual(len(bad), 1)
        self.assertIn("2027-11 yoy above 3.2", bad[0])

    def test_without_the_unadjusted_index_the_rest_still_prices(self):
        # an old file's read (adjusted only) and a reader that returns only that
        (n_ev, n_mk, why), d = self.run_at(bls=lambda now: self.sa)
        self.assertEqual(sorted(d["events"]), ["KXCPI-27NOV"])       # no YoY event at all
        self.assertEqual(why, "")
        # the next run wants the unadjusted read (BLS_RETRY_MIN later) and gets it
        (n_ev, n_mk, why), d = self.run_at(now=NOW_Y + timedelta(minutes=c.BLS_RETRY_MIN + 1))
        self.assertEqual(self.calls, 1)
        self.assertIn("KXCPIYOY-27NOV", d["events"])
        # cached: an hour later, no read
        self.run_at(now=NOW_Y + timedelta(minutes=c.BLS_RETRY_MIN + 61))
        self.assertEqual(self.calls, 1)

    def test_a_failed_yoy_read_leaves_the_month_over_month(self):
        def ga(path, params):
            if params["series_ticker"] == "KXCPIYOY":
                raise RuntimeError("503")
            return YOY.get(params["series_ticker"], [])
        r = c.write_files(self.out, None, ga, now=NOW_Y, bls_fn=self.both)
        with open(self.out) as f:
            d = json.load(f)
        self.assertEqual(sorted(d["events"]), ["KXCPI-27NOV"])
        self.assertEqual(r[2], "")

    # KALSHI'S NEXT MONTH, THEN HALF THE TREND (Jack 2026-12-27: "Yes", to "Should I build the
    # CPI fix for the yearly markets?")

    def next_month(self, book=DEC_BOOK, **kw):
        """One run with KXCPI-26DEC (the first unprinted month) quoted at `book`."""
        kw.setdefault("markets", dict(YOY, KXCPI=YOY["KXCPI"] + quoted("KXCPI-26DEC", book)))
        (_, _, why), d = self.run_at(**kw)
        self.assertEqual(why, "")
        return d

    def test_the_books_median(self):
        # KXCPI-26DEC on 2026-12-27: "above -0.2" at 87.5c, "above -0.1" at 42.5c
        self.assertAlmostEqual(c.book_median(DEC_BOOK), -0.15 + 0.375 / 0.45 * 0.1, places=12)
        for what, book in (
                ("no quotes", {}),
                ("the strikes at the median wide", {
                    **DEC_BOOK, -0.1: (0.30, 0.43), -0.2: (0.70, 0.88)}),
                ("nothing offered", {k: (0.0, 0.0) for k in DEC_BOOK}),
                ("empty both ways", {k: (0.0, 1.0) for k in DEC_BOOK}),
                ("all over 50%", {-0.3: (0.98, 0.99), -0.2: (0.87, 0.88)}),
                ("strikes too far apart", {-0.3: (0.98, 0.99), 0.0: (0.07, 0.08)})):
            self.assertIsNone(c.book_median(book), what)
        # one strike not read: its neighbours are 0.2 apart and still straddle the median
        self.assertAlmostEqual(c.book_median({**DEC_BOOK, -0.1: (0.0, 0.99)}),
                               -0.15 + 0.375 / 0.80 * 0.2, places=12)

    def test_the_next_month_from_the_book_then_half_the_trend(self):
        d = self.next_month()
        _, mu = c.trend(self.sa)
        g = 0.5 * mu + 0.5 * ((1.023 ** (1 / 12) - 1) * 100)
        g1 = c.book_median(DEC_BOOK)
        e = d["events"]["KXCPIYOY-27NOV"]
        self.assertEqual((e["n"], e["first_month"], e["first_from"]), (12, "2026-12", "KXCPI book"))
        self.assertEqual((e["g"], e["first"], e["mu"]), (round(g, 4), round(g1, 4), round(mu, 4)))
        self.assertEqual((e["loc"], e["scale"]), (0.0, 1.085))     # no correction (12/27)
        want = ((1 + g1 / 100) * (1 + g / 100) ** 11 - 1) * 100
        self.assertAlmostEqual(e["centre"], want, places=4)
        p = d["markets"]["KXCPIYOY-27NOV-T2.2"]["p"]
        self.assertAlmostEqual(p, 1 - c.t_cdf((2.25 - want) / 1.085, 4.0), places=4)
        self.assertEqual(c.surface_check(d["markets"], d["events"]), [])
        self.assertNotIn("quotes", json.dumps(d))             # read, never kept
        self.assertIn("2026-12 -0.07% (Kalshi's KXCPI book), then 0.22% a month", c.yoy_note(self.out))

    def test_a_missing_or_wide_book_falls_back_to_half_the_trend(self):
        _, mu = c.trend(self.sa)
        want = ((1 + c.yoy_rate(mu) / 100) ** 12 - 1) * 100
        unquoted = [mk("KXCPI-26DEC-T0.1", "KXCPI-26DEC", 0.1, close="2027-01-13T13:29:00Z")]
        wide = quoted("KXCPI-26DEC", {k: (max(0, b - .1), min(1, a + .1)) for k, (b, a) in DEC_BOOK.items()})
        for what, rows in (("no event", []), ("no quotes", unquoted), ("too wide", wide)):
            d = self.next_month(markets=dict(YOY, KXCPI=YOY["KXCPI"] + rows))
            e = d["events"]["KXCPIYOY-27NOV"]
            self.assertEqual((e["first_from"], e["first"], e["scale"]), ("g", e["g"], 1.085), what)
            self.assertAlmostEqual(e["centre"], want, places=4, msg=what)
            self.assertIn("no readable KXCPI book", c.yoy_note(self.out))

    def test_the_month_read_moves_on_with_each_print(self):
        # the December print is out and in the read; KXCPI-26DEC, still listed here, is not read
        self.sa, self.nsa = seasonal_nsa(end="2026-12", months=61)
        jan = {round(k + 0.3, 1): q for k, q in DEC_BOOK.items()}
        rows = quoted("KXCPI-26DEC", DEC_BOOK) + quoted("KXCPI-27JAN", jan, "2027-02-10T13:29:00Z")
        d = self.next_month(markets=dict(YOY, KXCPI=YOY["KXCPI"] + rows),
                            now=datetime(2027, 1, 14, 23, 0, tzinfo=timezone.utc))
        e = d["events"]["KXCPIYOY-27NOV"]
        self.assertEqual((e["n"], e["first_month"], e["first"]),
                         (11, "2027-01", round(c.book_median(DEC_BOOK) + 0.3, 4)))

    def test_only_the_yearly_fairs_move_and_the_switch_puts_them_back(self):
        def fairs(d, s):
            return {t: m["p"] for t, m in d["markets"].items() if t.startswith(s + "-")}
        new = self.next_month()
        with unittest.mock.patch.object(c, "YOY_BLEND", False):
            old = self.next_month()
            self.assertIn("on the trend alone, 0.25% a month", c.yoy_note(self.out))
        self.assertEqual(fairs(new, "KXCPI"), fairs(old, "KXCPI"))
        _, mu = c.trend(self.sa)
        e = old["events"]["KXCPIYOY-27NOV"]
        self.assertAlmostEqual(e["centre"], ((1 + mu / 100) ** 12 - 1) * 100, places=4)
        self.assertEqual((e["loc"], e["scale"]), (0.023, 1.429))
        for t, p in fairs(new, "KXCPIYOY").items():
            self.assertLess(p, fairs(old, "KXCPIYOY")[t], t)
        self.assertEqual((new["model"]["yoy_blend"], old["model"]["yoy_blend"]), (True, False))

    def test_no_correction_unless_switched_back(self):
        # Jack 2026-12-27: "Yes", to "Should I drop the correction?"
        self.assertFalse(c.YOY_BLEND_LOC)
        new = self.next_month()
        self.assertEqual([c.yoy_err(n) for n in range(1, 13)],
                         [(0.0, c.YOY_BLEND_ERR[n][1]) for n in range(1, 13)])
        with unittest.mock.patch.object(c, "YOY_BLEND", False):
            self.assertEqual(c.yoy_err(12), c.YOY_ERR[12])         # the trend alone keeps its own
        with unittest.mock.patch.object(c, "YOY_BLEND_LOC", True):
            self.assertEqual(c.yoy_err(12), (0.094, 1.085))
            old = self.next_month()
        a, b = new["events"]["KXCPIYOY-27NOV"], old["events"]["KXCPIYOY-27NOV"]
        self.assertEqual((a["loc"], b["loc"]), (0.0, 0.094))
        self.assertEqual((a["centre"], a["scale"]), (b["centre"], b["scale"]))
        self.assertEqual((new["model"]["yoy_blend_loc"], old["model"]["yoy_blend_loc"]), (False, True))
        self.assertEqual(set(new["markets"]), set(old["markets"]))
        for t, m in new["markets"].items():
            if t.startswith("KXCPIYOY-"):
                self.assertLess(m["p"], old["markets"][t]["p"], t)
            else:
                self.assertEqual(m["p"], old["markets"][t]["p"], t)

    def test_the_switches_are_env_vars(self):
        import importlib.util
        for env, attr, cases in (
                ("IMM_CPI_FAR_YOY_BLEND", "YOY_BLEND", ((None, True), ("1", True), ("0", False))),
                ("IMM_CPI_FAR_YOY_LOC", "YOY_BLEND_LOC", ((None, False), ("0", False), ("1", True)))):
            for val, on in cases:
                with unittest.mock.patch.dict(os.environ):
                    os.environ.pop(env, None)
                    if val is not None:
                        os.environ[env] = val
                    spec = importlib.util.spec_from_file_location("cpi_far_fair_copy", c.__file__)
                    m = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(m)
                self.assertIs(getattr(m, attr), on, (env, val))

    def test_parse_both_series(self):
        js = {"Results": {"series": [
            {"seriesID": "CUSR0000SA0", "data": [{"year": "2026", "period": "M11", "value": "337.196"}]},
            {"seriesID": "CUUR0000SA0", "data": [{"year": "2026", "period": "M11", "value": "336.040"},
                                                 {"year": "2026", "period": "M13", "value": "1"}]}]}}
        self.assertEqual(c.parse_bls(js), {"2026-11": 337.196})
        self.assertEqual(c.parse_bls(js, c.HEADLINE_NSA), {"2026-11": 336.04})

    def test_the_bls_read_is_long_enough_in_every_month(self):
        """2027-01-01: three years back held 34 months in January (October 2025 was never
        published) and both reads raised, so the fair would have been lost at the next print."""
        full = {s: steady("2030-12", months=108, level=300.0) for s in (c.HEADLINE_SA, c.HEADLINE_NSA)}

        def bls(now):
            last = c.month_add(f"{now.year}-{now.month:02d}", -2 if now.day < 10 else -1)

            def post(url, json=None, timeout=None, headers=None):
                lo, hi = int(json["startyear"]), int(json["endyear"])
                self.assertLessEqual(hi - lo, 9)        # BLS's limit on a keyless query
                r = unittest.mock.Mock()
                r.json.return_value = {"status": "REQUEST_SUCCEEDED", "Results": {"series": [
                    {"seriesID": s, "data": [{"year": m[:4], "period": "M" + m[5:], "value": str(v)}
                                             for m, v in full[s].items()
                                             if lo <= int(m[:4]) <= hi and m <= last and m != "2025-10"]}
                    for s in json["seriesid"]]}}
                return r
            return post

        for year in (2027, 2028, 2029):
            for month in range(1, 13):
                now = datetime(year, month, 1, 5, 30, tzinfo=timezone.utc)
                with unittest.mock.patch.object(c.requests, "post", bls(now)):
                    sa, nsa = c.fetch_bls_both(now)
                    self.assertEqual(c.fetch_bls(now), sa)
                last, mu = c.trend(sa)
                self.assertEqual(last, c.month_add(f"{year}-{month:02d}", -2))
                self.assertAlmostEqual(mu, 0.25, places=3)
                self.assertEqual(sorted(nsa), sorted(sa))
                # the trend's base month itself, not a stand-in from the read's first month
                base = c.month_add(last, -c.TREND_MONTHS)
                self.assertTrue(base in sa or base == "2025-10", (year, month))


# ---- headline PCE, year over year (2026-12-27) --------------------------------

NOW_P = datetime(2026, 12, 27, 11, 30, tzinfo=timezone.utc)
PCE_EV = "KXPCEHEADYOY-28JAN27"
PCE_LADDER = [("T1.0", "less", None, 1), ("B1.2", "between", 1, 1.4), ("B1.7", "between", 1.5, 1.9),
              ("B2.2", "between", 2, 2.4), ("B2.7", "between", 2.5, 2.9), ("B3.2", "between", 3, 3.4),
              ("B3.75", "between", 3.5, 4), ("T4.0", "greater", 4, None)]
# the 2026-12-27 backtest's fairs in cents (its blend, off FRED's PCEPI to November 2026)
PCE_FAIRS = {"T1.0": 7.7, "B1.2": 6.9, "B1.7": 12.3, "B2.2": 18.1, "B2.7": 19.7, "B3.2": 15.4,
             "B3.75": 10.6, "T4.0": 9.3}


def pce_rows(event=PCE_EV, close="2028-01-27T13:29:00Z", month="December 2027", ladder=PCE_LADDER):
    return [{"ticker": f"{event}-{leg}", "event_ticker": event, "strike_type": st,
             "floor_strike": lo, "cap_strike": hi, "close_time": close,
             "rules_primary": f"If headline PCE inflation YoY for {month} is ..., then Yes."}
            for leg, st, lo, hi in ladder]


def pce_release(day, close, month):
    return {"ticker": f"KXPCEHEAD-{day}-T0.2", "event_ticker": f"KXPCEHEAD-{day}",
            "strike_type": "greater", "floor_strike": 0.2, "close_time": close,
            "rules_primary": f"If the PCE price index\n\nincreases by more than 0.2% for {month}, ..."}


PCE_DONE = pce_release("26DEC23", "2026-12-23T13:29:00Z", "November 2026")
PCE_NEXT = pce_release("27JAN28", "2027-01-28T13:29:00Z", "December 2026")


def pce_index(end="2026-11"):
    """An index whose 36-month average is 0.2453% a month, as PCEPI's was on 2026-12-27."""
    return steady(end, months=60, level=115.0, mom=0.2453)


class TestPce(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = os.path.join(self.tmp.name, "fair.json")
        self.reads = 0

    def write(self, now=NOW_P, rows=None, done=(PCE_DONE,), nxt=(PCE_NEXT,), index=None, cpi=YOY,
              cpi_end="2026-11"):
        """One run: Kalshi answers `rows` for KXPCEHEADYOY, `done` / `nxt` for the closed / open
        KXPCEHEAD (an exception is raised), `cpi` for the CPI series."""
        def ga(path, params):
            s = params.get("series_ticker")
            if s == c.PCE_SERIES:
                got = pce_rows() if rows is None else rows
            elif s == c.PCE_RELEASE_SERIES:
                got = nxt if params.get("status") == "open" else done
            elif params.get("status") == "open":
                got = cpi.get(s, [])
            else:
                got = []
            if isinstance(got, Exception):
                raise got
            return list(got)

        def pce(_now):
            self.reads += 1
            if isinstance(index, Exception):
                raise index
            return pce_index() if index is None else index
        sa = steady(cpi_end, months=60)
        res = c.write_files(self.out, None, ga, now=now, bls_fn=lambda _n: (sa, sa), pce_fn=pce)
        with open(self.out, encoding="utf-8") as f:
            d = json.load(f)
        self.pce = {t: m for t, m in d["markets"].items() if t.startswith(c.PCE_SERIES)}
        self.cpi = {t: m for t, m in d["markets"].items() if t not in self.pce}
        self.block = d["pce"]
        self.assertEqual(res[1], len(self.cpi))              # the counts stay CPI's own
        self.assertEqual(res[0], sum(1 for i in d["events"].values() if i["kind"] != "pce"))
        return d

    def none(self, why, **kw):
        """No PCE market priced, `why` in the block's reason, every CPI fair there."""
        self.write(**kw)
        self.assertEqual(self.pce, {})
        self.assertIn(why, self.block["why_none"])
        self.assertIn(why, c.pce_note(self.out))
        self.assertIn("KXCPI-27NOV-T0.2", self.cpi)

    def test_the_eight_fairs_are_the_backtests(self):
        d = self.write()
        self.assertEqual({t.split("-")[-1] for t in self.pce}, set(PCE_FAIRS))
        for leg, want in PCE_FAIRS.items():
            self.assertAlmostEqual(self.pce[f"{PCE_EV}-{leg}"]["p"] * 100, want, delta=0.12, msg=leg)
        self.assertAlmostEqual(sum(m["p"] for m in self.pce.values()), 1.0, places=3)
        i = d["events"][PCE_EV]
        self.assertEqual((i["month"], i["n"], i["last_print"], i["kind"]), ("2027-12", 13, "2026-11", "pce"))
        self.assertAlmostEqual(i["centre"], 2.49, delta=0.005)
        self.assertEqual(self.block["why_none"], "")
        self.assertIn("8 markets priced", c.pce_note(self.out))
        self.assertNotIn("2027-12", d["months"])              # CPI's own list
        self.assertEqual(c.surface_check(d["markets"], d["events"]), [])

    def test_edges(self):
        e = {leg: c.pce_edges({"strike_type": st, "floor_strike": lo, "cap_strike": hi})
             for leg, st, lo, hi in PCE_LADDER}
        self.assertEqual(e["T1.0"], (None, 0.95))             # below 1.0 prints 0.9 or less
        self.assertEqual(e["B1.2"], (0.95, 1.45))             # 1.0 to 1.4, both ends in
        self.assertEqual(e["B3.75"], (3.45, 4.05))            # the wider one
        self.assertEqual(e["T4.0"], (4.05, None))             # above 4.0 prints 4.1 or more
        for bad in ({"strike_type": "between", "floor_strike": 2}, {"strike_type": "custom"}, {},
                    {"strike_type": "less", "cap_strike": "x"},
                    {"strike_type": "between", "floor_strike": 3, "cap_strike": 2}):
            self.assertIsNone(c.pce_edges(bad), bad)

    def test_the_centre(self):
        idx = pce_index()
        last, mu = c.trend(idx)
        g = 1 + (0.5 * mu + 0.5 * (1.02 ** (1 / 12) - 1) * 100) / 100
        for month, n in (("2027-12", 13), ("2028-11", 24)):   # past a year: the blend alone
            centre, k, why = c.pce_centre(month, idx, mu, last)
            self.assertEqual((k, why), (n, ""))
            self.assertAlmostEqual(centre, (g ** 12 - 1) * 100, places=9)
        centre, k, _ = c.pce_centre("2027-06", idx, mu, last)  # 7 to come, 5 printed
        self.assertEqual(k, 7)
        self.assertAlmostEqual(centre, (idx["2026-11"] / idx["2026-06"] * g ** 7 - 1) * 100, places=9)
        for month in ("2026-11", "2028-12"):                  # printed; 25 months out
            self.assertIsNone(c.pce_centre(month, idx, mu, last)[0])

    def test_the_release_windows(self):
        cpi_rel = ladder("KXCPI-26DEC", "2027-01-13T13:29:00Z")
        cpi = dict(YOY, KXCPI=YOY["KXCPI"] + cpi_rel)
        for rel, what in ((datetime(2027, 1, 28, 13, 30, tzinfo=timezone.utc), "PCE"),
                          (datetime(2027, 1, 13, 13, 30, tzinfo=timezone.utc), "CPI")):
            for mins, held in ((-481, False), (-479, True), (0, True), (359, True)):
                now = rel + timedelta(minutes=mins)
                self.write(now=now, cpi=cpi, cpi_end="2026-12")
                self.assertEqual(self.pce == {}, held, (what, mins))
                if held:
                    self.assertIn(f"{what} release", self.block["why_none"])
                self.assertEqual(self.cpi == {}, held and what == "CPI", (what, mins))

    def test_after_a_release_the_read_must_have_its_month(self):
        now = datetime(2027, 1, 28, 20, 0, tzinfo=timezone.utc)
        done = [pce_release("27JAN28", "2027-01-28T13:29:00Z", "December 2026")]
        nxt = [pce_release("27FEB26", "2027-02-26T13:29:00Z", "January 2027")]
        kw = dict(now=now, done=done, nxt=nxt, cpi_end="2026-12")
        self.none("the 2026-12 print is out", **kw)
        self.assertEqual(self.reads, 1)
        self.write(**dict(kw, now=now + timedelta(minutes=15)))       # no retry inside 30 minutes
        self.assertEqual(self.reads, 1)
        self.write(**dict(kw, now=now + timedelta(minutes=31), index=pce_index("2026-12")))
        self.assertEqual((self.reads, len(self.pce)), (2, 8))
        self.write(**dict(kw, now=now + timedelta(hours=2)))          # in: cached for 12 h
        self.assertEqual(self.reads, 2)

    def test_the_next_release_must_be_known(self):
        self.none("no upcoming PCE release", nxt=())
        self.none("no upcoming PCE release", nxt=RuntimeError("down"))
        self.write()                                                  # on file from here
        self.write(nxt=RuntimeError("down"), done=RuntimeError("down"))
        self.assertEqual(len(self.pce), 8)

    def test_a_re_dated_release_moves(self):
        self.write()
        late = pce_release("27FEB05", "2027-02-05T13:29:00Z", "December 2026")   # its rules name the month
        now = datetime(2027, 1, 28, 13, 0, tzinfo=timezone.utc)
        self.write(now=now, nxt=[late], cpi_end="2026-12")
        self.assertEqual(self.block["release_months"].get("2027-02-05T13:30:00+00:00"), "2026-12")
        self.assertNotIn("2027-01-28T13:30:00+00:00", self.block["release_months"])
        self.assertEqual(len(self.pce), 8)

    def test_a_pce_failure_never_reaches_cpi(self):
        want = None
        for kw, why in (({}, ""), ({"index": RuntimeError("fred down")}, "no PCE trend"),
                        ({"rows": RuntimeError("kalshi down")}, "RuntimeError"),
                        ({"rows": []}, "no open event"),
                        ({"index": {"2026-11": 1.0}}, "no PCE trend"),
                        ({"index": pce_index("2026-08")}, "the 2026-11 print is out"),
                        ({"index": pce_index("2026-08"), "done": ()}, "too old"),
                        ({"index": "junk"}, "no PCE trend"),
                        ({"index": {"2026-11": "x"}}, "no PCE trend")):
            if os.path.exists(self.out):
                os.remove(self.out)
            d = self.write(**kw)
            self.assertIn(why, self.block["why_none"], kw)
            self.assertEqual(len(self.pce), 0 if why else 8, kw)
            got = {t: m["p"] for t, m in self.cpi.items()}
            want = want or got
            self.assertTrue(got)
            self.assertEqual(got, want)
            self.assertEqual(d["why_none"], "")
        os.remove(self.out)
        with unittest.mock.patch.object(c, "pce_check", side_effect=ValueError("x")):
            self.none("ValueError")

    def test_an_unreadable_block_on_file_is_read_afresh(self):
        for bad in ("junk", [], {"index": "junk", "at": 1e12, "try": 1e12},
                    {"index": {"2026-11": "x"}}, {"index": {}, "at": "x"},
                    {"index": "junk", "release_months": "x"}):
            with open(self.out, "w", encoding="utf-8") as f:
                json.dump({"pce": bad}, f)
            self.write()
            self.assertEqual(len(self.pce), 8, bad)
            self.assertTrue(self.cpi)

    def test_a_failed_read_keeps_the_one_on_file(self):
        self.write()
        self.write(now=NOW_P + timedelta(hours=13), index=RuntimeError("down"))
        self.assertEqual((self.reads, len(self.pce)), (2, 8))

    def test_a_bad_ladder_prices_nothing(self):
        overlap = PCE_LADDER + [("B2.4", "between", 2.2, 2.6)]
        self.none("ladder check", rows=pce_rows(ladder=overlap))
        p = {"p": 0.5, "event": "E", "lo": None, "hi": 2.0}
        self.assertEqual(c.pce_check({"a": p, "b": dict(p, lo=2.0, hi=None)}), [])
        self.assertTrue(c.pce_check({"a": p, "b": dict(p, lo=2.0, hi=None, p=0.4)}))     # short of 1
        self.assertEqual(c.pce_check({"a": p, "b": dict(p, lo=3.0, hi=None, p=0.4)}), [])  # a gap
        self.assertTrue(c.pce_check({"a": dict(p, p=1.2)}))
        # a missing strike leaves the rest priced
        self.write(rows=pce_rows(ladder=PCE_LADDER[:3] + PCE_LADDER[4:]))
        self.assertEqual(len(self.pce), 7)

    def test_scope(self):
        self.none("days from close", rows=pce_rows("KXPCEHEADYOY-27MAR26", "2027-03-26T12:29:00Z",
                                                   "February 2027"))
        self.none("no open event", rows=pce_rows(month="November 2027"))   # rules against ticker
        for ev, n in (("NONE", 0), ("KXPCEHEADYOY-29JAN26", 0), (PCE_EV, 8), ("ALL", 8)):
            with unittest.mock.patch.object(c, "PCE_EVENTS", (ev,)):
                self.write()
                self.assertEqual(len(self.pce), n, ev)
        with unittest.mock.patch.object(c, "PCE_EVENTS", ("NONE",)):
            self.none("off (IMM_PCE_FAR_EVENTS)")

    def test_parse_fred(self):
        text = "observation_date,PCEPI\n2026-09-01,132.1\n2026-10-01,.\n2026-11-01,132.847\n"
        self.assertEqual(c.parse_fred(text), {"2026-09": 132.1, "2026-11": 132.847})
        for bad in ("", "<html>down</html>", "observation_date,CPIAUCSL\n2026-11-01,1\n"):
            self.assertEqual(c.parse_fred(bad), {})


if __name__ == "__main__":
    unittest.main()
