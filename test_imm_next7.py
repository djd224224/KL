"""Tests for imm_next7.py, the next-7-days block both morning emails print (Jack
2026-12-28, "Build all"): the settle-by date, the at-risk rule, the ladder floor
and the words. Pure functions: nothing here reads a file or calls Kalshi."""

import unittest

import imm_test_sandbox  # never the live run-logs: every test module installs it
imm_test_sandbox.install()  # before any KL import
import imm_next7 as nx  # noqa: E402

FIRST = "2026-12-28"
NOW = nx.day_start(FIRST) + 7 * 3600


def rec(ev, close=None, exp=None, occ=None, st=None, lo=None, hi=None, res="", title="a market"):
    return nx.market_record({"event_ticker": ev, "title": title, "close_time": close, "expected_expiration_time": exp,
                             "occurrence_datetime": occ, "strike_type": st, "floor_strike": lo, "cap_strike": hi,
                             "result": res})


def run(positions, recs, floors=None):
    return nx.settlements(positions, recs, NOW, FIRST, lambda e: e.split("-")[0], lambda e, m: f"{e} {m}", floors=floors)


class DateTests(unittest.TestCase):
    def test_midnight_belongs_to_the_day_before(self):
        self.assertEqual(nx.et_day(nx.parse_ts("2027-01-01T05:00:00Z")), "2026-12-31")
        self.assertEqual(nx.et_day(nx.parse_ts("2027-01-01T05:00:01Z")), "2027-01-01")
        self.assertEqual(nx.window(FIRST), (FIRST, "2027-01-03"))
        self.assertEqual((nx.day_label("2027-01-03"), nx.stamp(NOW), nx.stamp(None)), ("Sun 1/3", "12/28 07:00", "?"))

    def test_the_occurrence_first_then_the_earlier_time_ahead(self):
        def by(**kw):
            at = nx.decides(rec("E", **kw), NOW)
            return at and nx.et_day(at)
        jan3, feb1, jan5 = "2027-01-03T18:00:00Z", "2027-02-01T15:00:00Z", "2027-01-05T18:00:00Z"
        self.assertEqual(by(occ=jan3, close=feb1, exp=feb1), "2027-01-03")     # a placeholder expiration
        self.assertEqual(by(close=feb1, exp=jan5), "2027-01-05")
        past = "2026-12-27T18:00:00Z"
        self.assertEqual(by(occ=past, close=past, exp=jan5), "2027-01-05")
        self.assertIsNone(by(occ=past, close=past, exp=past))
        self.assertIsNone(by(close="not a time"))


class FloorTests(unittest.TestCase):
    R = {"50": rec("E", st="greater", lo=50), "60": rec("E", st="greater", lo=60),
         "b": rec("E", st="between", lo=51, hi=60), "u": rec("E", st="less", hi=50), "x": rec("E", st="custom")}

    def test_what_a_ladder_pays_whatever_happens(self):
        self.assertEqual(nx.ladder_floor(self.R, {"50": 100, "60": -100}), 100)   # one side always pays
        self.assertEqual(nx.ladder_floor(self.R, {"50": 100, "60": -40}), 40)
        self.assertEqual(nx.ladder_floor(self.R, {"50": -100, "60": 100}), 0)     # both lose from 50 to 60
        self.assertEqual(nx.ladder_floor(self.R, {"u": -10, "b": -10, "60": -10}), 20)     # at most one is YES

    def test_no_floor_where_the_strikes_are_not_a_ladder(self):
        self.assertEqual(nx.ladder_floor(self.R, {"50": 100}), 0)
        self.assertEqual(nx.ladder_floor(self.R, {"50": 100, "x": -100}), 0)
        self.assertEqual(nx.ladder_floor(self.R, {"50": 100, "unread": -100}), 0)
        # one strike on two subjects (two cities over 50): both can lose
        twin = dict(self.R, other=rec("E", st="greater", lo=50))
        self.assertEqual(nx.ladder_floor(twin, {"50": 100, "other": -100}), 0)


class SettlementTests(unittest.TestCase):
    TUE, JAN = "2026-12-29T20:00:00Z", "2027-01-09T20:00:00Z"

    def test_at_risk_leaves_out_the_floor_and_the_near_certain(self):
        recs = {"L-1-50": rec("L-1", self.TUE, st="greater", lo=50), "L-1-60": rec("L-1", self.TUE, st="greater", lo=60),
                "S-1-A": rec("S-1", self.TUE), "S-1-B": rec("S-1", self.TUE), "FAR-1-A": rec("FAR-1", self.JAN)}
        pos = {"L-1-50": {"pos": 100, "paid": 1, "px": 0.70}, "L-1-60": {"pos": -100, "paid": 1, "px": 0.50},
               "S-1-A": {"pos": 1000, "paid": 1, "px": 0.98}, "S-1-B": {"pos": -100, "paid": 1, "px": 0.90},
               "FAR-1-A": {"pos": 10, "paid": 1, "px": 0.5}, "FLAT-1-A": {"pos": 0, "paid": 0, "px": 0.5}}
        s = run(pos, recs)
        d, = s["days"]
        self.assertEqual((d["day"], d["markets"], d["events"]), ("2026-12-29", 4, 2))
        rows = {r["group"]: (r["worth"], r["risk"]) for r in d["rows"]}
        self.assertEqual(rows, {"L": (20.0, 20.0), "S": (990.0, 10.0)})     # $120 less the $100 that pays anyway
        self.assertEqual([r["group"] for r in d["rows"]], ["L", "S"])       # by dollars at risk
        self.assertEqual((s["markets"], s["worth"], s["risk"], s["held"]), (4, 1010.0, 30.0, 5))
        # Kalshi's own refund, when the caller has it, takes the place of the worked-out floor
        self.assertEqual(run(pos, recs, floors={"L-1": 115.0})["risk"], 15.0)
        self.assertEqual(run(pos, recs, floors={})["risk"], 130.0)

    def test_a_floor_is_dropped_when_the_event_settles_on_two_days(self):
        recs = {"L-1-50": rec("L-1", self.TUE, st="greater", lo=50), "L-1-60": rec("L-1", self.JAN, st="greater", lo=60)}
        pos = {"L-1-50": {"pos": 100, "paid": 1, "px": 0.70}, "L-1-60": {"pos": -100, "paid": 1, "px": 0.50}}
        self.assertEqual(run(pos, recs)["risk"], 70.0)

    def test_decided_late_unread_and_unpriced(self):
        past = "2026-12-27T18:00:00Z"
        recs = {"D-1-A": rec("D-1", past, res="yes"), "D-1-B": rec("D-1", past, res="no"), "P-1-A": rec("P-1", past),
                "N-1-A": rec("N-1", self.TUE)}
        pos = {"D-1-A": {"pos": 10, "paid": 1, "px": 0.4}, "D-1-B": {"pos": 10, "paid": 1, "px": 0.4},
               "P-1-A": {"pos": 10, "paid": 1, "px": 0.4}, "N-1-A": {"pos": 10, "paid": 6.0, "px": None},
               "U-1-A": {"pos": 10, "paid": 1, "px": 0.3}}
        s = run(pos, recs)
        self.assertEqual([(d["day"], d["worth"], d["risk"]) for d in s["days"]],
                         [("2026-12-28", 10.0, 0.0), ("2026-12-29", 6.0, 6.0)])     # decided: paid, nothing at risk
        self.assertEqual((s["late"], s["unread"]), ({"markets": 1, "worth": 4.0}, {"markets": 1, "worth": 3.0}))
        note = nx.settle_note(s)
        self.assertIn("Past their date and not settled yet: 1 market worth $4.", note)
        self.assertIn("No date read for 1 market worth $3: not in these totals.", note)


class CorrGroupTests(unittest.TestCase):
    """R-261228-08: a day's at risk by the bot's correlated groups, beside each group's cap."""
    GROUPS = {"A-1": [("rain:2026-12", 1)], "A-2": [("rain:2026-12", 1)], "B-1": [("rain:2026-12", -1)],
              "C-1": [("person:2028:ABES", 1), ("party:2028", 1)], "D-1": []}
    STATUS = {"groups": {"rain:2026-12": {"cap": 1000.0, "up_is": "wetter", "down_is": "drier"}},
              "group_caps": {}, "kinds": {"person": {"cap": 7500.0}, "party": {"cap": 5000.0}}}

    def day(self, floors=None, status=STATUS):
        pos = {"A-1": {"pos": -2000, "paid": 0, "px": 0.4}, "A-2": {"pos": -1000, "paid": 0, "px": 0.5},
               "B-1": {"pos": -100, "paid": 0, "px": 0.5}, "C-1": {"pos": 500, "paid": 0, "px": 0.2},
               "D-1": {"pos": 4000, "paid": 0, "px": 0.6}, "A-3": {"pos": 100, "paid": 0, "px": 0.99}}
        recs = {t: rec(t[0], close="2026-12-28T20:00:00Z") for t in pos}
        s = nx.settlements(pos, recs, NOW, FIRST, lambda e: e, lambda e, m: e, floors=floors or {},
                           corr=lambda t: self.GROUPS.get(t, []))
        nx.add_caps(s, status)
        return s, s["days"][0]

    def test_each_group_by_the_way_it_loses_and_the_rest_in_none(self):
        s, d = self.day()
        by = {y["group"]: y for y in d["corr"]}
        rain = by["rain:2026-12"]
        # short 3,000 YES: 1,200 + 500 lost if it rains; the short of the market that pays when dry, 50 if it does not
        self.assertEqual((rain["up"], rain["down"], rain["risk"], rain["markets"]), (1700.0, 50.0, 1750.0, 3))
        self.assertEqual((rain["cap"], rain["over"]), (1000.0, True))
        self.assertEqual((by["person:2028:ABES"]["down"], by["person:2028:ABES"]["cap"], by["party:2028"]["cap"]),
                         (100.0, 7500.0, 5000.0))            # not in the file: its kind's cap
        self.assertEqual((by[nx.NO_GROUP]["risk"], by[nx.NO_GROUP]["markets"]), (2400.0, 1))    # the 99c one is decided
        self.assertEqual(d["risk"], 1700.0 + 50.0 + 100.0 + 2400.0)                    # the day's total is as before
        self.assertEqual(nx.corr_words(d), "By correlated group: rain 2026-12 $1,700 if wetter, $50 if drier, cap $1,000, "
                         "AT RISK OVER ITS GROUP CAP; party 2028 $100 if its factor falls, cap $5,000; person 2028 ABES "
                         "$100 if its factor falls, cap $7,500; in no group $2,400")
        self.assertIn("means look, not a breach", nx.settle_note(s))

    def test_a_group_never_has_more_at_risk_than_its_event(self):
        _s, d = self.day(floors={"A": 1000.0})            # Kalshi returns 1,000 of event A whatever happens
        rain = next(y for y in d["corr"] if y["group"] == "rain:2026-12")
        self.assertEqual((rain["up"], rain["over"]), (799.0, False))         # 1,200 + 500 + 99 worth, less 1,000

    def test_without_caps_or_without_the_map(self):
        s, d = self.day(status={})
        self.assertIn("rain 2026-12 $1,700 if its factor rises, $50 if its factor falls, cap not read;", nx.corr_words(d))
        s["caps_error"] = "no corr_groups.json"
        self.assertIn("The caps were not read: no corr_groups.json.", nx.settle_note(s))
        plain = run({"A-1": {"pos": 100, "paid": 0, "px": 0.4}}, {"A-1": rec("A", close="2026-12-28T20:00:00Z")})
        self.assertNotIn("corr", plain["days"][0])                                       # the digest's block
        self.assertEqual(nx.corr_words(plain["days"][0]), "")
        self.assertNotIn("20c move", nx.settle_note(plain))

    def test_both_emails_words_and_the_fold(self):
        s, _d = self.day()
        block = {"from": FIRST, "to": nx.window(FIRST)[1], "settle": s}
        self.assertIn("AT RISK OVER ITS GROUP CAP", "\n".join(nx.text(block)))
        for brief in (False, True):                       # folded, a day over a cap still says so
            self.assertIn("<b>AT RISK OVER ITS GROUP CAP</b>", nx.html(block, brief=brief))
        for y in s["days"][0]["corr"]:
            y["over"] = False
        self.assertIn("By correlated group", nx.html(block))
        self.assertNotIn("By correlated group", nx.html(block, brief=True))
        s["days"][0]["corr"] = [y for y in s["days"][0]["corr"] if y["group"] == nx.NO_GROUP]
        self.assertNotIn("By correlated group", nx.html(block))              # nothing of the day is in a group
        self.assertNotIn("20c move", nx.settle_note(s))


class WordsTests(unittest.TestCase):
    def day(self, risks):
        rows = [{"group": f"G{i}", "events": 2, "markets": 2, "worth": r + 1, "risk": r, "top": "Top <event>"}
                for i, r in enumerate(risks)]
        return {"day": "2026-12-29", "markets": 2 * len(rows), "events": 2 * len(rows), "rows": rows,
                "worth": sum(r["worth"] for r in rows), "risk": sum(risks)}

    def n7(self, risks=(900.0, 200.0, 50.0), **kw):
        d = self.day(list(risks))
        return dict({"from": FIRST, "to": "2027-01-03", "settle": {
            "to": "2027-01-03", "markets": d["markets"], "worth": d["worth"], "risk": d["risk"], "days": [d],
            "late": {"markets": 0, "worth": 0}, "unread": {"markets": 0, "worth": 0}}}, **kw)

    def test_the_rows_a_day_prints(self):
        show, rest = nx.split_rows(self.day([900, 800, 700, 600, 500, 20]))
        self.assertEqual((len(show), rest), (4, {"groups": 2, "events": 4, "worth": 522, "risk": 520}))
        show, rest = nx.split_rows(self.day([40, 30]))                     # a small day keeps its largest
        self.assertEqual((len(show), rest["groups"]), (1, 1))
        self.assertEqual(nx.split_rows(self.day([0.0, 0.0])), ([], None))
        self.assertEqual(nx.split_rows(self.day([500])), (self.day([500])["rows"], None))

    def test_text_and_html_say_the_same(self):
        n7 = self.n7(dates=[{"day": "2026-12-30", "kind": "test", "id": "ls", "what": "The longshot trial"},
                            {"day": "2026-12-30", "kind": "recheck", "id": "R-1", "what": "x" * 200},
                            {"day": "2027-01-04", "kind": "test", "id": "late", "what": "Out of the window"}],
                     programs={"at": NOW, "on": "2026-12-27", "listed": 9, "last_end": "2026-12-31", "days": [
                         {"day": "2026-12-31", "markets": 3, "usd": 12.0, "rolling": 5.0, "families": [["Rain", 12.0]]}]})
        text, page, brief = "\n".join(nx.text(n7)), nx.html(n7), nx.html(n7, brief=True)
        text.encode("ascii")
        for body in (text, page, brief):
            for words in ("$1,150 at risk on 6 markets that settle by Sun 1/3, of $1,153 they are worth now.",
                          "Every program on Kalshi's list ends by Thu 12/31; none is listed past it (9 markets, list of "
                          "12/28 07:00 ET).", "the last program of 3 markets that earned a modelled $12 on Sun 12/27 "
                          "(Rain $12)", "$5 of that was on rolling programs", "Test ends: The longshot trial (ls)",
                          "... (R-1)"):
                self.assertIn(words, body.replace("&#x27;", "'"))
            self.assertNotIn("Out of the window", body)
        self.assertIn("G0: Top <event> +1 more event", text)
        self.assertIn("G0: Top &lt;event&gt; +1 more event</td>", page)
        self.assertIn("mostly G0: Top &lt;event&gt; +1 more event", brief)
        self.assertNotIn("G1", brief)

    def test_a_list_that_runs_past_the_window_a_missing_part_and_no_dates(self):
        n7 = self.n7(programs={"at": NOW, "on": "2026-12-27", "listed": 9, "last_end": "2027-01-09", "days": [
            {"day": "2027-01-09", "markets": 3, "usd": 12.0, "rolling": 0.0, "families": []}]})
        text = "\n".join(nx.text(n7))
        self.assertIn("Kalshi's list runs to Sat 1/9 (9 markets, list of 12/28 07:00 ET).", text)
        self.assertNotIn("the last program of", text)
        self.assertIn("none dated in these days", text)
        for n7, words in ((self.n7(settle={"error": "e1"}, programs={"error": "e2"}, dates_error="e3"),
                           ("Settlements not read: e1", "Program ends not read: e2", "ot read: e3")),
                          (self.n7(programs={"listed": 0, "at": NOW}), ("has no program running or ahead",))):
            for body in ("\n".join(nx.text(n7)), nx.html(n7)):
                for w in words:
                    self.assertIn(w, body)

    def test_many_dates_are_counted_not_dropped(self):
        n7 = self.n7(dates=[{"day": "2026-12-30", "kind": "recheck", "id": f"R-{i:02d}", "what": "w"} for i in range(15)])
        for body in ("\n".join(nx.text(n7)), nx.html(n7)):
            self.assertIn("R-11", body)
            self.assertNotIn("R-12", body)
            self.assertIn("+3 more", body)

    def test_names(self):
        self.assertEqual(nx.plain("OpenAI’s share – Flávio"), "OpenAI's share - Flavio")
        self.assertEqual(nx.group_name(("Rain", "KXRAINNYCM")), "Rain")
        self.assertEqual(nx.group_name(("Weather", "Rain spans")), "Rain spans")
        self.assertEqual(nx.row_name({"group": "Rain", "events": 1, "top": "Rain"}), "Rain")


if __name__ == "__main__":
    unittest.main()
