"""--twin-block / --twin-skip tests for pvd_wave_tune.py (temp list, stubbed touches and Kalshi positions;
no network). Jack 2026-12-06: "KXPRESSTATE-NC-28-R should quote even though its sibling has fills" -- NC-D
short 300 held NC-R's bid at 0, NC-R paced $0.35 on its ask alone and the pace-off took it off."""
import imm_test_sandbox  # never the live run-logs, however the tests run: BEFORE any KL import
imm_test_sandbox.install()
import importlib.util
import io
import json
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
D, R = "KXPRESSTATE-NC-28-D", "KXPRESSTATE-NC-28-R"
D2, R2 = "KXPRESSTATE-NV-28-D", "KXPRESSTATE-NV-28-R"
PS = "2026-12-05T23:10:48Z"


def load():
    spec = importlib.util.spec_from_file_location("pvd_wave_tune_twin_t", os.path.join(HERE, "pvd_wave_tune.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def entry(**kw):
    e = {"bid_max": 45, "ask_min": 46, "size": 300, "stop": "2099-01-01T00:00:00Z", "period_start": PS,
         "follow_book": True}
    e.update(kw)
    return e


class TwinTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pvdtune_twin_")
        self.lst = os.path.join(self.d, "list.json")
        self.markets = {D: entry(), R: entry(), D2: entry(), R2: entry()}
        self.touch = {D: (61.0, 63.0, 0.0), R: (37.0, 38.0, 0.0), D2: (64.0, 66.0, 0.0), R2: (33.0, 35.0, 0.0)}
        self.pos = {D: -300.0, D2: -300.0}
        self.fake = types.ModuleType("kalshi_reads")
        self.fake.kalshi_get_all = lambda path, params=None, items_key=None: [
            {"ticker": t, "position_fp": str(v)} for t, v in self.pos.items()]
        self._old = sys.modules.get("kalshi_reads")
        sys.modules["kalshi_reads"] = self.fake

    def tearDown(self):
        if self._old is None:
            sys.modules.pop("kalshi_reads", None)
        else:
            sys.modules["kalshi_reads"] = self._old

    def run_tune(self, extra=()):
        with open(self.lst, "w") as fh:
            json.dump({"markets": self.markets}, fh)
        mod = load()
        mod.LIST, mod.LOCK = self.lst, os.path.join(self.d, "scan.lock")
        mod.read_touches = lambda ts_: (dict(self.touch), 0)
        old, sys.argv = sys.argv, ["x", "--series", "KXPRESSTATE", "--since", "2026-11-13T17:30:00Z", "--write",
                                   "--twin-block", "200", *extra]
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                self.assertEqual(mod.main(), 0)
        finally:
            sys.argv = old
        with open(self.lst) as fh:
            L = json.load(fh)["markets"]
        self.markets = L
        return L, buf.getvalue()

    def test_the_twin_block_holds_the_side_that_adds_to_the_twins_bet(self):
        L, _out = self.run_tune()
        # D short 300 (a NO bet on D): R's bid, the same bet, rests 0; its ask rests the size
        self.assertEqual(L[R]["bid_size"], 0)
        self.assertNotIn("ask_size", L[R])
        self.assertEqual(L[R]["cheap_sides"], ["bid_size"])
        self.assertIn("(cap: twin D short 300)", L[R]["cheap"])
        self.assertEqual(L[R2]["bid_size"], 0)
        # the leg that holds is not blocked by its twin's empty position
        self.assertNotIn("bid_size", L[D])
        self.assertNotIn("cheap_sides", L[D])
        # long on the twin: the ask
        self.pos = {D: 300.0}
        self.setUp_keep()
        L, _out = self.run_tune()
        self.assertEqual(L[R]["ask_size"], 0)
        self.assertNotIn("bid_size", L[R])
        # under 200: nothing
        self.pos = {D: -150.0}
        self.setUp_keep()
        L, _out = self.run_tune()
        self.assertNotIn("bid_size", L[R])
        self.assertNotIn("ask_size", L[R])

    def test_it_blocks_a_side_on_the_markets_own_cap_too(self):
        # (TICKER:C:N, Jack 2026-12-26 "Do 2"; every such ask's, ALL.ask:C:N, 12-27): the twin rule goes first
        for cap in (f"{R}:50:120", "ALL.ask:50:120"):
            own = ("--side-cap", cap)
            self.pos = {D: 300.0}
            self.setUp_keep()
            L, _out = self.run_tune(extra=own)
            self.assertEqual(L[R]["ask_size"], 0, cap)
            self.assertIn("(cap: twin D long 300)", L[R]["cheap"])
            self.pos = {}
            self.setUp_keep()
            L, _out = self.run_tune(extra=own)
            self.assertEqual(L[R]["ask_size"], 120, cap)

    def setUp_keep(self):
        # a fresh list, the positions as set
        pos = self.pos
        self.markets = {D: entry(), R: entry(), D2: entry(), R2: entry()}
        self.fake.kalshi_get_all = lambda path, params=None, items_key=None: [
            {"ticker": t, "position_fp": str(v)} for t, v in pos.items()]

    def test_a_skipped_market_quotes_both_sides_and_a_blocked_bid_comes_back(self):
        # as on the live list 12/06: the twin block's 0 stands from an earlier run
        L, _out = self.run_tune()
        self.assertEqual(L[R]["bid_size"], 0)
        L, out = self.run_tune(extra=("--twin-skip", R))
        self.assertNotIn("bid_size", L[R])                  # the size again, both sides
        self.assertNotIn("ask_size", L[R])
        self.assertNotIn("cheap_sides", L[R])
        self.assertIn(f"twin skip ({R}): 1 market(s) quote both sides though their twin holds 200+ ({R})", out)
        # only the market named: its neighbour in the same series stays blocked
        self.assertEqual(L[R2]["bid_size"], 0)
        self.assertIn("(cap: twin D short 300)", L[R2]["cheap"])

    def test_skip_by_series(self):
        L, out = self.run_tune(extra=("--twin-skip", "KXPRESSTATE"))
        for t in (D, R, D2, R2):
            self.assertNotIn("bid_size", L[t], t)
            self.assertNotIn("ask_size", L[t], t)
        self.assertIn(f"twin skip (KXPRESSTATE): 2 market(s) quote both sides though their twin holds 200+ "
                      f"({R}, {R2})", out)

    def test_the_skip_frees_only_the_market_named_not_its_twin(self):
        # R long 300 (a YES bet on R): D's bid is the opposite bet, D's ask (sell D YES) the same one
        self.pos = {R: 300.0}
        self.setUp_keep()
        L, out = self.run_tune(extra=("--twin-skip", R))
        self.assertEqual(L[D]["ask_size"], 0)
        self.assertIn("(cap: twin R long 300)", L[D]["cheap"])
        self.assertIn(f"twin skip ({R}): 0 market(s) quote both sides", out)

    def test_at_500_a_leg_under_500_leaves_its_twin_quoting_normally(self):
        # Jack 2026-12-06: "raise threshold that once one leg holds 500+ contracts, the other leg stops quoting
        # the side that adds to the same bet but otherwise can quote normally. this should be a general rule"
        self.pos = {D: -300.0, D2: -499.0}
        self.setUp_keep()
        L, _out = self.run_tune()                                   # at 200: both R bids held
        self.assertEqual((L[R]["bid_size"], L[R2]["bid_size"]), (0, 0))
        L, _out = self.run_tune(extra=("--twin-block", "500"))      # the same list at 500: both come back
        for t in (R, R2):
            self.assertNotIn("bid_size", L[t], t)
            self.assertNotIn("ask_size", L[t], t)
            self.assertNotIn("cheap_sides", L[t], t)
        self.pos = {D: -500.0, D2: 600.0}
        self.setUp_keep()
        L, _out = self.run_tune(extra=("--twin-block", "500"))
        self.assertEqual(L[R]["bid_size"], 0)                       # 500 short: R's bid (the same bet) held
        self.assertNotIn("ask_size", L[R])                          # its other side quotes normally
        self.assertIn("(cap: twin D short 500)", L[R]["cheap"])
        self.assertEqual(L[R2]["ask_size"], 0)                      # 600 long: R's ask held
        self.assertNotIn("bid_size", L[R2])

    def test_a_side_held_for_a_new_reason_gets_its_note_restated(self):
        # Jack 2026-12-06: "fix the stale twin note too" -- at the 500 block AL-D's ask stayed 0 under the 90c+
        # side cap, and its note still said "cap: twin R long 200"
        self.touch[R] = (93.0, 94.0, 0.0)                           # R's bid ties up 93c a contract
        cap = ("--side-cap", "ALL:90.01:0")
        L, _out = self.run_tune(extra=cap)                          # at 200: the twin holds R's bid
        self.assertEqual(L[R]["bid_size"], 0)
        self.assertIn("bid 0 (cap: twin D short 300)", L[R]["cheap"])
        L, out = self.run_tune(extra=cap + ("--twin-block", "500"))  # at 500: the side cap holds it, same 0
        self.assertEqual((L[R]["bid_size"], L[R]["cheap_sides"]), (0, ["bid_size"]))
        self.assertNotIn("twin", L[R]["cheap"])
        self.assertIn("bid 0 (cap: 93c a contract)", L[R]["cheap"])
        self.assertIn("1 cheap-side note(s) re-stated (a side held at the same size for a new reason)", out)
        # the same reason on a moved touch: the note stands (a side cap's c a contract is not re-stated)
        note = L[R]["cheap"]
        self.touch[R] = (92.0, 93.0, 0.0)
        L, out = self.run_tune(extra=cap + ("--twin-block", "500"))
        self.assertEqual(L[R]["cheap"], note)
        self.assertNotIn("re-stated", out)
        # the twin's position moves: the twin text is re-stated
        self.pos = {D: -650.0, D2: -300.0}
        self.fake.kalshi_get_all = lambda path, params=None, items_key=None: [
            {"ticker": t, "position_fp": str(v)} for t, v in self.pos.items()]
        self.touch[R] = (37.0, 38.0, 0.0)
        L, _out = self.run_tune(extra=("--twin-block", "500"))
        self.assertIn("bid 0 (cap: twin D short 650)", L[R]["cheap"])
        self.pos[D] = -700.0
        L, out = self.run_tune(extra=("--twin-block", "500"))
        self.assertIn("bid 0 (cap: twin D short 700)", L[R]["cheap"])
        self.assertIn("1 cheap-side note(s) re-stated", out)

    def test_a_held_side_with_no_note_gets_one(self):
        # ME-28-R on 12/07: bid 0 under the twin block (D short 1,883), "cheap" missing
        self.markets[R] = entry(bid_size=0, cheap_sides=["bid_size"])
        self.pos = {D: -1883.0}
        self.setUp_keep()
        self.markets[R] = entry(bid_size=0, cheap_sides=["bid_size"])
        L, out = self.run_tune(extra=("--twin-block", "500"))
        self.assertIn("bid 0 (cap: twin D short 1883)", L[R]["cheap"])
        self.assertIn("1 cheap-side note(s) re-stated", out)
        L, out = self.run_tune(extra=("--twin-block", "500"))      # then it stands
        self.assertNotIn("re-stated", out)

    def test_no_skip_no_line_and_a_failed_position_read_blocks_nothing(self):
        _L, out = self.run_tune()
        self.assertNotIn("twin skip", out)

        def boom(*a, **k):
            raise OSError("down")
        self.fake.kalshi_get_all = boom
        self.markets = {D: entry(), R: entry(), D2: entry(), R2: entry()}
        L, out = self.run_tune(extra=("--twin-skip", R))
        self.assertIn("twin block: position read failed", out)
        self.assertNotIn("bid_size", L[R2])
        self.assertIn(f"twin skip ({R}): 0 market(s)", out)


if __name__ == "__main__":
    unittest.main()
