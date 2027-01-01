"""ACCOUNT B IN THE RISK DAEMON (Jack 2027-01-01: "Build both", two-account reporting): each
limit is judged on A, on B and on the two added up, and the worst is its value. Adding B can
only make a limit read higher; a B that cannot be read never costs A's read.

Synthetic folders and fake Kalshi getters only, as test_risk_daemon (whose Box this uses)."""
import json
import os
import random
import unittest
from unittest import mock

import imm_test_sandbox
imm_test_sandbox.install()

import risk_daemon as D
import test_risk_daemon as T

NOW = T.NOW
RANK = {"ok": 0, "closed": 0, "no_key": 0, "blind": 0, "warn": 1, "trip_pending": 2, "trip": 2, "alert": 2}


def balance(k, cash, pv=0.0):
    k.resp["/portfolio/balance"] = {"balance_dollars": f"{cash:.2f}", "portfolio_value": int(pv * 100)}


class TwoBox(T.Box):
    """T.Box with account B's folder beside A's."""

    def __init__(self, now=NOW):
        super().__init__(now)
        a = self.imm
        self.imm_b = a + "-b"
        os.makedirs(self.imm_b)
        self.on_b(lambda: (self.heartbeat(now - 10), self.state({}, {}), self.corr({})))

    def on_b(self, fn):
        a, self.imm = self.imm, self.imm_b
        try:
            return fn()
        finally:
            self.imm = a

    def two(self, ka=None, kb=None):
        other = D.Daemon(self.imm_b, self.risk, getter=kb, key_status="ok" if kb else "none",
                         clock=lambda: self.now, sleep=lambda s: None, account=D.ACCOUNT_B)
        return D.Daemon(self.imm, self.risk, getter=ka, key_status="ok" if ka else "none",
                        clock=lambda: self.now, sleep=lambda s: None, sender=self.send, other=other)


class Base(unittest.TestCase):
    def setUp(self):
        self.box = TwoBox()
        self.addCleanup(self.box.close)


class TestAddedUp(Base):
    EV = "KXAAA-27JAN"

    def _rest(self, usd_a, usd_b):
        self.box.sink("orders", [T.place(NOW - 60, "a1", self.EV + "-X", "bid", 50, usd_a * 2)])
        self.box.on_b(lambda: self.box.sink("orders", [
            T.place(NOW - 60, "b1", self.EV + "-X", "bid", 50, usd_b * 2)]))

    def test_an_event_over_its_line_only_with_both(self):
        self._rest(60000, 30000)
        line = self.box.two().read()
        m = line["limits"]["6_event_resting"]
        self.assertEqual((m["state"], m["value"], m["key"]), ("warn", 90000.0, self.EV))
        self.assertEqual(m["both"], [[self.EV, 90000.0, 30000.0]])
        self.assertIn("$30,000", D.read_str("6_event_resting", m))
        self.assertEqual(line["b"]["book"]["resting_usd"], 30000.0)
        self.assertEqual(self.box.daemon().read()["limits"]["6_event_resting"]["state"], "ok")   # A alone

    def test_a_trip_on_both_is_confirmed_and_mailed_like_any_other(self):
        self._rest(60000, 50000)
        d = self.box.two()
        D.run_once(d)
        self.assertEqual(d.state["limits"]["6_event_resting"]["last"], "trip_pending")
        self.box.now += 60
        line = D.run_once(d)
        self.assertEqual(line["limits"]["6_event_resting"]["state"], "trip")
        self.assertTrue(any("TRIP" in s and "A and B together" in s for s, _b, _h in self.box.sent))

    def test_a_names_bids_add_up_and_a_short_on_b_hides_none_of_as(self):
        t = "KXDPRESPRIMARY-28AL-WMOO"
        key = D.cand_key_of(t)[1]
        self.box.sink("orders", [T.place(NOW - 60, "a1", t, "bid", 50, 200000)])          # $100k
        self.box.on_b(lambda: self.box.sink("orders", [T.place(NOW - 60, "b1", t, "bid", 50, 120000)]))
        m = self.box.two().read()["limits"]["5_name_bids"]
        self.assertEqual((m["state"], m["value"], m["key"]), ("warn", 160000.0, key))
        self.box.on_b(lambda: self.box.state({t: -900000.0}, {}))
        m = self.box.two().read()["limits"]["5_name_bids"]
        self.assertEqual(m["value"], 100000.0)            # A's own bids, as A alone reads

    def test_fills_on_both_in_one_window_are_one_burst(self):
        self.box.sink("fills", [T.fill(NOW - 100, "f1", "a1", "KXA-1-X", "bid", 50, 16000)])
        self.box.on_b(lambda: self.box.sink("fills", [T.fill(NOW - 90, "f2", "b1", "KXA-1-X", "bid", 50, 16000)]))
        m = self.box.two().read()["limits"]["3_fill_burst_5m"]
        self.assertEqual((m["value"], m["state"], m["of"]), (16000.0, "warn", "both"))

    def test_the_two_bots_books_add_up_in_a_group(self):
        t = "KXPRESPERSON-28-JVAN"
        g = D.corr_groups(t)
        self.assertTrue(g, "the ticker must be in a group, or this tests nothing")
        key = g[0][0]
        cap, shock = D.corr_cap(key), D.corr_shock_c(key)
        n = 0.9 * cap / (min(shock, 50.0) / 100.0)          # 0.9x the cap on each account
        self.box.state({t: n}, {t: 50.0})
        self.box.corr({}, t=NOW - 5000)                     # A's own file stale: the daemon's copy
        self.box.on_b(lambda: self.box.state({t: n}, {t: 50.0}))
        m = self.box.two().read()["limits"]["7_group_stress"]
        self.assertEqual((m["state"], m["of"]), ("warn", "both"))
        self.assertAlmostEqual(m["x_cap"], 1.8, places=1)
        alone = self.box.daemon().read()["limits"]["7_group_stress"]
        self.assertEqual(alone["state"], "ok")


class TestAccountValue(Base):
    def _pair(self, a0=150000, b0=150000):
        ka, kb = T.FakeKalshi(), T.FakeKalshi()
        balance(ka, a0)
        balance(kb, b0)
        d = self.box.two(ka, kb)
        d.read()
        return d, ka, kb

    def test_a_drop_split_across_the_accounts_is_one_drop(self):
        d, ka, kb = self._pair()
        balance(ka, 148800)
        balance(kb, 148900)
        m = d.read()["limits"]["1_account_drop"]
        self.assertEqual((m["value"], m["of"]), (2300.0, "both"))
        self.assertIn("A and B together", D.read_str("1_account_drop", m))

    def test_a_gain_on_b_does_not_hide_as_drop(self):
        d, ka, kb = self._pair()
        balance(ka, 147500)
        balance(kb, 155000)
        m = d.read()["limits"]["1_account_drop"]
        self.assertEqual((m["value"], m["of"]), (2500.0, "a"))

    def test_money_moved_between_them_is_no_loss(self):
        d, ka, kb = self._pair()
        self.box.now += 300
        when = T.iso(self.box.now - 30).replace("+00:00", "Z")
        balance(ka, 50000)
        balance(kb, 250000)
        ka.resp["/portfolio/withdrawals"] = {"withdrawals": [
            {"amount_cents": 10000000, "status": "applied", "created_ts": int(self.box.now - 30), "created_time": when,
             "finalized_ts": int(self.box.now - 30)}]}
        kb.resp["/portfolio/deposits"] = {"deposits": [
            {"amount_cents": 10000000, "status": "applied", "created_ts": int(self.box.now - 30), "created_time": when,
             "finalized_ts": int(self.box.now - 30)}]}
        m = d.read()["limits"]["1_account_drop"]
        self.assertEqual(m["reads"], {"a": 0.0, "b": 0.0, "both": 0.0})

    def test_bs_cash_does_not_dilute_as_ratio(self):
        ka, kb = T.FakeKalshi(), T.FakeKalshi()
        balance(ka, 1000)
        balance(kb, 1000000)
        ka.resp["/portfolio/orders"] = {"orders": [T.k_order("KXA-1-X", "bid", 50, 60000)]}
        m = self.box.two(ka, kb).read()["limits"]["2_resting_ratio"]
        self.assertEqual((m["value"], m["of"], m["state"]), (30.0, "a", "warn"))
        ka.resp["/portfolio/orders"], kb.resp["/portfolio/orders"] = {"orders": []}, ka.resp["/portfolio/orders"]
        balance(kb, 1000)
        m = self.box.two(ka, kb).read()["limits"]["2_resting_ratio"]
        self.assertEqual((m["value"], m["of"]), (30.0, "b"))
        self.assertIn("account B", D.read_str("2_resting_ratio", m))


class TestBNeverCostsA(Base):
    def test_a_dead_b_bot_is_named(self):
        self.box.on_b(lambda: (self.box.heartbeat(NOW - 900),
                               self.box.sink("orders", [T.place(NOW - 60, "b1", "KXA-1-X", "bid", 50, 5)])))
        d = self.box.two()
        D.run_once(d)
        self.box.now += 60
        line = D.run_once(d)
        self.assertIn("ACCOUNT B's IMM heartbeat", " ".join(line["would"]))
        self.assertIn("account B's heartbeat", self.box.sent[-1][0])

    def test_without_bs_key_the_sinks_are_read_and_nothing_is_blind(self):
        line = self.box.two().read()
        self.assertEqual(line["b"]["key"], "none")
        self.assertNotIn("blind", line["b"])
        self.assertEqual(line["limits"]["1_account_drop"]["b"]["state"], "no_key")

    def test_a_b_that_will_not_read_leaves_as_line_and_mails_blind(self):
        d = self.box.two()
        with mock.patch.object(d.other, "gather", side_effect=ValueError("bad sink")):
            plain = self.box.daemon().read()["limits"]
            for _ in range(D.BLIND_ALERT_READS):
                line = D.run_once(d)
                self.box.now += 300
        self.assertEqual({n: m["state"] for n, m in line["limits"].items()},
                         {n: m["state"] for n, m in plain.items()})
        self.assertIn("bad sink", line["b"]["error"])
        self.assertIn("account B", self.box.sent[-1][1])

    def test_with_b_flat_every_limit_reads_as_a_alone(self):
        self.box.sink("orders", [T.place(NOW - 60, f"a{i}", f"KXA{i}-1-X", "bid", 40, 900 * i) for i in range(1, 9)])
        a, two = self.box.daemon().read()["limits"], self.box.two().read()["limits"]
        for n in a:
            self.assertEqual((a[n]["state"], a[n]["value"], a[n].get("key")),
                             (two[n]["state"], two[n]["value"], two[n].get("key")), n)

    def test_adding_b_never_lowers_a_limit(self):
        rnd = random.Random(11)
        tk = ["KXDPRESPRIMARY-28AL-WMOO", "KXPRESPERSON-28-JVAN", "KXPRESPERSON-28-WMOO", "KXRAINNYCM-26DEC-4",
              "KXFRENCHPRES-27-X", "KXBTCEVENT-04FEB270915-T4750000", "KXA-1-X"]
        for i in range(25):
            box = TwoBox()
            self.addCleanup(box.close)
            for side in (lambda f: f(), box.on_b):
                side(lambda: box.sink("orders", [T.place(NOW - 60, f"o{j}", rnd.choice(tk), rnd.choice(["bid", "ask"]),
                                                         rnd.randint(2, 98), rnd.choice([5, 9000, 250000]))
                                                 for j in range(8)]))
                side(lambda: box.sink("fills", [T.fill(NOW - rnd.randint(1, 800), f"f{j}", "z", rnd.choice(tk), "bid",
                                                       50, rnd.choice([10, 30000])) for j in range(4)]))
                side(lambda: box.state({t: rnd.choice([-1, 1]) * rnd.choice([0, 800, 60000]) for t in tk}, {}))
                side(lambda: box.corr({}, t=NOW - 5000))
            a, two = box.daemon().read()["limits"], box.two().read()["limits"]
            for n in a:
                self.assertGreaterEqual(RANK[two[n]["state"]], RANK[a[n]["state"]], (i, n))
                if isinstance(a[n]["value"], float) and n != "7_group_stress":
                    self.assertGreaterEqual(two[n]["value"] + 0.011, a[n]["value"], (i, n))
                if n == "7_group_stress":
                    self.assertGreaterEqual((two[n].get("x_cap") or 0) + 1e-3, a[n].get("x_cap") or 0, (i, n))

    def test_the_line_and_both_states_are_saved(self):
        d = self.box.two()
        line = D.run_once(d)
        json.dumps(line)
        self.assertEqual(sorted(f for f in os.listdir(self.box.risk) if f.startswith("state")),
                         ["state_a.json", "state_b.json"])
        D.summary(line)


class TestBuild(Base):
    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(D, "user_env", lambda n: None),
                  mock.patch.dict(os.environ, {k: v for k, v in os.environ.items()
                                               if "KALSHI" not in k and "RISK_DAEMON" not in k}, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def test_b_is_read_once_it_has_a_state_and_not_when_off(self):
        self.assertIsNotNone(D.build(self.box.imm, self.box.risk).other)
        with mock.patch.dict(os.environ, {D.B_OFF_ENV: "0"}):
            self.assertIsNone(D.build(self.box.imm, self.box.risk).other)
        os.remove(os.path.join(self.box.imm_b, "imm_state.json"))
        self.assertIsNone(D.build(self.box.imm, self.box.risk).other)

    def test_bs_bot_key_is_refused_and_a_still_runs(self):
        f = os.path.join(self.box.root, "k.pem")
        open(f, "w").close()
        idv, pathv = D.KEY_ENVS[D.ACCOUNT_B]
        with mock.patch.dict(os.environ, {idv: "bot-key-id", pathv: f}):
            d = D.build(self.box.imm, self.box.risk)
        self.assertEqual(d.other.key_status, "not_dedicated")
        self.assertIsNone(d.other.get)

    def test_the_second_reader_takes_bs_key_and_leaves_the_process_as_it_was(self):
        f = os.path.join(self.box.root, "k.pem")
        open(f, "w").close()
        before = dict(os.environ)
        self.assertIsNotNone(D.make_getter_b({"status": "ok", "key_id": "cccccccc-1", "path": f}))
        self.assertEqual(dict(os.environ), before)
        self.assertIsNone(D.make_getter_b({"status": "none"}))


if __name__ == "__main__":
    unittest.main()
