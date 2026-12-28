"""imm_dash_cards: the dashboard's capital map and open-decisions cards."""
import imm_test_sandbox  # never the live run-logs
imm_test_sandbox.install()
import json
import os
import shutil
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()
