"""Tests for send_cheap_report.py's fill cost (Jack 2026-11-10: "Yes, fix it" --
SKNA's 9,880 sub-penny fill at 0.4c read as $0.00 in the daily email).

Every path is a temp dir: the tests never touch run-logs/.
Run with IMM_STATUS_DIR pointed at a scratch dir, like the other IMM tests.
"""
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-11-29)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import incentive_mm as imm
imm_test_sandbox.install(imm)
import send_cheap_report as rep


class TestFillCost(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="cheapreport_test_")
        self.patch = mock.patch.object(imm, "STATUS_DIR", self.dir)
        self.patch.start()
        ts = datetime(2026, 11, 10, 6, 17, tzinfo=timezone.utc).timestamp()
        rows = [
            # a sub-penny rung: the ledger's whole-cent price is 0, the trade's 0.4
            {"ts": ts, "ticker": "KXFRENCHPRES-27-SKNA", "side": "yes", "action": "buy",
             "count": 9880.0, "yes_price_cents": 0.4, "our_book_side": "bid",
             "our_price_cents": 0},
            # a whole-cent ask: the NO bought at 100 - the YES price
            {"ts": ts + 60, "ticker": "KXFRENCHPRES-27-GATT", "side": "no", "action": "buy",
             "count": 500.0, "yes_price_cents": 99.0, "our_book_side": "ask",
             "our_price_cents": 99},
            # an old row with only our price still counts
            {"ts": ts + 120, "ticker": "KXMOONMAN-31-R", "side": "yes", "action": "buy",
             "count": 100.0, "our_book_side": "bid", "our_price_cents": 2},
        ]
        with open(os.path.join(self.dir, "fills_2026-11-10.jsonl"), "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")

    def tearDown(self):
        self.patch.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_exact_price_first(self):
        lo = datetime(2026, 11, 10, 5, tzinfo=timezone.utc)
        hi = datetime(2026, 11, 11, 5, tzinfo=timezone.utc)
        out = rep.fills_in({"KXFRENCHPRES-27-SKNA", "KXFRENCHPRES-27-GATT", "KXMOONMAN-31-R"}, lo, hi)
        skna = out["KXFRENCHPRES-27-SKNA"][0]
        self.assertEqual(skna["side"], "yes")
        self.assertAlmostEqual(skna["px"], 0.4)
        self.assertAlmostEqual(skna["n"] * skna["px"] / 100.0, 39.52)
        gatt = out["KXFRENCHPRES-27-GATT"][0]
        self.assertEqual(gatt["side"], "no")
        self.assertAlmostEqual(gatt["px"], 1.0)
        self.assertAlmostEqual(out["KXMOONMAN-31-R"][0]["px"], 2.0)


class TestSideBook(unittest.TestCase):
    """Jack 2026-11-26: "yes fix it" -- XBER's 25,000 bought at 0.3c and sold
    back at 0.3c on 11/25 read "50,000 filled ($25,000.00); holds 50,000": the
    sell-back (an ask) was booked as a second purchase, of NO at 99.7c."""

    def test_a_round_trip_is_flat_at_no_cost(self):
        fl = [{"side": "yes", "px": 0.3, "n": 25000.0},     # the rung's bid
              {"side": "no", "px": 99.7, "n": 25000.0}]     # the at-cap unwind's ask at 0.3c
        sb = rep.side_book(fl, "yes", v_yes=0.0035)
        self.assertAlmostEqual(sb["bought_usd"], 75.0)
        self.assertAlmostEqual(sb["sold_usd"], 75.0)
        self.assertEqual((sb["bought_n"], sb["sold_n"], sb["n"]), (25000.0, 25000.0, 0.0))
        self.assertAlmostEqual(sb["cost"], 0.0)
        self.assertAlmostEqual(sb["worth"], 0.0)

    def test_a_partial_sell_back_keeps_the_rest_at_net_cost(self):
        fl = [{"side": "yes", "px": 1.0, "n": 10000.0}, {"side": "no", "px": 99.0, "n": 4000.0}]
        sb = rep.side_book(fl, "yes", v_yes=0.008)
        self.assertEqual((sb["held_side"], sb["n"]), ("yes", 6000.0))
        self.assertAlmostEqual(sb["cost"], 60.0)              # $100 bought - $40 sold back
        self.assertAlmostEqual(sb["worth"], 48.0)

    def test_a_no_side_rung_holds_no(self):
        fl = [{"side": "no", "px": 2.0, "n": 10000.0}]        # a NO bid at 2c (YES ask at 98c)
        sb = rep.side_book(fl, "no", v_yes=0.985)
        self.assertEqual((sb["held_side"], sb["n"]), ("no", 10000.0))
        self.assertAlmostEqual(sb["cost"], 200.0)
        self.assertAlmostEqual(sb["worth"], 150.0)

    def test_selling_more_than_was_bought_holds_the_other_contract(self):
        sb = rep.side_book([{"side": "no", "px": 98.0, "n": 1000.0}], "yes", v_yes=0.02)
        self.assertEqual((sb["held_side"], sb["n"]), ("no", 1000.0))
        self.assertAlmostEqual(sb["cost"], 980.0)             # the NO at 98c
        self.assertAlmostEqual(sb["worth"], 980.0)            # worth - cost = the P&L, 0 here

    def test_the_side_defaults_to_the_first_fill_and_worth_waits_for_a_price(self):
        sb = rep.side_book([{"side": "no", "px": 1.0, "n": 500.0}])
        self.assertEqual(sb["side"], "no")
        self.assertIsNone(sb["worth"])


# ---- the HTML email (Jack 2026-11-29: "improve cheap side email to make it
# clearer and easier to read", "use the 'Nights pilot' email as an example")

GATT, CDEL, E45, D44, OLD = ("KXFRENCHPRES-27-GATT", "KXFRENCHPRES-27-CDEL", "KXDSENATESEATS-29-E45",
                             "KXSENATESEATSD-29-44", "KXOLD-26-X")
EVENTS = {GATT: "KXFRENCHPRES-27", CDEL: "KXFRENCHPRES-27", E45: "KXDSENATESEATS-29",
          D44: "KXSENATESEATSD-29", OLD: "KXOLD-26"}
NAMES = {GATT: "Gabriel Attal", CDEL: "Carole Delga", E45: "45", D44: "At least 44", OLD: "Old & <odd>"}
YES = {GATT: 0.0025, CDEL: 0.0025, E45: 0.015, D44: 0.975, OLD: 0.01}
TITLES = {"KXFRENCHPRES-27": "Next French presidential election winner?",
          "KXDSENATESEATS-29": "Democratic Senate seats after 2028? (Bracketed)",
          "KXSENATESEATSD-29": "Seats & <more>"}                # KXOLD-26 unread: its ticker shows


def _epoch(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def _fill(at, t, side, book_side, yes_c, n):
    return {"ts": _epoch(at), "ticker": t, "side": side, "action": "buy", "count": float(n),
            "yes_price_cents": yes_c, "our_book_side": book_side}


class _Live(unittest.TestCase):
    """One day, 2026-11-28 ET, in a temp STATUS_DIR: four listed markets and
    one delisted that still holds -- GATT full (5,000 of 5,000, nothing
    resting), CDEL standing aside, E45 full with its sell-back resting, the
    NO rung on D44 resting and filled 100 NO at 2c in the day, OLD (off the
    list 11/25) holding 100 YES. Kalshi's reads are mocked."""
    DAY = datetime(2026, 11, 28).date()
    NOW = datetime(2026, 11, 29, 13, 0, tzinfo=timezone.utc)

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="cheapreport_html_")
        d = self.dir
        books = {GATT: {"side": "yes", "px": 0.2, "size": 5000, "stop": "2026-11-30T05:00:00Z"},
                 CDEL: {"side": "yes", "px": 0.1, "size": 37500, "stop": "2026-12-02T05:00:00Z"},
                 E45: {"side": "yes", "px": 1, "size": 7500, "stop": "2026-12-04T05:00:00Z"},
                 D44: {"side": "no", "px": 2, "size": 4000, "stop": "2026-12-06T05:00:00Z"}}
        with open(os.path.join(d, "cheap_side_books.json"), "w", encoding="utf-8") as fh:
            json.dump({"markets": books}, fh)
        hist = os.path.join(d, "list_history.jsonl")
        with open(hist, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": "2026-11-20T05:00:00Z", "markets": dict(
                books, **{OLD: {"side": "yes", "px": 2, "size": 100, "stop": "2026-11-25T05:00:00Z"}})}) + "\n")
            fh.write(json.dumps({"at": "2026-11-25T00:00:00Z", "markets": books}) + "\n")
        with open(os.path.join(d, "cycle_log_2026-11-28.csv"), "w", encoding="utf-8") as fh:
            fh.write("ts,ticker,ext_bid,ext_ask,yes_depth,no_depth,target,est_frac,qual_sides,acct_pos,"
                     "own_pos,pool_per_day,quoted,own_bid_ct,own_ask_ct,own_bid_top\n")
            for hhmm in ("12:00", "12:10", "12:20"):
                fh.write(f"2026-11-28T{hhmm}:00Z,{D44},97,98,0,0,0,0.5,1,0,0,86.4,1,0,4000,0\n")
                fh.write(f"2026-11-28T{hhmm}:00Z,{E45},1,2,0,0,0,0.2,1,0,0,86.4,1,0,7500,0\n")
        for day, rows in (("2026-11-21", [_fill("2026-11-21T15:00:00Z", GATT, "yes", "bid", 0.2, 5000)]),
                          ("2026-11-22", [_fill("2026-11-22T15:00:00Z", E45, "yes", "bid", 1, 7500)]),
                          ("2026-11-23", [_fill("2026-11-23T15:00:00Z", OLD, "yes", "bid", 2, 100)]),
                          ("2026-11-28", [_fill("2026-11-28T15:00:00Z", D44, "no", "ask", 98, 100)])):
            with open(os.path.join(d, f"fills_{day}.jsonl"), "w", encoding="utf-8") as fh:
                for r in rows:
                    fh.write(json.dumps(r) + "\n")
        store = {"launch": "2026-11-20T05:00:00Z", "tickers": sorted(set(books) | {OLD}),
                 "days": {f"2026-11-{k}": {"rewards": 1.5, "fill_cost": 0.0, "markets": 4,
                                           "by_ticker": {GATT: 1.0, D44: 0.5}} for k in range(21, 28)}}
        with open(os.path.join(d, "cheap_report.json"), "w", encoding="utf-8") as fh:
            json.dump(store, fh)
        self.disc = os.path.join(d, "discover.json")
        with open(self.disc, "w", encoding="utf-8") as fh:
            json.dump({"at": "2026-11-29T12:30:00Z", "books": 144, "watching": ["KXFRENCHPRES"],
                       "candidates": []}, fh)
        self.resting = {E45: {"n": 7500.0, "rung": 0.0, "unwind": 7500.0, "other": 0.0},
                        D44: {"n": 4000.0, "rung": 4000.0, "unwind": 0.0, "other": 0.0}}
        self.patches = [
            mock.patch.object(imm, "STATUS_DIR", d),
            mock.patch.object(rep, "STORE", os.path.join(d, "cheap_report.json")),
            mock.patch.object(rep, "HISTORY", hist),
            mock.patch.object(rep.cs, "DISCOVER_OUT", self.disc),
            mock.patch.object(rep, "market_values", lambda ts: {
                t: {"yes": YES[t], "status": "active", "book": "1x2", "name": NAMES[t], "event": EVENTS[t]}
                for t in ts if t in YES}),
            mock.patch.object(rep, "event_titles", lambda evs: {e: TITLES[e] for e in evs if e in TITLES}),
            mock.patch.object(rep, "resting_now", lambda ts, sides=None: dict(self.resting)),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        shutil.rmtree(self.dir, ignore_errors=True)


class TestHtmlEmail(_Live):
    def test_the_numbers(self):
        c = rep.build(self.DAY, self.NOW)
        self.assertAlmostEqual(c["day_rew"], 0.84)               # D44 0.3 x 2 gaps, E45 0.12 x 2
        self.assertAlmostEqual(c["day_fill_cost"], 2.0)          # 100 NO at 2c
        self.assertAlmostEqual(c["day_fill_worth"], 2.5)         # at 2.5c (YES 97.5c)
        self.assertAlmostEqual(c["tot_rew"], 7 * 1.5 + 0.84)
        self.assertAlmostEqual(c["tot_cost"], 10.0 + 75.0 + 2.0 + 2.0)
        self.assertAlmostEqual(c["tot_worth"], 12.5 + 112.5 + 1.0 + 2.5)
        self.assertAlmostEqual(c["net_all"], 11.34 + 39.5)
        self.assertEqual(c["statuses"], {GATT: "full", CDEL: "aside", E45: "unwinding", D44: "resting",
                                         OLD: "delisted"})
        self.assertAlmostEqual(c["since_rew"][GATT], 7.0)
        self.assertAlmostEqual(c["since_rew"][D44], 4.1)
        self.assertAlmostEqual(c["prior7"][GATT], 7.0)
        self.assertEqual(c["prior7_days"], 7)
        self.assertEqual([k for k, _ in c["trend"]], [f"2026-11-{k}" for k in range(22, 29)])
        self.assertEqual((c["n_fills_day"], c["n_fills_all"]), (1, 4))

    def test_a_full_market_resting_its_sell_back_is_working_not_idle(self):
        # Jack 2026-11-29: 11/28's email had E45 (7,500 of 7,500, its ask
        # resting, $0.70 earned) under "filled to their cap and rest nothing"
        c = rep.build(self.DAY, self.NOW)
        self.assertEqual(c["verdict"], "WATCH")
        kinds = {w["kind"]: w for w in c["why_items"]}
        self.assertEqual(kinds["full"]["tickers"], [GATT])
        self.assertEqual(kinds["idle"]["tickers"], [CDEL])
        self.assertEqual(kinds["filled"]["bought_n"], 100.0)
        self.assertNotIn(E45, "; ".join(c["why"]))

    def test_the_page(self):
        c = rep.build(self.DAY, self.NOW)
        page = rep.render_html(c, self.NOW)
        self.assertIn("Cheap-side books: Sat Nov 28 (ET)", page)
        self.assertIn(">WATCH</b>", page)
        # Kalshi's names, escaped; the event titles without their "?"
        for s in ("Gabriel Attal", "Carole Delga", "At least 44", "Old &amp; &lt;odd&gt;",
                  "Next French presidential election winner<", "Democratic Senate seats after 2028 (Bracketed)",
                  "Seats &amp; &lt;more&gt;", "KXOLD-26"):
            self.assertIn(s, page)
        self.assertNotIn("<odd>", page)
        self.assertNotIn("<more>", page)
        # each market's status, in words
        for s in ("full: holds its cap, nothing rests", "standing aside: would not earn now",
                  "unwinding: a sell-back rests", "off the list", "NO 2c x 4,000", "YES 0.2c x 5,000"):
            self.assertIn(s, page)
        self.assertIn("4 markets listed (1 resting, 1 unwinding, 1 full, 1 standing aside)", page)
        # what to watch, by event, and the day's fill in the rung's own terms
        self.assertIn("1 market is full", page)
        self.assertIn("(Next French presidential election winner 1)", page)
        self.assertIn("1 market stands aside", page)
        self.assertIn("A rung filled yesterday: 100 contracts bought", page)
        self.assertIn("bought NO", page)
        self.assertIn("Fills yesterday", page)
        # the totals: the top table and By event's All row are the same numbers
        self.assertEqual(page.count("+$50.84"), 2)
        self.assertIn("+$1.34", page)                            # yesterday's net
        self.assertIn("$1.50", page)                             # a day over the 7 before
        self.assertIn("Sat 28 $0.84</b>", page)
        # the approval list is in the IMM daily review email since 12/06: one line here
        self.assertIn("New far-dated series for your OK: 0 new, 0 waiting at the latest check", page)
        self.assertIn("morning IMM daily review email", page)
        self.assertNotIn("None: no other series", page)

    def test_subject_and_text(self):
        c = rep.build(self.DAY, self.NOW)
        self.assertEqual(rep.subject(c), "Cheap-side books, Sat Nov 28: +$1.34 net (rewards $0.84 modelled, "
                                         "trading +$0.50 on 1 fill) -- WATCH; since launch +$50.84")
        text = rep.render(c)
        text.encode("ascii")                                     # the task log is cp1252
        rep.subject(c).encode("ascii")
        self.assertIn("1 market(s) filled to their cap and rest nothing: KXFRENCHPRES-27-GATT", text)

    def test_main_writes_the_page_and_sends_it_as_html(self):
        page_path = os.path.join(self.dir, "page.html")
        sent = []

        class FakeAlerter:
            enabled = True

            def __init__(self, *a, **k):
                pass

            def send_message(self, body, subject="", html=None):
                sent.append((body, subject, html))
                return True

        with mock.patch.object(rep.slr, "low_priority", lambda: None), \
                mock.patch.object(imm, "Alerter", FakeAlerter):
            self.assertEqual(rep.main(["--dry", "--day", "2026-11-28", "--html", page_path]), 0)
            self.assertEqual(sent, [])
            with open(page_path, encoding="utf-8") as fh:
                self.assertIn("Cheap-side books: Sat Nov 28 (ET)", fh.read())
            self.assertEqual(rep.main(["--test", "--day", "2026-11-28"]), 0)
        self.assertEqual(len(sent), 1)
        body, subj, html = sent[0]
        self.assertTrue(subj.startswith("[TEST] Cheap-side books, Sat Nov 28"))
        self.assertIn("<h2", html)
        self.assertIn("By market, yesterday", body)

    def test_the_scheduled_run_keeps_its_store_and_marker_and_sends_no_email(self):
        # retired 2026-12-28 (R-261227-06): the review prints the monitor and reads cheap_report.json
        sent = []

        class FakeAlerter:
            enabled = True

            def __init__(self, *a, **k):
                pass

            def send_message(self, body, subject="", html=None):
                sent.append(subject)
                return True

        today = datetime.now(timezone.utc).astimezone(imm.ET).date()
        marker = os.path.join(self.dir, f"imm_cheap_report_sent_{today}.marker")
        store = os.path.join(self.dir, "cheap_report.json")
        if os.path.exists(store):
            os.remove(store)
        with mock.patch.object(rep.slr, "low_priority", lambda: None), mock.patch.dict(os.environ), \
                mock.patch.object(imm, "Alerter", FakeAlerter):
            os.environ.pop("IMM_CHEAP_REPORT_EMAIL", None)
            self.assertEqual(rep.main([]), 0)
            self.assertEqual(sent, [])
            self.assertTrue(os.path.exists(store))
            self.assertTrue(os.path.exists(marker))
            self.assertEqual(rep.main([]), 0)                           # the marker: once a day
            self.assertEqual(rep.main(["--test"]), 0)                   # by hand it still sends
            self.assertEqual(len(sent), 1)
            os.remove(marker)
            os.environ["IMM_CHEAP_REPORT_EMAIL"] = "1"                  # the switch brings it back
            self.assertEqual(rep.main([]), 0)
        self.assertEqual(len(sent), 2)
        self.assertTrue(sent[1].startswith("Cheap-side books, "), sent[1])

    def test_a_broken_page_still_sends_the_text(self):
        sent = []

        class FakeAlerter:
            enabled = True

            def __init__(self, *a, **k):
                pass

            def send_message(self, body, subject="", html=None):
                sent.append(html)
                return True

        with mock.patch.object(rep.slr, "low_priority", lambda: None), \
                mock.patch.object(rep, "render_html", side_effect=KeyError("x")), \
                mock.patch.object(imm, "Alerter", FakeAlerter):
            self.assertEqual(rep.main(["--test", "--day", "2026-11-28"]), 0)
        self.assertEqual(sent, [None])


class TestTrialEmail(_Live):
    """--trial: THE FOOT TRAFFIC LONGSHOT TRIAL's email (Jack 2026-12-10: "1-2c only",
    to "Build it at up to 5c, $50 a market, with the $300 trial stop?") -- the same
    email over the trial's own list, list history, store and sent-marker."""

    def setUp(self):
        super().setUp()
        d = self.dir
        trial = {D44: {"side": "no", "px": 2, "size": 2500, "stop": "2026-12-06T05:00:00Z"}}
        with open(os.path.join(d, imm.CA_TRIAL_FILE), "w", encoding="utf-8") as fh:
            json.dump({"stop": "2027-01-01T05:00:00Z", "markets": trial}, fh)
        self.thist = os.path.join(d, "trial_history.jsonl")
        with open(self.thist, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": "2026-11-25T00:00:00Z", "markets": trial}) + "\n")
        self.tstore = os.path.join(d, "ca_trial_report.json")
        for p in (mock.patch.object(rep, "TRIAL_STORE", self.tstore),
                  mock.patch.object(rep, "TRIAL_HISTORY", self.thist),
                  mock.patch.dict(rep.TRIAL, {"on": False})):
            p.start()
            self.patches.append(p)

    def test_its_own_list_words_and_stop(self):
        rep.TRIAL["on"] = True
        with mock.patch.object(rep, "STORE", self.tstore), mock.patch.object(rep, "HISTORY", self.thist):
            c = rep.build(self.DAY, self.NOW)
            text, subj, page = rep.render(c), rep.subject(c), rep.render_html(c, self.NOW)
        self.assertTrue(subj.startswith("Foot traffic longshot trial, Sat Nov 28: "), subj)
        self.assertIn("modelled rewards on 1 foot traffic trial markets", text)
        self.assertNotIn(GATT, text)                       # the cheap-side books are not the trial's
        self.assertNotIn(E45, text)
        self.assertIsNone(c["disc_line"])                  # no new-series section
        self.assertIn("The trial stop: the trial's fills hold $2.00 at cost; the bot stops every "
                      "trial rung at $300.", text)
        self.assertIn("run-logs/incentive-mm/ca_cheap_trial.json", text)
        # the trial's end is its list's own "stop" (ca_ft_trial.py --until), never a date in the email
        self.assertIn("(the trial lists each program period ending by 12/31 ET; from 01/01 05:00Z its list "
                      "is empty).", text)
        self.assertIn("the trial lists each program period ending by 12/31 (its list is empty from "
                      "01/01 05:00Z).", page)
        self.assertIn(f"at most ${imm.CA_TRIAL_MAX_USD:g} a market, each program period ending by the "
                      "trial's end (12/31). Each rung stops 7 days before the month its market measures ends, "
                      "and leaves sooner if it cannot earn Kalshi's $1 minimum by then. "
                      "The bot stops every trial rung", rep.words()["intro"])
        with open(imm.ca_trial_path(), "w", encoding="utf-8") as fh:     # no stop: said so, no date
            json.dump({"markets": {}}, fh)
        self.assertEqual(rep.trial_end(), (None, None))
        self.assertIn("its end is unread", rep.trial_end_words())
        self.assertIn("Foot traffic longshot trial: Sat Nov 28 (ET)", page)
        self.assertIn("The trial stop: the trial", page)
        text.encode("ascii")
        subj.encode("ascii")
        with mock.patch.object(imm, "CA_TRIAL_STOP_USD", 2.0):
            self.assertTrue(rep.trial_stop_words(c).endswith("-- REACHED, no trial rung rests."))
        with mock.patch.object(imm, "CA_TRIAL_STOP_USD", 0.0):
            self.assertIn("is off", rep.trial_stop_words(c))
        # the plain email says none of it
        rep.TRIAL["on"] = False
        c = rep.build(self.DAY, self.NOW)
        self.assertNotIn("trial", rep.render(c))
        self.assertIn("(the hourly re-scan lists the next periods).", rep.render(c))
        self.assertIn("the hourly re-scan lists each market's next period.", rep.render_html(c, self.NOW))
        self.assertTrue(rep.subject(c).startswith("Cheap-side books, "))

    def test_the_markets_jack_asked_about_come_first(self):
        # Jack 2026-12-10: "let me know how these perform" -- pinned, listed or not
        rep.TRIAL["on"] = True
        with mock.patch.object(rep, "STORE", self.tstore), mock.patch.object(rep, "HISTORY", self.thist), \
                mock.patch.object(rep, "TRIAL_PINNED", (D44, OLD)):
            c = rep.build(self.DAY, self.NOW)
            text, page = rep.render(c), rep.render_html(c, self.NOW)
        rows = {r["t"]: r for r in rep.pinned_rows(c)}
        self.assertEqual(list(rows), [D44, OLD])
        self.assertEqual(rows[D44]["rung"], "NO 2c x 2,500")
        self.assertEqual((rows[D44]["n"], rows[D44]["held_side"]), (100.0, "no"))
        self.assertAlmostEqual(rows[D44]["cost"], 2.0)
        self.assertEqual((rows[OLD]["rung"], rows[OLD]["n"], rows[OLD]["net"]), ("off the list", 0.0, 0.0))
        self.assertIn("The markets you asked about (rewards yesterday / since the trial started; fills; net):",
                      text)
        self.assertIn(f"  {D44} (Seats & <more>: At least 44): NO 2c x 2,500; ", text)
        self.assertIn("holds 100 NO (cost $2.00, worth $2.50)", text)
        self.assertIn(f"  {OLD} (", text)
        self.assertLess(text.index("The markets you asked about"), text.index("By market, yesterday"))
        text.encode("ascii")
        self.assertLess(page.index("The markets you asked about"), page.index("What to watch"))
        self.assertIn("Seats &amp; &lt;more&gt;: At least 44", page)
        # the cheap-side email never shows them
        rep.TRIAL["on"] = False
        c = rep.build(self.DAY, self.NOW)
        self.assertEqual(c["pinned"], [])
        self.assertNotIn("you asked about", rep.render(c) + rep.render_html(c, self.NOW))

    def test_main_sends_under_its_own_tag_store_and_marker(self):
        sent = []

        class FakeAlerter:
            enabled = True

            def __init__(self, tag, *a, **k):
                self.tag = tag

            def send_message(self, body, subject="", html=None):
                sent.append((self.tag, subject))
                return True

        with open(rep.STORE, encoding="utf-8") as fh:
            cheap_store = fh.read()
        with mock.patch.object(rep.slr, "low_priority", lambda: None), \
                mock.patch.object(imm, "Alerter", FakeAlerter):
            self.assertEqual(rep.main(["--trial"]), 0)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "IMM-CA-TRIAL")
        self.assertTrue(sent[0][1].startswith("Foot traffic longshot trial, "), sent[0][1])
        today = datetime.now(timezone.utc).astimezone(imm.ET).date()
        self.assertTrue(os.path.exists(os.path.join(self.dir, f"imm_ca_trial_report_sent_{today}.marker")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, f"imm_cheap_report_sent_{today}.marker")))
        self.assertTrue(os.path.exists(self.tstore))
        with open(os.path.join(self.dir, "cheap_report.json"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), cheap_store)       # the cheap-side store untouched


class TestWatchOnChanges(_Live):
    """Jack 2026-11-29: "Yes, only on changes" -- WATCH fires on what changed
    since the last email (a fill; a market that rested then and rests nothing
    now; the list going empty; an unread order read), not on markets that
    already rested nothing (11/26-28 read WATCH every morning on the same full
    French presidency markets)."""
    AT = "2026-11-28T13:31:00Z"                                  # the last email: Sat 08:31 ET

    def _store(self, fn):
        p = os.path.join(self.dir, "cheap_report.json")
        with open(p, encoding="utf-8") as fh:
            s = json.load(fh)
        fn(s)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(s, fh)

    def _base(self, statuses, day="2026-11-27", at=None):
        def put(s):
            s["days"].setdefault(day, {"rewards": 0.0, "fill_cost": 0.0, "markets": 0, "by_ticker": {}})
            s["days"][day].update(statuses=statuses, statuses_at=at or self.AT)
        self._store(put)

    def _no_fills(self):
        open(os.path.join(self.dir, "fills_2026-11-28.jsonl"), "w").close()

    def _kinds(self, c):
        return {w["kind"]: w for w in c["why_items"]}

    def test_markets_resting_nothing_at_the_last_email_too_are_a_note_not_watch(self):
        self._base({GATT: "full", CDEL: "aside", E45: "unwinding", D44: "resting", OLD: "delisted"})
        self._no_fills()
        c = rep.build(self.DAY, self.NOW)
        self.assertEqual((c["verdict"], c["why"], c["stopped"], c["base_day"]), ("KEEP", [], [], "2026-11-27"))
        k = self._kinds(c)
        self.assertEqual((k["before"]["full"], k["before"]["idle"], k["before"]["watch"]), ([GATT], [CDEL], False))
        self.assertNotIn("full", k)
        self.assertNotIn("idle", k)
        text = rep.render(c)
        text.encode("ascii")
        self.assertIn("Nothing new since the last email (Sat 11/28 08:31 ET): no fills, and no listed market "
                      "stopped resting.", text)
        self.assertIn("Not a reason to watch: 2 market(s) rested nothing at the last email (Sat 11/28 08:31 ET) "
                      "and still rest nothing: 1 full: KXFRENCHPRES-27-GATT; 1 standing aside: "
                      "KXFRENCHPRES-27-CDEL.", text)
        self.assertTrue(rep.subject(c).endswith(" -- KEEP; since launch " + rep.usd(c["net_all"])))
        page = rep.render_html(c, self.NOW)
        self.assertIn(">KEEP</b>", page)
        self.assertIn("Nothing new since the last email (Sat Nov 28, 08:31 ET): no fills, and no listed market "
                      "stopped resting.", page)
        self.assertIn("Not a reason to watch: 2 markets rested nothing at the last email and still rest nothing: "
                      "1 full (Next French presidential election winner 1), 1 standing aside (Next French "
                      "presidential election winner 1).", page)
        self.assertNotIn("since the last email</b>", page)
        # the page still shows each market's status
        self.assertIn("full: holds its cap, nothing rests", page)
        self.assertIn("standing aside: would not earn now", page)

    def test_a_market_that_rested_at_the_last_email_and_rests_nothing_now_is_watch(self):
        # GATT rested its rung and went full; CDEL's unwind rested and now nothing does
        self._base({GATT: "resting", CDEL: "unwinding", E45: "unwinding", D44: "resting"})
        self._no_fills()
        c = rep.build(self.DAY, self.NOW)
        self.assertEqual((c["verdict"], c["stopped"]), ("WATCH", sorted([GATT, CDEL])))
        k = self._kinds(c)
        self.assertEqual((k["full"]["tickers"], k["full"]["new"]), ([GATT], True))
        self.assertEqual((k["idle"]["tickers"], k["idle"]["new"]), ([CDEL], True))
        for absent in ("before", "fresh", "nobase", "filled"):
            self.assertNotIn(absent, k)
        text = rep.render(c)
        self.assertIn("Why WATCH: 1 market(s) that rested at the last email (Sat 11/28 08:31 ET) rest nothing now, "
                      "full at their cap: KXFRENCHPRES-27-GATT; 1 market(s) that rested at the last email (Sat "
                      "11/28 08:31 ET) stand aside now", text)
        self.assertNotIn("Not a reason to watch", text)
        page = rep.render_html(c, self.NOW)
        self.assertIn("1 market that rested at the last email (Sat Nov 28, 08:31 ET) rests nothing now and is "
                      "full: it holds the cap, so it earns nothing (Next French presidential election winner 1).",
                      page)
        self.assertIn("1 market that rested at the last email (Sat Nov 28, 08:31 ET) stands aside now: the rung "
                      "rests only while it would earn (Next French presidential election winner 1).", page)
        self.assertEqual(page.count("since the last email</b>"), 2)       # both marked in the Markets table

    def test_a_fill_is_watch_and_the_markets_that_stood_are_still_a_note(self):
        self._base({GATT: "full", CDEL: "aside", E45: "unwinding", D44: "resting"})
        c = rep.build(self.DAY, self.NOW)                        # D44 filled 100 NO in the day
        self.assertEqual(c["verdict"], "WATCH")
        k = self._kinds(c)
        self.assertEqual(k["filled"]["bought_n"], 100.0)
        self.assertEqual((k["before"]["full"], k["before"]["idle"]), ([GATT], [CDEL]))
        self.assertEqual(c["why"], ["a rung filled yesterday (100 contracts)"])
        page = rep.render_html(c, self.NOW)
        self.assertIn("A rung filled yesterday: 100 contracts bought", page)
        self.assertIn("Not a reason to watch: 2 markets rested nothing at the last email", page)

    def test_listed_since_the_last_email_and_resting_nothing_is_a_note(self):
        self._base({GATT: "full", E45: "unwinding", D44: "resting", CDEL: "delisted"})
        self._no_fills()
        c = rep.build(self.DAY, self.NOW)
        self.assertEqual(c["verdict"], "KEEP")
        k = self._kinds(c)
        self.assertEqual((k["fresh"]["tickers"], k["fresh"]["watch"]), ([CDEL], False))
        self.assertEqual(k["before"]["full"], [GATT])
        self.assertIn("1 market(s) listed since the last email rest nothing yet: KXFRENCHPRES-27-CDEL",
                      rep.render(c))
        self.assertIn("1 market listed since the last email rests nothing yet (Next French presidential election "
                      "winner 1)", rep.render_html(c, self.NOW))

    def test_no_record_counts_every_market_resting_nothing_as_new(self):
        self._no_fills()                                         # the fixture's days have no statuses
        c = rep.build(self.DAY, self.NOW)
        self.assertEqual((c["verdict"], c["base_day"], c["stopped"]), ("WATCH", None, []))
        k = self._kinds(c)
        self.assertEqual((k["full"]["tickers"], k["full"]["new"]), ([GATT], False))
        self.assertEqual(k["idle"]["tickers"], [CDEL])
        self.assertFalse(k["nobase"]["watch"])
        self.assertIn("there is no record of what rested at the last email, so these count as new", rep.render(c))
        page = rep.render_html(c, self.NOW)
        self.assertIn("1 market is full", page)
        self.assertIn("There is no record of what rested at the last email, so these count as new", page)

    def test_the_base_is_the_newest_earlier_record_and_the_run_records_its_own(self):
        self._base({GATT: "resting", CDEL: "resting"}, day="2026-11-25", at="2026-11-25T13:31:00Z")
        self._base({GATT: "full", CDEL: "aside"}, day="2026-11-27")
        self._base({GATT: "resting", CDEL: "resting"}, day="2026-11-28", at="2026-11-29T10:00:00Z")  # today's own
        self._no_fills()
        c = rep.build(self.DAY, self.NOW)
        self.assertEqual((c["base_day"], c["base_at"], c["verdict"]), ("2026-11-27", self.AT, "KEEP"))
        rec = c["store"]["days"]["2026-11-28"]
        self.assertEqual((rec["statuses"], rec["statuses_at"]), (c["statuses"], "2026-11-29T13:00:00Z"))
        # a sent run writes it to the store; a dry run writes nothing
        sent = []

        class FakeAlerter:
            enabled = True

            def __init__(self, *a, **k):
                pass

            def send_message(self, body, subject="", html=None):
                sent.append(subject)
                return True

        def on_disk():
            with open(os.path.join(self.dir, "cheap_report.json"), encoding="utf-8") as fh:
                return json.load(fh)["days"]["2026-11-28"]

        with mock.patch.object(rep.slr, "low_priority", lambda: None), \
                mock.patch.object(imm, "Alerter", FakeAlerter):
            self.assertEqual(rep.main(["--dry", "--day", "2026-11-28"]), 0)
            self.assertEqual(on_disk()["statuses_at"], "2026-11-29T10:00:00Z")
            self.assertEqual(rep.main(["--test", "--day", "2026-11-28"]), 0)
        rec = on_disk()
        self.assertEqual(rec["statuses"], {GATT: "full", CDEL: "aside", E45: "unwinding", D44: "resting",
                                           OLD: "delisted"})
        self.assertNotEqual(rec["statuses_at"], "2026-11-29T10:00:00Z")
        self.assertEqual(len(sent), 1)

    def test_an_unread_order_read_is_watch_and_keeps_the_days_record(self):
        self._base({GATT: "full", CDEL: "aside", E45: "unwinding", D44: "resting"})
        self._base({GATT: "full"}, day="2026-11-28", at="2026-11-29T13:31:00Z")
        self._no_fills()
        with mock.patch.object(rep, "resting_now", lambda ts, sides=None: None):
            c = rep.build(self.DAY, self.NOW)
        self.assertEqual(c["verdict"], "WATCH")
        k = self._kinds(c)
        self.assertIn("unread", k)
        for absent in ("full", "idle", "before"):
            self.assertNotIn(absent, k)
        rec = c["store"]["days"]["2026-11-28"]
        self.assertEqual((rec["statuses"], rec["statuses_at"]), ({GATT: "full"}, "2026-11-29T13:31:00Z"))
        self.assertIn("The bot's resting orders could not be read", rep.render_html(c, self.NOW))

    def test_the_list_going_empty_is_watch_once(self):
        with open(os.path.join(self.dir, "cheap_side_books.json"), "w", encoding="utf-8") as fh:
            json.dump({"markets": {}}, fh)
        self._no_fills()
        self._base({GATT: "full", CDEL: "aside", D44: "resting"})
        c = rep.build(self.DAY, self.NOW)
        self.assertEqual(c["verdict"], "WATCH")
        self.assertIn("nothing is listed", c["why"])
        self._base({GATT: "delisted", OLD: "delisted"})          # nothing listed at the last email either
        c = rep.build(self.DAY, self.NOW)
        self.assertEqual((c["verdict"], c["why"]), ("KEEP", []))
        self.assertIn("nothing is listed, as at the last email", c["notes"])
        self.assertIn("Nothing is listed, as at the last email.", rep.render_html(c, self.NOW))


class TestRestingSplit(unittest.TestCase):
    def test_rung_and_unwind_by_the_listed_contract(self):
        pre = imm.CLIENT_ORDER_PREFIX + "-r1-"
        orders = [
            {"ticker": "Y", "client_order_id": pre + "a", "side": "yes", "action": "buy",
             "remaining_count": 100, "yes_price_dollars": "0.0100"},           # a YES rung's bid
            {"ticker": "Y", "client_order_id": pre + "b", "side": "yes", "action": "sell",
             "remaining_count": 40, "yes_price_dollars": "0.0200"},            # its sell-back
            {"ticker": "N", "client_order_id": pre + "c", "side": "no", "action": "buy",
             "remaining_count": 500, "no_price_dollars": "0.0200"},            # a NO rung (YES ask)
            {"ticker": "N", "client_order_id": pre + "d", "side": "no", "action": "sell",
             "remaining_count": 7, "no_price_dollars": "0.0300"},              # the NO sold back
            {"ticker": "Y", "client_order_id": "hand-1", "side": "yes", "action": "buy",
             "remaining_count": 999, "yes_price_dollars": "0.0100"},           # not the bot's
            {"ticker": "Z", "client_order_id": pre + "e", "side": "yes", "action": "buy",
             "remaining_count": 5, "yes_price_dollars": "0.0100"},             # not asked for
        ]
        client = mock.Mock()
        client.get.return_value = {"orders": orders, "cursor": ""}
        with mock.patch.object(imm, "_fair_reader_client", return_value=client):
            out = rep.resting_now({"Y", "N"}, {"Y": "yes", "N": "no"})
        self.assertEqual(out["Y"], {"n": 140.0, "rung": 100.0, "unwind": 40.0, "other": 0.0})
        self.assertEqual(out["N"], {"n": 507.0, "rung": 500.0, "unwind": 7.0, "other": 0.0})
        self.assertNotIn("Z", out)

    def test_a_failed_read_is_none_and_every_market_reads_unread(self):
        with mock.patch.object(imm, "_fair_reader_client", side_effect=RuntimeError("down")):
            self.assertIsNone(rep.resting_now({"Y"}))
        self.assertEqual(rep.status_of("Y", {"Y": {"size": 10}}, None, {}), "unread")
        self.assertEqual(rep.rest_n(None, "Y"), 0.0)


class TestDiscoverPointer(unittest.TestCase):
    """Jack 2026-12-06: "bring 'cheap book suggestions for you to approve' into
    the daily review email so its centralized" -- the list is in the review
    (imm_review.py section 6d); this email keeps one line, and marks nothing."""

    def _c(self, s, new, timing="scheduled"):
        return {"series": s, "title": f"{s} & co", "timing": timing, "new": new, "usd_day": 3.0}

    def test_counts_and_where_the_list_is(self):
        self.assertIn("did not run", rep.discover_pointer(None))
        self.assertIn("could not be read (ValueError('x'))", rep.discover_pointer(None, "ValueError('x')"))
        d = {"at": "2026-11-09T13:30:00Z", "books": 300, "watching": ["A"],
             "candidates": [self._c("KXNEW", True), self._c("KXOLD", False),
                            self._c("KXPROOF", True, timing="sudden"), self._c("KXOLDSUD", False, timing="soon")]}
        line = rep.discover_pointer(d)
        self.assertIn("1 new, 1 waiting at the latest check", line)
        self.assertIn("morning IMM daily review email", line)
        self.assertNotIn("KXNEW", line)

    def test_the_review_mirrors_the_timing_labels(self):
        # imm_review cannot import cheap_scan (it imports the bot): it mirrors these
        import imm_review as rv
        self.assertEqual(rv.CHEAP_TIMING_LABELS, rep.cs.TIMING_LABELS)
        self.assertEqual(rv.CHEAP_TIMING_PASS, rep.cs.TIMING_PASS)

    def test_the_email_no_longer_marks_series_emailed(self):
        # the review's real send marks them (send_imm_review.main -> imm_review.mark_cheap_emailed)
        with open(rep.__file__, encoding="utf-8") as fh:
            self.assertNotIn("mark_emailed(", fh.read())


if __name__ == "__main__":
    unittest.main()
