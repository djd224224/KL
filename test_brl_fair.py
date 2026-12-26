"""brl_fair.py: the live USD/BRL fair (Jack 2026-12-26: "Build fair for Brazilian real and quote"), on its
own and through fx_event_fair's snapshot, the bot's gate and the wave's fair file. No network: every
source is a stand-in."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import math
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import brl_fair as bf
import fx_event_fair as fx

HERE = os.path.dirname(os.path.abspath(__file__))
S = "KXUSDBRLH"


def U(*a):
    return datetime(*a, tzinfo=timezone.utc)


SAT = U(2026, 12, 26, 16, 15).timestamp()            # Sat 11:15 ET; Pyth's feed shut since Wednesday 20:00Z
LAST_FIX = U(2026, 12, 24, 14, 8, 38).timestamp()    # 11:08 in Sao Paulo, the feed itself shut that day
MON = U(2026, 12, 28, 13, 30)


def market(k=5.6977, ev="28DEC260830", when="8:30 AM ET on December 28, 2026", at="2026-12-28T13:30:00Z", **kw):
    m = {"ticker": f"{S}-{ev}-{str(k).replace('.', 'P')}", "strike_type": "greater", "floor_strike": k,
         "occurrence_datetime": at, "expected_expiration_time": at, "close_time": at, "can_close_early": True,
         "rules_primary": f"If the USD/BRL spot rate at {when} is strictly above {k}, the market resolves to Yes."}
    m.update(kw)
    return m


class Sources:
    """The public reads, near the 12/26 values. `fail` = url parts that raise."""

    def __init__(self):
        self.usdt, self.okx, self.at_fix, self.half = 5.716, 5.715, 5.690, 0.001
        self.fail, self.calls = set(), []
        self.fixes = []
        d, i = date(2026, 9, 8), 0
        while d <= date(2026, 12, 23):
            if d.weekday() < 5:
                # +-0.54% a day: 1.4826 x the median = 0.8%
                self.fixes += [(f"{d} {h}:08:00.1", 5.65 * math.exp(0.0054 * (i % 2))) for h in (10, 11, 12, 13)]
                i += 1
            d += timedelta(days=1)
        self.fixes += [("2026-12-24 10:07:40.2", 5.67875), ("2026-12-24 11:08:38.5", 5.6763)]

    def __call__(self, url):
        self.calls.append(url)
        if any(f in url for f in self.fail):
            raise OSError("down")
        if "bookTicker" in url:
            return {"bidPrice": str(self.usdt - self.half), "askPrice": str(self.usdt + self.half)}
        if "okx" in url:
            return {"data": [{"bidPx": str(self.okx - .001), "askPx": str(self.okx + .001)}]}
        if "klines" in url:
            return [[0, "0", "0", "0", "1"], [0, "0", "0", "0", str(self.at_fix)]]
        if "olinda" in url:
            return {"value": [{"cotacaoCompra": x - .0003, "cotacaoVenda": x + .0003, "dataHoraCotacao": t,
                               "tipoBoletim": "Intermediário"} for t, x in self.fixes]
                    + [{"cotacaoCompra": 9.0, "cotacaoVenda": 9.0, "dataHoraCotacao": "2026-12-23 13:09:22.1",
                        "tipoBoletim": "Fechamento PTAX"}]}
        raise AssertionError(url)


class Calendar(unittest.TestCase):
    def test_the_feeds_sessions(self):
        for d, ok in ((date(2026, 12, 23), 1), (date(2026, 12, 24), 0), (date(2026, 12, 25), 0), (date(2026, 12, 26), 0),
                      (date(2026, 12, 28), 1), (date(2026, 12, 31), 0), (date(2027, 2, 9), 0), (date(2027, 2, 10), 1)):
            self.assertEqual(bf.is_session(d), bool(ok), d)
        self.assertEqual([bf.in_session(x) for x in (U(2026, 12, 28, 11, 59), U(2026, 12, 28, 12), U(2026, 12, 28, 20),
                                                     U(2026, 12, 24, 15), U(2027, 2, 10, 15), U(2027, 2, 10, 16))],
                         [False, True, False, False, False, True])                # Ash Wednesday opens at 13:00
        self.assertEqual(bf.last_session(U(2026, 12, 26, 16)), date(2026, 12, 23))
        self.assertEqual(bf.last_session(U(2026, 12, 28, 19, 59)), date(2026, 12, 23))
        self.assertEqual(bf.last_session(U(2026, 12, 28, 20)), date(2026, 12, 28))
        self.assertEqual(bf.next_session(U(2026, 12, 26, 16)), date(2026, 12, 28))

    def test_the_days_ahead(self):
        now = U(2026, 12, 26, 16)
        self.assertAlmostEqual(bf.model_days(now, MON), 0.6 + 0.6 * 1.5 / 8)       # a 5-day gap's opening, 1.5 h
        self.assertAlmostEqual(bf.model_days(now, U(2026, 12, 29, 12)), 0.6 + 0.6 + 0.4)
        self.assertAlmostEqual(bf.model_days(U(2026, 12, 28, 12, 30), MON), 0.6 / 8)       # the opening is behind
        self.assertAlmostEqual(bf.model_days(U(2026, 12, 29, 21), U(2026, 12, 30, 12)), 0.4)


class Contract(unittest.TestCase):
    def test_the_stated_minute(self):
        self.assertEqual(bf.measured_at(market()), MON)
        self.assertEqual(bf.measured_at(market(when="12:05 PM ET on July 1, 2027", at="2027-07-01T16:05:00Z")),
                         U(2027, 7, 1, 16, 5))
        for kw in ({"strike_type": "between"}, {"strike_type": "greater_or_equal"}, {"floor_strike": None},
                   {"floor_strike": 5.7477}, {"occurrence_datetime": "2026-12-28T14:30:00Z"},
                   {"occurrence_datetime": None, "expected_expiration_time": None}, {"rules_primary": None},
                   # a one-touch, and one on a feed that is shut that day
                   {"rules_primary": "If the USD/BRL spot rate at any time by December 28, 2026 is strictly above 5.6977 ..."},
                   {"rules_primary": "If the USD/BRL spot rate at 8:30 AM ET on December 31, 2026 is strictly above 5.6977, "
                                     "the market resolves to Yes.", "occurrence_datetime": "2026-12-31T13:30:00Z"}):
            with self.assertRaises(ValueError, msg=kw):
                bf.measured_at(market(**kw))


class Fair(unittest.TestCase):
    def setUp(self):
        self.src = Sources()
        self.w = bf.BrlWatch(self.src)

    def strike(self, m, e, ts=SAT, hours=99.0):
        return self.w.strike(m, e, ts, lambda a, b: hours)

    def test_the_price_over_a_weekend(self):
        e = self.w.entry(SAT)
        self.assertIsNone(e["err"])
        prem = sum(math.log(5.690 / x) for _t, x in self.src.fixes[-4:]) / 4
        self.assertAlmostEqual(e["prem"], prem, places=5)
        self.assertAlmostEqual(e["fix_ts"], LAST_FIX)
        self.assertAlmostEqual(e["vol_d"], 0.5 * 1.4826 * 0.0054 + 0.004, places=5)
        # 43.75 h to Monday's 9:00 + 1.1: 0.32 of USDT/BRL's move since the last price, less 15 bp
        s = 5.6763 * math.exp(math.log(5.690 / 5.6763) - prem + 0.32 * math.log(5.716 / 5.690) - 0.0015)
        self.assertAlmostEqual(e["spot"], s, places=4)
        r = self.strike(market(), e)
        n = bf.model_days(datetime.fromtimestamp(SAT, timezone.utc), MON)
        x = math.log(e["spot"] / 5.6977) / math.sqrt(e["vol_d"] ** 2 * n + 0.0015 ** 2)
        N = lambda z: 0.5 * (1 + math.erf(z / math.sqrt(2)))  # noqa: E731
        p = 0.9 * N(x) + 0.1 * N(x / 5)
        self.assertAlmostEqual(r["p"], p, places=4)
        self.assertEqual((r["bid_max"], r["ask_min"], r["margin"]), (math.floor(100 * p - 2), math.ceil(100 * p + 2), 2.0))
        self.assertEqual((r["close_ts"], r["spot_ts"], r["risk"]["sig_d"]), (MON.timestamp(), SAT, 0.0125))
        ks = [5.1477 + 0.05 * i for i in range(21)]
        ps = [self.strike(market(round(k, 4)), e)["p"] for k in ks]
        self.assertEqual(ps, sorted(ps, reverse=True))
        self.assertEqual(self.strike(market(6.1477), e)["bid_max"], 0)            # no bid at all
        self.assertEqual(self.strike(market(5.1477), e)["ask_min"], 100)

    def test_how_much_of_the_move_counts(self):
        self.assertEqual(bf.passed(0.0), (0.90, 0.0005))
        self.assertEqual(bf.passed(60), (0.32, 0.0015))
        self.assertAlmostEqual(bf.passed(6.0)[0], 0.59)
        fri, wed = date(2026, 12, 18), date(2026, 12, 16)
        # overnight in the week, and before the real stops trading: all of it
        full = 5.6 * math.exp(math.log(5.7 / 5.6) - 0.002)
        self.assertAlmostEqual(bf.spot_now(5.6, wed, 0.002, 5.7, 5.65, U(2026, 12, 17, 3)), full)
        self.assertAlmostEqual(bf.spot_now(5.6, fri, 0.002, 5.7, None, U(2026, 12, 18, 17)), full)
        # Saturday: all of it to Friday's 17:00, a third after
        got = bf.spot_now(5.6, fri, 0.002, 5.7, 5.65, U(2026, 12, 19, 17))
        self.assertAlmostEqual(got, 5.6 * math.exp(math.log(5.65 / 5.6) - 0.002 + 0.32 * math.log(5.7 / 5.65) - 0.0015))

    def test_the_last_price_on_a_day_the_feed_is_shut_is_the_fix_itself(self):
        self.w.entry(SAT)
        self.assertEqual(self.w.close, {"ts": LAST_FIX, "usdt": 5.690})
        self.assertTrue(any(f"endTime={int(LAST_FIX * 1000)}" in u for u in self.src.calls))

    def test_stands_aside(self):
        for name, kw, want in (("down", {"fail": {"bookTicker"}}, "no USDT/BRL read"),
                               ("wide", {"half": 0.02}, "wide"),
                               ("apart", {"okx": 5.60}, "are apart"),
                               ("no fixes", {"fail": {"olinda"}}, "no central bank fix"),
                               ("premium", {"at_fix": 5.85}, "from the fixes"),
                               ("few days", {"fixes": Sources().fixes[-90:]}, "daily fix moves"),
                               ("old fix", {"fixes": Sources().fixes[:-6]}, "12/22's, the last session 12/23's")):
            src = Sources()
            vars(src).update(kw)
            e = bf.BrlWatch(src).entry(SAT)
            self.assertIn(want, e["err"] or "", name)
            self.assertIsNone(e["spot"], name)
            self.assertEqual(self.strike(market(), e), {"series": S, "err": e["err"]})
        # OKX alone down leaves Binance's
        self.src.fail = {"okx"}
        self.assertIsNone(self.w.entry(SAT)["err"])
        # the premium's own USDT/BRL prices unread: no fix read at all
        src = Sources()
        src.fail = {"klines"}
        self.assertIn("no central bank fix", bf.BrlWatch(src).entry(SAT)["err"])

    def test_a_dead_source_keeps_its_last_read_until_the_gates_ttl(self):
        self.w.entry(SAT)
        self.src.fail = {"bookTicker", "olinda", "okx"}
        e = self.w.entry(SAT + 60)
        self.assertIsNone(e["err"])
        self.assertEqual(e["mid_ts"], SAT)                        # the gate ages this out at 180 s

    def test_the_jump_hold_reads_usdt_itself(self):
        self.assertIsNone(self.w.entry(SAT)["hold_until"])
        self.src.usdt = 5.716 * 1.0025
        self.assertIsNone(self.w.entry(SAT + 60)["hold_until"])
        self.src.usdt = self.src.okx = 5.716 * 0.9990             # -0.35% from the high a minute ago
        e = self.w.entry(SAT + 120)
        self.assertEqual(e["hold_until"], SAT + 420)
        self.assertEqual(self.strike(market(), e, SAT + 120)["hold_until"], SAT + 420)

    def test_out_the_last_twelve_hours(self):
        e = self.w.entry(SAT)
        r = self.strike(market(), e, hours=11.9)
        self.assertEqual((r["cut"], "p" in r, r["risk"]["sig_d"]), (True, False, 0.0125))
        self.assertIn("within 12 h", r["err"])
        self.assertIn("p", self.strike(market(), e, hours=12.0))
        self.assertEqual(self.strike(market(), e, MON.timestamp())["err"], "measured")


class ThroughTheWatch(unittest.TestCase):
    """fx_event_fair's snapshot, the wave's fair file and the bot's gate."""

    def setUp(self):
        self.src = Sources()
        self.mk = [market(k) for k in (5.5477, 5.6977, 5.8477)]

    def gj(self, path, params):
        return {"markets": self.mk if params["series_ticker"] == S else []}

    def watch(self, **kw):
        def no_fx():
            raise AssertionError("a BRL-only watch reads no FX source")
        return fx.FxEventWatch(self.gj, lambda: [S], closes_path=os.path.join(HERE, "none.json"), fetch=no_fx,
                               brl=bf.BrlWatch(self.src), **kw)

    def test_the_snapshot(self):
        snap = self.watch().refresh(SAT)
        self.assertEqual((sorted(snap["series"]), snap["errors"]), ([S], []))
        self.assertEqual(sum("p" in e for e in snap["markets"].values()), 3)
        json.dumps(snap)
        w = self.watch()
        with mock.patch.object(w.brl, "entry", side_effect=RuntimeError("boom")):
            self.assertIn("boom", w.refresh(SAT)["series"][S]["err"])

    def test_the_cutoff_counts_the_fx_ladders_open_hours(self):
        # Sunday 20:00 ET = 12.5 open hours ahead; 20:31 = under 12
        for ts, cut in ((U(2026, 12, 28, 1).timestamp(), False), (U(2026, 12, 28, 1, 31).timestamp(), True)):
            e = self.watch().refresh(ts)["markets"][f"{S}-28DEC260830-5P6977"]
            self.assertEqual(bool(e.get("cut")), cut, e)

    def test_the_slow_reads_ride_the_status_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "fx_event_fair.json")
            snap = self.watch().refresh(SAT)
            fx.write_status(p, snap)
            w = fx.FxEventWatch(self.gj, lambda: [S], state_path=p)
            self.assertEqual(w.brl.fix["rows"], snap["brl"]["fix"]["rows"])
            self.assertEqual(w.brl.close, {"ts": LAST_FIX, "usdt": 5.690})
            self.src.fail = {"olinda", "klines"}                  # neither answers after the restart
            w.brl._get = self.src
            self.assertIsNone(w.brl.entry(SAT + 60)["err"])
            self.assertEqual(fx.FxEventWatch._load_own(os.path.join(d, "none"), "brl"), {})

    def test_the_waves_fair_file(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("sys.stdout"):
            out = os.path.join(d, "f.json")
            self.assertEqual(fx.main_fair_file(out, [S], self.gj, lambda: None, SAT, brl=bf.BrlWatch(self.src)), 0)
            with open(out, encoding="utf-8") as fh:
                doc = json.load(fh)
            self.assertEqual((doc["mode"], doc["margin"], doc["floor"], len(doc["fair"])), ("brl", {S: 2.0}, 0, 3))
            self.src.fail = {"bookTicker"}
            self.assertEqual(fx.main_fair_file(out, [S], self.gj, lambda: None, SAT, brl=bf.BrlWatch(self.src)), 1)

    def test_the_bots_gate(self):
        import incentive_mm as imm
        near, far = f"{S}-28DEC260830-5P6977", f"{S}-28DEC260830-5P8477"
        snap = self.watch().refresh(SAT)
        self.assertTrue(imm.fx_event_series(S))
        with mock.patch.dict(imm._fx_event_state, snap=snap):
            why, inp, caps = imm.fx_event_gate(far, SAT + 20)
            self.assertEqual((why, inp["bid_max"], caps), ("", 0, (None, inp["ask_min"])))   # no bid this far up
            self.assertEqual(imm.fx_event_wave_limits(far, SAT + 20), (0, inp["ask_min"]))
            self.assertAlmostEqual(imm.fx_event_hours_left(snap["markets"][far], SAT), 15.5)       # Sunday 17:00 to Monday 08:30 ET
            self.assertIn("of spot", imm.fx_event_gate(near, SAT + 20)[0])         # within 2%, under 24 open hours
            self.assertIn("source price is 181s old", imm.fx_event_gate(far, SAT + 181)[0])
            snap["series"][S]["hold_until"] = SAT + 300
            self.assertIn("jump hold", imm.fx_event_gate(far, SAT + 20)[0])
            self.assertIn(f"fx {S}", imm.fair_underlying_holds(SAT + 20))          # every order pulled at once
            self.assertEqual(imm.corr_groups(far), (("und:USDBRLH", 1),))
            self.assertEqual(imm.corr_und_view(far), tuple(snap["markets"][far]["risk"][k] for k in ("p", "sd", "sig_d")))


if __name__ == "__main__":
    unittest.main()
