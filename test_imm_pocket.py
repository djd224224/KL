#!/usr/bin/env python3
"""Unit tests for imm_pocket.py's refresh explanation (Jack 2026-10-22: "When
I ask for refresh, always give me an explanation of the days performance").

Run: python -m unittest test_imm_pocket
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_pocket as ip                                              # noqa: E402


def fam(name, rew, nf, cr, cs, ev=None, fills=3):
    return {"name": name, "rew": rew, "pnl": nf + cr + cs, "net": rew + nf + cr + cs, "nf": nf,
            "cr": cr, "cs": cs, "fills": fills, "ev": ev or []}


class TestExplain(unittest.TestCase):
    def test_the_day_its_split_and_what_moved_it(self):
        data = {"titles": {"KXRAIN-26OCT22": "Rain in NYC on Oct 22?"},
                "ystd": {"rew": 600.0, "pnl": -500.0},
                "windows": {"today": {"tot": {"net": 24.4, "rew": 526.5, "pnl": -502.1, "cr": 61.2,
                                               "cs": -163.2, "fills": 409, "typ": 156.0},
                                      "fams": [fam("Weather & quakes", 11, 15, 0, -147,
                                                   [{"e": "KXRAIN-26OCT22", "net": -124.0}]),
                                               fam("Rotten Tomatoes", 42, -14, 106, 0),
                                               fam("Flat", 0.2, 0, 0, 0)]}}}
        lines = ip.explain(data)
        self.assertEqual(lines[0], "net +$24 vs a typical full day +$156 (7-day mean); yesterday "
                                   "at this time +$100 (rewards $600, trading -$500)")
        self.assertEqual(lines[1], "rewards $526, trading -$502 = new fills -$400 + carry -$102 "
                                   "(marks +$61, settled -$163); 409 fills")
        self.assertEqual(lines[2], "drag: Weather & quakes -$121 (rewards $11, new fills +$15, carry "
                                   "-$147, 3 fills); biggest event Rain in NYC on Oct 22? -$124")
        self.assertTrue(lines[3].startswith("lift: Rotten Tomatoes +$134"))
        self.assertEqual(len(lines), 4)                                # "Flat" moved nothing
        self.assertEqual(ip.explain({"windows": {}}), [])


class TestAccount(unittest.TestCase):
    """Jack 2026-10-29: "Make sure IMM pocket refresh also has the account
    box" -- the dashboard's live account read, else the last 7am email."""

    LIVE = {"since": 1793271602.0, "until": 1793326590.0, "value": 60647.68, "app": 59520.0,
            "profit": 32147.68, "day": 603.39, "resid": -1.97,
            "bots": [["IMM", -206.5, [["trading", -206.5]]], ["Crypto", 688.57, []],
                     ["Weather", 105.13, []], ["Other", 18.16, []]]}

    def test_the_live_read_and_its_line(self):
        a = ip.account({"acct": {"live": self.LIVE, "at": 1793326600.0, "err": None, "email": []}})
        self.assertTrue(a["live"])
        self.assertEqual(a["bots"], {"IMM": -206.5, "Crypto": 688.57, "Weather": 105.13, "Other": 18.16})
        self.assertEqual((a["value"], a["day"], a["at"]), (60647.68, 603.39, 1793326600.0))
        self.assertEqual(ip.account_line(a), "account $60,648, +$603 since Thu 07:00 AM".replace(" 07", " 7")
                         + ": crypto +$689, weather +$105, other +$18, IMM -$206")

    def test_without_a_live_read_the_last_email_day(self):
        em = dict(self.LIVE, date="2026-10-29")
        a = ip.account({"acct": {"live": None, "at": None, "err": "boom", "email": [dict(em, day=1.0), em]}})
        self.assertFalse(a["live"])
        self.assertEqual((a["day"], a["at"]), (603.39, 1793326590.0))
        self.assertIn("(the 7am email's day)", ip.account_line(a))
        self.assertIsNone(ip.account({"acct": {"live": None, "email": []}}))
        self.assertIsNone(ip.account({}))
        self.assertIsNone(ip.account_line(None))



class TestCash(unittest.TestCase):
    """Jack 2026-11-28: "Make sure IMM pocket has cash section too" -- the
    dashboard's Cash section, summed per window as its cashModel sums D.cash."""

    S = 1795000200                     # the window's start, a multiple of the 600 s bucket (as ET midnight is)

    def model(self):
        s, k = self.S, ["buy", "sell", "settle", "reward", "transfer", "collateral"]
        b = 600
        cells = [
            [s // b + 0, 0, 0, -100.0],          # Elections bought, first hour
            [s // b + 1, 1, 0, -40.0],           # Weather bought, first hour
            [s // b + 6, 0, 1, 30.0],            # Elections sold, second hour
            [s // b + 7, 2, 4, 500.0],           # a deposit, second hour
            [s // b + 13, 1, 2, 25.0],           # Weather settled, third hour
            [s // b - 1, 0, 0, -999.0],          # before the window: left out
        ]
        path = [[s - 300, 1000.0], [s + 900, 860.0], [s + 4000, 1390.0], [s + 7300, None],
                [s + 8000, 1415.0], [s + 9000, 1415.0]]
        tied_ev = [["KXA-1", "Event A", "Elections", "imm", 0, 3, 10.0, 200.0, 180.0, 190.0, 250.0],
                   ["KXB-1", "", "Weather bots", "bot", 0, 1, 5.0, 900.0, 950.0, 940.0, 900.0]]
        return {"generated": s + 9000,
                "windows": {"today": {"start": s, "end": s + 9000},
                            "7d": {"start": s - 6 * 86400, "end": s + 9000}},
                "cash": {"b": b, "k": k, "src": ["Elections", "Weather & quakes", "Deposits & transfers"],
                         "grp": ["imm", "imm", "acct"], "cells": cells, "path": path,
                         "reads": [[s + 900, 860.0, "7am"], [s + 8000, 1415.0, "live"]],
                         "shards": {"0": 1400.0, "2": 15.0}, "shards_at": s + 9000, "live_from": s - 86400,
                         "until": s + 9500,
                         "tied": {"at": s + 9000, "tied": 1100.0, "freed": 1130.0, "cost": 1150.0,
                                  "n_ev": 2, "n_mk": 4, "ev": tied_ev, "mk": []}}}

    def test_a_window_is_summed_as_the_dashboard_sums_it(self):
        c = ip.cash(self.model())
        w = c["wins"]["today"]
        self.assertTrue(w["live"])
        self.assertEqual((w["s"], w["e"], w["bin"]), (self.S, self.S + 9500, 3600))  # a live window runs to the newest read
        self.assertEqual(len(w["bins"]), 3)
        self.assertEqual(w["tot"], [-140.0, 30.0, 25.0, 0.0, 500.0, 0.0])          # in CASH_KINDS order
        self.assertEqual((w["c0"], w["c1"], w["gaps"]), (1000.0, 1415.0, 1))
        # each bin: its start, end, the cash at its end, then the kinds
        self.assertEqual(w["bins"][0], [self.S, self.S + 3600, 860.0, -140.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        self.assertEqual(w["bins"][1][2:], [1390.0, 0.0, 30.0, 0.0, 0.0, 500.0, 0.0])
        self.assertEqual(w["bins"][2][2:], [1415.0, 0.0, 0.0, 25.0, 0.0, 0.0, 0.0])
        # the line opens at the window's start and keeps the gap marker
        self.assertEqual(w["line"][0], [self.S, 1000.0])
        self.assertIn([self.S + 7300, None], w["line"])
        self.assertEqual(w["reads"], [[self.S + 900, 860.0]])                    # 7am readings only
        # sources, biggest |net| first
        self.assertEqual([r[0] for r in w["src"]], ["Deposits & transfers", "Elections", "Weather & quakes"])
        self.assertEqual(w["src"][1], ["Elections", "imm", -70.0, -100.0, 30.0, 0.0, 0.0, 0.0, 0.0])
        self.assertIsNone(w["src_rest"])
        # 7 days: 6-hour bins
        self.assertEqual(c["wins"]["7d"]["bin"], 6 * 3600)

    def test_the_cash_tied_up_and_the_reply_line(self):
        c = ip.cash(self.model())
        t = c["tied"]
        self.assertEqual([e["ev"] for e in t["ev"]], ["KXB-1", "KXA-1"])          # biggest tied first
        self.assertEqual((t["tied"], t["freed"], t["n_ev"]), (1100.0, 1130.0, 2))
        self.assertEqual(t["ev"][1], {"ev": "KXA-1", "title": "Event A", "src": "Elections", "grp": "imm", "n": 3,
                                      "tied": 200.0, "freed": 180.0, "val": 190.0, "paid": 250.0})
        self.assertEqual(ip.cash_line(c), "cash $1,415 now, +$415 over the window (from $1,000): bought -$140, "
                                          "sold +$30, settled +$25, deposits & transfers +$500; most: "
                                          "Deposits & transfers +$500, Elections -$70; tied up $1,100 in 2 events "
                                          "(freed at the touch now $1,130)")

    def test_more_sources_than_listed_are_summed_and_no_data_is_none(self):
        D = self.model()
        C = D["cash"]
        C["src"] += [f"Bot {i}" for i in range(14)]
        C["grp"] += ["bot"] * 14
        C["cells"] += [[self.S // 600 + 2, 3 + i, 0, -(i + 1.0)] for i in range(14)]
        w = ip.cash(D)["wins"]["today"]
        self.assertEqual(len(w["src"]), ip.CASH_SRC_TOP)
        n_rest = 3 + 14 - ip.CASH_SRC_TOP
        self.assertEqual(w["src_rest"][0], n_rest)
        listed = sum(r[2] for r in w["src"])
        self.assertAlmostEqual(listed + w["src_rest"][1], sum(w["tot"]), places=6)  # the rest row ties the total
        self.assertIsNone(ip.cash({"generated": 1, "windows": {}}))
        self.assertIsNone(ip.cash({"generated": 1, "windows": {}, "cash": {"path": []}}))
        self.assertIsNone(ip.cash_line(None))

    def test_the_line_is_thinned_but_keeps_its_gaps_and_end(self):
        pts = [[i, float(i)] for i in range(1000)]
        pts[500][1] = None
        out = ip._thin_line(pts, 50)
        self.assertIn([500, None], out)
        self.assertEqual(out[-1], [999, 999.0])
        self.assertLessEqual(len(out), 52)


if __name__ == "__main__":
    unittest.main()
