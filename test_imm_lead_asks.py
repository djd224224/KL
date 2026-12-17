#!/usr/bin/env python3
"""Unit tests for imm_lead_asks.py -- new family shapes asking to lead, each
with a recommendation (Jack 2026-12-17: "give me a leads email alert when a
new family shape wants to lead, with a recommendation").

Run: python -m unittest test_imm_lead_asks

Worth testing: the bot's ask line as it logs it, the quoting facts off the
hourly files, each step of the screen in its order, and what is NEW against
the shapes already shown (a shape shown once is not new the next morning; a
changed recommendation or a series joining its shape is).
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()
import imm_lead_asks as la                                           # noqa: E402


def ask(t, series, kind="book lead", paths="league auto (league_auto_series.json)", d="2026-12-17"):
    return (f"{d} {t}Z [IMM] {kind}: {series} takes none -- a new family ({paths}) leads only "
            f"once Jack opts it in (IMM_LEAD_NEW_FAMILY_OK)\n")


def shape(contract, source="NHL", category="Sports", freq="one_off", strikes=("greater",)):
    return {"category": category, "contract": contract, "sources": [source], "frequency": freq,
            "strikes": list(strikes)}


def hourly(d, day, rows):
    """rows: (series, rew, pool, mkt_h) -- one hour each."""
    p = os.path.join(d, la.HOURLY_SUBDIR)
    os.makedirs(p, exist_ok=True)
    with open(os.path.join(p, day + ".csv"), "w", encoding="utf-8", newline="") as f:
        f.write("series,hour,rew,pool,rest_h,mkt_h,hour_mult\n")
        for s, rew, pool, mh in rows:
            f.write(f"{s},0,{rew},{pool},1.0,{mh},1.0\n")


def led(net, n, rew=0.0, sources=("book",), days=3, last="2026-12-10"):
    """A ledger series total, as send_comp_lead_monitor.record() keeps it."""
    return dict(net=net, rew=rew, fills_usd=net - rew, n=n, days=days, last=last,
                sources=set(sources))


Q_OK = dict(first="2026-12-01", last="2026-12-16", quoted=14, censored=True, span=14,
            rew_day=5.5, pool_day=280.0, mkts=20.0)


class TestAsks(unittest.TestCase):

    def test_the_bots_line_is_read_by_series_kind_and_path(self):
        lines = [
            ask("05:06:26", "KXA", "ladder / complement lead",
                "graduate auto (graduate_auto_series.json)"),
            ask("05:06:27", "KXA"),                                   # after a restart, the other kind
            ask("05:06:28", "KXB", paths="enroller file (extra_allow_series.json); "
                                         "QUOTE trial (quote_trials.json)"),
            "2026-12-17 05:06:29Z [IMM] book lead: KXC leads -- nothing held\n",
            ask("01:00:00", "KXOLD", d="2026-12-15")]
        since = datetime(2026, 12, 16, 5, tzinfo=timezone.utc).timestamp()
        got = la.parse_asks(lines, since)
        self.assertEqual(sorted(got), ["KXA", "KXB"])
        self.assertEqual(got["KXA"]["kinds"], ["ladder / complement lead", "book lead"])
        self.assertEqual(got["KXA"]["paths"], ["graduate auto (graduate_auto_series.json)",
                                               "league auto (league_auto_series.json)"])
        self.assertEqual(got["KXB"]["paths"], ["enroller file (extra_allow_series.json)",
                                               "QUOTE trial (quote_trials.json)"])
        self.assertLess(got["KXA"]["first"], got["KXA"]["last"])
        self.assertIn("KXOLD", la.parse_asks(lines))                  # no floor, every line
        self.assertEqual(la.path_short(got["KXB"]["paths"][0]), "enroller file")

    def test_the_line_is_the_one_the_bot_logs(self):
        # incentive_mm.new_family_lead_ok's own words: a reworded log must fail here
        src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "incentive_mm.py")
        with open(src, encoding="utf-8") as f:
            text = f.read()
        self.assertIn('takes none -- a new family (', text)
        self.assertIn('leads only once Jack opts it in (IMM_LEAD_NEW_FAMILY_OK)', text)

    def test_quoting_is_read_off_the_hourly_days(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(la.quoting(d, date(2026, 12, 16))["asof"], None)
            hourly(d, "2026-12-12", [("KXOLD", 1.0, 30.0, 24.0), ("KXA", 9.0, 10.0, 12.0)])
            hourly(d, "2026-12-14", [("KXOLD", 2.0, 30.0, 24.0), ("KXA", 1.0, 10.0, 12.0),
                                     ("KXIDLE", 0.0, 5.0, 0.0)])
            hourly(d, "2026-12-15", [("KXOLD", 3.0, 30.0, 24.0), ("KXA", 2.0, 10.0, 12.0)])
            hourly(d, "2026-12-16", [("KXOLD", 4.0, 30.0, 24.0), ("KXA", 3.0, 20.0, 48.0),
                                     ("KXA", 3.0, 20.0, 48.0), ("KXNEW", 0.5, 8.0, 6.0)])
            hourly(d, "2026-12-17", [("KXLATER", 1.0, 1.0, 1.0)])     # past the report day: not read
            q = la.quoting(d, date(2026, 12, 16), days=4)             # 12/13 has no file: skipped
        self.assertEqual((q["asof"], q["from"]), ("2026-12-16", "2026-12-14"))
        a = q["series"]["KXA"]
        self.assertEqual((a["first"], a["span"], a["quoted"], a["censored"]),
                         ("2026-12-14", 3, 3, True))                  # 12/12 is before the window
        self.assertAlmostEqual(a["rew_day"], (1.0 + 2.0 + 6.0) / 3)
        self.assertAlmostEqual(a["pool_day"], 40.0)
        self.assertAlmostEqual(a["mkts"], 4.0)
        n = q["series"]["KXNEW"]
        self.assertEqual((n["span"], n["censored"]), (1, False))
        self.assertAlmostEqual(n["rew_day"], 0.5)
        self.assertNotIn("KXIDLE", q["series"])                       # nothing ever rested
        self.assertNotIn("KXLATER", q["series"])


class TestRecommend(unittest.TestCase):

    def rec(self, row=None, q=Q_OK, own=None, shape_others=None, kin_others=None):
        return la.recommend("KXA", row or {}, q, own, shape_others, kin_others)

    def test_each_step_in_its_order(self):
        lost = la._tot({"KXTWIN": led(-85.0, 9, rew=31.0)})
        # an info-risk hold first, whatever else is true
        r, why = self.rec(row={"verdict": "hold", "kind": "a roll-call count"})
        self.assertEqual(r, la.KEEP_OFF)
        self.assertIn("info-risk hold (a roll-call count)", why)
        # then its own losing leads
        r, why = self.rec(own=led(-88.0, 1, rew=0.3))
        self.assertEqual(r, la.KEEP_OFF)
        self.assertIn("its own leads lost: -$88 (rewards $0 while leading, 1 fill -$88)", why)
        # then its shape's, then the same contract off another source
        r, why = self.rec(shape_others=lost)
        self.assertEqual(r, la.KEEP_OFF)
        self.assertIn("its shape's leads lost", why)
        self.assertIn("KXTWIN -$85", why)
        r, why = self.rec(kin_others=lost)
        self.assertEqual(r, la.KEEP_OFF)
        self.assertIn("the same contract off another source lost", why)
        # then too new to read
        self.assertEqual(self.rec(q=None), (la.WAIT, "no quoting day on file for it yet"))
        young = dict(Q_OK, span=1, censored=False, first="2026-12-16")
        r, why = self.rec(q=young)
        self.assertEqual(r, la.WAIT)
        self.assertEqual(why, "quoted 1 day (since 12-16): 2 more before a read")
        # then too thin to bother
        r, why = self.rec(q=dict(Q_OK, rew_day=0.32))
        self.assertEqual(r, la.KEEP_OFF)
        self.assertEqual(why, "earns $0.32 a day quoting: little for a lead to add")
        # else opt in, with what stands behind it
        r, why = self.rec()
        self.assertEqual(r, la.OPT_IN)
        self.assertIn("quoted 14+ days, earns $5.50 a day, no losing lead on file; no lead fill "
                      "on its record", why)
        # its own record: fills that lost say what share of the rewards ceiling the lead needs
        r, why = self.rec(own=led(90.0, 14, rew=104.0))
        self.assertEqual(r, la.OPT_IN)
        self.assertIn("its own leads +$90: 14 fills -$14 against $104 of rewards while leading (a "
                      "ceiling: ahead only if the lead itself earned 14%+ of it)", why)
        r, why = self.rec(own=led(91.0, 11, rew=320.0))
        self.assertIn("11 fills -$229 against $320 of rewards while leading (a ceiling: ahead only "
                      "if the lead itself earned 72%+ of it)", why)
        r, why = self.rec(own=led(19.0, 6, rew=17.0))
        self.assertIn("its own leads made +$19 (rewards $17 while leading, 6 fills +$2)", why)

    def test_the_bars(self):
        # the days bar: day MIN_AGE_DAYS reads, and a series older than the window always does
        at = dict(Q_OK, span=la.MIN_AGE_DAYS, censored=False)
        self.assertEqual(self.rec(q=at)[0], la.OPT_IN)
        self.assertEqual(self.rec(q=dict(at, span=la.MIN_AGE_DAYS - 1))[0], la.WAIT)
        self.assertEqual(self.rec(q=dict(Q_OK, span=2, censored=True))[0], la.OPT_IN)
        # the reward bar
        self.assertEqual(self.rec(q=dict(Q_OK, rew_day=la.MIN_REW_DAY))[0], la.OPT_IN)
        self.assertEqual(self.rec(q=dict(Q_OK, rew_day=la.MIN_REW_DAY - 0.01))[0], la.KEEP_OFF)
        # a loss keeps it off at the bar with a fill; under the bar, or with no fill, it does not
        self.assertEqual(self.rec(own=led(-la.LOSS_BAR_USD, 1))[0], la.KEEP_OFF)
        self.assertEqual(self.rec(own=led(-la.LOSS_BAR_USD + 0.01, 1))[0], la.OPT_IN)
        self.assertEqual(self.rec(own=led(-50.0, 0))[0], la.OPT_IN)
        # a losing record outranks being new: WAIT would hide the reason
        young = dict(Q_OK, span=1, censored=False)
        self.assertEqual(self.rec(q=young, own=led(-85.0, 9))[0], la.KEEP_OFF)


class TestBuild(unittest.TestCase):

    SHAPES = {
        "KXNHLPTS": {"verdict": "open", "title": "Season Player Points", "shape": shape("HOCKEYSTAT")},
        "KXNHLGOALS": {"verdict": "open", "title": "Season Goals", "shape": shape("HOCKEYSTAT")},
        "KXSAGNOM": {"verdict": "open", "shape": shape("AWARDSNOM", "SAG", "Entertainment",
                                                       strikes=("custom",))},
        "KXBAFTANOM": {"verdict": "open", "shape": shape("AWARDSNOM", "BAFTA", "Entertainment",
                                                         strikes=("custom",))},
        "KXRAINX": {"verdict": "open", "shape": shape("HOCKEYSTAT")},
        "KXVOTES": {"verdict": "hold", "kind": "a roll-call count", "shape": shape("POLSTAT", "Clerk")},
        "KXNOSHAPE": {"verdict": "open"}}
    QUOTE = {"asof": "2026-12-16", "from": "2026-12-03", "series": {
        "KXNHLPTS": Q_OK, "KXNHLGOALS": dict(Q_OK, rew_day=10.0), "KXSAGNOM": Q_OK,
        "KXNOSHAPE": dict(Q_OK, span=1, censored=False, first="2026-12-16"), "KXVOTES": Q_OK}}
    LEDGER = {"KXNHLPTS": led(90.0, 14, rew=104.0), "KXBAFTANOM": led(-85.0, 9, rew=31.0),
              "KXRAINX": led(-500.0, 20, sources=("model",))}

    def build(self, asks, state=None, day="2026-12-16", opted=(), quote=None, ledger=None):
        return la.build(asks, self.SHAPES, quote or self.QUOTE,
                        self.LEDGER if ledger is None else ledger, state or {}, day, opted)

    def asks(self, *series):
        return la.parse_asks([ask("05:00:00", s) for s in series])

    def test_units_are_shapes_and_each_series_gets_its_call(self):
        a = self.build(self.asks("KXNHLPTS", "KXNHLGOALS", "KXSAGNOM", "KXVOTES", "KXNOSHAPE"))
        self.assertTrue(a["first_run"])
        self.assertEqual(len(a["units"]), 4)                  # the two NHL series are one shape
        self.assertEqual(len(a["new"]), 4)
        self.assertEqual(a["n_series"], 5)
        by = {m["series"]: (m["rec"], m["why"]) for u in a["units"] for m in u["members"]}
        self.assertEqual(by["KXNHLPTS"][0], la.OPT_IN)
        self.assertEqual(by["KXNHLGOALS"][0], la.OPT_IN)      # its sibling's leads made money
        self.assertEqual(by["KXSAGNOM"][0], la.KEEP_OFF)      # the BAFTA twin of its contract lost
        self.assertIn("KXBAFTANOM -$85", by["KXSAGNOM"][1])
        self.assertEqual(by["KXVOTES"][0], la.KEEP_OFF)
        self.assertEqual(by["KXNOSHAPE"][0], la.WAIT)
        self.assertEqual(a["opt_in"], ["KXNHLGOALS", "KXNHLPTS"])
        self.assertEqual(a["opt_in_new"], ["KXNHLGOALS", "KXNHLPTS"])
        nhl = a["units"][0]                                   # OPT IN first among the new
        self.assertEqual(nhl["label"], "Sports / HOCKEYSTAT, NHL, one_off, strikes greater")
        self.assertEqual(nhl["rec"], la.OPT_IN)
        # the shape's record: its series that led off a book; a model fair's leads are not it
        self.assertEqual(nhl["shape_rec"]["series"], ["KXNHLPTS"])
        self.assertAlmostEqual(nhl["shape_rec"]["net"], 90.0)
        lone = [u for u in a["units"] if u["key"] == "series:KXNOSHAPE"][0]
        self.assertEqual(lone["label"], "KXNOSHAPE (no shape read yet)")
        self.assertIsNone(lone["shape_rec"])

    def test_a_shape_shown_once_is_not_new_again(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(la.load_state(d), {})
            a = self.build(self.asks("KXNHLPTS", "KXNOSHAPE"))
            la.save_state(d, a["state"])
            state = la.load_state(d)
        b = self.build(self.asks("KXNHLPTS", "KXNOSHAPE"), state, day="2026-12-17")
        self.assertEqual((len(b["new"]), len(b["changed"]), len(b["same"])), (0, 0, 2))
        self.assertFalse(b["first_run"])
        self.assertEqual(b["opt_in"], ["KXNHLPTS"])
        self.assertEqual(b["opt_in_new"], [])                 # it read OPT IN yesterday too
        self.assertEqual(b["units"][0]["first"], "2026-12-16")
        # two days on the lone series has its three days: WAIT -> OPT IN, a change worth a line
        q = dict(self.QUOTE, series=dict(self.QUOTE["series"], KXNOSHAPE=dict(
            Q_OK, span=3, censored=False, first="2026-12-16")))
        c = self.build(self.asks("KXNHLPTS", "KXNOSHAPE"), b["state"], day="2026-12-18", quote=q)
        self.assertEqual([u["key"] for u in c["changed"]], ["series:KXNOSHAPE"])
        m = c["changed"][0]["members"][0]
        self.assertEqual((m["was"], m["rec"]), (la.WAIT, la.OPT_IN))
        self.assertEqual(c["opt_in_new"], ["KXNOSHAPE"])
        # a series joining a shape already shown: the shape is changed, not new
        e = self.build(self.asks("KXNHLPTS", "KXNHLGOALS"), b["state"], day="2026-12-18")
        self.assertEqual((len(e["new"]), len(e["changed"])), (0, 1))
        self.assertEqual([(m["series"], m["was"]) for m in e["changed"][0]["members"]],
                         [("KXNHLGOALS", None), ("KXNHLPTS", la.OPT_IN)])
        self.assertEqual(e["opt_in_new"], ["KXNHLGOALS"])

    def test_an_ask_carries_a_few_days_and_an_opt_in_ends_it(self):
        a = self.build(self.asks("KXNHLPTS", "KXSAGNOM"))
        # the next morning the bot did not restart: no line, both still ask
        b = self.build({}, a["state"], day="2026-12-17")
        self.assertEqual(b["n_series"], 2)
        self.assertEqual((len(b["new"]), len(b["same"])), (0, 2))
        self.assertFalse(any(m["seen"] for u in b["units"] for m in u["members"]))
        self.assertEqual(b["units"][0]["members"][0]["kinds"], ["book lead"])
        # ...and once CARRY_DAYS have gone by with no line they are gone
        c = self.build({}, b["state"], day="2026-12-18")
        self.assertEqual(c["n_series"], 2)
        e = self.build({}, c["state"], day="2026-12-19")
        self.assertEqual(e["units"], [])
        # opted in: it asks no more, line or no line
        f = self.build(self.asks("KXNHLPTS", "KXSAGNOM"), a["state"], day="2026-12-17",
                       opted=("KXNHL",))
        self.assertEqual([m["series"] for u in f["units"] for m in u["members"]], ["KXSAGNOM"])
        # a shape gone FORGET_DAYS is new when it asks again; a day sooner it is not
        late = date(2026, 12, 16).toordinal() + la.FORGET_DAYS
        g = self.build(self.asks("KXNHLPTS"), a["state"], day=date.fromordinal(late).isoformat())
        self.assertEqual(len(g["new"]), 0)
        h = self.build(self.asks("KXNHLPTS"), a["state"], day=date.fromordinal(late + 1).isoformat())
        self.assertEqual(len(h["new"]), 1)
        self.assertNotIn("shape:" + json.dumps(["Entertainment", "AWARDSNOM", ["SAG"], "one_off",
                                                ["custom"]]), h["state"]["units"])

    def test_no_ledger_no_files_still_builds(self):
        a = la.build(self.asks("KXNHLPTS"), {}, {"asof": None, "from": None, "series": {}}, None, {},
                     "2026-12-16")
        m = a["units"][0]["members"][0]
        self.assertEqual((m["rec"], m["why"]), (la.WAIT, "no quoting day on file for it yet"))
        self.assertEqual(a["units"][0]["key"], "series:KXNHLPTS")
        self.assertEqual(la.build({}, {}, {}, None, {}, "2026-12-16")["units"], [])


if __name__ == "__main__":
    unittest.main()
