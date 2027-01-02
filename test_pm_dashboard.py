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
import polymarket_last_trades as L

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
        self.assertEqual(got, {"today": (5.0, -3.0, 1), "yday": (9.5, 2.0, 1), "7d": (14.5, -1.0, 2), "all": (14.5, -1.0, 2)})      # no last trade is known: all at our marks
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

    def split(self, run, k="today"):
        """slug -> (new fills, carry by price, carry by settling, what brings it back to our marks)."""
        m = D.build(run, NOW)["windows"][k]["markets"]
        return {s: (round(r["pnl"] - r.get("cr", 0) - r.get("cs", 0), 2), r.get("cr", 0), r.get("cs", 0), r.get("gap", 0)) for s, r in m.items()}

    def last_rows(self, run, ski, dem=(1.0, -1.5, 0.675, 0.60)):
        put(run, "pnl_2099-01-02.jsonl", {"ts": iso(NOW - 30), "day": "2099-01-02", "rewards": 5.0, "pnl": -3.0, "markets": {SKI: list(ski), DEM: list(dem)}})

    def test_the_bridge_tells_new_fills_from_what_was_held(self):
        run = sample(self.root)                                      # 50 held overnight at 0.428 (the P&L says so), 0.408 now; 20 sold today
        self.assertEqual({s: v[:3] for s, v in self.split(run).items()}, {SKI: (0.0, -1.0, 0), DEM: (-2.0, 0, 0)})
        self.assertEqual({s: v[:3] for s, v in self.split(run, "all").items()}, {SKI: (0.5, 0, 0), DEM: (-1.5, 0, 0)})

    def test_carry_runs_to_what_a_market_settled_at(self):
        run = sample(self.root)
        put(run, "settled_2099-01-02.jsonl", {"ts": iso(NOW - 900), "slug": SKI, "pos": 50, "yes": 1.0, "realized": 30.1})
        self.last_rows(run, (4.0, 30.1, 0.9, 0.9))                   # the mark of before it settled is not its price
        self.assertEqual(self.split(run)[SKI], (0.0, 0, 28.6, 0))
        self.assertEqual(D.build(run, NOW)["windows"]["today"]["markets"][SKI]["real"], 30.0)      # the 10c rebate was the day before

    def test_a_position_closed_in_the_window_carries_to_the_price_it_left_at(self):
        run = sample(self.root)
        put(run, "fills_2099-01-02.jsonl", {"ts": iso(NOW - 900), "slug": SKI, "side": "ask", "qty": 50, "price": 0.45, "fair": 0.45, "rebate": 0.0})
        self.last_rows(run, (4.0, 2.6, 0.47, 0.5))
        self.assertEqual(self.split(run)[SKI], (0.0, 1.1, 0, 0))     # where the market went after is in no figure

    def figures(self, run):
        m = D.build(run, NOW)
        return m, {k: tuple(round(sum(r.get(f, 0) for r in w["markets"].values()), 2) for f in ("pnl", "gap", "wait")) for k, w in m["windows"].items()}

    def test_the_pnl_is_at_the_last_trade_with_our_marks_beside(self):
        run = sample(self.root)
        self.last_rows(run, (4.0, 0.5, 0.408, 0.50))                 # 50 x 9.2c over our mark; 20 short, 7.5c under it
        m, got = self.figures(run)
        self.assertEqual(got, {"today": (-1.5, -1.5, 1), "yday": (2.0, 0, 1), "7d": (5.1, -6.1, 0), "all": (5.1, -6.1, 0)})      # no price for ski at the close of 01-01
        with open(os.path.join(run, L.OUT), "w", encoding="utf-8") as f:
            json.dump({"2099-01-01": {SKI: 0.44}}, f)
        m, got = self.figures(run)
        self.assertEqual(got, {"today": (2.5, -5.5, 0), "yday": (2.6, -0.6, 0), "7d": (5.1, -6.1, 0), "all": (5.1, -6.1, 0)})
        self.assertEqual([(d["pnl"], d["gap"], d["wait"]) for d in m["days"]], [(2.6, -0.6, 0), (2.5, -5.5, 0)])
        self.assertEqual(self.split(run)[SKI], (0.0, 3.0, 0, -4.0))  # carry from last trade to last trade
        for k, w in m["windows"].items():                            # every line starts at nothing and ends on its window's figure
            self.assertEqual((w["curve"][0][1:], round(w["curve"][-1][2], 2)), ([0.0, 0.0], got[k][0]), k)

    def test_the_line_keeps_the_shape_of_our_marks_between_known_last_trades(self):
        pnl = {"2099-01-01": [{"t": MIDNIGHT - 300, "rewards": 1.0, "pnl": 4.0}, {"t": MIDNIGHT - 200, "rewards": 1.0, "pnl": 1.0, "gap": 2.0},
                              {"t": MIDNIGHT - 100, "rewards": 1.0, "pnl": 7.0}, {"t": MIDNIGHT, "rewards": 1.0, "pnl": 1.0, "gap": 4.0}]}
        got = D.curve(pnl, ["2099-01-01"], 5.0)
        self.assertEqual([p[2] for p in got[2:]], [3.0, 10.0, 5.0])
        self.assertEqual(got[0][1:], [0.0, 0.0])

    def test_realized_is_against_the_average_cost(self):
        fill = lambda t, side, qty, px, rebate=0.0: {"t": t, "slug": "a", "side": side, "qty": qty, "px": px, "rebate": rebate}
        b = D.Book([fill(1, "bid", 10, 0.40), fill(2, "bid", 30, 0.60, 0.1), fill(3, "ask", 20, 0.65), fill(4, "ask", 50, 0.50)], [{"t": 5, "slug": "a", "yes": 0.0}])
        self.assertEqual([(round(b.to(t).real["a"], 4), round(b.pos["a"], 4), round(b.avg["a"], 4)) for t in range(1, 5)],
                         [(0.0, 10, 0.4), (0.1, 40, 0.55), (2.1, 20, 0.55), (1.1, -30, 0.5)])
        self.assertEqual((round(b.to(5).real["a"], 4), b.pos["a"], round(b.cash["a"], 4)), (16.1, 0, 16.1))      # flat: realized is the cash

    def test_an_open_position_carries_its_last_trade(self):
        run = sample(self.root)
        self.last_rows(run, (4.0, 0.5, 0.408, 0.50))
        self.assertEqual(D.build(run, NOW)["bot"]["positions"][SKI]["last"], 0.5)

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
            if name == "full":
                dom = K.dump_dom(K.browser(), url, 1400, 1000, os.path.join(self.root, "profile"))
                self.assertIn("2 markets at the mid-price: last trade still loading", dom)
                self.assertIn("new fills −$2.00, carry re-marked −$1.00", dom)


class LastTrades(Page):
    DAYS = {"2099-01-01": (MIDNIGHT, ["a", "b"]), "2099-01-02": (MIDNIGHT + 86400, ["a", "c"])}

    def tape(self, *rows):
        """(seconds from the first close, market, price) as the tape writes them: Eastern time."""
        return [b"Transaction Time,Symbol,Last Price,Last Quantity"] + [
            f"{datetime.fromtimestamp(MIDNIGHT + t, D.ET).isoformat(timespec='milliseconds')},{s},{px},1".encode() for t, s, px in rows]

    def test_the_last_one_before_each_close(self):
        files = {"2099-01-02": self.tape((-9000, "a", 0.2), (-60, "b", 0.3), (-5, "other", 0.9), (-1, "a", 0.25), (5, "a", 0.5), (9, "c", 0.6)),
                 "2099-01-03": self.tape((80000, "c", 0.7), (86500, "a", 0.9))}
        self.assertEqual(L.from_tape(self.DAYS, "2099-01-02", files.get), {"2099-01-01": {"a": 0.25, "b": 0.3}, "2099-01-02": {"a": 0.5, "c": 0.7}})
        del files["2099-01-03"]                                      # not posted yet: that day is not answered from half a tape
        self.assertEqual(L.from_tape(self.DAYS, "2099-01-02", files.get), {"2099-01-01": {"a": 0.25, "b": 0.3}})

    def test_a_book_answers_only_for_a_market_quiet_since(self):
        at = {"a": (MIDNIGHT + 60, "0.5"), "b": (MIDNIGHT - 60, "0.3"), "c": None}
        client = mock.Mock(book=lambda s: {"stats": {"lastTradeSetTime": iso(at[s][0]), "lastTradePx": {"value": at[s][1]}} if at[s] else {}})
        self.assertEqual(L.from_books(self.DAYS, client, 0), {"2099-01-01": {"b": 0.3}, "2099-01-02": {"a": 0.5}})

    def test_it_asks_for_what_the_page_lacks_and_keeps_it(self):
        run = sample(self.root)
        need, first = L.wanted(run, {})
        self.assertEqual((need, first), ({"2099-01-01": (MIDNIGHT + 5, [SKI])}, "2099-01-02"))       # bought at 18:00 ET: the next trade day's tape
        with mock.patch.object(L, "from_tape", return_value={"2099-01-01": {SKI: 0.44}}), mock.patch.object(L, "from_books") as books:
            self.assertEqual(L.main(["--run", run]), 0)
        books.assert_not_called()
        self.assertEqual(pf.read_json(os.path.join(run, L.OUT)), {"2099-01-01": {SKI: 0.44}})
        self.assertEqual(L.wanted(run, pf.read_json(os.path.join(run, L.OUT)))[0], {})


if __name__ == "__main__":
    unittest.main()
