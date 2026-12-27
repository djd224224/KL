"""pvd_scan.py judges a registry wave's market the way its tune will rest it (Jack
2026-11-11: "should quote larger size if <=5c, otherwise if still under the $1.1 bar
then yes dont quote it"): cheap sides at the wave's --cheap-tiers size, quotable sides
at its own band / cushion / follow-the-book. No network: the reads are stubbed."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

# test_pvd_waves puts stand-ins for incentive_mm / kalshi_reads in sys.modules: import
# the real ones for pvd_scan here, then put the stand-ins back for that module's tests
_stubs = {m: sys.modules.pop(m) for m in ("incentive_mm", "kalshi_reads")
          if m in sys.modules and not getattr(sys.modules[m], "__file__", None)}
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-11-29)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import incentive_mm as imm  # noqa: E402
imm_test_sandbox.install(imm)
import pvd_scan as ps  # noqa: E402
sys.modules.update(_stubs)

T = "KXFOOPRIMARY-28XX-ABC"


def book(yes, no):
    return {"orderbook_fp": {"yes_dollars": [[f"{p / 100:.2f}", str(q)] for p, q in yes],
                             "no_dollars": [[f"{p / 100:.2f}", str(q)] for p, q in no]}}


class _Client:
    def get(self, path, params=None):
        return {"orders": []}


class CheapSideTiers(unittest.TestCase):
    # a long shot: 5,000 bid at 1c, 3,000 offered at 2c (NO bid 98)
    YES, NO = [(1, 5000.0)], [(98, 3000.0)]

    def score(self, pd, **env):
        now = datetime.now(timezone.utc)
        cands = {T: {"start": now - timedelta(hours=1), "end": now + timedelta(hours=24), "pd": pd,
                     "target": 1000.0, "df": 0.5, "extend": False}}
        mk = {"ticker": T, "event_ticker": "KXFOOPRIMARY-28XX", "status": "active",
              "last_price_dollars": None}

        def pget(path, params=None):
            if path == "/markets":
                return {"markets": [mk]}
            return book(self.YES, self.NO)
        knobs = dict(VOTE_CHECK=False, LIVE_SIZE=200, DEAD_SIZE=200, BAR=1.10, SIM_HOURS=0, REPORT=None,
                     BUDGET=1e9, CHEAP_TIERS=[], SERIES_TIERS={}, TIER_SKIP=set(), BAND_LO=3, BAND_HI=97,
                     WAVE_CUSHION=None, WAVE_FOLLOW_BOOK=False)
        knobs.update(env)
        summary = {}
        with mock.patch.multiple(ps, pget=pget, **knobs), mock.patch.object(ps.time, "sleep", lambda s: None), \
                mock.patch.object(ps, "log", lambda *a, **k: None):
            taken = ps.score_and_pick(_Client(), cands, {}, now, summary)
        return taken, summary

    def rates(self):
        y, n = [[p, q] for p, q in self.YES], [[p, q] for p, q in self.NO]
        f = lambda b, a: imm.estimate_reward_share(y, n, [("bid", 1, b), ("ask", 2, a)], 1000.0, 0.5,
                                                   own_in_book=False)[0]
        return f(200, 200), f(2000, 200)

    def test_tier_parse(self):
        with mock.patch.object(ps, "CHEAP_TIERS", [(2.0, 10.0), (5.0, 5.0)]):
            self.assertEqual((ps.tier_mult(1), ps.tier_mult(2), ps.tier_mult(4.9), ps.tier_mult(6)),
                             (10.0, 10.0, 5.0, 1.0))

    def test_a_cheap_side_is_judged_at_the_wave_size(self):
        flat, tier = self.rates()
        self.assertGreater(tier, flat)
        pd = 1.10 / ((flat + tier) / 2)          # 24 h: under the bar at 200, over it at 2,000 on the 1c bid
        wave = dict(BAND_LO=1, BAND_HI=99, WAVE_CUSHION=0, WAVE_FOLLOW_BOOK=True)
        # the old scan: a 1c bid and a 2c ask sit outside 3-97c -- no quotable side at all
        taken, s = self.score(pd)
        self.assertEqual((taken, s["skipped"]["no quotable side"]), ([], 1))
        # the wave's own band, flat 200 a side: under the bar, left out
        taken, s = self.score(pd, **wave)
        self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))
        # ...with its cheap tiers: the 1c bid at 10 x 200 clears it -- listed at the FLAT
        # size (the tune sizes the cheap side), collateral counted at the tier size
        taken, s = self.score(pd, CHEAP_TIERS=[(2.0, 10.0), (5.0, 5.0)], **wave)
        self.assertEqual(len(taken), 1)
        x = taken[0]
        self.assertEqual((x["bs"], x["as_"], x["size"], x["tiered"]), (200, 200, 200, (2000, 200)))
        self.assertAlmostEqual(x["coll"], 2000 * 1 / 100 + 200 * 98 / 100)
        self.assertEqual(s["tiered_taken"], 1)
        # a pinned series takes no tiers: under the bar again
        taken, _s = self.score(pd, CHEAP_TIERS=[(2.0, 10.0)], TIER_SKIP={"KXFOOPRIMARY"}, **wave)
        self.assertEqual(taken, [])
        # still under the bar even at the tier size: left out ("otherwise ... dont quote it")
        taken, s = self.score(pd * flat / tier * 0.9, CHEAP_TIERS=[(2.0, 10.0), (5.0, 5.0)], **wave)
        self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))


class SizeUpToTheBar(CheapSideTiers):
    """Jack 2026-11-18 on the w1113-fxmetals relight's 211 "under bar" strikes: "1.5-3x the
    size" -- judged again at the wave's bank max (the size its tune rests a market that
    can't bank), then up to scan_max_mult x that, and listed with the multiple that clears."""
    WAVE = dict(BAND_LO=1, BAND_HI=99, WAVE_CUSHION=0, WAVE_FOLLOW_BOOK=True, CHEAP_TIERS=[(2.0, 10.0), (5.0, 5.0)])

    def f(self, b, a):
        y, n = [[p, q] for p, q in self.YES], [[p, q] for p, q in self.NO]
        return imm.estimate_reward_share(y, n, [("bid", 1, b), ("ask", 2, a)], 1000.0, 0.5, own_in_book=False)[0]

    def test_the_smallest_quarter_step_of_the_bank_max_that_clears(self):
        # under at the tier size (2,000 / 200) and at the bank max (3,000 / 300), over at x1.5
        self.assertLess(self.f(3750, 375), self.f(4500, 450))
        pd = 1.10 / self.f(4500, 450) * 1.0001
        taken, s = self.score(pd, MAX_MULT=1.0, **self.WAVE)               # off: under the bar
        self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))
        taken, s = self.score(pd, MAX_MULT=2.0, MULT_BASE=300, **self.WAVE)
        self.assertEqual(len(taken), 1)
        x = taken[0]
        self.assertEqual((x["mult"], x["sized"], x["tiered"], x["size"]), (1.5, (4500, 450), None, 200))
        self.assertAlmostEqual(x["coll"], 4500 * 1 / 100 + 450 * 98 / 100)
        self.assertEqual(s["sized_taken"], 1)

    def test_the_bank_max_alone_clears_at_x1(self):
        pd = 1.10 / self.f(3000, 300) * 1.0001
        taken, _s = self.score(pd, MAX_MULT=2.0, MULT_BASE=300, **self.WAVE)
        self.assertEqual((taken[0]["mult"], taken[0]["sized"]), (1.0, (3000, 300)))

    def test_still_under_at_the_cap_is_left_out(self):
        pd = 1.10 / self.f(6000, 600) * 0.95
        taken, s = self.score(pd, MAX_MULT=2.0, MULT_BASE=300, **self.WAVE)
        self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))

    def test_the_multiples_file_never_lowers_and_never_lifts_an_off(self):
        import json
        import os
        import tempfile
        p = os.path.join(tempfile.mkdtemp(prefix="pvdscan_mult_"), "size_mult_w.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"KXA-1": 0, "KXA-2": 3.0}, fh)
        taken = [{"t": "KXA-1", "sized": (1, 1), "mult": 1.5}, {"t": "KXA-2", "sized": (1, 1), "mult": 2.0},
                 {"t": "KXA-3", "sized": (1, 1), "mult": 1.25}, {"t": "KXA-4", "sized": (1, 1), "mult": 1.0},
                 {"t": "KXA-5", "sized": None, "mult": 1.0}]
        with mock.patch.object(ps, "MULT_FILE", p), mock.patch.object(ps, "log", lambda *a, **k: None):
            self.assertEqual(ps.write_multiples(taken), 1)
        with open(p, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"KXA-1": 0, "KXA-2": 3.0, "KXA-3": 1.25})


class TheTunesSizes(SizeUpToTheBar):
    """Jack 2026-11-25: "yes fix the scan" -- the scan judges each side at the size the tune
    rests it: the wave's --side-cap holds a side whose touch ties up C+ c at N, and the cheap
    tiers read the touch to 0.1c (the 28 elec2028 size-ups were modelled with 375-750-lot
    92-99c asks the tune rests at 300, and two 5.1-5.4c bids at the <= 5c tier)."""

    def test_the_touch_to_a_tenth(self):
        ob = {"orderbook_fp": {"yes_dollars": [["0.0300", "50"], ["0.0540", "100"]],
                               "no_dollars": [["0.9310", "20"], ["0.2900", "5"]]}}
        self.assertEqual(ps.touch_costs(ob, 5, 93), (5.4, 93.1))
        # a whole-cent level (0.29 x 100 = 28.999...: still 29); a cent with no raw level
        self.assertEqual(ps.touch_costs(ob, 3, 29), (3.0, 29.0))
        self.assertEqual(ps.touch_costs({}, 7, 92), (7.0, 92.0))
        with mock.patch.object(ps, "CHEAP_TIERS", [(5.0, 15.0), (15.0, 6.75)]):
            self.assertEqual((ps.tier_mult(5), ps.tier_mult(5.4)), (15.0, 6.75))

    def test_a_series_own_tiers_come_first(self):
        # Jack 2026-11-28: KXPRESSTATE "30x <=5c, 20x 5-15c, 10x 15-30c, x1 30+" on top of the
        # wave's 2:15,5:15,7.5:60,15:27,30:6.75 -- the tune's order: the series' list, then the wave's
        st = {("KXPRESSTATE", "bid"): [(5.0, 30.0), (15.0, 20.0), (30.0, 10.0)],
              ("KXPRESSTATE", "ask"): [(5.0, 30.0), (15.0, 20.0), (30.0, 10.0)]}
        wt = [(2.0, 15.0), (5.0, 15.0), (7.5, 60.0), (15.0, 27.0), (30.0, 6.75)]
        with mock.patch.object(ps, "CHEAP_TIERS", wt), mock.patch.object(ps, "SERIES_TIERS", st):
            f = lambda c, s="KXPRESSTATE", sd="bid": ps.tier_mult(c, s, sd)
            self.assertEqual((f(1), f(5), f(5.4), f(7.5), f(15), f(15.1), f(30), f(30.1), f(95)),
                             (30.0, 30.0, 20.0, 20.0, 20.0, 10.0, 10.0, 1.0, 1.0))
            self.assertEqual(f(6, sd="ask"), 20.0)
            # another series, and no series at all: the wave's tiers
            self.assertEqual((f(1, "KXDPRESPRIMARY"), f(6, "KXDPRESPRIMARY"), ps.tier_mult(6)), (15.0, 60.0, 60.0))

    def test_a_series_tier_alone_turns_the_tiers_on(self):
        # no wave tiers, only the series': the 1c bid is judged at x10 and clears, as with
        # CHEAP_TIERS 2:10 (test_a_cheap_side_is_judged_at_the_wave_size)
        flat, tier = self.rates()
        pd = 1.10 / ((flat + tier) / 2)
        wave = dict(BAND_LO=1, BAND_HI=99, WAVE_CUSHION=0, WAVE_FOLLOW_BOOK=True)
        taken, _s = self.score(pd, SERIES_TIERS={("KXFOOPRIMARY", "bid"): [(2.0, 10.0)]}, **wave)
        self.assertEqual((len(taken), taken[0]["tiered"]), (1, (2000, 200)))
        # another series' tier: under the bar
        taken, s = self.score(pd, SERIES_TIERS={("KXBAR", "bid"): [(2.0, 10.0)]}, **wave)
        self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))
        # the series' ask tier does not size its bid
        taken, s = self.score(pd, SERIES_TIERS={("KXFOOPRIMARY", "ask"): [(2.0, 10.0)]}, **wave)
        self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))
        # a pinned series takes none
        taken, _s = self.score(pd, SERIES_TIERS={("KXFOOPRIMARY", "bid"): [(2.0, 10.0)]},
                               TIER_SKIP={"KXFOOPRIMARY"}, **wave)
        self.assertEqual(taken, [])

    def test_cap_for_takes_the_first_cap_that_matches(self):
        with mock.patch.object(ps, "SIDE_CAPS", [("KXJEFF", 0.0, 0), ("ALL", 90.01, 300)]):
            self.assertEqual((ps.cap_for("KXJEFF-27-A", 5), ps.cap_for("KXJEFF-27-A", 95),
                              ps.cap_for("KXR-28-B", 95), ps.cap_for("KXR-28-B", 90),
                              ps.cap_for("KXR-28-B", None)), (0, 0, 300, None, None))

    def test_a_markets_own_cap_goes_first_at_exactly_n(self):
        # TICKER:C:N (Jack 2026-12-26: "Do 2"), wherever it stands among the caps
        for caps in ([("ALL", 90.01, 0), (T, 50.0, 700)], [(T, 50.0, 700), ("ALL", 90.01, 0)]):
            with mock.patch.object(ps, "SIDE_CAPS", caps):
                self.assertEqual((ps.cap_for(T, 98), ps.cap_for(T, 88), ps.cap_for(T, 49), ps.cap_for(T, None),
                                  ps.cap_for("KXFOOPRIMARY-28XX-DEF", 98), ps.cap_for("KXFOOPRIMARY-28XX-DEF", 88)),
                                 (700, 700, None, None, 0, None))
            # at every multiple, a side multiple too (which raises a series' cap)
            pd = 1.10 / self.f(4500, 700) * 1.0001
            taken, _s = self.score(pd, SIDE_CAPS=caps, MAX_MULT=5.0, MULT_BASE=300, **self.WAVE)
            self.assertEqual((taken[0]["mult"], taken[0]["sized"]), (1.5, (4500, 700)))
            taken, _s = self.score(pd, SIDE_CAPS=caps, MAX_MULT=5.0, MULT_BASE=300, SIDE_MULTS={T: (1.5, 1.5)},
                                   **self.WAVE)
            self.assertEqual((taken[0]["mult"], taken[0]["sized"]), (1.0, (4500, 700)))

    def test_one_sides_own_cap_on_every_market(self):
        # ALL.ask:C:N (Jack 2026-12-27: "Remove 10c ask but quote at 300 size and cap at 300 size"): the ask at
        # exactly N, the 90c+ bid on the plain cap, a market's own first
        every, o = ("ALL.ask", 90.01, 300), "KXFOOPRIMARY-28XX-DEF"
        for caps in ([("ALL", 90.01, 0), every, (T, 50.0, 700)], [every, (T, 50.0, 700), ("ALL", 90.01, 0)]):
            with mock.patch.object(ps, "SIDE_CAPS", caps):
                self.assertEqual((ps.cap_for(T, 98, "ask"), ps.cap_for(o, 98, "ask"), ps.cap_for(o, 98, "bid"),
                                  ps.cap_for(o, 88, "ask"), ps.cap_for(o, None, "ask"), ps.own_cap(o, 98, "ask"),
                                  ps.own_cap(o, 98, "bid")), (700, 300, 0, None, None, 300, None))
        with mock.patch.object(ps, "SIDE_CAPS", [("KXFOOPRIMARY.ask", 90.01, 300)]):
            self.assertEqual((ps.cap_for(T, 98, "ask"), ps.cap_for("KXBAR-28-A", 98, "ask")), (300, None))
        # neither the size multiple nor the side multiple moves it
        pd = 1.10 / self.f(4500, 300) * 1.0001
        for sm, want in (({}, 1.5), ({T: (1.5, 1.5)}, 1.0)):
            taken, _s = self.score(pd, SIDE_CAPS=[("ALL", 90.01, 0), every], MAX_MULT=5.0, MULT_BASE=300,
                                   SIDE_MULTS=sm, **self.WAVE)
            self.assertEqual((taken[0]["mult"], taken[0]["sized"]), (want, (4500, 300)))

    def test_the_capped_ask_rests_its_cap_at_every_multiple(self):
        # uncapped, x1.5 clears with the 98c ask at 450 (test_the_smallest_quarter_step...);
        # capped at 300 the 1c bid has to carry it, so it takes a bigger multiple
        pd = 1.10 / self.f(4500, 450) * 1.0001
        taken, _s = self.score(pd, SIDE_CAPS=[("ALL", 90.01, 300)], MAX_MULT=5.0, MULT_BASE=300, **self.WAVE)
        want = next(k / 4 for k in range(4, 21) if self.f(int(round(3000 * k / 4)), 300) * pd >= 1.10)
        x = taken[0]
        self.assertEqual((x["mult"], x["sized"]), (want, (int(round(3000 * want)), 300)))
        self.assertGreater(x["mult"], 1.5)
        self.assertAlmostEqual(x["coll"], x["sized"][0] * 1 / 100 + 300 * 98 / 100)

    def test_a_capped_ask_past_the_scan_max_is_left_out(self):
        pd = 1.10 / self.f(4500, 450) * 1.0001
        taken, s = self.score(pd, SIDE_CAPS=[("ALL", 90.01, 300)], MAX_MULT=1.5, MULT_BASE=300, **self.WAVE)
        self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))

    def test_a_side_capped_at_0_earns_nothing(self):
        pd = 1.10 / self.f(2000, 200) * 2            # clears at the tier size, uncapped
        taken, _s = self.score(pd, **self.WAVE)
        self.assertEqual(len(taken), 1)
        taken, s = self.score(pd, SIDE_CAPS=[("KXFOOPRIMARY", 0.0, 0)], MAX_MULT=5.0, MULT_BASE=300, **self.WAVE)
        # counted "off on purpose", not "under bar": no size changes it (Jack 2026-12-08, "which 43
        # denied?", then "yes fix both": KXJEFFRIESFIRST, capped 0:0, read as a denial)
        self.assertEqual((taken, s["skipped"]["under bar"], s["skipped"]["off on purpose"]), ([], 0, 1))


class RelightCarry(unittest.TestCase):
    """Jack 2026-11-23, ahead of the FX relight of two new December events: "also on relights
    -- size based on where those events ended". A relit market starts at its own multiple; a
    market new to the list at where its series' markets ended last period, by side cost."""
    TIERS = [(2.0, 10.0), (5.0, 5.0)]
    YES, NO = CheapSideTiers.YES, CheapSideTiers.NO
    WAVE = SizeUpToTheBar.WAVE
    f = SizeUpToTheBar.f

    def ended(self, now):
        """KXFOOPRIMARY's last period (ended an hour ago): 1c-side markets at x4 (one pinned,
        one off), 40c-side ones at x2, and an older period at x1 that doesn't count."""
        stop = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        old = (now - timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        L, mults = {}, {}
        for i in range(7):
            L[f"KXFOOPRIMARY-28E1-C{i}"] = {"stop": stop, "anchor_touch": [1.0, 97.0]}
            mults[f"KXFOOPRIMARY-28E1-C{i}"] = 4.0
        L["KXFOOPRIMARY-28E1-C5"]["pinned"] = "stand-down: 200 a side"
        mults["KXFOOPRIMARY-28E1-C6"] = 0.0
        for i in range(3):
            L[f"KXFOOPRIMARY-28E1-M{i}"] = {"stop": stop, "book": "40x45"}
            mults[f"KXFOOPRIMARY-28E1-M{i}"] = 2.0
        for i in range(9):
            L[f"KXFOOPRIMARY-28E0-O{i}"] = {"stop": old, "anchor_touch": [1.0, 97.0]}
        L["KXFOOPRIMARY-28E9-LIVE"] = {"stop": (now + timedelta(hours=9)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                       "anchor_touch": [1.0, 97.0]}
        mults["KXFOOPRIMARY-28E9-LIVE"] = 5.0
        return L, mults

    def test_the_table_is_the_series_last_ended_period(self):
        now = datetime.now(timezone.utc)
        L, mults = self.ended(now)
        with mock.patch.object(ps, "CHEAP_TIERS", self.TIERS):
            tab = ps.relight_carry(L, now, mults)
        row = tab["KXFOOPRIMARY"]
        # 5 at x4 (the pinned one and the off one left out) + 3 at x2; the older period and
        # the still-live entry don't count
        self.assertEqual(row["all"], (4.0, 8))
        self.assertEqual(row["b"], {2.0: (4.0, 5), 100.0: (2.0, 3)})

    def test_where_each_market_starts(self):
        now = datetime.now(timezone.utc)
        L, mults = self.ended(now)
        with mock.patch.object(ps, "CHEAP_TIERS", self.TIERS):
            tab = ps.relight_carry(L, now, mults)
            f = lambda t, cost: ps.carry_for(t, L, mults, tab, cost)[0]
            self.assertEqual(f("KXFOOPRIMARY-28E1-C0", 1), 4.0)         # its own multiple
            self.assertEqual(f("KXFOOPRIMARY-28E1-C6", 1), 1.0)         # off: never carried (stays off)
            self.assertEqual(f("KXFOOPRIMARY-28E0-O0", 1), 1.0)         # relit, ended at x1: x1
            self.assertEqual(f("KXFOOPRIMARY-28E2-NEW", 1.5), 4.0)      # new, a 1c side: its bucket
            self.assertEqual(f("KXFOOPRIMARY-28E2-NEW", 42), 4.0)       # 40c+ bucket has 3 (< 5): series
            self.assertEqual(f("KXBARPRIMARY-28E2-NEW", 1), 1.0)        # no ended period: x1
            tab["KXFOOPRIMARY"]["all"] = (7.5, 8)
            self.assertEqual(f("KXFOOPRIMARY-28E2-NEW", 42), ps.CARRY_MAX)   # never above x5

    def carry_score(self, pd, L, mults, **env):
        import json
        import os
        import tempfile
        p = os.path.join(tempfile.mkdtemp(prefix="pvdscan_carry_"), "size_mult_w.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(mults, fh)
        now = datetime.now(timezone.utc)
        cands = {T: {"start": now - timedelta(hours=1), "end": now + timedelta(hours=24), "pd": pd,
                     "target": 1000.0, "df": 0.5, "extend": False}}
        mk = {"ticker": T, "event_ticker": "KXFOOPRIMARY-28XX", "status": "active", "last_price_dollars": None}
        knobs = dict(VOTE_CHECK=False, LIVE_SIZE=200, DEAD_SIZE=200, BAR=1.10, SIM_HOURS=0, REPORT=None,
                     BUDGET=1e9, TIER_SKIP=set(), CARRY=True, MULT_FILE=p, MULT_BASE=300, MAX_MULT=1.0)
        knobs.update(self.WAVE)
        knobs.update(env)
        summary = {}
        with mock.patch.multiple(ps, pget=lambda path, params=None: ({"markets": [mk]} if path == "/markets"
                                                                     else book(self.YES, self.NO)), **knobs), \
                mock.patch.object(ps.time, "sleep", lambda s: None), mock.patch.object(ps, "log", lambda *a, **k: None):
            taken = ps.score_and_pick(_Client(), cands, L, now, summary)
        return taken, summary

    def test_a_new_market_lists_at_its_series_carry_even_when_x1_clears(self):
        now = datetime.now(timezone.utc)
        L, mults = self.ended(now)
        pd = 1.10 / self.f(200, 200) * 1.5          # clears the bar at the flat 200 a side
        taken, s = self.carry_score(pd, L, mults)
        x = taken[0]
        # the 1c bid at 300 x10 x4, the 2c ask (98c a contract, no tier) at 300 x4
        self.assertEqual((x["mult"], x["sized"]), (4.0, (12000, 1200)))
        self.assertIn("ended", x["carried"])
        self.assertAlmostEqual(x["coll"], 12000 * 1 / 100 + 1200 * 98 / 100)
        self.assertEqual((s["carried_taken"], s["sized_taken"]), (1, 0))
        # ...and off: the flat size, no multiple
        taken, s = self.carry_score(pd, L, mults, CARRY=False)
        self.assertEqual((taken[0]["mult"], taken[0]["sized"], taken[0]["carried"]), (1.0, None, None))

    def test_under_the_bar_at_its_carry_steps_up_to_scan_max_mult(self):
        now = datetime.now(timezone.utc)
        L, mults = self.ended(now)
        tab = {"KXFOOPRIMARY": {"stop": "x", "all": (1.5, 8), "b": {}}}
        pd = 1.10 / self.f(int(3000 * 1.75), int(300 * 1.75)) * 1.0001      # clears at x1.75, not x1.5
        with mock.patch.object(ps, "relight_carry", lambda *_a: tab):
            taken, _s = self.carry_score(pd, L, mults, MAX_MULT=2.0)
            self.assertEqual((taken[0]["mult"], taken[0]["sized"]), (1.75, (5250, 525)))
            taken, s = self.carry_score(pd, L, mults, MAX_MULT=1.0)              # no scan size-up: out
            self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))


class UsdPastTheCap(SizeUpToTheBar):
    """Jack 2026-12-04, the 150 KXDPRESPRIMARY long shots denied at the 12/04 renewal: "democratic
    primaries quote up to $1k per market" -- past the wave's scan_max_mult, quarter steps while the
    market costs at most $X at the touch; still under at $X: left out."""

    def test_past_the_cap_up_to_the_usd(self):
        # under at the cap (x2), clears at x3: 9,000 on the 1c bid + 900 on the 98c-cost ask = $972
        self.assertLess(self.f(8250, 825), self.f(9000, 900))
        pd = 1.10 / self.f(9000, 900) * 1.0001
        taken, s = self.score(pd, MAX_MULT=2.0, MULT_BASE=300, **self.WAVE)            # no $ max: out
        self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))
        taken, s = self.score(pd, MAX_MULT=2.0, MULT_BASE=300, USD_MAX={"KXFOOPRIMARY": 1000.0}, **self.WAVE)
        self.assertEqual(len(taken), 1)
        x = taken[0]
        self.assertEqual((x["mult"], x["sized"], x["usd"], x["size"]), (3.0, (9000, 900), 972.0, 200))
        self.assertEqual((s["usd_sized_taken"], s["sized_taken"]), (1, 0))
        # x3 costs $972: a $900 max stops at x2.75 ($891), still under the bar -- left out
        taken, s = self.score(pd, MAX_MULT=2.0, MULT_BASE=300, USD_MAX={"KXFOOPRIMARY": 900.0}, **self.WAVE)
        self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))
        # another series' $ max does nothing here
        taken, _s = self.score(pd, MAX_MULT=2.0, MULT_BASE=300, USD_MAX={"KXBARPRIMARY": 5000.0}, **self.WAVE)
        self.assertEqual(taken, [])

    def test_inside_the_cap_the_usd_is_not_used(self):
        pd = 1.10 / self.f(4500, 450) * 1.0001                  # clears at x1.5, inside scan_max_mult
        taken, s = self.score(pd, MAX_MULT=2.0, MULT_BASE=300, USD_MAX={"KXFOOPRIMARY": 1000.0}, **self.WAVE)
        self.assertEqual((taken[0]["mult"], taken[0]["usd"], s["usd_sized_taken"], s["sized_taken"]),
                         (1.5, None, 0, 1))

    def test_with_no_scan_max_mult_it_starts_past_x1(self):
        pd = 1.10 / self.f(9000, 900) * 1.0001
        taken, _s = self.score(pd, MAX_MULT=1.0, MULT_BASE=300, USD_MAX={"KXFOOPRIMARY": 1000.0}, **self.WAVE)
        self.assertEqual((taken[0]["mult"], taken[0]["usd"]), (3.0, 972.0))


class TheSidesAtTheirMultiples(SizeUpToTheBar):
    """Jack 2026-12-04, "the scan checks each wave at the size it actually quotes": the tune
    rests a side at its --side-mult-file multiple (a cap's N >= 1 too) and a --cost-mult side as
    if its market's multiple were M, so the bar, the $ max and the collateral count them."""
    FLAT = dict(BAND_LO=1, BAND_HI=99, WAVE_CUSHION=0, WAVE_FOLLOW_BOOK=True)

    def test_a_side_multiple_counts_in_the_bar(self):
        # without: under at the bank max (3,000 / 300), clears at x1.5 (4,500 / 450);
        # both sides x1.5 in the side file: the bank max itself rests 4,500 / 450
        pd = 1.10 / self.f(4500, 450) * 1.0001
        taken, _s = self.score(pd, MAX_MULT=2.0, MULT_BASE=300, **self.WAVE)
        self.assertEqual((taken[0]["mult"], taken[0]["sized"]), (1.5, (4500, 450)))
        taken, _s = self.score(pd, MAX_MULT=2.0, MULT_BASE=300, SIDE_MULTS={T: (1.5, 1.5)}, **self.WAVE)
        x = taken[0]
        self.assertEqual((x["mult"], x["sized"], x["size"], x["bs"], x["as_"]), (1.0, (4500, 450), 200, 200, 200))
        self.assertAlmostEqual(x["coll"], 4500 * 1 / 100 + 450 * 98 / 100)
        # another market's side multiple does nothing here
        taken, _s = self.score(pd, MAX_MULT=2.0, MULT_BASE=300, SIDE_MULTS={"KXFOOPRIMARY-28XX-DEF": (9.0, 9.0)},
                               **self.WAVE)
        self.assertEqual(taken[0]["mult"], 1.5)

    def test_the_usd_max_counts_the_side_multiple(self):
        # x3 at one side multiple = 9,000 / 900 = $972 (UsdPastTheCap); both sides x2: x1.5
        # rests the same $972 -- the multiple halves, the dollars don't
        pd = 1.10 / self.f(9000, 900) * 1.0001
        taken, _s = self.score(pd, MAX_MULT=1.0, MULT_BASE=300, USD_MAX={"KXFOOPRIMARY": 1000.0},
                               SIDE_MULTS={T: (2.0, 2.0)}, **self.WAVE)
        self.assertEqual((taken[0]["mult"], taken[0]["sized"], taken[0]["usd"]), (1.5, (9000, 900), 972.0))
        # at x10 a side the first step (x1.25 = 37,500 / 3,750) already costs $4,050: out
        pd = 1.10 / self.f(30000, 3000) * 1.0001
        taken, s = self.score(pd, MAX_MULT=1.0, MULT_BASE=300, USD_MAX={"KXFOOPRIMARY": 1000.0},
                              SIDE_MULTS={T: (10.0, 10.0)}, **self.WAVE)
        self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))

    def test_a_capped_side_rests_its_cap_x_the_side_multiple_and_a_0_stays_0(self):
        pd = 1.10 / self.f(4500, 450) * 1.0001
        taken, _s = self.score(pd, SIDE_CAPS=[("ALL", 90.01, 300)], MAX_MULT=2.0, MULT_BASE=300,
                               SIDE_MULTS={T: (1.5, 1.5)}, **self.WAVE)
        self.assertEqual((taken[0]["mult"], taken[0]["sized"]), (1.0, (4500, 450)))
        # an ask capped OFF (0) stays off at any side multiple: judged as with none
        got = []
        for sm in ({}, {T: (1.0, 50.0)}):
            taken, _s = self.score(pd, SIDE_CAPS=[("ALL", 90.01, 0)], MAX_MULT=5.0, MULT_BASE=300,
                                   SIDE_MULTS=sm, **self.WAVE)
            got.append([(x["mult"], x["sized"], round(x["coll"], 2)) for x in taken])
        self.assertEqual(got[0], got[1])
        self.assertTrue(got[0] and got[0][0][1][1] == 0, got)

    def test_a_cost_multiple_side_rests_as_if_its_multiple_were_m(self):
        # no tiers: the 1c bid at 200 is under; "5x only on 1c" rests it at 1,000
        pd = 1.10 / self.f(1000, 200) * 1.0001
        taken, s = self.score(pd, **self.FLAT)
        self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))
        taken, _s = self.score(pd, COST_MULTS={("KXFOOPRIMARY", "bid"): (1.0, 5.0)}, **self.FLAT)
        x = taken[0]
        self.assertEqual((x["mult"], x["sized"], x["tiered"], x["bs"]), (1.0, None, None, 200))
        self.assertAlmostEqual(x["coll"], 1000 * 1 / 100 + 200 * 98 / 100)
        # the touch above C, the other side or another series: nothing
        for cm in ({("KXFOOPRIMARY", "bid"): (0.5, 5.0)}, {("KXFOOPRIMARY", "ask"): (50.0, 5.0)},
                   {("KXBARPRIMARY", "bid"): (1.0, 5.0)}):
            taken, _s = self.score(pd, COST_MULTS=cm, **self.FLAT)
            self.assertEqual(taken, [], cm)
        # ...and in a size-up it is a floor under the multiple, never on top of it: x1-x5 all
        # rest 300 x 10 x 5 = 15,000, so 18,000 takes x6 (a product would clear at x1.25)
        pd = 1.10 / self.f(18000, 300) * 1.0001
        taken, _s = self.score(pd, MAX_MULT=8.0, MULT_BASE=300, COST_MULTS={("KXFOOPRIMARY", "bid"): (1.0, 5.0)},
                               SIDE_CAPS=[("ALL", 90.01, 300)], **self.WAVE)
        self.assertEqual((taken[0]["mult"], taken[0]["sized"]), (6.0, (18000, 300)))

    def test_side_mults_read_as_the_tune_reads_them(self):
        import json
        import os
        import tempfile
        p = os.path.join(tempfile.mkdtemp(prefix="pvdscan_side_"), "side_mult_w.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"_note": "x", "KXA-1": {"bid": 2, "ask": 1.25}, "KXA-2": {"bid": 4.0}, "KXA-3": {"bid": 1},
                       "KXA-4": {"bid": 0, "ask": None}, "KXA-5": 3}, fh)
        self.assertEqual(ps.load_side_mults(p), {"KXA-1": (2.0, 1.25), "KXA-2": (4.0, 1.0)})
        self.assertEqual(ps.load_side_mults(p + ".missing"), {})
        with mock.patch.dict(os.environ, {"PVD_SIDE_MULT": "0"}):
            self.assertEqual(ps.load_side_mults(p), {})


if __name__ == "__main__":
    unittest.main()
