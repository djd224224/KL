"""Tests for imm_exit_value.py: the exit book priced, collateral a close frees
against what it gives up (review R-261214-09; Jack 2026-12-15: "yes").
Every test builds its own synthetic run-logs tree in a temp dir (imm_review's
configure() points there); nothing reads or writes the live tree or calls
Kalshi. All numbers are synthetic."""

import gzip
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs (2026-12-01)
imm_test_sandbox.install()  # before any KL import (2026-12-04)
import imm_exit_value as xv  # noqa: E402
import imm_review as rv  # noqa: E402

DAY = date(2026, 12, 14)
NOW = datetime(2026, 12, 15, 12, 30, tzinfo=timezone.utc).timestamp()
SNAP = "2026-12-15T12:25:00+00:00"
BOOK_TS = datetime(2026, 12, 15, 12, 20, tzinfo=timezone.utc).timestamp()


def gz(rows) -> bytes:
    return gzip.compress("".join(json.dumps(r) + "\n" for r in rows).encode())


def depth_row(ticker, yes, no, own_yes=(), own_no=(), ts=BOOK_TS):
    """A book_depth row: levels in dollars as Kalshi serves them, own size in cents."""
    return {"ts": ts, "ticker": ticker, "source": "managed", "unit": "dollars",
            "yes": [[f"{p / 100:.4f}", f"{n:.2f}"] for p, n in yes],
            "no": [[f"{p / 100:.4f}", f"{n:.2f}"] for p, n in no],
            "own_yes_cents": [list(x) for x in own_yes], "own_no_cents": [list(x) for x in own_no]}


class Units(unittest.TestCase):
    def test_close_date_reads_the_ticker(self):
        ref = date(2026, 12, 15)
        cases = {"KXRAINCHRISTMAS-25DEC26-ICT": date(2026, 12, 25),     # day first: the nearer reading
                 "KXNYSENMAJ-27FEB01-SMAY": date(2027, 2, 1),           # year first
                 "KXBTCPRICE-40000-27JAN31": date(2027, 1, 31),         # not the second segment
                 "KXVENUEPERFORM-REDROCKS28JAN01-BIG": date(2028, 1, 1),  # inside a segment
                 "KXRAINATLM-26DEC-5": date(2026, 12, 31),              # a month: its last day
                 "KXHOUSERACE-AZ09-28-R": date(2028, 1, 1),             # a year: its 1 January
                 "CONTROLH-2028-D": date(2028, 1, 1),
                 "KXSCFI-26EOY-T5000": date(2026, 12, 31)}
        for t, want in cases.items():
            self.assertEqual(xv.close_date(t, ref)[0], want, t)
        self.assertEqual(xv.close_date("KXRT-BEE", ref), (None, "no date in the ticker"))
        self.assertIn("nearer", xv.close_date("KXRAINCHRISTMAS-25DEC26-ICT", ref)[1])

    def test_levels_net_our_own_size_and_read_dollars(self):
        r = depth_row("T", yes=[(88, 500), (89, 30)], no=[(9, 50), (10, 40)], own_yes=[(89.0, 10.0)],
                      own_no=[(10.0, 40.0)])
        self.assertEqual(xv._levels(r, "yes"), [(89.0, 20.0), (88.0, 500.0)])
        self.assertEqual(xv._levels(r, "no"), [(9.0, 50.0)])         # our own ask is no bid of theirs
        self.assertEqual(xv._walk([(89.0, 20.0), (88.0, 500.0)], 100), (100.0, 88.2))
        self.assertEqual(xv._walk([(89.0, 20.0)], 100), (20.0, 17.8))
        self.assertEqual(xv._walk([(89.0, None)], 100), (None, None))

    def test_a_tail_read_starts_at_the_first_whole_member_and_drops_a_torn_one(self):
        m1, m2, m3 = gz([{"n": 1}, {"n": 2}]), gz([{"n": 3}]), gz([{"n": 4}])
        torn = gz([{"n": 5}])[:-6]
        data = (m1 + m2 + m3 + torn)[len(m1) // 2:]       # a tail read begins mid-member
        self.assertEqual([json.loads(x)["n"] for x in xv._gz_tail_lines(data)], [3, 4])
        self.assertEqual([json.loads(x)["n"] for x in xv._gz_tail_lines(m1)], [1, 2])

    def test_the_taker_fee(self):
        self.assertEqual(xv.taker_fee(89.0, 100), 0.69)     # 0.07 x 100 x 0.89 x 0.11 = 68.53c, up
        self.assertEqual(xv.taker_fee(50.0, 1), 0.02)
        self.assertEqual(xv.taker_fee(0.0, 100), 0.0)

    def test_exclusive_no_legs_are_released_so_selling_one_takes_it_back(self):
        legs = {"E-P": -100.0, "E-Q": -100.0}               # at most one of two can lose: $100 guaranteed
        self.assertEqual(xv.g_exclusive(legs), 100.0)
        rb = xv.refund_back(100.0, legs, {"E-P": -100.0}, {}, True)
        self.assertEqual(rb["back"], 100.0)
        self.assertTrue(rb["basis"].startswith("MODELLED (exclusive"))
        # the bot holds 60 of the account's 100 on P: the rest still guarantees 40
        self.assertEqual(xv.refund_back(100.0, legs, {"E-P": -60.0}, {}, True)["back"], 60.0)
        # a non-exclusive event with the same legs: no model reproduces the refund, so the bound
        rb = xv.refund_back(100.0, legs, {"E-P": -60.0}, {}, False)
        self.assertEqual((rb["back"], rb["basis"][:11]), (60.0, "UPPER BOUND"))
        self.assertEqual(xv.refund_back(0.0, legs, {"E-P": -100.0}, {}, True)["back"], 0.0)

    def test_a_ladder_pair_guarantees_its_smaller_leg(self):
        meta = {"L-T10": {"st": "greater", "lo": 10}, "L-T20": {"st": "greater", "lo": 20}}
        legs = {"L-T10": 100.0, "L-T20": -60.0}             # YES over 10, NO over 20: one always pays
        self.assertEqual(xv.g_ladder(legs, meta), 60.0)
        rb = xv.refund_back(60.0, legs, {"L-T10": 100.0}, meta, None)
        self.assertEqual(rb["back"], 60.0)
        self.assertIn("ladder", rb["basis"])
        self.assertIsNone(xv.g_ladder({"X": 1.0}, {"X": {"st": "custom"}}))


class Pass(unittest.TestCase):
    """The whole pass on a synthetic book: imm_review's exit book, both book sinks,
    the portfolio snapshot's refunds, the moat's rate."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.status = os.path.join(self.root, "run-logs", "incentive-mm")
        self.review = os.path.join(self.status, "daily_review")
        os.makedirs(os.path.join(self.status, "dashboard", "cache", "day_archive"))
        rv.configure(status_dir=self.status, review_dir=self.review, repo=self.root)
        self.addCleanup(rv.configure)
        old = (rv._FAM_FN, dict(rv._FAM_CACHE), rv._META)
        rv._FAM_CACHE.clear()
        rv._FAM_FN = lambda s: (("Fam " + s[:4]), s)
        rv._META = {"KXGGG-26DEC31-T10": {"st": "greater", "lo": 10},
                    "KXGGG-26DEC31-T20": {"st": "greater", "lo": 20}}

        def restore():
            rv._FAM_FN, cache, rv._META = old
            rv._FAM_CACHE.clear()
            rv._FAM_CACHE.update(cache)
        self.addCleanup(restore)
        self.seed()

    def put(self, rel, obj=None, text=None, data=None):
        p = os.path.join(self.root, rel) if not rel.startswith(self.root) else rel
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if data is not None:
            with open(p, "wb") as fh:
                fh.write(data)
        else:
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(text if text is not None else json.dumps(obj))
        return p

    def seed(self):
        # ticker, signed position, last trade (YES cents)
        pos = [("KXAAA-26DEC31-L", 100.0, 90.0),       # book_depth bid 89 after our own 10
               ("KXBBB-27JAN15-S", -200.0, 20.0),      # fair_marks: NO bid = 100 - the 22 ask
               ("KXCCC-28-M", 50.0, 40.0),             # no book read: modelled bid
               ("KXDDD-26DEC31-W", 1000.0, 1.5),       # worth nothing to close
               ("KXEEE-28-P", -100.0, 10.0),           # two NO legs of an exclusive event
               ("KXEEE-28-Q", -100.0, 5.0),
               ("KXGGG-26DEC31-T10", 100.0, 71.0),     # a ladder leg; the account holds T20 too
               ("KXHHH-26DEC20-Z", -300.0, 60.0),      # a stale print above the 25 ask
               ("KXIII-26DEC31-E", 10.0, 5.0),         # only our own bid on its YES side
               ("KXPAID-26DEC31-X", 10.0, 50.0)]       # its program pays: not in the exit book
        rows = [{"ts": SNAP, "ticker": t, "series": t.split("-")[0], "event_ticker": t.rsplit("-", 1)[0],
                 "pos": p, "avg_cents": 50.0, "mark_cents": last, "halt_mark_cents": last, "last_cents": last}
                for t, p, last in pos]
        self.put(os.path.join(self.status, "marks_2026-12-15.jsonl"),
                 text="".join(json.dumps(r) + "\n" for r in rows))
        self.put(rv.hourly_path(DAY.isoformat()),
                 text="series,hour,rew,pool,rest_h,mkt_h,hour_mult\nKXAAA,9,0,0,500,1,1\nKXPAID,9,1.2,40,100,1,1\n")
        older = depth_row("KXAAA-26DEC31-L", yes=[(80, 999)], no=[(5, 9)], ts=BOOK_TS - 600)
        newer = [depth_row("KXAAA-26DEC31-L", yes=[(88, 500), (89, 30)], no=[(9, 50)], own_yes=[(89.0, 10.0)]),
                 depth_row("KXGGG-26DEC31-T10", yes=[(70, 500)], no=[(28, 100)]),
                 depth_row("KXHHH-26DEC20-Z", yes=[(20, 100)], no=[(75, 1000)]),
                 depth_row("KXIII-26DEC31-E", yes=[(5, 10)], no=[(90, 10)], own_yes=[(5.0, 10.0)])]
        self.put(os.path.join(self.status, "book_depth", "book_depth_2026-12-15_run1.jsonl.gz"),
                 data=gz([older]) + gz(newer))
        fm = [{"ts": "2026-12-15T12:10:00Z", "ticker": t, "p": 0.5, "bid": b, "ask": a,
               "book_ts": "2026-12-15T12:10:00Z", "book_src": "api"}
              for t, b, a in (("KXBBB-27JAN15-S", 18.0, 22.0), ("KXEEE-28-P", 9.0, 11.0), ("KXEEE-28-Q", 4.0, 6.0),
                              ("KXAAA-26DEC31-L", 1.0, 99.0))]      # book_depth wins for AAA
        self.put(os.path.join(self.status, "fair_marks_2026-12-15.jsonl"),
                 text="".join(json.dumps(r) + "\n" for r in fm))
        self.put(os.path.join(self.status, "event_exclusive.json"), {"events": {"KXEEE-28": {"x": True}}})
        self.put(os.path.join(rv.MOAT_DIR, "priors.json"), {"as_of": DAY.isoformat(), "book": {"net_per_1k": 2.0}})
        self.put(os.path.join(self.root, "portfolio_daily", "pf_snapshot_2026-12-15.json"), {
            "created_utc": "2026-12-15T12:00:00Z",
            "events": {"KXEEE-28": {"refund": 100.0}, "KXGGG-26DEC31": {"refund": 60.0}},
            "tickers": {"KXEEE-28": {"KXEEE-28-P": {"pos": -100.0}, "KXEEE-28-Q": {"pos": -100.0}},
                        "KXGGG-26DEC31": {"KXGGG-26DEC31-T10": {"pos": 100.0}, "KXGGG-26DEC31-T20": {"pos": -60.0}}}})
        # a snapshot made after the run's clock is not read
        self.put(os.path.join(self.root, "portfolio_daily", "pf_snapshot_2026-12-16.json"),
                 {"created_utc": "2026-12-16T12:00:00Z", "events": {}, "tickers": {}})

    def files(self):
        out = {}
        for d, _s, fs in os.walk(self.root):
            for f in fs:
                p = os.path.join(d, f)
                out[p] = os.path.getmtime(p)
        return out

    def run_pass(self):
        with mock.patch.object(rv.time, "time", return_value=NOW):
            return xv.run(DAY, rv, now=NOW)

    def test_every_line_priced_and_called(self):
        before = self.files()
        d = self.run_pass()
        L = {x["ticker"]: x for x in d["lines"]}
        self.assertNotIn("KXPAID-26DEC31-X", L)
        self.assertEqual(len(L), 9)
        a = L["KXAAA-26DEC31-L"]                 # long: sells into the YES bids, ours netted out
        self.assertEqual((a["side"], a["bid_c"], a["bid_src"], a["depth_ct"], a["walk_ct"]),
                         ("YES", 89.0, "book_depth", 520.0, 100.0))
        self.assertEqual((a["proceeds"], a["fee"], a["cash"], a["give_up"], a["upside"]),
                         (89.0, 0.69, 88.31, 1.69, 11.0))
        self.assertEqual((a["days"], a["earn"], a["verdict"]), (16, 2.83, xv.CLOSE))
        b = L["KXBBB-27JAN15-S"]                 # short: sells NO into 100 - the YES ask
        self.assertEqual((b["side"], b["bid_c"], b["value_c"], b["bid_src"]), ("NO", 78.0, 80.0, "fair_marks (api)"))
        self.assertEqual((b["cash"], b["give_up"], b["days"], b["earn"], b["verdict"]),
                         (153.59, 6.41, 31, 9.52, xv.CLOSE))
        c = L["KXCCC-28-M"]                      # no read: the mark less the default haircut (6 measured, under 20)
        self.assertEqual((c["bid_measured"], c["bid_c"], c["cash"], c["give_up"], c["days"], c["verdict"]),
                         (False, 37.0, 17.68, 2.32, 382, xv.CLOSE))
        self.assertEqual(d["inputs"]["haircut"]["c"], xv.HAIRCUT_DEFAULT_C)
        self.assertEqual((L["KXDDD-26DEC31-W"]["verdict"], L["KXDDD-26DEC31-W"]["why"]), (xv.NOTHING, "bid 0c"))
        for t in ("KXEEE-28-P", "KXEEE-28-Q"):  # the refund Kalshi released comes back: the sale costs cash
            x = L[t]
            self.assertEqual((x["refund_back"], x["verdict"], x["why"]),
                             (100.0, xv.NOTHING, "the event's refund takes it back"))
            self.assertLess(x["cash"], 0)
        g = L["KXGGG-26DEC31-T10"]               # the ladder's guaranteed 60 goes with the YES leg
        self.assertEqual((g["refund_back"], g["cash"], g["give_up"], g["verdict"]), (60.0, 8.53, 2.47, xv.HOLD))
        h = L["KXHHH-26DEC20-Z"]                 # a 60c print above a 25c ask is held inside the touch
        self.assertEqual((h["mark_raw_c"], h["mark_c"], h["value_c"], h["give_up"]), (60.0, 25.0, 75.0, 3.94))
        self.assertIn("held inside the read touch", h["mark_src"])
        self.assertTrue(xv.at_bid(h))            # priced at its own bid: the fee alone, a floor
        self.assertFalse(xv.at_bid(a) or xv.at_bid(c))
        self.assertEqual((L["KXIII-26DEC31-E"]["verdict"], L["KXIII-26DEC31-E"]["why"]),
                         (xv.NOTHING, "no bid on the held side"))
        # ranked: most cash per dollar given up first, running sums down the CLOSE list
        close = [x["ticker"] for x in d["lines"] if x["verdict"] == xv.CLOSE]
        self.assertEqual(close, ["KXAAA-26DEC31-L", "KXBBB-27JAN15-S", "KXCCC-28-M"])
        self.assertEqual((d["lines"][2]["cum_cash"], d["lines"][2]["cum_give_up"]), (259.58, 10.42))
        t = d["totals"]
        self.assertEqual((t["close"]["lines"], t["close"]["cash"], t["close"]["give_up"], t["close"]["refund_back"]),
                         (3, 259.58, 10.42, 0.0))
        self.assertEqual(t["close"]["modelled_bid"], {"lines": 1, "cash": 17.68})
        self.assertEqual(t["close"]["at_bid"], {"lines": 0, "cash": 0.0})
        self.assertEqual((t["nothing"]["lines"], t["nothing"]["share_lines"], t["nothing"]["share_contracts"]),
                         (4, 0.444, 0.617))
        self.assertEqual((t["nothing"]["refund"], t["nothing"]["dead_bid"], t["nothing"]["no_bid"]), (2, 1, 1))
        self.assertEqual((t["hold"]["lines"], t["refund"]["events"], t["refund"]["modelled"]), (2, 2, 3))
        self.assertEqual(d["inputs"]["portfolio_snapshot"], "2026-12-15T12:00:00Z")
        # its one write: the day's exit_value.json, every line in it
        p = os.path.join(self.review, DAY.isoformat(), xv.FILE)
        self.assertEqual(set(self.files()) - set(before), {p})
        self.assertEqual({k: v for k, v in self.files().items() if k != p}, before)
        with open(p, encoding="utf-8") as fh:
            self.assertEqual(len(json.load(fh)["lines"]), 9)

    def test_the_totals_take_an_events_refund_back_once(self):
        # both EEE legs priced as if they freed cash: their joint close takes back the $100 once
        lines = [{"ticker": t, "event": "KXEEE-28", "pos": -100.0, "qty": 100.0, "verdict": xv.CLOSE,
                  "proceeds": 90.0, "fee": 0.0, "cash": 40.0, "give_up": 1.0, "earn": 2.0, "upside": 10.0,
                  "refund_event": 100.0, "refund_basis": "MODELLED", "bid_measured": True, "walk_ct": None,
                  "value_c": 90.0, "why": ""} for t in ("KXEEE-28-P", "KXEEE-28-Q")]
        pf = {"events": {"KXEEE-28": {"refund": 100.0}},
              "tickers": {"KXEEE-28": {"KXEEE-28-P": {"pos": -100.0}, "KXEEE-28-Q": {"pos": -100.0}}}}
        t = xv.totals(lines, pf, {}, {"KXEEE-28": True})
        self.assertEqual((t["close"]["refund_back"], t["close"]["cash"]), (100.0, 80.0))

    def test_the_pack_block_and_the_cli(self):
        d = self.run_pass()
        L = []
        xv.render(xv.review_block(d), L.append)
        md = "\n".join(L)
        for s in ("## 2c. The exit book priced", "**Closing is Jack's call: this places nothing.**",
                  "**CLOSE: 3 lines free $259.58**", "**NOTHING TO FREE: 4 lines, 44% of the exit book and 62% of "
                  "its contracts**", "the event's refund takes it back 2",
                  "| 1 | KXAAA-26DEC31-L | 100 YES | 90.0c | 89.0c [M] | $88.31 | $1.69 | $11.00 | 16 | $2.83 | "
                  "$88.31 / $1.69 |", "| 3 | KXCCC-28-M | 50 YES | 40.0c | 37.0c [MOD] |"):
            self.assertIn(s, md)
        self.assertNotIn("lines", xv.review_block(d))
        self.assertIn("0 are priced at their own bid", md)
        blk = xv.review_block(d)
        blk["top"] = [x for x in d["lines"] if x["ticker"] == "KXHHH-26DEC20-Z"]
        L = []
        xv.render(blk, L.append)
        self.assertIn("| 1 | KXHHH-26DEC20-Z | 300 NO | 75.0c | 75.0c [M] | $221.06 | $3.94 * |", "\n".join(L))
        L = []
        xv.render(None, L.append)
        self.assertIn("IMM_REVIEW_EXIT_VALUE=0", "\n".join(L))
        out = io.StringIO()
        with mock.patch.object(rv.time, "time", return_value=NOW), redirect_stdout(out):
            self.assertEqual(xv.main(["--day", DAY.isoformat(), "--top", "2"]), 0)
        self.assertIn("| 2 | KXBBB-27JAN15-S |", out.getvalue())
        self.assertNotIn("| 3 |", out.getvalue())

    def test_no_hourly_moat_no_book(self):
        os.remove(rv.hourly_path(DAY.isoformat()))
        with mock.patch.object(rv.time, "time", return_value=NOW):
            d = xv.build(DAY, rv, now=NOW)
        self.assertIn("no hourly moat", d["note"])
        L = []
        xv.render(xv.review_block(d), L.append)
        self.assertIn("no hourly moat", "\n".join(L))

    def test_without_a_portfolio_snapshot_the_refunds_say_so(self):
        for f in os.listdir(os.path.join(self.root, "portfolio_daily")):
            os.remove(os.path.join(self.root, "portfolio_daily", f))
        d = self.run_pass()
        x = {x["ticker"]: x for x in d["lines"]}["KXEEE-28-P"]
        self.assertEqual(x["refund_back"], 0.0)
        self.assertIn("not read", x["refund_basis"])
        self.assertIsNone(d["inputs"]["portfolio_snapshot"])


if __name__ == "__main__":
    unittest.main()
