#!/usr/bin/env python3
"""Unit tests for imm_quote_trials.py -- the QUOTE TRIALS' file, score, budget
stop, read window and morning card (P2 of the hand-intervention study, Jack
2026-12-03: "a QUOTE or QUOTE WITH CARE call that passes P1 is enrolled at
x1. It gets its own loss budget and a 14-day readout in the morning email").

Run: python -m unittest test_imm_quote_trials
"""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import json                                                          # noqa: E402
import os                                                            # noqa: E402
import shutil                                                        # noqa: E402
import tempfile                                                      # noqa: E402
import unittest                                                      # noqa: E402
from unittest import mock                                       # noqa: E402
from datetime import date, datetime, timezone                        # noqa: E402

import imm_quote_trials as qtr                                       # noqa: E402

FIELDS = ["rew", "pnl", "cr", "cs"]


def dash(days):
    """The dashboard's data object: {ET day: {ticker: (rew, pnl)}}."""
    return {"day_fields": FIELDS,
            "days": {d: {"m": {t: [rew, pnl, 0, 0] for t, (rew, pnl) in m.items()}}
                     for d, m in days.items()}}


def at(y, mo, d, h=17):                     # 17:00 UTC = 12:00 ET in December
    return datetime(y, mo, d, h, tzinfo=timezone.utc)


ON = {"call": "QUOTE", "why": "it would join Econ (+$40 over 7 days)", "title": "Widgets",
      "since": "2026-12-01T15:00:00+00:00", "budget": 100.0, "state": "on"}


class TestScore(unittest.TestCase):

    def test_the_series_markets_net_by_et_day_from_the_start(self):
        D = dash({"2026-11-30": {"KXQT-1": (9, 9)},                   # before the start
                  "2026-12-01": {"KXQT-1": (2.0, -1.0), "KXQT-2": (1.0, 0.5),
                                 "KXQTX-1": (50, 50)},                 # another series
                  "2026-12-03": {"KXQT-1": (0.5, -4.0)}})
        sc = qtr.score(D, "KXQT", "2026-12-01T15:00:00+00:00", date(2026, 12, 3))
        self.assertEqual([(d.day, round(n, 2)) for d, n, _r, _p in sc["days"]],
                         [(1, 2.5), (2, 0.0), (3, -3.5)])              # a day off the dashboard: $0
        self.assertEqual((sc["n"], round(sc["total"], 2), round(sc["rew"], 2),
                          round(sc["pnl"], 2)), (3, -1.0, 3.5, -4.5))
        self.assertAlmostEqual(sc["mean"], -1.0 / 3)
        self.assertIsNotNone(sc["se"])
        one = qtr.score(D, "KXQT", "2026-12-01T15:00:00+00:00", date(2026, 12, 1))
        self.assertIsNone(one["se"])                                   # one day is no range
        # the start's ET day: 03:00 UTC on 12/02 is still 12/01 in New York
        self.assertEqual(qtr.et_day("2026-12-02T03:00:00Z"), date(2026, 12, 1))


class TestBudgetStop(unittest.TestCase):

    def test_a_trial_at_its_budget_is_stopped_today_included(self):
        trials = {"KXQT": dict(ON), "KXQTOK": dict(ON),
                  "KXQTOLD": dict(ON, state="stopped", stopped_at="2026-12-02T00:00:00+00:00")}
        D = dash({"2026-12-01": {"KXQT-1": (1.0, -60.0), "KXQTOK-1": (1.0, -50.0),
                                 "KXQTOLD-1": (0, -500)},
                  "2026-12-02": {"KXQT-1": (0.0, -41.0)}})              # today's partial day
        out = qtr.budget_stops(D, trials, at(2026, 12, 2))
        self.assertEqual(out, ["KXQT"])
        self.assertEqual(trials["KXQT"]["state"], "stopped")
        self.assertEqual(trials["KXQT"]["stopped_why"], "lost $100.00 since 2026-12-01 (budget $100)")
        self.assertTrue(trials["KXQT"]["stopped_at"].startswith("2026-12-02T17:00"))
        self.assertEqual(trials["KXQTOK"]["state"], "on")
        self.assertEqual(trials["KXQTOLD"]["stopped_at"], "2026-12-02T00:00:00+00:00")
        # its own budget, when the entry carries one
        t2 = {"KXQTOK": dict(ON, budget=40.0)}
        self.assertEqual(qtr.budget_stops(D, t2, at(2026, 12, 2)), ["KXQTOK"])


class TestReadWindow(unittest.TestCase):
    """TRIAL_MAX_ON counts the trials inside their 14-day read: past it a
    trial keeps quoting under its budget, and its slot goes to the next."""

    def test_in_read_is_the_first_fourteen_et_days(self):
        self.assertTrue(qtr.in_read(ON, at(2026, 12, 1)))              # day 1
        self.assertTrue(qtr.in_read(ON, at(2026, 12, 14)))             # day 14
        self.assertFalse(qtr.in_read(ON, at(2026, 12, 15)))            # day 15: the slot frees
        self.assertFalse(qtr.in_read(dict(ON, state="stopped"), at(2026, 12, 2)))
        self.assertTrue(qtr.in_read(dict(ON, since=""), at(2027, 6, 1)))   # no start: counts


class TestCard(unittest.TestCase):

    def test_the_card_runs_then_reads_then_goes(self):
        D = dash({"2026-12-01": {"KXQT-1": (3.0, -1.0)}, "2026-12-02": {"KXQT-1": (2.0, 0.0)}})
        self.assertIsNone(qtr.card("KXQT", ON, D, at(2026, 12, 1)))    # before its first full day
        c = qtr.card("KXQT", ON, D, at(2026, 12, 2))
        self.assertEqual((c["status"], c["day"], c["of"]), ("RUNNING", 1, 14))
        self.assertIsNone(c["est"])                                    # one day: no range yet
        self.assertIn("the 14-day read is Mon 12/14", c["next"])
        c = qtr.card("KXQT", ON, D, at(2026, 12, 3))
        self.assertEqual((c["status"], c["day"]), ("RUNNING", 2))
        self.assertAlmostEqual(c["est"], 2.0)
        self.assertEqual(c["facts"][1]["value"], "+$4")
        # the email's one row per trial (Jack 2026-12-28)
        t = c["trial"]
        self.assertEqual((t["series"], t["budget"], t["yday"], t["tot"], t["rew"], t["pnl"]),
                         ("KXQT", qtr.budget_of(ON), 2.0, 4.0, 5.0, -1.0))
        self.assertEqual(qtr.card("KXQT", ON, D, at(2026, 12, 15))["status"], "KEEP")
        lost = dash({"2026-12-01": {"KXQT-1": (1.0, -30.0)}})
        w = qtr.card("KXQT", ON, lost, at(2026, 12, 15))
        self.assertEqual((w["status"], w["day"]), ("WATCH", 14))
        self.assertAlmostEqual(w["stop_frac"], 0.29)
        # day 14's card is the 12/15 morning's; three more mornings, then gone
        self.assertIsNotNone(qtr.card("KXQT", ON, D, at(2026, 12, 18)))
        self.assertIsNone(qtr.card("KXQT", ON, D, at(2026, 12, 19)))

    def test_a_stopped_card_shows_three_mornings(self):
        e = dict(ON, state="stopped", stopped_at="2026-12-03T16:00:00+00:00",
                 stopped_why="lost $101.00 since 2026-12-01 (budget $100)")
        D = dash({"2026-12-01": {"KXQT-1": (1.0, -102.0)}})
        c = qtr.card("KXQT", e, D, at(2026, 12, 4))
        self.assertEqual(c["status"], "STOPPED")
        self.assertIn("Stopped 2026-12-03: lost $101.00", c["next"])
        self.assertIsNotNone(qtr.card("KXQT", e, D, at(2026, 12, 6)))
        self.assertIsNone(qtr.card("KXQT", e, D, at(2026, 12, 7)))


class TestR3Bounds(unittest.TestCase):
    """r3 2026-12-05: a paused trial keeps its slot; a budget that is no
    number is LOSS_USD; the card says PAUSED or OFF; an unreadable file is an
    error card, not no card."""
    real_trials_off = staticmethod(qtr.trials_off)

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        p = mock.patch.object(qtr, "trials_off", lambda d: None)
        p.start()
        self.addCleanup(p.stop)

    def test_a_paused_trial_keeps_its_slot(self):
        self.assertTrue(qtr.in_read(dict(ON, state="paused"), at(2026, 12, 2)))
        self.assertFalse(qtr.in_read(dict(ON, state="paused"), at(2026, 12, 15)))

    def test_a_budget_that_is_no_number(self):
        for b, want in (("abc", qtr.LOSS_USD), (-5, qtr.LOSS_USD), (float("nan"), qtr.LOSS_USD),
                        (None, qtr.LOSS_USD), ("250", 250.0), (40, 40.0)):
            self.assertEqual(qtr.budget_of(dict(ON, budget=b)), want, b)

    def test_the_card_says_paused_or_off(self):
        D = dash({"2026-12-01": {"KXQT-1": (1.0, 0.0)}})
        e = dict(ON, state="paused", paused_why="its budget unchecked for 24h")
        c = qtr.card("KXQT", e, D, at(2026, 12, 3))
        self.assertEqual(c["status"], "PAUSED")
        self.assertIn("its budget unchecked for 24h", c["next"])
        c = qtr.card("KXQT", dict(ON), D, at(2026, 12, 3), off="quote_trials_off.txt is in X")
        self.assertEqual(c["status"], "OFF")
        self.assertIn("quote_trials_off.txt is in X", c["next"])
        c = qtr.card("KXQT", dict(ON, budget="abc"), D, at(2026, 12, 3))
        self.assertEqual(c["status"], "RUNNING")

    def test_an_unreadable_file_is_an_error_not_no_card(self):
        with open(qtr.path(self.dir), "w", encoding="utf-8") as f:
            f.write("{not json")
        with self.assertRaises(ValueError) as cm:
            qtr.cards(self.dir, at(2026, 12, 10), None, lambda d: {})
        self.assertIn("will not read", str(cm.exception))

    def test_trials_off_reads_the_file_this_env_and_the_bots_launcher(self):
        off = self.real_trials_off              # (setUp stubs it for the card tests)
        import imm_launcher_env
        with mock.patch.object(imm_launcher_env, "launcher_env", lambda: {}):
            self.assertIsNone(off(self.dir))
            with mock.patch.object(qtr, "ENABLED", False):
                self.assertEqual(off(self.dir), "IMM_QUOTE_TRIALS=0 here")
        with mock.patch.object(imm_launcher_env, "launcher_env",
                               lambda: {"IMM_QUOTE_TRIALS": "0"}):
            self.assertEqual(off(self.dir), "IMM_QUOTE_TRIALS=0 in the bot's launcher")
        with open(os.path.join(self.dir, qtr.OFF_NAME), "w", encoding="utf-8") as f:
            f.write("off")
        self.assertIn(qtr.OFF_NAME, off(self.dir))


class TestFileAndCards(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_save_load_and_the_cards_order(self):
        self.assertEqual(qtr.load(self.dir), {})
        self.assertEqual(qtr.cards(self.dir, at(2026, 12, 10)), ([], None))
        trials = {"KXQTA": dict(ON), "KXQTB": dict(ON, since="2026-11-24T15:00:00+00:00"),
                  "KXQTC": dict(ON, state="stopped", stopped_at="2026-12-09T15:00:00+00:00"),
                  "KXQTNEW": dict(ON, since="2026-12-10T15:00:00+00:00")}
        qtr.save(self.dir, trials, checked=at(2026, 12, 10).timestamp() - 3600)   # checked
        with open(qtr.path(self.dir), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["series"], trials)
        self.assertEqual(qtr.load(self.dir), trials)
        loads = []
        D = dash({"2026-11-24": {"KXQTB-1": (0.0, -5.0)}})

        def load_dashboard(d):
            loads.append(d)
            return D
        out, got = qtr.cards(self.dir, at(2026, 12, 10), None, load_dashboard)
        self.assertEqual(loads, [self.dir])
        self.assertIs(got, D)
        # a stop first, then a loss, then the running ones; nothing before its first full day
        self.assertEqual([(c["name"], c["status"]) for c in out],
                         [("QUOTE trial: KXQTC", "STOPPED"), ("QUOTE trial: KXQTB", "WATCH"),
                          ("QUOTE trial: KXQTA", "RUNNING")])
        # none to show: the dashboard is not read
        qtr.save(self.dir, {"KXQTNEW": trials["KXQTNEW"]})
        self.assertEqual(qtr.cards(self.dir, at(2026, 12, 10), None, load_dashboard), ([], None))
        self.assertEqual(len(loads), 1)
        with open(qtr.path(self.dir), "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertEqual(qtr.load(self.dir), {})

class TestR4Unchecked(unittest.TestCase):
    """r4 2026-12-05: the bot holds out an "on" trial with no budget check on
    file for UNCHECKED_MAX_H (its start counts as one); the file carries the
    check, and the card says PAUSED, as the bot has it out."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_the_rule(self):
        now = at(2026, 12, 5).timestamp()
        on = dict(ON, since="2026-12-01T12:00:00+00:00")
        self.assertTrue(qtr.unchecked(on, 0.0, now))
        self.assertTrue(qtr.unchecked(on, now - 25 * 3600, now))
        self.assertFalse(qtr.unchecked(on, now - 23 * 3600, now))
        self.assertFalse(qtr.unchecked(dict(on, since=at(2026, 12, 5, 1).isoformat()), 0.0, now))
        self.assertTrue(qtr.unchecked(on, now + 86400, now))         # ahead of now: none
        self.assertTrue(qtr.unchecked(dict(on, since=at(2026, 12, 9).isoformat()), 0.0, now))
        self.assertFalse(qtr.unchecked(dict(on, state="paused"), 0.0, now))
        self.assertFalse(qtr.unchecked(dict(on, state="stopped"), 0.0, now))
        import incentive_mm as imm
        self.assertEqual(qtr.UNCHECKED_MAX_H, imm.QUOTE_TRIAL_UNCHECKED_MAX_H)  # one rule

    def test_save_writes_the_check_and_checked_at_reads_it(self):
        self.assertEqual(qtr.checked_at(self.dir), 0.0)                  # no file
        qtr.save(self.dir, {"KXA": {"state": "on"}})
        self.assertEqual(qtr.checked_at(self.dir), 0.0)
        ts = at(2026, 12, 5).timestamp()
        qtr.save(self.dir, {"KXA": {"state": "on"}}, checked=ts)
        self.assertEqual(qtr.checked_at(self.dir), ts)
        self.assertEqual(qtr.load_checked(self.dir), {"KXA": {"state": "on"}})
        for raw in ('{"series": {}, "budget_checked_at": 7}', "[1]", "{not json",
                    '{"series": {}, "budget_checked_at": "99999-01-01"}'):
            with open(qtr.path(self.dir), "w", encoding="utf-8") as f:
                f.write(raw)
            self.assertEqual(qtr.checked_at(self.dir), 0.0, raw)

    def test_the_card_says_paused_while_the_bot_has_it_out(self):
        D = dash({"2026-12-01": {"KXQT-1": (3.0, -1.0)}})
        now = at(2026, 12, 3)
        c = qtr.card("KXQT", ON, D, now, None, now.timestamp() - 30 * 3600)
        self.assertEqual(c["status"], "PAUSED")
        self.assertIn("Not quoting: no budget check on file for 24h", c["next"])
        self.assertEqual(qtr.card("KXQT", ON, D, now, None, now.timestamp() - 3600)["status"],
                         "RUNNING")
        self.assertEqual(qtr.card("KXQT", ON, D, now)["status"], "RUNNING")   # not given
        qtr.save(self.dir, {"KXQT": dict(ON)})                             # no check on file
        out, _D = qtr.cards(self.dir, now, D)
        self.assertEqual([c["status"] for c in out], ["PAUSED"])


class TestLandingReview(unittest.TestCase):
    """The 12/04 landing review: a file that will not read is not an empty one,
    and the budget runs from the start, past the dashboard's 30 days."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_load_checked_tells_missing_from_unreadable(self):
        self.assertEqual(qtr.load_checked(self.d), {})
        for bad in ("{not json", "[1, 2]", '{"series": [1, 2]}'):
            with open(qtr.path(self.d), "w", encoding="utf-8") as f:
                f.write(bad)
            self.assertIsNone(qtr.load_checked(self.d), bad)
            self.assertEqual(qtr.load(self.d), {}, bad)
        qtr.save(self.d, {"KXW": dict(ON)})
        self.assertEqual(set(qtr.load_checked(self.d)), {"KXW"})

    def test_a_loss_older_than_the_dashboard_still_counts(self):
        e = dict(ON, since="2026-10-01T15:00:00+00:00")
        old = dash({f"2026-10-{d:02d}": {"KXW-1": (0.0, -3.0)} for d in range(1, 11)})
        tot, n = qtr.trial_total(old, "KXW", e, date(2026, 10, 11))
        self.assertAlmostEqual(tot, -30.0)
        self.assertEqual(len(e["ledger"]), 10)
        # a month on, the dashboard holds November only: October is the ledger's
        new = dash({f"2026-11-{d:02d}": {"KXW-1": (0.0, -3.0)} for d in range(1, 11)})
        tot, n = qtr.trial_total(new, "KXW", e, date(2026, 11, 10))
        self.assertAlmostEqual(tot, -60.0)                       # -30 (ledger) + -30 (Nov 1-10)
        self.assertAlmostEqual(qtr.score(new, "KXW", e["since"], date(2026, 11, 10))["total"], -30.0)
        trials = {"KXW": dict(e, budget=50.0)}
        self.assertEqual(qtr.budget_stops(new, trials, at(2026, 11, 10)), ["KXW"])
        self.assertIn("lost $60.00", trials["KXW"]["stopped_why"])

    def test_since_ts(self):
        self.assertGreater(qtr.since_ts(ON), 0)
        self.assertEqual(qtr.since_ts({"since": "x"}), 0.0)


class TestQuotedSeries(unittest.TestCase):
    """A series the bot quoted before is not new: a decision took it out
    (P2, 12/04: KXEIACRUDEW, cut by Jack 11/19)."""

    def test_resting_or_earning_counts_since_inception(self):
        D = {"day_fields": ["rew", "pnl", "rest"],
             "days": {"2026-12-01": {"m": {"KXQA-26DEC-T1": [0.5, 0, 0],      # earned
                                           "KXQB-26DEC-T1": [0, -1.0, 0],    # a fill alone
                                           "KXQC-26DEC-T1": [0, 0, 12.0]}},  # rested
                      "2026-12-03": {"m": {"KXQA-26DEC-T2": [0, 0, 3.0]}}},
             "inc": {"f": ["rew", "pnl", "real", "du", "fills", "cts", "usd", "mk", "mk_n",
                           "mk_cts", "rest"],
                     "m": {"KXQOLD-26OCT-T1": [1.25],                         # the archive
                           "KXQHAND-26OCT-T1": [0, -3.0, 0, 0, 2],           # fills alone
                           "KXQA-26OCT-T1": [0.1]}}}
        self.assertEqual(qtr.quoted_series(D), {"KXQA": "2026-12-03", "KXQC": "2026-12-01",
                                                "KXQOLD": ""})
        self.assertEqual(qtr.quoted_series(None), {})
        self.assertEqual(qtr.quoted_series({}), {})
        self.assertEqual(qtr.quoted_why("2026-12-03"),
                         "the bot quoted it before (to 2026-12-03) and no rule admits it now: "
                         "a decision took it out, which this does not undo")
        self.assertIn("(before the dashboard's 30 days)", qtr.quoted_why(""))

    def test_load_dashboard(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.assertIsNone(qtr.load_dashboard(d))
        os.makedirs(os.path.join(d, "dashboard"))
        with open(os.path.join(d, "dashboard", "imm_dashboard.html"), "w", encoding="utf-8") as f:
            f.write('<script>const D = {"days": {}, "inc": null};\nrender(D);</script>')
        self.assertEqual(qtr.load_dashboard(d), {"days": {}, "inc": None})


if __name__ == "__main__":
    unittest.main()
