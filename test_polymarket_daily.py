"""polymarket_daily: the morning email on the live Polymarket bot (Jack 2026-12-29)."""
import imm_test_sandbox  # never the live run-logs
imm_test_sandbox.install()
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import polymarket_daily as E
import polymarket_fair as pf
from test_pm_dashboard import DEM, MIDNIGHT, NOW, SKI, iso, put, sample

YDAY = "2099-01-01"
MORNING = MIDNIGHT + 7.25 * 3600


def program(pid, slug, pool=100.0, end=None):
    return {"marketSlug": slug, "category": "x", "timePeriods": [{
        "programId": pid, "programType": "liquidityProgram", "period": "daily_event", "rewardPool": pool, "status": "active",
        "start": iso(NOW - 9e5), "end": iso(end) if end else None, "targetSize": 100, "discountFactor": 0.5}]}


class Mail(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.addCleanup(pf.use_pairs, {}, {})
        self.sent, self.ok, self.asked = [], True, []
        self.wrote = {}, "not in a test"
        self.programs = [program("ski_1", SKI), program("politics_1", DEM, end=NOW + 86400)]
        for name, new in (("reward_programs", lambda: self.programs), ("REVIEWS", os.path.join(self.root, "reviews")), ("log", lambda m: None),
                          ("send", lambda title, text, path: self.sent.append((title, text, path)) or self.ok)):
            p = mock.patch.object(E, name, new)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(E.pr, "ask", lambda root, f, k: self.asked.append(f["day"]) or self.wrote)       # never a real run
        p.start()
        self.addCleanup(p.stop)

    def live(self, **status):
        run = sample(self.root, **status)
        self.settings(live=True, scored_from=YDAY)
        return run

    def settings(self, **kw):
        with open(os.path.join(self.root, "test.json"), "w", encoding="utf-8") as f:
            json.dump(kw, f)

    def run_it(self, *argv, now=NOW):
        return E.main(list(argv), root=self.root, now=now)

    def body(self, *argv, now=NOW):
        self.assertEqual(self.run_it("--test", *argv, now=now), 0)
        return self.sent[-1][1]


class Sending(Mail):
    def test_a_day_goes_out_once_and_a_failed_send_goes_again(self):
        self.live()
        self.ok = False
        self.assertEqual(self.run_it(now=MORNING), 1)
        self.ok = True
        self.assertEqual([self.run_it(now=MORNING + n * 900) for n in (1, 2, 3)], [0, 0, 0])
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(self.sent[1][0].startswith("Polymarket daily, Thu Jan 1: +$4.25 net"), self.sent[1][0])
        self.run_it(now=MORNING + 86400)
        self.assertIn("Fri Jan 2", self.sent[2][0])

    def test_a_dry_run_sends_nothing_and_a_test_one_is_marked(self):
        self.live()
        with mock.patch("builtins.print"):
            self.assertEqual(self.run_it("--dry"), 0)
        self.assertEqual(self.sent, [])
        self.assertTrue(os.path.exists(os.path.join(self.root, "email", YDAY + ".html")))
        self.run_it("--test")
        self.assertTrue(self.sent[0][0].startswith("[TEST] Polymarket daily"))
        self.assertFalse(os.path.exists(os.path.join(self.root, "email", "sent.json")))

    def test_nothing_goes_out_for_a_test_that_is_off(self):
        self.live()
        self.settings(live=False)
        self.assertEqual(self.run_it(now=MORNING + 5 * 86400), 0)
        self.assertEqual(self.sent, [])
        self.run_it(now=MORNING)                                      # its last day still does
        self.assertEqual(len(self.sent), 1)

    def test_numbers_that_cannot_be_built_are_an_email_too(self):
        self.live()
        with mock.patch.object(E, "gather", side_effect=KeyError("odd row")):
            self.assertEqual(self.run_it(now=MORNING), 0)
        self.assertIn("could not be built", self.sent[0][0])
        self.assertIn("odd row", self.sent[0][1])

    def test_the_mail_helper_gets_the_title_the_text_and_the_page(self):
        with mock.patch.object(E, "send", E_SEND), mock.patch.object(subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0)
            self.assertTrue(E.send("t", "body", "p.html"))
            self.assertEqual(run.call_args[0][0][2:], ["t", "body", "p.html"])
            run.return_value = mock.Mock(returncode=1, stderr="no", stdout="")
            self.assertFalse(E.send("t", "body", "p.html"))


class Numbers(Mail):
    def test_paid_replaces_modeled_once_it_is_listed(self):
        run = self.live()
        self.assertIn("Rewards $2.25 (paid), trading +$2.00 on 2 fills", self.body())
        self.assertIn("Polymarket has paid $2.25 for 1 day where the model said $9.50: 24%.", self.sent[-1][1])
        os.remove(os.path.join(run, "earnings.json"))
        text = self.body()
        self.assertIn("Rewards $9.50 (modeled, not paid yet), trading +$2.00", text)
        self.assertIn("has not listed any payment", text)
        self.assertIn("+$11.50 net", self.sent[-1][0])

    def test_the_day_is_yesterday_and_today_is_only_what_stands_now(self):
        self.live()
        text = self.body()
        ski, dem = [r for r in text.splitlines() if r.startswith(("Ski snowfall |", "Elections |"))]
        self.assertEqual(ski, "Ski snowfall | $8.50 | +$1.50 | +$10.00 | 1")
        self.assertTrue(dem.startswith("Elections | $1.00 | +$0.50 | +$1.50"), dem)
        self.assertIn("bought 50 | 40c | 42c | +$1.00", text)
        self.assertNotIn("sold 20", text)                             # today's fill
        self.assertIn("2 markets quoted with 3 orders", text)
        self.assertIn("Today so far: trading -$3.00", text)
        self.assertNotIn("Fri Jan 2 |", text)                         # nor today's row by day

    def test_the_goal_is_the_reviews_own_and_absent_without_one(self):
        self.live()
        self.assertNotIn("2x goal", self.body())
        folder = os.path.join(E.REVIEWS, "2098-12-31")
        os.makedirs(folder)
        with open(os.path.join(folder, "evidence.json"), "w", encoding="utf-8") as f:
            json.dump({"northstar": {"goal": {"rate": 60.0, "target": 100.0, "gap": 40.0}}}, f)
        text = self.body()
        self.assertIn("the Kalshi review of Wed Dec 31 has the firm at $60 a day against $100, $40 short", text)
        self.assertIn("nets $4.25 a day over its last full day, 11% of that gap", text)

    def test_a_good_day_has_no_trouble_section_and_a_bad_one_says_what(self):
        run = self.live()
        self.assertNotIn("LOOK AT THIS", self.body())
        put(run, f"risk_{YDAY}.jsonl", {"ts": iso(MIDNIGHT - 60), "event": "halt", "key": "family:ski", "side": None, "until": MIDNIGHT, "why": "loss"})
        with open(os.path.join(run, "watch.json"), "w", encoding="utf-8") as f:
            json.dump({"told": ["stale"]}, f)
        text = self.body(now=NOW + 3600)
        for want in ("The bot is not running: its last look at the market was Fri Jan 2, 12:59 PM", "Ski snowfall hit its own loss limit", "still has open: stale"):
            self.assertIn(want, text)

    def test_events_added_and_dropped_that_day(self):
        run = self.live()
        self.assertNotIn("New events", self.body())
        row = lambda ev, q, since, **kw: {"event": ev, "ticker": ev + "-A", "me": True, "dir": 1, "bets": [], "dark": [],   # noqa: E731
                                          "question": q, "since": since, **kw}
        noon, today = MIDNIGHT - 12 * 3600, MIDNIGHT + 3600
        put_pairs = {"a1": row("KXA-99", "Best Actor", noon), "a2": row("KXA-99", "Best Actor", noon), "b": row("KXB-99", "Best Song", today),
                     "c": row("KXC-99", "Best Film", 1.0, off="the two sites do not price it alike", off_at=noon)}
        os.makedirs(os.path.join(run, "fair"))
        with open(os.path.join(run, "fair", "pairs.json"), "w", encoding="utf-8") as f:
            json.dump({"generated_at": iso(NOW - 3600), "pairs": put_pairs}, f)
        text = self.body()
        self.assertIn("added 1 event by itself and dropped 1. It has 2 in all", text)
        self.assertIn("Best Actor | 2 | KXA-99", text)
        self.assertIn("Dropped: Best Film, 1 market: the two sites do not price it alike.", text)
        self.assertNotIn("Best Song", text)                           # today's
        self.assertNotIn("search for new events", text)
        with open(os.path.join(run, "fair", "pairs.json"), "w", encoding="utf-8") as f:
            json.dump({"generated_at": iso(NOW - 20 * 3600), "pairs": {}}, f)
        self.assertIn("search for new events last finished 20 hours ago", self.body())

    def test_the_switch_is_named_while_it_is_off(self):
        self.live(fairs={"without": {}, "new_events": {"off": True}})
        self.assertIn("New events are switched off", self.body())

    def test_the_thursday_maintenance_is_not_a_dead_bot(self):
        self.live(closed=True, last_pass=NOW - 4000)
        self.assertNotIn("not running", self.body())
        self.assertIn("not running", self.body(now=NOW + 3600))

    def test_a_day_without_numbers_says_so(self):
        self.live()
        text = self.body("--day", "2098-12-30")
        self.assertIn("The bot left no numbers for Tue Dec 30.", text)
        self.assertIn("no numbers", self.sent[-1][0])

    def test_the_page_escapes_names_and_links_only_the_private_address(self):
        self.live()
        self.settings(live=True, page="https://box.example/pm.html")
        self.body()
        with open(self.sent[-1][2], encoding="utf-8") as f:
            page = f.read()
        self.assertNotIn("<b>", page)
        self.assertIn('<a href="https://box.example/pm.html">', page)


class Investigation(Mail):
    WROTE = {"happened": ["Snow paid."], "do": [{"id": "PM-0101-1", "what": "Quote more snow.", "why": "It pays.", "worth": "$3 a day.", "check": "A replay."}]}

    def loss(self):
        """Yesterday with a bet that lost."""
        run = self.live()
        put(run, f"pnl_{YDAY}.jsonl", {"ts": iso(MIDNIGHT - 30), "day": YDAY, "rewards": 9.0, "pnl": -28.0, "fills": 2, "markets": {SKI: [8.0, 1.5], DEM: [1.0, -29.5]}})
        os.remove(os.path.join(run, "pnl_2099-01-02.jsonl"))
        return run

    def test_what_claude_wrote_leads_and_the_rules_lines_make_way(self):
        self.loss()
        by_rule = self.body()
        self.assertIn("None from Claude today: not in a test.", by_rule)
        for want in ("The bets that lost, lost $29.50 together", "too big for its pay", "Market | P&L | Its rewards | Why", "| -$29.50 | $1.00 | the price drifted while we held it"):
            self.assertIn(want, by_rule)
        self.wrote = self.WROTE, ""
        text = self.body()
        for want in ("- Snow paid.", "- PM-0101-1: Quote more snow. It pays. Worth: $3 a day. Check first: A replay.", "not tested yet", "| -$29.50 | $1.00 |", "The whole cap keeps 1 market out"):
            self.assertIn(want, text)
        for gone in ("None from Claude", "too big for its pay", "The bets that lost, lost"):
            self.assertNotIn(gone, text)
        self.assertLess(text.index("WHAT HAPPENED"), text.index("BY TYPE OF MARKET"))

    def test_it_can_be_left_out(self):
        self.live()
        self.assertNotIn("Claude", self.body("--no-claude"))
        self.assertEqual(self.asked, [])

    def test_a_failure_in_it_never_costs_the_email(self):
        self.live()
        with mock.patch.object(E.pr, "look", side_effect=KeyError("odd")):
            self.assertIn("None from Claude today: the day's facts could not be built", self.body())
        with mock.patch.object(E.pr, "ask", side_effect=RuntimeError("odd")):
            self.assertIn("None from Claude today: its run failed", self.body())
        self.assertIn("Ski snowfall | $8.50", self.sent[-1][1])

    def test_a_failed_send_does_not_ask_twice_and_what_went_out_is_remembered(self):
        self.live()
        self.wrote = self.WROTE, ""
        kept = lambda n: os.path.join(self.root, "email", n)                 # noqa: E731
        self.run_it("--test")
        self.assertFalse(any(os.path.exists(kept(n)) for n in ("unsent.json", E.pr.ASKED, E.pr.KEPT)))
        self.ok = False
        self.assertEqual(self.run_it(now=MORNING), 1)
        self.ok = True
        self.assertEqual(self.run_it(now=MORNING + 900), 0)
        self.assertEqual(self.asked, [YDAY] * 2)                             # the test run, and once for the email
        self.assertIn("PM-0101-1", self.sent[-1][1])
        self.assertFalse(os.path.exists(kept("unsent.json")))
        for name in (E.pr.ASKED, E.pr.KEPT):
            with open(kept(name), encoding="utf-8") as f:
                self.assertEqual([json.loads(x)["day"] for x in f], [YDAY])


class Ideas(Mail):
    def test_a_limit_in_words(self):
        for why, want in (("budget", "whole cap"), ("event", "per-event limit"), ("region:colorado", "region limit (colorado)"),
                          ("party:2028", "party limit (2028)"), ("party:2028:dem", "party limit (2028 Democratic side)"),
                          ("party:2027:rep", "party limit (2027 Republican side)")):
            self.assertEqual(E.pr.limit_name(why), want)

    def test_limits_that_keep_markets_out_and_programs_about_to_end(self):
        self.live()
        text = self.body()
        self.assertIn("The whole cap keeps 1 market out: up to $1.20 a day modeled.", text)
        self.assertIn("Programs that end Sat Jan 3, 1:00 PM ET, unless renewed, pay for 1 market we quote: $3.00 a day modeled.", text)

    def test_an_evening_s_pool_is_a_day_s_dollars(self):
        rows = [program("ski_1", SKI, pool=100.0)] + [program("weather_daily_x", s, pool=75.0) for s in
                ("tc-temp-nychigh-2099-01-02-gte42lt43f", "tc-temp-nychigh-2099-01-02-lt42f")]
        at = E.pm.parse_ts("2099-01-02T02:00:00Z")
        for r in rows[1:]:
            r["timePeriods"][0]["period"], r["eventStartTime"] = "day_of", "2099-01-02T05:00:00Z"
        for r in rows:
            r["timePeriods"][0]["start"] = "2098-12-01T00:00:00Z"
        with mock.patch.dict(os.environ, {"PMIMM_STATUS_DIR": self.root}):
            got = E.daily_pools(rows, E.pm.Config.fair_test(), at)
        self.assertEqual({p: (r["usd"], r["n"], r["covered"]) for p, r in got.items()}, {"ski_1": (100.0, 1, 1), "weather_daily_x": (75.0, 2, 2)})

    def test_a_program_is_new_once_and_the_first_run_only_learns_them(self):
        self.live()
        self.run_it(now=MORNING)
        self.assertNotIn("New reward program", self.sent[-1][1])
        self.programs += [program("moon_landing_20990102", "moon-landing-2099"), program("kpi", "kpic-tsla-deliveries-2099")]
        self.run_it(now=MORNING + 86400)
        text = self.sent[-1][1]
        self.assertIn("New reward program: moon landing, $100 a day over 1 market (e.g. moon-landing-2099). The bot has no price for it yet.", text)
        self.assertEqual(text.count("New reward program"), 1)         # company numbers: Jack has not approved them
        self.run_it(now=MORNING + 2 * 86400)
        self.assertNotIn("New reward program", self.sent[-1][1])

    def test_a_list_that_cannot_be_read_is_said_and_forgets_nothing(self):
        self.live()
        self.run_it(now=MORNING)
        self.programs = None
        self.run_it(now=MORNING + 86400)
        self.assertIn("could not be read", self.sent[-1][1])
        with open(os.path.join(self.root, "email", "sent.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["programs"], ["politics_1", "ski_1"])


E_SEND = E.send

class TestUnquoted(unittest.TestCase):
    """The paying markets not quoted, the new ones, the programs coming (Jack 2027-01-01: "Make
    sure Polymarket has same emails alerts that kalshi does eg calls out new markets I'm not
    quoting and others")."""

    def test_the_section(self):
        start = E.pd.day_start("2027-01-01")
        ev = lambda q, kind, why, pool, since: {"q": q, "kind": kind, "why": why, "pool": pool, "since": since, "n": 4, "on": 1}
        board = {"size": 50.0, "unquoted": {"n": 30, "events": 6, "est": 12.5},
                 "kinds": [{"kind": "Awards", "n": 20, "pool": 40.0, "est": 2.0, "why": "no match on Kalshi"},
                           {"kind": "Elections", "n": 10, "pool": 90.0, "est": 10.5, "why": "limit:person:ann lee"}],
                 "new": [ev("Widgets in 2027?", "Economy, other", "no match on Kalshi", 12.0, start + 60),
                         ev("Top song?", "Charts", "no match on Kalshi", 80.0, start + 60),                 # Jack has said no
                         ev("BTC on Jan 2", "Bitcoin", "its price moves by the second", 500.0, start + 60),
                         ev("Old one", "Awards", "no match on Kalshi", 9.0, start - 60),                    # not new that day
                         {**ev("All quoted", "Awards", "", 9.0, start + 60), "on": 4}],
                 "upcoming": [{"kind": "Daily rain", "starts": start + 18 * 3600, "q": "Rain?", "events": 1, "n": 8, "pool": 200.0,
                               "priced": 8, "why": ""},
                              {"kind": "Awards", "starts": None, "q": "Best film?", "events": 2, "n": 9, "pool": 300.0, "priced": 3,
                               "why": "no match on Kalshi"}]}
        text = E.as_text(E.unquoted({"board": board, "day": "2027-01-01"}))
        self.assertIn("30 markets with rewards, in 6 events, are not quoted", text)
        self.assertLess(text.index("Elections | 10 | $90"), text.index("Awards | 20 | $40"))              # most rewards first
        self.assertIn("the person limit (ann lee) is full", text)
        self.assertIn("without a price the bot trusts, 1 event:", text)
        self.assertIn("Widgets in 2027? | Economy, other | 3 | $12 | no match on Kalshi", text)
        self.assertIn("The other 2 new events not quoted are out by a rule: ", text)
        self.assertNotIn("Old one", text)
        self.assertNotIn("Top song?", text)
        self.assertNotIn("All quoted", text)
        self.assertIn("Fri Jan 1, 6:00 PM | Daily rain | 1 | 8 | $200 | has a price for all", text)
        self.assertIn("- | Awards | 2 | 9 | $300 | has a price for 3: no match on Kalshi", text)
        self.assertEqual(E.unquoted({"board": {}, "day": "2027-01-01"}), [])                        # switched off, or no board yet


if __name__ == "__main__":
    unittest.main()
