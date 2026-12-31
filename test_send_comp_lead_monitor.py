#!/usr/bin/env python3
"""Unit tests for send_comp_lead_monitor.py -- the daily complement-lead and
hedge email (Jack 2026-10-29: "I mean just a daily status email report on
this mechanism").

Run: python -m unittest test_send_comp_lead_monitor

Worth testing: leads read off the day log (moves, ends, restarts, the window
clip), lead fills matched to a lead's side and price and, since 2026-11-01,
to the lead's own order off the orders rows, the hedge rows and the
open jobs, the verdict rules, and the orders resting ahead of leads off the
book_depth rows (Jack 2026-10-30: "Daily email report on leads").
"""

import gzip
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-11-29)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import send_comp_lead_monitor as cm                                  # noqa: E402
import incentive_mm as imm                                           # noqa: E402
imm_test_sandbox.install(imm)


def setUpModule():
    """Sandbox file paths away from the live run-logs; no test may SMTP."""
    imm.STATUS_DIR = tempfile.mkdtemp(prefix="imm_comp_lead_monitor_test_")
    imm.ALERT_RECIPIENTS = []


def _ts(h, mi=0, s=0, d=29):
    return datetime(2026, 10, d, h, mi, s, tzinfo=timezone.utc).timestamp()


def lead(t, tk="KXK-30-JDON", side="ask", px=60, best=71, implied=38,
         who="its 11 siblings' books", verb="imply", d=29):
    return (f"2026-10-{d} {t}Z [IMM] comp lead {tk} {side}: 200 @ {px}c, ahead of its "
            f"own {best}c; {who} {verb} {implied}c\n")


def off(t, tk="KXK-30-JDON", side="ask", d=29):
    return (f"2026-10-{d} {t}Z [IMM] comp lead {tk} {side}: off -- its 11 siblings' books "
            f"no longer put it ahead of its own, or an order stepped ahead of it\n")


class TestLeads(unittest.TestCase):

    def test_moves_ends_restarts_and_the_window(self):
        a, b = cm.day_window(date(2026, 10, 29))          # 04:00Z 10/29 - 04:00Z 10/30
        lines = [
            lead("02:00:00"),                                # before the window: clipped
            lead("06:00:00", px=57),                         # a move: same lead, new price
            off("08:00:00"),
            lead("09:00:00", tk="KXW-26-D", side="bid", px=26, best=16, implied=70,
                 who="KXW-26-R's book", verb="implies"),
            "2026-10-29 10:00:00Z === incentive_mm_v1.2 run=b mode=LIVE config=y ===\n",
            lead("10:01:00", tk="KXW-26-D", side="bid", px=21, best=15, implied=70,
                 who="KXW-26-R's book", verb="implies"),
            "2026-10-29 10:02:00Z [IMM] comp lead: 125 mutually exclusive event(s) "
            "grouped, 78 of them two-market (125 event read(s) this refresh)\n",
            lead("05:00:00", d=30, tk="KXLATE-1"),           # after the window
            # a fought lead held at the cap (Jack 2026-10-29 "2.")
            "2026-10-29 11:00:00Z [IMM] comp lead KXK-30-KMIN ask: 200 @ 43c, held at the "
            "cap, behind its own 41c; its 11 siblings' books imply 38c\n",
            # held behind an order ahead, under its cap (Jack 2026-11-01: "Yes,
            # hold always")
            "2026-10-29 11:30:00Z [IMM] fair lead KXR-1-SFO bid: 200 @ 40c, held, behind "
            "its own 44c; the election-day rain fair implies 50c\n",
        ]
        p = cm.parse_leads(lines, a, b)
        self.assertEqual(p["groups"], (125, 78))
        k = p["leads"][("KXK-30-JDON", "ask")]
        self.assertEqual(k["spans"], [[a, _ts(8)]])          # 04:00Z - 08:00Z
        self.assertEqual(k["all_spans"], [[_ts(2), _ts(8)]])  # ...from 02:00Z, unclipped
        self.assertEqual(k["px"], 57)
        self.assertFalse(k["leading_at_end"])
        d = p["leads"][("KXW-26-D", "bid")]
        self.assertEqual(d["spans"], [[_ts(9), _ts(10)], [_ts(10, 1), b]])
        self.assertEqual((d["px"], d["best"], d["implied"]), (21, 15, 70))
        self.assertEqual(d["pxs"], [26, 21])                 # the prices it moved through
        self.assertEqual(k["pxs"], [57])                     # the 02:00Z one is before the day
        self.assertTrue(d["leading_at_end"])
        self.assertNotIn(("KXLATE-1", "ask"), p["leads"])
        self.assertEqual(p["leads"][("KXK-30-KMIN", "ask")]["px"], 43)
        sfo = p["leads"][("KXR-1-SFO", "bid")]
        self.assertEqual((sfo["px"], sfo["best"], sfo["implied"], sfo["kind"]),
                         (40, 44, 50, "fair"))

    def test_lead_fills_need_the_side_the_price_and_a_maker(self):
        leads = {("KXK-30-JDON", "ask"): {"spans": [[_ts(5), _ts(9)]], "px": 60}}
        base = {"ticker": "KXK-30-JDON", "side": "no", "action": "buy", "count": 200.0,
                "is_taker": False, "yes_price_cents": 60, "ts": _ts(6)}
        self.assertEqual(len(cm.lead_fills([base], leads)), 1)
        for bad in (dict(base, is_taker=True), dict(base, yes_price_cents=61),
                    dict(base, action="sell"), dict(base, ts=_ts(12))):
            self.assertEqual(cm.lead_fills([bad], leads), [], bad)


class TestHedgesAndVerdict(unittest.TestCase):

    def _ctx(self, rows=(), jobs=(), fills=()):
        h = cm.hedge_summary(list(rows), list(jobs), _ts(12))
        ctx = dict(day="2026-10-29", leads={}, groups=None, fills=list(fills),
                   hedges=h, est={})
        ctx["level"], ctx["reasons"] = cm.verdict(ctx)
        return ctx

    def test_a_locked_set_is_ok(self):
        ctx = self._ctx(rows=[{"kind": "open", "job": "j1"},
                              {"kind": "send", "job": "j1", "ticker": "B"},
                              {"kind": "done", "job": "j1", "edge_c": 22.0, "count": 200}],
                        fills=[{"ticker": "A"}])
        self.assertEqual(ctx["level"], "OK")
        self.assertAlmostEqual(ctx["hedges"]["locked"], 44.0)
        self.assertIn("net +$44 (rewards $0, 1 fill $0, hedges +$44) | OK", cm.subject_for(ctx))

    def test_problems_and_watches(self):
        self.assertEqual(self._ctx(rows=[{"kind": "expired", "job": "j"}])["level"],
                         "PROBLEM")
        self.assertEqual(self._ctx(rows=[{"kind": "send", "error": "400"}])["level"],
                         "PROBLEM")
        # a post-only leg refused as a cross is priced again: not a problem
        self.assertEqual(self._ctx(rows=[{"kind": "send", "error": "400",
                                          "error_body": "post only cross"}])["level"], "OK")
        stuck = {"id": "j", "count": 200, "at": _ts(10), "legs": {"B": {"filled": 50}}}
        self.assertEqual(self._ctx(jobs=[stuck])["level"], "PROBLEM")
        # a job in flight (a leg filled under an hour ago) risks nothing past its
        # fill: a note, not a WATCH (Jack 2026-10-31: "make it succinct and clearer")
        young = dict(stuck, at=_ts(11, 50), ticker="KXB-1")
        ctx = self._ctx(jobs=[young])
        self.assertEqual(ctx["level"], "OK")
        self.assertEqual(cm.notes(ctx), ["1 hedge still working (1 with a leg filled); the "
                                         "oldest KXB-1, 10 min"])
        self.assertEqual(self._ctx(fills=[{"ticker": "A"}])["level"], "WATCH")  # no job
        # a lead fill that never locked rides on, an FYI saying why (Jack
        # 2026-11-02: "Yes, reword them" -- it had read PROBLEM); another fill
        # that did not lock just rides on, and one still in its watch is not
        # reported
        ctx = self._ctx(rows=[{"kind": "nolock", "job": "j", "lead": True}])
        self.assertEqual(ctx["level"], "OK")
        self.assertEqual(cm.notes(ctx), ["j: a lead fill left unhedged after its 48h watch -- "
                                         "no hedge could be priced; it rides to settlement"])
        self.assertEqual(self._ctx(rows=[{"kind": "nolock", "job": "j", "lead": False}])["level"],
                         "OK")
        watching = {"id": "j", "count": 20, "at": _ts(11, 58), "lead": False, "legs": {}}
        self.assertEqual(self._ctx(jobs=[watching])["level"], "OK")

    def test_an_unhedged_lead_fill_says_why(self):
        # 11/01: KXVTPERMITS rested 45 hedge orders at a +0.6c lock for 48h,
        # none filled; KXOPENVREQ's best hedge never got near break-even
        rows = [{"kind": "nolock", "job": "a", "ticker": "KXVT-27MAY03-T1800", "lead": True,
                 "best_c": 0.61},
                {"kind": "nolock", "job": "b", "ticker": "KXOV-02NOV26-T19P8", "lead": True,
                 "best_c": -20.46}]
        ctx = self._ctx(rows=rows)
        self.assertEqual((ctx["level"], ctx["reasons"]), ("OK", []))
        self.assertEqual(cm.notes(ctx), [
            "KXOV-02NOV26-T19P8: a lead fill left unhedged after its 48h watch -- the best "
            "hedge on offer was -20.5c a contract, short of break-even; it rides to settlement",
            "KXVT-27MAY03-T1800: a lead fill left unhedged after its 48h watch -- its hedge "
            "orders rested at a +0.6c lock and never filled; it rides to settlement"])
        self.assertNotIn("never hedged", cm._short(ctx))

    def test_the_other_fills_locks(self):
        rows = [{"kind": "open", "job": "a", "lock": "me_ask", "lead": False},
                {"kind": "open", "job": "b", "lock": "ladder_bid", "lead": False},
                {"kind": "open", "job": "c", "lock": "ladder_bid", "lead": False},
                {"kind": "done", "job": "b", "ticker": "KXR-26NOV-4", "lock": "ladder_bid",
                 "lead": False, "edge_c": 2.03, "count": 30, "legs": {"KXR-26NOV-5": 29}},
                {"kind": "nolock", "job": "a", "lead": False},
                {"kind": "unwound", "job": "c"}]
        ctx = self._ctx(rows=rows)
        lk = ctx["hedges"]["locks"]
        self.assertEqual((len(lk["opened"]), len(lk["done"]), len(lk["none"]),
                          len(lk["unwound"])), (3, 1, 1, 1))
        self.assertAlmostEqual(lk["locked"], 0.609)
        self.assertEqual(ctx["level"], "OK")
        text = cm.render_text(dict(ctx, est={}))
        self.assertIn("3 checked, 1 hedged (+$0.61), 1 unwound first, 1 left as inventory",
                      text)
        self.assertIn("  by kind: ladder_bid 1 of 2, me_ask 0 of 1", text)
        self.assertIn("hedged KXR-26NOV-4 30 at +2.0c a contract (ladder_bid: KXR-26NOV-5 29)",
                      text)
        self.assertIn("net +$1 (rewards $0, no fills, hedges +$1) | OK", cm.subject_for(ctx))

    def test_the_report_renders_from_files(self):
        day = date(2026, 10, 29)
        a, _b = cm.day_window(day)
        with open(os.path.join(imm.STATUS_DIR, "incentive-mm-2026-10-29.log"), "w",
                  encoding="utf-8") as f:
            f.write(lead("06:00:00"))
        with open(os.path.join(imm.STATUS_DIR, "fills_2026-10-29.jsonl"), "w") as f:
            f.write(json.dumps({"ticker": "KXK-30-JDON", "side": "no", "action": "buy",
                                "count": 200.0, "is_taker": False,
                                "yes_price_cents": 60, "ts": _ts(7)}) + "\n")
        with open(os.path.join(imm.STATUS_DIR, "comp_hedge_2026-10-29.jsonl"), "w") as f:
            for r in ({"kind": "open", "job": "j1"},
                      {"kind": "done", "job": "j1", "edge_c": 22.0, "count": 200}):
                f.write(json.dumps(dict(r, ts="2026-10-29T07:01:00+00:00")) + "\n")
        ctx = cm.build_report(day, now=datetime(2026, 10, 30, 11, 55, tzinfo=timezone.utc))
        text = cm.render_text(ctx)
        self.assertEqual(ctx["level"], "OK")
        self.assertIn("KXK-30-JDON ask: 200 @ 60c, own best 71c, siblings imply 38c", text)
        self.assertIn("NET +$44.00\n", text)
        self.assertIn("+$0.00  1 fill on leads, valued at the latest marks\n", text)
        self.assertIn("+$44.00  hedges completed", text)
        self.assertIn("1 fill (200 contracts) +$0.00, 1 with no price yet", text)
        self.assertIn("no price  KXK-30-JDON sold 200 @ 60c at 03:00 ET, no price yet  "
                      "(complement: no hedge)", text)
        self.assertTrue(text.isascii())


def fair_lead(t, tk="KXRAINWKND-26OCT31-SGF", side="bid", px=54, best=48, fair=69, d=29):
    return (f"2026-10-{d} {t}Z [IMM] fair lead {tk} {side}: 200 @ {px}c, ahead of its "
            f"own {best}c; the weekend rain fair implies {fair}c\n")


class TestFairLeads(unittest.TestCase):
    """Weekend rain's sides lead off the model fair since 2026-10-29 (Jack:
    "since I have a fair we should be willing to come in above the wall with
    up to 200 contracts"): their own section, and a fill rides as inventory,
    so it never asks for a hedge job."""

    def test_the_email_names_the_families_led_now_or_on_the_day(self):
        # the Carbon Arc arrays joined 2026-11-02 (Jack: "build and turn on")
        with mock.patch.object(imm, "FAIR_LEAD_SERIES", ("KXOPENVREQ", "KXRAINWKND")):
            self.assertEqual(cm._fair_names({}), "weekend rain, Vercel, Carbon Arc arrays")
        self._names_without_arrays()

    @mock.patch.object(imm, "CA_ARRAY_LEAD_SERIES", ())
    def _names_without_arrays(self):
        # the OpenRouter weekly left the bot's list 2026-10-31 (Jack: "Pull
        # it back"); 10/31's email still names it, its leads ran that day
        with mock.patch.object(imm, "FAIR_LEAD_SERIES", ("KXOPENVREQ", "KXRAINWKND")):
            self.assertEqual(cm._fair_names({}), "weekend rain, Vercel")
            self.assertEqual(cm._fair_names({("KXTOKENUSE-26NOV02-T197", "bid"): {}}),
                             "weekend rain, Vercel, OpenRouter weekly")
        with mock.patch.object(imm, "FAIR_LEAD_SERIES", ()):
            self.assertEqual(cm._fair_names({}), "none")
        # the election-day rain joined 2026-10-31
        with mock.patch.object(imm, "FAIR_LEAD_SERIES", ("KXRAINELECTION", "KXRAINWKND")):
            self.assertEqual(cm._fair_names({}), "weekend rain, election-day rain")
            # ...and a rain-day series the weekend writer found itself
            self.assertEqual(cm._fair_names({("KXRAINTURKEY-26NOV26-NYC", "bid"): {}}),
                             "weekend rain, election-day rain, rain-day")

    def test_fair_leads_parse_report_apart_and_never_watch(self):
        a, b = cm.day_window(date(2026, 10, 29))
        lines = [fair_lead("06:00:00"),
                 "2026-10-29 08:00:00Z [IMM] fair lead KXRAINWKND-26OCT31-SGF bid: off -- "
                 "the weekend rain fair no longer puts it ahead of its own, or an order "
                 "stepped ahead of it\n",
                 lead("09:00:00")]
        p = cm.parse_leads(lines, a, b)
        f = p["leads"][("KXRAINWKND-26OCT31-SGF", "bid")]
        self.assertEqual((f["kind"], f["px"], f["best"], f["implied"]), ("fair", 54, 48, 69))
        self.assertEqual(f["spans"], [[_ts(6), _ts(8)]])
        self.assertEqual(p["leads"][("KXK-30-JDON", "ask")]["kind"], "comp")
        fills = cm.lead_fills([{"ticker": "KXRAINWKND-26OCT31-SGF", "side": "yes",
                                "action": "buy", "count": 200.0, "is_taker": False,
                                "yes_price_cents": 54, "ts": _ts(7)}], p["leads"])
        self.assertEqual([x["kind"] for x in fills], ["fair"])
        h = cm.hedge_summary([], [], _ts(12))
        ctx = dict(day="2026-10-29", leads=p["leads"], groups=None, fills=fills,
                   hedges=h, est={})
        ctx["level"], ctx["reasons"] = cm.verdict(ctx)
        self.assertEqual(ctx["level"], "OK")                 # no hedge job is expected
        self.assertEqual(cm.subject_for(ctx), "IMM leads 10/29: net $0 (rewards $0, 1 fill $0) "
                                              "| OK")
        text = cm.render_text(ctx)
        self.assertIn("  complement  1 side on 1 market (from 05:00 ET): rewards +$0.00; no fills",
                      text)
        self.assertIn("  fair        1 side on 1 market (from 02:00 ET): rewards +$0.00; 1 fill "
                      "(200 contracts) +$0.00, 1 with no price yet", text)
        self.assertIn(f"FAIR LEADS BY EVENT (top 1 of 1 by reward, at least "
                      f"{imm.FAIR_LEAD_MARGIN_C}c inside the fair", text)
        self.assertIn("NEEDS A LOOK: nothing.", text)
        self.assertIn("KXRAINWKND-26OCT31-SGF bid: 200 @ 54c, own best 48c, fair 69c; "
                      "led 2.0h, ended", text)
        self.assertIn("no price  KXRAINWKND-26OCT31-SGF bought 200 @ 54c at 03:00 ET, no price "
                      "yet  (fair: rides to settlement)", text)
        self.assertTrue(text.isascii())


class TestLeadOrders(unittest.TestCase):
    """A fill is a lead's when the order it filled was set at that price while
    its side led and was our front order there, off the bot's own orders rows
    (Jack 2026-11-01: "Do this task here: Count every lead fill in the leads
    email"). The logged lead price alone found 493 of ~1,270 weekend-rain
    lead contracts over 10/28-11/01."""

    T = "KXRAINELECTION-03NOV26-IND"

    @staticmethod
    def _row(kind, oid, ts, px, count, side="bid", t=None, **kw):
        return dict(kind=kind, order_id=oid, ticker=t or TestLeadOrders.T, book_side=side,
                    price_cents=px, count=count,
                    ts=datetime.fromtimestamp(ts, timezone.utc).isoformat(), **kw)

    @staticmethod
    def _fill(oid, ts, px, count, side="bid", t=None, **kw):
        return dict(ticker=t or TestLeadOrders.T, order_id=oid, ts=int(ts),
                    yes_price_cents=px, count=count, is_taker=False, our_book_side=side,
                    side="yes" if side == "bid" else "no", action="buy", **kw)

    def test_a_lead_moved_by_an_unlogged_amend_still_counts(self):
        # 11/01: IND's bid lead logged 200 @ 30c, then went to 32c by an amend
        # with no new lead line, and was swept 200 @ 32c ten minutes later
        a, b = cm.day_window(date(2026, 10, 29))
        lines = [fair_lead("06:03:47", tk=self.T, px=30, best=29, fair=37)]
        leads = cm.parse_leads(lines, a, b)["leads"]
        orders = [self._row("place", "A", _ts(6, 3, 50), 30, 200),
                  self._row("amend", "A", _ts(6, 5, 44), 32, 200, total_count=200.0)]
        fill = self._fill("A", _ts(6, 15, 44), 32, 200.0)
        self.assertEqual(cm.lead_fills([fill], leads), [])      # the logged price alone
        got = cm.lead_fills([fill], leads, orders)
        self.assertEqual([(x["px"], x["count"], x["kind"]) for x in got], [(32.0, 200.0, "fair")])
        # an amend in the fill's own second (a fill row keeps whole seconds):
        # KXGOOGVREQ-02NOV26-T11P0's 600 @ 27c rung was led to 33c at
        # 08:05:56.4 on 10/31 and filled 13 @ 33c that second
        lines.append(fair_lead("08:05:53", tk="KXG-1", px=33, best=27, fair=57))
        leads = cm.parse_leads(lines, a, b)["leads"]
        orders += [self._row("place", "G", _ts(7, 53, 52), 27, 600, t="KXG-1"),
                   self._row("amend", "G", _ts(8, 5, 56) + 0.4, 33, 600, t="KXG-1",
                             total_count=600.0)]
        got = cm.lead_fills([fill, self._fill("G", _ts(8, 5, 56), 33, 13.0, t="KXG-1")],
                            leads, orders)
        self.assertEqual([(x["ticker"], x["px"]) for x in got], [(self.T, 32.0), ("KXG-1", 33.0)])

    def test_a_rung_behind_the_lead_or_set_before_it_does_not_count(self):
        a, b = cm.day_window(date(2026, 10, 29))
        leads = cm.parse_leads([fair_lead("06:00:00", tk=self.T, px=30, best=26, fair=40)],
                               a, b)["leads"]
        orders = [self._row("place", "R", _ts(5), 25, 60),           # a rung before the lead
                  self._row("place", "S", _ts(5), 30, 50),           # one at the lead's price
                  self._row("place", "A", _ts(6, 0, 5), 30, 200),    # the lead
                  self._row("amend", "R", _ts(6, 2), 25, 61, total_count=61.0)]
        fills = [self._fill("A", _ts(6, 10), 30, 200.0),             # the lead, swept...
                 self._fill("R", _ts(6, 10), 25, 61.0),              # ...with the rung behind it
                 self._fill("S", _ts(6, 20), 30, 50.0),              # in front once A is gone
                 self._fill("X", _ts(6, 30), 30, 5.0),               # no rows: at the lead price
                 self._fill("Y", _ts(6, 31), 31, 5.0),               # no rows: off it
                 self._fill("L", _ts(6, 32), 30, 5.0, client_order_id="imm-r1-h0001")]
        got = cm.lead_fills(fills, leads, orders)
        self.assertEqual([(x["count"], x["px"]) for x in got], [(200.0, 30.0), (5.0, 30.0)])
        # an order filled out earlier rests no more: S, set at the lead's
        # price while it led, is the front once A's fills retired it
        orders.append(self._row("amend", "S", _ts(6, 1), 30, 50, total_count=50.0))
        got = cm.lead_fills(fills, leads, orders)
        self.assertEqual([(x["count"], x["px"]) for x in got],
                         [(200.0, 30.0), (50.0, 30.0), (5.0, 30.0)])

    def test_the_report_reads_the_orders_rows_from_the_day_before(self):
        # STL's 10/30 shape: an ask lead logged at 70c before midnight UTC,
        # moved to 68c by an amend with no new lead line, picked off 167 @ 68c
        # the next morning; the order's rows are all in the day before's file
        t, d = "KXRAINWKND-26OCT25-STL", imm.STATUS_DIR
        with open(os.path.join(d, "incentive-mm-2026-10-25.log"), "w", encoding="utf-8") as f:
            f.write(fair_lead("23:45:00", tk=t, side="ask", px=70, best=72, fair=63, d=24))
            f.write(f"2026-10-25 06:00:00Z [IMM] fair lead {t} ask: off -- the weekend rain "
                    f"fair no longer puts it ahead of its own, or an order stepped ahead "
                    f"of it\n")
        with open(os.path.join(d, "orders_2026-10-24.jsonl"), "w", encoding="utf-8") as f:
            for r in (self._row("place", "P", _ts(23, 45, 3, d=24), 70, 200, side="ask", t=t),
                      self._row("amend", "P", _ts(23, 58, d=24), 68, 200, side="ask", t=t,
                                total_count=200.0)):
                f.write(json.dumps(r) + "\n")
        fill = self._fill("P", _ts(5, 39, 10, d=25), 68, 167.0, side="ask", t=t)
        with open(os.path.join(d, "fills_2026-10-25.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(fill) + "\n")
        ctx = cm.build_report(date(2026, 10, 25),
                              now=datetime(2026, 10, 26, 11, 55, tzinfo=timezone.utc))
        self.assertEqual([(x["ticker"], x["side"], x["count"], x["px"]) for x in ctx["fills"]],
                         [(t, "ask", 167.0, 68.0)])
        self.assertEqual(cm.lead_fills([fill], ctx["leads"]), [])   # the logged 70c alone
        self.assertIn("KXRAINWKND-26OCT25-STL sold 167 @ 68c", cm.render_text(ctx))


class TestMoney(unittest.TestCase):
    """The email leads with the money (Jack 2026-10-30: "clean up this email
    and make it clear the takeaway"): the reward each market accrued while it
    led, the lead fills marked to now, the locks, and their net."""

    def test_reward_while_leading_is_pro_rata_by_hour_and_counted_once(self):
        h0 = _ts(10)
        leads = {("T1", "bid"): {"spans": [[h0 + 1800, h0 + 5400]]},
                 ("T1", "ask"): {"spans": [[h0 + 3600, h0 + 5400]]},   # inside the bid's
                 ("T2", "ask"): {"spans": [[h0, h0 + 600]]}}
        hourly = {"T1": {int(h0 // 3600): 1.0, int(h0 // 3600) + 1: 2.0},
                  "T2": {int(h0 // 3600): 6.0}}
        r = cm.lead_rewards(leads, hourly)
        self.assertAlmostEqual(r["T1"], 0.5 * 1.0 + 0.5 * 2.0)   # half of each hour
        self.assertAlmostEqual(r["T2"], 1.0)                     # 10 of 60 minutes
        self.assertEqual(cm.lead_rewards(leads, {})["T1"], 0.0)

    def test_the_cache_marks_and_settlements_are_read(self):
        d = imm.STATUS_DIR
        a, b = cm.day_window(date(2026, 10, 29))
        hour = int(a // 3600) + 2
        with open(os.path.join(d, cm.HOURLY_CACHE_FILE), "w", encoding="utf-8") as f:
            json.dump({"cycle_log_2026-10-29.csv": {"sig": "x", "markets": {
                "T1": {str(hour): 0.75}}}}, f)
        hourly, covered = cm.load_hourly(a, b)
        self.assertEqual((hourly["T1"][hour], covered), (0.75, (hour + 1) * 3600.0))
        with open(os.path.join(d, "marks_2026-10-30.jsonl"), "w", encoding="utf-8") as f:
            for t, m in (("T1", 50.0), ("T2", 30.0), ("T1", 55.0)):
                f.write(json.dumps({"ticker": t, "mark_cents": m}) + "\n")
        with open(os.path.join(d, "settlements_2026-10-30.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"ticker": "T2", "result": "yes", "ts": _ts(1, d=30)}) + "\n")
        marks = cm.load_marks(a, _ts(12, d=30))
        self.assertEqual((marks["T1"], marks["T2"]), (55.0, 100.0))   # latest; settled
        fills = cm.value_fills([dict(ticker="T1", side="bid", count=100.0, px=40.0),
                                dict(ticker="T2", side="ask", count=10.0, px=60.0),
                                dict(ticker="T9", side="bid", count=5.0, px=10.0)], marks)
        self.assertEqual([f["usd"] for f in fills], [15.0, -4.0, None])

    def test_the_takeaway_nets_reward_fills_and_locks_without_double_counting(self):
        leads = {("T1", "bid"): {"spans": [[_ts(6), _ts(9)]], "kind": "comp", "px": 40,
                                 "best": 35, "implied": 50, "who": "T2's book",
                                 "leading_at_end": False},
                 ("W1", "ask"): {"spans": [[_ts(6), _ts(7)]], "kind": "fair", "px": 62,
                                 "best": 59, "implied": 57, "leading_at_end": True}}
        fills = [dict(ticker="T1", side="bid", count=100.0, px=40.0, kind="comp", ts=_ts(7),
                      mark=45.0, usd=5.0),
                 dict(ticker="W1", side="ask", count=200.0, px=62.0, kind="fair", ts=_ts(8),
                      mark=42.0, usd=40.0)]
        h = cm.hedge_summary([{"kind": "open", "job": "j1"},
                              {"kind": "done", "job": "j1", "ticker": "T1", "side": "bid",
                               "edge_c": 3.0, "count": 100}], [], _ts(12))
        ctx = dict(day="2026-10-29", leads=leads, groups=None, fills=fills, hedges=h, est={},
                   rewards={"T1": 1.25, "W1": 0.25}, now="2026-10-30T12:00:00+00:00")
        ctx["level"], ctx["reasons"] = cm.verdict(ctx)
        T = cm.totals(ctx)
        # T1's fill is locked: its +3c a contract counts once, in the locks
        self.assertEqual((T["comp"]["fills_usd"], T["fair"]["fills_usd"], T["locks"]),
                         (0.0, 40.0, 3.0))
        self.assertAlmostEqual(T["net"], 1.25 + 0.25 + 40.0 + 3.0)
        # (Jack 2026-10-31: "make it succinct and clearer") the subject in whole
        # dollars, half up; the email opens on the same sum, line by line
        self.assertEqual(cm.subject_for(ctx), "IMM leads 10/29: net +$45 (rewards +$2, 2 fills "
                                              "+$40, hedges +$3) | OK")
        text = cm.render_text(ctx)
        self.assertIn("NET +$44.50\n"
                      "     +$1.50  rewards on the led markets during their lead hours", text)
        self.assertIn("    +$40.00  2 fills on leads, valued at the latest marks (a hedged one counts "
                      "in the hedges)\n"
                      "             biggest: W1 sold 200 @ 62c at 04:00 ET, now 42c: +$40.00\n"
                      "     +$3.00  hedges completed", text)
        self.assertIn("$  1.25  T1 bid 40c (complement, led 3.0h)", text)
        self.assertIn("    +$40.00  W1 sold 200 @ 62c at 04:00 ET, now 42c  (fair: rides to "
                      "settlement)\n"
                      "     +$5.00  T1 bought 100 @ 40c at 03:00 ET, now 45c  (complement: "
                      "hedged, counted in the hedges)", text)

    def test_a_stuck_lock_names_its_market_what_is_left_and_its_dollars(self):
        # 10/29's: sold 12 @ 53c on KXAPRPOTUS, 12 of one sibling sold @ 25c
        job = {"id": "KXA-1-ask-x", "ticker": "KXA-1", "side": "ask", "kind": "me_ask",
               "count": 12.0, "price": 53.0, "at": _ts(9), "until": _ts(9, 10), "best": 2.1,
               "waiting": True,
               "legs": {"KXA-2": {"filled": 12.0, "value": 300.0, "fee": 4.0},
                        "KXA-3": {"filled": 0.0, "value": 0.0, "fee": 0.0}}}
        ctx = self._ctx(job)
        # (Jack 2026-10-30: "Yes, size-aware") -- it can lose $2.68 at worst:
        # a WATCH, not a PROBLEM
        self.assertEqual(ctx["level"], "WATCH")
        self.assertIn("KXA-1: a hedge half done for 3h -- we sold 12 @ 53c and 12 of KXA-2 "
                      "filled, the other legs not; worst case -$2.68, best +$9.32; its legs' "
                      "books are off the feed; its watch ended", ctx["reasons"][0])
        self.assertTrue(cm.subject_for(ctx).endswith(
            "| WATCH: 1 hedge half done 3h (worst -$3)"))
        self.assertIn("(a half-done hedge is a PROBLEM when it can lose $10 or more as it "
                      "stands, a WATCH under that)", cm.render_text(ctx))
        # the same lock on 200 contracts can lose $44.66: a PROBLEM
        big = dict(job, count=200.0,
                   legs={"KXA-2": {"filled": 200.0, "value": 5000.0, "fee": 66.0}})
        ctx = self._ctx(big)
        self.assertEqual(ctx["level"], "PROBLEM")
        self.assertIn("worst case -$44.66, best +$155.34", ctx["reasons"][0])
        self.assertTrue(cm.subject_for(ctx).endswith(
            "| PROBLEM: 1 hedge half done 3h (worst -$45)"))
        # one it cannot price (its legs' value unknown) stays a PROBLEM
        ctx = self._ctx(dict(job, legs={"KXA-2": {"filled": 12.0}}))
        self.assertEqual(ctx["level"], "PROBLEM")
        self.assertIn("its dollars could not be priced", ctx["reasons"][0])
        self.assertTrue(cm.subject_for(ctx).endswith("| PROBLEM: 1 hedge half done 3h"))

    def test_a_half_done_lock_whose_markets_settled_is_final_not_a_watch(self):
        # Jack 2026-10-31 ("make it succinct and clearer"): 10/30's email called
        # 10/29's KXAPRPOTUS lock half done for 44h, worst -$2.68, though its
        # markets had settled on 10/30 at that worst case (38.4 YES, 38.7 NO)
        job = {"id": "KXA-1-ask-x", "ticker": "KXA-1", "side": "ask", "kind": "me_ask",
               "count": 12.0, "price": 53.0, "at": _ts(9), "until": _ts(9, 10), "lead": False,
               "legs": {"KXA-2": {"filled": 12.0, "value": 300.0, "fee": 4.0},
                        "KXA-3": {"filled": 0.0, "value": 0.0, "fee": 0.0}}}

        def report(results):
            with tempfile.TemporaryDirectory() as d, mock.patch.object(imm, "STATUS_DIR", d):
                with open(os.path.join(d, imm.COMP_HEDGE_FILE), "w", encoding="utf-8") as f:
                    json.dump({"jobs": [job]}, f)
                with open(os.path.join(d, "settlements_2026-10-30.jsonl"), "w",
                          encoding="utf-8") as f:
                    for t, res in results.items():
                        f.write(json.dumps({"ticker": t, "result": res,
                                            "ts": "2026-10-30T16:12:02+00:00"}) + "\n")
                return cm.build_report(date(2026, 10, 30),
                                       now=datetime(2026, 10, 31, 11, 55, tzinfo=timezone.utc))
        ctx = report({"KXA-1": "yes", "KXA-2": "no"})
        self.assertEqual((ctx["level"], ctx["reasons"]), ("OK", []))
        # ...and what its legs did against the fill alone (Jack 2026-11-02: "Yes,
        # reword them" -- "its worst case" read as if the hedge lost the money)
        self.assertEqual(cm.notes(ctx), ["KXA-1: its half-done hedge settled at -$2.68; its "
                                         "filled legs added $2.96 (the fill alone: -$5.64)"])
        self.assertTrue(cm.subject_for(ctx).endswith("| OK"))
        self.assertIn("NEEDS A LOOK: nothing.\n"
                      "  FYI: KXA-1: its half-done hedge settled at -$2.68; its filled legs "
                      "added $2.96 (the fill alone: -$5.64)",
                      cm.render_text(ctx))
        # while one of its markets is open it is still half done: a WATCH
        ctx = report({"KXA-1": "yes"})
        self.assertEqual(ctx["level"], "WATCH")
        self.assertIn("KXA-1: a hedge half done for 51h", ctx["reasons"][0])

    def _ctx(self, job):
        h = cm.hedge_summary([], [job], _ts(12))
        ctx = dict(day="2026-10-29", leads={}, groups=None, fills=[], hedges=h, est={},
                   now=datetime.fromtimestamp(_ts(12), timezone.utc).isoformat())
        ctx["level"], ctx["reasons"] = cm.verdict(ctx)
        return ctx

    def test_each_lock_kind_is_priced_as_the_bot_floors_it(self):
        # (kind, price, count, legs) -> (worst, best) in dollars
        cases = [
            # sold 12 @ 53c, 12 of a sibling sold @ 25c: at most one wins
            (("me_ask", 53, 12, {"B": (12, 300, 4)}), (-2.68, 9.32)),
            # bought 100 @ 40c, 60 of the twin bought @ 55c
            (("pair_bid", 40, 100, {"B": (60, 3300, 5)}), (-13.05, 26.95)),
            # sold 100 @ 60c, 40 of an easier strike bought @ 30c
            (("ladder_ask", 60, 100, {"B": (40, 1200, 3)}), (-12.03, 87.97)),
            # bought 100 @ 40c, 70 of a harder strike sold @ 30c
            (("ladder_bid", 40, 100, {"B": (70, 2100, 3)}), (-19.03, 80.97)),
        ]
        for args, (worst, best) in cases:
            got = cm.lock_outcomes(*args)
            self.assertAlmostEqual(got[0], worst, places=6, msg=args[0])
            self.assertAlmostEqual(got[1], best, places=6, msg=args[0])
            # the worst case is the bot's own lock floor for the whole fill
            kind, px, q, legs = args
            self.assertAlmostEqual(imm.lock_plan(kind, px, q, {}, legs)[0] * q / 100.0, worst,
                                   places=6, msg=kind)
        self.assertIsNone(cm.lock_outcomes(None, 50, 10, {}))
        # once all of its markets settle, a lock lands on one of those cases
        for (kind, px, q, legs), results, want in (
                (("me_ask", 53, 12, {"B": (12, 300, 4)}), {"A": 100.0, "B": 0.0}, -2.68),
                (("me_ask", 53, 12, {"B": (12, 300, 4)}), {"A": 0.0, "B": 0.0}, 9.32),
                (("pair_bid", 40, 100, {"B": (60, 3300, 5)}), {"A": 0.0, "B": 100.0}, -13.05),
                (("ladder_ask", 60, 100, {"B": (40, 1200, 3)}), {"A": 100.0, "B": 100.0},
                 -12.03),
                (("ladder_bid", 40, 100, {"B": (70, 2100, 3)}), {"A": 0.0, "B": 0.0}, -19.03),
                (("ladder_bid", 40, 100, {"B": (70, 2100, 3)}), {"A": 100.0, "B": 0.0}, 80.97)):
            self.assertAlmostEqual(cm.settled_outcome(kind, "A", px, q, legs, results), want,
                                   places=6, msg=(kind, results))
        # ...and has no final dollars while one of them is open
        self.assertIsNone(cm.settled_outcome("me_ask", "A", 53, 12, {"B": (12, 300, 4)},
                                             {"A": 100.0}))

    def test_a_lock_that_gave_up_is_priced_from_its_rows(self):
        d = imm.STATUS_DIR
        job = f"KXA-1-ask-abcd1234-{int(_ts(9, d=18))}"
        with open(os.path.join(d, "comp_hedge_2026-10-18.jsonl"), "w", encoding="utf-8") as f:
            for r in ({"ts": "2026-10-18T09:00:00+00:00", "kind": "open", "job": job,
                       "ticker": "KXA-1", "side": "ask", "lock": "me_ask", "lead": False,
                       "count": 12.0, "px": 53.0, "legs": ["KXA-2", "KXA-3"]},
                      {"ts": "2026-10-18T09:30:00+00:00", "kind": "leg_fill", "job": job,
                       "ticker": "KXA-2", "count": 5.0, "px": 25.0, "order_id": "o1"},
                      {"ts": "2026-10-18T09:40:00+00:00", "kind": "leg_fill", "job": "other",
                       "ticker": "KXA-2", "count": 50.0, "px": 25.0, "order_id": "o9"},
                      {"ts": "2026-10-18T10:00:00+00:00", "kind": "leg_fill", "job": job,
                       "ticker": "KXA-2", "count": 7.0, "px": 25.0, "order_id": "o2"}):
                f.write(json.dumps(r) + "\n")
        with open(os.path.join(d, "comp_hedge_2026-10-20.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"ts": "2026-10-20T09:00:30+00:00", "kind": "expired",
                                "job": job, "ticker": "KXA-1", "lock": "me_ask",
                                "legs": {"KXA-2": 12.0}}) + "\n")
        # 12 sold @ 25c in two fills, each booked the bot's maker fee (2c + 3c)
        fee = (imm.taker_fee_cents(25, 5, imm.LOCK_MAKER_FEE_MULT)
               + imm.taker_fee_cents(25, 7, imm.LOCK_MAKER_FEE_MULT))
        worst, best = cm.gave_up_outcome({"ts": "2026-10-20T09:00:30+00:00", "job": job,
                                          "lock": "me_ask"})
        self.assertAlmostEqual(worst, (53 * 12 + 300 - fee - 1200) / 100.0)
        self.assertAlmostEqual(best, (53 * 12 + 300 - fee) / 100.0)
        self.assertIsNone(cm.gave_up_outcome({"ts": "2026-10-20T09:00:30+00:00", "job": "j"}))
        ctx = cm.build_report(date(2026, 10, 20),
                              now=datetime(2026, 10, 21, 11, 55, tzinfo=timezone.utc))
        self.assertEqual(ctx["level"], "WATCH")
        self.assertIn("KXA-1: its hedge gave up half done -- the filled legs now ride as "
                      f"inventory; worst case {cm.usd(worst)}, best {cm.usd(best)}",
                      ctx["reasons"][0])
        self.assertTrue(cm.subject_for(ctx).endswith(
            f"| WATCH: 1 hedge gave up half done (worst {cm.usd0(worst)})"))


WALL = [(15, 13238.0), (16, 21.0)]
T50 = "KXFOO-26NOV02-T50"
T51, T52, T53, T54 = (f"KXFOO-26NOV02-T{n}" for n in (51, 52, 53, 54))


def book(ts, ours=None, ahead=(), source="managed", tk=T50, side="bid"):
    """One book_depth row as the bot writes it (compact JSON, dollars): the
    lead side holds the 13,238-lot wall, our rung `ours` (price, size) and
    the external orders `ahead` [(price, size)], in that side's own cents."""
    lv = dict(WALL)
    for p, q in ([ours] if ours else []) + list(ahead):
        lv[p] = lv.get(p, 0.0) + q
    levels = [[f"{p / 100:.4f}", f"{q:.2f}"] for p, q in sorted(lv.items())]
    own = [[float(ours[0]), float(ours[1])]] if ours else []
    return json.dumps({
        "ts": round(ts, 3), "cycle_ts": "", "ticker": tk, "source": source, "fast": False,
        "unit": "dollars", "yes": levels if side == "bid" else [],
        "no": levels if side == "ask" else [],
        "own_yes_cents": own if side == "bid" else [], "own_no_cents": own if side == "ask" else [],
        "own_src": "resting_read", "target": 1000.0, "discount": 0.5, "pool_per_day": 10.0,
        "run_id": "r", "config_hash": "c"}, separators=(",", ":"))


def write_book(d, name, rows, tail=b""):
    os.makedirs(os.path.join(d, "book_depth"), exist_ok=True)
    with open(os.path.join(d, "book_depth", name), "wb") as f:
        f.write(gzip.compress(("\n".join(rows) + "\n").encode()) + tail)


def lead50(t, px=26, d=29):
    return lead(t, tk=T50, side="bid", px=px, best=16, implied=70,
                who="its harder strikes' books", verb="imply", d=d)


class TestOrdersAhead(unittest.TestCase):
    """Jack 2026-10-30: "Daily email report on leads", after "Hold at one
    half": every spell an order rested ahead of a lead, off the bot's own
    book_depth rows, with what the lead kept of its side and what the bot did."""

    def _run(self, lines, files):
        a, b = cm.day_window(date(2026, 10, 29))
        with tempfile.TemporaryDirectory() as d, mock.patch.object(imm, "STATUS_DIR", d):
            for name, rows, *tail in files:
                write_book(d, name, rows, *tail)
            leads = cm.parse_leads(lines, a, b)["leads"]
            return leads, cm.orders_ahead(leads, a, b)

    def test_spells_are_held_fought_chased_or_stood_down(self):
        lines = [lead50("05:00:00"),
                 lead50("05:01:40", px=32),          # the fight's note, in the row's second
                 "2026-10-29 05:04:00Z [IMM] comp lead KXFOO-26NOV02-T50 bid: off -- its "
                 "harder strikes' books no longer put it ahead of its own, or an order "
                 "stepped ahead of it\n"]
        rows = [book(_ts(5, 0, 20), (26, 200)),                       # alone: no spell
                book(_ts(5, 0, 40), (26, 200), [(27, 31)]),           # a 31-lot jumper
                book(_ts(5, 1, 0), (26, 200), [(27, 31)]),
                book(_ts(5, 1, 0), (40, 999), [(41, 5)], source="candidate"),   # not the loop's
                book(_ts(5, 1, 20), (26, 200)),                       # it left: HELD
                book(_ts(5, 1, 40), (26, 200), [(27, 300)]),          # 300 move the reference
                book(_ts(5, 2, 0), (32, 200), [(27, 300)]),           # FOUGHT +6
                book(_ts(5, 2, 20), (32, 200), [(33, 31)]),
                book(_ts(5, 2, 40), (34, 200)),                       # CHASED +2 (no note)
                book(_ts(5, 3, 20), (34, 160), [(35, 31)]),           # a cap trims the lead
                book(_ts(5, 3, 40), (34, 120), [(35, 31)]),           # ...any size at its price
                book(_ts(5, 4, 20), (34, 120), [(35, 31)]),           # off: stood down
                book(_ts(5, 4, 40), (34, 120), [(35, 31)], tk="KXOTHER-1")]
        leads, res = self._run(lines, [("book_depth_2026-10-29_r1.jsonl.gz", rows)])
        ev = sorted(res["events"], key=lambda e: e["ts"])
        self.assertEqual([(e["outcome"], e["top"], e["moved"]) for e in ev],
                         [("held", 26, 0), ("fought", 26, 6), ("fought", 32, 2),
                          ("gone", 34, None)])
        self.assertAlmostEqual(ev[0]["kept"], 200 / (231 + 21 / 2 ** 10 + 13238 / 2 ** 11), 4)
        self.assertEqual(ev[0]["ahead"], 31)
        self.assertLess(ev[1]["kept"], 0.5)
        self.assertGreater(ev[2]["kept"], 0.5)
        self.assertEqual(res["rows"], 11)                    # the loop's rows of T50 only
        S = cm.ahead_summary(ev, 0.5)
        self.assertEqual({k: len(v) for k, v in S.items()},
                         dict(held=1, fought=1, joined=0, chased=1, under=0, down=0,
                              gone=1))
        # with no bar, each spell against the bar of its time: these predate
        # the hold-always rule, so the half bar
        self.assertEqual({k: len(v) for k, v in cm.ahead_summary(ev).items()},
                         {k: len(v) for k, v in S.items()})
        self.assertEqual(cm.bar_at(_ts(5)), cm.HALF_BAR)
        self.assertEqual(cm.bar_at(cm.HOLD_ALWAYS_SINCE), cm.hold_bar())
        self.assertEqual(cm.hold_bar(), 0.0)                             # Jack 11/01
        with mock.patch.object(imm, "COMP_LEAD_HOLD_SHARE", 0.95):     # the old bar
            self.assertEqual(cm.hold_bar(), 0.95)
        with mock.patch.object(imm, "COMP_LEAD_HOLD_SMALL", False):
            self.assertGreater(cm.hold_bar(), 1.0)

    def test_files_read_in_run_order_and_a_restart_does_not_end_a_spell(self):
        lines = [lead50("05:00:00"),
                 "2026-10-29 05:05:00Z === incentive_mm_v1.2 run=b mode=LIVE config=y ===\n",
                 lead50("05:06:00")]
        run_a = [book(_ts(5, 4, 0), (26, 200)), book(_ts(5, 4, 40), (26, 200), [(27, 31)])]
        part = [book(_ts(5, 4, 50), (26, 200), [(27, 31)])]
        run_b = [book(_ts(5, 5, 30), (26, 200), [(27, 31)]),     # handed over, not yet re-noted
                 book(_ts(5, 6, 20), (26, 200), [(27, 31)]),
                 book(_ts(5, 6, 40), (26, 200))]
        # "aaaa" (the later run) sorts first by name; a truncated tail member is
        # what a hard kill leaves
        _leads, res = self._run(lines, [
            ("book_depth_2026-10-29_bbbb.jsonl.gz", run_a, b"\x1f\x8b\x08\x00broken"),
            ("book_depth_2026-10-29_bbbb.p1.jsonl.gz", part),
            ("book_depth_2026-10-29_aaaa.jsonl.gz", run_b)])
        self.assertEqual([(e["outcome"], e["ts"], e["last"]) for e in res["events"]],
                         [("held", _ts(5, 4, 40), _ts(5, 6, 20))])
        self.assertEqual((res["files"], res["rows"]), (3, 6))

    def test_the_section_and_the_takeaway(self):
        lines = [lead50("05:00:00"), lead50("05:01:40", px=32)]
        rows = [book(_ts(5, 0, 40), (26, 200), [(27, 31)]),
                book(_ts(5, 1, 20), (26, 200)),
                book(_ts(5, 1, 40), (26, 200), [(27, 300)]),
                book(_ts(5, 2, 0), (32, 200), [(27, 300)]),
                book(_ts(5, 2, 20), (32, 200), [(33, 31)]),
                book(_ts(5, 2, 40), (34, 200))]
        leads, res = self._run(lines, [("book_depth_2026-10-29_r1.jsonl.gz", rows)])
        h = cm.hedge_summary([], [], _ts(12))
        ctx = dict(day="2026-10-29", leads=leads, groups=None, fills=[], hedges=h, est={},
                   ahead=res)
        ctx["level"], ctx["reasons"] = cm.verdict(ctx)
        with mock.patch.object(imm, "COMP_LEAD_HOLD_SHARE", 0.5):        # the half bar's day
            text = cm.render_text(ctx)
        self.assertIn("ORDERS IN FRONT OF A LEAD: 3 times, on 1 lead side (one spell at one lead "
                      "price, however the orders in front came and went)\n"
                      "  rule: a lead stays put while it keeps 50% of its side, and moves up "
                      "toward the model below that", text)
        self.assertIn("  held 1: stayed put, kept a median 84% of its side (lowest 84%), a median "
                      "31 lots in front", text)
        self.assertIn("  fought 1: kept under 50%, moved up a median 6c toward the model (6c in "
                      "all; a median 300 lots in front)", text)
        self.assertIn("  chased 1: moved up though it kept 50% or more, a median 2c toward the "
                      "model (2c in all; a median 31 lots in front); all of them before the rule "
                      "went live", text)
        self.assertIn(f"    {T50} bid (complement): 3 -- held 1 (84%-84%), fought 1, chased 1",
                      text)
        self.assertTrue(text.isascii())
        # since the half-side hold, a chase is not expected: the line says none
        ctx["ahead"] = dict(res, events=[e for e in res["events"] if e["moved"] != 2])
        with mock.patch.object(imm, "COMP_LEAD_HOLD_SHARE", 0.5):
            self.assertIn("  chased 0: none moved up while it kept 50% of its side",
                          cm.render_text(ctx))
        # a scan that failed says so; a report built without one has no section
        ctx["ahead"] = {"events": [], "files": 0, "rows": 0, "error": "OSError('x')"}
        self.assertIn("  not read: OSError('x')", cm.render_text(ctx))
        del ctx["ahead"]
        self.assertNotIn("ORDERS IN FRONT", cm.render_text(ctx))

    def test_a_day_across_the_hold_always_rule(self):
        # Jack 2026-11-01: "Yes, hold always". Spells the bot acted on before
        # the rule went live read against the half bar, the rest against
        # any share: a move up is then a chase, a stay under real size a hold
        lines = [lead50("05:00:00"), lead50("05:01:40", px=32)]
        rows = [book(_ts(5, 0, 40), (26, 200), [(27, 31)]),
                book(_ts(5, 1, 20), (26, 200)),                       # held (84%)
                book(_ts(5, 1, 40), (26, 200), [(27, 300)]),
                book(_ts(5, 2, 0), (32, 200), [(27, 300)]),           # fought +6, at the half bar
                book(_ts(5, 2, 20), (32, 200), [(33, 31)]),
                book(_ts(5, 2, 40), (34, 200)),                       # +2 since: a chase
                book(_ts(5, 3, 0), (34, 200), [(35, 300)]),
                book(_ts(5, 3, 20), (34, 200), [(35, 300)]),
                book(_ts(5, 3, 40), (34, 200))]                       # held at 25%
        leads, res = self._run(lines, [("book_depth_2026-10-29_r1.jsonl.gz", rows)])
        h = cm.hedge_summary([], [], _ts(12))
        ctx = dict(day="2026-10-29", leads=leads, groups=None, fills=[], hedges=h, est={},
                   ahead=res)
        ctx["level"], ctx["reasons"] = cm.verdict(ctx)
        went = _ts(5, 2, 10)                 # the half bar from 04:00, any share from 05:02:10
        when = datetime.fromtimestamp(went, timezone.utc).astimezone(imm.ET)
        since = f"{when:%H:%M} ET {when:%m/%d}"
        with mock.patch.object(cm, "HOLD_ALWAYS_SINCE", went), \
                mock.patch.object(cm, "HOLD_HALF_SINCE", _ts(4)):
            S = cm.ahead_summary(res["events"])
            self.assertEqual({k: len(v) for k, v in S.items()},
                             dict(held=2, fought=1, joined=0, chased=1, under=0, down=0,
                                  gone=0))
            text = cm.render_text(ctx)
            self.assertIn("  rule: a lead stays put whatever rests in front of it (Jack 11/01: "
                          f"\"Yes, hold always\"); until {since} it held while it kept 50% of "
                          "its side and moved up below that", text)
            self.assertIn("  fought 1: kept under 50%, moved up a median 6c toward the model (6c "
                          "in all; a median 300 lots in front); all of them before the "
                          f"hold-always rule went live ({since})", text)
            self.assertIn("  chased 1: moved up though the rule held it, a median 2c toward the "
                          "model (2c in all; a median 31 lots in front)\n", text)
            self.assertIn(f"    {T50} bid (complement): 4 -- held 2 (25%-84%), fought 1, "
                          "chased 1", text)
            ctx["ahead"] = dict(res, events=[e for e in res["events"] if e["moved"] != 2])
            self.assertIn("  chased 0: no lead moved up for an order in front",
                          cm.render_text(ctx))
        # a day wholly under the rule names no half bar
        with mock.patch.object(cm, "HOLD_ALWAYS_SINCE", _ts(4)):
            self.assertIn("  rule: a lead stays put whatever rests in front of it (Jack 11/01: "
                          "\"Yes, hold always\")\n", cm.render_text(ctx))

    def _joins(self):
        """12/30's shapes under the join rule: a lead behind 1,000 lots keeps
        nothing and joins the best price; the best moves up as the bot acts
        and the lead joins it there (T51); it goes past the best (T52); a lead
        that kept a real share moves up (T53); one that keeps nothing and
        stays, the best past its cap (T54)."""
        lines = [lead50("05:00:00")]
        for tk in (T51, T52, T53, T54):
            lines.append(lead("05:00:00", tk=tk, side="bid", px=26, best=16, implied=70,
                              who="its harder strikes' books"))
        rows = [book(_ts(5, 0, 20), (26, 200), [(27, 1000)]),
                book(_ts(5, 0, 40), (27, 200), [(27, 1000)]),                 # JOINED +1
                book(_ts(5, 1, 0), (27, 200), [(28, 1000)]),
                book(_ts(5, 1, 20), (28, 200), [(28, 1000)]),                 # JOINED +1
                book(_ts(5, 2, 0), (26, 200), [(27, 1000)], tk=T51),
                book(_ts(5, 2, 20), (28, 200), [(28, 1000)], tk=T51),         # JOINED +2
                book(_ts(5, 3, 0), (26, 200), [(27, 1000)], tk=T52),
                book(_ts(5, 3, 20), (28, 200), [(27, 1000)], tk=T52),         # past it: a chase
                book(_ts(5, 4, 0), (26, 200), [(27, 31)], tk=T53),
                book(_ts(5, 4, 20), (27, 200), [(27, 31)], tk=T53),           # it kept 84%: a chase
                book(_ts(5, 5, 0), (26, 200), [(27, 1000)], tk=T54),
                book(_ts(5, 5, 20), (26, 200), [(27, 1000)], tk=T54)]         # held
        return self._run(lines, [("book_depth_2026-10-29_r1.jsonl.gz", rows)])

    def test_a_lead_that_joins_the_top_is_not_a_chase(self):
        # Jack 2026-12-31: "Yes", to a line of their own for the moves the
        # bot's join rule makes (12/30: 16 "moved up though the rule held it",
        # every one a lead that kept nothing behind ~1,000 lots)
        leads, res = self._joins()

        def ctx(events=None):
            c = dict(day="2026-10-29", leads=leads, groups=None, fills=[],
                     hedges=cm.hedge_summary([], [], _ts(12)), est={},
                     ahead=res if events is None else dict(res, events=events))
            c["level"], c["reasons"] = cm.verdict(c)
            return c

        with mock.patch.object(cm, "HOLD_HALF_SINCE", _ts(2)), \
                mock.patch.object(cm, "HOLD_ALWAYS_SINCE", _ts(3)), \
                mock.patch.object(cm, "JOIN_TOP_SINCE", _ts(4)):
            S = cm.ahead_summary(res["events"])
            self.assertEqual(sorted((e["t"], e["top"], e["moved"]) for e in S["joined"]),
                             [(T50, 26, 1), (T50, 27, 1), (T51, 26, 2)])
            self.assertEqual(sorted((e["t"], e["moved"]) for e in S["chased"]),
                             [(T52, 2), (T53, 1)])
            self.assertEqual([e["t"] for e in S["held"]], [T54])
            text, page = cm.render_text(ctx()), cm.render_html(ctx())
            self.assertIn("  rule: a lead stays put whatever rests in front of it (Jack 11/01: "
                          "\"Yes, hold always\"); one keeping under 1% of its side there moves up "
                          "to join the best price, never ahead of it (Jack 12/03: \"join top\")\n",
                          text)
            self.assertIn("  joined 3: kept under 1% of its side, moved up to share the best "
                          "price, a median 1c toward the model (4c in all; a median 1,000 lots in "
                          "front)\n", text)
            self.assertIn("  chased 2: moved up though the rule held it, a median 2c toward the "
                          "model (3c in all; a median 516 lots in front)\n", text)
            self.assertIn(f"    {T50} bid (complement): 2 -- held 0, joined 2\n", text)
            self.assertTrue(text.isascii())
            self.assertIn("kept under 1% of its side, moved up to share the best price, a median "
                          "1c toward the model", page)
            self.assertIn("one keeping under 1% of its side there moves up to join the best price",
                          page)
            self.assertIn("held 0, joined 2", page)
            # joins alone: the chase line says no OTHER lead moved up
            joins = ctx(S["joined"])
            self.assertIn("  chased 0: no other lead moved up for an order in front\n",
                          cm.render_text(joins))
            self.assertIn("no other lead moved up for an order in front", cm.render_html(joins))
            # the bot's rule switched off: every move up is a chase again
            with mock.patch.object(imm, "COMP_LEAD_JOIN_TOP_SHARE", 0.0):
                S = cm.ahead_summary(res["events"])
                self.assertEqual((len(S["joined"]), len(S["chased"])), (0, 5))
                self.assertNotIn("join top", cm.render_text(ctx()))
            # under a half bar the bot fights before it would join
            S = cm.ahead_summary(res["events"], 0.5)
            self.assertEqual((len(S["fought"]), len(S["joined"]), len(S["chased"])), (4, 0, 1))
        # a day before the join rule went live names no join
        with mock.patch.object(cm, "HOLD_ALWAYS_SINCE", _ts(3)):
            self.assertEqual(cm.ahead_summary(res["events"])["joined"], [])
            self.assertNotIn("join top", cm.render_text(ctx()))
        self.assertEqual(cm.JOIN_TOP_SINCE,
                         datetime(2026, 12, 3, 1, 38, 26, tzinfo=timezone.utc).timestamp())


class TestHtml(unittest.TestCase):
    """The HTML part (Jack 2026-11-30: "fix the join wait email and leads
    email, to be more like the night quotes and cheap books email so its
    clear and easy to read"): the text's numbers, laid out as tables."""

    def _ctx(self, fills=None, rows=None, leads=None):
        leads = leads if leads is not None else {
            ("T1", "bid"): {"spans": [[_ts(6), _ts(9)]], "kind": "comp", "px": 40, "best": 35,
                            "implied": 50, "who": "T2's book", "leading_at_end": False},
            ("W1", "ask"): {"spans": [[_ts(6), _ts(7)]], "kind": "fair", "px": 62, "best": 59,
                            "implied": 57, "leading_at_end": True}}
        fills = fills if fills is not None else [
            dict(ticker="T1", side="bid", count=100.0, px=40.0, kind="comp", ts=_ts(7),
                 mark=45.0, usd=5.0),
            dict(ticker="W1", side="ask", count=150.0, px=62.0, kind="fair", ts=_ts(8),
                 mark=42.0, usd=30.0),
            dict(ticker="W1", side="ask", count=50.0, px=62.0, kind="fair", ts=_ts(8, 2),
                 mark=42.0, usd=10.0)]
        h = cm.hedge_summary(rows if rows is not None else [
            {"kind": "open", "job": "j1"},
            {"kind": "done", "job": "j1", "ticker": "T1", "side": "bid", "edge_c": 3.0,
             "count": 100}], [], _ts(12))
        ctx = dict(day="2026-10-29", leads=leads, groups=(125, 78), fills=fills, hedges=h,
                   est={}, rewards={"T1": 1.25, "W1": 0.25}, now="2026-10-30T12:00:00+00:00")
        ctx["level"], ctx["reasons"] = cm.verdict(ctx)
        return ctx

    def test_the_sections_and_the_money_match_the_text(self):
        ctx = self._ctx()
        page = cm.render_html(ctx)
        for s in ("Leads: Thu Oct 29 (ET)", "Status: <b style=", ">OK</b>", "What needs a look",
                  "Fills on leads", "Top earners while leading", "Hedges on other fills",
                  "Complement leads by event", "Fair leads by event", "Counts: complement 1 sides",
                  "IMM_FAIR_LEAD=dry|off the fair leads."):
            self.assertIn(s, page)
        T = cm.totals(ctx)
        self.assertAlmostEqual(T["net"], 44.5)
        # the All row ends on the subject's net, bold; the hedges only there
        all_row = page[page.index("<b>All</b>"):]
        all_row = all_row[:all_row.index("</tr>")]
        self.assertIn(f"<b><span style=\"color:{cm.GOOD}\">{cm.usd(T['net'])}</span></b>", all_row)
        self.assertIn(cm.usd(T["locks"]), all_row)
        self.assertIn("NET +$44.50", cm.render_text(ctx))
        # partial fills at one price are one row: W1's 150 + 50 at 62c
        fl = page[page.index("Fills on leads"):page.index("Top earners while leading")]
        self.assertIn("<td style=\"" + cm.S_TD + "\">200</td>", fl)
        self.assertEqual(fl.count(">W1</td>"), 1)
        self.assertLess(fl.index(">W1</td>"), fl.index(">T1</td>"))      # biggest first
        self.assertIn("04:00-04:02", page)
        self.assertIn("hedged, counted in the hedges", page)
        self.assertTrue(page.isascii())

    def test_escaping_an_empty_day_and_a_failed_scan(self):
        bad = "KX<B>-1"
        ctx = self._ctx(fills=[dict(ticker=bad, side="ask", count=5.0, px=10.0, kind="fair",
                                    ts=_ts(7), mark=None, usd=None)],
                        leads={(bad, "ask"): {"spans": [[_ts(6), _ts(9)]], "kind": "fair",
                                              "px": 10, "best": 12, "implied": 30,
                                              "leading_at_end": True}})
        ctx["ahead"] = {"events": [], "files": 0, "rows": 0, "error": "OSError('<x>')"}
        page = cm.render_html(ctx)
        self.assertNotIn(bad, page)
        self.assertIn("KX&lt;B&gt;-1", page)
        self.assertIn("Not read: OSError('&lt;x&gt;').", page)
        self.assertIn("no price", page)
        empty = self._ctx(fills=[], rows=[], leads={})
        empty["rewards"] = {}
        page = cm.render_html(empty)
        self.assertIn("No fills on leads.", page)
        self.assertIn("<p style=\"" + cm.S_P + "\">Nothing.</p>", page)
        self.assertNotIn("Orders in front", page)
        self.assertNotIn("leads by event", page)

    def test_main_sends_the_page_and_writes_it_with_html(self):
        ctx = self._ctx()
        sent = {}

        class FakeAlerter:
            enabled = True

            def __init__(self, *a, **k):
                pass

            def send_message(self, body, subject="", html=None):
                sent.update(body=body, subject=subject, html=html)
                return True

        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(imm, "STATUS_DIR", d), \
                mock.patch.object(cm, "build_report", return_value=ctx), \
                mock.patch.object(cm, "low_priority"), \
                mock.patch.object(imm, "Alerter", FakeAlerter):
            out = os.path.join(d, "page.html")
            self.assertEqual(cm.main(["--test", "--day", "2026-10-29", "--html", out]), 0)
            with open(out, encoding="utf-8") as f:
                self.assertEqual(f.read(), sent["html"])
        self.assertEqual(sent["body"], cm.render_text(ctx))
        self.assertEqual(sent["subject"], cm.subject_for(ctx))
        self.assertIn("Fills on leads", sent["html"])
        # a page that cannot be built leaves the text to go alone
        sent.clear()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(imm, "STATUS_DIR", d), \
                mock.patch.object(cm, "build_report", return_value=ctx), \
                mock.patch.object(cm, "low_priority"), \
                mock.patch.object(cm, "render_html", side_effect=KeyError("x")), \
                mock.patch.object(imm, "Alerter", FakeAlerter):
            self.assertEqual(cm.main(["--test", "--day", "2026-10-29"]), 0)
        self.assertIsNone(sent["html"])
        self.assertEqual(sent["body"], cm.render_text(ctx))


class TestRecord(unittest.TestCase):
    """THE RECORD (Jack 2026-12-01: "make this email more clear. what's the
    lifetime PnL of leads? how has it trended, maybe a chart? how does it
    perform by family? which events / families need to be pulled, etc"):
    every day's leads in a ledger, every day valued again each morning, by
    family / source / series / event, what to pull, and a chart."""

    NOW = datetime(2026, 11, 13, 12, 55, tzinfo=timezone.utc)
    NO_HOURS = {"cycle_log_2026-01-01.csv": {"markets": {}}}    # a cache read, no hours led

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="imm_lead_record_test_")
        for target, attr, value in ((imm, "STATUS_DIR", self.d),
                                    (cm, "family_of", lambda s: {"KXBAD": "F1", "KXGOOD": "F1",
                                                                 "KXONE": "F2", "KXOLD": "F3",
                                                                 "KXTOKENUSE": "F1"}.get(s, s))):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def row(day, sides=(), fills=(), locks=0.0):
        """sides: (ticker, side, kind, who, from hour, to hour of the ET day);
        fills: (ticker, side, count, YES cents, locked)."""
        a, _b = cm.day_window(date.fromisoformat(day))
        return dict(day=day, sides={f"{t}|{s}": dict(kind=k, who=w, px=50, at_end=False,
                                                     spans=[[a + h0 * 3600, a + h1 * 3600]])
                                    for t, s, k, w, h0, h1 in sides},
                    fills=[dict(ticker=t, side=s, ts=a + 3600, count=c, px=px, kind="fair",
                                locked=lk) for t, s, c, px, lk in fills],
                    lead_locks=locks, other_locks=0.0)

    def test_a_day_is_rebuilt_from_its_files_plain_or_gz(self):
        with gzip.open(os.path.join(self.d, "incentive-mm-2026-10-29.log.gz"), "wt",
                       encoding="utf-8") as f:
            f.write("2026-10-29 05:00:00Z === incentive_mm (run x) ===\n")
            f.write("2026-10-29 05:00:01Z [IMM] something else entirely\n")
            f.write(lead("06:00:00"))
        with gzip.open(os.path.join(self.d, "fills_2026-10-29.jsonl.gz"), "wt",
                       encoding="utf-8") as f:
            f.write(json.dumps({"ticker": "KXK-30-JDON", "side": "no", "action": "buy",
                                "count": 200.0, "is_taker": False, "yes_price_cents": 60,
                                "ts": _ts(7)}) + "\n")
            f.write(json.dumps({"ticker": "KXK-30-JDON", "side": "no", "action": "buy",
                                "count": 9.0, "is_taker": False, "yes_price_cents": 60,
                                "ts": _ts(4, 10, d=30)}) + "\n")      # past the window
        with open(os.path.join(self.d, "comp_hedge_2026-10-29.jsonl"), "w") as f:
            f.write(json.dumps({"kind": "done", "job": "j1", "edge_c": 2.0, "count": 50,
                                "ts": "2026-10-29T07:01:00+00:00"}) + "\n")
        r = cm.rebuild_row(date(2026, 10, 29), self.NOW)
        self.assertEqual(list(r["sides"]), ["KXK-30-JDON|ask"])
        sd = r["sides"]["KXK-30-JDON|ask"]
        self.assertEqual((sd["kind"], sd["who"], sd["px"], sd["at_end"]),
                         ("comp", "its 11 siblings' books", 60, True))
        self.assertEqual([(f["count"], f["px"], f["locked"]) for f in r["fills"]],
                         [(200.0, 60.0, False)])
        self.assertEqual((r["lead_locks"], r["other_locks"]), (1.0, 0.0))
        self.assertIsNone(cm.rebuild_row(date(2026, 10, 27), self.NOW))   # no day logs
        cm.save_row(r)
        self.assertEqual(cm.load_ledger(date(2026, 10, 29)), [json.loads(json.dumps(r))])
        self.assertEqual(cm.load_ledger(date(2026, 10, 28)), [])

    def test_the_ledger_keeps_the_report_day_and_fills_in_missing_days(self):
        ctx = TestHtml._ctx(TestHtml())
        with open(os.path.join(self.d, "incentive-mm-2026-10-28.log"), "w",
                  encoding="utf-8") as f:
            f.write(lead("06:00:00", d=28))
        with mock.patch.object(cm, "LEDGER_SINCE", date(2026, 10, 26)):
            rows = cm.update_ledger(ctx, self.NOW, write=False)
            self.assertEqual([r["day"] for r in rows], ["2026-10-28", "2026-10-29"])
            self.assertFalse(os.path.exists(os.path.join(self.d, cm.LEDGER_SUBDIR)))
            # the report's day: a hedged fill is marked, its hedge's dollars kept
            day = rows[-1]
            self.assertEqual(sorted(day["sides"]), ["T1|bid", "W1|ask"])
            self.assertEqual([(f["ticker"], f["locked"]) for f in day["fills"]],
                             [("T1", True), ("W1", False), ("W1", False)])
            self.assertEqual(day["lead_locks"], 3.0)
            # written: both days; a run with no room rebuilds nothing
            cm.update_ledger(ctx, self.NOW)
            self.assertEqual([r["day"] for r in cm.load_ledger(date(2026, 10, 29))],
                             ["2026-10-28", "2026-10-29"])
            os.remove(cm.ledger_path("2026-10-28"))
            rows = cm.update_ledger(ctx, self.NOW, fill_max=0)
            self.assertEqual([r["day"] for r in rows], ["2026-10-29"])

    def test_every_day_is_valued_now_and_summed_by_family_source_and_event(self):
        a, _b = cm.day_window(date(2026, 11, 12))
        h0 = int(a // 3600)
        cache = {"cycle_log_2026-11-12.csv": {"markets": {
            "KXGOOD-26NOV-A": {str(h0): 1.0, str(h0 + 1): 1.0, str(h0 + 5): 7.0}}}}
        rows = [self.row("2026-11-12",
                         sides=[("KXGOOD-26NOV-A", "bid", "fair", "the Vercel fair", 0, 2),
                                ("KXGOOD-26NOV-A", "ask", "fair", "the book's 6h usual price",
                                 1, 2),
                                ("KXONE-26NOV-B", "ask", "comp", "its siblings' books", 0, 1)],
                         fills=[("KXGOOD-26NOV-A", "bid", 100.0, 40.0, False),
                                ("KXONE-26NOV-B", "ask", 10.0, 60.0, False),
                                ("KXONE-26NOV-B", "ask", 10.0, 60.0, True),
                                ("KXONE-26NOV-C", "ask", 5.0, 50.0, False)],
                         locks=4.0)]
        vals = {"KXGOOD-26NOV-A": (30.0, "held"), "KXONE-26NOV-B": (100.0, "settled")}
        with mock.patch.object(cm, "value_now", return_value=vals):
            rec = cm.record(rows, self.NOW, cache=cache)
        D = rec["days"][0]
        # 2h of KXGOOD at $1 an hour (the 7.0 hour was not led); bought 100 @ 40,
        # now 30: -$10; sold 10 @ 60, settled yes: -$4; the locked one counts in
        # the $4 hedge; KXONE-26NOV-C has no value
        self.assertEqual((D["rew"], D["fills_usd"], D["n"], D["unpriced"], D["locks"]),
                         (2.0, -14.0, 4, 1, 4.0))
        self.assertAlmostEqual(D["net"], -8.0)
        life = rec["windows"][-1][1]
        self.assertEqual((rec["windows"][-1][0], life["net"], life["days"]),
                         ("Since Nov 12", -8.0, 1))
        F = rec["groups"]["family"]
        self.assertEqual((F["F1"]["rew"], F["F1"]["fills_usd"], F["F1"]["net"]), (2.0, -10.0, -8.0))
        self.assertEqual((F["F2"]["net"], F["F2"]["unpriced"], F["F2"]["n"]), (-4.0, 1, 3))
        self.assertEqual(rec["groups"]["source"]["complement"]["markets"], {"KXONE-26NOV-B"})
        self.assertEqual(sorted(rec["groups"]["event"]), ["KXGOOD-26NOV", "KXONE-26NOV"])
        self.assertEqual(cm.lead_source("comp", ""), "complement")
        self.assertEqual(cm.lead_source("fair", "the book's 6h usual price"), "book")
        self.assertEqual(cm.lead_source("fair", "the rain fair"), "model")
        self.assertEqual(rec["sources"], {"held": 1, "settled": 1, "none": 1})
        self.assertIsNone(cm.record([], self.NOW, cache=self.NO_HOURS))

    def _days(self):
        """14 days to 11/13: KXBAD loses $20 on three days, KXGOOD (the same
        family) makes $100 once, KXONE loses $50 on one day, KXTOKENUSE (in
        IMM_LEAD_OFF_SERIES) loses $500, KXOLD lost $100 but last led 11/03."""
        rows, vals = [], {}
        for i in range(14):
            day = (date(2026, 10, 31) + timedelta(days=i)).isoformat()
            sides, fills = [], []

            def lose(ser, usd, t=None):
                t = t or f"{ser}-D{i}-X"
                sides.append((t, "bid", "fair", "the model", 0, 1))
                fills.append((t, "bid", 100.0, 50.0, False))
                vals[t] = (50.0 + usd, "settled")
            if i in (9, 11, 13):
                lose("KXBAD", -20.0)
            if i == 12:
                lose("KXGOOD", 100.0)
            if i == 10:
                lose("KXONE", -50.0)
            if i in (11, 12):
                lose("KXONE", 1.0)
            if i in (8, 9, 10):
                lose("KXTOKENUSE", -500.0 / 3)
            if i in (1, 2, 3):
                lose("KXOLD", -100.0 / 3)
            rows.append(self.row(day, sides=sides, fills=fills))
        return rows, vals

    def test_a_pull_needs_a_repeated_loss_on_a_series_still_leading(self):
        rows, vals = self._days()
        with mock.patch.object(cm, "value_now", return_value=vals), \
                mock.patch.object(imm, "LEAD_OFF_SERIES", ("KXTOKENUSE", "KXSHARE")):
            rec = cm.record(rows, self.NOW, cache=self.NO_HOURS)
            # F1 lost $560 for life, but $500 of it in KXTOKENUSE, already off:
            # as it leads today (KXBAD + KXGOOD) it made $40, so the series alone
            self.assertAlmostEqual(rec["groups"]["family"]["F1"]["net"], -460.0)
            self.assertAlmostEqual(rec["groups"]["live"]["F1"]["net"], 40.0)
            self.assertEqual([(p["level"], p["name"], p["series"]) for p in rec["pulls"]],
                             [("series", "KXBAD", ["KXBAD"])])
            self.assertEqual(rec["pulls"][0]["g"]["recent_down"], 3)
            # KXONE: -$48 lately, but one day carries it; KXOLD: not leading now
            self.assertEqual([(w["name"], w["why"]) for w in rec["watch"]],
                             [("KXONE", "one day: Nov 10 -$50 of the -$48")])
            self.assertEqual(cm.pull_switch(rec), "KXTOKENUSE,KXSHARE,KXBAD")
            self.assertEqual(cm.pull_new(rec), ["KXBAD"])
            self.assertEqual(cm._flag(rec, "F1"), "pull a series")
            self.assertEqual(cm._flag(rec, "F2"), "watch")
            self.assertEqual(cm._flag(rec, "F3"), "")
            # with the off list empty, F1 as a whole is down lately and for life,
            # on more than one day: the family is pulled, naming its losers
            with mock.patch.object(imm, "LEAD_OFF_SERIES", ()):
                rec = cm.record(rows, self.NOW, cache=self.NO_HOURS)
            self.assertEqual([(p["level"], p["name"], p["series"]) for p in rec["pulls"]],
                             [("family", "F1", ["KXTOKENUSE", "KXBAD"])])

    def test_the_subject_text_and_page_lead_with_the_record(self):
        rows, vals = self._days()
        ctx = TestHtml._ctx(TestHtml())
        with mock.patch.object(cm, "value_now", return_value=vals), \
                mock.patch.object(cm, "WORST_EVENTS", 20), \
                mock.patch.object(imm, "LEAD_OFF_SERIES", ("KXTOKENUSE",)):
            ctx["record"] = cm.record(rows, self.NOW, cache=self.NO_HOURS)
            ctx["chart"] = b"png"
            subject, text, page = cm.subject_for(ctx), cm.render_text(ctx), cm.render_html(ctx)
        life = ctx["record"]["windows"][-1][1]["net"]
        self.assertEqual(subject, f"IMM leads 10/29: net +$45 (rewards +$2, 3 fills +$40, hedges "
                                  f"+$3) | lifetime {cm.usd0(life)} since 10/31 | pull KXBAD | OK")
        for s in ("THE RECORD: every day since Oct 31", "PULL (lost $25+ in the last 14 days",
                  "  - KXBAD (series, F1): -$60 in the last 14 days",
                  "IMM_LEAD_OFF_SERIES=KXTOKENUSE,KXBAD in run_incentive_mm.ps1",
                  "To pull them: add KXBAD to LEAD_OFF_PULLED in incentive_mm.py",
                  "WATCH (still leading", "BY FAMILY (lifetime, worst first)",
                  "-$500 of it in series now off", "EVENTS THAT LOST MOST", "LEADING NOW",
                  "BY SOURCE (lifetime): model fair", "THE DAY: Thu 10/29", "NET +$44.50"):
            self.assertIn(s, text)
        self.assertLess(text.index("THE RECORD"), text.index("NET +$44.50"))
        for s in ("The record since Oct 31", f'src="cid:{cm.CHART_CID}"', ">Pull</h3>",
                  "<code>IMM_LEAD_OFF_SERIES=KXTOKENUSE,KXBAD</code>", ">Watch</b>",
                  "By family, since Oct 31", "Events that lost most", "By lead source",
                  "The day: Thu Oct 29", "Fills on leads", ">pull a series</b>"):
            self.assertIn(s, page)
        self.assertLess(page.index("By family"), page.index("The day: Thu Oct 29"))
        self.assertTrue(text.isascii() and page.isascii())
        # no chart, no image; no record, the day alone as before
        ctx["chart"] = None
        self.assertNotIn("cid:", cm.render_html(ctx))
        ctx["record"] = None
        self.assertNotIn("lifetime", cm.subject_for(ctx))
        self.assertNotIn("THE RECORD", cm.render_text(ctx))
        self.assertNotIn("The record since", cm.render_html(ctx))
        # nothing to pull reads as such
        rows2 = [self.row("2026-11-12", sides=[("KXGOOD-1-A", "bid", "fair", "x", 0, 1)])]
        with mock.patch.object(cm, "value_now", return_value={}):
            rec = cm.record(rows2, self.NOW, cache=self.NO_HOURS)
        self.assertIn("PULL: nothing", "\n".join(cm.record_text(rec, "2026-11-12")))

    def test_no_reward_cache_no_record_and_the_email_says_so(self):
        # 12/01 14:12Z: with the hourly cache deleted the record read every
        # day's reward as $0 -- "lifetime -$2,351 | pull Sports & awards"
        rows, vals = self._days()
        with mock.patch.object(cm, "value_now", return_value=vals), \
                self.assertRaises(RuntimeError):
            cm.record(rows, self.NOW)                 # no cache file in the sandbox
        ctx = TestHtml._ctx(TestHtml())
        ctx.update(record=None, record_error="the hourly reward cache could not be read",
                   covered_until=None)
        self.assertIn("THE RECORD: not built this morning (the hourly reward cache could not "
                      "be read).", cm.render_text(ctx))
        self.assertIn("rewards NOT counted", cm.render_text(ctx))
        page = cm.render_html(ctx)
        self.assertIn("The record was not built this morning</b>", page)
        self.assertIn("Rewards not counted</b>", page)

    def test_the_chart_is_a_png_from_two_days(self):
        rows, vals = self._days()
        with mock.patch.object(cm, "value_now", return_value=vals):
            rec = cm.record(rows, self.NOW, cache=self.NO_HOURS)
        png = cm.chart_png(rec)
        if png is None:
            self.skipTest("matplotlib is not installed")
        self.assertTrue(png.startswith(b"\x89PNG"))
        rec["days"] = rec["days"][:1]
        self.assertIsNone(cm.chart_png(rec))

    def test_main_sends_the_chart_inline_and_writes_it_beside_the_page(self):
        ctx = TestHtml._ctx(TestHtml())
        rows, vals = self._days()
        with mock.patch.object(cm, "value_now", return_value=vals):
            rec = cm.record(rows, self.NOW, cache=self.NO_HOURS)
        sent = []

        class FakeSMTP:
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def login(self, *a):
                pass

            def sendmail(self, frm, to, msg):
                sent.append((to, msg))

        class FakeAlerter:
            enabled = True
            _is_sms_gateway = staticmethod(lambda r: False)

            def __init__(self, *a, **k):
                pass

            def send_message(self, *a, **k):
                raise AssertionError("the chart goes by send_with_chart")

        with mock.patch.object(cm, "build_report", return_value=ctx), \
                mock.patch.object(cm, "update_ledger", return_value=rows), \
                mock.patch.object(cm, "record", return_value=rec), \
                mock.patch.object(cm, "chart_png", return_value=b"\x89PNGfake"), \
                mock.patch.object(cm, "low_priority"), \
                mock.patch.object(imm, "Alerter", FakeAlerter), \
                mock.patch.object(imm, "ALERT_RECIPIENTS", ["r1"]), \
                mock.patch("smtplib.SMTP_SSL", FakeSMTP):
            out = os.path.join(self.d, "page.html")
            self.assertEqual(cm.main(["--test", "--day", "2026-10-29", "--html", out]), 0)
            with open(out, encoding="utf-8") as f:
                local = f.read()
            with open(os.path.join(self.d, "page.png"), "rb") as f:
                self.assertEqual(f.read(), b"\x89PNGfake")
        self.assertIn('src="page.png"', local)
        self.assertEqual(len(sent), 1)
        to, msg = sent[0]
        self.assertEqual(to, ["r1"])
        self.assertIn("multipart/related", msg)
        self.assertIn("Content-ID: <leads_chart>", msg)
        import email
        self.assertIn("| pull KXBAD | OK",
                      " ".join(str(email.message_from_string(msg)["Subject"]).split()))

def ask_line(t, series, kind="book lead", paths="league auto (league_auto_series.json)", d=29):
    return (f"2026-10-{d} {t}Z [IMM] {kind}: {series} takes none -- a new family ({paths}) leads "
            f"only once Jack opts it in (IMM_LEAD_NEW_FAMILY_OK)\n")


class TestLeadAsks(unittest.TestCase):
    """NEW FAMILY SHAPES ASKING TO LEAD (Jack 2026-12-17: "give me a leads
    email alert when a new family shape wants to lead, with a recommendation"):
    the opt-in rule's log lines, by shape, each with a call; a shape asking
    for the first time leads the email and the subject."""

    LED = {"groups": {"series": {"KXPTS": dict(net=90.0, rew=104.0, fills_usd=-14.0, n=14, days=30,
                                               last="2026-10-28", sources={"book"},
                                               daily={"2026-10-20": 3.0})}}}

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="imm_lead_asks_email_test_")
        for target, attr, value in ((imm, "STATUS_DIR", self.d),
                                    (imm, "LEAD_NEW_FAMILY_OK", ("KXOLD",))):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)
        sh = lambda contract, src: {"category": "Sports", "contract": contract, "sources": [src],  # noqa: E731
                                    "frequency": "one_off", "strikes": ["greater"]}
        with open(os.path.join(self.d, "info_risk_verdicts.json"), "w", encoding="utf-8") as f:
            json.dump({"v": 1, "series": {
                "KXPTS": {"verdict": "open", "title": "Season <Points>", "shape": sh("STAT", "NHL")},
                "KXNOM": {"verdict": "open", "title": "Nominees", "shape": sh("NOM", "SAG")}}}, f)
        for day, rows in (("2026-10-27", [("KXPTS", 5.0), ("KXTHIN", 0.2)]),
                          ("2026-10-28", [("KXPTS", 5.0), ("KXTHIN", 0.2)]),
                          ("2026-10-29", [("KXPTS", 5.0), ("KXTHIN", 0.2), ("KXNOM", 2.0)])):
            self.hourly(day, rows)

    def hourly(self, day, rows):
        p = os.path.join(self.d, cm.imm_lead_asks.HOURLY_SUBDIR)
        os.makedirs(p, exist_ok=True)
        with open(os.path.join(p, day + ".csv"), "w", encoding="utf-8", newline="") as f:
            f.write("series,hour,rew,pool,rest_h,mkt_h,hour_mult\n")
            for s, rew in rows:
                f.write(f"{s},0,{rew},100.0,1.0,48.0,1.0\n")

    def ctx(self, d=29, series=("KXPTS", "KXNOM", "KXTHIN"), led=None):
        ctx = TestHtml._ctx(TestHtml())
        ctx["day"] = f"2026-10-{d}"
        kinds = {"KXNOM": ("ladder / complement lead", "awards auto (awards_extra_series.json)")}
        ctx["ask_lines"] = [ask_line(f"06:00:0{i}", s, *kinds.get(s, ()), d=d)
                            for i, s in enumerate(series)]
        ctx["asks"] = cm.lead_asks(dict(ctx, record=led or self.LED))
        return ctx

    def test_a_day_it_led_is_not_a_quoting_day(self):
        # KXPTS led on two of its three quoted days: one day reads, not yet three
        g = dict(self.LED["groups"]["series"]["KXPTS"], daily={"2026-10-28": 9.0, "2026-10-29": 9.0})
        ctx = self.ctx(series=("KXPTS",), led={"groups": {"series": {"KXPTS": g}}})
        self.assertIn("    WAIT: KXPTS (book lead; league auto): 1 day of quoting without a lead (it "
                      "led on 2 of its last 3): 2 more before a read", cm.render_text(ctx))
        self.assertIn("$5.00 a day on its 1 without a lead", cm.render_html(ctx))
        self.assertNotIn("opt in", cm.subject_for(ctx))
        g["daily"]["2026-10-27"] = 9.0                       # ...and on all three: nothing to read
        ctx = self.ctx(series=("KXPTS",), led={"groups": {"series": {"KXPTS": g}}})
        self.assertIn("0 days of quoting without a lead (it led on 3 of its last 3)", cm.render_text(ctx))
        self.assertIn("3+ days quoted, no day without a lead yet, pool $100", cm.render_html(ctx))

    def test_the_lines_ride_the_one_pass_over_the_day_log(self):
        with open(os.path.join(self.d, "incentive-mm-2026-10-29.log"), "w", encoding="utf-8") as f:
            f.write(lead("06:00:00") + ask_line("06:00:01", "KXPTS") + lead("06:30:00", px=58))
        ctx = cm.build_report(date(2026, 10, 29), now=datetime(2026, 10, 30, 11, 55, tzinfo=timezone.utc))
        self.assertEqual(ctx["ask_lines"], [ask_line("06:00:01", "KXPTS")])
        self.assertEqual(ctx["leads"][("KXK-30-JDON", "ask")]["px"], 58)     # the leads as before
        sink = []
        self.assertEqual(list(cm._tap_asks(["a\n", ask_line("06:00:01", "KXB"), "b\n"], sink)),
                         ["a\n", ask_line("06:00:01", "KXB"), "b\n"])
        self.assertEqual(sink, [ask_line("06:00:01", "KXB")])

    def test_a_new_shape_leads_the_email_and_the_subject(self):
        ctx = self.ctx()
        subject, text, page = cm.subject_for(ctx), cm.render_text(ctx), cm.render_html(ctx)
        self.assertTrue(subject.endswith(" | 3 new shapes ask to lead (1 opt in) | OK"), subject)
        for s in ("NEW FAMILY SHAPES ASKING TO LEAD: 3 new; 3 shapes (3 series) ask in all, and "
                  "none leads until opted in",
                  "(this section's first morning: every shape asking reads NEW)",
                  "  NEW: Sports / STAT, NHL, one_off, strikes greater -- this shape's leads so far "
                  "+$90 (rewards +$104, 14 fills -$14; 1 series)",
                  "    OPT IN: KXPTS (book lead; league auto): quoted 3+ days, earns $5.00 a day, no "
                  "losing lead on file; its own leads +$90: 14 fills -$14 against $104 of rewards "
                  "while leading (a ceiling: ahead only if the lead itself earned 14%+ of it)",
                  "    WAIT: KXNOM (ladder / complement lead; awards auto): quoted 1 day (since 10-29): "
                  "2 more before a read",
                  "  NEW: KXTHIN (no shape read yet) -- no lead of this shape on the ledger",
                  "    KEEP OFF: KXTHIN (book lead; league auto): earns $0.20 a day quoting: little "
                  "for a lead to add",
                  "  To opt in: IMM_LEAD_NEW_FAMILY_OK=KXOLD,KXPTS in run_incentive_mm.ps1, then "
                  "restart_imm.ps1 -Task",
                  "The recommendation is a screen, not a forecast."):
            self.assertIn(s, text)
        self.assertLess(text.index("NEW FAMILY SHAPES ASKING TO LEAD"), text.index("NET +$44.50"))
        for s in ("New family shapes asking to lead</h3>", f'<b style="color:{cm.GOOD}">OPT IN</b>',
                  f'<b style="color:{cm.AMBER}">WAIT</b>', "Season &lt;Points&gt;",
                  "<code>IMM_LEAD_NEW_FAMILY_OK=KXOLD,KXPTS</code>",
                  "+$90: rewards +$104, 14 fills -$14; 30 days, last Oct 28",
                  "3+ days quoted, $5.00 a day, pool $100 a day on 2.0 markets",
                  "1 day quoted, $2.00 a day", "never led"):
            self.assertIn(s, page)
        self.assertNotIn("Season <Points>", page)
        self.assertLess(page.index("New family shapes asking to lead"), page.index("What needs a look"))
        self.assertTrue(text.isascii() and page.isascii())

    def test_shown_once_it_sits_below_and_a_changed_call_comes_back(self):
        cm.imm_lead_asks.save_state(self.d, self.ctx()["asks"]["state"])
        ctx = self.ctx()                                   # the same morning again: nothing new
        subject, text, page = cm.subject_for(ctx), cm.render_text(ctx), cm.render_html(ctx)
        self.assertNotIn("ask to lead", subject)
        self.assertNotIn("lead asks", subject)
        self.assertIn("NEW FAMILY SHAPES ASKING TO LEAD: none new; 3 shapes (3 series) ask in all", text)
        self.assertIn("  STILL ASKING (shown before): 3 shapes: OPT IN 1 (KXPTS), KEEP OFF 1, WAIT 1", text)
        self.assertNotIn("  NEW:", text)
        self.assertIn("IMM_LEAD_NEW_FAMILY_OK=KXOLD,KXPTS", text)      # the standing reminder
        self.assertIn("<b>Still asking</b> (shown before)", page)
        self.assertIn("asking since Oct 29", page)
        # two days on, KXNOM has its three quoted days: WAIT -> OPT IN, back in the subject
        for day in ("2026-10-30", "2026-10-31"):
            self.hourly(day, [("KXPTS", 5.0), ("KXTHIN", 0.2), ("KXNOM", 2.0)])
        ctx = self.ctx(d=31)
        subject, text = cm.subject_for(ctx), cm.render_text(ctx)
        self.assertTrue(subject.endswith(" | lead asks: 1 now opt in | OK"), subject)
        self.assertIn("NEW FAMILY SHAPES ASKING TO LEAD: none new, 1 changed; 3 shapes", text)
        self.assertIn("  CHANGED: Sports / NOM, SAG, one_off, strikes greater", text)
        self.assertIn("    WAIT -> OPT IN: KXNOM (ladder / complement lead; awards auto): quoted 3 days, "
                      "earns $2.00 a day", text)
        self.assertIn("IMM_LEAD_NEW_FAMILY_OK=KXOLD,KXNOM,KXPTS", text)
        self.assertIn("WAIT -&gt; OPT IN", cm.render_html(ctx))
        # one new shape reads in the singular
        ctx = self.ctx(d=31, series=("KXPTS", "KXNOM", "KXTHIN", "KXFRESH"))
        self.assertIn(" | 1 new shape asks to lead (1 opt in) | OK", cm.subject_for(ctx))

    def test_nothing_asking_nothing_said(self):
        ctx = self.ctx(series=())
        self.assertEqual(ctx["asks"]["units"], [])
        self.assertEqual(cm.asks_text(ctx["asks"]), [])
        self.assertEqual(cm.asks_html(ctx["asks"]), [])
        self.assertNotIn("ASKING TO LEAD", cm.render_text(ctx))
        self.assertTrue(cm.subject_for(ctx).endswith("hedges +$3) | OK"))
        ctx["asks"] = None                                 # ...and a report built without it
        self.assertNotIn("asking to lead", cm.render_html(ctx))
        self.assertTrue(cm.subject_for(ctx).endswith("hedges +$3) | OK"))
        # an opted-in prefix asks no more
        with mock.patch.object(imm, "LEAD_NEW_FAMILY_OK", ("KXPTS", "KXNOM", "KXTHIN")):
            self.assertEqual(self.ctx()["asks"]["units"], [])

    def test_main_remembers_the_shapes_only_once_the_scheduled_email_is_out(self):
        base = self.ctx()
        del base["asks"]
        sent = {}

        class FakeAlerter:
            enabled = True

            def __init__(self, *a, **k):
                pass

            def send_message(self, body, subject="", html=None):
                sent.update(body=body, subject=subject, html=html)
                return True

        state = os.path.join(self.d, cm.imm_lead_asks.STATE_FILE)
        with mock.patch.object(cm, "build_report", side_effect=lambda *a, **k: dict(base)), \
                mock.patch.object(cm, "low_priority"), \
                mock.patch.object(imm, "Alerter", FakeAlerter):
            self.assertEqual(cm.main(["--dry"]), 0)
            self.assertFalse(os.path.exists(state))
            self.assertEqual(cm.main(["--test"]), 0)
            self.assertFalse(os.path.exists(state))
            self.assertIn(" | 3 new shapes ask to lead (1 opt in) | OK", sent["subject"])
            self.assertIn("NEW FAMILY SHAPES ASKING TO LEAD: 3 new", sent["body"])
            self.assertIn("New family shapes asking to lead</h3>", sent["html"])
            self.assertEqual(cm.main([]), 0)                # the scheduled run
            self.assertTrue(os.path.exists(state))
            again = cm.lead_asks(dict(base, record=None))
            self.assertEqual((len(again["new"]), len(again["same"])), (0, 3))
            # a reading that fails leaves the rest of the email to go, saying so
            sent.clear()
            with mock.patch.object(cm, "lead_asks", side_effect=ValueError("bad file")):
                self.assertEqual(cm.main(["--test"]), 0)
            self.assertIn("NEW FAMILIES ASKING TO LEAD: not read this morning (bad file).", sent["body"])
            self.assertIn("were not read this morning</b>: bad file.", sent["html"])
            self.assertTrue(sent["subject"].endswith("| OK"))


if __name__ == "__main__":
    unittest.main()
