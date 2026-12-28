#!/usr/bin/env python3
"""Unit tests for the INFO-RISK GATE (P1 of the hand-intervention study, Jack
2026-12-03: "Build P1 and P3"): imm_info_risk.py's classifier, its sweep, its
two files and the Monday list; and the bot's side -- incentive_mm's
load_info_risk / info_risk_held / info_risk_hand_listed, the gate in _allowed
and the scan tier, admission_paths, reload_hot_files -- and hold_reason, the
bot's own words for its deliberate holds (P3).

Run: python -m unittest test_imm_info_risk
"""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import json                                                          # noqa: E402
import os                                                            # noqa: E402
import shutil                                                        # noqa: E402
import tempfile                                                      # noqa: E402
import unittest                                                      # noqa: E402
from datetime import datetime, timezone                              # noqa: E402
from unittest import mock                                            # noqa: E402

import incentive_mm as imm                                           # noqa: E402
imm_test_sandbox.install(imm)
import imm_info_risk as ir                                           # noqa: E402


def mk(title, rules="", sub="", strike="binary", custom=None, early=""):
    """A Kalshi market object, the fields the classifier reads."""
    return {"title": title, "rules_primary": rules, "yes_sub_title": sub, "strike_type": strike,
            "custom_strike": custom or {}, "early_close_condition": early}


# a run, with its window in the rules (where Kalshi puts it)
RUN = mk("Will X run for Senate?", "If X announces a run for Senate before Jan 1, 2028, the "
         "market resolves to Yes.")


def verdict(cat, series_title, markets, events=(), ticker="KXTEST"):
    v = ir.classify({"title": series_title, "category": cat}, list(markets), list(events), ticker)
    return v["verdict"], v["kind"]


class TestClassify(unittest.TestCase):
    """Each class is one Jack decided; every OPEN case is his too (a bill, a
    vote, a number, a broadcast)."""

    def test_one_person_runs_or_quits_is_held(self):
        # ONE PERSON DECIDES (Jack 2026-12-02, KXRINERDROPOUT)
        self.assertEqual(verdict("Elections", "Will Riner drop out?",
                                 [mk("Will Riner drop out of the race before Jan 1, 2027?",
                                     "If Riner drops out of the race before Jan 1, 2027, then the "
                                     "market resolves to Yes.")], ticker="KXRINERDROPOUT"),
                         ("hold", "runs or quits"))

    def test_a_hold_word_with_nothing_saying_it_lands_any_day_stays_open(self):
        # no window, no early close, no "who" strike: decided at a known time
        self.assertEqual(verdict("Politics", "Will X resign?", [mk("Will X resign?")]),
                         ("open", "scheduled"))

    def test_a_bill_is_open_even_with_a_hold_word_in_its_rules(self):
        # KXLOCALLAW: the rules name the "Home Run for Anaheim Act"; the question
        # names a law, a public process (Jack's 11/06 rule, 11/30 keeps)
        self.assertEqual(verdict("Politics", "Will the Anaheim stadium law pass?",
                                 [mk("Will the local law pass before 2027?",
                                     "If the Home Run for Anaheim Act is enacted before Jan 1, "
                                     "2027, the market resolves to Yes.")]),
                         ("open", "legislature"))

    def test_an_elections_question_with_a_vote_word_is_a_vote(self):
        # KXSTATELEG, "State legislature winners": seats won at an election
        self.assertEqual(verdict("Elections", "State legislature winners",
                                 [mk("Which party will win the Iowa Legislature?",
                                     "If the Democratic Party wins control of the Iowa "
                                     "Legislature, the market resolves to Yes.",
                                     custom={"Party": "Democratic"})]),
                         ("open", "vote"))
        # ...while a Politics question about a bill is the legislature's process
        self.assertEqual(verdict("Politics", "Will the House vote to pass the bill?",
                                 [mk("Will the House pass the bill before 2027?")]),
                         ("open", "legislature"))

    def test_a_ballot_measures_name_is_a_name_not_a_veto(self):
        # "Prohibit Partial Veto ... Amendment" is the measure's label (study 2026-12-03)
        self.assertEqual(verdict("Elections", "Which state ballot measures will pass?",
                                 [mk("Will the measure pass?",
                                     "If the Prohibit Partial Veto Amendment is approved by "
                                     "voters, the market resolves to Yes.",
                                     sub="Prohibit Partial Veto Amendment")]),
                         ("open", "vote"))

    def test_a_committee_assignment_is_a_pick_for_a_post(self):
        # the Politics rule's picks (2026-11-06); KXTALARICOCOMMITTEE (study 2026-12-03)
        self.assertEqual(verdict("Politics", "Committee assignments",
                                 [mk("Will Talarico be assigned to the Senate Judiciary "
                                     "Committee?", "If Talarico is assigned to the Senate "
                                     "Judiciary Committee before Mar 1, 2027, the market "
                                     "resolves to Yes.")],
                                 ticker="KXTALARICOCOMMITTEE"),
                         ("hold", "a pick for a post"))

    def test_a_count_of_executive_acts_is_held_though_it_is_a_number(self):
        # KXEOWEEK (9/07): one office decides the count
        self.assertEqual(verdict("Politics", "Executive orders this week",
                                 [mk("Will Trump sign more than 5 executive orders this week?",
                                     strike="greater")]),
                         ("hold", "an executive act"))
        self.assertEqual(verdict("Politics", "Presidential actions",
                                 [mk("How many presidential actions will Trump take this week?",
                                     strike="greater")]),
                         ("hold", "an executive act"))

    def test_a_number_someone_publishes_is_open(self):
        self.assertEqual(verdict("Economics", "CPI", [mk("Will CPI rise more than 0.3%?",
                                                          strike="greater")]),
                         ("open", "measure"))

    def test_mentions_at_a_broadcast_are_open_a_window_is_held(self):
        # Jack 2026-10-13: no KXTRUMPSAY-style week or month with no broadcast to stop before
        self.assertEqual(verdict("Mentions", "What will Trump say this week?",
                                 [mk("Will Trump say 'tariff' this week?")], ticker="KXTRUMPSAY"),
                         ("hold", "mention window"))
        self.assertEqual(verdict("Mentions", "What will Powell say at his press conference?",
                                 [mk("Will Powell say 'inflation' during the press conference?")],
                                 ticker="KXPOWELLMENTION"),
                         ("open", "mention"))

    def test_say_in_the_ticker_needs_say_in_the_question(self):
        # KXTRUMPELSAYEDMEET is a meeting with Abdul El-Sayed, not words said
        self.assertEqual(verdict("Politics", "Will Trump meet with Abdul El-Sayed?",
                                 [mk("Will Trump meet with Abdul El-Sayed?",
                                     "If Trump meets with Abdul El-Sayed before Jan 1, 2027, "
                                     "the market resolves to Yes.")],
                                 ticker="KXTRUMPELSAYEDMEET"),
                         ("hold", "an appearance or meeting"))

    def test_a_who_strike_is_a_pick_in_politics_but_not_in_elections(self):
        # the Politics rule's "who" strikes (11/06); an Elections "who" is a
        # candidate's count (KXUNDERHARRIS, study 2026-12-03)
        ms = [mk("Who will be in Harris's top three?",
                 "If Pete Buttigieg is named in Harris's top three before Jan 1, 2028, the "
                 "market resolves to Yes.", custom={"Person": "Pete Buttigieg"})]
        self.assertEqual(verdict("Politics", "Harris's top three", ms), ("hold", "a pick"))
        self.assertEqual(verdict("Elections", "Harris's top three", ms), ("open", "event"))

    def test_the_four_quote_calls_p2_names_are_held(self):
        # P2's proposal, "Why P1 first" (12/03): each was a QUOTE or QUOTE WITH
        # CARE call P1 let through. Kalshi's own words (read 12/03).
        traded = mk("Will Kirk Cousins be traded before Dec 1, 2026?",
                    "If Kirk Cousins is traded before Dec 1, 2026, then the market resolves to Yes.",
                    sub="Kirk Cousins", strike="custom", custom={"Person": "Kirk Cousins"},
                    early="This market will close and expire early if the event occurs or after "
                          "the official trade deadline has passed.")
        self.assertEqual(verdict("Sports", "Pro Football Players Traded", [traded],
                                 [{"title": "NFL Players Traded", "sub_title": "Before Dec 1, 2026"}],
                                 ticker="KXNFLTRADE"), ("hold", "a pick for a post"))
        cba = mk("Will the MLBPA and MLB agree to a new CBA (Collective Bargaining Agreement) "
                 "before Oct 1, 2027?",
                 "If the MLBPA and MLB agree to any new CBA (Collective Bargaining Agreement) after "
                 "Dec 1, 2026 and before Oct 1, 2027, then the market resolves to Yes.",
                 sub="Before Oct 1, 2027", strike="custom", custom={"Date": "Oct 1, 2027"},
                 early="This market will close and expire early if its qualifying agreement "
                       "condition is met.")
        self.assertEqual(verdict("Sports", "CBA", [cba], ticker="KXMLBCBA"),
                         ("hold", "a deal or an act of state"))
        agent = mk("Will an OpenAI product have a general-purpose personal AI agent that remembers "
                   "the user and starts multi-step tasks across third-party apps on its own before "
                   "May 1, 2027?",
                   "If an OpenAI product has implemented a general-purpose personal AI agent ... "
                   "before May 1, 2027, then the market resolves to Yes.",
                   sub="Before May 1, 2027", strike="custom",
                   early="This market will close and expire early if the function is implemented.")
        self.assertEqual(verdict("Science and Technology", "OpenAI personal AI agent", [agent],
                                 [{"title": "When will OpenAI release a personal AI agent?",
                                   "sub_title": "Product feature rollout"}],
                                 ticker="KXOAIPERSONALAGENT"),
                         ("hold", "a company's or an artist's call"))
        ceo = mk("Will TIME name Sundar Pichai CEO of the Year for 2026?",
                 "If Sundar Pichai is officially declared a recipient of TIME's CEO of the Year "
                 "for 2026, the market resolves to Yes.", sub="Sundar Pichai", strike="custom",
                 custom={"Entity": "Sundar Pichai"},
                 early="The market may close and expire early following an outcome described in "
                       "the PERSONAWARD payout criterion.")
        self.assertEqual(verdict("Financials", "TIME's CEO of the Year", [ceo],
                                 ticker="KXTIMECEO"), ("hold", "a pick for a post"))

    def test_the_trial_dry_runs_insider_kinds_are_held(self):
        # the QUOTE trials' dry run (12/04) would have trialled each of these:
        # Kalshi's own words, read 12/04
        perform = mk("Will John Legend perform at the 2027 Pro Football Championship Halftime "
                     "Show scheduled for Sunday, February 14, 2027?",
                     "If John Legend performs at (or it is announced that they will perform at) "
                     "the 2027 Pro Football Championship Halftime Show scheduled for Sunday, "
                     "February 14, 2027 during the official event timeframe, then the market "
                     "resolves to Yes.", sub="John Legend")
        self.assertEqual(verdict("Entertainment", "Who will headline the Super Bowl halftime show?",
                                 [perform], [{"title": "Pro Football Championship Halftime Show: "
                                              "Performers", "sub_title": "In 2027"}],
                                 ticker="KXPERFORMSUPERBOWL"),
                         ("hold", "an appearance or meeting"))
        club = mk("Where will Alessandro Bastoni go next?",
                  "If Alessandro Bastoni's next club is Real Madrid before Sep 3, 2027, then the "
                  "market resolves to Yes.", sub="Real Madrid", strike="structured")
        self.assertEqual(verdict("Sports", "Soccer Join Club", [club],
                                 [{"title": "Richarlison: Next Club", "sub_title": "Richarlison"}],
                                 ticker="KXJOINCLUB"), ("hold", "a pick for a post"))
        sale = mk("Will the Los Angeles D Pro Baseball team be sold after Issuance and before "
                  "Jan 1, 2027?", "If the Los Angeles D Pro Baseball team  is sold before Jan 1, "
                  "2027, then the market resolves to Yes.", sub="Before Jan 1, 2027",
                  strike="structured")
        self.assertEqual(verdict("Sports", "Pro Baseball Team Sale", [sale], ticker="KXMLBTEAMSALE"),
                         ("hold", "a deal or an act of state"))
        terms = mk("Will the new CBA include a requirement to hold an international amateur draft "
                   "during the term of the agreement?",
                   "If MLBPA and MLB reach a new CBA that includes a requirement to hold an "
                   "international amateur draft during the term of the agreement before Dec 1, "
                   "2027, the market resolves to Yes.",
                   sub="New CBA includes a requirement to hold an international amateur draft")
        self.assertEqual(verdict("Sports", "MLB CBA Terms", [terms],
                                 [{"title": "Will the new Pro Baseball CBA include an international "
                                            "amateur draft?",
                                   "sub_title": "International amateur draft"}],
                                 ticker="KXMLBCBATERMS"), ("hold", "a deal or an act of state"))
        cost = mk("Will OpenAI increase the cost of ChatGPT?",
                  "If either ChatGPT Pro or Plus have a price increase after November 30, 2026 at "
                  "2:00pm ET and before Jan 1, 2028, then the market resolves to Yes.",
                  sub="Before 2028")
        self.assertEqual(verdict("Science and Technology", "GPT cost", [cost],
                                 [{"title": "Will OpenAI increase the cost of ChatGPT before 2028?",
                                   "sub_title": "Before 2028"}], ticker="KXGPTCOST"),
                         ("hold", "a company's or an artist's call"))
        city = mk("Will Waymo operate ride-hailing in Toronto, Canada before Jan 1, 2028?",
                  "If Waymo is operating commercial autonomous vehicle ride-hailing services "
                  "available to the general public within Toronto, Canada before Jan 1, 2028, "
                  "then the market resolves to Yes.", sub="Toronto, Canada", strike="custom",
                  custom={"City": "Toronto, Canada"})
        self.assertEqual(verdict("Science and Technology", "Waymo new city", [city],
                                 [{"title": "Where will Waymo operate before 2028?",
                                   "sub_title": "Before Jan 1, 2028"}], ticker="KXWAYMOCITY"),
                         ("hold", "a company's or an artist's call"))

    def test_what_the_trial_dry_runs_phrases_leave_open(self):
        rx = {label: r for label, r, _ in ir.HOLD_CLASSES}
        for label, text in (
                ("a deal or an act of state", "How many cars will be sold in November?"),
                ("a deal or an act of state", "Will 5 million homes be sold this year?"),
                ("a company's or an artist's call", "Will the cost of living rise?"),
                ("a company's or an artist's call", "Will gas prices increase?"),
                ("a company's or an artist's call", "Will CPI increase the most since 2022?"),
                ("an appearance or meeting", "Will the S&P 500 perform better than the Nasdaq?"),
                ("an appearance or meeting", "Who will win the halftime show's MVP?"),
                ("a pick for a post", "Which club wins the league?")):
            self.assertIsNone(rx[label].search(text), (label, text))
        # a market a statistic settles stays open whatever its strike's name
        self.assertEqual(verdict("Science and Technology", "AI capability spike",
                                 [mk("Will any AI model have a score of at least 1750 before Jan 1, "
                                     "2027", "If an AI model has a score of at least 1750 before "
                                     "Jan 1, 2027 on the LMSYS leaderboard, then the market "
                                     "resolves to Yes.", strike="greater_or_equal")]),
                         ("open", "measure"))

    def test_what_the_four_new_phrases_leave_open(self):
        # the words alone are no decision: shares traded, a statistics office's
        # scheduled release, an award named at its ceremony, a sports award
        rx = {label: r for label, r, _ in ir.HOLD_CLASSES}
        for label, text in (("a pick for a post", "How many shares traded on the NYSE?"),
                            ("a pick for a post", "Grammy for Album of the Year"),
                            ("a pick for a post", "AP Athlete of the Year"),
                            ("a pick for a post", "NFL Rookie of the Year"),
                            ("a company's or an artist's call",
                             "Will BLS release the monthly jobs report on time?"),
                            ("a company's or an artist's call", "Fed releases its statement"),
                            ("a deal or an act of state", "Will Congress agree to a budget deal?")):
            self.assertIsNone(rx[label].search(text), (label, text))
        self.assertEqual(verdict("Economics", "Shares traded",
                                 [mk("Shares traded above 5 billion?", strike="greater")]),
                         ("open", "measure"))

    def test_one_members_vote_is_held(self):
        # Jack 2026-12-11: "why is 'who will vote for the farm bill' quoting? that
        # is determined by 1 person so should be off" -- Kalshi's own terms
        def farm(name):
            return mk(f"Will {name} vote for the farm bill?",
                      f"If {name} votes for the farm bill in the Senate after Issuance and "
                      f"before Jan 3, 2027 (ET), then the market resolves to Yes.",
                      sub=name, strike="custom", custom={"Member": name})
        self.assertEqual(verdict("Politics", "Farm bill vote Senate",
                                 [farm("John Boozman"), farm("John Thune")],
                                 ticker="KXVOTEFARMBILLS"),
                         ("hold", "one member's vote"))
        v = ir.classify({"title": "Farm bill vote Senate", "category": "Politics"},
                        [farm("Mike Lee")], [], "KXVOTEFARMBILLS")
        self.assertEqual((v["word"], v["source"]),
                         ("Will X vote", "2026-12-11 one member's vote (KXVOTEFARMBILLS)"))
        # a member on the Speaker ballot, though Kalshi files the strike as a number
        self.assertEqual(verdict("Elections", "Democrats voting for Jeffries on the first floor ballot",
                                 [mk("Will Chris Rabb vote for Jeffries on the first Speaker ballot?",
                                     "If Chris Rabb votes for Hakeem Jeffries on the first roll "
                                     "call for Speaker of the House at the opening of the 120th "
                                     "Congress after Issuance and before Feb 1, 2027 (ET), then "
                                     "the market resolves to Yes.", sub="Chris Rabb",
                                     strike="greater_or_equal", custom={"Strike": "Chris Rabb"})],
                                 ticker="KXVOTEJEFFRIES"),
                         ("hold", "one member's vote"))
        # an FOMC member's dissent, though the meeting is a set time
        self.assertEqual(verdict("Economics", "Fed Dissent",
                                 [mk("Who will dissent at the January 2027 FOMC meeting?",
                                     "If Tom Barkin formally dissented at the January 2027 FOMC "
                                     "meeting, then the market resolves to Yes.", sub="Tom Barkin")],
                                 ticker="KXFEDDISSENT"),
                         ("hold", "one member's vote"))

    def test_a_roll_call_count_is_held(self):
        # Jack 2026-12-15: "going forward, dont quote markets with this shape
        # KXJEFFRIESDEFECT, KXJEFFRIESVOTES as too much insider information" --
        # Kalshi's own terms, labels and all
        def ladder(title, rules, n, strike="greater_or_equal"):
            return mk(title.format(n=n), rules.format(n=n), sub=f"At least {n}", strike=strike)
        defect = ("Will at least {n} Democrats vote against Jeffries on the first Speaker ballot?",
                  "If the number of Democratic Representatives who vote for a candidate other "
                  "than Hakeem Jeffries, or vote Present, on the first roll call for Speaker of "
                  "the House at the opening of the 120th Congress is at least {n} after Issuance "
                  "and before Feb 1, 2027 (ET), then the market resolves to Yes.")
        self.assertEqual(verdict("Elections", "Democrats not voting for Jeffries on the first "
                                 "Speaker ballot", [ladder(*defect, n) for n in (2, 4, 10)],
                                 ticker="KXJEFFRIESDEFECT"),
                         ("hold", "a roll-call count"))
        v = ir.classify({"title": "Democrats not voting for Jeffries", "category": "Elections"},
                        [ladder(*defect, 4)], [], "KXJEFFRIESDEFECT")
        self.assertEqual((v["word"], v["source"]),
                         ("number of Democratic Representatives who vote",
                          "2026-12-15 roll-call count (KXJEFFRIESDEFECT, KXJEFFRIESVOTES)"))
        votes = ("Will Jeffries get at least {n} votes on the first Speaker ballot?",
                 "If the number of votes cast for Hakeem Jeffries on the first roll call for "
                 "Speaker of the House at the opening of the 120th Congress is at least {n} after "
                 "Issuance and before Feb 1, 2027 (ET), then the market resolves to Yes.")
        self.assertEqual(verdict("Elections", "Jeffries first-ballot votes for Speaker",
                                 [ladder(*votes, n) for n in (249, 257, 260)],
                                 ticker="KXJEFFRIESVOTES"),
                         ("hold", "a roll-call count"))
        # the same shape on a caucus ballot, an investiture, a confidence vote,
        # a bill's Yea count and a party's impeachment votes
        same = (
            ("Elections", "If the number of ballots not cast for Hakeem Jeffries, including blank "
             "ballots, in the House Democratic Caucus vote on its nominee for Speaker for the "
             "120th Congress is at least {n} before Dec 1, 2026, then the market resolves to Yes."),
            ("Elections", "If the number of votes cast for Chuck Schumer on the first ballot in "
             "the Senate Democratic caucus election for its leader for the 120th Congress is at "
             "least {n} after Issuance and before Jan 3, 2027 (ET), then the market resolves to Yes."),
            ("Elections", "If the number of votes in favor of Alberto Nunez Feijoo on the first "
             "investiture vote on his candidacy for Prime Minister of Spain in the Congress of "
             "Deputies following the Nov 29, 2026 election is at least {n} after Issuance and "
             "before Apr 1, 2027 (ET), then the market resolves to Yes."),
            ("Politics", "If the number of Knesset members voting in favor of the government "
             "proposed by Gadi Eisenkot is at least {n} in its first confidence vote after "
             "Issuance and before Dec 15, 2026 (ET), then the market resolves to Yes."),
            ("Politics", "If the number of Senators voting Yea on the farm bill after Issuance "
             "and before Jan 3, 2027 (ET) is above {n}, then the market resolves to Yes."),
            ("Politics", "If the number of Republican Representatives voting Yea on the first "
             "House vote to impeach Donald Trump is at least {n} during his second term as "
             "President, then the market resolves to Yes."),
            # the count as the strike itself (KXSENATETARIFFCOUNT)
            ("Politics", "If {n} to 100 members of the Senate vote Yea in favor of S.J.Res.49 - "
             "A joint resolution terminating the national emergency declared to impose global "
             "tariffs before May 9, 2025, then the market resolves to Yes."),
        )
        for cat, rules in same:
            with self.subTest(rules=rules[:60]):
                self.assertEqual(verdict(cat, "A vote count", [ladder("Will it be {n}?", rules, n)
                                                               for n in (3, 60)]),
                                 ("hold", "a roll-call count"))
        # a member's own vote keeps its own class
        self.assertEqual(verdict("Elections", "Democrats voting for Jeffries on the first floor ballot",
                                 [mk("Will Chris Rabb vote for Jeffries on the first Speaker ballot?",
                                     "If Chris Rabb votes for Hakeem Jeffries on the first roll "
                                     "call for Speaker of the House at the opening of the 120th "
                                     "Congress after Issuance and before Feb 1, 2027 (ET), then "
                                     "the market resolves to Yes.", sub="Chris Rabb",
                                     strike="greater_or_equal", custom={"Strike": "Chris Rabb"})],
                                 ticker="KXVOTEJEFFRIES"),
                         ("hold", "one member's vote"))

    def test_counts_no_members_roll_call_decides_stay_open(self):
        # the pass or fail of the same ballot is not a count (KXJEFFRIESFIRST)
        self.assertEqual(verdict("Elections", "Will Hakeem Jeffries be elected Speaker on the "
                                 "first ballot?",
                                 [mk("Will Hakeem Jeffries be elected Speaker on the first ballot "
                                     "at the opening of the 120th Congress?",
                                     "If Hakeem Jeffries is elected Speaker of the U.S. House of "
                                     "Representatives on the first ballot of the Speaker election "
                                     "at the opening of the 120th Congress after Issuance and "
                                     "before Feb 1, 2027 (ET), then the market resolves to Yes.",
                                     sub="Yes", strike="greater_or_equal")],
                                 ticker="KXJEFFRIESFIRST"),
                         ("open", "measure"))
        # a bill's count phrased as the chamber's total, not its members' votes
        self.assertEqual(verdict("Politics", "Farm bill Senate votes",
                                 [mk("Will the farm bill get above 60 Senate votes?",
                                     "If the farm bill receives above 60 votes in the Senate "
                                     "after Issuance and before Dec 10, 2026, then the market "
                                     "resolves to Yes.", sub="Above 60", strike="greater")]),
                         ("open", "measure"))
        # the public's votes, the ballots cast, a count of confirmations
        for cat, rules in (
                ("Elections", "If the number of votes cast for Democratic candidates for the U.S. "
                 "House of Representatives in the 2026 general election is above {n} million, "
                 "then the market resolves to Yes."),
                ("Elections", "If the number of ballots cast in the Iowa Democratic caucuses is "
                 "above {n} thousand, then the market resolves to Yes."),
                ("Politics", "If the number of civilian nominees confirmed by the Senate is at "
                 "least {n} after Issuance and before the 119th Congress ends on Jan 3, 2027, "
                 "then the market resolves to Yes.")):
            with self.subTest(rules=rules[:60]):
                self.assertEqual(verdict(cat, "A count", [mk(f"Above {n}?", rules.format(n=n),
                                                             sub=f"Above {n}", strike="greater")
                                                          for n in (40, 80)]),
                                 ("open", "measure"))
        # a committee's count outside a political category is not this class
        # (KXFOMCDISSENTCOUNT: the FOMC meets at a set time)
        self.assertNotEqual(verdict("Economics", "FOMC dissent count",
                                    [mk("Will at least 2 members dissent?",
                                        "If the number of FOMC members who vote against the "
                                        "policy action at the January 2027 meeting is at least 2, "
                                        "then the market resolves to Yes.", sub="At least 2",
                                        strike="greater_or_equal")])[1],
                            "a roll-call count")

    def test_many_peoples_votes_stay_open(self):
        # a country's or a party's members' vote: the label is not the voter
        self.assertEqual(verdict("Elections", "Will Switzerland vote to lift its ban on new nuclear plants?",
                                 [mk("Will Switzerland vote to lift its ban on new nuclear plants?",
                                     "If Swiss voters approve lifting the ban, then the market "
                                     "resolves to Yes.", sub="Yes")]),
                         ("open", "vote"))
        self.assertEqual(verdict("Elections", "Likud chair vote",
                                 [mk("Will Likud members vote in a ballot for Likud party chair "
                                     "before Jan 1, 2028?",
                                     "If Likud members vote in a ballot for chair of the Likud "
                                     "party after Issuance and before Jan 1, 2028 (ET), then the "
                                     "market resolves to Yes.", sub="Yes")]),
                         ("open", "vote"))
        # a bill through the chamber stays the legislature's process
        self.assertEqual(verdict("Politics", "Will the House vote to pass the bill?",
                                 [mk("Will the House pass the bill before 2027?")]),
                         ("open", "legislature"))

    def test_a_player_plays_or_sits_is_held(self):
        # Jack 2026-12-16 on KXNCAAFCOMPETE, auto-enrolled that day: "dont quote.
        # 1 person decides this, adverse selection" -- Kalshi's own terms
        compete = mk("Thomas Castellanos to compete in the Texas Tech vs Miami (FL) college "
                     "football game before December 22, 2026?",
                     "If Thomas Castellanos competes in the Texas Tech vs Miami (FL) college "
                     "football game originally scheduled for Dec 19, 2026 after issuance and "
                     "before December 22, 2026, then the market resolves to Yes.",
                     sub="Thomas Castellanos to play in game", strike="custom",
                     custom={"Athlete": "Thomas Castellanos"},
                     early="This market will close and expire after the event occurs.")
        game = {"title": "Will Thomas Castellanos play in the Texas Tech vs Miami (FL) game?",
                "sub_title": "Thomas Castellanos"}
        self.assertEqual(verdict("Sports", "College Football Player to Compete", [compete],
                                 [game], ticker="KXNCAAFCOMPETE"),
                         ("hold", "a player plays or sits"))
        v = ir.classify({"title": "College Football Player to Compete", "category": "Sports"},
                        [compete], [game], "KXNCAAFCOMPETE")
        self.assertEqual((v["word"], v["source"]),
                         ("compete in", "2026-12-16 a player plays or sits (KXNCAAFCOMPETE)"))
        # the same shape across the sports: a coach's depth chart, a lineup, a
        # debut, a golfer's entry (an id for a strike: the name stays in the
        # text), a fighter's next fight, a tour rejoined
        same = (
            ("NFL Week QB Starter", mk(
                "New York G starting QB in Week 7: Jameis Winston",
                "If Jameis Winston is listed as the starting quarterback for New York G in Week 7 "
                "either according to the official depth chart published by the team or according "
                "to official team communications in the 2026-27 Pro Football regular season, then "
                "the market resolves to Yes.", sub="Jameis Winston", strike="custom",
                custom={"Week": "Week 7", "football_player": "afa2ffda",
                        "football_team": "4fa3f3ec"})),
            ("Pro Basketball Starting Lineup", mk(
                "Will Terrence Shannon Jr. start the game for the Minnesota Pro Basketball team "
                "in their first game of the 2026-27 regular season?",
                "If Terrence Shannon Jr. starts the game for the Minnesota Pro Basketball team in "
                "their first game of the 2026-27 Pro Basketball regular season, then the market "
                "resolves to Yes.", strike="custom", custom={"basketball_player": "ddef089e"})),
            ("Pro Baseball Debut", mk(
                "Will Leo De Vries play in a game for any team in the MLB before Nov 1, 2028?",
                "If Leo De Vries plays for any MLB team in a regular season or playoff game "
                "before Nov 1, 2028, then the market resolves to Yes.", strike="custom",
                custom={"Date": "Nov 1, 2028", "Player": "Leo De Vries"})),
            ("Golfers to Participate in the Golf Tournament", mk(
                "Victor Perez to compete in the Ryder Cup in 2027?",
                "If Victor Perez competes in the Ryder Cup in 2027, then the market resolves to "
                "Yes.", strike="custom", custom={"golf_competitor": "6ecd3db0"})),
            ("Pro Football First Start", mk(
                "Shedeur Sanders first start: Week 7 to Week 10",
                "If Shedeur Sanders is listed as the starting quarterback for the first time this "
                "season according to the official depth chart published by his current team "
                "between Week 7 and Week 10 in the 2026-27 Pro Football regular season, then the "
                "market resolves to Yes.", sub="Week 7 to Week 10", strike="custom",
                custom={"Player": "Shedeur Sanders", "Week": "Week 7 to Week 10"})),
            ("PGA Returning Players", mk(
                "Will Tyrrell Hatton rejoin, apply to rejoin, or announce that he will rejoin the "
                "PGA Tour before Jan 21, 2027?",
                "If Tyrrell Hatton rejoins, applies to rejoin, or announces that he will rejoin "
                "the PGA Tour before Jan 21, 2027, then the market resolves to Yes.",
                strike="custom", custom={"golf_competitor": "ce5a1cd5"})),
            # no strike key at all: one market, the person in the question
            ("Tiger Woods PGA", mk("Will Tiger Woods compete in any PGA event in 2026?",
                                   "If Tiger Woods competes in the any official PGA Tour event in "
                                   "2026, then the market resolves to Yes.")),
        )
        for title, m in same:
            with self.subTest(series=title):
                self.assertEqual(verdict("Sports", title, [m]), ("hold", "a player plays or sits"))

    def test_what_a_player_does_in_a_game_and_a_teams_play_stay_open(self):
        # what a player does once in the game: the field decides it
        self.assertEqual(verdict("Sports", "Pro Basketball Points",
                                 [mk("Will LeBron James score 25+ points?",
                                     "If LeBron James records 25+ points in the Los Angeles L vs "
                                     "Golden State Pro Basketball game originally scheduled for "
                                     "Dec 17, 2026, then the market resolves to Yes.",
                                     sub="LeBron James: 25+", strike="custom",
                                     custom={"basketball_player": "abc"})]),
                         ("open", "competition"))
        # a team plays, or a game runs long: no person's choice ("play in" and
        # "played in" need a person's strike)
        for title, m in (
                ("Bowl games", mk("West Virginia selected to play in a bowl game or the College "
                                  "Football Playoff",
                                  "If West Virginia is selected to play in a bowl game or the "
                                  "College Football Playoff (CFP) in the 2026-27 college football "
                                  "season, then the market resolves to Yes.")),
                ("Game goes to overtime", mk("Game goes to overtime",
                                             "If at least 1 overtime period is played in the "
                                             "Carolina vs Utah NHL game originally scheduled for "
                                             "Dec 17, 2026, then the market resolves to Yes.")),
                ("Will over 2.5 maps be played?", mk(
                    "Will over 2.5 maps be played?",
                    "If over 2.5 maps are played in the DraculaN 2026: WBT Academy vs. HOTU CS2 "
                    "match originally scheduled for Dec 16, 2026 at 2:00 PM EST, then the market "
                    "resolves to Yes.")),
                ("Play-In qualifiers", mk("Will Utah qualify for the Pro Basketball Western "
                                          "Conference Play-In Tournament?",
                                          "If Utah qualifies for the Pro Basketball Western "
                                          "Conference Play-In Tournament in the 2026-27 season, "
                                          "then the market resolves to Yes.", strike="custom",
                                          custom={"basketball_team": "6f60dfb1"})),
                # a team's strike: "compete in" is the team's own season
                ("Teams in the Club World Cup", mk("Will Inter Miami compete in the Club World "
                                                   "Cup?", "If Inter Miami competes in the Club "
                                                   "World Cup, then the market resolves to Yes.",
                                                   strike="custom",
                                                   custom={"soccer_team": "1d2e"}))):
            with self.subTest(series=title):
                self.assertNotEqual(verdict("Sports", title, [m])[1], "a player plays or sits")
        # the class is the sports': a politician competing in a primary is the
        # runs-or-quits class's, never this one's
        self.assertNotEqual(verdict("Elections", "Will X compete in the primary?",
                                    [mk("Will Jane Doe compete in the 2028 primary?",
                                        "If Jane Doe competes in the 2028 Democratic primary, then "
                                        "the market resolves to Yes.", strike="custom",
                                        custom={"Player": "Jane Doe"})])[1],
                            "a player plays or sits")

    def test_a_companys_earnings_date_is_held(self):
        # Jack 2026-12-26 on KXMETAEARN: "it's realtime pickoff adverse selection",
        # "don't quote this shape again" -- Kalshi's own terms; it read "open: no
        # one person or office decides it" before the class
        for ticker, cat, title, m in (
                ("KXMETAEARN", "Companies", "Meta Platforms earnings release date",
                 mk("Will Meta Platforms release Q4 FY2026 earnings the week ending Jan 29, 2027?",
                    "If Meta Platforms\u2019 earnings release for Q4 FY2026 is first made public "
                    "between January 23, 2027 and January 29, 2027, the market resolves to Yes.",
                    strike="custom", custom={"Week start": "2027-01-23", "Week end": "2027-01-29"},
                    early="This market will close and expire early if Meta Platforms\u2019 "
                          "qualifying earnings release is first made public within the specified "
                          "period.")),
                ("KXNVDA10Q", "Financials", "NVIDIA 10-Q filing date",
                 mk("Will NVIDIA file its Q3 FY2027 10-Q before Dec 31, 2026?",
                    "If NVIDIA files its Form 10-Q for Q3 2027 with the SEC before Dec 31, 2026, "
                    "the market resolves to Yes.", strike="custom",
                    custom={"Deadline": "2026-12-31T00:00:00-05:00"})),
                ("KXNVDADELAY", "Financials", "Nvidia delays earnings call",
                 mk("Will NVIDIA announce Q3 FY2027 earnings call is postponed past November 17, "
                    "2026 before Nov 18, 2026?",
                    "If NVIDIA officially announces Q3 FY2027 earnings call is postponed past "
                    "November 17, 2026 before Nov 18, 2026, then the market resolves to Yes.",
                    strike="custom", custom={"date": "Nov 18, 2026"}))):
            with self.subTest(ticker=ticker):
                self.assertEqual(verdict(cat, title, [m], ticker=ticker),
                                 ("hold", ir.EARNINGS_DATE_KIND))
                # by the market's own words, whatever the series is called
                self.assertEqual(verdict(cat, "Company news", [m]), ("hold", ir.EARNINGS_DATE_KIND))

    def test_what_a_company_reports_is_not_its_date(self):
        for cat, title, m in (
                ("Financials", "Meta EPS", mk(
                    "Will Meta report EPS above $8.10 in Q4 2026?",
                    "If Meta reports diluted EPS above $8.10 for Q4 2026 in its earnings release, "
                    "then the market resolves to Yes.", strike="greater")),
                ("Companies", "Nvidia data center revenue", mk(
                    "Will Nvidia report data center revenue above $60B in Q4 FY2027?",
                    "If Nvidia's data center revenue for Q4 FY2027 is above $60 billion, as reported "
                    "in the company's quarterly results, the market resolves to Yes.",
                    strike="greater")),
                ("Mentions", "Nike Earnings Call", mk(
                    "What will Nike say during their next earnings call?",
                    "If Nike says Tariff during its next earnings call, then the market resolves "
                    "to Yes.", sub="Tariff", strike="custom", custom={"Word": "Tariff"}))):
            with self.subTest(title=title):
                self.assertNotEqual(verdict(cat, title, [m])[1], ir.EARNINGS_DATE_KIND)

    def test_a_release_of_records_is_held(self):
        # Jack 2026-12-21 on KXDOJEPSTEINLIST, auto-enrolled 12/19 and quoted
        # all day: "Should move to nights only and fix root issue" -- Kalshi's
        # own terms for the four series that read "open: no one person or
        # office decides it" before the class
        names = mk("Who will be named in new DOJ Epstein files?",
                   "If Melania Trump is named in any context in records directly regarding "
                   "Jeffrey Epstein publicly released by the U.S. Department of Justice after "
                   "Issuance and before Jul 1, 2027 (ET), then the market resolves to Yes.",
                   sub="Melania Trump", strike="custom", custom={"Subject": "Melania Trump"},
                   early="This market will close and expire early if the event occurs.")
        ev = {"title": "Who will be named in new DOJ Epstein files?",
              "sub_title": "Before Jul 1, 2027"}
        self.assertEqual(verdict("Politics", "Names in DOJ Epstein files", [names], [ev],
                                 ticker="KXDOJEPSTEINLIST"),
                         ("hold", "a release of records"))
        v = ir.classify({"title": "Names in DOJ Epstein files", "category": "Politics"},
                        [names], [ev], "KXDOJEPSTEINLIST")
        self.assertEqual((v["word"], v["source"]),
                         ("records directly regarding Jeffrey Epstein publicly released",
                          "2026-12-21 a release of records (KXDOJEPSTEINLIST)"))
        same = (
            ("KXDOJEPSTEINFILES", "Will the Justice Department release more Epstein files?", mk(
                "Will the Justice Department release more Epstein files before Oct 1, 2027?",
                "If the Department of Justice (DOJ) has released more Epstein files to the "
                "public after Issuance and before Oct 1, 2027 (ET), then the market resolves "
                "to Yes.", sub="Before Oct 1, 2027", strike="custom",
                custom={"Deadline": "2027-10-01T00:00:00-04:00"},
                early="This market will close and expire early if the document is released "
                      "to the public.")),
            ("KXEPSTEINLIST", "Epstein list", mk(
                "Who will be named in Epstein documents released in 2026?",
                "If Rupert Murdoch is named in any context in any documents held by the "
                "federal government directly regarding Jeffrey Epstein released before Jan 1, "
                "2027 (ET), then the market resolves to Yes.", sub="Rupert Murdoch",
                strike="custom", custom={"Subject": "Rupert Murdoch"},
                early="This market will close and expire early if the event occurs.")),
            ("KXUAPFILES", "UAP files", mk(
                "Will the federal government release new UFO files before Mar 1, 2027?",
                "If the federal government has released, after Issuance and before Mar 1, 2027 "
                "(ET), previously unreleased documents, audio files, or video files regarding "
                "Unidentified Aerial Phenomena, then the market resolves to Yes.",
                sub="Before Mar 1, 2027",
                early="This market will close and expire early if the event occurs.")),
            # the same act in other words: declassified, unsealed, a tape, a memo
            ("KXJFKFILES", "JFK files", mk(
                "Will the CIA declassify the remaining JFK records before 2028?",
                "If the CIA declassifies the remaining JFK records before Jan 1, 2028, then "
                "the market resolves to Yes.")),
            ("KXGRANDJURY", "Grand jury transcripts", mk(
                "Will the grand jury transcripts be unsealed before Mar 1, 2027?",
                "If the transcripts are unsealed before Mar 1, 2027, then the market resolves "
                "to Yes.")),
        )
        for ticker, title, m in same:
            with self.subTest(ticker=ticker):
                self.assertEqual(verdict("Politics", title, [m], ticker=ticker),
                                 ("hold", "a release of records"))

    def test_what_the_release_class_leaves_open(self):
        opens = (
            # a release at a set date is decided at a set time, not when the
            # office chooses
            ("Politics", "JFK files", mk(
                "Will the National Archives release the JFK files on Mar 18, 2027?",
                "If the National Archives releases the JFK files on Mar 18, 2027, then the "
                "market resolves to Yes."), "scheduled"),
            # a number in a report someone publishes is a measure, whatever the
            # rules say of the release
            ("Economics", "CPI", mk(
                "Will CPI rise more than 0.3% in January?",
                "If the CPI in the data released by the Bureau of Labor Statistics is above "
                "0.3%, then the market resolves to Yes.", strike="greater"), "measure"),
            # a report, data or minutes are not records an office holds back
            ("Economics", "Jobs report", mk(
                "Will the jobs report be released late?",
                "If the Employment Situation report is released by the Bureau of Labor "
                "Statistics after its scheduled date and before Mar 1, 2027, then the market "
                "resolves to Yes."), "event"),
            # a bill that names files, with no release in the question
            ("Politics", "Epstein Files Transparency Act", mk(
                "Will the Epstein Files Transparency Act become law before 2028?",
                "If the bill becomes law before Jan 1, 2028, then the market resolves to "
                "Yes."), "legislature"),
            # a sports record, a court filing: the nouns with no release
            ("Sports", "Home run record", mk(
                "Will the single-season home run record fall this season?",
                "If any player sets a new single-season record before Nov 1, 2027, then the "
                "market resolves to Yes."), "competition"),
        )
        for cat, title, m, kind in opens:
            with self.subTest(title=title):
                self.assertEqual(verdict(cat, title, [m]), ("open", kind))

    def test_the_release_class_changes_no_other_class(self):
        # at the end of the list (one newer class after it): a verdict another
        # class gives keeps its label
        self.assertEqual([c[0] for c in ir.HOLD_CLASSES[-2:]],
                         ["a release of records", "calling an election"])
        pardon = mk("Will Trump pardon X and release the files before 2028?",
                    "If X is pardoned before Jan 1, 2028, then the market resolves to Yes.")
        self.assertEqual(verdict("Politics", "Pardons", [pardon]), ("hold", "an executive act"))

    def test_calling_an_election_is_held(self):
        # Jack 2026-12-28: "Yes on all 3", to "Block both snap elections? ... Our
        # risk file wrongly marks them as not decided by one person" -- Kalshi's
        # own terms; before the class they read "vote" or "legislature"
        early = "This market will close and expire early if a snap election is officially announced."
        occurs = "This market will close and expire early if the event occurs."
        grc = mk("Will Greece call an early election before Mar 1, 2027?",
                 "If Greece officially announces a snap election for the Hellenic Parliament after "
                 "Issuance and before Mar 1, 2027 (ET), then the market resolves to Yes.",
                 sub="Before Mar 1, 2027", strike=None, early=early)
        v = ir.classify({"title": "Greece early election", "category": "Politics"}, [grc],
                        [{"title": "Will Greece call an early election?",
                          "sub_title": "Greece early election"}], "KXSNAPELECTIONGRC")
        self.assertEqual((v["verdict"], v["kind"], v["word"], v["source"]),
                         ("hold", "calling an election", "call an early election",
                          "2026-12-28 snap elections (KXSNAPELECTIONGRC, KXSNAPELECTIONMYS)"))
        same = (
            # "its national legislature" in the rules does not reopen it
            ("Malaysia snap election", mk(
                "Will Malaysia call a snap election before Jul 1, 2027?",
                "If Malaysia officially announces a snap election for its national legislature or "
                "head of government after Issuance and before Jul 1, 2027 (ET), then the market "
                "resolves to Yes.", sub="Before Jul 1, 2027", strike=None, early=early)),
            ("Sweden snap election", mk(
                "Will Sweden announce a snap election before Jul 1, 2028?",
                sub="Before Jul 1, 2028", strike=None, early=early)),
            ("Wales snap election", mk(
                "Will it be reported by any of the Source Agencies that an extraordinary general "
                "election to the Senedd is called before Jan 1, 2028?",
                "If an extraordinary general election to the Senedd is called after Issuance and "
                "before Jan 1, 2028 (ET), then the market resolves to Yes.",
                sub="Before Jan 1, 2028", strike="custom",
                custom={"Deadline": "2028-01-01T00:00:00-05:00"}, early=occurs)),
            ("Saskatchewan snap election", mk(
                "Will it be reported by any of the Source Agencies that the government of "
                "Saskatchewan calls a snap provincial election before Jan 1, 2028?",
                sub="Before Jan 1, 2028", strike="custom", early=occurs)),
            ("Venezuela presidential election call", mk(
                "Will Venezuela call its next presidential election before Feb 1, 2027?",
                sub="Before Feb 1, 2027", strike="custom", early=occurs)),
            ("U.K. election call", mk(
                "Will a new U.K. election be called before Jan 1, 2026?",
                "If the U.K. parliament has been dissolved a new general election has been called "
                "before Jan 1, 2026, then the market resolves to Yes.",
                sub="Before Jan 1, 2026", strike=None, early=occurs)),
            ("Bahamas snap election", mk(
                "Will there be a snap election in The Bahamas this year?",
                "If The Bahamas has a snap election before Jan 1, 2026, then the market resolves "
                "to Yes.", sub="In 2026", strike=None, early=occurs)),
        )
        for title, m in same:
            with self.subTest(title=title):
                self.assertEqual(verdict("Politics", title, [m]), ("hold", "calling an election"))

    def test_what_the_election_call_class_leaves_open(self):
        opens = (
            # a newsroom calls a race
            ("Elections", "When will AP call the Texas U.S. Senate election?", mk(
                "Will AP call the 2026 Texas U.S. Senate election before 12:00 AM ET on Nov 5, "
                "2026?", "If the Associated Press makes its first definitive call of a winner for "
                "the 2026 Texas U.S. Senate election before 12:00 AM ET on Nov 5, 2026, then the "
                "market resolves to Yes.", sub="Before Nov 5", strike="custom")),
            ("Elections", "Election called on election day", mk(
                "Will the election be called on election day?",
                "If AP, Fox News, and NBC call the election on election day, then the market "
                "resolves to Yes.", strike=None)),
            # a snap election's result
            ("Elections", "How many seats will the LDP win in the Japanese snap election?", mk(
                "Will LDP win below 240 seats in the 2026 Japanese general election?",
                "If LDP has won below 240 seats in the 2026 Japanese general election, then the "
                "market resolves to Yes.", strike="less")),
            ("Elections", "Spanish snap election: second place", mk(
                "Will Vox finish 2nd in the 2026 Spanish general election?", strike="custom",
                custom={"Party": "Vox"})),
            # a parliament's vote to dissolve itself
            ("Politics", "Knesset dissolution", mk(
                "Will the Israeli parliament be dissolved before Jul 1, 2027?",
                "If the Israeli Knesset is dissolved after Issuance and before Jul 1, 2027 (ET), "
                "then the market resolves to Yes.", strike=None,
                early="This market will close and expire early if the event occurs.")),
            # early voting is no early election
            ("Elections", "Early voting", mk(
                "Will early votes in the Georgia Senate election pass 3 million?", strike="greater")),
        )
        for cat, title, m in opens:
            with self.subTest(title=title):
                self.assertEqual(verdict(cat, title, [m])[0], "open")

    def test_a_first_name_bill_is_no_bill_and_a_subject_strike_is_a_who(self):
        # KXDOJEPSTEINLIST 2026-12-21: "If Bill Gates is named ..." read as a
        # bill, and its {"Subject": name} strike as no "who" market
        self.assertIsNone(ir._LEGISLATURE_RE.search("If Bill Gates is named in any context"))
        self.assertIsNone(ir._LEGISLATURE_RE.search("Will Bill Clinton testify?"))
        for text in ("Will the bill become law?", "Senate Bill 542 (2025)", "two bills",
                     "Will the Farm Bill pass the House?", "Will Bill Cassidy vote for the bill?"):
            with self.subTest(text=text):
                self.assertIsNotNone(ir._LEGISLATURE_RE.search(text))
        # a soft hold (an appearance) is not reopened by the first name
        meet = mk("Will Bill Gates meet with Trump before 2028?",
                  "If Bill Gates meets with Donald Trump after issuance and before Jan 1, 2028, "
                  "then the market resolves to Yes.",
                  early="This market will close and expire early if the event occurs.")
        self.assertEqual(verdict("Politics", "Gates meets Trump", [meet])[0], "hold")
        # the Politics "who" rule reads a Subject strike
        ms = [mk("Who will be on the list?",
                 "If Pete Buttigieg is on the list after issuance and before Jan 1, 2028, the "
                 "market resolves to Yes.", custom={"Subject": "Pete Buttigieg"},
                 early="This market will close and expire early if the event occurs.")]
        self.assertEqual(verdict("Politics", "The list", ms), ("hold", "a pick"))

    def test_the_verdict_carries_its_word_and_source(self):
        v = ir.classify({"title": "Will X run?", "category": "Elections"}, [RUN], [], "KXRUN")
        self.assertEqual((v["word"], v["source"], v["v"], v["rules"]),
                         ("run for", "2026-12-02 ONE PERSON DECIDES", ir.VERSION, ir.RULES))


class TestSweep(unittest.TestCase):
    NOW = 1_800_000_000.0

    def setUp(self):
        self.terms = {
            "KXRUN": ({"title": "Will X run?", "category": "Elections"}, [RUN], []),
            "KXGDP": ({"title": "GDP", "category": "Economics"},
                      [mk("Will GDP grow more than 2%?", strike="greater")], []),
        }
        self.broken = set()                 # not `fail`: TestCase.fail is unittest's own

    def read(self, s):
        if s in self.broken:
            raise RuntimeError("read failed")
        return self.terms[s]

    def test_new_series_are_read_and_the_newly_held_named(self):
        v, held, opened = ir.sweep(None, ["KXGDP", "KXRUN"], verdicts={}, now=self.NOW,
                                   terms=self.read)
        self.assertEqual((held, opened), (["KXRUN"], []))
        r = v["KXRUN"]
        self.assertEqual((r["verdict"], r["title"], r["at"], r["first_held"]),
                         ("hold", "Will X run?", ir._iso(self.NOW), ir._iso(self.NOW)))
        self.assertEqual(v["KXGDP"]["verdict"], "open")
        self.assertNotIn("first_held", v["KXGDP"])

    def test_a_failed_read_keeps_the_old_verdict_and_leaves_a_new_series_unread(self):
        v, _, _ = ir.sweep(None, ["KXRUN"], verdicts={}, now=self.NOW, terms=self.read)
        self.broken = {"KXRUN", "KXGDP"}
        later = self.NOW + ir.RECHECK_DAYS * 86400 + 86400
        v2, held, opened = ir.sweep(None, ["KXGDP", "KXRUN"], verdicts=v, now=later,
                                    terms=self.read)
        self.assertNotIn("KXGDP", v2)                       # unread: open, tried next run
        self.assertEqual(v2["KXRUN"]["verdict"], "hold")
        self.assertTrue(v2["KXRUN"]["err"].startswith(ir._iso(later)))
        self.assertEqual((held, opened), ([], []))

    def test_a_recheck_keeps_first_held_and_names_a_series_that_opens(self):
        v, _, _ = ir.sweep(None, ["KXRUN"], verdicts={}, now=self.NOW, terms=self.read)
        self.assertFalse(ir.due(v["KXRUN"], self.NOW + ir.RECHECK_DAYS * 86400 - 1))
        later = self.NOW + ir.RECHECK_DAYS * 86400 + 86400       # past the name's spread (< 1 day)
        self.assertTrue(ir.due(v["KXRUN"], later))
        v2, held, opened = ir.sweep(None, ["KXRUN"], verdicts=v, now=later, terms=self.read)
        self.assertEqual((held, opened), ([], []))
        self.assertEqual((v2["KXRUN"]["first_held"], v2["KXRUN"]["at"]),
                         (ir._iso(self.NOW), ir._iso(later)))
        # Kalshi rewrites the terms: now a public vote
        self.terms["KXRUN"] = ({"title": "Will X win?", "category": "Elections"},
                               [mk("Will X win the Senate election?")], [])
        v3, held, opened = ir.sweep(None, ["KXRUN"], verdicts=v2,
                                    now=later + ir.RECHECK_DAYS * 86400 + 86400, terms=self.read)
        self.assertEqual((held, opened, v3["KXRUN"]["verdict"]), ([], ["KXRUN"], "open"))

    def test_a_run_reads_at_most_max_new_and_an_old_version_is_due(self):
        calls = []

        def read(s):
            calls.append(s)
            return self.terms["KXGDP"]
        v, _, _ = ir.sweep(None, [f"KXS{i}" for i in range(5)], verdicts={}, now=self.NOW,
                           max_new=2, terms=read)
        self.assertEqual((calls, sorted(v)), (["KXS0", "KXS1"], ["KXS0", "KXS1"]))
        self.assertTrue(ir.due({"v": ir.VERSION - 1, "at": ir._iso(self.NOW)}, self.NOW))
        self.assertTrue(ir.due(None, self.NOW))

    def test_a_verdict_read_under_other_rules_is_read_again_first(self):
        # the classes changed since (RULES): due at once, read as a new series
        # is -- ahead of the stale few a run, behind a brand new series
        cur = {"v": ir.VERSION, "rules": ir.RULES, "shape": {}, "title": "t",
               "verdict": "open", "at": ir._iso(self.NOW)}
        old = dict(cur, rules="0123456789ab")
        stale = dict(cur, at=ir._iso(self.NOW - 30 * 86400))
        self.assertFalse(ir.outdated(cur))
        self.assertTrue(ir.outdated(old) and ir.due(old, self.NOW))
        self.assertTrue(ir.due(stale, self.NOW) and not ir.outdated(stale))
        calls = []

        def read(s):
            calls.append(s)
            return self.terms["KXGDP"]
        v, _, _ = ir.sweep(None, ["KXNEW", "KXOLD", "KXSTALE", "KXCUR"],
                           verdicts={"KXOLD": old, "KXSTALE": stale, "KXCUR": cur},
                           now=self.NOW, max_new=2, max_recheck=0, terms=read)
        self.assertEqual(calls, ["KXNEW", "KXOLD"])
        self.assertEqual(v["KXOLD"]["rules"], ir.RULES)

    def test_the_fingerprint_follows_the_classes(self):
        self.assertRegex(ir.RULES, r"^[0-9a-f]{12}$")
        self.assertEqual(ir._rules_id(), ir.RULES)
        classes = ir.HOLD_CLASSES
        try:
            ir.HOLD_CLASSES = classes + (("a new kind", __import__("re").compile("zq"), "test"),)
            self.assertNotEqual(ir._rules_id(), ir.RULES)
        finally:
            ir.HOLD_CLASSES = classes
        self.assertEqual(ir._rules_id(), ir.RULES)


class TestFiles(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_the_verdicts_round_trip_sorted(self):
        p = os.path.join(self.d, "v.json")
        ir.save_verdicts({"KXB": {"verdict": "open"}, "KXA": {"verdict": "hold"}}, path=p)
        self.assertEqual(ir.load_verdicts(p), {"KXA": {"verdict": "hold"}, "KXB": {"verdict": "open"}})
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual((data["v"], list(data["series"])), (ir.VERSION, ["KXA", "KXB"]))
        self.assertEqual(ir.load_verdicts(os.path.join(self.d, "missing.json")), {})

    def test_a_keep_is_added_and_taken_away(self):
        p = os.path.join(self.d, "k.json")
        ir.set_keep("KXA", "Jack: keep it", path=p)
        ir.set_keep("KXB", "", path=p)
        k = ir.load_keeps(p)
        self.assertEqual((sorted(k), k["KXA"]["why"], k["KXB"]["why"]),
                         (["KXA", "KXB"], "Jack: keep it", "Jack's keep"))
        ir.set_keep("KXA", "", keep=False, path=p)
        self.assertEqual(sorted(ir.load_keeps(p)), ["KXB"])


class TestMondayList(unittest.TestCase):
    MON_0730 = datetime(2026, 12, 7, 12, 30, tzinfo=timezone.utc).timestamp()   # 07:30 EST

    def test_due_monday_from_seven_et_once(self):
        t = self.MON_0730
        self.assertTrue(ir.weekly_due(None, t))
        self.assertFalse(ir.weekly_due(None, t - 3600))                  # 06:30 ET
        self.assertFalse(ir.weekly_due(None, t - 86400))                 # Sunday
        self.assertFalse(ir.weekly_due(ir._iso(t - 600), t))             # sent this morning
        self.assertTrue(ir.weekly_due(ir._iso(t - 7 * 86400), t))        # last week's

    def test_the_body_lists_the_new_then_the_paying_and_leaves_out_keeps_and_hand_lists(self):
        t = self.MON_0730
        V = {"KXNEW": {"verdict": "hold", "kind": "runs or quits", "word": "run for",
                       "title": "Will X run?", "first_held": ir._iso(t - 86400)},
             "KXOLD": {"verdict": "hold", "kind": "a pick for a post", "word": "next coach",
                       "title": "Next coach", "first_held": ir._iso(t - 30 * 86400)},
             "KXIDLE": {"verdict": "hold", "kind": "endorsement", "word": "endorse",
                        "title": "Endorse", "first_held": ir._iso(t - 30 * 86400)},
             "KXKEPT": {"verdict": "hold", "kind": "runs or quits", "word": "run for",
                        "title": "Kept", "first_held": ir._iso(t - 86400)},
             "KXHAND": {"verdict": "hold", "kind": "runs or quits", "word": "run for",
                        "title": "Hand", "first_held": ir._iso(t - 86400)},
             "KXOPEN": {"verdict": "open", "kind": "vote"}}
        keeps = {"KXKEPT": {"at": ir._iso(t), "why": "Jack"}}
        per_day = {"KXNEW": 12.0, "KXOLD": 40.0, "KXHAND": 99.0}
        with mock.patch.object(imm, "ALLOW_SERIES", frozenset(imm.ALLOW_SERIES) | {"KXHAND"}), \
                mock.patch.object(imm, "INFO_RISK_KEEP_ENV", frozenset()):
            subject, body = ir.weekly_body(V, keeps, per_day, t)
        self.assertEqual(subject, "IMM info-risk gate: 1 newly held this week, 3 held "
                                  "(2 paying $52/day in pools)")
        self.assertIn("NEW THIS WEEK (1):\n- KXNEW: Will X run? -- runs or quits: \"run for\"; "
                      "programs pay $12/day", body)
        self.assertIn("STILL HELD, PAYING NOW (1):\n- KXOLD: Next coach -- a pick for a post: "
                      "\"next coach\"; programs pay $40/day", body)
        self.assertIn("KEPT BY YOU (1): KXKEPT", body)
        for s in ("KXIDLE:", "KXHAND", "KXOPEN"):           # held, no program: counted, not listed
            self.assertNotIn(s, body)

    def test_the_page_leads_with_counts_then_the_paying_table(self):
        # Jack 2026-12-07: "format this email better" -- 155 bullet lines, paying and idle mixed
        t = self.MON_0730
        V = {"KXNEW": {"verdict": "hold", "kind": "runs or quits", "word": "run for",
                       "title": "Will X <run>?", "first_held": ir._iso(t - 86400)},
             "KXOLD": {"verdict": "hold", "kind": "a pick for a post", "word": "next coach",
                       "title": "Next coach", "first_held": ir._iso(t - 30 * 86400)},
             "KXIDLENEW": {"verdict": "hold", "kind": "an executive act", "word": "pardon",
                           "title": "Pardons", "first_held": ir._iso(t - 3600)},
             "KXUUID": {"verdict": "hold", "kind": "a pick", "title": "Starships dock",
                        "word": "company = 4a6deca3-9680-5f78-8703-c4d3cba47513", "first_held": ir._iso(t - 3600)},
             "KXKEPT": {"verdict": "hold", "kind": "runs or quits", "word": "run for",
                        "title": "Kept", "first_held": ir._iso(t - 86400)}}
        keeps = {"KXKEPT": {"at": ir._iso(t), "why": "Jack"}}
        per_day = {"KXNEW": 12.0, "KXOLD": 40.0, "KXUUID": 14.0}
        with mock.patch.object(imm, "INFO_RISK_KEEP_ENV", frozenset()):
            page = ir.weekly_html(V, keeps, per_day, t)
        self.assertIn("4 series held out of automatic quoting", page)
        self.assertIn("3 of them have programs paying $66/day in pools", page)
        paying = page[page.index("Paying now, held"):page.index("Newly held, no program running now")]
        self.assertLess(paying.index("KXOLD"), paying.index("KXUUID"))            # biggest pool first
        self.assertLess(paying.index("KXUUID"), paying.index("KXNEW"))
        self.assertIn("Pick for a post", paying)                                   # the class, no article
        self.assertIn("&ldquo;next coach&rdquo;", paying)
        self.assertNotIn("4a6deca3", page)                                         # a strike id is not words
        self.assertIn("Will X &lt;run&gt;?", page)                                 # titles escaped
        self.assertEqual(paying.count(">NEW<"), 2)                                 # old and new mixed: marked
        idle = page[page.index("Newly held, no program running now"):]
        self.assertIn("Executive act", idle)
        self.assertIn("<b>KXIDLENEW</b>", idle)
        self.assertNotIn("KXOLD", idle)
        self.assertIn("Kept by you", page)
        self.assertIn("keep KXFOO", page)
        self.assertNotIn(">nan<", page)
        # all new (the gate's first week): no NEW marks
        with mock.patch.object(imm, "INFO_RISK_KEEP_ENV", frozenset()):
            page = ir.weekly_html({k: v for k, v in V.items() if k != "KXOLD"}, keeps, per_day, t)
        self.assertNotIn(">NEW<", page)
        self.assertEqual(ir.kind_label("an impeachment"), "Impeachment")
        self.assertEqual(ir.kind_label("endorsement"), "Endorsement")


class _Zero(int):
    """A loader's "nothing changed": 0, and (0, 0) where a pair is unpacked."""

    def __iter__(self):
        return iter((0, 0))


class _GateFiles(unittest.TestCase):
    """The bot's side reads the two files from STATUS_DIR (a temp folder here)."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        p = mock.patch.object(imm, "STATUS_DIR", self.d)
        p.start()
        self.addCleanup(p.stop)
        saved = (dict(imm.INFO_RISK_HELD), set(imm.INFO_RISK_KEEP), imm._info_risk_state["mtimes"],
                 dict(imm._info_risk_state))
        self.addCleanup(self._restore, saved)
        imm.INFO_RISK_HELD.clear()
        imm.INFO_RISK_KEEP.clear()
        imm._info_risk_state["mtimes"] = (None, None)
        self.mt = 1_700_000_000.0

    @staticmethod
    def _restore(saved):
        imm.INFO_RISK_HELD.clear()
        imm.INFO_RISK_HELD.update(saved[0])
        imm.INFO_RISK_KEEP.clear()
        imm.INFO_RISK_KEEP.update(saved[1])
        imm._info_risk_state.clear()
        imm._info_risk_state.update(saved[3])
        imm._info_risk_state["mtimes"] = saved[2]

    def write(self, name, series=None, raw=None):
        p = os.path.join(self.d, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(raw if raw is not None else json.dumps({"series": series}))
        self.mt += 10                       # a distinct mtime each write: the loader reloads on a change
        os.utime(p, (self.mt, self.mt))

    def hold(self, **more):
        v = {"KXZZRUN": {"verdict": "hold", "kind": "runs or quits", "word": "run for",
                         "why": "one person or office decides it, when it chooses (\"run for\")"},
             "KXZZOPEN": {"verdict": "open", "kind": "measure"}}
        v.update(more)
        self.write(imm.INFO_RISK_VERDICTS_FILE, v)
        if not os.path.exists(os.path.join(self.d, imm.INFO_RISK_KEEP_FILE)):
            self.write(imm.INFO_RISK_KEEP_FILE, {})   # deployed with its keep file (the arm rule)


class TestBotLoadsTheGate(_GateFiles):
    def test_the_files_load_by_mtime_and_a_keep_wins(self):
        self.hold()
        self.write(imm.INFO_RISK_KEEP_FILE, {})
        self.assertEqual(imm.load_info_risk(), 1)
        self.assertEqual(imm.info_risk_held("KXZZRUN")["kind"], "runs or quits")
        self.assertIsNone(imm.info_risk_held("KXZZOPEN"))
        self.assertIsNone(imm.info_risk_held("KXUNREAD"))           # no verdict on file = open
        self.assertEqual(imm.load_info_risk(), 0)                   # unchanged files: not re-read
        self.write(imm.INFO_RISK_KEEP_FILE, {"KXZZRUN": {"at": "2026-12-03T00:00:00Z", "why": "Jack"}})
        self.assertEqual(imm.load_info_risk(), 1)
        self.assertIsNone(imm.info_risk_held("KXZZRUN"))

    def test_a_missing_file_holds_nothing_and_a_broken_one_keeps_the_last_reading(self):
        self.assertEqual(imm.load_info_risk(), 0)
        self.assertIsNone(imm.info_risk_held("KXZZRUN"))
        self.hold()
        imm.load_info_risk()
        self.assertIsNotNone(imm.info_risk_held("KXZZRUN"))
        self.write(imm.INFO_RISK_VERDICTS_FILE, raw="{not json")   # a hand edit gone wrong
        self.assertEqual(imm.load_info_risk(), 0)
        self.assertIsNotNone(imm.info_risk_held("KXZZRUN"))

    def test_a_broken_file_is_read_again_only_once_it_changes(self):
        # r4 2026-12-05: it was re-read and logged at every refresh, and after a
        # start the log said "the last verdicts stand" when none had read
        imm._info_risk_state.pop("read", None)                  # a fresh start
        logs = []
        with mock.patch.object(imm, "log", logs.append):
            self.write(imm.INFO_RISK_KEEP_FILE, {})
            self.write(imm.INFO_RISK_VERDICTS_FILE, raw="{not json")
            self.assertEqual(imm.load_info_risk(), 0)
            self.assertEqual(imm.load_info_risk(), 0)            # unchanged: not read again
            self.assertEqual(len(logs), 1)
            self.assertIn("nothing is held until it reads", logs[0])
            self.assertIsNone(imm.info_risk_held("KXZZRUN"))
            self.hold()                                          # fixed: it reads
            self.assertEqual(imm.load_info_risk(), 1)
            self.assertIsNotNone(imm.info_risk_held("KXZZRUN"))
            self.write(imm.INFO_RISK_VERDICTS_FILE, raw="[1]")     # broken again
            self.assertEqual(imm.load_info_risk(), 0)
            self.assertIn("the last verdicts and keeps stand", logs[-1])
            self.assertIsNotNone(imm.info_risk_held("KXZZRUN"))

    def test_an_empty_keep_file_is_no_keeps_as_the_sweep_reads_it(self):
        # r4 2026-12-05: {} or null read as broken here (the last reading stood)
        # and as no keeps in imm_info_risk (the enroller held his pilots)
        self.hold()
        kp = os.path.join(self.d, imm.INFO_RISK_KEEP_FILE)
        for raw in ("{}", "null", '{"series": null}'):
            self.write(imm.INFO_RISK_KEEP_FILE, {"KXZZRUN": {"why": "Jack"}})
            imm.load_info_risk()
            self.assertIsNone(imm.info_risk_held("KXZZRUN"))       # kept
            self.write(imm.INFO_RISK_KEEP_FILE, raw=raw)
            imm.load_info_risk()
            self.assertEqual(ir.load_keeps(kp), {}, raw)
            self.assertIsNotNone(imm.info_risk_held("KXZZRUN"), raw)   # armed, nothing kept

    def test_no_keep_file_no_gate(self):
        # the landing review (12/04): Jack's keeps live only in the keep file and
        # the sweep never writes it -- verdicts alone would pull his pilots
        self.write(imm.INFO_RISK_VERDICTS_FILE,
                   {"KXZZRUN": {"verdict": "hold", "kind": "runs or quits"}})
        imm.load_info_risk()
        self.assertIsNone(imm.info_risk_held("KXZZRUN"))
        self.write(imm.INFO_RISK_KEEP_FILE, {})
        self.assertEqual(imm.load_info_risk(), 1)
        self.assertIsNotNone(imm.info_risk_held("KXZZRUN"))

    def test_the_switch_and_the_env_keep_open_it(self):
        self.hold()
        imm.load_info_risk()
        with mock.patch.object(imm, "INFO_RISK_GATE", False):
            self.assertIsNone(imm.info_risk_held("KXZZRUN"))
        with mock.patch.object(imm, "INFO_RISK_KEEP_ENV", frozenset({"KXZZRUN"})):
            self.assertIsNone(imm.info_risk_held("KXZZRUN"))

    def test_every_refresh_reloads_the_gate(self):
        # reload_hot_files is what refresh_universe and every offline tool run
        self.assertIn("load_info_risk", imm.reload_hot_files.__code__.co_names)
        names = [n for n in imm.reload_hot_files.__code__.co_names
                 if n.startswith(("load_", "refresh_")) and callable(getattr(imm, n, None))
                 and n != "load_info_risk"]
        patches = [mock.patch.object(imm, n, mock.Mock(return_value=_Zero())) for n in names]
        patches += [mock.patch.object(imm, f, True) for f in ("YTW_ENABLE", "YT1_ENABLE")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.hold()
        imm.reload_hot_files(datetime(2026, 12, 3, tzinfo=timezone.utc))
        self.assertIsNotNone(imm.info_risk_held("KXZZRUN"))
        for n in names:
            getattr(imm, n).assert_called_once()


class TestAdmission(_GateFiles):
    """The gate on every automatic path; a hand list wins."""

    def setUp(self):
        super().setUp()
        self.hold()
        imm.load_info_risk()
        p = mock.patch.object(imm, "EXTRA_ALLOW_SERIES", {"KXZZRUN", "KXZZOPEN"})
        p.start()
        self.addCleanup(p.stop)

    def test_a_held_series_is_refused_its_family_and_the_switch_lets_it_back(self):
        A = imm.IncentiveMarketMaker
        self.assertTrue(A._allowed("KXZZOPEN-26DEC"))
        self.assertFalse(A._allowed("KXZZRUN-27"))
        # the clause still admits it: the gate is not a family clause
        self.assertEqual(A.admission_paths("KXZZRUN-27"), ["enroller file (extra_allow_series.json)"])
        with mock.patch.object(imm, "INFO_RISK_GATE", False):
            self.assertTrue(A._allowed("KXZZRUN-27"))

    def test_a_hand_list_wins(self):
        with mock.patch.object(imm, "ALLOW_SERIES", frozenset(imm.ALLOW_SERIES) | {"KXZZRUN"}):
            self.assertEqual(imm.info_risk_hand_listed("KXZZRUN"), "hand list")
            self.assertTrue(imm.IncentiveMarketMaker._allowed("KXZZRUN-27"))
        self.assertIsNone(imm.info_risk_hand_listed("KXZZRUN"))

    def test_the_scan_tier_never_screens_a_held_series(self):
        with mock.patch.object(imm, "SCAN_TOP_N", 60), \
                mock.patch.object(imm, "EXTRA_ALLOW_SERIES", set()):
            self.assertEqual(imm.scan_universe_reason("KXZZRUN-27"), "info_risk")
            self.assertNotEqual(imm.scan_universe_reason("KXZZOPEN-26DEC"), "info_risk")


class TestRunSweepMerge(_GateFiles):
    """Two writers sweep (the enroller and the family watch): a run saves its
    verdicts merged with any another saved while it read Kalshi -- per series
    the newest wins, its own on a tie -- never over them."""

    def test_another_writers_verdicts_saved_mid_run_stay(self):
        def v(verdict, minute):
            return {"verdict": verdict, "kind": "a pick" if verdict == "hold" else "measure",
                    "at": f"2026-12-03T10:{minute:02d}:00Z"}
        ir.save_verdicts({"KXA": v("open", 0), "KXB": v("open", 0), "KXD": v("open", 0),
                          "KXE": v("hold", 0), "KXF": v("open", 0)})

        def sweep(get, series, max_new, max_recheck):
            mine = ir.load_verdicts()                   # what this run read first
            other = ir.load_verdicts()                  # the other writer, meanwhile
            other.update(KXB=v("hold", 5), KXC=v("open", 5), KXD=v("hold", 6),
                         KXE=v("hold", 6), KXF=v("open", 5))
            ir.save_verdicts(other)
            mine.update(KXA=v("hold", 4), KXD=v("open", 4), KXE=v("open", 4), KXF=v("hold", 5))
            return mine, ["KXA", "KXF"], ["KXE"]
        logs = []
        with mock.patch.object(ir, "sweep", sweep):
            got, held, opened = ir.run_sweep(series=["KXA", "KXB", "KXC", "KXD", "KXE", "KXF"],
                                             log=logs.append)
        on_file = ir.load_verdicts()
        self.assertEqual({s: x["verdict"] for s, x in on_file.items()},
                         {"KXA": "hold",       # this run's
                          "KXB": "hold",       # the other's, newer
                          "KXC": "open",       # only the other read it
                          "KXD": "hold",       # the other's 10:06 over this run's 10:04
                          "KXE": "hold",       # the same: this run's "open again" was stale
                          "KXF": "hold"})      # a tie: this run's
        self.assertEqual(got, on_file)
        self.assertEqual((held, opened), (["KXA", "KXF"], []))
        self.assertFalse([x for x in logs if "open again" in x])


class TestHoldReason(unittest.TestCase):
    """P3: the bot's own words for the holds that pull orders after the quote
    loop and write no guard row (the KXRT-DUNE sweep hold read "placement
    failing", 2026-12-03); the coverage alert pages none of them."""

    T = "KXRT-DUNE-90"
    EV = "KXRT-DUNE"
    NOW = 1_800_000_000.0

    def setUp(self):
        self.bot = imm.IncentiveMarketMaker(client=None, live=False)

    def test_nothing_held_is_none_and_pages(self):
        self.assertIsNone(self.bot.hold_reason(self.T, self.NOW))
        self.assertFalse(self.bot.coverage_exempt(self.T, self.NOW))

    def test_the_sweep_breaker_names_its_end_and_its_chain(self):
        key = imm.sweep_hold_key(self.EV)
        with mock.patch.object(imm, "SWEEP_BREAKER", "on"):
            self.bot._sweep_hold[key] = self.NOW + 600
            self.bot._sweep_esc[key] = {"n": 3}
            until = datetime.fromtimestamp(self.NOW + 600, timezone.utc)
            self.assertEqual(self.bot.hold_reason(self.T, self.NOW),
                             f"the sweep breaker holds its event to {until:%H:%M}Z (trip 3 of a chain)")
            self.assertTrue(self.bot.coverage_exempt(self.T, self.NOW))
            self.assertIsNone(self.bot.hold_reason(self.T, self.NOW + 601))   # over
            self.bot._sweep_esc[key] = {"n": 1}
            self.assertEqual(self.bot.hold_reason(self.T, self.NOW),
                             f"the sweep breaker holds its event to {until:%H:%M}Z")
        self.assertIsNone(self.bot.hold_reason(self.T, self.NOW))           # the breaker dry

    def test_a_group_breaker_names_its_side(self):
        with mock.patch.object(imm, "SWEEP_GROUP", "on"), \
                mock.patch.object(imm, "breaker_group_of", lambda t: "G"):
            self.bot._grp_hold[("G", "ask")] = self.NOW + 60
            self.assertEqual(self.bot.hold_reason(self.T, self.NOW),
                             "the cross-event breaker holds its ask side")

    def test_a_bait_stop_is_named_and_no_longer_pages(self):
        with mock.patch.object(imm, "BAIT_STOP_MODE", "on"):
            self.bot.state.bait_side_until[self.bot._toxic_key(self.T, "bid")] = self.NOW + 60
            self.assertEqual(self.bot.hold_reason(self.T, self.NOW), "a bait stop holds its bid side")
            self.assertTrue(self.bot.coverage_exempt(self.T, self.NOW))

    def test_the_toxic_halt_comes_first(self):
        key = imm.sweep_hold_key(self.EV)
        with mock.patch.object(imm, "SWEEP_BREAKER", "on"), \
                mock.patch.object(self.bot, "toxic_market_halted", lambda t, ts: True):
            self.bot._sweep_hold[key] = self.NOW + 600
            self.assertEqual(self.bot.hold_reason(self.T, self.NOW), "the toxic-flow halt")



class TestShape(unittest.TestCase):
    """P2's enroll by shape (2026-12-03): each verdict carries the series'
    SHAPE -- category, contract, settlement sources, frequency, strike types."""

    SE = {"category": "Economics", "frequency": "weekly", "title": "Crude stocks",
          "contract_url": "https://kalshi-public-docs.s3.amazonaws.com/regulatory/product-"
                          "certifications/EIA.pdf",
          "settlement_sources": [{"name": "EIA", "url": "https://eia.gov"}, {"name": "  "},
                                 "not a source"]}
    MS = [{"title": "Crude above 420?", "strike_type": "greater"},
          {"title": "Crude 410-420?", "strike_type": "between"}, {"title": "x", "strike_type": None}]

    def test_shape_of_reads_kalshis_terms(self):
        self.assertEqual(ir.shape_of(self.SE, self.MS),
                         {"category": "Economics", "contract": "EIA", "sources": ["EIA"],
                          "frequency": "weekly", "strikes": ["between", "greater"]})
        self.assertEqual(ir.shape_of({}, []), {"category": "", "contract": "", "sources": [],
                                               "frequency": "", "strikes": []})

    def test_the_sweep_stores_the_shape(self):
        now = datetime(2026, 12, 4, 15, tzinfo=timezone.utc).timestamp()
        verdicts, _held, _opened = ir.sweep(None, ["KXEIATEST"], {}, now=now,
                                            terms=lambda s_: (self.SE, self.MS, []))
        self.assertEqual(verdicts["KXEIATEST"]["shape"]["contract"], "EIA")
        self.assertEqual(verdicts["KXEIATEST"]["shape"]["strikes"], ["between", "greater"])

    def test_a_verdict_read_before_shapes_is_due_again(self):
        now = datetime(2026, 12, 4, 15, tzinfo=timezone.utc).timestamp()
        v = {"v": ir.VERSION, "rules": ir.RULES, "at": ir._iso(now), "title": "x",
             "verdict": "open"}
        self.assertTrue(ir.due(v, now))
        v["shape"] = ir.shape_of(self.SE, self.MS)
        self.assertFalse(ir.due(v, now))

if __name__ == "__main__":
    unittest.main()


class TestLandingReviewFiles(unittest.TestCase):
    """The 12/04 landing review: a writer never saves over a file it cannot
    read, and each writer has its own temp file."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_strict_reads_and_set_keep_refuses_a_broken_file(self):
        p = os.path.join(self.d, "keep.json")
        self.assertEqual(ir.load_keeps(p, strict=True), {})              # no file: none
        for bad in ("{not json", "[1]", '{"series": [1]}'):
            with open(p, "w", encoding="utf-8") as f:
                f.write(bad)
            self.assertEqual(ir.load_keeps(p), {}, bad)                 # a reader: empty
            with self.assertRaises(ir.FileCorrupt):
                ir.load_keeps(p, strict=True)
            with self.assertRaises(ir.FileCorrupt):
                ir.set_keep("KXA", "Jack", path=p)
            with open(p, encoding="utf-8") as f:
                self.assertEqual(f.read(), bad)                          # left as it was

    def test_the_sweep_stops_on_a_broken_verdict_file(self):
        p = os.path.join(self.d, "v.json")
        with open(p, "w", encoding="utf-8") as f:
            f.write("{not json")
        with mock.patch.object(ir, "verdicts_path", lambda: p), \
                mock.patch.object(ir, "sweep", mock.Mock(side_effect=AssertionError("read"))):
            with self.assertRaises(ir.FileCorrupt):
                ir.run_sweep(series=["KXA"], log=lambda *a: None)
        with open(p, encoding="utf-8") as f:
            self.assertEqual(f.read(), "{not json")

    def test_each_writer_its_own_temp_file(self):
        p = os.path.join(self.d, "v.json")
        seen = []
        real = ir.replace_retry

        def spy(tmp, dst):
            seen.append(tmp)
            return real(tmp, dst)
        with mock.patch.object(ir, "replace_retry", spy):
            ir.save_verdicts({"KXA": {"verdict": "open"}}, path=p)
            ir.set_keep("KXA", "Jack", path=os.path.join(self.d, "k.json"))
        self.assertTrue(all(t.endswith(f".{os.getpid()}.tmp") for t in seen), seen)
