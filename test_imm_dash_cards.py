"""imm_dash_cards: the dashboard's capital map and open-decisions cards."""
import imm_test_sandbox  # never the live run-logs
imm_test_sandbox.install()
import json
import os
import shutil
import tempfile
import unittest
from datetime import date
from unittest import mock

import imm_dash_cards as C

ROWS = [{"key": "imm_pays", "label": "IMM: a program pays the market now", "markets": 3, "contracts": 30, "cost": 50.0, "value": 60.0},
        {"key": "imm_none", "label": "IMM: no program now or ahead", "markets": 2, "contracts": 20, "cost": 45.0, "value": 40.0},
        {"key": "weather", "label": "Weather bots", "markets": 0, "contracts": 0, "cost": 0.0, "value": 0.0}]
MAP = {"d": "2026-12-28", "asof": "2026-12-28T12:00:10Z", "rows": ROWS, "value": 100.0, "gap": 0.02, "cash": 7.0,
       "released": 1.0, "account_value": 108.0,
       "idle_families": [{"family": f"F{i}", "markets": 1, "cost": 1.0, "value": 9.0 - i} for i in range(5)]}


class Rv:
    """What the cards read of imm_review."""

    def __init__(self, root):
        self.BALANCE_CSV = os.path.join(root, "portfolio_daily", "balance_history.csv")
        self.root, self.maps, self.states = root, 0, 0
        self.state = {}

    def ledger_path(self):
        return os.path.join(self.root, "ledger.jsonl")

    def capital_map(self, d):
        self.maps += 1
        return dict(MAP, d=d)

    def ledger_state(self):
        self.states += 1
        return self.state

    # the scoreboard's reads
    taxes = briefs = 0
    brief = {"as_of": "2026-12-28", "multiple": 1.5}

    def incidents_path(self):
        return os.path.join(self.root, "moat", "incidents.json")

    def northstar_path(self):
        return os.path.join(self.root, "moat", "northstar.json")

    def tax_split(self, day, days):
        self.taxes += 1
        return {"days": days, "days_read": days, "tax": 0.5, "tax_ex": 0.4, "rew_day": 100.0, "pnl_day": -50.0,
                "incident_usd": -70.0, "to": day.isoformat(), "incidents": {"n": 2, "rows": [
                    {"id": "INC-1", "title": "A made-up burst", "status": "ruled", "usd": -60.0},
                    {"id": "INC-3", "title": "A made-up re-mark", "status": "open", "usd": -10.0}]}}

    def firm_brief(self, day):
        self.briefs += 1
        return dict(self.brief, asked=day.isoformat()) if self.brief else {}

    fams = 0
    fam = {"days": 7, "fams": [{"family": "A", "pnl": -3.0}], "edge": []}

    def family_brief(self, day):
        self.fams += 1
        return dict(self.fam, to=day.isoformat()) if self.fam else {}

    # what is inside a family, and whether each incident's rule held
    sers = rules = 0
    RULES_SINCE_MIN_CTS, RULES_SINCE_RECUR_USD, RULES_SINCE_RECUR_X = 1000.0, 250.0, 0.5
    ser = {"days": 7, "long_days": 28, "days_read": 7, "long_days_read": 27, "missing": ["2026-12-01"], "fams": {"A": {
        "by": "series", "n": 3, "other": {"n": 1, "pnl": -1.0, "rew": 0.5, "pnl_long": -2.0, "rew_long": 1.0},
        "sum": {"pnl": -3.0, "rew": 4.5, "net": 1.5, "tax": 0.6667, "pnl_long": -9.0, "rew_long": 9.0, "net_long": 0.0,
                "tax_long": 1.0},
        "rows": [{"name": "KXA", "pnl": -4.0, "pnl_new": -1.0, "pnl_carry": -3.0, "rew": 3.0, "net": -1.0, "tax": 1.3333,
                  "cts": 40, "pnl_long": -8.0, "rew_long": 6.0, "net_long": -2.0, "tax_long": 1.3333},
                 {"name": "KXB", "pnl": 2.0, "pnl_new": 2.0, "pnl_carry": 0.0, "rew": 1.0, "net": 3.0, "tax": -2.0,
                  "cts": 5, "pnl_long": 1.0, "rew_long": 2.0, "net_long": 3.0, "tax_long": -0.5}]}}}
    rule_rows = [{"id": "INC-1", "title": "A made-up burst", "rule_live": "2026-12-10", "from": "2026-12-11",
                  "verdict": "held", "test": None, "next_test": None,
                  "then": {"new": -90.0, "cts": 2000, "rew": 5.0, "days": 2, "worst": -80.0, "worst_day": "2026-12-08", "c": -4.5},
                  "since": {"new": -6.0, "cts": 3000, "rew": 40.0, "days": 17, "worst": -9.0, "worst_day": "2026-12-20", "c": -0.2}},
                 {"id": "INC-2", "title": "T" * 300, "rule_live": "2026-12-20", "verdict": "untested", "test": "waiting",
                  "next_test": "2027-01-05", "then": {"c": -9.0},
                  "since": {"new": 0.0, "cts": 10, "rew": 0.0, "days": 7, "worst": 0.0, "worst_day": None, "c": 0.0}}]

    def family_series(self, day):
        self.sers += 1
        return dict(self.ser, to=day.isoformat())

    def rules_since(self, day):
        self.rules += 1
        return {"to": day.isoformat(), "n": len(self.rule_rows), "rows": self.rule_rows}


class Cards(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.dash = os.path.join(self.root, "dashboard")
        os.makedirs(os.path.join(self.root, "portfolio_daily"))
        self.rv = Rv(self.root)
        self.said = []

    def snap(self, d):
        with open(os.path.join(self.root, "portfolio_daily", f"pf_snapshot_{d}.json"), "w") as f:
            f.write("{}")

    def ledger(self, text="x\n"):
        with open(self.rv.ledger_path(), "a") as f:
            f.write(text)

    def cards(self):
        return C.cards(self.dash, rv=self.rv, say=self.said.append)

    def test_the_capital_card_keeps_the_rows_that_hold_something(self):
        card = C.capital_card(MAP)
        self.assertEqual([r["key"] for r in card["rows"]], ["imm_pays", "imm_none"])
        self.assertEqual(card["rows"][0], {"key": "imm_pays", "label": ROWS[0]["label"], "markets": 3, "cost": 50.0, "value": 60.0})
        self.assertEqual([x["family"] for x in card["idle"]], ["F0", "F1", "F2"])
        self.assertEqual((card["d"], card["value"], card["gap"]), ("2026-12-28", 100.0, 0.02))
        for bad in (None, {}, {"off": True, "rows": ROWS}, {"error": "x", "rows": ROWS}, {"rows": []}):
            self.assertIsNone(C.capital_card(bad), bad)

    def test_the_decisions_card_counts_what_waits_and_puts_p1_first(self):
        st = {"R-1": {"id": "R-1", "status": "proposed", "severity": "P2", "title": "two"},
              "R-2": {"id": "R-2", "status": "proposed", "severity": "P1", "title": "one " + "x" * 300},
              "R-3": {"id": "R-3", "status": "shipped", "severity": "P1", "title": "done"},
              "R-4": {"id": "R-4", "status": "proposed", "title": "no severity"},
              "R-5": {"id": "R-5", "status": "proposed", "severity": "P1", "title": "newer one"},
              "R-6": {"id": "R-6", "status": "open", "severity": "P1", "title": "not a decision"}}
        card = C.decisions_card(st)
        self.assertEqual((card["n"], card["p1"]), (4, 2))
        self.assertEqual([r["id"] for r in card["top"]], ["R-5", "R-2", "R-1"])
        self.assertEqual(len(card["top"][1]["title"]), C.TITLE_CHARS)
        self.assertEqual(C.decisions_card({}), {"n": 0, "p1": 0, "top": []})

    def test_each_card_is_read_again_only_when_what_it_reads_changed(self):
        self.snap("2026-12-27")
        self.ledger()
        self.rv.state = {"R-1": {"id": "R-1", "status": "proposed", "severity": "P1", "title": "t"}}
        got = self.cards()
        self.assertEqual((got["capital"]["d"], got["decisions"]["n"]), ("2026-12-27", 1))
        self.cards()
        self.cards()
        self.assertEqual((self.rv.maps, self.rv.states), (1, 1))
        self.snap("2026-12-28")                          # the next morning's snapshot
        self.assertEqual(self.cards()["capital"]["d"], "2026-12-28")
        self.assertEqual((self.rv.maps, self.rv.states), (2, 1))
        self.rv.state = {}
        self.ledger("a decision\n")
        self.assertEqual(self.cards()["decisions"]["n"], 0)
        self.assertEqual((self.rv.maps, self.rv.states), (2, 2))
        with open(os.path.join(self.dash, "cache", C.CACHE_NAME)) as f:
            self.assertEqual(json.load(f)["capital"]["d"], "2026-12-28")

    def test_a_card_that_cannot_be_read_keeps_the_last_one_and_says_why(self):
        self.snap("2026-12-27")
        self.ledger()
        self.cards()
        self.snap("2026-12-28")
        self.ledger("more\n")
        with mock.patch.object(self.rv, "capital_map", side_effect=OSError("list gone")), \
                mock.patch.object(self.rv, "ledger_state", side_effect=ValueError("bad line")):
            got = self.cards()
        self.assertEqual(got["capital"]["d"], "2026-12-27")
        self.assertEqual(got["decisions"], {"n": 0, "p1": 0, "top": []})
        self.assertTrue(any("no capital card: OSError: list gone" in s for s in self.said), self.said)
        self.assertTrue(any("no decisions card: ValueError: bad line" in s for s in self.said), self.said)
        with mock.patch.object(self.rv, "capital_map", return_value={"error": "unread"}):
            self.assertEqual(self.cards()["capital"]["d"], "2026-12-27")       # a map that did not read
        self.assertTrue(any("the map did not read; keeping 2026-12-27" in s for s in self.said), self.said)

    def test_no_snapshot_no_ledger_and_the_switch(self):
        got = self.cards()
        self.assertEqual(got, {"capital": None, "decisions": None})
        self.assertTrue(any("no decisions card" in s for s in self.said))
        self.snap("2026-12-28")
        self.ledger()
        with mock.patch.dict(os.environ, {"IMM_DASH_CARDS": "0"}):
            self.assertEqual(self.cards(), {"capital": None, "decisions": None})
        self.assertEqual(self.rv.maps, 0)

    def test_the_newest_snapshot(self):
        d = os.path.join(self.root, "portfolio_daily")
        self.assertIsNone(C.newest_snapshot(d))
        for day in ("2026-12-09", "2026-12-28", "2026-12-10"):
            self.snap(day)
        open(os.path.join(d, "pf_snapshot_2026-12-30.json.bak"), "w").close()
        self.assertEqual(C.newest_snapshot(d), "2026-12-28")


class Scoreboard(unittest.TestCase):
    """Jack 2026-12-28: "Build all", to the metrics the page lacked."""
    NOW = 1798473600.0                                   # 2026-12-28 11:00 ET

    def setUp(self):
        self.top = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.top, True)
        self.root = os.path.join(self.top, "incentive-mm")        # the bot's folder; run-logs/risk sits beside it
        self.dash = os.path.join(self.root, "dashboard")
        for d in (self.dash, os.path.join(self.root, "portfolio_daily"), os.path.join(self.root, "moat"),
                  os.path.join(self.top, "risk")):
            os.makedirs(d)
        self.rv = Rv(self.root)
        self.said = []

    def put(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def board(self, **kw):
        return C.scoreboard(self.dash, rv=self.rv, say=self.said.append, now=self.NOW, **kw)

    def test_paid_is_the_calibrations_windows_shortest_first(self):
        w = lambda n, paid: {"days": n, "from": "a", "to": "b", "paid": paid, "est": 10.0, "n_paid": 1, "n_est": 2,
                             "ratio": paid / 10.0, "series": {"KXA": {}}, "events_paid_less": []}
        card = C.paid_card({"ledger_through": "2026-12-28", "generated_at": "t", "recent": w(28, 11.0),
                            "recent_short": [w(7, 9.0), w(1, 12.0), {"days": 3}]})
        self.assertEqual([x["days"] for x in card["wins"]], [1, 7, 28])
        self.assertEqual(card["wins"][2], {"days": 28, "from": "a", "to": "b", "paid": 11.0, "est": 10.0, "n_paid": 1,
                                           "n_est": 2, "ratio": 1.1})          # no by-series lists on the page
        self.assertEqual((card["through"], card["at"]), ("2026-12-28", "t"))
        self.assertEqual([x["days"] for x in C.paid_card({"recent": w(28, 1.0)})["wins"]], [28])   # before the first new pull
        for bad in (None, {}, {"recent": None}, {"recent": {"days": 28}}):
            self.assertIsNone(C.paid_card(bad), bad)

    def test_the_series_paid_furthest_from_the_estimate_each_way(self):
        """Jack 2026-12-28: "1-5", to "the 102% is one number over 594 series"."""
        s = lambda paid, est, n=1: {"paid": paid, "est": est, "n_paid": n, "n_est": n + 1}
        series = {"KXA": s(50.0, 80.0), "KXB": s(0.0, 12.5), "KXC": s(9.0, 10.0), "KXD": s(40.0, 20.0, 4),
                  "KXE": s(7.0, 0.0), "KXF": s(3.0, 3.0), "KXG": {"paid": None, "est": 1.0}, "KXH": "junk"}
        got = C.paid_gaps(series, rows=2, least=5.0)
        self.assertEqual((got["n"], got["within"]), (6, 2))                      # C and F are within $5
        self.assertEqual(got["less"], [{"series": "KXA", "paid": 50.0, "est": 80.0, "gap": -30.0, "n_paid": 1, "n_est": 2},
                                       {"series": "KXB", "paid": 0.0, "est": 12.5, "gap": -12.5, "n_paid": 1, "n_est": 2}])
        self.assertEqual([(r["series"], r["gap"]) for r in got["more"]], [("KXD", 20.0), ("KXE", 7.0)])
        self.assertEqual(C.paid_gaps({"KXC": s(9.0, 10.0)}), {"n": 1, "less": [], "more": [], "within": 1})
        for bad in (None, {}, [], {"KXG": {"paid": None, "est": 1.0}}):
            self.assertIsNone(C.paid_gaps(bad), bad)
        card = C.paid_card({"recent": {"days": 28, "paid": 2.0, "est": 1.0, "ratio": 2.0, "series": series}})
        self.assertEqual((card["gaps"]["days"], card["gaps"]["n"], card["gaps"]["less"][0]["series"]), (28, 6, "KXA"))
        self.assertNotIn("gaps", C.paid_card({"recent": {"days": 28, "paid": 2.0, "est": 1.0, "ratio": 2.0}}))

    def test_the_tax_line_both_ways(self):
        tx = self.rv.tax_split(date(2026, 12, 27), 7)
        card = C.tax_card({28: dict(tx, days=28, tax=0.45), 7: tx, 3: {"days_read": 0}, 5: {"error": "x"}}, "2026-12-27")
        self.assertEqual(card["to"], "2026-12-27")
        self.assertEqual(card["wins"][0], {"days": 7, "days_read": 7, "tax": 0.5, "tax_ex": 0.4, "rew_day": 100.0,
                                           "pnl_day": -50.0, "incidents": 2, "incident_usd": -70.0})
        self.assertEqual([w["days"] for w in card["wins"]], [7, 28])
        self.assertIsNone(C.tax_card({7: {"days_read": 0}}, "2026-12-27"))

    def line(self, t, value=11.9):
        return json.dumps({"t": t, "ts": "iso", "limits": {
            "2_resting_ratio": {"warn": 28.0, "trip": 34.0, "value": value, "resting_usd": 1190.0, "account_usd": 100.0,
                                "state": "ok", "orders": 3},
            "5_name_bids": {"warn": 155000.0, "trip": 175000.0, "value": 9.0, "key": "ABCD", "state": "ok", "top": []}}})

    def test_the_risk_daemons_newest_reading(self):
        risk = os.path.join(self.top, "risk")
        self.assertIsNone(C.limits_card(risk, self.NOW))
        self.put(os.path.join(risk, "shadow_2026-12-27.jsonl"), self.line(self.NOW - 90000, 5.0) + "\n")
        self.put(os.path.join(risk, "shadow_2026-12-28.jsonl"),
                 self.line(self.NOW - 90, 10.0) + "\n" + self.line(self.NOW - 30) + "\n" + '{"t": 17984736')   # mid-write
        got = C.limits_card(risk, self.NOW)
        self.assertEqual(got, {"ts": round(self.NOW - 30),
                               "resting": {"value": 11.9, "warn": 28.0, "trip": 34.0, "resting_usd": 1190.0,
                                           "account_usd": 100.0, "state": "ok"},
                               "name": {"value": 9.0, "warn": 155000.0, "trip": 175000.0, "key": "ABCD", "state": "ok"}})
        self.assertIsNone(C.limits_card(risk, self.NOW + C.LIMITS_MAX_AGE_S))       # a daemon that stopped: no stale line
        # the account itself (limit 1): a drop is the baseline less the account, so a gain reads negative there
        row = json.loads(self.line(self.NOW - 10))
        row["limits"]["1_account_drop"] = {"warn": 2000.0, "trip": 3000.0, "value": -150.25, "state": "ok", "account_usd": 1000.0,
                                           "cash_usd": 100.0, "positions_usd": 900.0, "baseline_usd": 849.75, "roll": "2026-12-28"}
        self.put(os.path.join(risk, "shadow_2026-12-28.jsonl"), json.dumps(row) + "\n")
        self.assertEqual(C.limits_card(risk, self.NOW, tail=20_000)["account"],
                         {"usd": 1000.0, "cash": 100.0, "positions": 900.0, "chg": 150.25, "roll": "2026-12-28", "state": "ok"})
        row["limits"]["1_account_drop"] = {"state": "blind", "why": "deposits / withdrawals unread", "value": None,
                                           "value_usd": 1000.0}
        self.put(os.path.join(risk, "shadow_2026-12-28.jsonl"), json.dumps(row) + "\n")
        self.assertNotIn("account", C.limits_card(risk, self.NOW))                # no account figure it stands behind
        self.put(os.path.join(risk, "shadow_2026-12-29.jsonl"), '{"t": %r, "limits": {}}\n' % self.NOW)
        self.assertIsNone(C.limits_card(risk, self.NOW))

    def test_which_sections_were_opened(self):
        self.assertIsNone(C.opens_card(self.dash, self.NOW))
        self.put(os.path.join(self.dash, "serve.log"), "\n".join([
            "2026-12-20 10:00:00Z open me@example.com health",                 # over 7 days back
            "2026-12-27 10:00:00Z seen me@example.com build=1 got=2 first=3",
            "2026-12-27 10:00:05Z open me@example.com health",
            "2026-12-28 09:00:00Z 200 GET /imm_dashboard.html 127.0.0.1 0.04 MB",
            "2026-12-28 09:00:01Z seen 127.0.0.1 build=2 got=2",
            "2026-12-28 09:00:02Z open 127.0.0.1 health",
            "2026-12-28 09:00:03Z open 127.0.0.1 drivers",
            "2026-12-28 09:00:04Z light copy 1798473357: first screen 42 KB gzip"]) + "\n")
        self.assertEqual(C.opens_card(self.dash, self.NOW),
                         {"days": 7, "pages": 2, "by": {"health": 2, "drivers": 1}, "first": "2026-12-27", "whole": True})
        self.assertEqual(C.opens_card(self.dash, self.NOW, days=1)["by"], {"health": 1, "drivers": 1})

    def test_each_line_is_read_again_only_when_what_it_reads_changed(self):
        self.put(os.path.join(self.root, C.CALIB_NAME), json.dumps(
            {"ledger_through": "2026-12-28", "recent": {"days": 28, "paid": 2.0, "est": 1.0, "ratio": 2.0}}))
        self.put(os.path.join(self.top, "risk", "shadow_2026-12-28.jsonl"), self.line(self.NOW - 5) + "\n")
        self.put(self.rv.BALANCE_CSV, "date\n")
        got = self.board()
        self.assertEqual(sorted(got), ["fam", "firm", "limits", "opens", "paid", "tax"])
        self.assertEqual({k: v for k, v in got["fam"].items() if k != "series"},
                         {"days": 7, "fams": [{"family": "A", "pnl": -3.0}], "edge": [], "to": "2026-12-27"})
        # inside the family: what the page draws, and no more (it works out new fills, net and the tax)
        se = got["fam"]["series"]
        self.assertEqual((se["to"], se["days"], se["long_days"], se["long_days_read"]), ("2026-12-27", 7, 28, 27))
        self.assertEqual(se["fams"]["A"]["rows"][0], {"name": "KXA", "pnl": -4.0, "pnl_carry": -3.0, "rew": 3.0, "cts": 40,
                                                      "pnl_long": -8.0, "rew_long": 6.0})
        self.assertEqual((se["fams"]["A"]["by"], se["fams"]["A"]["n"], se["fams"]["A"]["other"]["n"],
                          se["fams"]["A"]["sum"]["tax_long"]), ("series", 3, 1, 1.0))
        # whether each incident's rule held, beside what it cost in the tax's longest window
        ru = got["tax"]["rules"]
        self.assertEqual((ru["to"], ru["days"], ru["n_rules"], ru["n_cost"], ru["usd"]), ("2026-12-27", 28, 2, 2, -70.0))
        self.assertEqual((ru["held"], ru["recurred"], ru["untested"], ru["open"]), (1, 0, 1, 1))
        self.assertEqual(ru["bars"], {"cts": 1000.0, "usd": 250.0, "x": 0.5})
        self.assertEqual(ru["rows"][0], {"id": "INC-1", "title": "A made-up burst", "verdict": "held", "rule_live": "2026-12-10",
                                         "test": None, "next_test": None, "new": -6.0, "cts": 3000, "c": -0.2, "days": 17,
                                         "worst": -9.0, "worst_day": "2026-12-20", "c_then": -4.5, "usd": -60.0})
        self.assertEqual((len(ru["rows"][1]["title"]), ru["rows"][1]["next_test"], ru["rows"][1]["usd"]),
                         (C.TITLE_CHARS, "2027-01-05", None))
        self.assertEqual(ru["rows"][2], {"id": "INC-3", "title": "A made-up re-mark", "verdict": "open", "rule_live": None,
                                         "usd": -10.0})                               # tagged, no rule yet
        self.assertEqual(got["paid"]["wins"][0]["ratio"], 2.0)
        self.assertEqual((got["tax"]["to"], [w["days"] for w in got["tax"]["wins"]]), ("2026-12-27", [7, 28]))
        self.assertEqual(got["firm"], {"as_of": "2026-12-28", "multiple": 1.5, "asked": "2026-12-28"})
        self.assertEqual(got["limits"]["resting"]["value"], 11.9)
        self.assertIsNone(got["opens"])                                         # no serve.log in this folder
        self.board(), self.board()
        self.assertEqual((self.rv.taxes, self.rv.briefs, self.rv.fams), (2, 1, 1))   # 7 and 28 days once; the firm, the families once
        self.put(self.rv.incidents_path(), "{}")                                # an incident tagged
        self.board()
        self.assertEqual((self.rv.taxes, self.rv.briefs), (4, 1))
        self.put(self.rv.BALANCE_CSV, "date\n2026-12-28\n")                     # the morning's row
        self.board()
        self.assertEqual((self.rv.taxes, self.rv.briefs), (4, 2))
        self.assertEqual(self.rv.fams, 1)                                       # neither file is the families'
        self.put(os.path.join(self.root, "moat", C.FAMILY_DAILY), "day,family\n")   # the review's morning write
        self.assertEqual(self.board()["fam"]["to"], "2026-12-27")
        self.assertEqual(self.rv.fams, 2)
        C.scoreboard(self.dash, rv=self.rv, say=self.said.append, now=self.NOW + 86400)   # the next ET day
        self.assertEqual((self.rv.taxes, self.rv.briefs, self.rv.fams), (6, 3, 3))
        self.assertEqual((self.rv.rules, self.rv.sers), (3, 3))                 # once with each tax and family read
        self.assertEqual(self.said, [])

    def test_the_rules_and_the_series_fail_or_switch_off_alone(self):
        self.put(self.rv.BALANCE_CSV, "date\n")
        with mock.patch.object(self.rv, "rules_since", side_effect=OSError("archive gone")), \
                mock.patch.object(self.rv, "family_series", side_effect=KeyError("m")):
            got = self.board()
        self.assertEqual(([w["days"] for w in got["tax"]["wins"]], got["fam"]["fams"]), ([7, 28], [{"family": "A", "pnl": -3.0}]))
        self.assertNotIn("rules", got["tax"])
        self.assertNotIn("series", got["fam"])
        self.assertTrue(any("no rules-held lines: OSError: archive gone" in s for s in self.said), self.said)
        self.assertTrue(any("no series under the family lines: KeyError: 'm'" in s for s in self.said), self.said)
        with mock.patch.dict(os.environ, {"IMM_DASH_RULES": "0", "IMM_DASH_FAM_SERIES": "0"}):
            got = self.board()                                                  # a switch is read at once, not tomorrow
            self.assertEqual((self.rv.rules, self.rv.sers), (0, 0))
            self.assertNotIn("rules", got["tax"])
            self.assertNotIn("series", got["fam"])
        got = self.board()
        self.assertEqual((self.rv.rules, self.rv.sers, got["tax"]["rules"]["held"], sorted(got["fam"]["series"]["fams"])),
                         (1, 1, 1, ["A"]))

    def test_the_rules_card_and_the_series_card_alone(self):
        self.assertIsNone(C.rules_card({}, {}))
        self.assertIsNone(C.rules_card({"rows": []}, {"incidents": {"rows": []}}))
        only = C.rules_card({}, {"days": 28, "incident_usd": -5.0, "incidents": {"n": 1, "rows": [
            {"id": "INC-9", "title": "x", "status": "ruled", "rule_live": "2026-12-01", "usd": -5.0}]}})
        self.assertEqual((only["n_rules"], only["rows"][0]["verdict"], only["bars"]),      # ruled, and the review read no rule
                         (0, "not read", {"cts": None, "usd": None, "x": None}))
        self.assertIsNone(C.series_card({}))
        self.assertIsNone(C.series_card({"fams": {}}))
        self.assertEqual(C.series_card({"fams": {"A": {"by": "event", "n": 0, "rows": []}, "B": "x"}})["fams"],
                         {"A": {"by": "event", "n": 0, "other": None, "sum": None, "rows": []}})

    def test_the_first_cards_and_the_scoreboard_share_one_cache_file(self):
        self.put(os.path.join(self.root, "portfolio_daily", "pf_snapshot_2026-12-28.json"), "{}")
        self.put(self.rv.ledger_path(), "x\n")
        self.put(self.rv.BALANCE_CSV, "date\n")
        for _ in range(2):
            self.board()
            C.cards(self.dash, rv=self.rv, say=self.said.append)
        self.assertEqual((self.rv.taxes, self.rv.briefs, self.rv.maps, self.rv.states), (2, 1, 1, 1))
        with open(os.path.join(self.dash, "cache", C.CACHE_NAME)) as f:
            self.assertEqual(sorted(k for k in json.load(f) if k != "paths"), ["capital", "decisions", "fam", "firm", "tax"])

    def test_a_line_that_cannot_be_read_keeps_the_last_and_the_rest_go_out(self):
        self.put(self.rv.BALANCE_CSV, "date\n")
        self.board()
        self.put(self.rv.incidents_path(), "{}")
        self.put(self.rv.BALANCE_CSV, "date\nx\n")
        self.put(os.path.join(self.root, C.CALIB_NAME), "[1, 2")                 # half-written
        self.put(os.path.join(self.root, "moat", C.FAMILY_DAILY), "day,family\n")
        with mock.patch.object(self.rv, "tax_split", side_effect=OSError("archive gone")), \
                mock.patch.object(self.rv, "family_brief", side_effect=KeyError("day")), \
                mock.patch.object(self.rv, "firm_brief", side_effect=ValueError("bad row")):
            got = self.board()
        self.assertEqual((got["tax"]["to"], got["firm"]["multiple"], got["paid"]), ("2026-12-27", 1.5, None))
        self.assertEqual(got["fam"]["fams"], [{"family": "A", "pnl": -3.0}])     # the last good read
        self.assertTrue(any("no family lines: KeyError: 'day'" in s for s in self.said), self.said)
        self.rv.fam = {}                                                         # the file there, no row in it
        self.put(os.path.join(self.root, "moat", C.FAMILY_DAILY), "day,family\n\n")
        self.assertEqual(self.board()["fam"]["fams"], [{"family": "A", "pnl": -3.0}])
        self.assertTrue(any("no row in the review's family file; keeping the last" in s for s in self.said), self.said)
        self.assertTrue(any("no tax line: OSError: archive gone" in s for s in self.said), self.said)
        self.assertTrue(any("no firm line: ValueError: bad row" in s for s in self.said), self.said)
        self.rv.brief = {}                                                       # no balance rows at all
        self.put(self.rv.BALANCE_CSV, "date\nx\ny\n")
        self.assertEqual(self.board()["firm"]["multiple"], 1.5)
        self.assertTrue(any("no balance rows; keeping the last" in s for s in self.said), self.said)

    def test_the_switches(self):
        self.put(self.rv.BALANCE_CSV, "date\n")
        none = {"paid": None, "tax": None, "firm": None, "limits": None, "opens": None, "fam": None}
        for env in ({"IMM_DASH_SCOREBOARD": "0"}, {"IMM_DASH_CARDS": "0"}):
            with mock.patch.dict(os.environ, env):
                self.assertEqual(self.board(), none)
        self.assertEqual((self.rv.taxes, self.rv.briefs), (0, 0))

    def test_the_et_day(self):
        self.assertEqual(C.et_today(self.NOW), "2026-12-28")
        self.assertEqual(C.et_today(1798434000.0), "2026-12-28")                 # 00:00 ET
        self.assertEqual(C.et_today(1798433999.0), "2026-12-27")



if __name__ == "__main__":
    unittest.main()
