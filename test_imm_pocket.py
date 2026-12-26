#!/usr/bin/env python3
"""Unit tests for imm_pocket.py's refresh explanation (Jack 2026-10-22: "When
I ask for refresh, always give me an explanation of the days performance"),
and imm_pocket_publish.py's outcome (Jack 2026-12-26: "Yes", to "Should I fix
the script so a refused publish shows as a failure?"). No Claude run.

Run: python -m unittest test_imm_pocket
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_pocket as ip                                              # noqa: E402
import imm_pocket_publish as pub                                     # noqa: E402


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


class TestDark(unittest.TestCase):
    """P3 of the hand-intervention study (2026-12-03): "every dark market says
    why", on the dashboard and on Pocket -- the dashboard's D.dark, compacted."""

    @staticmethod
    def group(code, deliberate, n, est, k=5, fix=None):
        return {"code": code, "label": code.replace("_", " "),
                "fix": fix or ("none" if deliberate else "your call"), "deliberate": deliberate,
                "n": n, "n_look": 0, "est_per_day": est, "pool_per_day": est * 3,
                "markets": [{"ticker": f"KX{code.upper()}-{i}", "why": f"why {i}",
                             "est_per_day": round(est / (i + 2), 2), "pool_per_day": 1.0} for i in range(k)]}

    def model(self):
        # by design first in the input: the compaction puts the ones that need a decision first
        groups = [self.group(f"by_design_{i}", True, 10 + i, 50.0 - i) for i in range(11)]
        groups += [self.group("no_room", False, 157, 1.86, fix="your call: the event cap"),
                   self.group("want_zero", False, 2, 1.32, k=2, fix="see its guard_skips and log")]
        return {"dark": {"at": "2026-12-03T16:13:17+00:00", "snapshot": "2026-12-03T16:02:17.024342+00:00",
                         "cycle_newest": "2026-12-03T16:12:34Z", "minutes": 30.0, "n_screened": 4769,
                         "n_dark": 2814, "n_look": 1, "look_usd": 1.0, "by_reason": groups}}

    def test_the_reasons_that_need_a_decision_first_then_the_biggest_by_design(self):
        dk = ip.dark(self.model())
        codes = [g["code"] for g in dk["groups"]]
        self.assertEqual(codes[:4], ["no_room", "want_zero", "by_design_0", "by_design_1"])
        self.assertEqual(len(codes), ip.DARK_GROUPS)
        # 13 reasons, 10 listed: the other 3 summed (reasons, markets, $/day)
        self.assertEqual(dk["more"], [3, 18 + 19 + 20, round(42.0 + 41.0 + 40.0, 2)])
        g = dk["groups"][0]
        self.assertEqual((g["label"], g["fix"], g["deliberate"], g["n"], g["est"]),
                         ("no room", "your call: the event cap", False, 157, 1.86))
        self.assertEqual(len(g["top"]), ip.DARK_TOP)
        self.assertEqual(g["top"][0], ["KXNO_ROOM-0", 0.93, "why 0"])
        self.assertEqual(len(dk["groups"][1]["top"]), 2)                      # fewer than DARK_TOP kept
        # times as epoch seconds (the page reads no ISO strings)
        self.assertEqual(dk["snap"], int(datetime(2026, 12, 3, 16, 2, 17, tzinfo=timezone.utc).timestamp()))
        self.assertEqual(dk["cycle"], int(datetime(2026, 12, 3, 16, 12, 34, tzinfo=timezone.utc).timestamp()))
        self.assertEqual((dk["n_dark"], dk["n_screened"], dk["n_look"]), (2814, 4769, 1))

    def test_every_reason_that_needs_a_decision_is_listed_however_many(self):
        D = self.model()
        D["dark"]["by_reason"] += [self.group(f"need_{i}", False, 1, 0.5) for i in range(12)]
        dk = ip.dark(D)
        self.assertEqual(sum(1 for g in dk["groups"] if not g["deliberate"]), 14)
        self.assertEqual(len(dk["groups"]), 14)                                # past DARK_GROUPS: no by-design row
        self.assertEqual(dk["more"][0], 11)                                    # every by-design reason summed

    def test_the_summary_line_names_what_needs_a_decision(self):
        self.assertEqual(ip.dark_line(ip.dark(self.model())),
                         "dark: 2,814 of the 4,769 markets screened rest nothing for 30+ min; 1 worth a look; "
                         "needs a look: no room 157 ($1.86/day; your call: the event cap), "
                         "want zero 2 ($1.32/day; see its guard_skips and log)")

    def test_an_older_build_counts_worth_a_look_from_its_kept_markets(self):
        D = self.model()
        del D["dark"]["n_look"]
        D["dark"]["by_reason"][-2]["markets"][0]["est_per_day"] = 2.5        # no_room's biggest: $2.50/day
        self.assertEqual(ip.dark(D)["n_look"], 1)

    def test_no_section_and_a_failed_build(self):
        self.assertIsNone(ip.dark({}))
        self.assertIsNone(ip.dark_line(None))
        dk = ip.dark({"dark": None, "dark_err": "OSError: no snapshot"})
        self.assertEqual(dk, {"err": "OSError: no snapshot"})
        self.assertEqual(ip.dark_line(dk), "dark markets n/a (OSError: no snapshot)")


# The Artifact tool's own words, 12/26.
PUBLISHED = f"Published C:/d/imm_pocket.html at {pub.URL} (Version 17)\n\nStored: contract 0.2.67"
NOT_VIEWED = ("You hadn't viewed the live version of this artifact, so the publish was refused. That version is below "
              "and now counts as viewed: merge your edits onto it so no published content is lost, then publish again")
RESENT = ("Publish refused \u2014 nothing was merged or published: this is the identical content already refused "
          "against the newer version 1795924958-5444, resent unchanged.")


def call(i, action="publish", name="Artifact"):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": i, "name": name, "input": {"action": action, "url": pub.URL}}]}}


def res(i, text, err=None):
    return {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": i, "is_error": err, "content": [{"type": "text", "text": text}]}]}}


def said(text, cost=0.174):
    return {"type": "result", "subtype": "success", "is_error": False, "result": text, "total_cost_usd": cost}


READ = [{"type": "system", "subtype": "init"}, call("r", "read"), res("r", f"[Artifact 1f1d {pub.URL}]")]


def stream(*evs):
    return "\n".join(json.dumps(e) for e in evs) + "\n"


class TestPublishOutcome(unittest.TestCase):

    def test_a_refused_publish_is_not_ok_whatever_the_model_says(self):
        # 12/26 11:15Z: refused twice, the model replied UNCHANGED
        for reply in ("UNCHANGED", "PUBLISHED"):
            status, cost = pub.outcome(stream(*READ, call("a"), res("a", NOT_VIEWED, True),
                                              call("b"), res("b", RESENT, True), said(reply)))
            self.assertTrue(status.startswith("REFUSED: Publish refused"), status)
            self.assertEqual(cost, 0.174)

    def test_an_accepted_publish(self):
        self.assertEqual(pub.outcome(stream(*READ, call("a"), res("a", PUBLISHED), said("PUBLISHED"))),
                         ("PUBLISHED version 17", 0.174))
        # whatever the model replies, after a first refusal or before a needless second try
        got = pub.outcome(stream(*READ, call("a"), res("a", NOT_VIEWED, True), call("b"), res("b", PUBLISHED), said("?")))
        self.assertEqual(got[0], "PUBLISHED version 17")
        got = pub.outcome(stream(*READ, call("a"), res("a", PUBLISHED), call("b"), res("b", RESENT, True), said("FAILED")))
        self.assertEqual(got[0], "PUBLISHED version 17")

    def test_only_an_accepted_publish_of_this_page_counts(self):
        elsewhere = PUBLISHED.replace(pub.URL, "https://claude.ai/artifact/other")
        for i, evs in enumerate((
                [call("a"), res("a", elsewhere)],                            # another page
                [call("a"), res("a", PUBLISHED, True)],                      # marked an error
                [call("a"), res("a", "")],                                   # no words at all
                [call("a", name="Read"), res("a", PUBLISHED)],               # another tool's text
                [call("a", "read"), res("a", PUBLISHED)],                    # a read of the page
                [call("a")])):                                               # no result came back
            status, _ = pub.outcome(stream(*evs, said("PUBLISHED")))
            self.assertFalse(status.startswith("PUBLISHED"), (i, status))

    def test_no_publish_call_gives_the_reply(self):
        s = pub.outcome(stream(said("Failed to authenticate: OAuth session expired", 0)))
        self.assertEqual(s, ("NOT PUBLISHED, no publish result: Failed to authenticate: OAuth session expired", 0.0))
        self.assertIsNone(pub.outcome(""))
        self.assertIsNone(pub.outcome("claude: command failed\n"))

    def run_main(self, stdout, rc=0):
        """main()'s exit code and its log line, for a run that printed stdout."""
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(pub, "LOG_FILE", os.path.join(d, "p.log")), mock.patch.object(pub, "DASH_DIR", d), \
                mock.patch.object(pub, "build", return_value=("Sat Dec 26, 6:05 AM ET", "")), \
                mock.patch.object(pub.subprocess, "run",
                                  return_value=subprocess.CompletedProcess([], rc, stdout, "")) as run:
            code = pub.main([])
            cmd = run.call_args[0][0]
            self.assertEqual(cmd[cmd.index("--output-format") + 1:][:2], ["stream-json", "--verbose"])
            with open(pub.LOG_FILE, encoding="utf-8") as f:
                return code, f.read()

    def test_the_log_and_the_exit_code(self):
        code, line = self.run_main(stream(*READ, call("a"), res("a", RESENT, True), said("UNCHANGED")))
        self.assertEqual(code, 1)
        self.assertIn("FAILED: build Sat Dec 26, 6:05 AM ET -> REFUSED: Publish refused", line)
        code, line = self.run_main(stream(*READ, call("a"), res("a", PUBLISHED), said("PUBLISHED")))
        self.assertEqual(code, 0)
        self.assertIn(" ok: build Sat Dec 26, 6:05 AM ET -> PUBLISHED version 17 (", line)
        code, line = self.run_main("", rc=1)
        self.assertEqual(code, 1)
        self.assertIn("(no reply) exit 1: non-JSON output", line)


if __name__ == "__main__":
    unittest.main()
