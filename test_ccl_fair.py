"""ccl_fair.py: the live USD/ARS CCL fair (Jack 2026-12-19: "KXUSDARSCCL-26DEC30, KXUSDARSCCL-27JAN29
and similar shaped families should quote like the FX wave"), on its own and through fx_event_fair's
snapshot, the bot's gate and the wave's fair file. No network: every source is a stand-in."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import math
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from statistics import NormalDist
from unittest import mock

import ccl_fair as cf
import fx_event_fair as fx

HERE = os.path.dirname(os.path.abspath(__file__))


def U(*a):
    return datetime(*a, tzinfo=timezone.utc)


SAT = U(2026, 12, 20, 4, 30).timestamp()            # Sat 23:30 ET; BYMA shut since Friday 20:00Z
FRI_CLOSE = U(2026, 12, 18, 19, 59, 1).timestamp()


def market(ev="26DEC30", k=1775, **kw):
    d = datetime.strptime(ev, "%y%b%d")
    m = {"ticker": f"KXUSDARSCCL-{ev}-T{k}", "strike_type": "greater", "floor_strike": k,
         "early_close_condition": "Expiration and trading close move earlier under Rule 7.2 ...",
         "occurrence_datetime": d.strftime("%Y-%m-%dT20:00:00Z"),
         "expected_expiration_time": d.strftime("%Y-%m-%dT20:00:00Z"),
         "close_time": (d + timedelta(days=7)).strftime("%Y-%m-%dT15:00:00Z"),
         "rules_primary": f"If the USD/ARS CCL rate implied by AL30 bonds on {d:%b} {d.day}, {d.year} is above "
                          f"{k:,} Argentine pesos per US dollar, the market resolves to Yes."}
    m.update(kw)
    return m


class Sources:
    """The public reads: the 12/20 values. `fail` = url parts that raise."""

    def __init__(self):
        self.usdt, self.ccl, self.ccl_ts, self.usdt_at, self.usdt2 = 1752.35, 1748.94, FRI_CLOSE, 1747.4, 1749.8
        self.tem = {"2027-01-15": 2.01, "2027-01-29": 2.05, "2027-02-16": 1.64, "2027-02-26": 2.08, "2027-04-30": 2.19}
        self.fail, self.calls = set(), []
        ds, d = [], date(2026, 9, 1)
        while d <= date(2026, 12, 18):
            if d.weekday() < 5:
                ds.append(d.isoformat())
            d += timedelta(days=1)
        # +-0.7% a day: an rms of exactly 0.7%; 12/18 = the terms' numbers' scale
        self.c = {x: 50.0 for x in ds}
        self.a = {x: 50.0 * 1746.39 * math.exp(-0.007 if (len(ds) - 1 - i) % 2 else 0.0) for i, x in enumerate(ds)}

    def __call__(self, url):
        self.calls.append(url)
        if any(f in url for f in self.fail):
            raise OSError("down")
        if "bookTicker" in url:
            return {"bidPrice": str(self.usdt - .05), "askPrice": str(self.usdt + .05)}
        if "klines" in url:
            return [[0, "0", "0", "0", str(self.usdt_at - 1)], [0, "0", "0", "0", str(self.usdt_at)]]
        if "criptoya" in url:
            return {"ccl": {"al30": {"24hs": {"price": self.ccl, "timestamp": self.ccl_ts}}},
                    "cripto": {"usdt": {"ask": self.usdt2 + 4, "bid": self.usdt2 - 4}}}
        if url.endswith("/AL30"):
            return [{"date": d, "c": v} for d, v in self.a.items()]
        if url.endswith("/AL30C"):
            return [{"date": d, "c": v} for d, v in self.c.items()]
        if "letras" in url:
            return {"letras": [{"ticker": "S" + m[2:4], "fechaVencimiento": m, "temPorcentaje": v, "monedaCupon": "ARS"}
                               for m, v in self.tem.items()]
                    + [{"ticker": "TY30P", "fechaVencimiento": "2030-05-30", "temPorcentaje": 2.31, "monedaCupon": "ARS"}]}
        raise AssertionError(url)


class Calendar(unittest.TestCase):
    def test_bymas_sessions(self):
        for d, ok in ((date(2026, 12, 19), 0), (date(2026, 12, 24), 1), (date(2026, 12, 25), 0), (date(2026, 12, 30), 1),
                      (date(2026, 12, 31), 0), (date(2027, 1, 1), 0), (date(2027, 2, 8), 0), (date(2027, 2, 26), 1)):
            self.assertEqual(cf.is_session(d), bool(ok), d)
        now = datetime.fromtimestamp(SAT, timezone.utc)
        self.assertEqual(cf.last_close(now), U(2026, 12, 18, 20))
        self.assertEqual(cf.last_close(U(2026, 12, 21, 19, 59)), U(2026, 12, 18, 20))
        self.assertEqual(cf.last_close(U(2026, 12, 21, 20)), U(2026, 12, 21, 20))
        self.assertEqual(cf.last_close(U(2027, 1, 3, 12)), U(2026, 12, 30, 20))          # 12/31 and 1/1 shut
        self.assertEqual([cf.in_session(x) for x in (U(2026, 12, 21, 13, 59), U(2026, 12, 21, 14), U(2026, 12, 21, 20),
                                                      U(2026, 12, 25, 15))], [False, True, False, False])
        # 12/21-24, 28-30; + 1/4-1/29; + 2/1-2/26 less carnival's two
        for t, n in ((U(2026, 12, 30, 20), 7), (U(2027, 1, 29, 20), 27), (U(2027, 2, 26, 20), 45)):
            self.assertAlmostEqual(cf.sessions(now, t), n)
        self.assertAlmostEqual(cf.sessions(U(2026, 12, 21, 17), U(2026, 12, 30, 20)), 6.5)
        self.assertEqual(cf.open_hours(U(2026, 12, 30, 20), now), 0.0)


class Contract(unittest.TestCase):
    def test_measured_at_the_dates_close_not_kalshis_close_time(self):
        self.assertEqual(cf.measured_at(market()), U(2026, 12, 30, 20))
        self.assertEqual(cf.measured_at(market("27JAN29")), U(2027, 1, 29, 20))
        for kw in ({"strike_type": "between"}, {"strike_type": "greater_or_equal"}, {"floor_strike": None},
                   {"ticker": "KXUSDARSCCL-DEC26-T1775"}, {"occurrence_datetime": "2026-12-29T20:00:00Z"},
                   {"occurrence_datetime": None, "expected_expiration_time": None},
                   # the terms also allow a one-touch over a range of dates: not this model's
                   {"rules_primary": "If the USD/ARS CCL rate between Jan 25, 2027 and Jan 29, 2027 is above 1,775 ..."}):
            with self.assertRaises(ValueError, msg=kw):
                cf.measured_at(market(**kw))


class Fair(unittest.TestCase):
    def setUp(self):
        self.src = Sources()
        self.w = cf.CclWatch(self.src)

    def test_the_price(self):
        e = self.w.entry(SAT)
        self.assertIsNone(e["err"])
        self.assertAlmostEqual(e["spot"], 1748.94 * 1752.35 / 1747.4, places=2)
        self.assertAlmostEqual(e["vol_d"], 0.5 * (0.007 + 0.008), places=5)
        r = self.w.strike(market(), e, SAT)
        months = (U(2026, 12, 30, 20).timestamp() - SAT) / 86400 / 30.4375
        sd = math.sqrt(0.0075 ** 2 * 7 + 0.003 ** 2)
        z = (math.log(e["spot"] / 1775) + 0.75 * (2.01 - 0.33) / 100 * months) / sd
        p = 0.5 * (1 + math.erf(z / math.sqrt(2)))
        self.assertAlmostEqual(r["p"], p, places=4)
        self.assertEqual((r["bid_max"], r["ask_min"], r["margin"]), (math.floor(100 * p - 2), math.ceil(100 * p + 2), 2.0))
        self.assertEqual((r["close_ts"], r["t_days"], r["spot_ts"]), (U(2026, 12, 30, 20).timestamp(), 7.0, SAT))
        self.assertEqual(r["risk"]["sig_d"], 0.0115)             # the und: group's shock is no smaller than this
        self.assertEqual(self.w.strike(market(k=1000), e, SAT)["bid_max"], 98)
        self.assertEqual(self.w.strike(market(k=3000), e, SAT)["bid_max"], 0)            # no bid at all
        # up the ladder and out in time it falls / spreads
        ps = [self.w.strike(market("27JAN29", k), e, SAT)["p"] for k in range(1575, 1926, 50)]
        self.assertEqual(ps, sorted(ps, reverse=True))

    def test_the_carry_is_the_median_of_the_three_nearest_bills(self):
        rows = cf.fetch_bills(self.src)
        self.assertEqual(len(rows), 5)                            # TY30P is no T-bill
        self.assertEqual([cf.carry_month_pct(rows, t) for t in (U(2026, 12, 30), U(2027, 1, 29), U(2027, 2, 26))],
                         [2.01, 2.01, 2.05])                      # 2/16's 1.64 never sets it alone

    def test_the_slow_sources_are_read_every_six_hours_and_kept_over_a_restart(self):
        self.w.entry(SAT)
        n = len(self.src.calls)
        self.w.entry(SAT + 15)
        self.assertEqual(len(self.src.calls) - n, 1)              # USDT/ARS alone
        self.w.entry(SAT + 901)                                   # shut: the CCL every 15 min, its bar kept
        self.assertEqual(sum("klines" in c for c in self.src.calls), 1)
        w2, s2 = cf.CclWatch(Sources(), state=json.loads(json.dumps(self.w.keep()))), None
        w2._get = s2 = Sources()
        self.assertIsNone(w2.entry(SAT + 60)["err"])
        self.assertFalse([c for c in s2.calls if "data912" in c or "letras" in c])
        for bad in ({"vol": {"at": SAT}}, {"bills": {"at": SAT, "rows": "x"}}, {"vol": 3}, None, {}):
            self.assertIsNone(cf.CclWatch(Sources(), state=bad).entry(SAT)["err"], bad)

    def test_in_a_session_the_ccl_is_read_every_minute_and_moves_the_fair(self):
        t = U(2026, 12, 21, 15).timestamp()
        self.src.ccl_ts = t - 30
        self.w.entry(t)
        self.src.ccl, self.src.ccl_ts, self.src.usdt_at = 1760.0, t + 40, 1752.35
        self.assertAlmostEqual(self.w.entry(t + 61)["spot"], 1760.0, places=2)

    def test_stands_aside(self):
        def err(**kw):
            s = Sources()
            for k, v in kw.items():
                setattr(s, k, v)
            w = cf.CclWatch(s)
            e = w.entry(SAT)
            self.assertIsNone(e["spot"])
            self.assertEqual(w.strike(market(), e, SAT), {"series": "KXUSDARSCCL", "err": e["err"]})
            return e["err"]
        self.assertIn("no USDT/ARS read", err(fail={"bookTicker"}))
        self.assertIn("no CCL read", err(fail={"criptoya"}))
        self.assertIn("no CCL read", err(fail={"klines"}))
        self.assertIn("no AL30 / AL30C history read", err(fail={"AL30C"}))
        self.assertIn("no peso T-bill read", err(fail={"letras"}))
        self.assertIn("before the 12/17 20:00Z close", err(ccl_ts=FRI_CLOSE - 2 * 86400))  # Wednesday's
        self.assertIn("from USDT/ARS at its own time", err(ccl=1748.94 * 1.03))
        self.assertIn("are apart", err(usdt2=1752.35 * 1.02))
        self.assertIn("is not its day's close", err(ccl=1746.39 * 1.02))
        self.assertIn("no CCL read", err(ccl_ts=SAT + 3600))                              # a time to come

    def test_the_ccl_may_miss_one_session_not_two(self):
        """A short 12/24: the last print is noon's, and the strikes quote on over Christmas."""
        t = U(2026, 12, 26, 12).timestamp()
        self.src.ccl_ts = U(2026, 12, 24, 16).timestamp()
        e = self.w.entry(t)
        self.assertIsNone(e["err"])
        self.assertAlmostEqual(e["spot"], 1748.94 * 1752.35 / 1747.4, places=2)
        self.src.ccl_ts = U(2026, 12, 22, 19, 59).timestamp()
        self.assertIn("before the 12/23 20:00Z close", cf.CclWatch(self.src).entry(t)["err"])

    def test_a_dead_source_keeps_its_last_read_until_the_gates_ttl(self):
        self.w.entry(SAT)
        self.src.fail = {"bookTicker", "criptoya", "data912", "letras"}
        e = self.w.entry(SAT + 400)
        self.assertEqual((e["err"], e["mid_ts"]), (None, SAT))    # the gate stands a 180 s old mid_ts aside
        e = self.w.entry(SAT + 8 * 86400)
        self.assertTrue(e["err"])

    def test_the_jump_hold(self):
        self.assertIsNone(self.w.entry(SAT)["hold_until"])
        self.src.usdt = 1752.35 * 1.0025
        self.assertIsNone(self.w.entry(SAT + 60)["hold_until"])
        self.src.usdt = 1752.35 * 1.0035
        self.assertEqual(self.w.entry(SAT + 120)["hold_until"], SAT + 420)
        self.assertEqual(self.w.entry(SAT + 500)["hold_until"], SAT + 420)                # the window has passed

    def test_out_the_last_two_sessions(self):
        for t, cut in ((U(2026, 12, 29, 13, 59), False), (U(2026, 12, 29, 14, 1), True), (U(2026, 12, 30, 19), True)):
            s = Sources()
            lc = cf.last_close(t).timestamp()
            s.ccl_ts, s.a, s.c = lc - 60, {**s.a, "2026-12-28": 50 * 1746.39}, {**s.c, "2026-12-28": 50.0}
            w = cf.CclWatch(s)
            r = w.strike(market(), w.entry(t.timestamp()), t.timestamp())
            self.assertEqual(bool(r.get("cut")), cut, (t, r))
            self.assertIn("p", r["risk"])                          # a held strike still has its risk view
        t = U(2026, 12, 30, 20).timestamp()
        self.assertEqual(self.w.strike(market(), dict(self.w.entry(SAT)), t)["err"], "measured")


class ThroughTheWatch(unittest.TestCase):
    """fx_event_fair's snapshot, the wave's fair file and the bot's gate."""

    def setUp(self):
        self.src = Sources()
        self.mk = [market(k=k) for k in (1725, 1775, 1825)] + [market("27JAN29", 1775)]

    def gj(self, path, params):
        return {"markets": self.mk if params["series_ticker"] == "KXUSDARSCCL" else []}

    def watch(self, **kw):
        def no_fx():
            raise AssertionError("a CCL-only watch reads no FX source")
        return fx.FxEventWatch(self.gj, lambda: ["KXUSDARSCCL"], closes_path=os.path.join(HERE, "none.json"), fetch=no_fx,
                               ccl=cf.CclWatch(self.src), **kw)

    def test_the_snapshot(self):
        snap = self.watch().refresh(SAT)
        self.assertEqual((sorted(snap["series"]), snap["errors"]), (["KXUSDARSCCL"], []))
        self.assertEqual(sum("p" in e for e in snap["markets"].values()), 4)
        self.assertEqual(snap["ccl"]["vol"]["last"], "2026-12-18")
        json.dumps(snap)
        self.src.fail = {"bookTicker"}
        w = self.watch()
        snap = w.refresh(SAT)
        self.assertIn("KXUSDARSCCL: no USDT/ARS read", snap["errors"][0])
        with mock.patch.object(w.ccl, "entry", side_effect=RuntimeError("boom")):
            self.assertIn("boom", w.refresh(SAT + 15)["series"]["KXUSDARSCCL"]["err"])

    def test_the_slow_reads_ride_the_status_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "fx_event_fair.json")
            fx.write_status(p, self.watch().refresh(SAT))
            w = fx.FxEventWatch(self.gj, lambda: ["KXUSDARSCCL"], state_path=p)
            self.assertAlmostEqual(w.ccl.vol["vol_d"], 0.0075, places=6)
            self.assertEqual(fx.FxEventWatch._load_own(os.path.join(d, "none"), "ccl"), {})

    def test_the_cutoff_windows_count_bymas_hours(self):
        a, b = U(2026, 12, 20, 4), U(2026, 12, 30, 20)
        self.assertAlmostEqual(fx.hours_to_measurement(a, b, "KXUSDARSCCL"), 42.0)
        self.assertGreater(fx.hours_to_measurement(a, b), 100)

    def test_the_waves_fair_file(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("sys.stdout"):
            out = os.path.join(d, "f.json")
            self.assertEqual(fx.main_fair_file(out, ["KXUSDARSCCL"], self.gj, lambda: None, SAT, ccl=cf.CclWatch(self.src)), 0)
            with open(out, encoding="utf-8") as fh:
                doc = json.load(fh)
            self.assertEqual((doc["mode"], doc["margin"], doc["floor"], len(doc["fair"])), ("ccl", {"KXUSDARSCCL": 2.0}, 0, 4))
            # two sigmas of 18 minutes' move at the risk view's daily sd: 4.8c at the money in December
            snap = self.watch().refresh(SAT)
            for t, x in doc["margin_extra"].items():
                r = snap["markets"][t]["risk"]
                d = 100 * math.exp(-NormalDist().inv_cdf(r["p"]) ** 2 / 2) / math.sqrt(2 * math.pi) / r["sd"]
                self.assertAlmostEqual(x, 2 * d * r["sig_d"] * math.sqrt(18 / 1440), delta=0.011)
            self.src.fail = {"criptoya"}
            self.assertEqual(fx.main_fair_file(out, ["KXUSDARSCCL"], self.gj, lambda: None, SAT, ccl=cf.CclWatch(self.src)), 1)

    def test_the_bots_gate(self):
        import incentive_mm as imm
        t = "KXUSDARSCCL-26DEC30-T1775"
        snap = self.watch().refresh(SAT)
        self.assertTrue(imm.fx_event_series("KXUSDARSCCL"))
        with mock.patch.dict(imm._fx_event_state, snap=snap):
            why, inp, caps = imm.fx_event_gate(t, SAT + 20)
            self.assertEqual((why, caps), ("", (inp["bid_max"], inp["ask_min"])))
            self.assertEqual(imm.fx_event_wave_limits(t, SAT + 20), caps)
            self.assertIn("source price is 181s old", imm.fx_event_gate(t, SAT + 181)[0])
            self.assertAlmostEqual(imm.fx_event_hours_left(snap["markets"][t], SAT), 42.0)
            snap["series"]["KXUSDARSCCL"]["hold_until"] = SAT + 300
            self.assertIn("jump hold", imm.fx_event_gate(t, SAT + 20)[0])
            self.assertIn("fx KXUSDARSCCL", imm.fair_underlying_holds(SAT + 20))     # every order pulled at once
            snap["series"]["KXUSDARSCCL"]["hold_until"] = None
            self.assertIn("fx KXUSDARSCCL", imm.fair_underlying_holds(SAT + 181))
            self.assertEqual(imm.corr_groups(t), (("und:USDARSCCL", 1),))
            self.assertEqual(imm.corr_und_view(t), tuple(snap["markets"][t]["risk"][k] for k in ("p", "sd", "sig_d")))


if __name__ == "__main__":
    unittest.main()
