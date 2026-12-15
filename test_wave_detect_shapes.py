"""wave_detect's KNOWN SHAPES rule (Jack 2026-11-14: "for upcoming new shapes, notify me and it's
my call so dont default to turning it on e.g. KXYTVIEWSHIGH. but default to running the wave for
elections, after economic events, and things of similar shapes to what's been run on waves so
far"), the live-feed screen and the registry's LISTED rule. No network: kalshi_reads is a
stand-in, and the bot's own live-source screen decides what a live feed is."""
import argparse
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

if "kalshi_reads" not in sys.modules:
    _m = types.ModuleType("kalshi_reads")
    _m.kalshi_get = lambda *a, **k: {}
    _m.kalshi_get_all = lambda *a, **k: []
    sys.modules["kalshi_reads"] = _m
import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import wave_detect as wd  # noqa: E402

NOW = datetime(2026, 11, 14, 18, 0, tzinfo=timezone.utc)
YT = [{"name": "YouTube", "url": "https://charts.youtube.com/US"}]
NEWS = [{"name": "AP", "url": "https://apnews.com"}]


def z(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


class Args(argparse.Namespace):
    def __init__(self, **kw):
        super().__init__(min_markets=40, min_pool=1000.0, min_days_out=14.0, min_soon_days=1.0, min_events=5)
        for k, v in kw.items():
            setattr(self, k, v)


def rows(s, n_events=6, per=8, days=60.0, usd=25.0):
    """(g, ms) for judge(): n_events x per markets settling `days` out."""
    g = {"markets": {}, "pool": 0.0, "start": NOW, "end": NOW + timedelta(days=1)}
    ms = {}
    for e in range(n_events):
        for k in range(per):
            t = f"{s}-E{e}-M{k}"
            g["markets"][t] = {"pool": usd, "start": NOW, "end": NOW + timedelta(days=1), "target": 1000.0}
            g["pool"] += usd
            ms[t] = {"ticker": t, "event_ticker": f"{s}-E{e}", "title": f"{s} E{e}",
                     "close_time": z(NOW + timedelta(days=days)), "yes_bid_dollars": "0.40", "yes_ask_dollars": "0.46"}
    return g, ms


class ShapeTests(unittest.TestCase):
    def setUp(self):
        self.saved = (wd.imm.IncentiveMarketMaker.__dict__["_allowed"], wd.imm.IncentiveMarketMaker.__dict__["_blocked"])
        wd.imm.IncentiveMarketMaker._allowed = classmethod(lambda cls, t: False)
        wd.imm.IncentiveMarketMaker._blocked = staticmethod(lambda t: False)
        self.ctx = {"listed": set(), "quoted": set(), "reg_series": wd.registry_series({"waves": {
            "w-fx": {"series": ["KXGOLDEVENT"], "enabled": True, "window": "fx-shut"},
            "w-capped": {"series": ["KXBTCEVENT"], "enabled": True, "stop_cap": "2026-11-15T05:00:00Z"},
            "w-off": {"series": ["KXTHEVOICE"], "enabled": False},
            "w-elec": {"series": ["KXSENATENOM"]}}})}

    def tearDown(self):
        wd.imm.IncentiveMarketMaker._allowed, wd.imm.IncentiveMarketMaker._blocked = self.saved

    def judge(self, s, meta, at=NOW, **kw):
        g, ms = rows(s, **kw)
        return wd.judge(s, g, ms, meta, self.ctx, Args(), at)

    def test_every_event_is_named_past_the_25_names(self):
        # the alerts' NOT LISTED count (Jack 2026-12-09: "do the same for the DARK and WAVE alert
        # emails") reads every event a wave counts; event_list keeps the richest 25 for the names
        r = self.judge("KXMAYORRACE", {"category": "Elections"}, n_events=30, per=2)
        self.assertEqual((r["events"], len(r["event_list"])), (30, 25))
        self.assertEqual(sorted(r["event_tickers"]), sorted(f"KXMAYORRACE-E{i}" for i in range(30)))

    def test_elections_and_politics_are_known_shapes(self):
        self.assertEqual(self.judge("KXMAYORRACE", {"category": "Elections", "settlement_sources": NEWS})["verdict"],
                         "FIT")
        r = self.judge("KXBILLPASS", {"category": "Politics", "title": "Will the bill pass"}, days=6)
        self.assertEqual((r["verdict"], r["dated"]), ("NEAR", "NEAR"))

    def test_kxytviewshigh_is_a_new_shape(self):
        r = self.judge("KXYTVIEWSHIGH", {"category": "Entertainment", "tags": ["Views", "Music", "Monthly Views"],
                                         "title": "highest daily views in time period", "settlement_sources": YT},
                       n_events=16, per=9, days=18)
        self.assertEqual((r["verdict"], r["dated"]), ("NEW", "FIT"))
        self.assertIn("new shape: Entertainment (Views, Music, Monthly Views) -- no wave has run one", r["why"])
        self.assertTrue(any(w.startswith("settles on a live feed (charts.youtube.com)") for w in r["why"]))

    def test_a_new_shape_dated_near_keeps_its_dated_verdict(self):
        r = self.judge("KXSCIX", {"category": "Science and Technology", "title": "Which lab"}, days=5)
        self.assertEqual((r["verdict"], r["dated"]), ("NEW", "NEAR"))

    def test_no_category_read_fails_closed(self):
        r = self.judge("KXWHAT", {})
        self.assertEqual(r["verdict"], "NEW")
        self.assertIn("new shape: no category read -- no wave has run one", r["why"])

    def test_screens_still_come_first(self):
        self.assertEqual(self.judge("KXGAME", {"category": "Sports"})["verdict"], "CHECK")
        r = self.judge("KXVOICEX", {"category": "Entertainment", "title": "Who wins The Voice"})
        self.assertEqual(r["verdict"], "CHECK")                 # info risk: pre-taped TV
        self.assertEqual(self.judge("KXFAST", {"category": "Entertainment"}, days=0.5)["verdict"], "SOON")
        self.assertEqual(self.judge("KXONE", {"category": "Entertainment"}, n_events=2)["verdict"], "FEW")

    def test_a_known_shape_on_a_live_feed_is_check(self):
        r = self.judge("KXPOLLAVG", {"category": "Politics", "title": "Approval average",
                                     "settlement_sources": [{"name": "RCP", "url": "https://www.realclearpolling.com/x"}]})
        self.assertEqual(r["verdict"], "CHECK")
        self.assertTrue(any("live feed (www.realclearpolling.com)" in w for w in r["why"]))

    def test_the_after_economic_events_waves_relight_their_own_series(self):
        r = self.judge("KXGOLDEVENT", {"category": "Commodities"}, days=3)
        self.assertEqual((r["verdict"], r["registry_wave"], r["relight"]), ("LISTED", "w-fx", True))
        self.assertTrue(any("in the FX close only" in w for w in r["why"]))

    def test_a_capped_wave_past_its_cap_lists_nothing(self):
        before = self.judge("KXBTCEVENT", {"category": "Crypto"}, days=3)
        self.assertEqual(before["verdict"], "LISTED")
        after = self.judge("KXBTCEVENT", {"category": "Crypto"}, at=datetime(2026, 11, 20, tzinfo=timezone.utc), days=3)
        self.assertEqual(after["verdict"], "CHECK")
        self.assertTrue(any("live-price ladder" in w for w in after["why"]))

    def test_a_ladder_no_wave_lists_is_check(self):
        r = self.judge("KX10YRRATEEVENT", {"category": "Financials"}, days=3)
        self.assertEqual(r["verdict"], "CHECK")
        self.assertTrue(any("no registry wave lists" in w for w in r["why"]))

    def test_a_wave_jack_turned_off_no_longer_reads_listed(self):
        r = self.judge("KXTHEVOICE", {"category": "Entertainment", "title": "WHO WILL WIN THE VOICE?"})
        self.assertEqual(r["verdict"], "CHECK")
        self.assertEqual(wd.registry_wave(self.ctx, "KXTHEVOICE", NOW), "")

    def test_a_listed_registry_series_is_a_renewal_not_a_relight(self):
        g, ms = rows("KXSENATENOM")
        self.ctx["listed"] = set(g["markets"])
        r = wd.judge("KXSENATENOM", g, ms, {"category": "Elections"}, self.ctx, Args(), NOW)
        self.assertEqual((r["verdict"], r["relight"]), ("LISTED", False))

    def test_wave_call_holds_new_shapes_for_jack(self):
        known = self.judge("KXMAYORRACE", {"category": "Elections"}, n_events=2, per=4)     # FEW
        new = self.judge("KXYTVIEWSHIGH", {"category": "Entertainment"}, n_events=16, per=9)
        c = wd.wave_call([known, new], {}, Args())
        self.assertFalse(c["wave"])
        self.assertTrue(c["needs_jack"])
        self.assertEqual([r["series"] for r in c["new_shape"]], ["KXYTVIEWSHIGH"])
        self.assertTrue(c["new_shape_over_bar"])
        c = wd.wave_call([new], {"KXYTVIEWSHIGH": "2026-11-08T23:08:00Z"}, Args())   # alerted before
        self.assertFalse(c["needs_jack"] or c["new_shape_over_bar"])

    def test_the_info_risk_gate_holds_a_series_no_list_names(self):
        # THE INFO-RISK GATE (Jack 2026-12-03, "Build P1 and P3"): one person or
        # office decides it, when it chooses -- CHECK, never a wave. The row
        # still reads the series' own group (its pool, its window): the gate's
        # branch once rebound `g`, the group judge() reads below it
        elec = {"category": "Elections", "settlement_sources": NEWS}
        held = {"KXZZRUN": {"verdict": "hold", "kind": "runs or quits", "word": "run for"}}
        g, ms = rows("KXZZRUN")
        with mock.patch.object(wd.imm, "INFO_RISK_HELD", held), \
                mock.patch.object(wd.imm, "INFO_RISK_KEEP", set()), \
                mock.patch.object(wd.imm, "INFO_RISK_GATE", True):
            self.assertIsNone(wd.imm.info_risk_hand_listed("KXZZRUN"))
            r = wd.judge("KXZZRUN", g, ms, elec, self.ctx, Args(), NOW)
            self.assertEqual(r["verdict"], "CHECK")
            self.assertEqual(r["why"], ['info-risk gate: runs or quits ("run for"): one person '
                                        'or office decides it, when it chooses'])
            self.assertEqual((r["pool_day"], r["start"], r["end"], r["markets"], r["events"]),
                             (round(g["pool"], 2), wd.zs(g["start"]), wd.zs(g["end"]), 48, 6))
            # a list Jack makes by hand wins: his wave list, his allowlist
            self.ctx["listed"] = set(g["markets"])
            self.assertEqual(wd.judge("KXZZRUN", g, ms, elec, self.ctx, Args(), NOW)["verdict"],
                             "LISTED")
            self.ctx["listed"] = set()
            with mock.patch.object(wd.imm, "ALLOW_SERIES", wd.imm.ALLOW_SERIES | {"KXZZRUN"}):
                self.assertEqual(wd.judge("KXZZRUN", g, ms, elec, self.ctx, Args(), NOW)["verdict"],
                                 "FIT")
        # no verdict on file (open): the shape rules decide, as before
        self.assertEqual(self.judge("KXZZRUN", elec)["verdict"], "FIT")

    def test_a_held_series_under_5_events_is_not_a_wave(self):
        # Jack 2026-12-10, of "UPCOMING, YOUR CALL Sat 12:00 AM ET: 5 events would be held for
        # you" (five ONE-event one-person series): under 5 events is not a wave, gate or not --
        # FEW, the gate's line kept beside it; it never counts toward the your-call bar
        elec = {"category": "Elections", "settlement_sources": NEWS}
        held = {"KXZZLEAVE": {"verdict": "hold", "kind": "runs or quits", "word": "leave their role"}}
        g, ms = rows("KXZZLEAVE", n_events=1, per=40)          # one event, 40 strikes: over the 40-market bar
        with mock.patch.object(wd.imm, "INFO_RISK_HELD", held), \
                mock.patch.object(wd.imm, "INFO_RISK_KEEP", set()), \
                mock.patch.object(wd.imm, "INFO_RISK_GATE", True):
            r = wd.judge("KXZZLEAVE", g, ms, elec, self.ctx, Args(), NOW)
            self.assertEqual(r["verdict"], "FEW")
            self.assertEqual(r["why"], ["1 event(s) lit: a wave needs 5+ in one series",
                                        'info-risk gate: runs or quits ("leave their role"): one person '
                                        'or office decides it, when it chooses'])
            c = wd.wave_call([r], {}, Args())
            self.assertFalse(c["wave"] or c["needs_jack"])
            # the bot quoting it still reads QUOTED (already handled), as any series
            self.ctx["quoted"] = set(g["markets"])
            self.assertEqual(wd.judge("KXZZLEAVE", g, ms, elec, self.ctx, Args(), NOW)["verdict"], "QUOTED")
            self.ctx["quoted"] = set()
            # WAVE_FEW_FIRST=0: the 12/03 order, the gate first
            with mock.patch.dict(wd.os.environ, {"WAVE_FEW_FIRST": "0"}):
                r = wd.judge("KXZZLEAVE", g, ms, elec, self.ctx, Args(), NOW)
                self.assertEqual(r["verdict"], "CHECK")
                self.assertTrue(wd.wave_call([r], {}, Args())["needs_jack"])
        # no gate: FEW as before
        self.assertEqual(self.judge("KXZZLEAVE", elec, n_events=1, per=40)["verdict"], "FEW")


class FamilyTestTests(unittest.TestCase):
    """THE FAMILY TEST (Jack 2026-12-15: "Yes, build it", after "KXSAGNOM should quote as an award.
    why is it my call ?"): a would-be new shape that an automatic family takes at the family watch's
    next run reads MEMBER -- the enroller's own test (imm_earnings_overrides.family_for), so the two
    checks cannot disagree -- and is never Jack's call. The 15:03Z upcoming pass of 12/15 texted him
    KXSAGNOM (13 events, $5,875/day) 17 min before the family watch enrolled it by its Awards tag."""
    SAG = {"category": "Entertainment", "tags": ["Awards"], "title": "who will be nominated for a Sag award",
           "settlement_sources": [{"name": "The Actor Awards", "url": "https://www.actorawards.org/"}]}

    setUp = ShapeTests.setUp
    tearDown = ShapeTests.tearDown
    judge = ShapeTests.judge

    def test_an_award_tagged_series_is_the_awards_familys_not_a_new_shape(self):
        r = self.judge("KXSAGNOM", self.SAG, n_events=13, per=20, days=22)
        self.assertEqual(r["verdict"], "MEMBER")
        self.assertEqual(r["why"], ["awards family: Kalshi awards tag -> awards family -- the family watch "
                                    "enrolls it at its next run (every 30 min) and its rules decide "
                                    "(wave_detect lists nothing)"])
        c = wd.wave_call([r], {}, Args())
        self.assertFalse(c["wave"] or c["needs_jack"] or c["new_shape_over_bar"])

    def test_what_no_family_takes_is_still_a_new_shape(self):
        # no award tag (the Billboard singles), an award's count ladder (not a nominee binary), the
        # awards family switched off: Jack's call, as before
        r = self.judge("KXZZSINGLE", {"category": "Entertainment", "tags": ["Music charts", "Music", "Singles"],
                                      "title": "Top Billboard single"}, n_events=9, per=11)
        self.assertEqual(r["verdict"], "NEW")
        r = self.judge("KXZZAWARDCOUNT", {"category": "Entertainment", "tags": ["Oscars"],
                                          "title": "Award wins for the film"})
        self.assertEqual(r["verdict"], "NEW")
        with mock.patch.object(wd.imm, "AWARDS_AUTO", False):
            self.assertEqual(self.judge("KXSAGNOM", self.SAG)["verdict"], "NEW")

    def test_an_award_on_a_live_feed_stays_jacks_call(self):
        r = self.judge("KXZZAWARDYT", dict(self.SAG, settlement_sources=YT))
        self.assertEqual(r["verdict"], "NEW")
        self.assertTrue(any(w.startswith("settles on a live feed (charts.youtube.com)") for w in r["why"]))

    def test_a_failed_family_test_leaves_it_to_jack(self):
        import imm_earnings_overrides as ieo
        with mock.patch.object(ieo, "family_for", side_effect=RuntimeError("no read")):
            r = self.judge("KXSAGNOM", self.SAG)
        self.assertEqual(r["verdict"], "NEW")
        self.assertIn("the family test failed (RuntimeError: no read): left to Jack", r["why"])

    def test_the_screens_still_come_first_for_an_award(self):
        # an info-risk title is CHECK, under 5 events FEW, Elections still a wave (FIT)
        self.assertEqual(self.judge("KXZZSHOW", dict(self.SAG, title="Who will perform at the awards"))["verdict"],
                         "CHECK")
        self.assertEqual(self.judge("KXSAGNOM", self.SAG, n_events=2)["verdict"], "FEW")
        self.assertEqual(self.judge("KXMAYORRACE", {"category": "Elections", "settlement_sources": NEWS})["verdict"],
                         "FIT")

    def test_the_wave_check_asks_the_enrollers_own_test(self):
        import imm_earnings_overrides as ieo
        calls = []

        def fake(client, s, sample, se, tickers=None):
            calls.append((s, sample, se.get("title"), len(tickers), client.get.__name__))
            return "graduate", "a test family"
        with mock.patch.object(ieo, "family_for", side_effect=fake):
            r = self.judge("KXSCIX", {"category": "Science and Technology", "title": "Which lab"})
        self.assertEqual(r["verdict"], "MEMBER")
        self.assertTrue(r["why"][0].startswith("graduate family: a test family -- "))
        self.assertEqual(calls, [("KXSCIX", "KXSCIX-E0-M0", "Which lab", 48, "get")])


if __name__ == "__main__":
    unittest.main()
