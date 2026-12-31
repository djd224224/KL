"""pm_dashboard: the Polymarket bot's page, built from the bot's own files (Jack 2026-12-29)."""
import imm_test_sandbox  # never the live run-logs
imm_test_sandbox.install()
import json
import os
import pathlib
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import imm_dashboard_script_check as K
import polymarket_fair as pf
import pm_dashboard as D

DEM = "ewc-usp-party-2028-11-07-dem"
SKI = "skistc-alta-2099-01-31-130in"
NOW = datetime(2099, 1, 2, 18, 0, tzinfo=timezone.utc).timestamp()        # 1:00 PM ET
MIDNIGHT = NOW - 13 * 3600


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


def put(run, name, *rows):
    with open(os.path.join(run, name), "a", encoding="utf-8") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)


def sample(root, **status):
    """Two days of a live run: yesterday closed and paid, today half way."""
    run = os.path.join(root, "live")
    os.makedirs(run)
    y, t = MIDNIGHT - 6 * 3600, MIDNIGHT + 3600
    put(run, "pnl_2099-01-01.jsonl",
        {"ts": iso(y), "day": "2099-01-01", "rewards": 4.0, "pnl": 1.0, "fills": 1, "markets": {SKI: [4.0, 1.0]}},
        {"ts": iso(MIDNIGHT - 60), "day": "2099-01-01", "rewards": 9.0, "pnl": 2.0, "fills": 2, "markets": {SKI: [8.0, 1.5], DEM: [1.0, 0.5]}})
    put(run, "pnl_2099-01-02.jsonl",
        {"ts": iso(MIDNIGHT + 5), "day": "2099-01-01", "rewards": 9.5, "pnl": 2.0, "fills": 2, "markets": {SKI: [8.5, 1.5], DEM: [1.0, 0.5]}},
        {"ts": iso(NOW - 60), "day": "2099-01-02", "rewards": 5.0, "pnl": -3.0, "fills": 1, "markets": {SKI: [4.0, 0.5], DEM: [1.0, -1.5]}})      # P&L by market runs on from the first order
    put(run, "daily_2099-01-02.jsonl", {"day": "2099-01-01", "est_rewards": 9.5, "trading_pnl": 2.0, "fills": 2, "up_share": 0.95,
                                        "rewards_by_family": {"ski": 8.5, "elections": 1.0}, "pnl_by_family": {"ski": 1.5, "elections": 0.5}})
    put(run, "fills_2099-01-01.jsonl", {"ts": iso(y), "slug": SKI, "side": "bid", "qty": 50, "price": 0.40, "fair": 0.42, "rebate": 0.1})
    put(run, "fills_2099-01-02.jsonl", {"ts": iso(t), "slug": DEM, "side": "ask", "qty": 20, "price": 0.60, "fair": 0.59, "rebate": 0.0})
    put(run, "cycle_2099-01-02.jsonl", {"ts": iso(t + 320), "slug": DEM, "bb": 0.60, "ba": 0.64}, {"ts": iso(t + 1900), "slug": DEM, "bb": 0.56, "ba": 0.58})
    put(run, "orders_2099-01-02.jsonl", {"op": "place"}, {"op": "place"}, {"op": "cancel"}, {"op": "reject"})
    put(run, "risk_2099-01-02.jsonl", {"ts": iso(t), "event": "sweep", "key": "event:" + SKI[:-6], "side": "bid", "until": NOW + 600, "why": "3 fills in a minute"})
    put(run, "selection_2099-01-02.jsonl", {"ts": iso(t), "universe": 900, "books": 400, "scored": 200, "budget": 1000, "chosen": [SKI, DEM],
                                            "skipped": [{"slug": "skistc-vail-2099-01-31-90in", "est_day": 1.2, "reserve": 30.0, "why": "budget"}]})
    for name, body in (("earnings.json", {"days": {"2099-01-01": {"ski": 2.0, "elections": 0.25}}}),
                       ("watch.json", {"at": NOW - 60, "told": []}),
                       ("markets.json", {SKI: ["x", "y", "Alta </script><b>", "130 in"]}),
                       ("status.json", {**{
                           "mode": "live", "updated_at": iso(NOW - 5), "last_pass": NOW - 20, "closed": False, "started": iso(y), "cycles": 40,
                           "day_pnl": -3.0, "halted_until": None, "est_rate_day": 11.0, "est_rewards_today": 5.0, "equity": -1.0,
                           "today": {"day": "2099-01-02", "est_rewards": 5.0, "trading_pnl": -3.0, "fills": 1, "up_share": 0.9,
                                     "rewards_by_family": {"ski": 4.0, "elections": 1.0}, "pnl_by_family": {"ski": -1.0, "elections": -2.0}},
                           "fairs": {"without": {"twin: Kalshi: no two-sided book": 12}}, "trouble": {}, "holds": [], "market_halts": {}, "unwind": {},
                           "account": {"at": iso(NOW - 30), "balance": 1200.0, "buying_power": 1100.0, "margin": 100.0},
                           "limits": {"budget": 1000, "daily_loss": 50, "family_loss": 25, "group_caps": {"region": 400, "event": 150}, "rest_share": 0.1},
                           "use": {"budget": 61.0, "region:utah": 31.0}, "unwind_only": False, "halt_file": False,
                           "markets": [{"slug": SKI, "label": "Alta | 130 in", "family": "ski", "est_day": 8.0, "stop": iso(NOW + 9e5), "bid": 0.40, "ask": 0.44,
                                        "fair": 0.42, "source": "ski", "pos": 50, "usd": 31.0, "half": ["bid"], "blocked": {"ask": "sweep"}, "reduce_only": False},
                                       {"slug": DEM, "label": "Winning party 2028 | Democratic", "family": "elections", "est_day": 3.0, "stop": None, "bid": 0.56, "ask": 0.58,
                                        "fair": 0.57, "source": "twin", "pos": -20, "usd": 30.0, "half": [], "blocked": {}, "reduce_only": False}],
                           "orders": [{"id": "1", "slug": SKI, "side": "bid", "price": 0.40, "qty": 50}, {"id": "2", "slug": DEM, "side": "bid", "price": 0.56, "qty": 50},
                                      {"id": "3", "slug": DEM, "side": "ask", "price": 0.58, "qty": 50}],
                           "positions": {SKI: {"pos": 50, "avg": 0.40, "realized": 0.0, "mark": 0.42}, DEM: {"pos": -20, "avg": 0.60, "realized": 0.0, "mark": 0.57}}},
                           **status})):
        with open(os.path.join(run, name), "w", encoding="utf-8") as f:
            json.dump(body, f)
    return run


def board(run):
    """What polymarket_board's pass leaves: a quoted market, unquoted ones, one new, one ending, one to come."""
    base = {"cat": "FIN", "since": NOW - 90 * 86400, "ends": None, "pool": 50.0, "why": "company numbers: not approved"}
    os.makedirs(os.path.join(run, "fair"), exist_ok=True)
    with open(os.path.join(run, "fair", "board.json"), "w", encoding="utf-8") as f:
        json.dump({"generated_at": iso(NOW - 600), "sports": 33000, "markets": {
            DEM: {**base, "q": "Winning party 2028", "cat": "POL", "why": "", "ends": NOW + 86400},
            "kpic-nvda-q4rev-2099-03-01-gt1": {**base, "q": "NVIDIA </script> revenue", "est": 4.0, "usd": 50.0, "since": NOW - 3600},
            "stsc-suez-2099-02-01-a": {**base, "q": "Ships through Suez", "cat": "GEO", "why": "no match on Kalshi"},
            "skistc-vail-2099-01-31-90in": {**base, "q": "Vail", "cat": "CLI", "why": "", "est": 1.2, "usd": 30.0}},
            "upcoming": {"tc-nyc-2099-01-03-a": {"q": "High in New York", "cat": "CLI", "starts": NOW + 5 * 3600, "period": "day_of", "pool": 75.0,
                                                 "why": "daily weather: not looked at yet"}}}, f)


class Page(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.addCleanup(pf.use_pairs, {}, {})


class Build(Page):
    def test_every_window_adds_up_to_the_bots_own_totals(self):
        m = D.build(sample(self.root), NOW)
        got = {k: tuple(round(sum(r[f] for r in w["markets"].values()), 2) for f in ("rew", "pnl", "fills")) for k, w in m["windows"].items()}
        self.assertEqual(got, {"today": (5.0, -3.0, 1), "yday": (9.5, 2.0, 1), "7d": (14.5, -1.0, 2), "all": (14.5, -1.0, 2)})
        self.assertEqual([(d["d"], d["rew"], d["pnl"], d["paid"], d["live"]) for d in m["days"]],
                         [("2099-01-01", 9.5, 2.0, 2.25, False), ("2099-01-02", 5.0, -3.0, None, True)])
        self.assertEqual(m["windows"]["all"]["curve"][-1][1:], [14.5, -1.0])

    def test_only_a_days_last_row_keeps_its_markets(self):
        run = sample(self.root)
        put(run, "pnl_2099-01-02.jsonl", {"ts": iso(MIDNIGHT + 1), "day": "2099-01-01", "rewards": 9.4, "pnl": 2.0, "markets": {SKI: [8.4, 1.5]}})       # late to the file
        got = D.read_pnl(run)
        self.assertEqual({d: [("markets" in r, r["rewards"]) for r in rows] for d, rows in got.items()},
                         {"2099-01-01": [(False, 4.0), (False, 9.0), (False, 9.4), (True, 9.5)], "2099-01-02": [(True, 5.0)]})

    def test_a_fill_against_what_came_after(self):
        dem, ski = D.build(sample(self.root), NOW)["fills"]           # newest first
        self.assertEqual((dem["side"], dem["m5"], dem["m30"], dem["now"], dem["edge"]), ("ask", -0.02, 0.03, 0.03, 0.01))
        self.assertEqual((ski["m5"], ski["m30"], ski["now"], ski["edge"]), (None, None, 0.02, 0.02))

    def test_when_a_pass_last_finished(self):
        run = sample(self.root)
        self.assertEqual(D.build(run, NOW)["health"]["at"], NOW - 20)                    # not updated_at: that moves when a pass fails
        self.assertEqual(D.live_strip(self.root, NOW)["at"], NOW - 20)
        self.assertEqual(D.last_pass({"last_pass": None, "updated_at": iso(NOW)}), None)
        self.assertEqual(D.last_pass({"updated_at": iso(NOW)}), NOW)                     # a status from before the field

    def test_events_the_bot_added_have_their_own_type(self):
        run, slug = sample(self.root), "oscw-2099-03-14-a"
        put(run, "fills_2099-01-02.jsonl", {"ts": iso(NOW - 600), "slug": slug, "side": "bid", "qty": 5, "price": 0.4, "fair": 0.4, "rebate": 0.0})
        self.assertEqual(D.build(run, NOW)["names"][slug][1], "other")
        os.makedirs(os.path.join(run, "fair"))
        with open(os.path.join(run, "fair", "pairs.json"), "w", encoding="utf-8") as f:
            json.dump({"pairs": {slug: {"event": "KXOSCARACTO-99", "ticker": "KXOSCARACTO-99-A", "me": True, "dir": 1, "bets": [], "dark": []}}}, f)
        self.assertEqual(D.build(run, NOW)["names"][slug][1], "auto")
        self.assertIn("auto", D.FAMILIES)

    def test_what_is_not_quoted_is_new_and_is_coming(self):
        run = sample(self.root)
        self.assertEqual(D.build(run, NOW)["board"], {})             # before the first pass
        board(run)
        m = D.build(run, NOW)
        b = m["board"]
        self.assertEqual([(r["q"], r["est"], r["why"]) for r in b["unquoted"]["rows"]],
                         [("NVIDIA </script> revenue", 4.0, "company numbers: not approved"), ("Vail", 1.2, "limit:budget"), ("Ships through Suez", 0.0, "no match on Kalshi")])
        self.assertEqual(([r["q"] for r in b["new"]], [r["kind"] for r in b["upcoming"]], [(r["kind"], r["live"]) for r in b["ends"]]),
                         (["NVIDIA </script> revenue"], ["Daily temperature"], [("Elections", 3.0)]))
        self.assertEqual((b["quoted"], b["markets"]), (1, 4))
        self.assertNotIn("NVIDIA </script>", D.render(m))

    def test_the_strip_carries_no_account_figure(self):
        sample(self.root)
        got = D.live_strip(self.root, NOW)
        self.assertEqual((got["quoted"], got["of"], got["orders"], got["used"], got["budget"]), (2, 2, 3, 61.0, 1000))
        self.assertNotIn("account", got)

    def test_live_once_it_has_run_else_paper(self):
        self.assertEqual(os.path.basename(D.pick(self.root, None)), "paper")
        sample(self.root)
        self.assertEqual(os.path.basename(D.pick(self.root, None)), "live")
        self.assertEqual(os.path.basename(D.pick(self.root, "paper")), "paper")

    def test_a_run_with_nothing_in_it(self):
        m = D.build(os.path.join(self.root, "live"), NOW)
        self.assertEqual((m["fills"], m["days"], m["windows"]["all"]["markets"]), ([], [], {}))
        D.render(m)


class Render(Page):
    def test_a_title_cannot_end_the_script(self):
        page = D.render(D.build(sample(self.root), NOW))
        self.assertNotIn("Alta </script>", page)
        self.assertNotIn("/*__", page)

    def test_a_marker_gone_from_the_kalshi_page_leaves_the_last_page_up(self):
        sample(self.root)
        out = os.path.join(self.root, D.PAGE)
        self.assertEqual(D.main(["--root", self.root]), 0)
        with open(out, encoding="utf-8") as f:
            was = f.read()
        with mock.patch.object(D, "cut", side_effect=ValueError("no marker")), self.assertRaises(ValueError):
            D.main(["--root", self.root])
        with open(out, encoding="utf-8") as f:
            self.assertEqual(f.read(), was)
        self.assertRaises(ValueError, D.cut, "abc", "a", "z")

    @unittest.skipUnless(K.browser(), "no Chrome or Edge")
    def test_it_draws_in_a_browser(self):
        real = D.build

        def full(run, now=None):
            return real(run, NOW)
        for name, prep in (("full", lambda: board(sample(self.root, night=3))), ("empty", lambda: shutil.rmtree(os.path.join(self.root, "live")))):
            prep()
            with mock.patch.object(D, "build", full):
                D.main(["--root", self.root])
            url = pathlib.Path(self.root, D.PAGE).as_uri()
            for view, w, h in K.VIEWS:
                marks, bad, _ = K.check_view(K.browser(), url, view, name, w, h, self.root)
                self.assertEqual((bad, marks["sections"]), ([], 13), (name, view))


if __name__ == "__main__":
    unittest.main()
