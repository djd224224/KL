"""wave_alert.py: one layout for every market-wave alert (Jack 2026-11-08: "X #
of events greenlit or denied, reasoning, 10 names"). No sends, no reads."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import unittest

import wave_alert as wa


def series(s, verdict, events, pool, why=(), n_names=None):
    n = events if n_names is None else n_names
    return {"series": s, "title": s.title(), "category": "Politics", "verdict": verdict, "why": list(why),
            "markets": events, "events": events, "pool_day": pool, "median_settle": "2027-06-01T00:00:00Z",
            "event_list": [{"event": f"{s}-E{i}", "name": f"Will {s} event {i} happen? (Before Jun 1, 2027)",
                            "pool_day": pool / max(n, 1) - i * 0.01, "markets": 1} for i in range(n)]}


DETECT = {"at": "2026-11-08T05:10:00Z", "since": "2026-11-08T04:30:00Z", "programs": 120,
          "series": [series("KXGOOD", "FIT", 8, 400.0), series("KXSOON", "NEAR", 4, 80.0),
                     series("KXONE", "FEW", 1, 186.0, ["1 event(s) lit: a wave needs 5+ in one series"]),
                     series("KXNFLX", "CHECK", 6, 300.0, ["category Sports"]),
                     series("KXRT", "MEMBER", 15, 2000.0, ["member series"])],
          "new_fit_series": ["KXGOOD"], "new_near_series": ["KXSOON"], "new_check_series": ["KXNFLX"]}


class WaveAlertTests(unittest.TestCase):
    def msg(self, outcome, **kw):
        return wa.wave_msg(DETECT, outcome, "w1108-x", kw.get("why_not", ""), kw.get("listed"),
                           kw.get("est_day"), fetch_titles=False)

    def test_live_counts_reasons_and_ten_names(self):
        text, push, subject, body = self.msg("live", listed=12, est_day=40)
        lines = text.splitlines()
        # Jack 2026-12-08 ("why is 'under 5 events' grounds for denial?", then "yes fix both"): a
        # series under 5 events is not a wave, not denied
        self.assertEqual(lines[0], "WAVE w1108-x LIVE: 12 events greenlit, 6 denied, 1 not a wave "
                                   "(12 mkts listed, ~$40/day est)")
        self.assertTrue(lines[1].startswith("Greenlit because: 8 have 5+ events in one series"))
        self.assertIn("4 settle in 1-14d", lines[1])
        self.assertEqual(lines[2], "Denied because: 6 Sports")
        self.assertEqual(lines[3], "Not a wave: 1 under 5 events in their series (the bot's own selection decides these)")
        names = lines[4:]
        self.assertEqual(len(names), 10)
        self.assertTrue(all(n.startswith("+") for n in names))   # 12 greenlit fill all 10
        self.assertTrue(names[0].startswith("+1. KXGOOD event 0 happen?"))   # "Will " dropped
        self.assertNotIn("KXRT", text)                           # member series: not denied
        self.assertTrue(text.isascii())
        self.assertLessEqual(len(text), wa.TEXT_CHARS)
        self.assertEqual(push, lines[0])
        self.assertTrue(subject.startswith("market-wave: WAVE w1108-x LIVE"))
        self.assertIn("ALREADY HANDLED (not counted): KXRT member", body)
        self.assertIn("Denied and not a wave, top names:", body)
        self.assertIn("NOT A WAVE (under 5 events in their series): 1 event in 1 series, $186/day of pools", body)
        self.assertIn("The wave check only auto-lists a series with 5+ events (your 11/08 rule); the bot's own "
                      "selection decides these", body)
        self.assertIn("KXONE (1, $186/day)", body)
        self.assertNotIn("under 5 events in their series", body.split("DENIED")[1].split("NOT A WAVE")[0])
        self.assertIn("(+ greenlit, x denied, - not a wave, richest pools first)", body)

    def test_denied_names_fill_the_ten_when_few_greenlit(self):
        d = dict(DETECT, new_near_series=[], series=[series("KXGOOD", "FIT", 3, 400.0)] + DETECT["series"][2:])
        text, *_ = wa.wave_msg(d, "live", "w", "", None, None, fetch_titles=False)
        names = text.splitlines()[4:]
        self.assertEqual([n[0] for n in names], ["+"] * 3 + ["x"] * 6 + ["-"])   # not a wave last

    def test_not_live_says_why_first(self):
        text, *_ = self.msg("not-live", why_not="shard-0 cash $3.2k < $5k")
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("WAVE w1108-x NOT LIVE: 12 events passed but not quoted, 6 denied, "
                                            "1 not a wave"), lines[0])
        self.assertEqual(lines[1], "Not live because: shard-0 cash $3.2k < $5k")
        self.assertTrue(lines[2].startswith("Passed because: "))

    def test_needs_you_holds_the_check_series(self):
        text, *_ = self.msg("needs-you")
        lines = text.splitlines()
        self.assertEqual(lines[0], "WAVE? Your call: 6 events held for you, 0 greenlit, 0 denied, 1 not a wave")
        self.assertEqual(lines[1], "Held for you because: 6 Sports")
        self.assertEqual(lines[2], "Not a wave: 1 under 5 events in their series (the bot's own selection decides these)")
        self.assertEqual([n[0] for n in lines[3:]], ["?"] * 6 + ["-"])

    def test_names_fold_to_ascii_and_drop_the_date_when_long(self):
        self.assertEqual(wa.text_name("Will New York City’s rent rise?"), "New York City's rent rise?")
        long = "Will Illinois regulate data center energy and water use? (Before May 1, 2027)"
        self.assertEqual(wa.text_name(long), "Illinois regulate data center energy and water use?")

    def test_series_plural(self):
        self.assertEqual(wa.plural(2, "series"), "2 series")
        self.assertEqual(wa.plural(2, "event"), "2 events")

    def test_a_new_shape_needs_you_and_texts(self):
        # Jack 2026-11-14: "for upcoming new shapes, notify me and it's my call so dont default to
        # turning it on e.g. KXYTVIEWSHIGH"
        yt = dict(series("KXYTVIEWSHIGH", "NEW", 16, 1000.0, ["new shape: Entertainment -- no wave has run one"]),
                  category="Entertainment")
        d = dict(DETECT, series=[yt, DETECT["series"][2]], new_fit_series=[], new_near_series=[],
                 new_check_series=["KXYTVIEWSHIGH"], new_shape_series=["KXYTVIEWSHIGH"], new_shape_over_bar=True)
        text, push, subject, body = wa.wave_msg(d, "needs-you", "", "", None, None, fetch_titles=False)
        lines = text.splitlines()
        self.assertEqual(lines[0], "WAVE? Your call, new shape: 16 events held for you (16 mkts, $1,000/day pools), "
                                   "0 greenlit, 0 denied, 1 not a wave")
        self.assertEqual(lines[1], "Held for you because: 16 new shape (Entertainment): no wave has run one")
        self.assertIn(wa.NEW_SHAPE_NOTE, body)
        self.assertTrue(wa.wave_do_text("needs-you", d))
        self.assertFalse(wa.wave_do_text("needs-you", dict(d, new_shape_over_bar=False)))   # other needs-you: email
        self.assertTrue(wa.wave_do_text("live", {}))

    def test_a_new_shape_beside_a_live_wave_is_held_not_denied(self):
        yt = dict(series("KXSHOW", "NEW", 6, 500.0, ["new shape: Entertainment -- no wave has run one"]),
                  category="Entertainment")
        d = dict(DETECT, series=DETECT["series"] + [yt], new_check_series=["KXNFLX", "KXSHOW"])
        text, push, subject, body = wa.wave_msg(d, "live", "w1108-x", "", 12, 40, fetch_titles=False)
        lines = text.splitlines()
        self.assertEqual(lines[0], "WAVE w1108-x LIVE: 12 events greenlit, 6 denied, 1 not a wave "
                                   "(12 mkts listed, ~$40/day est)")
        self.assertIn("Held for you because: 6 new shape (Entertainment): no wave has run one", lines)
        self.assertIn("HELD FOR YOUR CALL: 6 events in 1 series", body)




class PickoffAlertTests(unittest.TestCase):
    """Jack 2026-11-08: "the pickoffs yesterday were unacceptable" -- a pick-off on a
    wave market alerts at once (pvd_waves.py pickoffs)."""
    ROW = {"ticker": "KXHOUSERACE-IN04-28-D", "side": "bid", "contracts": 1273.0, "vwap_c": 40.0, "mark_c": 5.5,
           "adverse_usd": 439.19, "wave": "2028 election wave (pass 4)", "registry": False, "pos_now": 1273,
           "last": "2026-11-08T01:05:00Z"}

    def test_new_pickoffs_text_with_the_numbers(self):
        r = {"at": "2026-11-08T05:10:00Z", "hours": 6, "flagged": [self.ROW], "new": [self.ROW], "acted": [],
             "series_trips": [], "flagged_usd": 439.19, "params": {"min_c": 5, "min_usd": 25}}
        text, push, subject, body, do_text = wa.pickoff_msg(r)
        lines = text.splitlines()
        self.assertEqual(lines[0], "PICK-OFF: 1 wave mkt -$439 new (1 flagged, -$439 in 6h)")
        self.assertIn("our orders out", lines[1])
        self.assertIn("legacy waves", text)
        self.assertIn("x1. KXHOUSERACE-IN04-28-D bought 1,273 @40 filled 8:05 PM ET (4h 05m ago), "
                      "mark 5.5 (-$439)", text)
        self.assertTrue(do_text)
        self.assertTrue(subject.startswith("market-wave pick-off: PICK-OFF"))

    def test_small_ones_email_only(self):
        """Jack 2026-11-20: "lower pick-off watch alert size to $25" (was $100): a $25+
        new pick-off texts; under $25 (a manual --min-usd run) only emails."""
        row = dict(self.ROW, adverse_usd=20.0, contracts=100.0)
        r = {"hours": 6, "flagged": [row], "new": [row], "acted": [], "series_trips": [], "flagged_usd": 20.0}
        self.assertFalse(wa.pickoff_msg(r)[4])
        r["series_trips"] = [{"wave": "w", "series": "KXHOUSERACE", "markets": ["a", "b", "c"]}]
        self.assertTrue(wa.pickoff_msg(r)[4])                       # a series trip always texts

    def test_twenty_five_dollars_texts(self):
        for usd, texts in ((24.99, False), (25.0, True), (40.0, True)):
            row = dict(self.ROW, adverse_usd=usd, contracts=100.0)
            r = {"hours": 6, "flagged": [row], "new": [row], "acted": [], "series_trips": [], "flagged_usd": usd}
            self.assertEqual(wa.pickoff_msg(r)[4], texts, usd)

    def test_old_fill_says_when_it_filled(self):
        """Jack 2026-11-12 "are they delayed?": the 3:08 PM sweep fill alerted at 7:02 PM,
        when its mark first passed the bar. The line says when it filled."""
        row = dict(self.ROW, ticker="KXSENATENOM-TNR-28-GJAC", contracts=250.0, vwap_c=35.0, mark_c=23.5,
                   adverse_usd=28.75, wave="w1111-statenom", registry=True,
                   first="2026-11-12T20:08:53Z", last="2026-11-12T20:08:53Z")
        r = {"at": "2026-11-13T00:02:22Z", "hours": 6, "flagged": [row], "new": [row], "acted": [],
             "series_trips": [], "flagged_usd": 28.75}
        text, _, _, body, _ = wa.pickoff_msg(r)
        want = "KXSENATENOM-TNR-28-GJAC bought 250 @35 filled 3:08 PM ET (3h 53m ago), mark 23.5 (-$29)"
        self.assertIn("x1. " + want, text)
        self.assertIn(want, body)
        self.assertLessEqual(len(text), wa.TEXT_CHARS)

    def test_several_fills_give_the_span_and_minutes(self):
        row = dict(self.ROW, first="2026-11-12T19:08:00Z", last="2026-11-12T19:44:30Z")
        r = {"at": "2026-11-12T20:02:00Z", "hours": 6, "flagged": [row], "new": [row], "acted": [],
             "series_trips": [], "flagged_usd": 439.19}
        self.assertIn("@40 filled 2:08-2:44 PM ET (last 17 min ago), mark", wa.pickoff_msg(r)[0])

    RT = {"ticker": "KXDPRESPRIMARY-28AZ-MKEL", "wave": "w1111-elec2028", "registry": True, "net_usd": -61.2,
          "legs": 2, "contracts": 950.0, "first": "2026-11-19T04:01:00Z", "last": "2026-11-19T05:32:17Z",
          "pos_now": 0.0, "worst": [{"dir": "long", "contracts": 750.0, "open_c": 12.0, "close_c": 5.2, "usd": -51.0},
                                    {"dir": "short", "contracts": 200.0, "open_c": 5.9, "close_c": 11.0, "usd": -10.2}]}

    def test_round_trips_alone(self):
        """Jack 2026-11-20 "Yes, add it": a market's round trips netting $25+ lost in 24 h
        alert on their own, with the closing leg's prices; old pick-offs aren't re-listed."""
        rt = {"hours": 24, "min_usd": 25, "flagged": [self.RT], "new": [self.RT], "flagged_usd": 61.2}
        r = {"at": "2026-11-19T05:45:00Z", "hours": 6, "flagged": [self.ROW], "new": [], "acted": [],
             "series_trips": [], "flagged_usd": 439.19, "roundtrips": rt}
        text, push, subject, body, do_text = wa.pickoff_msg(r)
        lines = text.splitlines()
        self.assertEqual(lines[0], "ROUND TRIPS: 1 wave mkt -$61 new (1 flagged, -$61 in 24h)")
        self.assertIn("opened AND closed again inside 24h", lines[1])
        self.assertIn("your word", lines[1])
        self.assertIn("r1. KXDPRESPRIMARY-28AZ-MKEL net -$61 in 2 closed legs filled 11:01 PM-12:32 AM ET", text)
        self.assertIn("worst bought 750 @12, sold @5.2 (-$51); sold 200 @5.9, bought back @11 (-$10)", text)
        self.assertNotIn("x1.", text)                                  # the old pick-off isn't news
        self.assertIn("turn off <TICKER>", body)
        self.assertTrue(do_text)
        self.assertLessEqual(len(text), wa.TEXT_CHARS)

    def test_round_trips_with_a_pickoff(self):
        rt = {"hours": 24, "min_usd": 25, "flagged": [self.RT], "new": [self.RT], "flagged_usd": 61.2}
        r = {"at": "2026-11-08T05:10:00Z", "hours": 6, "flagged": [self.ROW], "new": [self.ROW], "acted": [],
             "series_trips": [], "flagged_usd": 439.19, "roundtrips": rt}
        text = wa.pickoff_msg(r)[0]
        self.assertTrue(text.startswith("PICK-OFF: 1 wave mkt -$439 new"))
        self.assertIn("\nROUND TRIPS: 1 wave mkt -$61 new (1 flagged, -$61 in 24h); why: positions opened", text)
        self.assertIn("x1. KXHOUSERACE-IN04-28-D", text)
        self.assertIn("r1. KXDPRESPRIMARY-28AZ-MKEL", text)

    def test_small_round_trips_email_only(self):
        row = dict(self.RT, net_usd=-20.0)
        rt = {"hours": 24, "min_usd": 10, "flagged": [row], "new": [row], "flagged_usd": 20.0}
        r = {"hours": 6, "flagged": [], "new": [], "acted": [], "series_trips": [], "flagged_usd": 0, "roundtrips": rt}
        self.assertFalse(wa.pickoff_msg(r)[4])
        r["roundtrips"] = dict(rt, new=[])                             # nothing new, nothing texted
        self.assertFalse(wa.pickoff_msg(r)[4])

    def test_et_clock_summer_and_winter(self):
        from datetime import datetime, timezone
        self.assertEqual(wa.et_clock(datetime(2026, 7, 4, 16, 5, tzinfo=timezone.utc)), "12:05 PM")
        self.assertEqual(wa.et_clock(datetime(2026, 11, 12, 20, 8, tzinfo=timezone.utc)), "3:08 PM")
        self.assertEqual(wa.et_clock(datetime(2026, 11, 13, 0, 2, tzinfo=timezone.utc), ampm=False), "7:02")


class DarkAndRelightWordingTests(unittest.TestCase):
    """Jack 2026-11-11: the relight texts said "247 markets greenlit" for markets
    the old-wave lock kept dark. A relight now says "listed", and a DARK alert
    (pvd_waves.py darkcheck) says what rests nothing, why, and what was done."""

    def test_relight_says_listed_and_promises_the_check(self):
        r = {"listed": 247, "usd_day": 73.0, "programs_before": 5450, "programs_now": 5450, "programs_jump": 0,
             "passes": [{"ts": "05:47Z", "where": "2028", "taken": 247, "new": 9, "relit": 238, "extended": 0,
                         "usd_day": 73.0, "skipped": {"under bar": 548}}]}
        text = wa.relight_msg(r)[0]
        self.assertNotIn("greenlit", text)
        self.assertTrue(text.splitlines()[0].startswith("RELIGHT: 247 markets listed (~$73/day), 548 mkts denied"),
                        text)
        self.assertIn("a DARK alert follows if they rest nothing", text)

    def test_the_denials_say_why_in_words(self):
        # Jack 2026-11-18, "why denied" of "RELIGHT: 16 events (125 mkts) listed, 211 mkts denied
        # (~$84/day) ... Denied because: 211 under bar", then "reword the alert": the $/day is
        # the listed markets', and "under bar" says what bar, at what size, and why it matters
        fx = {"ts": "2026-11-18 19:18:39Z", "where": "waves task / wave w1113-fxmetals main", "taken": 125,
              "new": 125, "relit": 0, "extended": 0, "usd_day": 84.0, "bar": 1.10,
              "skipped": {"no book": 0, "no quotable side": 0, "under bar": 211}}
        r = {"listed": 125, "usd_day": 84.0, "programs_before": 6343, "programs_now": 6348, "programs_jump": 5,
             "passes": [fx]}
        lines = wa.relight_msg(r)[0].splitlines()
        self.assertEqual(lines[0], "RELIGHT: 125 markets listed (~$84/day), 211 mkts denied")
        self.assertEqual(lines[1], "Listed because: their share of the pool projects over the $1.10 bar by the "
                                   "period end (new 125, relit 0, extended 0)")
        den = [ln for ln in lines if ln.startswith("Denied because: ")]
        # Jack 2026-12-08: "is that based on previous resting size?" -- no: the most the wave would
        # list them at, over the hours LEFT in their period
        self.assertEqual(den, ["Denied because: 211 under the $1.10 bar: their share of the pool at the most the "
                               "wave would list them at projects under $1.10 in the hours left in their period "
                               "(Kalshi pays nothing under $1 a market per period)"])
        # with the size-up (Jack: "1.5-3x the size"), and a second wave without it in the window
        sized = dict(fx, ts="2026-11-18 20:02:29Z", taken=201, new=201, usd_day=76.0, sized=189, bank_max=300,
                     sized_cap=2.0, skipped={"no book": 2, "no quotable side": 0, "under bar": 1})
        other = {"ts": "2026-11-18 20:03:00Z", "where": "waves task / wave w1111-elec2028 main", "taken": 1,
                 "new": 0, "relit": 1, "extended": 0, "usd_day": 2.0, "skipped": {"under bar": 3}}
        lines = wa.relight_msg(dict(r, listed=202, usd_day=78.0, passes=[sized, other]))[0].splitlines()
        self.assertTrue(lines[1].endswith("; 189 of them only sized up, to at most 2x the wave's bank size"), lines[1])
        den = [ln for ln in lines if ln.startswith("Denied because: ")][0]
        self.assertEqual(den, "Denied because: 3 under the $1.10 bar: their share of the pool at the most the wave "
                              "would list them at projects under $1.10 in the hours left in their period (Kalshi "
                              "pays nothing under $1 a market per period); 1 under the $1.10 bar: their share of the "
                              "pool even sized up to 2x the wave's bank size (300 a side, cheap tiers on top) "
                              "projects under $1.10 in the hours left in their period (Kalshi pays nothing under $1 "
                              "a market per period); 2 with no book to judge (an empty side, or no book read)")

    def test_markets_held_over_budget_are_said(self):
        # Jack 2026-12-02: "Yes, both", after "why didnt i get email for relight of the upcoming US elections markets?": 11/25 05:07Z said "162 mkts listed, 0 mkts denied" with 94 held
        p = {"ts": "2026-11-25 05:02:23Z", "where": "waves task / wave w1111-elec2028 main", "taken": 162,
             "new": 0, "relit": 162, "extended": 0, "usd_day": 195.0, "bar": 1.10, "over_budget": 94,
             "budget": 400000.0, "skipped": {"no book": 0, "no quotable side": 0, "under bar": 0}}
        r = {"listed": 162, "usd_day": 195.0, "programs_before": 5651, "programs_now": 5853, "programs_jump": 202,
             "passes": [p], "held": {"waves task / wave w1111-elec2028 main": 94}}
        text, push, subject, body, big = wa.relight_msg(r)
        lines = text.splitlines()
        self.assertEqual(lines[0], "RELIGHT: 162 markets listed (~$195/day), 0 mkts denied, 94 held over budget")
        held = [ln for ln in body.splitlines() if ln.startswith("Held because: ")]
        self.assertEqual(held, ["Held because: over the scan budget ($400,000) -- the scan takes the best ROI first "
                                "and stops at it; the rest wait for room (an ending period frees it, or raise it: "
                                "pvd_waves.py set NAME budget N). Held by wave: w1111-elec2028 94"])
        # (12/09) the text says it short, so the held names fit in its 900 chars
        self.assertIn("Held because: over the scan budget ($400,000): w1111-elec2028 94", lines)
        self.assertTrue(big)
        # nothing listed, all held: still an alert, and it says why
        r2 = dict(r, listed=0, usd_day=0.0, passes=[dict(p, taken=0, relit=0, usd_day=0.0)],
                  held={"waves task / wave w1111-elec2028 main": 255})
        text, push, subject, body, big = wa.relight_msg(r2)
        # (12/09) with no left-out file naming them, nothing tells whether their period just started:
        # neither RELIGHT nor MID-PERIOD (HeldByNameTests has both)
        self.assertEqual(text.splitlines()[0], "HELD: 255 mkts over budget, none listed: the scan budget is used up")
        self.assertTrue(big)
        self.assertNotIn("held", wa.relight_msg(dict(r, held={}))[0].splitlines()[0])

    def test_a_big_relight_names_its_wave_and_texts(self):
        # Jack 2026-11-18: "i didnt get an email and text confirming the relight" -- the
        # 05:00Z w1111-elec2028 relight (976 mkts) read as "4 markets listed", no text
        r = {"since": "", "until": "", "listed": 977, "usd_day": 602.0, "programs_before": 5905,
             "programs_now": 5869, "programs_jump": 0, "passes": [
                 {"ts": "2026-11-18 05:07:10Z", "where": "waves task / wave w1111-elec2028 main", "taken": 975,
                  "new": 0, "relit": 975, "extended": 0, "usd_day": 600.0, "skipped": {"under bar": 1}},
                 {"ts": "2026-11-18 05:07:43Z", "where": "waves task / wave w1111-pol main", "taken": 1,
                  "new": 0, "relit": 1, "extended": 0, "usd_day": 2.0},
                 {"ts": "2026-11-18 05:15:35Z", "where": "waves task / wave w1111-elec2028 main", "taken": 1,
                  "new": 0, "relit": 1, "extended": 0, "usd_day": 0.0}]}
        text, push, subject, body, big = wa.relight_msg(r)
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("RELIGHT: 977 markets listed"), text)
        self.assertEqual(lines[1], "Listed because: their share of the pool projects over the $1.10 bar by the "
                                   "period end (new 0, relit 977, extended 0)")
        self.assertEqual(lines[2], "By wave: w1111-elec2028 976, w1111-pol 1")
        self.assertTrue(big)
        # a pass whose summary line was lost (relight_watch's WROTE fallback) says so
        r2 = dict(r, passes=[dict(r["passes"][0], relit=0, unsplit=975)])
        self.assertIn("relit 0, extended 0, split unknown 975)", wa.relight_msg(r2)[0])
        self.assertIn("split unknown 975", wa.relight_msg(r2)[3])

    def test_relight_names_count_the_windows_first_minute(self):
        # entries are stamped with the pass's START minute ("scan 2026-11-18T05:00Z"), and a
        # check whose window opens in that minute must still name them
        import json
        import os
        import sys
        import tempfile
        from unittest import mock
        tmp = tempfile.mkdtemp(prefix="wa-relight-")
        lst = os.path.join(tmp, "pvd.json")
        with open(lst, "w", encoding="utf-8") as fh:
            json.dump({"markets": {
                "KXDPRESPRIMARY-28NH-PBUT": {"added": "scan 2026-11-18T05:00Z (relit; ROI 0.4%/day)"},
                "KXDPRESPRIMARY-28NH-JOSS": {"added": "scan 2026-11-18T05:00Z (relit; ROI 0.3%/day)"},
                "KXOLD-26NOV16-X": {"added": "scan 2026-11-18T04:45Z (relit; ROI 0.3%/day)"},
                "KXLATER-26NOV-X": {"added": "scan 2026-11-18T05:30Z (new; ROI 0.3%/day)"}}}, fh)
        fake = mock.MagicMock()
        fake.kalshi_get.return_value = {"markets": []}
        with mock.patch.object(wa, "LIST", lst), mock.patch.object(wa, "event_titles", lambda evs: {}), \
                mock.patch.dict(sys.modules, {"kalshi_reads": fake}):
            got = wa.relight_names({"since": "2026-11-18 05:00:24Z", "until": "2026-11-18 05:15:36Z"})
        self.assertEqual([(g["event"], g["markets"]) for g in got], [("KXDPRESPRIMARY-28NH", 2)])

    def test_a_program_jump_that_is_a_new_wave_says_so(self):
        # 2026-11-11 16:22Z: "RELIGHT: programs 5513 -> 6316 (+803), 0 listed" -- the
        # jump was w1111-statenom, listed (654 mkts) by the 24/7 wave check at 16:08Z
        r = {"listed": 0, "usd_day": 0, "programs_before": 5513, "programs_now": 6316, "programs_jump": 803,
             "passes": [], "new_waves": [{"name": "w1111-statenom", "added": "2026-11-11T16:08:15Z",
                                          "series": ["KXGOVNOM", "KXSENATENOM"], "markets": 654,
                                          "usd_day": 2096.0, "note": "auto: 803 new programs"}]}
        text, push, subject, body, big = wa.relight_msg(r)
        self.assertEqual(text.splitlines()[0], "RELIGHT: programs 5513 -> 6316 (+803) = new wave w1111-statenom, "
                                               "654 mkts listed (~$2,096/day)")
        self.assertNotIn("0 listed", text)
        self.assertIn("added 16:08Z by the 24/7 wave check, its own WAVE alert sent", text)
        self.assertIn("a DARK alert follows if they rest nothing", text)
        self.assertFalse(big)
        # a big jump the check added: its WAVE alert texted already -- no second text
        self.assertFalse(wa.relight_msg(dict(r, programs_jump=1500))[4])
        # a hand-added wave says so, and a big jump still texts
        hand = dict(r, programs_jump=1500, new_waves=[dict(r["new_waves"][0], note="hand (Jack)")])
        self.assertIn("by hand (/market-wave)", wa.relight_msg(hand)[0])
        self.assertTrue(wa.relight_msg(hand)[4])
        # no new wave: say who looks next instead of a bare "0 listed"
        bare = dict(r, new_waves=[])
        self.assertEqual(wa.relight_msg(bare)[0].splitlines()[0],
                         "RELIGHT: programs 5513 -> 6316 (+803), none listed by the relight tasks: the wave "
                         "check judges new series next (a WAVE alert follows if they fit)")

    def test_dark_alert(self):
        rows = [{"ticker": f"KXHOUSERACE-X{i}-28-D", "series": "KXHOUSERACE", "wave": "w1111-w28", "kind": "lock",
                 "reason": "old-wave lock: listed before the 11/08 UNWIND_ONLY_WAVES switch", "pos": 0.0,
                 "listed_at": "2026-11-11T05:20Z"} for i in range(12)]
        rows.append({"ticker": "KXPRESSTATE-GA-28-R", "series": "KXPRESSTATE", "wave": "w1111-elec2028",
                     "kind": "bot", "reason": "the bot's depth gate", "pos": 0.0, "listed_at": None})
        r = {"listed": 900, "checked": 880, "two_sided": 860, "one_sided": 7, "dark": 13, "dark_rows": rows,
             "one_rows": [], "new": rows, "alert": True,
             "acted": [{"action": "retuned", "wave": "w1111-w28", "series": ["KXHOUSERACE"], "markets": 12, "rc": 0}]}
        text, push, subject, body, do_text = wa.dark_msg(r)
        lines = text.splitlines()
        self.assertEqual(lines[0], "DARK: 13 listed mkts still rest nothing under the old-wave lock after "
                                   "the auto-fix (860 of 880 checked are two-sided)")
        self.assertTrue(wa.dark_msg(dict(r, wave_wide=True))[0].startswith(
            "DARK, WAVE-WIDE: 13 listed mkts rest nothing on Kalshi at two checks in a row"))
        self.assertTrue(lines[1].startswith("Why: 12 old-wave lock"), lines[1])
        self.assertEqual(lines[2], "Did: retuned w1111-w28 (KXHOUSERACE, 12 mkts)")
        self.assertIn("1 dark for the bot's own reasons", text)
        self.assertEqual(sum(1 for ln in lines if ln.startswith("x")), 10)
        self.assertIn("(+3 more)", text)
        self.assertTrue(do_text)
        self.assertTrue(subject.startswith("market-wave dark: DARK: 13 listed mkts still"))
        self.assertIn("NEW KXPRESSTATE-GA-28-R", body)
        # without --act the lock case says it needs you
        r2 = dict(r, acted=[])
        self.assertIn("Did: nothing (darkcheck ran without --act): needs you", wa.dark_msg(r2)[0])
        self.assertFalse(wa.dark_msg(dict(r, alert=False))[4])
        # 12/08: wave-wide darkness that outlived a breaker hold or Kalshi's pause says so
        ww = wa.dark_msg(dict(r, wave_wide=True, after_hold=11))[0]
        self.assertIn("11 were under a breaker hold or Kalshi's pause at the last check and are still "
                      "dark after it ended", ww)
        self.assertNotIn("breaker hold", wa.dark_msg(dict(r, after_hold=11))[0])   # the lock text: not
        # 12/26: one email an episode. A lock alert inside one already emailed reads as a lock alert...
        ep = {"since": "2026-12-26T02:16:00Z", "email": False, "again": True}
        self.assertTrue(wa.dark_msg(dict(r, wave_wide=True, episode=ep))[0].startswith("DARK: 13 listed mkts still"))
        # ...and a second email in one says what it adds to
        again = wa.dark_msg(dict(r, wave_wide=True, episode=dict(ep, email=True)))[0]
        self.assertTrue(again.startswith("DARK, WAVE-WIDE: 13 listed mkts"))
        self.assertIn("On top of the markets already emailed since 2026-12-26T02:16:00Z", again)
        self.assertNotIn("On top of", wa.dark_msg(dict(r, wave_wide=True, episode=dict(ep, email=True, again=False)))[0])
        # the markets our own bid limit prices out are counted apart
        lim = dict(r, wave_wide=True, dark_rows=rows + [dict(rows[0], kind="limit", reason="our own bid limit")] * 3)
        self.assertIn("Not counted: 3 listed bid-only where our own bid limit is under the book's best bid",
                      wa.dark_msg(lim)[0])
        self.assertNotIn("Not counted", text)


class BaitDigestTests(unittest.TestCase):
    """P5 (Jack 2026-12-06: "build p5 and 7"): bait notices go to the 7am digest's one
    line, not an email each; BAIT_ALERTS_EMAIL=1 restores the email."""

    def setUp(self):
        import json
        import os
        import tempfile
        self.json, self.os = json, os
        self.dir = tempfile.mkdtemp(prefix="bait_digest_")
        self.digest = os.path.join(self.dir, "bait_digest.jsonl")
        self.bait = os.path.join(self.dir, "bait_watch_last.json")
        items = [{"kind": "flash", "level": "email", "ts": "2026-12-06 20:00:00", "ticker": "KXA-1",
                  "side": "bid", "times": 3, "first": "2026-12-06 19:10:00", "wave": "w1",
                  "key": "flash|KXA-1|bid"},
                 {"kind": "swept 3x", "level": "text", "ts": "2026-12-06 20:05:00", "ticker": "KXB-2",
                  "side": "ask", "px": 41.0, "n": 300.0, "event": "KXB", "pulled": 4, "hold_min": 60,
                  "trip": 3, "wave": "w1", "key": "sweep|KXB|2026-12-06 20:05:00"}]
        with open(self.bait, "w", encoding="utf-8") as f:
            json.dump({"new": items, "items": items, "text": True}, f)
        self._old = (wa.BAIT_DIGEST, wa.send, os.environ.pop("BAIT_ALERTS_EMAIL", None))
        wa.BAIT_DIGEST = self.digest
        self.sent = []
        wa.send = lambda *a, **k: self.sent.append(a) or 0

    def tearDown(self):
        wa.BAIT_DIGEST, wa.send, env = self._old
        if env is None:
            self.os.environ.pop("BAIT_ALERTS_EMAIL", None)
        else:
            self.os.environ["BAIT_ALERTS_EMAIL"] = env

    def _main(self, *extra):
        import contextlib
        import io
        import sys
        old = sys.argv
        sys.argv = ["wave_alert.py", "bait", "--bait", self.bait, *extra]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                return wa.main()
        finally:
            sys.argv = old

    def _rows(self):
        with open(self.digest, encoding="utf-8") as f:
            return [self.json.loads(x) for x in f]

    def test_send_keeps_the_signs_for_the_digest_and_sends_nothing(self):
        self.assertEqual(self._main("--send"), 0)
        self.assertEqual(self.sent, [])                      # no email, no text -- the swept 3x too
        rows = self._rows()
        self.assertEqual([r["kind"] for r in rows], ["flash", "swept 3x"])
        self.assertTrue(all("at" in r and "key" not in r for r in rows))

    def test_without_send_nothing_is_kept(self):
        self.assertEqual(self._main(), 0)
        self.assertFalse(self.os.path.exists(self.digest))

    def test_bait_alerts_email_sends_as_before(self):
        self.os.environ["BAIT_ALERTS_EMAIL"] = "1"
        self._main("--send")
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.sent[0][3])                     # the swept 3x still texts
        self.assertFalse(self.os.path.exists(self.digest))

    def test_the_digest_keeps_30_days(self):
        from datetime import datetime, timezone
        with open(self.digest, "w", encoding="utf-8") as f:
            f.write(self.json.dumps({"kind": "flash", "at": "2026-10-01T00:00:00Z"}) + "\n")
            f.write(self.json.dumps({"kind": "flash", "at": "2026-12-01T00:00:00Z"}) + "\n")
            f.write("not json\n")
        n = wa.record_bait_digest({"new": [{"kind": "flash", "key": "k"}]}, self.digest,
                                  now=datetime(2026, 12, 6, 21, 0, tzinfo=timezone.utc))
        self.assertEqual(n, 1)
        self.assertEqual([r["at"] for r in self._rows()], ["2026-12-01T00:00:00Z", "2026-12-06T21:00:00Z"])


class HtmlPartTests(unittest.TestCase):
    """Jack 2026-12-07: "format this email better", of the WAVE? and RELIGHT
    emails: each now carries an HTML part (alert_html); the text is unchanged."""

    IR = 'info-risk gate: a pick for a post ("Coaches Out"): one person or office decides it, when it chooses'

    def test_the_wave_page_tables_the_held_and_the_denied(self):
        d = dict(DETECT, series=DETECT["series"] + [series("KXCOACH", "CHECK", 1, 486.0, [self.IR])],
                 new_check_series=["KXNFLX", "KXCOACH"])
        plain = wa.wave_msg(d, "needs-you", "", "", None, None, fetch_titles=False)
        text, push, subject, body, page = wa.wave_msg(d, "needs-you", "", "", None, None, fetch_titles=False,
                                                      want_html=True)
        self.assertEqual((text, push, subject, body), plain)          # the text part is as it was
        self.assertIn("Your call: 7 events held for you", page)
        self.assertIn("checked 12:10 AM ET for programs since 11:30 PM ET: 120 new programs", page)
        start = page.index("Held for your call")
        held = page[start:page.index(">Not a wave", start)]            # up to the Not a wave heading (a tile says it too)
        self.assertLess(held.index("KXCOACH"), held.index("KXNFLX"))   # richest pool first
        self.assertIn("Info-risk: Pick for a post", held)                # the long sentence, folded
        self.assertIn("&ldquo;Coaches Out&rdquo;", held)
        self.assertNotIn("one person or office decides it, when it chooses</td>", held)
        self.assertIn("white-space:nowrap", held)                        # the settle dates stay on a line
        nw = page[page.index(">Not a wave: under 5 events in their series"):]   # not denied: its own section
        self.assertIn("KXONE (1, $186", nw)
        self.assertIn("the bot&#x27;s own selection decides these", nw.replace("&#39;", "&#x27;"))
        self.assertNotIn(">Denied <span", page)                           # no denied series: no Denied section
        self.assertIn("Already handled", page)
        self.assertIn(wa.TUNE_NOTE, page)
        for outcome in ("live", "not-live", "error"):
            pg = wa.wave_msg(DETECT, outcome, "w1108-x", "no cash", 12, 40.0, fetch_titles=False, want_html=True)[4]
            self.assertTrue(pg.startswith("<div"), outcome)
        self.assertIn("is live: 12 events greenlit", wa.wave_msg(DETECT, "live", "w1108-x", "", 12, 40.0,
                                                                 fetch_titles=False, want_html=True)[4])
        self.assertEqual(wa.why_cell("under 5 events in their series"), "Under 5 events in their series")

    def test_the_relight_page_says_why_in_rows_not_a_dict(self):
        fx = {"ts": "2026-12-07 00:01:14Z", "where": "waves task / wave w1111-elec2028 main", "taken": 14,
              "new": 0, "relit": 14, "extended": 0, "usd_day": 4.0, "bar": 1.10,
              "skipped": {"no book": 1, "no quotable side": 0, "under bar": 44}}
        r = {"listed": 14, "usd_day": 4.0, "programs_before": 7000, "programs_now": 7000, "programs_jump": 0,
             "passes": [fx]}
        plain = wa.relight_msg(r)
        out = wa.relight_msg(r, want_html=True)
        self.assertEqual(out[:5], plain)
        page = out[5]
        self.assertIn("Relit 14 markets, ~$4/day", page)
        self.assertIn("Under the $1.10 bar", page)
        self.assertIn("Their share of the pool at the most the wave would list them at projects under $1.10 in the "
                      "hours left in their period", page)
        self.assertIn("No book to judge", page)
        self.assertIn("An empty side, or no book read", page)
        self.assertIn("w1111-elec2028", page)
        self.assertIn("no book 1, under bar 44", page)                  # the pass's skips, in words
        self.assertNotIn("{'", page)
        self.assertNotIn("No quotable side", page)                      # a zero count is no row
        # over budget, and a jump with nothing listed
        held = wa.relight_msg(dict(r, listed=0, held={"waves task / wave w1111-elec2028 main": 94}),
                              want_html=True)[5]
        self.assertIn("94 markets held over the scan budget, none listed", held)
        self.assertIn("pvd_waves.py set NAME budget N", held)

    def test_send_hands_the_page_to_the_mailer_and_removes_it(self):
        import os
        import tempfile
        from unittest import mock
        seen = []

        def run(args, **kw):
            seen.append(list(args))
            if len(args) > 4:
                with open(args[4], encoding="utf-8") as fh:
                    seen.append(fh.read())

            class P:
                returncode, stdout, stderr = 0, "alert sent", ""
            return P()
        d = tempfile.mkdtemp()
        with mock.patch.object(wa, "ALERTS_LOG", os.path.join(d, "alerts.jsonl")),                 mock.patch.object(wa.subprocess, "run", run):
            self.assertEqual(wa.send("t", "subj", "body", False, html="<div>page</div>"), 0)
            self.assertEqual(wa.send("t", "subj", "body", False), 0)
        self.assertTrue(seen[0][1].endswith("send_alert_email.py"))
        self.assertEqual(seen[0][2:4], ["subj", "body"])
        self.assertEqual(seen[1], "<div>page</div>")
        self.assertFalse(os.path.exists(seen[0][4]))                    # the page file is gone
        self.assertEqual(len(seen[2]), 4)                               # no page: subject + body only

    def test_the_mailer_never_mails_a_flag_as_its_subject(self):
        # 12/06 22:27Z: "send_alert_email.py --help" emailed a "--help" subject, no body
        import io
        import os
        import sys
        from unittest import mock
        import send_alert_email as sae
        env = {"ALERT_EMAIL_FROM": "a@example.com", "ALERT_EMAIL_PASSWORD": "x"}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(sae.smtplib, "SMTP_SSL") as smtp, \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            for argv in (["send_alert_email.py", "--help"], ["send_alert_email.py", "-h"]):
                with mock.patch.object(sys, "argv", argv):
                    sae.main()
            self.assertIn("usage: send_alert_email.py SUBJECT", out.getvalue())
            for argv in (["send_alert_email.py", "--subject", "x"], ["send_alert_email.py"]):
                with mock.patch.object(sys, "argv", argv), self.assertRaises(SystemExit) as cm:
                    sae.main()
                self.assertIn("usage:", str(cm.exception.code))
            smtp.assert_not_called()
            # a subject that only starts with a dash still sends
            with mock.patch.object(sys, "argv", ["send_alert_email.py", "-$4.18 saved", "b"]):
                sae.main()
            self.assertEqual(smtp.call_count, 1)

    def test_the_mailer_sends_plain_or_plain_and_html(self):
        import send_alert_email as sae
        m = sae.build("s", "plain body")
        self.assertEqual((m.get_content_type(), m["Subject"]), ("text/plain", "s"))
        m = sae.build("s", "plain body", "<div>page</div>")
        self.assertEqual(m.get_content_type(), "multipart/alternative")
        self.assertEqual([p.get_content_type() for p in m.get_payload()], ["text/plain", "text/html"])


class LeftOutByNameTests(unittest.TestCase):
    """Jack 2026-12-08, of "RELIGHT: 1 event (2 mkts) listed (~$1/day), 43 mkts denied": "which 43
    denied? says 42 under the bar...is that based on previous resting size? whats needed to get it
    over the bar?", then "yes fix both. and why do i get a new relight email if they've been lit for
    a while already?" The alert names the denied (the scan's left-out file), judges them at the most
    the wave would list them at over the hours LEFT, leaves a market off on purpose out of the count,
    and heads a mid-period listing as one."""

    W = "waves task / wave w1111-elec2028 main"

    @staticmethod
    def ub(t, proj, usd, clears_usd):
        return {"t": t, "ev": t.rsplit("-", 1)[0], "why": "under bar", "book": "3/4", "hrs": 63.7,
                "end": "2026-12-11T05:00:00Z", "ahead": {"bid": 20000, "ask": 5000},
                "tried": {"bid": 300, "ask": 300, "usd": usd, "proj": proj},
                "clears": ({"x": 2.5, "bid": 700, "ask": 700, "usd": clears_usd, "proj": 1.12} if clears_usd
                           else {"x": None, "proj": 0.4})}

    def relight(self, with_file=True):
        recs = [self.ub("KXDPRESPRIMARY-28NY-MKEL", 1.08, 1500, 1640),
                self.ub("KXDPRESPRIMARY-28LA-JTAL", 0.92, 1200, 2100),
                self.ub("KXRPRESPRIMARY-28IA-NHAL", 0.31, 900, None),
                {"t": "KXJEFFRIESFIRST-27", "why": "off on purpose", "book": "1/2"},
                {"t": "KXDPRESPRIMARY-28SC-MOBA", "why": "no book", "book": None}]
        sk = {"no book": 1, "under bar": 3, "off on purpose": 1}
        r = {"since": "2026-12-08 13:10:00Z", "until": "2026-12-08 13:21:00Z", "listed": 2, "usd_day": 1.0,
             "programs_before": 7000, "programs_now": 7000, "programs_jump": 0,
             "passes": [{"ts": "2026-12-08 13:17:40Z", "where": self.W, "taken": 2, "new": 0, "relit": 2,
                         "extended": 0, "usd_day": 1.0, "bar": 1.10, "skipped": dict(sk)}]}
        if with_file:
            r["left_out"] = {self.W: {"at": "2026-12-08T13:17:30Z", "bar": 1.1, "skipped": dict(sk),
                                      "markets": recs}}
        return r

    EV = [{"event": "KXDPRESPRIMARY-28CO", "name": "Colorado Democratic primary", "markets": 2, "late": 2,
           "since": wa._iso("2026-12-04T05:00:00Z"), "stop": wa._iso("2026-12-11T05:00:00Z")}]

    def msg(self, r, ev=None, **kw):
        from unittest import mock
        with mock.patch.object(wa, "relight_names", return_value=self.EV if ev is None else ev):
            return wa.relight_msg(r, **kw)

    def test_a_mid_period_listing_says_so_and_names_the_denied(self):
        text, push, subject, body, big, page = self.msg(self.relight(), want_html=True)
        lines = text.splitlines()
        self.assertEqual(lines[0], "MID-PERIOD LISTING: 1 event (2 mkts) cleared the bar (~$1/day), 4 mkts still denied")
        self.assertIn("Not a new period: their programs have run since Fri 12/04 12:00 AM ET (to Fri 12/11 12:00 AM "
                      "ET). A market left off the list is judged again every 15 min; these cleared the bar on this "
                      "pass", lines)
        # the text keeps the short reason; the email says the size, the hours left and what clears
        self.assertIn("Denied because: 3 under the $1.10 bar: their share of the pool at the most the wave would list "
                      "them at projects under $1.10 in the hours left in their period (Kalshi pays nothing under $1 a "
                      "market per period); 1 with no book to judge (an empty side, or no book read)", lines)
        self.assertIn("at the most the wave would list each at now ($900-$1,500 of orders at the touch, its size-ups "
                      "and $ ceiling included; not what it rested before) they project $0.31-$1.08 in the 64 h left "
                      "in their period (it ends Fri 12/11 12:00 AM ET)", body)
        self.assertIn("Clearing it would take $1,640-$2,100 of orders each (1,400 contracts), $3,740 in all for the 2 "
                      "that can; 1 can't clear it at any size", body)
        self.assertIn("DENIED, BY NAME (4; judged again every pass, closest to the bar first)", body)
        self.assertIn("  x KXDPRESPRIMARY-28NY-MKEL  book 3/4, both sides, 25k ahead: $1.08 at $1,500 (600) in 64 h; "
                      "clears at $1,640 (1,400)", body)
        self.assertIn("no size clears it (tops out at $0.40)", body)
        self.assertIn("  x KXDPRESPRIMARY-28SC-MOBA  no book to judge: no book read", body)
        self.assertEqual(wa.left_line({"t": "KXA-1", "why": "no book", "book": "-x1"}),
                         "KXA-1  no book to judge: an empty side (book -x1)")
        # off on purpose: named, not counted as denied
        self.assertIn("Not counted: 1 off on purpose (the wave's own caps rest nothing on them): KXJEFFRIESFIRST-27",
                      lines)
        self.assertNotIn("KXJEFFRIESFIRST-27", body.split("DENIED, BY NAME")[1].split("NOT COUNTED")[0])
        # the text (sent only for a big relight) names the closest when it has room: the email always does
        self.assertEqual(wa.left_short(self.ub("KXDPRESPRIMARY-28NY-MKEL", 1.08, 1500, 1640)),
                         "KXDPRESPRIMARY-28NY-MKEL: $1.08 at $1,500, clears $1,640")
        self.assertEqual(wa.left_short(self.ub("KXRPRESPRIMARY-28IA-NHAL", 0.31, 900, None)),
                         "KXRPRESPRIMARY-28IA-NHAL: $0.31 at $900, no size clears")
        self.assertTrue(text.isascii())
        self.assertLessEqual(len(text), wa.TEXT_CHARS)
        self.assertEqual(push, lines[0])
        self.assertFalse(big)
        self.assertIn("Listed mid-period: 2 markets in 1 event, ~$1/day", page)
        self.assertIn("Denied, by market", page)
        self.assertIn("KXRPRESPRIMARY-28IA-NHAL", page)
        self.assertIn("Not counted, off on purpose", page)

    def test_a_new_period_listing_is_still_a_relight(self):
        ev = [dict(self.EV[0], late=0, since=None, stop=None)]
        text = self.msg(self.relight(), ev=ev)[0]
        self.assertTrue(text.startswith("RELIGHT: 1 event (2 mkts) listed (~$1/day), 4 mkts denied"), text)
        self.assertNotIn("Not a new period", text)
        mixed = [dict(self.EV[0], late=1)]
        self.assertIn("1 of them listed mid-period: their programs have run since", self.msg(self.relight(), ev=mixed)[0])

    def test_without_a_left_out_file_the_log_counts_still_count(self):
        # a wave whose scan wrote no file (or a stale one): the pass's own counts, off on purpose aside
        text, push, subject, body, big = self.msg(self.relight(with_file=False))
        self.assertTrue(text.startswith("MID-PERIOD LISTING: 1 event (2 mkts) cleared the bar (~$1/day), 4 mkts "
                                        "still denied"), text)
        self.assertIn("Not counted: 1 off on purpose (the wave's own caps rest nothing on them)", text)
        self.assertNotIn("DENIED, BY NAME", body)

    def test_relight_names_marks_a_listing_an_hour_into_its_period_as_late(self):
        import sys
        import types
        from unittest import mock
        doc = {"markets": {
            "KXDPRESPRIMARY-28CO-RWAR": {"added": "scan 2026-12-08T13:15Z (relit)", "period_start": "2026-12-04T05:00:00Z",
                                         "stop": "2026-12-11T05:00:00Z"},
            "KXDPRESPRIMARY-28CO-KHAR": {"added": "scan 2026-12-08T13:15Z (relit)", "period_start": "2026-12-04T05:00:00Z",
                                         "stop": "2026-12-11T05:00:00Z"},
            "KXDPRESPRIMARY-28NV-PBUT": {"added": "scan 2026-12-08T13:15Z (relit)", "period_start": "2026-12-08T13:00:00Z"},
            "KXDPRESPRIMARY-28NV-OLD": {"added": "scan 2026-12-07T05:00Z (relit)", "period_start": "2026-12-04T05:00:00Z"}}}
        fake = types.ModuleType("kalshi_reads")
        fake.kalshi_get = lambda *a, **k: {"markets": []}
        with mock.patch.object(wa, "load", return_value=doc), mock.patch.object(wa, "event_titles", return_value={}), \
                mock.patch.dict(sys.modules, {"kalshi_reads": fake}):
            evs = wa.relight_names({"since": "2026-12-08 13:10:00Z", "until": "2026-12-08 13:21:00Z"})
        by = {e["event"]: e for e in evs}
        self.assertEqual(set(by), {"KXDPRESPRIMARY-28CO", "KXDPRESPRIMARY-28NV"})   # the 12/07 one is out of the window
        self.assertEqual((by["KXDPRESPRIMARY-28CO"]["markets"], by["KXDPRESPRIMARY-28CO"]["late"]), (2, 2))
        self.assertEqual(by["KXDPRESPRIMARY-28CO"]["since"], wa._iso("2026-12-04T05:00:00Z"))
        self.assertEqual(by["KXDPRESPRIMARY-28CO"]["stop"], wa._iso("2026-12-11T05:00:00Z"))
        self.assertEqual(by["KXDPRESPRIMARY-28NV"]["late"], 0)                     # 15 min in: its period's start

    def test_the_under_bar_reason_says_hours_left_not_the_last_size(self):
        self.assertEqual(wa.deny_reason_text("under bar", 42, 1.10),
                         "42 under the $1.10 bar: their share of the pool at the most the wave would list them at "
                         "projects under $1.10 in the hours left in their period (Kalshi pays nothing under $1 a "
                         "market per period)")
        self.assertEqual(wa.deny_reason_text("off on purpose", 1, 1.10),
                         "1 off on purpose (the wave's own caps rest nothing on them; not counted as denied)")


class HeldByNameTests(unittest.TestCase):
    """Jack 2026-12-09, of "RELIGHT: 50 events (242 mkts) listed (~$293/day), 13 mkts denied, 2 held over
    budget": "why 15 not quoting", then "yes fix both" (name the held markets; stop heading a held-only
    pass that is not a new period RELIGHT -- 06:46Z: "RELIGHT: 4 mkts held over budget, none listed")."""

    W = "waves task / wave w1111-elec2028 main"

    @staticmethod
    def h(t, usd, day, bid=0, ask=0, start="2026-12-09T05:00:00Z"):
        return {"t": t, "ev": t.rsplit("-", 1)[0], "book": "5x6", "bid": bid, "ask": ask, "usd": usd,
                "usd_day": day, "proj": round(day * 161 / 24, 3), "hrs": 161.0, "start": start,
                "end": "2026-12-16T05:00:00Z", "relit": True, "carried": None}

    def held_pass(self, at="2026-12-09T06:46:40Z", held=None, n=4, budget=True):
        held = held if held is not None else [          # not in ROI order: the alert sorts them
            self.h("KXRPRESPRIMARY-28PA-TMAS", 14400.0, 1.236, bid=288000),
            self.h("KXRPRESPRIMARY-28AL-TMAS", 1406.25, 0.168, bid=28125),
            self.h("KXRPRESPRIMARY-28IA-JKEN", 1012.5, 0.18, bid=50625),
            self.h("KXRPRESPRIMARY-28MS-TMAS", 12375.0, 1.064, bid=247500)]
        sk = {"no book": 1, "no quotable side": 0, "under bar": 8, "off on purpose": 1}
        doc = {"at": at, "bar": 1.1, "skipped": dict(sk), "markets": [], "held": held}
        if budget:
            doc["budget"] = {"shared": 1800000.0, "own": 1500000.0, "used": 1808852.4, "used_own": 1499884.02,
                             "held_usd": 29193.75, "more": 29077.77}
        return {"since": "2026-12-09 06:31:00Z", "until": "2026-12-09 06:47:00Z", "listed": 0, "usd_day": 0.0,
                "programs_before": 6060, "programs_now": 6060, "programs_jump": 0, "new_waves": [],
                "passes": [{"ts": at.replace("T", " "), "where": self.W, "taken": 0, "new": 0, "relit": 0,
                            "extended": 0, "usd_day": 0.0, "bar": 1.10, "over_budget": n, "budget": 1800000.0,
                            "skipped": dict(sk)}],
                "held": {self.W: n}, "left_out": {self.W: doc}}

    def msg(self, r, **kw):
        from unittest import mock
        with mock.patch.object(wa, "relight_names", return_value=[]):
            return wa.relight_msg(r, **kw)

    def test_a_held_only_pass_mid_period_is_not_a_relight_and_names_them(self):
        text, push, subject, body, big, page = self.msg(self.held_pass(), want_html=True)
        lines = text.splitlines()
        self.assertEqual(lines[0], "MID-PERIOD: 4 mkts held over budget, none listed: the scan budget is used up")
        self.assertEqual(subject, "market-wave relight: " + lines[0])
        self.assertIn("Not a new period: their programs have run since Wed 12/09 12:00 AM ET (to Wed 12/16 12:00 AM "
                      "ET). A market left off the list is judged again every 15 min; these cleared the bar on this "
                      "pass, but the budget has no room", lines)
        self.assertIn("Held by wave: w1111-elec2028 4. To list them all: w1111-elec2028 +$29,078 (they put $29,194 at "
                      "risk if every side fills, ~$2.65/day)", body)
        self.assertIn("HELD OVER BUDGET, BY NAME (4; cleared the bar, best ROI first: the next to list when room frees)",
                      body)
        named = [ln for ln in body.splitlines() if ln.startswith("  h ")]
        self.assertEqual(named[0], "  h KXRPRESPRIMARY-28IA-JKEN  book 5x6, bid only: $0.18/day, $1.21 in 161 h, at "
                                   "$1,012 (51k)")
        # best ROI first ($/day per $ at risk): JKEN, AL, then the two big Massie bids
        self.assertEqual([ln.split()[1] for ln in named], ["KXRPRESPRIMARY-28IA-JKEN", "KXRPRESPRIMARY-28AL-TMAS",
                                                           "KXRPRESPRIMARY-28MS-TMAS", "KXRPRESPRIMARY-28PA-TMAS"])
        # the text names the first few ahead of the denied (it is cut at 900 chars)
        self.assertIn("Held over budget, best ROI first:", lines)
        self.assertIn("Held because: over the scan budget ($1,800,000): w1111-elec2028 4 (+$29,078 lists them all)",
                      lines)
        self.assertIn("h1. KXRPRESPRIMARY-28IA-JKEN: $0.18/day at $1,012", lines)
        self.assertIn("h2. KXRPRESPRIMARY-28AL-TMAS: $0.17/day at $1,406", lines)
        # with room, the rest are pointed to the email
        few = self.held_pass()
        few["left_out"][self.W]["skipped"] = few["passes"][0]["skipped"] = {"under bar": 0}
        self.assertIn("(+1 more in the email)", self.msg(few)[0].splitlines())
        self.assertTrue(text.isascii())
        self.assertLessEqual(len(text), wa.TEXT_CHARS)
        self.assertIn("Mid-period: 4 markets held over the scan budget, none listed", page)
        self.assertIn("Held, by market", page)
        self.assertIn("KXRPRESPRIMARY-28PA-TMAS", page)
        self.assertIn("+$29,078", page)

    def test_a_held_only_pass_at_a_period_start_is_still_a_relight(self):
        text = self.msg(self.held_pass(at="2026-12-09T05:07:10Z"))[0]
        self.assertTrue(text.startswith("RELIGHT: 4 mkts held over budget, none listed: the scan budget is used up"),
                        text)
        self.assertNotIn("Not a new period", text)
        # one held market whose period just started: a relight
        r = self.held_pass(held=[self.h("KXA-1", 100.0, 1.0, bid=10),
                                 self.h("KXB-1", 100.0, 1.0, bid=10, start="2026-12-09T06:30:00Z")], n=2)
        self.assertTrue(self.msg(r)[0].startswith("RELIGHT: 2 mkts held"))

    def test_held_names_ride_on_a_listing_too_and_only_for_a_wave_still_holding(self):
        r = self.held_pass()
        r["listed"], r["usd_day"] = 2, 1.0
        r["passes"][0].update(taken=2, relit=2, usd_day=1.0)
        text, push, subject, body, big = self.msg(r)
        self.assertTrue(text.startswith("RELIGHT: 2 markets listed (~$1/day), 9 mkts denied, 4 held over budget"), text)
        self.assertIn("  h KXRPRESPRIMARY-28MS-TMAS  book 5x6, bid only: $1.06/day, $7.14 in 161 h, at $12,375 (248k)",
                      body)
        # the latest count says 0 held: a stale file's names are not shown
        r["held"] = {self.W: 0}
        body = self.msg(r)[3]
        self.assertNotIn("HELD OVER BUDGET, BY NAME", body)
        self.assertNotIn("To list them all", body)
        # a file without the budget numbers (an older scan): names, no raise line
        body = self.msg(self.held_pass(budget=False))[3]
        self.assertIn("HELD OVER BUDGET, BY NAME (4;", body)
        self.assertNotIn("To list them all", body)

    def test_held_helpers(self):
        self.assertEqual(wa.held_mid_period([]), None)
        x = dict(self.h("KXA-1", 10.0, 1.0, bid=5), at="2026-12-09T05:59:59Z")
        self.assertFalse(wa.held_mid_period([x]))
        self.assertTrue(wa.held_mid_period([dict(x, at="2026-12-09T06:00:00Z")]))     # 60 min in
        self.assertFalse(wa.held_mid_period([dict(x, at=None)]))
        self.assertEqual(wa.held_short(x), "KXA-1: $1.00/day at $10")
        self.assertEqual(wa._quotes(5, 7), "both sides")
        self.assertEqual(wa._quotes(0, 7), "ask only")


class NotListedTests(unittest.TestCase):
    """NOT LISTED (Jack 2026-12-09, of "RELIGHT: 14 events (294 mkts) listed (~$3,438/day), 0 mkts
    denied": "in these emails, also show number of markets not listed in event, not just number
    listed"): each listed event's open markets on Kalshi, and how many of them are not on the list."""

    FX = [f"KXAUDUSDEVENT-{d}" for d in ("05JAN272030", "14DEC262200", "16DEC262030")] + \
         [f"KXEURUSDEVENT-{d}" for d in ("08JAN270600", "16DEC260500", "17DEC260530", "27JAN271500")] + \
         ["KXGBPUSDEVENT-22DEC260300", "KXUSDCADEVENT-08JAN270930", "KXUSDCADEVENT-27JAN271045",
          "KXUSDJPYEVENT-13DEC261950", "KXUSDJPYEVENT-17DEC261930", "KXUSDMXNEVENT-07JAN270930",
          "KXUSDMXNEVENT-23DEC260800"]

    def relight(self, n_mk, usd):
        return {"since": "2026-12-09 21:45:00Z", "until": "2026-12-09 22:06:00Z", "listed": n_mk,
                "usd_day": usd, "programs_before": 6259, "programs_now": 6573, "programs_jump": 314,
                "passes": [{"ts": "2026-12-09 22:00:10Z", "where": "waves task / wave w1113-fxmetals main",
                            "taken": n_mk, "new": n_mk, "relit": 0, "extended": 0, "usd_day": usd,
                            "bar": 1.10, "skipped": {}}]}

    def ev(self, e, listed, open_=None, off=None, name=None):
        return {"event": e, "name": name or e, "markets": listed, "late": 0, "since": None, "stop": None,
                "open": open_, "not_listed": off}

    def msg(self, r, evs, **kw):
        from unittest import mock
        with mock.patch.object(wa, "relight_names", return_value=evs):
            return wa.relight_msg(r, **kw)

    def test_jacks_fx_relight_says_none_of_their_markets_were_left_off(self):
        evs = [self.ev(e, 21, 21, 0) for e in self.FX]
        text, push, subject, body, big = self.msg(self.relight(294, 3438.0), evs)
        head = "RELIGHT: 14 events (294 mkts) listed (~$3,438/day), 0 of their mkts not listed, 0 mkts denied"
        self.assertEqual(text.splitlines()[0], head)
        self.assertEqual(subject, "market-wave relight: " + head)
        self.assertIn(f"  +1. KXAUDUSDEVENT-05JAN272030  [KXAUDUSDEVENT-05JAN272030, 21 mkts listed, "
                      f"0 not listed (21 open)]", body)

    def test_markets_left_off_are_counted_and_explained(self):
        evs = [self.ev("KXDPRESPRIMARY-28CO", 2, 5, 3, "Colorado Democratic primary"),
               self.ev("KXDPRESPRIMARY-28NV", 1, 1, 0, "Nevada Democratic primary")]
        text, push, subject, body, big, page = self.msg(self.relight(3, 4.0), evs, want_html=True)
        lines = text.splitlines()
        self.assertEqual(lines[0], "RELIGHT: 2 events (3 mkts) listed (~$4/day), 3 of their mkts not listed, "
                                   "0 mkts denied")
        why = ("Not listed: 3 of these events' open mkts are not on the list -- any denied or held below, and "
               "any the scan never judged (no reward program on them, or outside the wave's screens)")
        self.assertIn(why, lines)
        self.assertIn(why, body)
        self.assertIn("[KXDPRESPRIMARY-28CO, 2 mkts listed, 3 not listed (5 open)]", body)
        self.assertIn("[KXDPRESPRIMARY-28NV, 1 mkt listed, 0 not listed (1 open)]", body)
        self.assertIn("Not listed", page)
        self.assertIn("3 of their mkts not listed", page)
        self.assertNotIn("Already on", page)

    def test_markets_listed_before_this_relight_are_said_apart(self):
        # 22:01Z 12/09: KXRPRESPRIMARY-28IA had 1 market listed in the window, 14 already on the list
        evs = [self.ev("KXRPRESPRIMARY-28IA", 1, 15, 0, "Iowa Republican primary")]
        text, push, subject, body, big, page = self.msg(self.relight(1, 2.0), evs, want_html=True)
        self.assertIn("[KXRPRESPRIMARY-28IA, 1 mkt listed, 0 not listed, 14 already on the list (15 open)]", body)
        self.assertIn("Already on", page)
        self.assertNotIn("Not listed:", text)                                # none off the list

    def test_a_mid_period_listing_counts_them_too(self):
        evs = [dict(self.ev("KXDPRESPRIMARY-28CO", 2, 4, 2), late=2, since=wa._iso("2026-12-04T05:00:00Z"),
                    stop=wa._iso("2026-12-11T05:00:00Z"))]
        text = self.msg(self.relight(2, 1.0), evs)[0]
        self.assertEqual(text.splitlines()[0], "MID-PERIOD LISTING: 1 event (2 mkts) cleared the bar (~$1/day), "
                                               "2 of their mkts not listed, 0 mkts still denied")

    def test_an_unknown_count_says_nothing(self):
        evs = [self.ev("KXDPRESPRIMARY-28CO", 2, 5, 3), self.ev("KXDPRESPRIMARY-28NV", 1)]   # NV unread
        text, push, subject, body, big, page = self.msg(self.relight(3, 4.0), evs, want_html=True)
        self.assertEqual(text.splitlines()[0], "RELIGHT: 2 events (3 mkts) listed (~$4/day), 0 mkts denied")
        self.assertNotIn("Not listed:", text)
        self.assertIn("[KXDPRESPRIMARY-28CO, 2 mkts listed, 3 not listed (5 open)]", body)
        self.assertIn("[KXDPRESPRIMARY-28NV, 1 mkt]", body)                 # as before

    def test_relight_names_counts_each_events_open_markets_off_the_list(self):
        import sys
        import types
        from unittest import mock
        doc = {"markets": {
            "KXAUDUSDEVENT-14DEC262200-T0.6500": {"added": "scan 2026-12-09T22:00Z (new)"},
            "KXAUDUSDEVENT-14DEC262200-T0.6510": {"added": "scan 2026-12-09T22:00Z (new)"},
            "KXAUDUSDEVENT-14DEC262200-T0.6520": {"added": "scan 2026-12-08T05:00Z (new)"},   # listed before
            "KXEURUSDEVENT-16DEC260500-T1.1000": {"added": "scan 2026-12-09T22:00Z (new)"}}}
        aud = ["KXAUDUSDEVENT-14DEC262200-T0.65" + s for s in ("00", "10", "20", "30", "40")]
        reads = []

        def kalshi_get(path, params=None):
            reads.append(dict(params or {}))
            e = (params or {}).get("event_ticker")
            if e == "KXAUDUSDEVENT-14DEC262200":     # 5 open (2 off the list) + 1 settled
                return {"markets": [{"ticker": t, "status": "active"} for t in aud]
                        + [{"ticker": "KXAUDUSDEVENT-14DEC262200-T0.6400", "status": "settled"}]}
            if e == "KXEURUSDEVENT-16DEC260500":
                raise OSError("read failed")
            return {"markets": []}
        fake = types.ModuleType("kalshi_reads")
        fake.kalshi_get = kalshi_get
        with mock.patch.object(wa, "load", return_value=doc), mock.patch.object(wa, "event_titles", return_value={}), \
                mock.patch.dict(sys.modules, {"kalshi_reads": fake}):
            evs = wa.relight_names({"since": "2026-12-09 21:45:00Z", "until": "2026-12-09 22:06:00Z"})
        by = {e["event"]: e for e in evs}
        aud_e = by["KXAUDUSDEVENT-14DEC262200"]
        self.assertEqual((aud_e["markets"], aud_e["open"], aud_e["not_listed"]), (2, 5, 2))
        eur = by["KXEURUSDEVENT-16DEC260500"]
        self.assertEqual((eur["open"], eur["not_listed"]), (None, None))           # unknown, not 0
        self.assertIn({"event_ticker": "KXAUDUSDEVENT-14DEC262200", "limit": 1000}, reads)
        # an empty read is unknown too, and the count stops at N_EVENT_COUNTS events
        with mock.patch.object(wa, "N_EVENT_COUNTS", 0):
            self.assertEqual(wa.event_market_counts(["KXAUDUSDEVENT-14DEC262200"], doc["markets"]), {})


class NotListedWaveDarkTests(unittest.TestCase):
    """NOT LISTED in the WAVE and DARK alerts too (Jack 2026-12-09, after the relight's: "do the same
    for the DARK and WAVE alert emails"): the events an alert counts, and how many of their open
    markets on Kalshi are not on the list."""

    def row(self, s, verdict, evs, per_mk=3, pool=50.0, why=(), complete=True):
        el = [{"event": e, "name": f"{e} name", "pool_day": pool - i * 0.01, "markets": per_mk}
              for i, e in enumerate(evs)]
        r = {"series": s, "title": s, "category": "Elections", "verdict": verdict, "why": list(why),
             "markets": per_mk * len(evs), "events": len(evs), "pool_day": pool * len(evs),
             "median_settle": "2028-11-07T15:00:00Z", "event_list": el[:25]}
        if complete:
            r["event_tickers"] = list(evs)
        return r

    def detect(self, rows, fit=(), check=()):
        return {"at": "2026-12-09T22:00:00Z", "since": "2026-12-09T21:00:00Z", "programs": 40, "series": rows,
                "new_fit_series": list(fit), "new_near_series": [], "new_check_series": list(check)}

    def wave(self, d, outcome, counts, listed=None, est=None, html=False):
        from unittest import mock
        seen = []

        def emc(evs, on_list):
            seen.append(list(evs))
            return {e: counts[e] for e in evs if e in counts}
        with mock.patch.object(wa, "event_titles", return_value={}), \
                mock.patch.object(wa, "event_market_counts", side_effect=emc), \
                mock.patch.object(wa, "load", return_value={"markets": {}}):
            out = wa.wave_msg(d, outcome, "w1209-x", "", listed, est, want_html=html)
        return out, seen

    def test_a_live_wave_says_how_many_of_its_events_markets_are_not_listed(self):
        evs = [f"KXGOV-28E{i}" for i in range(30)]                   # past the detector's 25 names
        d = self.detect([self.row("KXGOV", "FIT", evs),
                         self.row("KXNFLX", "CHECK", ["KXNFLX-1"], why=["category Sports"])], fit=["KXGOV"])
        counts = {e: (4, 1 if i < 3 else 0) for i, e in enumerate(evs)}
        (text, push, subject, body, page), seen = self.wave(d, "live", counts, listed=90, est=40.0, html=True)
        head = "WAVE w1209-x LIVE: 30 events greenlit, 3 of their mkts not listed, 1 denied"
        self.assertEqual(text.splitlines()[0], head + " (90 mkts listed, ~$40/day est)")
        self.assertEqual(subject, "market-wave: " + head + " (90 mkts listed, ~$40/day est)")
        self.assertEqual(seen, [evs])                                 # every event, the denied not read
        self.assertIn("GREENLIT (quoting now): 30 events in 1 series, 90 markets, $1,500/day of pools; "
                      "on Kalshi now 120 open: 117 listed, 3 not listed", body)
        self.assertIn("KXGOV (FIT): 30 events, 90 mkts (3 of 120 open not listed), $1,500/day", body)
        self.assertIn("  +1. KXGOV-28E0 name  [KXGOV-28E0, $50/day, 3 listed, 1 not listed (4 open)]", body)
        self.assertIn("Not listed", page)
        self.assertIn("3 not listed", page)

    def test_a_held_wave_counts_its_held_events(self):
        d = self.detect([self.row("KXENDORSE", "CHECK", ["KXENDORSE-A", "KXENDORSE-B"],
                                  why=['info-risk gate: endorsement ("endorse"): one person decides'])],
                        check=["KXENDORSE"])
        (text, push, subject, body), seen = self.wave(d, "needs-you", {"KXENDORSE-A": (5, 5), "KXENDORSE-B": (2, 2)})
        self.assertEqual(text.splitlines()[0], "WAVE? Your call: 2 events held for you, 7 of their mkts not "
                                               "listed, 0 greenlit, 0 denied")
        self.assertIn("HELD FOR YOUR CALL: 2 events in 1 series, 6 markets, $100/day of pools; on Kalshi now "
                      "7 open: 0 listed, 7 not listed", body)

    def test_an_unread_or_unnamed_event_leaves_the_count_out(self):
        evs = [f"KXGOV-28E{i}" for i in range(30)]
        counts = {e: (4, 0) for e in evs}
        # one event's read failed: unknown, never 0
        d = self.detect([self.row("KXGOV", "FIT", evs)], fit=["KXGOV"])
        (text, *_), _ = self.wave(d, "live", {e: c for e, c in counts.items() if e != evs[7]})
        self.assertEqual(text.splitlines()[0], "WAVE w1209-x LIVE: 30 events greenlit, 0 denied (90 mkts, "
                                               "$1,500/day pools)")
        # an older detector file names only 25 of the 30 events
        d = self.detect([self.row("KXGOV", "FIT", evs, complete=False)], fit=["KXGOV"])
        (text, *_), _ = self.wave(d, "live", counts)
        self.assertNotIn("not listed", text)
        # no reads at all (fetch_titles=False, as the other tests run)
        d = self.detect([self.row("KXGOV", "FIT", evs)], fit=["KXGOV"])
        self.assertNotIn("not listed", wa.wave_msg(d, "live", "w", "", None, None, fetch_titles=False)[0])

    def dark(self, new, counts, events=None, **kw):
        from unittest import mock
        r = {"listed": 900, "checked": 880, "two_sided": 860, "one_sided": 7, "dark": len(new),
             "dark_rows": new, "one_rows": [], "new": new, "alert": True, "acted": []}
        r.update(kw)
        ev_of = events or {x["ticker"]: x["ticker"].rsplit("-", 1)[0] for x in new}
        with mock.patch.object(wa, "ticker_events", return_value=ev_of), \
                mock.patch.object(wa, "event_market_counts",
                                  side_effect=lambda evs, on: {e: counts[e] for e in evs if e in counts}), \
                mock.patch.object(wa, "load", return_value={"markets": {}}):
            return wa.dark_msg(r, fetch=True)

    def dark_rows(self):
        return [{"ticker": f"KXDPRESPRIMARY-28AK-{c}", "series": "KXDPRESPRIMARY", "wave": "w1111-elec2028",
                 "kind": "unexplained", "reason": "selected, resting nothing", "pos": 0.0,
                 "listed_at": "2026-12-08T18:30Z"} for c in ("AOC", "PBUT", "JSHA")] + \
               [{"ticker": "KXDPRESPRIMARY-28AL-GNEW", "series": "KXDPRESPRIMARY", "wave": "w1111-elec2028",
                 "kind": "unexplained", "reason": "selected, resting nothing", "pos": 0.0,
                 "listed_at": "2026-12-08T18:30Z"}]

    def test_a_dark_alert_says_how_many_of_its_events_markets_are_not_listed(self):
        counts = {"KXDPRESPRIMARY-28AK": (9, 2), "KXDPRESPRIMARY-28AL": (5, 0)}
        text, push, subject, body, do_text = self.dark(self.dark_rows(), counts, wave_wide=True)
        head = ("DARK, WAVE-WIDE: 4 listed mkts in 2 events rest nothing on Kalshi at two checks in a row "
                "(860 of 880 checked are two-sided), 2 other mkts in those events not listed")
        self.assertEqual(text.splitlines()[0], head)
        self.assertEqual(subject, "market-wave dark: " + head)          # the whole head, past 150 chars
        self.assertIn("THEIR EVENTS (2; open on Kalshi, on the list, dark, not listed):", body)
        self.assertIn("  KXDPRESPRIMARY-28AK: 9 open, 7 listed (3 dark), 2 not listed", body)
        self.assertIn("  KXDPRESPRIMARY-28AL: 5 open, 5 listed (1 dark), 0 not listed", body)
        lock = self.dark(self.dark_rows(), counts)[0].splitlines()[0]
        self.assertEqual(lock, "DARK: 4 listed mkts in 2 events still rest nothing under the old-wave lock after "
                               "the auto-fix (860 of 880 checked are two-sided), 2 other mkts in those events "
                               "not listed")

    def test_a_dark_alert_with_an_unread_event_reads_as_before(self):
        text, push, subject, body, do_text = self.dark(self.dark_rows(), {"KXDPRESPRIMARY-28AK": (9, 2)},
                                                       wave_wide=True)
        self.assertEqual(text.splitlines()[0], "DARK, WAVE-WIDE: 4 listed mkts rest nothing on Kalshi at two checks "
                                               "in a row (860 of 880 checked are two-sided)")
        self.assertNotIn("THEIR EVENTS", body)
        # without fetch (the other tests): no reads, the old head
        r = {"listed": 900, "checked": 880, "two_sided": 860, "new": self.dark_rows(), "dark_rows": [],
             "alert": True}
        self.assertNotIn("events", wa.dark_msg(r)[0].splitlines()[0])

    def test_ticker_events_reads_kalshis_event_and_falls_back_to_the_prefix(self):
        import sys
        import types
        from unittest import mock
        reads = []

        def kalshi_get(path, params=None):
            reads.append(params)
            return {"markets": [{"ticker": "KXJEFFRIESFIRST-27", "event_ticker": "KXJEFFRIESFIRST-27"}]}
        fake = types.ModuleType("kalshi_reads")
        fake.kalshi_get = kalshi_get
        with mock.patch.dict(sys.modules, {"kalshi_reads": fake}):
            got = wa.ticker_events(["KXJEFFRIESFIRST-27", "KXDPRESPRIMARY-28AK-AOC"])
        self.assertEqual(got, {"KXJEFFRIESFIRST-27": "KXJEFFRIESFIRST-27",
                               "KXDPRESPRIMARY-28AK-AOC": "KXDPRESPRIMARY-28AK"})
        self.assertEqual(reads, [{"tickers": "KXJEFFRIESFIRST-27,KXDPRESPRIMARY-28AK-AOC"}])


if __name__ == "__main__":
    unittest.main()
