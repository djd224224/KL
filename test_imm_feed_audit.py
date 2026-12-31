#!/usr/bin/env python3
"""Unit tests for imm_feed_audit.py -- run: python -m unittest test_imm_feed_audit

Worth testing (Jack 2026-10-11, "yes fix" to the false alarms in the morning
email): UNEARNABLE is a SERIES verdict -- last week's strait-transit event,
whose renewed daily reward period starts after its cutoff, must not flag a
series whose live event is earnable, while a series with no earnable event
(the KXTEMPMIAH class) still is; and a blocked family losing its programs is
not "LEFT the feed".
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-11-29)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import incentive_mm as imm                                          # noqa: E402
imm_test_sandbox.install(imm)
import imm_feed_audit as fa                                         # noqa: E402

MON = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()


def setUpModule():
    """Keep the audit's offline bot away from the live run-logs."""
    tmp = tempfile.mkdtemp(prefix="imm_feed_audit_test_")
    imm.STATUS_DIR = tmp
    imm.HALT_FILE = os.path.join(tmp, "HALT")
    imm.IncentiveMarketMaker.PERSIST_PATH = os.path.join(tmp, "imm_state.json")
    imm.IncentiveMarketMaker.ORDER_JOURNAL_PATH = os.path.join(tmp, "imm_order_journal.jsonl")
    imm.EVENT_OVERRIDES_FILE = os.path.join(tmp, "event_start_overrides.json")
    imm.EXTRA_ALLOW_FILE = os.path.join(tmp, "extra_allow_series.json")


class _NoResolver:
    def __init__(self, *a, **k):
        pass

    def resolve(self, series, event_ticker):
        return None


def _seg(d) -> str:
    return f"{d.year % 100:02d}{MON[d.month - 1]}{d.day:02d}"


def _prog(start, days=1.0):
    return {"start_date": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end_date": (start + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "period_reward": 1000000}


class TestDeltaFound(unittest.TestCase):
    """2026-12-09: the overrides ACTION email's subject names the NEW findings
    (delta_for_email's `found`); it counted the action lines."""

    def test_found_gets_the_new_findings_only(self):
        tmp = tempfile.mkdtemp()
        state = os.path.join(tmp, "feed_audit_state.json")
        gone = (datetime.now(timezone.utc) - timedelta(hours=fa.ABSENT_ALARM_H + 1))
        with open(state, "w", encoding="utf-8") as f:
            json.dump({"unearnable": [], "absent": ["KXCHISNOWM"],
                       "absent_since": {"KXCHISNOWM": gone.strftime("%Y-%m-%dT%H:%M:%SZ")},
                       "absent_pinged": [], "not_allowed": ["KXOLD"]}, f)
        audit = {"unearnable": set(), "absent": ["KXCHISNOWM"], "miss_lines": [],
                 "not_allowed": {"KXOLD": 900.0, "KXNEWA": 351.0, "KXNEWB": 2000.0,
                                 "KXSMALL": fa.NEW_FAMILY_MIN_DPD - 1}}
        found = {}
        with mock.patch.object(fa, "run_audit", lambda client=None, progs=None: audit):
            act, _inf = fa.delta_for_email(state_path=state, save_state=False, found=found)
        self.assertEqual(found, {"unearnable": [], "absent": ["KXCHISNOWM"],
                                 "families": [("KXNEWB", 2000.0), ("KXNEWA", 351.0)]})
        self.assertEqual(len([ln for ln in act if ln.strip()]), 4)     # 4 lines, 3 findings
        with mock.patch.object(fa, "run_audit", lambda client=None, progs=None: audit):
            self.assertEqual(fa.delta_for_email(state_path=state, save_state=False), (act, _inf))


class TestAStoppedFamilyIsNotAsked(unittest.TestCase):
    """R-261223-03 (Jack 2026-12-28: "Do 2-11"): on 12/27 the ACTION email asked about the gas
    monthly KXAAAGASMAXM, which Jack turned off on 11/16 and the bot cuts by hand."""
    GAS = ('cut by hand in the bot (_CUT_FUEL_PREFIXES prefix KXAAAGAS, incentive_mm.py:8256); '
           'Jack 2026-11-16: "turn off gas and diesel markets from IMM"')

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "feed_audit_state.json")
        with open(self.state, "w", encoding="utf-8") as f:
            json.dump({"unearnable": [], "absent": [], "not_allowed": ["KXOLD"]}, f)
        self.audit = {"unearnable": set(), "absent": [], "miss_lines": [],
                      "not_allowed": {"KXOLD": 900.0, "KXAAAGASMAXM": 390.0, "KXNEWA": 351.0}}

    def delta(self, facts, save=False):
        found = {}
        with mock.patch.object(fa, "run_audit", lambda client=None, progs=None: self.audit), \
                mock.patch("imm_ideas.stop_facts", facts):
            act, inf = fa.delta_for_email(state_path=self.state, save_state=save, found=found)
        return act, inf, found

    def facts(self, reasons, live=None):
        self.asked = sorted(reasons)
        return ({s: {"decision": {"said": "2026-11-16"} if s == "KXAAAGASMAXM" else None,
                     "line": self.GAS if s == "KXAAAGASMAXM" else None} for s in reasons}, {})

    def test_it_is_named_once_with_its_stop_and_is_no_ask(self):
        act, inf, found = self.delta(self.facts, save=True)
        self.assertEqual(self.asked, ["KXAAAGASMAXM", "KXNEWA"])           # only the NEW ones are looked up
        self.assertEqual(found["families"], [("KXNEWA", 351.0)])
        self.assertEqual(found["stopped"], [("KXAAAGASMAXM", 390.0)])
        text = "\n".join(act)
        self.assertIn("new paying family NOT in the allowlist", text)
        self.assertIn("KXNEWA", text)
        self.assertNotIn("KXAAAGASMAXM", text)
        self.assertEqual(inf[-1], "feed-audit: newly paying and already stopped by you, so not asked: "
                                  "KXAAAGASMAXM $390/day pool -- DON'T QUOTE: " + self.GAS)
        # the state holds it like any paying family: the next run names it nowhere
        act, inf, found = self.delta(self.facts)
        self.assertEqual((act, found["families"], "stopped" in found), ([], [], False))
        self.assertNotIn("KXAAAGASMAXM", " ".join(inf).replace("(top: KXAAAGASMAXM", ""))

    def test_alone_it_sends_no_action_at_all(self):
        del self.audit["not_allowed"]["KXNEWA"]
        act, inf, found = self.delta(self.facts)
        self.assertEqual((act, found["families"]), ([], []))
        self.assertIn("so not asked: KXAAAGASMAXM", inf[-1])

    def test_a_long_stop_line_is_cut_and_a_failed_lookup_or_the_switch_asks_as_before(self):
        long = lambda reasons, live=None: ({s: {"decision": {"said": "x"}, "line": "w" * 500} for s in reasons}, {})
        _act, inf, _found = self.delta(long)
        self.assertTrue(inf[-1].endswith("w" * 197 + "..."), inf[-1][-40:])

        def broken(reasons, live=None):
            raise OSError("no git")
        for facts, env in ((broken, {}), (self.facts, {"IMM_AUDIT_STOPPED_NOT_ASKED": "0"})):
            with mock.patch.dict(os.environ, env), mock.patch.object(fa.imm, "log", lambda *a, **k: None):
                act, inf, found = self.delta(facts)
            self.assertEqual(found["families"], [("KXAAAGASMAXM", 390.0), ("KXNEWA", 351.0)])
            self.assertNotIn("stopped", found)
            self.assertIn("KXAAAGASMAXM", "\n".join(act))
            self.assertNotIn("so not asked", " ".join(inf))


class TestAbsentWaitsBeforeItPings(unittest.TestCase):
    """2026-12-13 (Jack forwarded the Sunday ACTION email "4 enrolled families
    left the feed"): Kalshi pauses the Vercel spend + ZAI ladders from Sunday
    00:00 ET to Monday or Tuesday 18:00Z every week, and each Sunday's 6:45
    run called it "rewards ended". A family pings only once it has been out
    ABSENT_ALARM_H hours running."""

    SUN = datetime(2026, 12, 13, 11, 45, tzinfo=timezone.utc)    # first run to see it

    def setUp(self):
        self.state = os.path.join(tempfile.mkdtemp(), "feed_audit_state.json")
        with open(self.state, "w", encoding="utf-8") as f:
            json.dump({"unearnable": [], "absent": [], "absent_since": {},
                       "absent_pinged": [], "not_allowed": []}, f)

    def _run(self, absent, hours, **kw):
        """One sweeper run `hours` after SUN with `absent` out of the feed:
        (series the run pinged, the saved state)."""
        audit = {"unearnable": set(), "absent": list(absent), "miss_lines": [],
                 "not_allowed": {}}
        found = {}
        with mock.patch.object(fa, "run_audit", lambda client=None, progs=None: audit):
            act, _inf = fa.delta_for_email(state_path=self.state, found=found,
                                           now=self.SUN + timedelta(hours=hours), **kw)
        with open(self.state, encoding="utf-8") as f:
            st = json.load(f)
        if found["absent"]:
            self.assertTrue(any("LEFT the feed" in ln for ln in act))
        else:
            self.assertFalse(any("LEFT the feed" in ln for ln in act))
        return found["absent"], st

    def test_the_weekend_pause_never_pings(self):
        four = ["KXGOOGVSPEND", "KXOSSPEND", "KXZAIVREQ", "KXZAIVSPEND"]
        for week in (0, 7 * 24):
            # Sunday 11:45Z .. Tuesday 17:45Z: 54 h, the longest the runs see
            for h in (0, 6, 10, 24, 30, 34, 48, 54):
                pinged, st = self._run(four, week + h)
                self.assertEqual(pinged, [], f"pinged {week + h} h in")
            self.assertEqual(st["absent_since"]["KXOSSPEND"],
                             (self.SUN + timedelta(hours=week)).strftime("%Y-%m-%dT%H:%M:%SZ"))
            # back at Tuesday 21:45Z: the clock clears
            _p, st = self._run([], week + 58)
            self.assertEqual((st["absent_since"], st["absent_pinged"]), ({}, []))

    def test_a_family_gone_72_hours_pings_once(self):
        self.assertEqual(self._run(["KXOSSPEND"], 0)[0], [])
        self.assertEqual(self._run(["KXOSSPEND"], fa.ABSENT_ALARM_H - 0.5)[0], [])
        pinged, st = self._run(["KXOSSPEND"], fa.ABSENT_ALARM_H)
        self.assertEqual(pinged, ["KXOSSPEND"])
        self.assertEqual(st["absent_pinged"], ["KXOSSPEND"])
        self.assertEqual(self._run(["KXOSSPEND"], fa.ABSENT_ALARM_H + 6)[0], [])

    def test_a_family_that_comes_back_starts_a_fresh_clock(self):
        self._run(["KXOSSPEND"], 0)
        self.assertEqual(self._run(["KXOSSPEND"], fa.ABSENT_ALARM_H)[0], ["KXOSSPEND"])
        self._run([], fa.ABSENT_ALARM_H + 6)                       # programs back
        t0 = fa.ABSENT_ALARM_H + 12                                # gone again
        self.assertEqual(self._run(["KXOSSPEND"], t0)[0], [])
        self.assertEqual(self._run(["KXOSSPEND"], t0 + fa.ABSENT_ALARM_H - 1)[0], [])
        self.assertEqual(self._run(["KXOSSPEND"], t0 + fa.ABSENT_ALARM_H)[0], ["KXOSSPEND"])

    def test_a_state_from_before_the_hold_keeps_its_pings(self):
        """The live state on 12/13 has only `absent`: those already pinged."""
        with open(self.state, "w", encoding="utf-8") as f:
            json.dump({"ts": "2026-12-13T11:45:28+00:00", "unearnable": [],
                       "absent": ["KXCHISNOWM", "KXOSSPEND"], "not_allowed": []}, f)
        pinged, st = self._run(["KXCHISNOWM", "KXNYCSNOWM"], 10)
        self.assertEqual(pinged, [])                     # KXCHISNOWM pinged, KXNYCSNOWM is new
        self.assertEqual(st["absent_pinged"], ["KXCHISNOWM"])
        self.assertEqual(st["absent_since"], {"KXCHISNOWM": "2026-12-13T11:45:28Z",
                                              "KXNYCSNOWM": "2026-12-13T21:45:00Z"})
        self.assertEqual(self._run(["KXCHISNOWM", "KXNYCSNOWM"], 10 + fa.ABSENT_ALARM_H)[0],
                         ["KXNYCSNOWM"])

    def test_zero_hours_is_the_old_rule(self):
        with mock.patch.object(fa, "ABSENT_ALARM_H", 0.0):
            self.assertEqual(self._run(["KXOSSPEND"], 0)[0], ["KXOSSPEND"])

    def test_the_morning_line_names_the_families_still_waiting(self):
        audit = {"unearnable": set(), "absent": ["KXOSSPEND"], "miss_lines": [],
                 "not_allowed": {}}
        with mock.patch.object(fa, "run_audit", lambda client=None, progs=None: audit):
            _act, inf = fa.delta_for_email(state_path=self.state, save_state=False,
                                           now=self.SUN)
        self.assertIn(f"1 enrolled-absent (1 under {fa.ABSENT_ALARM_H:.0f} h: KXOSSPEND)",
                      inf[0])


class TestNotedNotAsked(unittest.TestCase):
    """2026-12-30 (Jack: "Yes", to "Should I fix the alert?"): the 6:45 ACTION email named 11
    families and none needed him -- two due back at 13:01 ET, seven that had paid under $1 a day,
    two his own rules keep out. Each kind is a note, named once."""

    NOW = datetime(2026, 12, 30, 11, 45, tzinfo=timezone.utc)
    POOL = datetime(2026, 12, 30, 18, 1, 28, tzinfo=timezone.utc)

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "feed_audit_state.json")
        self.absent, self.fams, self.ruled = [], {}, {}
        self.rows, self.reads = [], []
        for p in (mock.patch.object(imm, "STATUS_DIR", self.tmp),
                  mock.patch.object(fa.imm, "log", lambda *a, **k: None),
                  mock.patch("imm_ideas.stop_facts", lambda reasons, live=None: ({}, {}))):
            p.start()
            self.addCleanup(p.stop)

    def gone(self, *series):
        """`series` left the feed 72 h before NOW, none pinged yet."""
        self.absent = list(series)
        with open(self.state, "w", encoding="utf-8") as f:
            json.dump({"unearnable": [], "absent": list(series),
                       "absent_since": {s: "2026-12-27T11:45:00Z" for s in series},
                       "absent_pinged": [], "not_allowed": []}, f)

    def pool(self, series, n=9, start=None, kind="liquidity"):
        """`n` markets of `series`, $20 each over two days: $10 a day a market."""
        return [dict(_prog(start or self.POOL, days=2.0), market_ticker=f"{series}-02JAN27-T{i}",
                     incentive_type=kind, period_reward=200000) for i in range(n)]

    def ledger(self, *rows):
        with open(os.path.join(self.tmp, "reward_credits.csv"), "w", encoding="utf-8") as f:
            f.write("credit_date,event_ticker,amount,kind\n")
            f.writelines(f"{d},{e},{a},Liquidity\n" for d, e, a in rows)

    def get(self, path, params=None):
        self.reads.append((path, params["status"]))
        if isinstance(self.rows, Exception):
            raise self.rows
        return {"incentive_programs": self.rows}

    def run_once(self, hours=0.0, **kw):
        """One sweeper run `hours` after NOW: (action lines, `found`, the notes)."""
        audit = {"unearnable": set(), "absent": list(self.absent), "miss_lines": [],
                 "not_allowed": dict(self.fams), "ruled_out": dict(self.ruled)}
        found = {}
        with mock.patch.object(fa, "run_audit", lambda client=None, progs=None: audit):
            act, inf = fa.delta_for_email(state_path=self.state, client=mock.Mock(get=self.get),
                                          found=found, now=self.NOW + timedelta(hours=hours), **kw)
        self.assertEqual(inf[1:], found.get("quiet", []))       # the notes ride the info lines
        return act, found, found.get("quiet", [])

    def asked(self, **kw):
        """The absent families a run that saves nothing asks about."""
        return self.run_once(save_state=False, **kw)[1]["absent"]

    # ---- a pool already listed
    def test_a_listed_pool_is_noted_once_with_when_it_is_back(self):
        self.gone("KXGOOGVSPEND")
        self.rows = self.pool("KXGOOGVSPEND") + self.pool("KXOTHER")
        act, found, quiet = self.run_once()
        self.assertEqual((act, found["absent"]), ([], []))
        self.assertEqual(quiet, ["feed-audit: out of the feed with the next pool already listed, so "
                                 "not asked: KXGOOGVSPEND back 12/30 13:01 ET ($90/day pool)"])
        self.assertEqual(self.reads, [("/incentive_programs", "upcoming")])
        act, found, quiet = self.run_once(6)
        self.assertEqual((act, found["absent"], quiet), ([], [], []))

    def test_a_pool_that_never_comes_still_asks(self):
        self.gone("KXGOOGVSPEND")
        self.rows = self.pool("KXGOOGVSPEND")
        self.run_once()
        with open(self.state, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["absent_pinged"], [])
        self.rows = []
        act, found, _quiet = self.run_once(10)
        self.assertEqual(found["absent"], ["KXGOOGVSPEND"])
        self.assertTrue(any("LEFT the feed" in ln for ln in act))

    def test_a_moved_start_is_noted_again(self):
        self.gone("KXGOOGVSPEND")
        self.rows = self.pool("KXGOOGVSPEND")
        self.run_once()
        self.rows = self.pool("KXGOOGVSPEND", start=self.POOL + timedelta(days=1))
        self.assertIn("back 12/31 13:01 ET", self.run_once(6)[2][0])

    def test_a_volume_program_a_failed_read_or_the_switch_asks(self):
        self.gone("KXGOOGVSPEND")
        for rows, env in ((self.pool("KXGOOGVSPEND", kind="volume"), {}), (OSError("503"), {}),
                          (self.pool("KXGOOGVSPEND"), {"IMM_AUDIT_SCHEDULED_NOT_ASKED": "0"})):
            self.rows = rows
            with mock.patch.dict(os.environ, env):
                self.assertEqual(self.asked(), ["KXGOOGVSPEND"])

    def test_nothing_is_read_while_no_family_is_due(self):
        self.gone("KXGOOGVSPEND")
        self.run_once(-1)                                       # 71 h out
        self.assertEqual(self.reads, [])

    # ---- hardly paid
    def test_a_family_under_a_dollar_a_day_is_noted_and_an_earner_asks(self):
        self.gone("KXBIGGESTQUAKEMONTH", "KXEARNER", "KXPARKCSNOW")
        self.ledger(("2026-12-30", "KXEARNER-26DEC29", 30.0),
                    ("2026-12-01", "KXBIGGESTQUAKEMONTH-26DEC", 16.59),
                    ("2026-11-30", "KXBIGGESTQUAKEMONTH-26NOV", 900.0))        # past the 30 days
        act, found, quiet = self.run_once()
        self.assertEqual(found["absent"], ["KXEARNER"])
        self.assertIn("KXEARNER", "\n".join(act))
        self.assertNotIn("KXPARKCSNOW", "\n".join(act))
        self.assertEqual(quiet, ["feed-audit: programs left the feed 72 h+ ago, under $1/day paid to "
                                 "us over 30 days, so not asked: KXBIGGESTQUAKEMONTH $16.59 in all; "
                                 "KXPARKCSNOW $0.00 in all"])
        act, found, quiet = self.run_once(6)                    # each named once
        self.assertEqual((act, found["absent"], quiet), ([], [], []))

    def test_no_ledger_an_old_one_a_torn_one_or_the_switch_asks(self):
        self.gone("KXPARKCSNOW")
        self.assertEqual(self.asked(), ["KXPARKCSNOW"])                        # no file
        self.ledger(("2026-12-26", "KXEARNER-1", 5.0))                         # 4 days behind
        self.assertEqual(self.asked(), ["KXPARKCSNOW"])
        self.ledger(("2026-12-30", "KXEARNER-1", "torn"))
        self.assertEqual(self.asked(), ["KXPARKCSNOW"])
        self.ledger(("2026-12-27", "KXEARNER-1", 5.0))                         # 3 days: read
        self.assertEqual(self.asked(), [])
        with mock.patch.object(fa, "MIN_PAID_DPD", 0.0):
            self.assertEqual(self.asked(), ["KXPARKCSNOW"])

    # ---- kept out by a rule
    def test_a_family_a_rule_keeps_out_is_noted_once_with_the_rule(self):
        self.fams = {"KXTRUMPENDORSEMENTS": 304.0, "KXNEW": 638.0}
        self.ruled = {"KXTRUMPENDORSEMENTS": "blocklisted by the series pattern KX.*ENDORSE.*"}
        act, found, quiet = self.run_once()
        self.assertEqual(found["families"], [("KXNEW", 638.0)])
        self.assertNotIn("KXTRUMPENDORSEMENTS", "\n".join(act))
        self.assertEqual(quiet, ["feed-audit: newly paying and kept out by your rules, so not asked: "
                                 "KXTRUMPENDORSEMENTS $304/day pool -- blocklisted by the series "
                                 "pattern KX.*ENDORSE.*"])
        self.assertEqual(self.run_once(6)[2], [])

    def test_the_rules_switch_asks(self):
        self.fams = {"KXTRUMPENDORSEMENTS": 304.0}
        self.ruled = {"KXTRUMPENDORSEMENTS": "blocklisted"}
        with mock.patch.dict(os.environ, {"IMM_AUDIT_RULED_NOT_ASKED": "0"}):
            _act, found, quiet = self.run_once()
        self.assertEqual((found["families"], quiet), ([("KXTRUMPENDORSEMENTS", 304.0)], []))


class TestRuledOut(unittest.TestCase):
    """run_audit's "ruled_out": the not-allowed families a block or the info-risk screen keeps
    out of every market they pay on (2026-12-30)."""

    def audit(self, *tickers):
        prog = _prog(datetime.now(timezone.utc) - timedelta(hours=1))
        with mock.patch.object(imm, "EventStartResolver", _NoResolver):
            return fa.run_audit(progs={t: prog for t in tickers})

    def test_a_block_and_an_info_risk_hold_are_named_and_a_plain_new_family_is_not(self):
        held = {"KXZZHELD": {"verdict": "hold", "why": "a pick for a post"}}
        with mock.patch.object(imm, "load_info_risk", lambda *a, **k: 0), \
                mock.patch.dict(imm.INFO_RISK_HELD, held):
            a = self.audit("KXTRUMPENDORSEMENTS-27JAN03-T5", "KXZZHELD-27-A", "KXZZPLAIN-27-A")
        self.assertEqual(set(a["not_allowed"]), {"KXTRUMPENDORSEMENTS", "KXZZHELD", "KXZZPLAIN"})
        self.assertEqual(set(a["ruled_out"]), {"KXTRUMPENDORSEMENTS", "KXZZHELD"})
        self.assertRegex(a["ruled_out"]["KXTRUMPENDORSEMENTS"],
                         "^blocklisted by the series pattern .*ENDORSE")
        self.assertEqual(a["ruled_out"]["KXZZHELD"],
                         "held by the info-risk screen: a pick for a post")

    def test_the_far_dated_trials_company_events_say_what_keeps_them_out(self):
        self.assertEqual(fa.block_reason("KXCCLA-28JANALBD-1"), "a company KPI series (blocked)")
        self.assertRegex(fa.block_reason("KXLUVA-28JANSEATS-1"),
                         r"^a company KPI series \(blocked\): .* \(IMM_FAR_TRIAL_STOPS\)$")
        self.assertIn("KXLUVA", self.audit("KXLUVA-28JANSEATS-1")["ruled_out"])
        self.assertEqual(fa.block_reason("KXLUV-27APRFARE-1"), "blocklisted by prefix KXLUV-")
        with mock.patch.object(imm, "far_trial_ended", return_value=True):
            for t in ("KXLUVA-28JANSEATS-1", "KXCITYCHAMPS-A-1", "KXLUV-27APRSEATS-1"):
                self.assertEqual(fa.block_reason(t), "the far-dated trial, ended (far_trial_off.txt)")

    def test_one_market_no_rule_names_keeps_the_family_a_question(self):
        with mock.patch.object(imm, "ENS_SKIP_MARKETS", {"KXZZPLAIN-27-A"}):
            self.assertIn("KXZZPLAIN", self.audit("KXZZPLAIN-27-A")["ruled_out"])
            self.assertNotIn("KXZZPLAIN",
                             self.audit("KXZZPLAIN-27-A", "KXZZPLAIN-27-B")["ruled_out"])

    def test_the_launchers_own_blocklist_counts(self):
        import imm_launcher_env
        with mock.patch.object(imm_launcher_env, "launcher_env",
                               lambda *a, **k: {"IMM_BLOCKLIST": "KXZZ, KXYY"}):
            self.assertEqual(self.audit("KXZZPLAIN-27-A")["ruled_out"],
                             {"KXZZPLAIN": "blocklisted by the launcher's prefix KXZZ"})
        with mock.patch.object(imm_launcher_env, "launcher_env", side_effect=OSError("gone")), \
                mock.patch.object(fa.imm, "log", lambda *a, **k: None):
            self.assertEqual(self.audit("KXZZPLAIN-27-A")["ruled_out"], {})


class TestUnearnableIsASeriesVerdict(unittest.TestCase):

    def _audit(self, progs):
        with mock.patch.object(imm, "EventStartResolver", _NoResolver):
            return fa.run_audit(progs=progs)

    def test_a_finished_event_with_a_renewed_period_is_not_unearnable(self):
        now = datetime.now(timezone.utc)
        today = now.date()
        old = f"KXHORMUZWEEKLY-{_seg(today - timedelta(days=1))}"
        live = f"KXHORMUZWEEKLY-{_seg(today + timedelta(days=6))}"
        bot = imm.IncentiveMarketMaker(client=None, live=False)
        self.assertTrue(bot._allowed(old + "-T20"))
        # last week's event: Kalshi renewed its period an hour ago, after its
        # midnight cutoff; this week's event has a period the bot can earn
        progs = {f"{old}-T20": _prog(now - timedelta(hours=1)),
                 f"{live}-T20": _prog(now - timedelta(hours=1))}
        a = self._audit(progs)
        self.assertEqual(a["unearnable"], set())
        line = next(l for l in a["miss_lines"] if l.startswith(old))
        self.assertNotIn("UNEARNABLE", line)
        self.assertIn("renewed its program", line)

    def test_a_series_with_no_earnable_event_still_flags(self):
        # the KXTEMPMIAH class: every event's program starts after its cutoff
        now = datetime.now(timezone.utc)
        ev = f"KXTRUMPAPPROVE-{_seg(now.date() - timedelta(days=1))}"
        bot = imm.IncentiveMarketMaker(client=None, live=False)
        self.assertTrue(bot._allowed(ev + "-T45"))
        a = self._audit({f"{ev}-T45": _prog(now - timedelta(hours=1))})
        self.assertEqual(a["unearnable"], {"KXTRUMPAPPROVE"})
        self.assertIn("UNEARNABLE", next(l for l in a["miss_lines"] if l.startswith(ev)))


class TestElectionsUseTheVerifiedVotingDay(unittest.TestCase):
    """Jack 2026-10-27: "Yes, fix the feed audit to use the bot's election
    cutoff for election-family series" -- Kalshi funded Israel's markets on
    the voting day, after the bot's 00:00-Jerusalem stand-down, and the
    audit paged them UNEARNABLE off a midnight-ET ticker date."""

    START = datetime(2026, 10, 27, 4, 47, tzinfo=timezone.utc)

    def _audit(self, progs):
        with mock.patch.object(imm, "EventStartResolver", _NoResolver):
            return fa.run_audit(progs=progs)

    def _line(self, a, ev):
        return next(l for l in a["miss_lines"] if l.startswith(ev + " "))

    def test_a_voting_day_program_is_a_stand_down_not_unearnable(self):
        # code row: KXISRAELTURNOUT-26OCT27* = 2026-10-27 @Asia/Jerusalem
        ev = "KXISRAELTURNOUT-26OCT27"
        a = self._audit({f"{ev}-70": _prog(self.START)})
        self.assertEqual(a["unearnable"], set())
        self.assertEqual(self._line(a, ev), f"{ev} (1 mkts, KXISRAELTURNOUT): "
                                            f"cutoff passed (10-26 22:00Z election day)")

    def test_the_ticker_date_neither_pre_drops_nor_dates_the_event(self):
        # KXISRKNESSETCOUNT-26AUG28 read PRE-DROPPED + UNEARNABLE and
        # KXISRAELGOVT-28JAN01 was missing; both rows date the Oct 27 vote
        rows = list(imm._parse_election_dates(
            "KXISRAELTURNOUT-26AUG28*=2026-10-27@Asia/Jerusalem,"
            "KXISRAELTURNOUT-28JAN01*=2026-10-27@Asia/Jerusalem"))
        with mock.patch.object(imm, "ELECTION_DATES_EXTRA", rows):
            a = self._audit({"KXISRAELTURNOUT-26AUG28-70": _prog(self.START),
                             "KXISRAELTURNOUT-28JAN01-70": _prog(self.START)})
        self.assertEqual(a["unearnable"], set())
        for ev in ("KXISRAELTURNOUT-26AUG28", "KXISRAELTURNOUT-28JAN01"):
            self.assertEqual(self._line(a, ev),
                             f"{ev} (1 mkts, KXISRAELTURNOUT): "
                             f"cutoff passed (10-26 22:00Z election day)")

    def test_an_undated_election_reads_as_the_fail_closed_stand_down(self):
        ev = "KXSPAINMOV-27JAN10"           # in the family, no row for it
        now = datetime.now(timezone.utc)
        with mock.patch.object(imm, "ELECTION_DATES_EXTRA", []):
            self.assertIsNone(imm.election_cutoff_utc(ev))
            a = self._audit({f"{ev}-A": _prog(now - timedelta(hours=1))})
        self.assertEqual(a["unearnable"], set())
        self.assertIn("no verified election day", self._line(a, ev))

    def test_a_hand_start_still_pulls_the_cutoff_earlier(self):
        ev = "KXISRAELTURNOUT-26OCT27"
        hand = datetime(2026, 10, 26, 18, 0, tzinfo=timezone.utc)
        with mock.patch.dict(imm.EVENT_START_OVERRIDES, {ev: hand}):
            a = self._audit({f"{ev}-70": _prog(self.START)})
        self.assertIn("cutoff passed (10-26 17:50Z election day)", self._line(a, ev))


class _OverridesFirst(_NoResolver):
    """The real resolver's first step: a start on file wins."""

    def resolve(self, series, event_ticker):
        return imm.EVENT_START_OVERRIDES.get(event_ticker)


class TestTheOverridesFileDatesEvents(unittest.TestCase):
    """Jack 2026-10-27: "Yes, fix the feed audit's false UNEARNABLE on
    KXTRUMPMENTIONB here" -- the bot merges event_start_overrides.json at
    every refresh, and the audit read a file-dated event on its ticker date."""

    def setUp(self):
        self.assertNotIn("run-logs", imm.EVENT_OVERRIDES_FILE)    # the sandbox
        self.addCleanup(lambda: os.path.exists(imm.EVENT_OVERRIDES_FILE)
                        and os.remove(imm.EVENT_OVERRIDES_FILE))

    def test_a_start_on_file_dates_the_event(self):
        now = datetime.now(timezone.utc)
        day = now.astimezone(imm.ET).date()
        ev = f"KXTRUMPMENTIONB-{_seg(day)}"
        with open(imm.EVENT_OVERRIDES_FILE, "w", encoding="utf-8") as f:
            json.dump({ev: (now + timedelta(hours=3)).replace(microsecond=0)
                       .isoformat()}, f)
        # the program starts after the ticker date's midnight ET, as Kalshi's
        # 10:00 ET period on the 10/27 event did
        midnight = imm.ET.localize(datetime(day.year, day.month, day.day))
        progs = {f"{ev}-CHIN": _prog((midnight + timedelta(hours=1))
                                     .astimezone(timezone.utc))}
        # live, the series is allowed through a hot-loaded file
        real_allowed = imm.IncentiveMarketMaker._allowed
        with mock.patch.object(imm.IncentiveMarketMaker, "_allowed", staticmethod(
                    lambda t: t.startswith("KXTRUMPMENTIONB-") or real_allowed(t))), \
                mock.patch.dict(imm.EVENT_START_OVERRIDES), \
                mock.patch.dict(imm._file_override_state,
                                {"mtime": 0.0, "keys": set()}), \
                mock.patch.object(imm, "EventStartResolver", _OverridesFirst):
            a = fa.run_audit(progs=progs)
        self.assertEqual(a["unearnable"], set())
        self.assertEqual([l for l in a["miss_lines"] if l.startswith(ev)], [])


class TestCentralBanksAreAdmittedFromTheFeed(unittest.TestCase):
    """Jack 2026-10-27: "do 1 and 2" (1: the family watch, built on this
    audit, called KXCBDCOLOMBIA "a new family" while the bot -- which admits
    every KXCBD* bank from the programs feed -- quoted 3 of its markets)."""

    def test_a_bank_in_the_feed_is_allowed_not_a_new_family(self):
        t = "KXCBDCOLOMBIA-26DEC18-H25"
        now = datetime.now(timezone.utc)
        with mock.patch.object(imm, "FINECON_SERIES", set(imm.FINECON_SERIES)), \
                mock.patch.object(imm, "FINECON_FAMILY", set(imm.FINECON_FAMILY)), \
                mock.patch.dict(imm.SERIES_OVERRIDES), \
                mock.patch.object(imm, "EventStartResolver", _NoResolver):
            self.assertFalse(imm.IncentiveMarketMaker._allowed(t))
            a = fa.run_audit(progs={t: _prog(now - timedelta(hours=1))})
            self.assertTrue(imm.IncentiveMarketMaker._allowed(t))
        self.assertNotIn("KXCBDCOLOMBIA", a["not_allowed"])
        # close-anchored like the hand-listed banks: not judged off the feed
        self.assertEqual([l for l in a["miss_lines"] if l.startswith("KXCBDCOLOMBIA")], [])


class TestAbsentSkipsBlockedFamilies(unittest.TestCase):

    def test_a_blocked_family_losing_its_programs_is_not_a_miss(self):
        bot = imm.IncentiveMarketMaker(client=None, live=False)
        overrides = dict(imm.SERIES_OVERRIDES)
        self.addCleanup(lambda: (imm.SERIES_OVERRIDES.clear(),
                                 imm.SERIES_OVERRIDES.update(overrides)))
        imm.SERIES_OVERRIDES["KXBLOCKEDCLOSE"] = imm.SeriesOverride(cutoff_from_close_min=30)
        imm.SERIES_OVERRIDES["KXLIVECLOSE"] = imm.SeriesOverride(cutoff_from_close_min=30)
        real_blocked = bot._blocked
        with mock.patch.object(imm.IncentiveMarketMaker, "_blocked",
                               lambda self, t: t.startswith("KXBLOCKEDCLOSE-")
                               or real_blocked(t)), \
                mock.patch.object(imm, "EventStartResolver", _NoResolver):
            a = fa.run_audit(progs={})
        self.assertIn("KXLIVECLOSE", a["absent"])
        self.assertNotIn("KXBLOCKEDCLOSE", a["absent"])


if __name__ == "__main__":
    unittest.main()
