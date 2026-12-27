"""A market's own --side-cap (TICKER:C:N) in pvd_wave_tune.py (temp list, stubbed reads; no network).
Jack 2026-12-26: "Do 2", to "Sell to them", the $5,000 trial of asks on seven dark presidential primaries:
the wave's --side-cap ALL:90.01:0 keeps every such ask off, and these rest exactly N."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json, os, re, unittest
from datetime import datetime, timedelta, timezone

import test_pvd_wave_tune_cap as base

R1, R2 = base.R1, base.R2
ALL0 = ("--side-cap", "ALL:90.01:0")
OWN = ("--side-cap", f"{R1}:50:700")


class Run:
    """One temp list and its stubs, with the cap tests' own run_tune."""
    run_tune = base.CapTests.run_tune

    def __init__(self, case, size):
        self.assertEqual = case.assertEqual
        base.CapTests.setUp(self)
        self.touch = {R1: (4.0, 6.0, 0.0), R2: (4.0, 6.0, 0.0)}
        self.set_list({t: base.entry(size=size, bid_max=9, ask_min=1, flip_through=True) for t in (R1, R2)})
        self.rest = {t: {"bid": [size, size * 0.04], "ask": [0, 0.0]} for t in (R1, R2)}

    def set_list(self, L):
        with open(self.lst, "w") as fh:
            json.dump({"markets": L}, fh)

    def list(self):
        with open(self.lst) as fh:
            return json.load(fh)["markets"]

    def file(self, name, d):
        p = os.path.join(self.d, name)
        with open(p, "w") as fh:
            json.dump(d, fh)
        return p

    def back(self, minutes=31):
        """Every clock of the $ steps back `minutes`."""
        L = self.list()
        at = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for e in L.values():
            uc = e.get("usd_cap") or {}
            for k in ("since", "lvl_at"):
                if k in uc:
                    uc[k] = at
            if "one" in uc:
                uc["one"]["at"] = at
        self.set_list(L)


def plain(e):
    """An entry without its ask, the note on it, and the clock times."""
    e = {k: v for k, v in e.items() if k not in ("ask_size", "cheap", "cheap_sides")}
    return json.loads(re.sub(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", "T", json.dumps(e, sort_keys=True)))


class OwnSideCap(unittest.TestCase):
    def test_it_goes_before_all_in_either_order_and_the_others_stay_off(self):
        for args in (ALL0 + OWN, OWN + ALL0):
            r = Run(self, 1000)
            L, _ = r.run_tune(extra=args)
            self.assertEqual((L[R1]["ask_size"], L[R2]["ask_size"]), (700, 0), args)
            self.assertNotIn("bid_size", L[R1])
            self.assertIn("this market's own", L[R1]["cheap"])
            L2, out = r.run_tune(extra=args)                                    # no churn
            self.assertEqual(L2, L)
            self.assertNotIn("WROTE", out)

    def test_dropped_it_is_the_waves_cap_again(self):
        r = Run(self, 1000)
        r.run_tune(extra=ALL0 + OWN)
        L, _ = r.run_tune(extra=ALL0)
        self.assertEqual((L[R1]["ask_size"], L[R2]["ask_size"]), (0, 0))

    def test_an_ask_off_the_90c_line_is_still_held_and_the_bid_is_not(self):
        # why the trial's caps are at 50, not 90.01: an ask at 12c ties up 88c, out of the ALL cap
        r = Run(self, 5000)
        r.touch[R1] = r.touch[R2] = (4.0, 12.0, 0.0)
        L, _ = r.run_tune(extra=ALL0 + OWN)
        self.assertEqual(L[R1]["ask_size"], 700)
        self.assertNotIn("ask_size", L[R2])                                     # 5,000 on the wave's cap alone
        self.assertNotIn("bid_size", L[R1])
        r.touch[R1] = (4.0, 51.0, 0.0)                                          # 49c a contract: past its line
        L, _ = r.run_tune(extra=ALL0 + OWN)
        self.assertNotIn("ask_size", L[R1])

    def test_no_multiple_or_bank_step_moves_it(self):
        r = Run(self, 1000)
        r.proj[R1] = r.proj[R2] = 0.10                                          # far under the bank line
        mult, side = r.file("m.json", {R1: 5, R2: 5}), r.file("s.json", {R1: {"bid": 2, "ask": 3}})
        args = ("--size-mult-file", mult, "--side-mult-file", side, "--bank-max", "3000", "--cheap-tiers", "5:15",
                "--cost-mult", "KXRPRESPRIMARY:ask:99:5")
        for _ in range(3):
            L, _o = r.run_tune(extra=ALL0 + OWN + args)
            self.assertEqual((L[R1]["ask_size"], L[R2]["ask_size"]), (700, 0))
            self.assertGreater(L[R1]["bid_size"], 100000)                       # the bid takes them all

    def test_a_missed_touch_read_does_not_raise_it(self):
        r = Run(self, 1000)
        mult = r.file("m.json", {R1: 5, R2: 5})
        r.touch = {}
        L, _ = r.run_tune(extra=ALL0 + OWN + ("--size-mult-file", mult))
        self.assertEqual(L[R1]["ask_size"], 700)
        self.assertGreater(L[R1].get("bid_size") or L[R1]["size"], 1000)

    def test_a_book_with_no_ask_keeps_it_and_the_note_says_so(self):
        for ya in (0.0, 100.0):
            r = Run(self, 1000)
            r.touch[R1] = (4.0, ya, 0.0)
            L, _ = r.run_tune(extra=ALL0 + OWN)
            self.assertEqual(L[R1]["ask_size"], 700)
            self.assertIn("no touch on that side", L[R1]["cheap"])

    # -- THE $ STEPS SEE THE OTHER SIDE ALONE: with the cap, everything but the ask is what the wave's
    # ask-off gives, run by run, though the ask rests its $658
    def same(self, size, args, steps, moves=True):
        """steps(r, i) sets run i up (None ends it); all but the ask is compared after each run."""
        a, b = Run(self, size), Run(self, size)
        b.rest[R1]["ask"] = [700, 658.0]
        got, i = [], 0
        while steps(a, i) is not None and steps(b, i) is not None:
            A, _ = a.run_tune(extra=ALL0 + tuple(args(a)))
            B, _ = b.run_tune(extra=ALL0 + OWN + tuple(args(b)))
            self.assertEqual((A[R1]["ask_size"], B[R1]["ask_size"]), (0, 700), i)
            self.assertEqual(plain(A[R1]), plain(B[R1]), i)
            self.assertEqual(plain(A[R2]), plain(B[R2]), i)
            got.append((B[R1].get("bid_size") or B[R1]["size"], (B[R1].get("usd_cap") or {}).get("lvl")))
            for r, L in ((a, A), (b, B)):
                n = L[R1].get("bid_size") or L[R1]["size"]
                r.rest[R1]["bid"] = [n, n * r.touch[R1][0] / 100]
                r.back()
            i += 1
        if moves:
            self.assertGreater(len({x[0] for x in got}), 1, got)                # (the case did move the bid)
        return got

    def pace(self, *projs):
        def steps(r, i):
            if i >= len(projs):
                return None
            r.proj[R1] = projs[i]
            return True
        return steps

    def test_the_own_size_step(self):
        args = ("--cap-usd", "500", "--cap-usd-step", "500", "--cap-usd-step-own", "0.01")
        got = self.same(10000, lambda r: args, self.pace(*[0.60] * 7))
        self.assertEqual(got[-1][1], 2500)
        got = self.same(10000, lambda r: args + ("--cap-usd-step-aim", "1.20"), self.pace(*[0.60] * 5))
        self.assertGreater(got[-1][1], 900)

    def test_the_step_counted_on_one_side(self):
        args = ("--cap-usd", "500", "--cap-usd-step", "500", "--cap-usd-step-own", "0.01", "--cap-usd-step-own-one-side")
        got = self.same(10000, lambda r: args, self.pace(*[0.60] * 7))
        self.assertEqual(got[-1][1], 2500)

    def test_a_bid_that_rests_nothing_is_not_stepped_on_the_asks_dollars(self):
        # what the trial's markets are: the bid held off by the national ceiling, the ask alone resting
        args = ("--cap-usd", "500", "--cap-usd-step", "500", "--cap-usd-step-own", "0.01", "--cap-usd-step-own-one-side")

        def steps(r, i):
            r.proj[R1], r.rest[R1]["bid"] = 0.60, [0, 0.0]
            return True if i < 5 else None
        got = self.same(10000, lambda r: args, steps, moves=False)
        self.assertEqual(set(got), {(10000, None)})

    def test_the_hard_file(self):
        def args(r):
            return ("--cap-usd", "500", "--cap-usd-file", r.file("cap.json", {R1: 300}), "--cap-usd-file-hard",
                    "--cap-usd-step", "500")
        got = self.same(10000, args, self.pace(*[0.60] * 7))
        self.assertEqual((got[0][0], got[-1][1]), (7500, 2500))                 # cut to $300, then up

    def test_the_paced_cut_its_steps_and_the_release(self):
        args = ("--cap-usd", "500", "--cap-usd-step", "500")
        got = self.same(20000, lambda r: args, self.pace(2.5, 2.5, 1.05, 1.05, 1.05, 0.9, 2.5))
        self.assertEqual(got[0][0], 12500)                                      # $800 -> $500 of bids

    def test_a_cut_taken_over_by_the_own_size_step(self):
        args = ("--cap-usd", "500", "--cap-usd-step", "500", "--cap-usd-step-own", "0.75")

        def steps(r, i):
            projs = (2.5, 1.05, 1.05, 0.90, 0.90, 0.90)
            if i >= len(projs):
                return None
            r.proj[R1] = projs[i]
            if i == 2:
                r.touch[R1] = (2.0, 6.0, 0.0)                                   # listed $600, under its $1,000
            return True
        self.same(30000, lambda r: args, steps)

    def test_with_the_multiples_and_the_tiers(self):
        def args(r):
            return ("--cap-usd", "500", "--cap-usd-step", "500", "--cap-usd-step-own", "0.01", "--cheap-tiers", "5:15",
                    "--size-mult-file", r.file("m.json", {R1: 1.5}), "--side-mult-file", r.file("s.json", {R1: {"bid": 2}}),
                    "--cap-usd-step-own-one-side")
        self.same(400, args, self.pace(*[0.60] * 5))


EVERY = ("--side-cap", "ALL.ask:90.01:300")


class EverySuchAsk(unittest.TestCase):
    """ALL.ask:C:N (Jack 2026-12-27: "Remove 10c ask but quote at 300 size and cap at 300 size"): every ask
    that ties up 90.01c+ rests exactly 300; a market's own cap goes before it, the 90c+ bids stay off."""

    def test_the_asks_rest_300_the_90c_bids_stay_off_and_an_own_cap_goes_first(self):
        for args in (ALL0 + EVERY + OWN, EVERY + OWN + ALL0, OWN + ALL0 + EVERY):
            r = Run(self, 1000)
            L, _ = r.run_tune(extra=args)
            self.assertEqual((L[R1]["ask_size"], L[R2]["ask_size"]), (700, 300), args)
            self.assertNotIn("bid_size", L[R2])
            self.assertIn("ask 300 (cap: 94c a contract, every such ask's own)", L[R2]["cheap"])
            self.assertIn("this market's own", L[R1]["cheap"])
            L2, out = r.run_tune(extra=args)                                    # no churn
            self.assertEqual(L2, L)
            self.assertNotIn("WROTE", out)
            r.touch[R2] = (95.0, 97.0, 0.0)                                     # a 95c bid: the plain cap's, off
            L, _ = r.run_tune(extra=args)
            self.assertEqual((L[R2]["bid_size"], L[R2].get("ask_size")), (0, None))
            r.touch[R2] = (4.0, 6.0, 0.0)
            L, _ = r.run_tune(extra=ALL0 + OWN)                                 # taken out: asks off again
            self.assertEqual((L[R1]["ask_size"], L[R2]["ask_size"]), (700, 0))

    def test_the_line_the_series_and_the_side(self):
        for args, px, want in ((EVERY, 9.9, 300), (EVERY, 10.0, None),
                               (("--side-cap", "KXRPRESPRIMARY.ask:90.01:300"), 6.0, 300),
                               (("--side-cap", "KXOTHER.ask:90.01:300"), 6.0, None),
                               (("--side-cap", "ALL.bid:90.01:300"), 6.0, None),
                               (("--side-cap", "ALL.asks:90.01:300"), 6.0, None)):       # no such side
            r = Run(self, 1000)
            r.touch[R1] = (4.0, px, 0.0)
            L, _ = r.run_tune(extra=args)
            self.assertEqual((L[R1].get("ask_size"), L[R1].get("bid_size")), (want, None), (args, px))

    def test_a_smaller_market_rests_300_there_too(self):
        r = Run(self, 100)
        L, _ = r.run_tune(extra=ALL0 + EVERY)
        self.assertEqual((L[R1]["size"], L[R1]["ask_size"]), (100, 300))

    def test_no_multiple_or_bank_step_moves_it(self):
        r = Run(self, 1000)
        r.proj[R1] = r.proj[R2] = 0.10
        args = ("--size-mult-file", r.file("m.json", {R1: 5, R2: 5}), "--side-mult-file",
                r.file("s.json", {R1: {"bid": 2, "ask": 1.25}}), "--bank-max", "3000", "--cheap-tiers", "5:15",
                "--cost-mult", "KXRPRESPRIMARY:ask:99:5")
        for _ in range(3):
            L, _o = r.run_tune(extra=ALL0 + EVERY + args)
            self.assertEqual((L[R1]["ask_size"], L[R2]["ask_size"]), (300, 300))
            self.assertGreater(L[R1]["bid_size"], 100000)

    def test_a_missed_touch_read_does_not_raise_it(self):
        r = Run(self, 1000)
        mult = r.file("m.json", {R1: 5, R2: 5})
        r.touch = {}
        L, _ = r.run_tune(extra=ALL0 + EVERY + ("--size-mult-file", mult))
        self.assertEqual((L[R1]["ask_size"], L[R2]["ask_size"]), (300, 300))

    def test_the_dollar_steps_leave_its_dollars_out(self):
        # everything but the ask is what the asks-off rule gives, run by run
        args = ("--cap-usd", "500", "--cap-usd-step", "500", "--cap-usd-step-own", "0.01",
                "--cap-usd-step-own-one-side")
        a, b, bids = Run(self, 10000), Run(self, 10000), set()
        for t in (R1, R2):
            a.proj[t] = b.proj[t] = 0.60
            b.rest[t]["ask"] = [300, 282.0]
        for i in range(6):
            A, _ = a.run_tune(extra=ALL0 + args)
            B, _ = b.run_tune(extra=ALL0 + EVERY + args)
            for t in (R1, R2):
                self.assertEqual((A[t]["ask_size"], B[t]["ask_size"]), (0, 300), i)
                self.assertEqual(plain(A[t]), plain(B[t]), i)
            for r, L in ((a, A), (b, B)):
                for t in (R1, R2):
                    n = L[t].get("bid_size") or L[t]["size"]
                    r.rest[t]["bid"] = [n, n * r.touch[t][0] / 100]
                r.back()
            bids.add(B[R1].get("bid_size") or B[R1]["size"])
        self.assertGreater(len(bids), 1)


if __name__ == "__main__":
    unittest.main()
