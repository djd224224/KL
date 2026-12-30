"""Unit tests for polymarket_match.py (titles, labels and prices as both sites had them on
2026-12-30; every read is a fake) -- run: python -m unittest test_polymarket_match"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import tempfile
import unittest
from datetime import date
from unittest import mock

import polymarket_fair as pf
import polymarket_match as mm


def event(ticker, title, sub="", category="Entertainment", me=True):
    return {"event_ticker": ticker, "series_ticker": ticker.split("-")[0], "title": title, "sub_title": sub,
            "category": category, "mutually_exclusive": me}


def theirs(ticker, label, bid=0.40, ask=0.41, close="2027-03-15T14:00:00Z", **kw):
    return {"ticker": ticker, "yes_sub_title": label, "yes_bid_dollars": str(bid), "yes_ask_dollars": str(ask),
            "close_time": close, **kw}


def ours(question, title, bid=0.40, ask=0.41):
    return {"question": question, "title": title, "bid": bid, "ask": ask}


OSCAR = event("KXOSCARACTO-27", "Oscar for Best Actor?")
WIN = "Oscar Winner: Best Actor"
NOM = "Oscar Nominees: Best Actor"


class TestSameEvent(unittest.TestCase):
    def found(self, slug, question, *events):
        got, why = mm.same_events({slug: ours(question, "x")}, events)
        self.assertEqual(len(got) + len(why) <= 1, True)
        return next(iter(got.values()))["event_ticker"] if got else next(iter(why.values()), "nothing alike")

    def test_the_same_question_said_two_ways(self):
        for slug, question, e in [
            ("oscw-2027-03-14-actor-x", WIN, event("KXOSCARACTO-27", "Oscar for Best Actor?")),
            ("gov-ms-2027-11-02-dem", "2027 Mississippi Governor Election Winner", event("GOVPARTYMS-27", "Mississippi Governor winner? (2027)")),
            ("cb-boc-2027-01-27-hold", "Bank of Canada Decision in January?",
             event("KXCBDECISIONCANADA-27JAN27", "Bank of Canada rate decision in January")),
            ("cb-bcb-2027-01-27-hold", "Bank of Brazil Decision in January?",
             event("KXCBDECISIONBRAZIL-27JAN27", "Central Bank of Brazil rate decision in January")),
            ("vp-dem-2028-x", "2028 Democratic VP Nominee", event("KXVPRESNOMD-28", "2028 Democratic Vice Presidential nominee")),
            ("u3-2027-01-08-gt3pt8pct", "December Unemployment Rate", event("KXU3-26DEC", "Unemployment rate in December", "In Dec 2026")),
            ("cc-2027-01-03-ltd", "Critics Choice Winner: Best Actress in a Limited Series or Movie Made for Television",
             event("KXCRITICSLSERIESACTR-27", "Critics Choice Awards: Best Actress in a Limited Series or Movie Made for TV")),
        ]:
            self.assertEqual(self.found(slug, question, e), e["event_ticker"], question)

    def test_one_telling_word_over_is_another_question(self):
        for question, title in [
            (NOM, "Oscar for Best Actor?"),
            (WIN, "Oscar for Best Supporting Actor?"),
            (WIN, "Golden Globe for Best Actor?"),
            ("2027 Kentucky Governor Election Winner", "Kentucky Lieutenant Governor winner? (2027)"),
            ("Chicago Mayoral Election Winner", "Who will advance in the Chicago mayoral election? (2027)"),
            ("Chicago Mayoral Election Winner", "Chicago mayoral election first round winner? (2027)"),
            ("Argentina Presidential Election Winner", "Argentina presidential election first round winner?"),
            ("Top Spotify Artist 2027", "#2 Spotify artist 2027"),
            ("Top US Spotify Artist 2027", "Top global Spotify artist 2027"),
            ("Mexico Unemployment Rate 2027", "US unemployment rate 2027"),
            ("Tariff Revenue 2027", "Tariff revenue FY 2027"),
            ("Fed Funds Rate Hit in 2027", "Fed funds rate at the end of 2027"),
            ("Top AI Model 2027", "Second best AI model 2027"),
            ("Super Bowl Halftime Opener 2027", "Super Bowl halftime setlist 2027"),
        ]:
            self.assertEqual(self.found("x-2027-06-01-a", question, event("KXA-27", title)), "nothing alike", question)

    def test_another_date_is_another_question(self):
        april = "Bank of Canada Decision in April?"
        for slug, question, e in [
            ("cb-2027-04-28-hold", april, event("KXCBDECISIONCANADA-27JAN27", "Bank of Canada rate decision in January")),
            ("gov-2027-11-02-dem", "Mississippi Governor Winner", event("GOVPARTYMS-31", "Mississippi Governor winner? (2031)")),
            ("album-2027-12-31-x", "Drake Album Released in 2027", event("KXDRAKE-26", "Drake album released in 2026")),
            ("un-x", "Next UN Secretary-General?", event("KXUN-27", "Next UN Secretary-General?")),     # neither names a year
        ]:
            self.assertEqual(self.found(slug, question, e), "Kalshi has it for another date", question)

    def test_two_that_fit_are_none(self):
        a, b = event("KXA-27", "Oscar for Best Actor?"), event("KXB-27", "Oscars: Best Actor")
        self.assertEqual(self.found("oscw-2027-03-14-actor-x", "Oscar: Best Actor", a), "KXA-27")
        self.assertIn("nothing alike", self.found("oscw-2027-03-14-actor-x", "Oscar: Best Actor", b))
        b = event("KXB-27", "Oscar winner: Best Actor")
        self.assertIn("more than one Kalshi", self.found("oscw-2027-03-14-actor-x", WIN, a, b))
        got, why = mm.same_events({"a-2027-03-14-x": ours(WIN, "x"), "a-2027-03-15-x": ours(WIN, "x")}, [a])
        self.assertEqual((got, len(why)), ({}, 2))
        self.assertIn("more than one Polymarket", next(iter(why.values())))

    def test_dates_in_slugs_and_tickers(self):
        self.assertEqual(mm.slug_date("a-2027-01-10-2027-02-11-x"), date(2027, 2, 11))
        self.assertEqual(mm.slug_date("cpc-01-03-2027-x"), date(2027, 1, 3))
        self.assertIsNone(mm.slug_date("a-2027-13-10"))
        for ticker, when in (("KXA-27JAN27", (2027, 1)), ("KXU3-26DEC", (2026, 12)), ("GOVPARTYMS-27", (2027, None)),
                             ("KXPRESPARTY-2028", (2028, None)), ("KXGG-DACTO27", (2027, None)), ("KXGRAMMY-BRAPA69", (None, None))):
            self.assertEqual(mm.ticker_time(ticker), when, ticker)

    def test_what_is_worth_matching(self):
        row = lambda slug="x-2027", cat="POL", **kw: {"marketSlug": slug, "category": cat, "timePeriods": [{   # noqa: E731
            "period": "daily_event", "programType": "liquidityProgram", "status": "active", **kw}]}
        self.assertTrue(mm.wanted(row()))
        for bad in (row(cat="SPR"), row("kpic-tesla-x"), row("skistc-vail-x"), row(period="day_of"), row(status="ended"),
                    row(programType="volume"), row(""), {"marketSlug": "x"}):
            self.assertFalse(mm.wanted(bad), bad)


class TestSameMarket(unittest.TestCase):
    def pairs(self, pm, kalshi):
        return {s: k["ticker"] for s, k in mm.same_markets(pm, kalshi).items()}

    def test_names(self):
        k = [theirs("E-A", "Andrew Scott"), theirs("E-B", "Zoe Saldaña"), theirs("E-C", "Bully"), theirs("E-D", "Democratic"),
             theirs("E-J1", "John Smith"), theirs("E-J2", "John Smith")]
        pm = {"a": "Andrew Scott  Elsinore", "b": "Zoe Saldana", "c": "Bully - Ye", "d": "Democratic Party",
              "j": "John Smith", "x": "Andrew Garfield"}
        self.assertEqual(self.pairs(pm, k), {"a": "E-A", "b": "E-B", "c": "E-C", "d": "E-D"})       # two John Smiths: neither

    def test_two_of_ours_for_one_of_theirs_is_neither(self):
        self.assertEqual(self.pairs({"a": "Fjord", "b": "Fjord - Sentimental"}, [theirs("E-F", "Fjord")]), {})

    def test_a_strike_needs_the_same_sign(self):
        above = theirs("E-T3.8", "Above 3.8%", strike_type="greater", floor_strike=3.8)
        self.assertEqual(self.pairs({"u-gt3pt8pct": "Above 3.8%"}, [above]), {"u-gt3pt8pct": "E-T3.8"})
        self.assertEqual(self.pairs({"u-gte3pt8pct": "3.8% or above"}, [above]), {})
        self.assertEqual(self.pairs({"u-gt3pt9pct": "Above 3.8%"}, [above]), {})                    # title and slug disagree
        self.assertEqual(self.pairs({"u-lt3pt8pct": "Below 3.8%"}, [above]), {})
        exact = theirs("E-3.8", "3.8%", strike_type="between", floor_strike=3.8, cap_strike=3.8)
        self.assertEqual(self.pairs({"u-gt3pt8pct": "Above 3.8%"}, [exact]), {})
        wrong = theirs("E-T4", "Above 3.8%", strike_type="greater", floor_strike=4.0)
        self.assertEqual(self.pairs({"u-gt3pt8pct": "Above 3.8%"}, [wrong]), {})                    # Kalshi's own two disagree

    def test_strikes_and_moves_as_they_are_spelled(self):
        for label, want in (("270+ Ships", ("ge", 270.0)), ("Above $1.5T", ("gt", 1.5e12)), ("Above 1.5x", None),
                            ("At least 1.5x", None), ("Above 3.8%", ("gt", 3.8)), ("More than 2 million", ("gt", 2e6)),
                            ("At least 1,500", ("ge", 1500.0)), ("Under 40", ("lt", 40.0)), ("28 Years Later", None)):
            self.assertEqual(mm.strike(label), want, label)
        for label, want in (("25 bps decrease", ("cut", 25.0, False)), ("50+ bps increase", ("hike", 25.0, True)),
                            ("Hike more than 25bps", ("hike", 25.0, True)), ("Cut 1-25 bps", ("cut", 25.0, False)),
                            ("No change", ("hold", 0.0, False)), ("75+ bps cut", None), ("Kevin Hassett", None)):
            self.assertEqual(mm.move(label), want, label)
        k = [theirs("E-H", "Maintains rate"), theirs("E-C25", "Cut 25bps"), theirs("E-C26", "Cut more than 25bps")]
        k[0]["yes_sub_title"] = "Hold"
        self.assertEqual(self.pairs({"a-nochng": "No change", "a-cut25": "25 bps decrease", "a-cut50": "50+ bps decrease"}, k),
                         {"a-nochng": "E-H", "a-cut25": "E-C25", "a-cut50": "E-C26"})


class TestPrices(unittest.TestCase):
    def st(self, *rows):
        """rows: (our bid, our ask, their bid, their ask)"""
        return mm.prices_agree({str(i): theirs("E", "x", r[2], r[3]) for i, r in enumerate(rows)},
                               {str(i): ours("q", "x", r[0], r[1]) for i, r in enumerate(rows)})

    def test_the_gap_and_the_share_that_agree(self):
        near = (0.40, 0.42, 0.41, 0.42)
        self.assertEqual(self.st(near, near), {"tight": 2, "gap": 0.005, "agree": 1.0})
        self.assertEqual(mm.price_why(self.st(near, near), False), "")
        self.assertIn("too few", mm.price_why(self.st(near), False))
        self.assertEqual(mm.price_why(self.st(near), True), "")                     # an event already in stays through a thin hour
        off = (0.40, 0.42, 0.44, 0.45)                                              # 3.5c apart
        self.assertIn("alike", mm.price_why(self.st(off, off), False))
        self.assertEqual(mm.price_why(self.st(off, off), True), "")                 # one in is let go only past 4c
        far = (0.40, 0.42, 0.46, 0.47)
        self.assertIn("alike", mm.price_why(self.st(far, far), True))
        self.assertIn("alike", mm.price_why(self.st(*[near] * 5, (0.40, 0.42, 0.60, 0.61)), False))      # one of six is far off
        self.assertEqual(mm.price_why(self.st(*[near] * 5, (0.40, 0.42, 0.60, 0.61)), True), "")
        wide = (0.10, 0.60, 0.41, 0.42)
        self.assertEqual(self.st(wide, (None, None, 0.4, 0.41)), {"tight": 0, "gap": None, "agree": None})


class TestFit(unittest.TestCase):
    def test_category_name_and_information_risk(self):
        ok = lambda series: "open"                                                   # noqa: E731
        self.assertEqual(mm.fits_us(OSCAR, ok), "")
        self.assertIn("information risk: hold", mm.fits_us(event("KXTIME-27", "x"), lambda s: "hold"))
        for category in ("Crypto", "Financials", "Companies", "Sports", "Climate and Weather", "Mentions", None):
            self.assertIn("category", mm.fits_us(event("KXA-27", "x", category=category), ok))
        for series in ("KXNETFLIXRANKSHOW", "KXCPIYOY", "KXTSLAEARN", "KXTRUMPVH", "KXSENATENYD", "KXENDORSEPERSON"):
            self.assertIn("by name", mm.fits_us(event(series + "-27", "x"), ok), series)
        for series in ("KXSENATENOM", "KXGRAMMY", "KXU3", "GOVPARTYMS", "KXMAYORCHI"):
            self.assertEqual(mm.fits_us(event(series + "-27", "x"), ok), "", series)

    def test_dark_days(self):
        nominated, show = date(2027, 1, 21), date(2027, 3, 14)
        spans, why = mm.dark_days(WIN, "o-2027-03-14-x", OSCAR, [nominated, show])
        self.assertEqual((why, [s[:2] for s in spans]), ("", [["2027-01-19", "2027-01-21"], ["2027-03-12", ""]]))
        for day, dark in ((date(2027, 1, 18), False), (date(2027, 1, 19), True), (date(2027, 1, 21), True),
                          (date(2027, 1, 22), False), (date(2027, 3, 12), True), (date(2027, 9, 1), True)):
            self.assertEqual(bool(mm.dark_now(spans, day)), dark, day)
        self.assertEqual(mm.dark_days(WIN, "o-2027-03-14-x", OSCAR, [show]), ([], mm.NO_NOMINATIONS))
        self.assertIn("not named", mm.dark_days("Best Actor at the Oscars", "o-2027-03-14-x", OSCAR)[1])
        spans, _ = mm.dark_days(NOM, "n-2027-01-25-x", OSCAR, [nominated])
        self.assertEqual([s[:2] for s in spans], [["2027-01-19", ""]])                    # the reveal, not the slug's later day
        vote = event("GOVPARTYMS-27", "Mississippi Governor winner? (2027)", category="Elections")
        self.assertEqual(mm.dark_days("x", "g-2027-11-02-dem", vote)[0][0][:2], ["2027-10-27", ""])
        bank = event("KXCBDECISIONJAPAN-27JAN21", "x", category="Economics")
        self.assertEqual(mm.dark_days("x", "b-2027-01-22-hold", bank, closes=date(2027, 1, 21))[0][0][0], "2027-01-20")
        self.assertEqual(mm.dark_days("2028 Democratic VP Nominee", "vp-dem", vote)[0][0][:2], ["2028-01-01", ""])
        self.assertTrue(mm.dark_now(mm.dark_days("Next thing", "next-x", vote)[0], date(2026, 12, 30)))   # no date at all

    def test_the_bets_a_market_shares(self):
        rows = [
            ("g-2027-11-02-rep", "GOVPARTYMS-27", "Elections", ("name", "republican party"), (-1, ["party:2027"])),
            ("b-2027-01-27-cut25", "KXCBDECISIONCANADA-27JAN27", "Economics", ("move", "cut", 25.0, False), (-1, ["release:2027-01-27"])),
            ("b-2027-01-27-nochng", "KXCBDECISIONCANADA-27JAN27", "Economics", ("move", "hold", 0.0, False), (0, ["release:2027-01-27"])),
            ("u-2027-01-08-gt3pt8pct", "KXU3-26DEC", "Economics", ("strike", "gt", 3.8), (1, ["release:2027-01-08"])),
            ("o-2027-03-14-fjord", "KXOSCARPIC-27", "Entertainment", ("name", "fjord"), (1, ["person:fjord"])),
            ("s-2027-03-14-lt40", "KXS-27", "World", ("strike", "lt", 40.0), (-1, []))]
        for slug, ev, category, kind, want in rows:
            self.assertEqual(mm.bets(slug, ev, category, kind), want, slug)


class _World:
    """Best Actor on both sites: three names each, one of ours without a match."""
    def __init__(self):
        self.pm = {f"oscw-2027-03-14-{x}": ours(WIN, n) for x, n in (("a", "Ann Lee"), ("b", "Bo Chan"), ("c", "Cy Dunn"))}
        self.markets = [theirs("KXOSCARACTO-27-A", "Ann Lee"), theirs("KXOSCARACTO-27-B", "Bo Chan"), theirs("KXOSCARACTO-27-D", "Di Falk")]
        self.events, self.verdict, self.days = [OSCAR], "open", [date(2027, 1, 21)]

    def match(self, **kw):
        return mm.match(self.pm, self.events, lambda e: self.markets, lambda s: self.verdict, lambda e: self.days, **kw)


A, B, X = "oscw-2027-03-14-a", "oscw-2027-03-14-b", "oscw-2027-03-14-c"


class TestMatchAndMerge(unittest.TestCase):
    def setUp(self):
        self.w = _World()

    def test_an_event_goes_in_with_everything_the_bot_needs(self):
        pairs, others, rows = self.w.match()
        self.assertEqual({s: p["ticker"] for s, p in pairs.items()}, {A: "KXOSCARACTO-27-A", B: "KXOSCARACTO-27-B"})
        self.assertEqual({k: pairs[A][k] for k in ("event", "cat", "me", "dir", "bets", "question", "date", "label")},
                         {"event": "KXOSCARACTO-27", "cat": "Entertainment", "me": True, "dir": 1, "bets": ["person:ann lee"], "question": WIN,
                          "date": "2027-03-14", "label": "Ann Lee"})
        self.assertEqual([d[0] for d in pairs[A]["dark"]], ["2027-01-19", "2027-03-12"])
        self.assertEqual(others, {X: WIN})                       # it takes its part of the reward pool
        self.assertEqual([(r["why"], r["matched"], r["markets"]) for r in rows], [("", 2, 3)])

    def test_the_nominees_markets_give_the_day_the_winners_lack(self):
        self.w.days = []
        self.assertEqual(self.w.match()[2][0]["why"], mm.NO_NOMINATIONS)
        self.w.pm["oscn-2027-01-21-a"] = ours("Oscar Nominees: Best Picture", "Fjord")
        self.assertEqual(self.w.match()[0][A]["dark"][0][:2], ["2027-01-19", "2027-01-21"])
        del self.w.pm["oscn-2027-01-21-a"]                       # read out and gone: what is on file holds
        self.assertEqual(self.w.match(known={"KXOSCARACTO-27": [["2027-03-12", "", "x"]]})[0][A]["dark"], [["2027-03-12", "", "x"]])

    def test_a_failed_read_is_no_answer(self):
        def boom(_):
            raise OSError("down")
        for kw in ({"markets_of": boom, "verdict": lambda s: "open"}, {"markets_of": lambda e: [], "verdict": boom}):
            pairs, others, rows = mm.match(self.w.pm, self.w.events, reveals=lambda e: self.w.days, **kw)
            self.assertEqual((pairs, others, rows[0]["why"]), ({}, {}, mm.UNREAD))
            self.assertIn("down", rows[0]["error"])

    def merged(self, old, now, **kw):
        pairs, others, rows = self.w.match(**kw)
        pairs, others = mm.merge(old, pairs, others, rows, now, self.w.pm)
        return {"pairs": pairs, "others": others}

    def test_what_was_taken_stays_and_says_when_it_no_longer_fits(self):
        one = self.merged({}, 100.0)
        self.assertEqual((one["pairs"][A]["since"], "off" in one["pairs"][A]), (100.0, False))
        self.w.verdict = "hold"
        two = self.merged(one, 200.0)
        three = self.merged(two, 300.0)
        self.assertEqual((three["pairs"][A]["off"], three["pairs"][A]["off_at"]), ("information risk: hold", 200.0))
        self.assertEqual(three["others"], {X: WIN})
        self.w.verdict = "open"
        four = self.merged(three, 400.0)
        self.assertEqual((four["pairs"][A]["since"], "off" in four["pairs"][A], "off_at" in four["pairs"][A]), (100.0, False, False))

    def test_an_unread_or_vanished_event_is_left_alone(self):
        one = self.merged({}, 100.0)
        self.w.events = []                                       # Kalshi closed it: the bot sees that in its prices
        self.assertNotIn("off", self.merged(one, 200.0)["pairs"][A])
        self.w.events = [OSCAR]
        gone = self.w.pm.pop(A)                                  # its reward program ended: not among the markets read
        self.assertNotIn("off", self.merged(one, 200.0)["pairs"][A])
        self.w.pm[A] = {**gone, "title": "Ann Smith"}
        self.assertIn("label", self.merged(one, 200.0, already_in={"KXOSCARACTO-27"})["pairs"][A]["off"])

    def test_a_market_never_moves_to_another_of_kalshis(self):
        one = self.merged({}, 100.0)
        self.w.markets[0]["ticker"] = "KXOSCARACTO-27-Z"
        p = self.merged(one, 200.0)["pairs"][A]
        self.assertEqual((p["ticker"], p["off"]), ("KXOSCARACTO-27-A", "it now looks like KXOSCARACTO-27-Z"))

    def test_a_market_matched_later_leaves_the_others(self):
        one = self.merged({}, 100.0)
        self.w.markets.append(theirs("KXOSCARACTO-27-C", "Cy Dunn"))
        two = self.merged(one, 200.0)
        self.assertEqual((two["pairs"][X]["since"], two["others"]), (200.0, {}))


class TestChild(unittest.TestCase):
    def setUp(self):
        self.root, self.w = tempfile.mkdtemp(), _World()
        self.x = mock.Mock()
        self.x.markets.side_effect = lambda slug, limit: [
            {"slug": s, "question": m["question"], "title": m["title"], "bestBidQuote": {"value": str(m["bid"])},
             "bestAskQuote": {"value": str(m["ask"])}} for s, m in self.w.pm.items() if s in slug]
        self.fill = [event(f"KXFILL-{i}", f"Filler number {i}") for i in range(mm.MIN_EVENTS)]
        pf.write_json(os.path.join(self.root, "match_in.json"), {"slugs": sorted(self.w.pm) + ["gone"]})

    def run_child(self, **kw):
        return mm.child(self.root, self.x, get=lambda path, params: {"markets": self.w.markets},
                        get_all=lambda *a, **k: self.fill + self.w.events, verdict=lambda s: self.w.verdict,
                        reveals=lambda e: self.w.days, **kw)

    def read(self):
        with open(os.path.join(self.root, "pairs.json"), encoding="utf-8") as f:
            return json.load(f)

    def test_one_pass(self):
        said = self.run_child()
        self.assertIn("2 markets fit in 1 events, 2 of them new", said)
        out = self.read()
        self.assertEqual((set(out["pairs"]), out["others"], out["looked"]), ({A, B}, {X: WIN}, ["gone"] + sorted(self.w.pm)))
        self.assertIn("0 of them new", self.run_child())

    def test_a_short_event_list_changes_nothing(self):
        self.run_child()
        before = self.read()
        self.fill = self.fill[:10]
        with self.assertRaises(RuntimeError):
            self.run_child()
        self.assertEqual(self.read(), before)

    def test_an_event_in_keeps_to_the_looser_prices_and_one_let_go_must_qualify_again(self):
        self.run_child()
        for m in self.w.markets:
            m.update(yes_bid_dollars="0.43", yes_ask_dollars="0.44")            # 3c apart
        self.run_child()
        self.assertNotIn("off", self.read()["pairs"][A])
        for m in self.w.markets:
            m.update(yes_bid_dollars="0.49", yes_ask_dollars="0.50")
        self.run_child()
        self.assertIn("alike", self.read()["pairs"][A]["off"])
        for m in self.w.markets:
            m.update(yes_bid_dollars="0.43", yes_ask_dollars="0.44")
        self.run_child()
        self.assertIn("off", self.read()["pairs"][A])

    def test_slugs_are_read_in_parts(self):
        slugs = [f"m-{i}" for i in range(mm.SLUGS_A_READ + 1)]
        mm.read_markets(self.x, slugs)
        self.assertEqual([len(c.kwargs["slug"]) for c in self.x.markets.call_args_list], [mm.SLUGS_A_READ, 1])

    def test_whose_word_on_information_risk(self):
        folder, own = tempfile.mkdtemp(), os.path.join(self.root, "match_verdicts.json")
        import imm_info_risk as ir
        ir.save_verdicts({"KXKEPT": {"verdict": "hold"}, "KXTHEIRS": {"verdict": "hold"}}, os.path.join(folder, "info_risk_verdicts.json"))
        pf.write_json(os.path.join(folder, "info_risk_keep.json"), {"series": {"KXKEPT": {"why": "Jack"}}})
        with mock.patch.object(ir, "verdict_for", side_effect=lambda s, get: {"verdict": "open", "at": 1}) as ask, \
                mock.patch.object(ir, "due", side_effect=lambda v, now: v is None):
            v = mm.Verdicts(folder, own, None)
            self.assertEqual([v("KXKEPT"), v("KXTHEIRS"), v("KXNEW"), v("KXNEW")], ["open", "hold", "open", "open"])
            self.assertEqual(ask.call_count, 1)
            self.assertEqual(mm.Verdicts(folder, own, None)("KXNEW"), "open")
            self.assertEqual(ask.call_count, 1)                                 # kept for the next pass

    def test_the_kalshi_folder_is_never_the_childs_own(self):
        with mock.patch.dict(os.environ, {"IMM_STATUS_DIR": self.root}):
            os.environ.pop("PMIMM_KALSHI_DIR", None)
            self.assertEqual(mm.kalshi_dir(), os.path.join(mm.HERE, "run-logs", "incentive-mm"))
        with mock.patch.dict(os.environ, {"PMIMM_KALSHI_DIR": "k"}):
            self.assertEqual(mm.kalshi_dir(), "k")


if __name__ == "__main__":
    unittest.main()
