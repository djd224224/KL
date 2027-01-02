"""Tests for imm_dashboard.py -- the numbers, not the page.

The integration test builds a synthetic run-logs directory for one ET day and
checks every headline figure against hand arithmetic: reward accrual from the
cycle log, mark-to-market trading P&L across a window (realized + change in
unrealized), a settlement, a manual offset treated as a transfer, and a fill's
30-minute mark-out."""

import ast
import contextlib
import io
import json
import os
import pickle
import shutil
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import imm_dashboard as dash


def _ts(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


class FamilyTests(unittest.TestCase):
    """Names alone: no Kalshi series records (series_meta), no bot election
    file and no imported bot -- each test writes the files it needs."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = (dash.STATUS_DIR, dash.CACHE_DIR, dash._imm_mod)
        dash.STATUS_DIR = dash.CACHE_DIR = self.dir
        dash._imm_mod = None

    def tearDown(self):
        dash.STATUS_DIR, dash.CACHE_DIR, dash._imm_mod = self._old
        shutil.rmtree(self.dir, ignore_errors=True)

    def _write(self, name, obj):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
            json.dump(obj, f)

    def _meta(self, series):
        self._write(dash.SERIES_META_CACHE, {"at": 0, "series": series})

    def test_mentions(self):
        self.assertEqual(dash.family_of("KXEARNINGSMENTIONCCL"), ("Earnings mentions", "CCL"))
        self.assertEqual(dash.family_of("KXTRUMPMENTIONB")[1], "TRUMPMENTION-B")
        self.assertEqual(dash.family_of("KXTRUMPMENTION")[0], "TRUMP mentions")
        self.assertEqual(dash.family_of("KXWORLDNEWSMENTION")[0], "Other mentions")

    def test_approval_is_not_a_mention(self):
        # the rewards report files KXTRUMPAPPROVE under "TRUMP mention"; for
        # triage it is a polling-average market and belongs with politics
        self.assertEqual(dash.family_of("KXTRUMPAPPROVE")[0], "Politics & approval")

    def test_elections(self):
        self.assertEqual(dash.family_of("KXBEXARCOUNTYJUDGE"), ("Elections", "County judges"))
        self.assertEqual(dash.family_of("KXLEXMAYOR"), ("Elections", "Mayors & local"))
        # local races by name or Kalshi's tag; a mixed series stays general (2026-12-12)
        self.assertEqual(dash._election_group("KXLOCALOK"), "Mayors & local")
        self.assertEqual(dash._election_group("KXFULTONCHAIR", {"Local", "US Elections"}), "Mayors & local")
        self.assertEqual(dash._election_group("KXSFD8", {"Mayors & local"}), "Mayors & local")
        self.assertEqual(dash._election_group("KXVOTEPRIMARY", {"Mayors & local"}), "General elections")
        self.assertEqual(dash.family_of("KXHOUSEWINSTATE"), ("Elections", "US House"))
        self.assertEqual(dash.family_of("KXATTYGENTX"), ("Elections", "Attorneys general"))
        self.assertEqual(dash.family_of("KXSAARLAND"), ("Elections", "General elections"))
        # carve-outs stay out of the family
        self.assertNotEqual(dash.family_of("KXISTANBULMAYOR")[0], "Elections")

    def test_carbon_arc_vs_food_trackers(self):
        self.assertEqual(dash.family_of("KXAMZNCC"), ("Carbon Arc consumer", "*CC card spend"))
        self.assertEqual(dash.family_of("KXGEMINIAPP")[1], "*APP app charts")
        self.assertEqual(dash.family_of("KXCAVAFT")[1], "*FT foot traffic")
        # the food trackers are the Spice Data menu prices. KXCOCACOLAPOS and
        # KXYUMTBFT, filed with them until 2026-10-10, settle on Carbon Arc
        # (Coca-Cola point of sale, Taco Bell foot traffic): the bot's family
        # verdicts say carbon_arc for both
        self.assertEqual(dash.family_of("KXCHIPBURRITO"), ("Company KPIs", "Food price trackers"))
        self.assertEqual(dash.family_of("KXMCDSBIGMAC"), ("Company KPIs", "Food price trackers"))
        self.assertEqual(dash.family_of("KXCOCACOLAPOS"), ("Carbon Arc consumer", "*POS point of sale"))
        self.assertEqual(dash.family_of("KXYUMTBFT"), ("Carbon Arc consumer", "*FT foot traffic"))

    def test_settlement_source_decides_carbon_arc_and_food_trackers(self):
        self._meta({"KXALBUMSALESSWIFT": {"c": "Entertainment", "t": ["Music"],
                                          "s": ["Hits Daily Double"]},
                    "KXAMZNCC": {"c": "Financials", "t": ["Credit Card Spend"], "s": ["Carbon Arc"]},
                    "KXZZZPRISM": {"c": "Economics", "t": [], "s": ["Carbon Arc"]},
                    "KXZZZMENU": {"c": "Economics", "t": ["Inflation"], "s": ["Spice Data"]}})
        # SWIFT ends in FT, but a sales chart is not Carbon Arc
        self.assertEqual(dash.family_of("KXALBUMSALESSWIFT"),
                         ("Sports & awards", "Awards, charts & media"))
        self.assertEqual(dash.family_of("KXAMZNCC"), ("Carbon Arc consumer", "*CC card spend"))
        self.assertEqual(dash.family_of("KXZZZPRISM"), ("Carbon Arc consumer", "KXZZZPRISM"))
        self.assertEqual(dash.family_of("KXZZZMENU"), ("Company KPIs", "Food price trackers"))

    def test_other_families(self):
        self.assertEqual(dash.family_of("KXRT"), ("Rotten Tomatoes", "KXRT"))
        self.assertEqual(dash.family_of("KXNFLESCALATORRECYDS"), ("Sports & awards", "Sports ladders"))
        self.assertEqual(dash.family_of("KXVENUEPERFORM")[0], "Sports & awards")
        self.assertEqual(dash.family_of("KXAAAGASD"), ("Gas & diesel", "AAA national daily"))
        self.assertEqual(dash.family_of("KXAAAGASDTX"), ("Gas & diesel", "AAA state dailies"))
        self.assertEqual(dash.family_of("KXDIESELW"), ("Gas & diesel", "Diesel weekly"))
        self.assertEqual(dash.family_of("KXRAIN"), ("Weather & quakes", "Rain dailies"))
        # the per-city dailies (2026-10-30), not the monthlies sharing the prefix
        self.assertEqual(dash.family_of("KXRAINDNYC"), ("Weather & quakes", "Rain dailies"))
        self.assertNotEqual(dash.family_of("KXRAINDCM")[1], "Rain dailies")
        # the snow monthlies (2026-10-04), not the crab catch or Big Sky
        self.assertEqual(dash.family_of("KXCHISNOWM"), ("Weather & quakes", "Snow monthlies"))
        self.assertNotEqual(dash.family_of("KXSNOWCRABCATCH")[1], "Snow monthlies")
        self.assertNotEqual(dash.family_of("KXTSNOWFALLBIGSKYM")[1], "Snow monthlies")
        self.assertEqual(dash.family_of("KXCPICORE"), ("Econ & rates", "CPI & inflation"))
        self.assertEqual(dash.family_of("KXUST10AM"), ("Econ & rates", "Treasury yields"))
        self.assertEqual(dash.family_of("KXBABELMANDEBWEEKLY")[0], "Commodities & shipping")
        self.assertEqual(dash.family_of("KXBTCVSGOLD")[0], "Crypto")
        self.assertEqual(dash.family_of("KXBA")[0], "Company KPIs")
        self.assertEqual(dash.family_of("KXZZZUNKNOWN"), ("Other prints", "KXZZZUNKNOWN"))

    def test_audit_misfits(self):
        # found by the 9/29 audit: these were filed under the wrong family
        self.assertEqual(dash.family_of("KXTEMPHELP"), ("Econ & rates", "Jobs & economy"))
        self.assertEqual(dash.family_of("KXNECOF"), ("Commodities & shipping", "Agriculture"))
        self.assertEqual(dash.family_of("KXVSXY")[0], "Company KPIs")
        self.assertEqual(dash.family_of("KXCTCA")[0], "Company KPIs")
        self.assertEqual(dash.family_of("KXPADATACENTERS")[0], "AI & tech")
        self.assertEqual(dash.family_of("KXCASESSION")[0], "Politics & approval")
        self.assertEqual(dash.family_of("KXSAMOMINF"), ("Econ & rates", "CPI & inflation"))
        # 10/1: the Treasury how-high / how-low tenors fell through to Kalshi's
        # "Financials" category and were filed under Company KPIs
        for s in ("KX10YRDIRLM", "KX30YRDIRHM", "KX2YRDIRLM", "KX10YRDIRHW", "KX10YRRATE15M",
                  "KXTNOTED", "TNOTEW", "KX10Y2Y", "KXTREASURYMAX5", "KX3MTBILL", "KXYINVERT"):
            self.assertEqual(dash.family_of(s, "Financials"), ("Econ & rates", "Treasury yields"), s)
        self.assertEqual(dash.family_of("KXDPZ", "Financials")[0], "Company KPIs")
        # hourly temperature keeps its family
        self.assertEqual(dash.family_of("KXTEMPNYCH"), ("Weather & quakes", "Hourly temp"))

    def test_kalshi_category_places_unknown_series(self):
        self.assertEqual(dash.family_of("KXZZZUNKNOWN", "Economics")[0], "Econ & rates")
        self.assertEqual(dash.family_of("KXZZZUNKNOWN", "Science and Technology")[0], "AI & tech")
        # a name rule beats the category
        self.assertEqual(dash.family_of("KXRAIN", "Economics")[0], "Weather & quakes")

    def test_1010_audit_misfits(self):
        # Jack 2026-10-10: "'other prints' seems to have events that belong in
        # other families". Each of these was filed wrong; the names alone now
        # place them (the Kalshi-record tests below cover the rest)
        for s, fam in (("KXAPRPOTUS", "Politics & approval"), ("KXBILLSSIGNED", "Politics & approval"),
                       ("KXLAGODAYS", "Politics & approval"),
                       ("KXNJGOLFVISITCOUNT", "Politics & approval"),
                       ("KXPUBLICTALARICO", "Politics & approval"),
                       ("KXCRYPTOSTRUCTURE", "Politics & approval"), ("KXCOST", "Company KPIs"),
                       ("KXTSNOWFALLBIGSKYM", "Weather & quakes"),
                       ("KXKYBOURBONBARRELS", "Econ & rates"), ("KXNFCI", "Econ & rates"),
                       ("KXCTMINWAGE", "Econ & rates"), ("KXDEFRANCHISETAX", "Econ & rates")):
            self.assertEqual(dash.family_of(s)[0], fam, s)
        for s, fg in (("KXGOOGVREQ", ("AI & tech", "Vercel shares")),
                      ("KXANTHSHARE", ("AI & tech", "OpenRouter shares")),
                      ("KXTOKENUSEM", ("AI & tech", "OpenRouter tokens")),
                      ("KXAIFOOD", ("AI & tech", "AI adoption")),
                      ("KXPADATACENTERS", ("AI & tech", "Data centers")),
                      ("KXALMWP", ("Commodities & shipping", "Metals")),
                      ("KXSOFRD", ("Econ & rates", "Central banks")),
                      ("KXCAFAIRPLAN", ("Econ & rates", "Housing & mortgage")),
                      ("KXTRUEV", ("Econ & rates", "Truflation")),
                      ("KX10YR550PCT", ("Econ & rates", "Treasury yields")),
                      ("KXAAAGASEOYNJ", ("Gas & diesel", "AAA year-end")),
                      ("KXFLDENGUE", ("Other prints", "Health & medicine")),
                      ("KXSCREWWORMCOUNT", ("Other prints", "Health & medicine")),
                      ("KXHURCAT", ("Weather & quakes", "Hurricanes")),
                      ("KXART", ("Sports & awards", "Collectibles")),
                      ("KXPOKEMON", ("Sports & awards", "Collectibles")),
                      ("KXSTATELEG", ("Elections", "State legislatures"))):
            self.assertEqual(dash.family_of(s), fg, s)

    def test_name_collisions(self):
        # Pennsylvania natural-gas production, not a pump price
        self.assertEqual(dash.family_of("KXPAGAS"), ("Commodities & shipping", "Energy & mining"))
        # BROILER holds OIL; the one KXBOI series is Boise airport, not the Bank
        # of Israel; a player's next team is not KXNEXT politics
        self.assertEqual(dash.family_of("KXARBROILER"), ("Commodities & shipping", "Agriculture"))
        self.assertEqual(dash.family_of("KXBOIPASSENGERS"), ("Other prints", "Travel & visits"))
        self.assertEqual(dash.family_of("KXNEXTTEAMNFL")[0], "Sports & awards")
        # Artemis II is not art, Mahomes not a home, an IPO not a population,
        # an AirTag not AI
        self.assertNotEqual(dash.family_of("KXARTEMISII")[0], "Sports & awards")
        self.assertNotEqual(dash.family_of("KXFFQBALLENMAHOMES")[1], "Housing & mortgage")
        self.assertNotEqual(dash.family_of("KXIPOPLAID")[1], "Jobs & economy")
        self.assertNotEqual(dash.family_of("KXAIRTAG2")[0], "AI & tech")

    def test_bot_election_family_without_the_bot(self):
        # the bot's own Elections-category file, and its carve-outs
        self._write(dash.ELECTION_EXTRA_FILE, {"series": ["KXESGOV", "KXPUBLICTALARICO"]})
        self.assertEqual(dash.family_of("KXESGOV"), ("Elections", "General elections"))
        self.assertEqual(dash.family_of("KXPUBLICTALARICO")[0], "Politics & approval")

    def test_bot_election_family_from_the_live_module(self):
        class _Bot:
            ELECTION_EXCLUDE = frozenset(("KXZZZCALL",))

            @staticmethod
            def election_series(s):
                return s == "KXZZZVOTE"
        dash._imm_mod = _Bot()
        self._meta({"KXZZZCALL": {"c": "Elections", "t": []}})
        self.assertEqual(dash.family_of("KXZZZVOTE")[0], "Elections")
        self.assertNotEqual(dash.family_of("KXSAARLAND")[0], "Elections")   # the bot says no
        self.assertNotEqual(dash.family_of("KXZZZCALL")[0], "Elections")

    def test_kalshi_elections_category_files_every_vote(self):
        self._meta({"KXRSENATEWON": {"c": "Elections", "t": ["US Elections"]},
                    "KXDEMMENVOTE": {"c": "Elections", "t": ["House", "US Elections"]},
                    "KXCOOPEROUTPERFORMRCP": {"c": "Elections", "t": ["Senate"]},
                    "KXSPAINTURNOUT": {"c": "Elections", "t": ["International elections"]},
                    "KXHOLBORNLABMOV": {"c": "Elections", "t": ["International elections"]},
                    "KXSFBALLOTMEASURES": {"c": "Elections", "t": ["Referendums"]},
                    "KXISTANBULMAYOR": {"c": "Elections", "t": []}})
        self.assertEqual(dash.family_of("KXRSENATEWON"), ("Elections", "General elections"))
        self.assertEqual(dash.family_of("KXDEMMENVOTE"), ("Elections", "Turnout & exit polls"))
        self.assertEqual(dash.family_of("KXCOOPEROUTPERFORMRCP"), ("Elections", "Candidates vs polls"))
        self.assertEqual(dash.family_of("KXSPAINTURNOUT"), ("Elections", "Turnout & exit polls"))
        self.assertEqual(dash.family_of("KXHOLBORNLABMOV"), ("Elections", "International elections"))
        self.assertEqual(dash.family_of("KXSFBALLOTMEASURES"), ("Elections", "Referendums & measures"))
        # the bot's carve-outs stay out though Kalshi files them under Elections
        self.assertEqual(dash.family_of("KXISTANBULMAYOR"), ("Politics & approval", "KXISTANBULMAYOR"))

    def test_mentions_category(self):
        self._meta({"KXTRUMPSAY": {"c": "Mentions", "t": ["Trump"]}})
        self.assertEqual(dash.family_of("KXTRUMPSAY")[0], "Other mentions")

    def test_word_rules_defer_to_a_disagreeing_category(self):
        self._meta({"KXEPLCORNERS": {"c": "Sports", "t": ["Soccer"]},
                    "KXIACORN": {"c": "Economics", "t": ["Growth"]},
                    "KXCOVIDBILL": {"c": "Politics", "t": []},
                    "KXUSTAKEOVER": {"c": "Politics", "t": []},
                    "KXGTA6ONTIME": {"c": "Entertainment", "t": ["Video games"]},
                    "KXNFLXA": {"c": "Companies", "t": ["KPIs"]}})
        self.assertEqual(dash.family_of("KXEPLCORNERS")[0], "Sports & awards")
        self.assertEqual(dash.family_of("KXIACORN"), ("Commodities & shipping", "Agriculture"))
        self.assertEqual(dash.family_of("KXCOVIDBILL")[0], "Politics & approval")
        self.assertEqual(dash.family_of("KXUSTAKEOVER")[0], "Politics & approval")
        self.assertEqual(dash.family_of("KXGTA6ONTIME")[0], "Sports & awards")
        self.assertEqual(dash.family_of("KXNFLXA")[0], "Company KPIs")
        # with no record the names alone decide, as before
        self.assertEqual(dash.family_of("KXZZZCORN"), ("Commodities & shipping", "Agriculture"))

    def test_kalshi_tags_refine_the_category(self):
        self._meta({"KXZZZA": {"c": "Science and Technology", "t": ["Public Health"]},
                    "KXZZZB": {"c": "Financials", "t": ["Indices", "Stock Market"]},
                    "KXZZZC": {"c": "Financials", "t": ["Companies", "KPIs"]},
                    "KXZZZD": {"c": "Economics", "t": ["Inflation"]},
                    "KXZZZE": {"c": "Economics", "t": ["Oil and energy"]},
                    "KXZZZF": {"c": "Commodities", "t": ["Industrial Metals"]},
                    "KXZZZG": {"c": "Climate and Weather", "t": ["Hurricanes"]},
                    "KXZZZH": {"c": "Entertainment", "t": ["Collectibles"]}})
        for s, fg in (("KXZZZA", ("Other prints", "Health & medicine")),
                      ("KXZZZB", ("Econ & rates", "KXZZZB")),
                      ("KXZZZC", ("Company KPIs", "KXZZZC")),
                      ("KXZZZD", ("Econ & rates", "CPI & inflation")),
                      ("KXZZZE", ("Commodities & shipping", "Energy & mining")),
                      ("KXZZZF", ("Commodities & shipping", "Metals")),
                      ("KXZZZG", ("Weather & quakes", "Hurricanes")),
                      ("KXZZZH", ("Sports & awards", "Collectibles"))):
            self.assertEqual(dash.family_of(s), fg, s)


class ElectionListDriftTest(unittest.TestCase):
    """family_of's copies of the bot's election lists -- what it uses when
    incentive_mm is not imported (the portfolio email, a --no-api build) --
    are the bot's own defaults, read from its source rather than imported."""

    def test_fallback_lists_match_incentive_mm(self):
        with open(os.path.join(dash.HERE, "incentive_mm.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        dflt = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "get" \
                    and len(node.args) == 2 and isinstance(node.args[0], ast.Constant) \
                    and isinstance(node.args[1], ast.Constant):
                dflt[node.args[0].value] = node.args[1].value
            elif isinstance(node, ast.Assign) and len(node.targets) == 1 \
                    and getattr(node.targets[0], "id", "") == "ELECTION_EXTRA_FILE":
                dflt["ELECTION_EXTRA_FILE"] = node.value.value

        def items(k):
            return [x.strip() for x in dflt[k].split(",") if x.strip()]
        self.assertEqual(set(dash._ELECTION_EXACT), set(items("IMM_ELECTION_SERIES")))
        self.assertEqual(set(dash._ELECTION_EXCLUDE), set(items("IMM_ELECTION_EXCLUDE")))
        self.assertEqual([p.pattern for p in dash._ELECTION_PATTERNS],
                         items("IMM_ELECTION_SERIES_PATTERNS"))
        self.assertEqual(dash.ELECTION_EXTRA_FILE, dflt["ELECTION_EXTRA_FILE"])


class SeriesMetaTests(unittest.TestCase):
    """Builder.refresh_series_meta: Kalshi's series records, one GET /series,
    into the cache family_of reads."""
    NOW = _ts("2026-10-10T12:00:00Z")
    ROWS = [{"ticker": "KXZZZA", "category": "Elections", "tags": ["US Elections"],
             "settlement_sources": [{"name": "AP", "url": "https://apnews.com"}]},
            {"ticker": "KXZZZB", "category": "Economics", "tags": [],
             "settlement_sources": [{"name": "Carbon Arc", "url": "https://www.carbonarc.co"}]}]

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = (dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR, dash._imm_mod)
        dash.STATUS_DIR = self.dir
        dash.DASH_DIR = os.path.join(self.dir, "dashboard")
        dash.CACHE_DIR = os.path.join(dash.DASH_DIR, "cache")
        dash._imm_mod = None
        self.reads = 0

    def tearDown(self):
        dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR, dash._imm_mod = self._old
        shutil.rmtree(self.dir, ignore_errors=True)

    def _refresh(self, at, series, rows=None, api=True):
        b = dash.Builder(self.NOW + at, api=api, api_force=False)

        def read():
            self.reads += 1
            if isinstance(rows, Exception):
                raise rows
            return self.ROWS if rows is None else rows
        b.series_list = read
        b.refresh_series_meta(series)

    def test_read_daily_and_for_a_new_series(self):
        self._refresh(0, {"KXZZZA"}, api=False)
        self.assertEqual(self.reads, 0)                      # no API, no read
        self._refresh(0, {"KXZZZA"})
        self.assertEqual(self.reads, 1)
        self.assertEqual(dash.series_meta()["KXZZZB"], {"c": "Economics", "t": [], "s": ["Carbon Arc"]})
        self.assertEqual(dash.family_of("KXZZZA")[0], "Elections")
        self.assertEqual(dash.family_of("KXZZZB"), ("Carbon Arc consumer", "KXZZZB"))
        # within the day a known series reads nothing, a missing one waits an hour
        self._refresh(600, {"KXZZZA", "KXZZZNEW"})
        self.assertEqual(self.reads, 1)
        self._refresh(3700, {"KXZZZA", "KXZZZNEW"})
        self.assertEqual(self.reads, 2)
        # Kalshi does not list it: absent, not re-read every hour
        self._refresh(7400, {"KXZZZNEW"})
        self.assertEqual(self.reads, 2)
        self._refresh(26 * 3600, {"KXZZZA"})                 # a day after the last read
        self.assertEqual(self.reads, 3)

    def test_a_failed_or_empty_read_keeps_the_cache(self):
        self._refresh(0, {"KXZZZA"})
        self._refresh(25 * 3600, {"KXZZZA"}, rows=RuntimeError("Kalshi down"))
        self._refresh(26 * 3600, {"KXZZZA"}, rows=[])
        self.assertEqual(self.reads, 3)
        self.assertEqual(dash.series_meta(force=True)["KXZZZA"]["c"], "Elections")
        # a series Kalshi stops listing keeps its last record
        self._refresh(50 * 3600, {"KXZZZA"}, rows=[self.ROWS[1]])
        self.assertEqual(dash.series_meta(force=True)["KXZZZA"]["c"], "Elections")


class ProjectionTests(unittest.TestCase):
    """Jack 2026-10-02: "show the projected full-day total on the card, not
    run-rate". The rest of the day at the size the bot will quote each hour."""

    NOW = datetime(2026, 10, 2, 8, 30, tzinfo=dash.ET).timestamp()     # Friday, quiet hours

    @staticmethod
    def quiet(ser, ts):                       # 0-9 ET at x2, day size after
        return 2.0 if datetime.fromtimestamp(ts, dash.ET).hour < 10 else 1.0

    def test_share_at(self):
        self.assertEqual(dash.share_at(0.3, 1.0), 0.3)
        self.assertEqual(dash.share_at(0.0, 2.0), 0.0)
        self.assertAlmostEqual(dash.share_at(0.5, 2.0), 2 / 3)
        self.assertAlmostEqual(dash.share_at(0.1, 0.5), 0.05 / 0.95)
        self.assertAlmostEqual(dash.share_at(1e-6, 3.0), 3e-6, places=9)

    def test_the_day_hours_run_at_day_size(self):
        # $24/day at a 10% share = $1/hour: 08:30-10:00 at today's x2, then
        # 14 hours at x1, where the share is 0.05 / 0.95
        rows = [("KXA-26-X", 0.1, 240.0, 2.0, None, False)]
        day = 240.0 * (0.05 / 0.95) / 24.0
        self.assertAlmostEqual(dash.project_rest_of_day(rows, self.NOW, self.quiet),
                               1.5 + 14 * day, places=6)

    def test_a_market_stops_at_its_cutoff(self):
        stop = datetime(2026, 10, 2, 12, 0, tzinfo=dash.ET).timestamp()
        rows = [("KXA-26-X", 0.1, 240.0, 2.0, stop, False)]
        day = 240.0 * (0.05 / 0.95) / 24.0
        self.assertAlmostEqual(dash.project_rest_of_day(rows, self.NOW, self.quiet),
                               1.5 + 2 * day, places=6)

    def test_without_the_schedule_the_current_size_holds(self):
        rows = [("KXA-26-X", 0.1, 240.0, 2.0, None, False)]
        self.assertAlmostEqual(dash.project_rest_of_day(rows, self.NOW, None), 15.5, places=6)
        # the bot logged x1 where the schedule says x2 (state the dashboard's
        # copy of the bot does not have): the schedule does not know it
        rows = [("KXA-26-X", 0.1, 240.0, 1.0, None, False)]
        self.assertAlmostEqual(dash.project_rest_of_day(rows, self.NOW, self.quiet), 15.5, places=6)

    def test_an_open_scan_market_keeps_its_size(self):
        # the evening window from 10/5 (18-21 ET x1.5) never reaches open-scan
        # members; at 17:00 the schedule and the bot agree on x1, so only the
        # row's own flag keeps the scan market off it
        five = datetime(2026, 10, 5, 17, 0, tzinfo=dash.ET).timestamp()

        def evening(ser, ts):
            return 1.5 if 18 <= datetime.fromtimestamp(ts, dash.ET).hour < 22 else 1.0
        rows = [("KXA-26-X", 0.1, 240.0, 1.0, None, True)]
        self.assertAlmostEqual(dash.project_rest_of_day(rows, five, evening), 7.0, places=6)
        rows = [("KXA-26-X", 0.1, 240.0, 1.0, None, False)]
        up = 240.0 * dash.share_at(0.1, 1.5) / 24.0
        self.assertAlmostEqual(dash.project_rest_of_day(rows, five, evening), 3.0 + 4 * up, places=6)

    def test_the_day_ends_at_et_midnight(self):
        late = datetime(2026, 10, 2, 23, 30, tzinfo=dash.ET).timestamp()
        rows = [("KXA-26-X", 0.1, 240.0, 1.0, None, False),
                ("KXB-26-Y", 0.0, 500.0, 1.0, None, False)]
        self.assertAlmostEqual(dash.project_rest_of_day(rows, late, self.quiet), 0.5, places=6)


class EventStartCacheTests(unittest.TestCase):
    """2026-10-02: the programs refresh went from ~7 s to ~2 minutes once
    ~98 NFL ladder events needed ESPN kickoffs -- a bare requests.get per
    lookup, and a fresh resolver every refresh. One session, answers kept."""

    class _Resolver:                      # incentive_mm.EventStartResolver's surface
        def __init__(self, http_get_json=None):
            self._get = http_get_json
            self.cache = {}

    class _Imm:
        pass

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = dash.CACHE_DIR
        dash.CACHE_DIR = self.dir
        self.imm = self._Imm()
        self.imm.EventStartResolver = self._Resolver

    def tearDown(self):
        dash.CACHE_DIR = self._old
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_answers_survive_to_the_next_build_until_they_expire(self):
        now = time.time()
        kick = datetime(2026, 10, 4, 17, 0, tzinfo=timezone.utc)
        res = dash.event_start_resolver(self.imm)
        self.assertIs(res._get, dash._http_get_json)          # the shared session
        res.cache.update({"KXNFLFFPTSLADDER-26OCT04BUFNE": (now + 6 * 3600, kick),
                          "KXNFLESCALATORREC-26OCT11DALNYG": (now + 1800, None),
                          "KXOLD-1": (now - 5, kick)})
        dash.save_event_starts(res)
        nxt = dash.event_start_resolver(self.imm)
        self.assertEqual(nxt.cache["KXNFLFFPTSLADDER-26OCT04BUFNE"][1], kick)
        self.assertIsNone(nxt.cache["KXNFLESCALATORREC-26OCT11DALNYG"][1])
        self.assertNotIn("KXOLD-1", nxt.cache)                 # expired: asked again
        self.assertFalse(os.path.exists(os.path.join(self.dir, dash.EVENT_STARTS_CACHE + ".tmp")))

    def test_an_unreadable_cache_just_asks_again(self):
        with open(os.path.join(self.dir, dash.EVENT_STARTS_CACHE), "wb") as f:
            f.write(b"not a pickle")
        self.assertEqual(dash.event_start_resolver(self.imm).cache, {})

    def test_one_session_for_every_lookup(self):
        calls = []

        class _Resp:
            def raise_for_status(self):
                pass

            def json(self):
                return {"events": []}

        class _Session:
            def get(self, url, timeout=None):
                calls.append((url, timeout))
                return _Resp()

        old = dash._http_session
        dash._http_session = _Session()
        try:
            self.assertEqual(dash._http_get_json("https://x/a"), {"events": []})
            self.assertEqual(dash._http_get_json("https://x/b"), {"events": []})
        finally:
            dash._http_session = old
        self.assertEqual(calls, [("https://x/a", 10), ("https://x/b", 10)])


class UpcomingWhatTests(unittest.TestCase):
    """Jack 2026-11-23, the Events tab's Starting soon: "make it more clear
    what each event is". Each row reads its one event's Kalshi title, or the
    series title for a series with several events; titles are kept across
    refreshes and a failed read is asked again."""

    class _Gaps:
        def __init__(self, client):
            self.client = client

        def event_title(self, client, ev, fallback=""):
            e = (client.get("/events/" + ev) or {}).get("event") or {}
            return e.get("title") or fallback

        def describe_event(self, ev, title=""):
            # the family wording, as imm_quote_gaps words KXRAIN*
            return "Whether it rains in a city that day" if ev.startswith("KXRAIN")                 else (title or ev.split("-")[0])

    class _Client:
        def __init__(self, answers):
            self.answers, self.calls = answers, []

        def get(self, path, params=None):
            self.calls.append(path)
            a = self.answers.get(path)
            if isinstance(a, Exception):
                raise a
            return a

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = dash.CACHE_DIR
        dash.CACHE_DIR = self.dir

    def tearDown(self):
        dash.CACHE_DIR = self._old
        shutil.rmtree(self.dir, ignore_errors=True)

    @staticmethod
    def _row(series, events, kind="yes", start=0.0):
        return {"series": series, "events": events, "n_ev": len(events), "kind": kind,
                "start": start}

    def test_event_title_one_event_series_title_several(self):
        rows = [self._row("KXORSEMICONEMP", ["KXORSEMICONEMP-27MAR31"]),
                self._row("KXRT", ["KXRT-WICKED", "KXRT-ZOO", "KXRT-MOANA"]),
                self._row("KXNOPE", ["KXNOPE-1"], kind="no"),
                self._row("KXSOLO", ["KXSOLO"]),
                self._row("KXRAINSNYC", ["KXRAINSNYC-25NOV26-29NOV26"]),
                self._row("KXRAINX", ["KXRAINX-1"])]
        c = self._Client({
            "/events/KXORSEMICONEMP-27MAR31": {"event": {"title": "Oregon semiconductor jobs in March?"}},
            "/series/KXRT": {"series": {"title": "Rotten Tomatoes score"}},
            "/events/KXNOPE-1": RuntimeError("503"),
            "/series/KXSOLO": {"series": {"title": "Slovenia referendum"}},
            "/events/KXRAINSNYC-25NOV26-29NOV26": {"event": {"title": "How much will it rain in NYC Nov 25-29?"}}})
        out = dash.upcoming_what(c, self._Gaps(c), rows)
        self.assertEqual(out, {"KXORSEMICONEMP": "Oregon semiconductor jobs in March?",
                               "KXRT": "Rotten Tomatoes score",
                               "KXNOPE": "",           # no title: the ticker line says it
                               # a no-dash ticker's event read is empty: the series title
                               "KXSOLO": "Slovenia referendum",
                               # Kalshi's title over the family wording
                               "KXRAINSNYC": "How much will it rain in NYC Nov 25-29?",
                               # no title at all: the family wording
                               "KXRAINX": "Whether it rains in a city that day"})
        # the next refresh reads only the one that failed
        c2 = self._Client({"/events/KXNOPE-1": {"event": {"title": "Will it?"}}})
        out = dash.upcoming_what(c2, self._Gaps(c2), rows)
        self.assertEqual(c2.calls, ["/events/KXRAINX-1", "/series/KXRAINX", "/events/KXNOPE-1"])   # quotable first
        self.assertEqual(out["KXNOPE"], "Will it?")
        self.assertEqual(out["KXRT"], "Rotten Tomatoes score")
        # a row gone from the feed leaves the cache
        dash.upcoming_what(c2, self._Gaps(c2), rows[:1])
        with open(os.path.join(self.dir, "upcoming_titles.json"), encoding="utf-8") as f:
            self.assertEqual(list(json.load(f)), ["KXORSEMICONEMP-27MAR31"])

    def test_quotable_rows_read_first_within_the_budget(self):
        rows = [self._row("KXNO%d" % i, ["KXNO%d-1" % i], kind="no", start=i) for i in range(3)] \
            + [self._row("KXYES", ["KXYES-1"], start=99)]
        c = self._Client({})
        with mock.patch.object(dash, "TITLE_BUDGET", 2):
            dash.upcoming_what(c, self._Gaps(c), rows)
        self.assertEqual([x for x in c.calls if x.startswith("/events/")],
                         ["/events/KXYES-1", "/events/KXNO0-1"])


class WindowTests(unittest.TestCase):
    def test_et_days_and_roll(self):
        now = _ts("2026-09-28T20:00:00Z")          # 4 PM EDT
        w = dash.build_windows(now)
        self.assertEqual(w["today"]["start"], _ts("2026-09-28T04:00:00Z"))
        self.assertEqual(w["yesterday"]["start"], _ts("2026-09-27T04:00:00Z"))
        self.assertEqual(w["yesterday"]["end"], w["today"]["start"])
        self.assertEqual(w["7d"]["start"], _ts("2026-09-22T04:00:00Z"))
        # the 30-day toggle: 30 ET days through today (Jack 2026-11-23: "add a
        # L30D view to the top toggle options")
        self.assertEqual(w["30d"]["start"], _ts("2026-08-30T04:00:00Z"))
        self.assertEqual(w["30d"]["end"], now)
        self.assertEqual(w["30d"]["label"], "30 days")
        self.assertFalse(w["30d"].get("hidden"))
        self.assertEqual(w["roll"]["start"], _ts("2026-09-28T10:00:00Z"))   # 5am CDT
        self.assertEqual(w["24h"]["start"], _ts("2026-09-27T20:00:00Z"))

    def test_roll_before_5am_ct_is_previous_day(self):
        now = _ts("2026-09-28T08:00:00Z")          # 3 AM CDT
        self.assertEqual(dash.bot_roll_start(now), _ts("2026-09-27T10:00:00Z"))

    def test_dst_fall_back(self):
        # 2026-11-01 is 25 hours long in ET; midnight is 04:00Z before and 05:00Z after
        now = _ts("2026-11-02T15:00:00Z")
        w = dash.build_windows(now)
        self.assertEqual(w["today"]["start"], _ts("2026-11-02T05:00:00Z"))
        self.assertEqual(w["yesterday"]["start"], _ts("2026-11-01T04:00:00Z"))


class CycleParseTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _write(self, rows):
        path = os.path.join(self.dir, "cycle_log_2026-09-28.csv")
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(",".join(dash._CYCLE_FIELDS) + "\n")
            for r in rows:
                f.write(",".join(str(x) for x in r) + "\n")
        return path

    @staticmethod
    def _row(ts, t, frac, pool, bct=0, act=0, btop="", atop=""):
        r = [ts, t, 40, 44, 1000, 1000, 1000, frac, 2, 0, 0, pool, 0, bct, act, btop, atop,
             0, 0, 0, 0, 0, 1.0, 2, 0, 0, 0, 0.5, 0, 1, 0, 0, "run1", "cfg"]
        return r

    def test_accrual_matches_the_recon_rule(self):
        path = self._write([
            self._row("2026-09-28T04:00:00Z", "KXA-1", 0.1, 864, 10, 0, 40, ""),
            self._row("2026-09-28T04:00:30Z", "KXA-1", 0.1, 864, 10, 0, 40, ""),
            self._row("2026-09-28T04:01:00Z", "KXA-1", 0.2, 864, 10, 5, 40, 45),
            # a 2-hour outage: the gap is capped at MAX_DT
            self._row("2026-09-28T06:01:00Z", "KXA-1", 0.1, 864, 10, 0, 40, ""),
        ])
        out = dash.parse_cycle_file(path, keep_last=True)
        h4 = int(_ts("2026-09-28T04:00:00Z") // 3600)
        h6 = int(_ts("2026-09-28T06:00:00Z") // 3600)
        # cycle 2: 0.1 * 86.4/day over 30s; cycle 3: 0.2 * 86.4/day over 30s
        self.assertAlmostEqual(out["hourly"]["KXA-1"][h4], 0.1 * 864 * 30 / 86400 + 0.2 * 864 * 30 / 86400)
        self.assertAlmostEqual(out["hourly"]["KXA-1"][h6], 0.1 * 864 * dash.MAX_DT / 86400)
        # resting dollars: 10 bid @ 40c = $4; plus 5 ask @ 45 (a NO bid at 55c) = $2.75
        self.assertAlmostEqual(out["rest"]["KXA-1"][h4], 4.0 * 30 + 6.75 * 30)
        self.assertEqual(len(out["cycles"]), 4)
        self.assertEqual(out["last"]["KXA-1"]["_ts"], _ts("2026-09-28T06:01:00Z"))

    def test_a_compressed_day_lists_and_parses_the_same(self):
        # R-261124-03: imm_log_retention gzips day files older than 35 days in place
        import imm_log_retention as ret
        path = self._write([
            self._row("2026-09-28T04:00:00Z", "KXA-1", 0.1, 864, 10, 0, 40, ""),
            self._row("2026-09-28T04:00:30Z", "KXA-1", 0.1, 864, 10, 0, 40, ""),
            self._row("2026-09-28T04:01:00Z", "KXA-1", 0.2, 864, 10, 5, 40, 45),
        ])
        snap = os.path.join(self.dir, "selection_snapshot_2026-09-28.jsonl")
        with open(snap, "w", encoding="utf-8") as f:
            for ts in ("2026-09-28T04:00:00Z", "2026-09-28T05:00:00Z", "2026-09-28T05:00:00Z"):
                f.write(json.dumps({"ts": ts, "ticker": "KXA-1"}) + "\n")
        old = time.time() - 40 * 86400
        os.utime(path, (old, old))
        old_dir = dash.STATUS_DIR
        dash.STATUS_DIR = self.dir
        try:
            plain = dash.parse_cycle_file(path, keep_last=True)
            rows = list(dash.iter_jsonl(snap))
            last = dash.read_last_snapshot()
            for p in (path, snap):
                self.assertEqual(ret.compress_file(p)["action"], "compressed")
            got = dash.day_files("cycle_log", "csv", "0000-00-00")
            self.assertEqual(got, [("2026-09-28", path + ".gz")])
            self.assertEqual(dash.parse_cycle_file(path + ".gz", keep_last=True), plain)
            self.assertEqual(list(dash.iter_jsonl(snap + ".gz")), rows)
            self.assertEqual(dash.read_last_snapshot(), last)
            self.assertEqual(len(last[0]), 2)
            self.assertTrue(dash.file_complete("2026-09-28", path + ".gz", time.time()))
        finally:
            dash.STATUS_DIR = old_dir

    def test_half_written_last_cycle_falls_back(self):
        rows = []
        for t in ("KXA-1", "KXB-1", "KXC-1", "KXD-1"):
            rows.append(self._row("2026-09-28T04:00:00Z", t, 0.1, 100))
        for t in ("KXA-1", "KXB-1", "KXC-1", "KXD-1"):
            rows.append(self._row("2026-09-28T04:00:30Z", t, 0.1, 100))
        rows.append(self._row("2026-09-28T04:01:00Z", "KXA-1", 0.1, 100))   # partial
        out = dash.parse_cycle_file(self._write(rows), keep_last=True)
        self.assertEqual(len(out["last"]), 4)
        self.assertEqual(out["last"]["KXD-1"]["_ts"], _ts("2026-09-28T04:00:30Z"))

    def test_fine_keeps_each_cycle_from_fine_from(self):
        path = self._write([
            self._row("2026-09-28T04:00:00Z", "KXA-1", 0.1, 864),
            self._row("2026-09-28T04:00:30Z", "KXA-1", 0.1, 864),
            self._row("2026-09-28T04:01:00Z", "KXA-1", 0.2, 864),
        ])
        self.assertEqual(dash.parse_cycle_file(path)["fine"], {})
        out = dash.parse_cycle_file(path, fine_from=_ts("2026-09-28T04:00:30Z"))
        # each cycle's accrual under its own whole-second stamp, the same
        # amounts the hourly bucket sums
        self.assertEqual(sorted(out["fine"]["KXA-1"]), [int(_ts("2026-09-28T04:00:30Z")),
                                                       int(_ts("2026-09-28T04:01:00Z"))])
        self.assertAlmostEqual(out["fine"]["KXA-1"][int(_ts("2026-09-28T04:01:00Z"))], 0.2 * 864 * 30 / 86400)
        h4 = int(_ts("2026-09-28T04:00:00Z") // 3600)
        self.assertAlmostEqual(sum(out["fine"]["KXA-1"].values()), out["hourly"]["KXA-1"][h4])
        late = dash.parse_cycle_file(path, fine_from=_ts("2026-09-28T04:00:45Z"))
        self.assertEqual(list(late["fine"]["KXA-1"]), [int(_ts("2026-09-28T04:01:00Z"))])


    def test_rs_keeps_each_hours_first_resting_cycle(self):
        # the Events section's run starts: the first cycle of each hour with
        # an order resting (a cycle is credited when the next one arrives)
        path = self._write([
            self._row("2026-09-28T04:00:00Z", "KXA-1", 0.1, 864, 0, 0),
            self._row("2026-09-28T04:10:00Z", "KXA-1", 0.1, 864, 0, 0),
            self._row("2026-09-28T04:20:00Z", "KXA-1", 0.1, 864, 10, 0, 40, ""),
            self._row("2026-09-28T04:30:00Z", "KXA-1", 0.1, 864, 10, 0, 40, ""),
            self._row("2026-09-28T05:05:00Z", "KXA-1", 0.1, 864, 10, 0, 40, ""),
        ])
        out = dash.parse_cycle_file(path)
        h4 = int(_ts("2026-09-28T04:00:00Z") // 3600)
        self.assertEqual(out["rs"]["KXA-1"], {h4: int(_ts("2026-09-28T04:20:00Z")),
                                              h4 + 1: int(_ts("2026-09-28T05:05:00Z"))})

class NewEventGroupTests(unittest.TestCase):
    NOW = _ts("2026-09-28T20:00:00Z")

    def _ev(self, ev, launched_h_ago, pool=100.0, end_h=48, **kw):
        r = {"ev": ev, "ser": ev.split("-")[0], "fam": "Other prints", "grp": "x", "what": "",
             "n": 3, "pool": pool, "start": self.NOW - launched_h_ago * 3600,
             "end": self.NOW + end_h * 3600, "launched": self.NOW - launched_h_ago * 3600,
             "bot": "not allowlisted", "q": 0, "sel": 0, "est_now": 0.0,
             "series_first": self.NOW - launched_h_ago * 3600}
        r.update(kw)
        return r

    def test_left_is_pool_times_time_remaining(self):
        g = dash.new_event_groups([self._ev("KXNEW-1", 2, pool=240, end_h=12)],
                                  self.NOW - 24 * 3600, self.NOW)[0]
        self.assertAlmostEqual(g["left"], 120.0)

    def test_routine_relisting(self):
        rows = [self._ev("KXRAIN-26SEP29", 2, series_first=self.NOW - 30 * 86400)]
        g = dash.new_event_groups(rows, self.NOW - 24 * 3600, self.NOW)[0]
        self.assertTrue(g["routine"])

    def test_promising_needs_real_dollars(self):
        rows = [self._ev("KXGOOD-1", 3, g_est=4.0, g_yld=0.03, g_reason="not in allowlist"),
                self._ev("KXTINY-1", 3, g_est=0.4, g_yld=0.05, g_reason="not in allowlist"),
                self._ev("KXHALF-1", 3, g_est=1.6, g_yld=0.025, g_reason="not in allowlist")]
        flags = {g["ser"]: g["flag"] for g in dash.new_event_groups(rows, self.NOW - 86400, self.NOW)}
        self.assertEqual(flags["KXGOOD"], "promising")
        self.assertEqual(flags["KXTINY"], "")                # high ROI on a $0.40 book
        self.assertEqual(flags["KXHALF"], "promising")       # half the bar at >= 2%/day

    def test_unestimated_pool_and_exclusions(self):
        rows = [self._ev("KXBIG-1", 3, pool=500, end_h=48),                   # $1,000 left
                self._ev("KXFX15M-1", 1, pool=480, end_h=0.2,
                         g_reason="excluded family (open-scan)"),
                self._ev("KXBLK-1", 1, pool=5000, bot="blocked (config)"),
                self._ev("KXQUO-1", 1, pool=5000, q=3, sel=3)]
        flags = {g["ser"]: g["flag"] for g in dash.new_event_groups(rows, self.NOW - 86400, self.NOW)}
        self.assertEqual(flags["KXBIG"], "unestimated pool")
        self.assertEqual(flags["KXFX15M"], "")               # deliberate + 12 min left
        self.assertEqual(flags["KXBLK"], "")                 # launcher blocklist
        self.assertEqual(flags["KXQUO"], "")                 # already quoting

    def test_window_cut_and_expired(self):
        rows = [self._ev("KXOLD-1", 30), self._ev("KXDONE-1", 1, end_h=-1)]
        self.assertEqual(dash.new_event_groups(rows, self.NOW - 24 * 3600, self.NOW), [])


class FillsDedupeTests(unittest.TestCase):
    def test_duplicate_fill_ids_count_once(self):
        d = tempfile.mkdtemp()
        old = dash.STATUS_DIR
        try:
            dash.STATUS_DIR = d
            row = {"ts": 1790640067, "fill_id": "abc", "ticker": "KXA-1", "our_book_side": "bid",
                   "yes_price_cents": 50, "count": 3, "pos_before": 0, "pos_after": 3}
            for day in ("2026-09-28", "2026-09-29"):          # written into both day files
                with open(os.path.join(d, f"fills_{day}.jsonl"), "w", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")
            self.assertEqual(len(dash.load_fills("2026-09-01")), 1)
        finally:
            dash.STATUS_DIR = old
            shutil.rmtree(d, ignore_errors=True)


class RealizedDedupeTests(unittest.TestCase):
    """Two bots ran on 2026-12-17 and both booked the same settlements (37 rows,
    $1,768.04): the dashboard counts each booking once (Jack 2026-12-18: "Yes")."""

    A = {"ts": "2026-12-17T13:46:56+00:00", "ticker": "KXHOBHOME-30NOV26-GT1217500",
         "event_ticker": "KXHOBHOME-30NOV26", "realized_delta_dollars": 188.1,
         "realized_total_dollars": 188.1, "pos_after": 0.0, "run_id": "3cf29701"}

    def _load(self, rows, env=None, dropped=None):
        d = tempfile.mkdtemp()
        old = dash.STATUS_DIR
        try:
            dash.STATUS_DIR = d
            by = {}
            for r in rows:
                by.setdefault(r["ts"][:10], []).append(r)
            for day, rs in by.items():
                with open(os.path.join(d, f"realized_{day}.jsonl"), "w", encoding="utf-8") as f:
                    for r in rs:
                        f.write(json.dumps(r) + "\n")
            with mock.patch.dict(os.environ, env or {}), mock.patch.object(dash, "log", lambda *a, **k: None):
                if env is None:
                    os.environ.pop("IMM_DASH_REALIZED_DEDUPE", None)
                return dash.load_realized("2026-09-01", dropped=dropped)
        finally:
            dash.STATUS_DIR = old
            shutil.rmtree(d, ignore_errors=True)

    def test_the_second_bots_booking_of_the_same_settlement_is_left_out(self):
        b = dict(self.A, ts="2026-12-17T13:47:34+00:00", run_id="d3be0d67")
        dropped = []
        out = self._load([self.A, b], dropped=dropped)
        self.assertEqual([(t, d) for _ts, t, _ev, d in out], [("KXHOBHOME-30NOV26-GT1217500", 188.1)])
        self.assertEqual([(t, d, run) for _ts, t, d, run in dropped],
                         [("KXHOBHOME-30NOV26-GT1217500", 188.1, "d3be0d67")])

    def test_a_third_run_inside_the_window_is_left_out_too(self):
        b = dict(self.A, ts="2026-12-17T13:47:34+00:00", run_id="d3be0d67")
        c = dict(self.A, ts="2026-12-17T14:10:00+00:00", run_id="ee87c2ea")
        self.assertEqual(len(self._load([self.A, b, c])), 1)

    def test_one_run_booking_twice_is_two_bookings(self):
        # the same run, the same delta: its running total moves on, and even a row
        # identical in every field is the run's own second booking
        b = dict(self.A, ts="2026-12-17T13:50:00+00:00")
        self.assertEqual(len(self._load([self.A, b])), 2)

    def test_another_run_with_a_different_total_position_or_delta_is_kept(self):
        base = dict(self.A, ts="2026-12-17T13:47:34+00:00", run_id="d3be0d67")
        for change in ({"realized_total_dollars": 376.2}, {"pos_after": -50.0},
                       {"realized_delta_dollars": 188.0}, {"ticker": "KXHOBHOME-30NOV26-GT1290000"}):
            with self.subTest(change=change):
                self.assertEqual(len(self._load([self.A, dict(base, **change)])), 2)

    def test_the_same_row_past_the_window_is_kept(self):
        # 33 h later (KXDPRESPRIMARY-28MI-JTAL, 12/17 -> 12/18): not this rule's to judge
        late = dict(self.A, ts="2026-12-17T14:17:00+00:00", run_id="d3be0d67")
        self.assertEqual(len(self._load([self.A, late])), 2)
        edge = dict(self.A, ts="2026-12-17T14:16:56+00:00", run_id="d3be0d67")    # exactly 30 min
        self.assertEqual(len(self._load([self.A, edge])), 1)

    def test_rows_without_a_run_or_the_state_fields_are_never_judged(self):
        for drop in ("run_id", "pos_after", "realized_total_dollars"):
            with self.subTest(drop=drop):
                a = {k: v for k, v in self.A.items() if k != drop}
                b = dict(a, ts="2026-12-17T13:47:34+00:00")
                if drop != "run_id":
                    b["run_id"] = "d3be0d67"
                self.assertEqual(len(self._load([a, b])), 2)

    def test_a_zero_delta_is_never_a_repeat(self):
        a = dict(self.A, realized_delta_dollars=0.0, realized_total_dollars=0.0)
        b = dict(a, ts="2026-12-17T13:47:34+00:00", run_id="d3be0d67")
        self.assertEqual(len(self._load([a, b])), 2)

    def test_the_switch_keeps_every_row(self):
        b = dict(self.A, ts="2026-12-17T13:47:34+00:00", run_id="d3be0d67")
        self.assertEqual(len(self._load([self.A, b], env={"IMM_DASH_REALIZED_DEDUPE": "0"})), 2)

    def test_the_day_counts_the_settlement_once(self):
        # the rows as the page reads them: sorted, four fields, the kept one the earlier
        b = dict(self.A, ts="2026-12-17T13:44:00+00:00", run_id="d3be0d67")
        out = self._load([self.A, b])
        self.assertEqual(len(out), 1)
        self.assertEqual(len(out[0]), 4)
        self.assertAlmostEqual(out[0][0], _ts("2026-12-17T13:44:00Z"))
        self.assertAlmostEqual(sum(r[3] for r in out), 188.1)


class PageSwapTests(unittest.TestCase):
    """Jack 2026-11-28 (the Tailscale route): the page's tmp -> os.replace swap
    is retried while a reader holds imm_dashboard.html, instead of losing the
    build."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.page = os.path.join(self.dir, "imm_dashboard.html")
        with open(self.page, "w", encoding="utf-8") as f:
            f.write("old")
        with open(self.page + ".tmp", "w", encoding="utf-8") as f:
            f.write("new")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def test_first_try(self):
        self.assertEqual(dash.replace_retry(self.page + ".tmp", self.page), 0)
        with open(self.page, encoding="utf-8") as f:
            self.assertEqual(f.read(), "new")

    def test_waits_out_a_reader(self):
        calls = []
        real = os.replace

        def flaky(a, b):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(5, "Access is denied")
            return real(a, b)
        with mock.patch.object(dash.os, "replace", flaky), mock.patch.object(dash.time, "sleep"):
            self.assertEqual(dash.replace_retry(self.page + ".tmp", self.page), 2)
        with open(self.page, encoding="utf-8") as f:
            self.assertEqual(f.read(), "new")

    @unittest.skipUnless(os.name == "nt", "Windows sharing rule")
    def test_a_real_reader_on_windows(self):
        f = open(self.page, "rb")
        threading.Timer(0.5, f.close).start()
        self.assertGreater(dash.replace_retry(self.page + ".tmp", self.page, wait=0.2), 0)
        with open(self.page, encoding="utf-8") as g:
            self.assertEqual(g.read(), "new")

    def test_gives_up_after_the_tries(self):
        def always(a, b):
            raise PermissionError(5, "Access is denied")
        with mock.patch.object(dash.os, "replace", always), mock.patch.object(dash.time, "sleep"):
            with self.assertRaises(PermissionError):
                dash.replace_retry(self.page + ".tmp", self.page, tries=3)


class LoadJsonTests(unittest.TestCase):
    """Jack 2026-10-22 ("1"): the bot's tmp -> os.replace swap of
    imm_state.json failed whenever this task held the file through a parse."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "imm_state.json")
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"own_pos": {"KXA-1": 3}}, f)
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def test_the_file_is_closed_before_the_parse(self):
        handles = []
        real_open, real_loads = open, json.loads

        def spy_open(*a, **k):
            handles.append(real_open(*a, **k))
            return handles[-1]

        def spy_loads(s, *a, **k):
            self.assertTrue(handles and all(h.closed for h in handles))
            return real_loads(s, *a, **k)
        with mock.patch("builtins.open", spy_open), \
                mock.patch.object(dash.json, "loads", spy_loads):
            self.assertEqual(dash.load_json(self.path), {"own_pos": {"KXA-1": 3}})
        # the swap the bot makes right after a read now goes through
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"own_pos": {}}, f)
        os.replace(tmp, self.path)

    def test_a_locked_file_is_read_again(self):
        real_open, calls = open, []

        def locked_twice(*a, **k):
            calls.append(a[0])
            if len(calls) <= 2:
                raise PermissionError(13, "Access is denied")
            return real_open(*a, **k)
        with mock.patch("builtins.open", locked_twice), \
                mock.patch.object(dash.time, "sleep") as sl:
            self.assertEqual(dash.load_json(self.path), {"own_pos": {"KXA-1": 3}})
        self.assertEqual(len(calls), 3)
        self.assertEqual(sl.call_count, 2)

    def test_missing_bad_and_always_locked_files_fall_back(self):
        with mock.patch.object(dash.time, "sleep") as sl:
            self.assertEqual(dash.load_json(os.path.join(self.dir, "nope.json"), []), [])
            bad = os.path.join(self.dir, "bad.json")
            with open(bad, "w", encoding="utf-8") as f:
                f.write("{not json")
            self.assertEqual(dash.load_json(bad), {})
            self.assertEqual(sl.call_count, 0)                   # no retry for these
        with mock.patch("builtins.open", side_effect=PermissionError(13, "denied")), \
                mock.patch.object(dash.time, "sleep") as sl, \
                mock.patch.object(dash, "log") as lg:
            self.assertEqual(dash.load_json(self.path, {"d": 1}), {"d": 1})
        self.assertEqual(sl.call_count, dash.LOAD_TRIES - 1)
        self.assertIn("still locked", lg.call_args.args[0])


class RetimeTests(unittest.TestCase):
    """A realized row is written at the bot's next save, minutes after the
    cycle whose snapshot already shows the fill or settlement."""

    def test_rows_move_to_the_cycle_that_booked_them(self):
        b = dash.Builder(_ts("2026-09-30T03:00:00Z"), api=False, api_force=False)
        c = _ts("2026-10-01T02:04:43Z")                 # a full cycle's start
        b.cycles = [c - 43, c, c + 43]
        b.fills = [{"t": "KXA-1", "ts": c - 117, "cyc": c + 1.0},       # booked 1s into cycle c
                   {"t": "KXF-1", "ts": c + 50, "cyc": c + 60.0}]       # a fast-lane booking
        b.settlements = [{"t": "KXS-1", "ts": c + 20.0, "result": "yes"}]  # booked mid-cycle
        b.realized = [(c + 133.0, "KXA-1", "KXA", -7.0),                  # saved 2 min later
                      (c + 95.0, "KXF-1", "KXF", 1.0),
                      (c + 61.0, "KXS-1", "KXS", 2.0),
                      (c + 30.0, "KXN-1", "KXN", 3.0)]                    # nothing to anchor on
        b._retime_realized()
        eff = {t: ts for ts, t, _e, _d in b.realized}
        self.assertLess(eff["KXA-1"], c)            # inside the window that ends at cycle c's snapshot
        self.assertGreater(eff["KXF-1"], c)         # a fast-lane fill lands after that snapshot
        self.assertLess(eff["KXS-1"], c)            # the settlement too
        self.assertEqual(eff["KXN-1"], c + 30.0)


class MarkRuleTests(unittest.TestCase):
    """The dashboard's copy of incentive_mm's mark rule (touch_mark_cents)."""

    def test_two_sided_mid_and_wide_book(self):
        self.assertEqual(dash.touch_mark_cents(40, 44, 41), 42.0)
        # 50c+ wide: the last trade, clamped inside the touch
        self.assertEqual(dash.touch_mark_cents(1, 70, 20), 20.0)
        self.assertEqual(dash.touch_mark_cents(10, 70, 90), 70.0)
        self.assertEqual(dash.touch_mark_cents(1, 70, None), 35.5)      # no trade: the mid

    def test_one_sided_and_empty(self):
        self.assertEqual(dash.touch_mark_cents(5, None, 97), 97.0)      # max(last, bid)
        self.assertEqual(dash.touch_mark_cents(5, None, 3), 5.0)
        self.assertEqual(dash.touch_mark_cents(None, 30, 45), 30.0)     # min(last, ask)
        self.assertEqual(dash.touch_mark_cents(None, None, 61), 61.0)
        self.assertIsNone(dash.touch_mark_cents(5, None, None))

    def test_market_record_value(self):
        m = {"yes_bid_dollars": "0.0500", "yes_ask_dollars": "1.0000", "last_price_dollars": "0.9700"}
        self.assertEqual(dash.market_value_cents(m), (97.0, False))     # the $1.00 ask is no offer
        self.assertEqual(dash.market_value_cents({"result": "yes"}), (100.0, True))
        self.assertEqual(dash.market_value_cents({"result": "no"}), (0.0, True))
        self.assertEqual(dash.market_value_cents({"result": "scalar", "settlement_value_dollars": "0.2160"}),
                         (21.6, True))
        self.assertEqual(dash.market_value_cents({"result": "void"}), (None, True))
        self.assertEqual(dash.market_value_cents({"yes_bid_dollars": "0.4100", "yes_ask_dollars": "0.4300",
                                                  "last_price_dollars": "0.4300"}), (42.0, False))


class WorstCaseTests(unittest.TestCase):
    """event_worst_case: the worst P&L from the marks to settlement."""

    def test_threshold_ladder_nets_across_strikes(self):
        st = {"A": ("greater", 10.0, None, "binary"), "B": ("greater", 20.0, None, "binary"),
              "C": ("greater", 30.0, None, "binary")}
        hold = [("A", 10, 70), ("B", -10, 50), ("C", 5, 20)]
        w, g, how = dash.event_worst_case(hold, st)
        # outcomes: below 10 -3.00, 10-20 +7.00, 20-30 -3.00, above 30 +2.00
        self.assertAlmostEqual(w, -3.0)
        self.assertAlmostEqual(g, -7.0 - 5.0 - 1.0)
        self.assertEqual(how, "strikes")

    def test_strict_and_inclusive_boundaries(self):
        # long "> 10" and short ">= 10": they differ only AT 10 exactly
        st = {"A": ("greater", 10.0, None, "binary"), "B": ("greater_or_equal", 10.0, None, "binary")}
        w, _g, _h = dash.event_worst_case([("A", 10, 50), ("B", -10, 50)], st)
        self.assertAlmostEqual(w, -10.0)          # at exactly 10: B pays, A does not

    def test_point_brackets_short_both(self):
        st = {"E5": ("between", 38.5, 38.5, "binary"), "E6": ("between", 38.6, 38.6, "binary")}
        w, g, how = dash.event_worst_case([("E5", -10, 40), ("E6", -10, 40)], st)
        self.assertAlmostEqual(w, -2.0)           # one bracket pays: -6 + 4
        self.assertAlmostEqual(g, -12.0)
        w2, _g2, _h2 = dash.event_worst_case([("E5", 10, 40), ("E6", 10, 40)], st)
        self.assertAlmostEqual(w2, -8.0)          # neither pays

    def test_exclusive_names(self):
        st = {t: ("custom", None, None, "binary") for t in "ABC"}
        short = [("A", -10, 30), ("B", -10, 30)]
        self.assertAlmostEqual(dash.event_worst_case(short, st, me=True, n_event=3)[0], -4.0)
        self.assertAlmostEqual(dash.event_worst_case(short, st, me=True, n_event=3)[1], -14.0)
        long_all = [("A", 10, 30), ("B", 10, 30), ("C", 10, 30)]
        # holding every name: one of them wins, so nothing is lost
        self.assertAlmostEqual(dash.event_worst_case(long_all, st, me=True, n_event=3)[0], 0.0)
        # the event's size unknown: "none of them" stays a scenario
        self.assertAlmostEqual(dash.event_worst_case(long_all, st, me=True)[0], -9.0)

    def test_independent_unknown_and_scalar(self):
        st = {"A": ("custom", None, None, "binary"), "B": ("custom", None, None, "binary")}
        hold = [("A", -10, 30), ("B", -10, 30)]
        self.assertEqual(dash.event_worst_case(hold, st, me=False), (-14.0, -14.0, "independent"))
        self.assertEqual(dash.event_worst_case(hold, {"A": st["A"]}, me=True)[2], "unknown")
        lad = {"A": ("greater", 10.0, None, "binary"), "S": ("greater", 20.0, None, "scalar")}
        w, g, _h = dash.event_worst_case([("A", 10, 50), ("S", -10, 40)], lad)
        self.assertAlmostEqual(w, -5.0 - 6.0)     # the scalar is never netted
        self.assertAlmostEqual(g, -11.0)
        self.assertEqual(dash.event_worst_case([], {}), (0.0, 0.0, "flat"))


class ChangeLogTests(unittest.TestCase):
    def test_runs_that_change_code_or_imm_config(self):
        rows = [
            {"ts": "2026-09-30T10:00:00+00:00", "git_sha": "aaa", "config": {"IMM_X": "1", "OTHER": "a"}},
            {"ts": "2026-09-30T11:00:00+00:00", "git_sha": "aaa", "config": {"IMM_X": "1", "OTHER": "b"}},
            {"ts": "2026-09-30T12:00:00+00:00", "git_sha": "bbb", "config": {"IMM_X": "1"}},
            {"ts": "2026-09-30T13:00:00+00:00", "git_sha": "bbb", "config": {"IMM_X": "0", "IMM_GAS_TRIAL": "1"}},
        ]
        ch = dash.parse_changes(list(reversed(rows)))
        self.assertEqual(len(ch), 2)              # a non-IMM key or a plain restart is no change
        self.assertEqual((ch[0]["prev"], ch[0]["sha"], ch[0]["keys"]), ("aaa", "bbb", []))
        self.assertEqual(ch[1]["keys"], ["IMM_GAS_TRIAL", "IMM_X"])
        self.assertEqual(ch[1]["vals"]["IMM_X"], ["1", "0"])

    def test_family_by_name(self):
        self.assertEqual(dash.change_families("2958d2f imm Treasury gate: every Treasury market"),
                         ["Econ & rates"])
        self.assertIn("Gas & diesel", dash.change_families("IMM_GAS_TRIAL"))
        self.assertEqual(dash.change_families("imm dashboard: tile copy"), [])

    def test_only_imm_commits_tag_a_family(self):
        subj = ["f1df38b imm vercel gate: anchor the pre-D fair", "aaa1111 crypto fleets: shard-cash guard",
                "bbb2222 reports: CPI report marks", "ccc3333 Merge claude/x: IMM marks on wide books"]
        self.assertEqual(dash.imm_subjects(subj), [subj[0], subj[3]])
        self.assertEqual(dash.change_families(" ".join(dash.imm_subjects(subj[1:3]))), [])


class RealizationRollupTests(unittest.TestCase):
    FAM = staticmethod(lambda s: dash.family_of(s)[0])

    def test_raw_basis_when_the_calibration_has_it(self):
        cal = {"post_amendment": {"series": {
            "KXAAAGASD": {"credited": 50.0, "est": 80.0, "est_floor": 60.0, "n": 10},
            "KXDIESELW": {"credited": 10.0, "est": 20.0, "est_floor": 15.0, "n": 2}}},
            "series": {"KXAAAGASD": {"credited": 99.0, "est_floor": 1.0, "n": 1}}}
        r = dash.rollup_realization(cal, self.FAM)
        self.assertEqual(r["basis"], "raw")
        self.assertEqual(r["fams"]["Gas & diesel"], [60.0, 100.0, 12])

    def test_floored_basis_falls_back_to_the_lifetime_series(self):
        r = dash.rollup_realization({"series": {"KXRT": {"credited": 5.0, "est_floor": 4.0, "n": 3,
                                                         "factor": 1.25}}}, self.FAM)
        self.assertEqual(r["basis"], "floored")
        self.assertEqual(r["fams"]["Rotten Tomatoes"], [5.0, 4.0, 3])
        self.assertEqual(dash.rollup_realization(None, self.FAM)["fams"], {})


class FillDayTests(unittest.TestCase):
    """The "Fills through the day" section's hourly context (2026-10-03)."""

    def test_resting_dollars_average_per_family_per_hour(self):
        h = int(_ts("2026-10-02T14:00:00Z") // 3600)
        rest = {"KXA-26OCT-T1": {h: 3600 * 100.0, h + 5: 1.0},      # $100 all hour
                "KXA-26OCT-T2": {h: 1800 * 50.0},                    # $50 for half of it
                "KXB-26OCT-T1": {h - 1: 3600 * 40.0}}
        fam = {"KXA": "Fam A", "KXB": "Fam B"}
        out = dash.fill_day_payload(rest, lambda t: fam[t.split("-")[0]], h - 1, h + 2,
                                    now=(h + 2) * 3600.0)
        self.assertEqual(out["h0"], h - 1)
        self.assertEqual(out["rest"]["Fam A"], [0.0, 125.0, 0.0])   # h + 5 is out of range
        self.assertEqual(out["rest"]["Fam B"], [40.0, 0.0, 0.0])
        self.assertEqual(out["mult"], {})                          # no schedule given
        # the hour still running averages over its elapsed seconds
        out = dash.fill_day_payload({"KXA-1": {h: 900 * 80.0}}, lambda t: "Fam A", h, h + 1,
                                    now=h * 3600.0 + 900)
        self.assertEqual(out["rest"]["Fam A"], [80.0])

    def test_size_multiplier_follows_the_bot_rules(self):
        from datetime import date

        class FakeImm:
            SAT_SIZE_MULT = 1.5

            @staticmethod
            def global_hour_mults(d):
                return {h: (3.0 if d >= date(2026, 10, 5) else 2.0)
                        for h in range(9 if d >= date(2026, 10, 5) else 10)}

            @staticmethod
            def evening_hour_mults(d):
                return {h: 1.5 for h in range(18, 22)} if d >= date(2026, 10, 5) else {}

            @staticmethod
            def gated_sat_mult(d):
                return 2.0 if d >= date(2026, 10, 3) else 0.0

        fri = dash.long_dated_hour_mults(FakeImm, date(2026, 10, 2))
        self.assertEqual(fri[:10], [2.0] * 10)
        self.assertEqual(fri[10:], [1.0] * 14)
        self.assertEqual(dash.long_dated_hour_mults(FakeImm, date(2026, 9, 26))[0], 3.0)  # x2 x Sat x1.5
        sat = dash.long_dated_hour_mults(FakeImm, date(2026, 10, 3))
        self.assertEqual((sat[0], sat[12]), (4.0, 2.0))                                  # gated Sat x2
        mon = dash.long_dated_hour_mults(FakeImm, date(2026, 10, 5))
        self.assertEqual((mon[8], mon[9], mon[18], mon[22]), (3.0, 1.0, 1.5, 1.0))
        # the payload carries one row per ET day from FILL_DAY_MULT_FROM on
        h0 = int(_ts("2026-09-10T04:00:00Z") // 3600)
        out = dash.fill_day_payload({}, lambda t: "x", h0, h0 + 72, now=(h0 + 72) * 3600.0,
                                    mult_of=lambda d: dash.long_dated_hour_mults(FakeImm, d))
        self.assertEqual(sorted(out["mult"]), ["2026-09-12"])


class SeriesSizeTests(unittest.TestCase):
    """Each series' size for the portfolio email's DOUBLE DOWN (Jack
    2026-10-29: "i had already 1.5x'ed these. is the daily email saying i
    should double down again?")."""

    def test_sizes_follow_the_bot_rules(self):
        class FakeImm:
            LEVELS = [(0, 20)]
            overrides = {"KXRT": 3.0}                      # a family size
            ladders = {"KXLAD": 15}                        # a hand ladder, x1
            parents = {"KXHIGHNY": "KXHIGHFAMILY"}         # a member, cloned at refresh
            loaded = []
            logged = []

            @classmethod
            def log(cls, msg):
                cls.logged.append(msg)

            @classmethod
            def load_hight_fair(cls):
                cls.loaded.append("high")

            @classmethod
            def ensure_family_override(cls, s):
                if s in cls.parents:
                    cls.overrides[s] = 5.0
                    FakeImm.log(f"[IMM] {s}: family override inherited")   # the module's global

            @classmethod
            def series_side_max(cls, s):
                return cls.ladders.get(s, 20)

            @classmethod
            def applied_mention_mult(cls, s):
                if s == "KXBAD":
                    raise KeyError(s)
                return cls.overrides.get(s, 1.0) * cls.size_test_mult(s)

            @staticmethod
            def size_test_mult(s):
                return 1.5 if s == "KXTEST" else 1.0

        out = dash.series_sizes(FakeImm, {"KXRT", "KXLAD", "KXHIGHNY", "KXTEST", "KXBAD"})
        self.assertEqual(out, {"KXHIGHNY": [5.0, 1.0], "KXLAD": [0.75, 1.0], "KXRT": [3.0, 1.0],
                               "KXTEST": [1.5, 1.5]})
        self.assertEqual(FakeImm.loaded, ["high"])         # the temp members, before the clone
        # the clones log nothing on the page's log; the bot's log is back after
        self.assertEqual(FakeImm.logged, [])
        FakeImm.log("after")
        self.assertEqual(FakeImm.logged, ["after"])
        self.assertEqual(dash.series_sizes(None, {"KXRT"}), {})


class AccountCardTests(unittest.TestCase):
    """Jack 2026-10-29: "in imm_dashboard.html#health also show a small view
    of total account value, and net from crypto, weather, and other (similar
    to the daily portfolio digest email)" -- the portfolio email's own read,
    live, beside the days each morning's email kept."""

    NOW = _ts("2026-10-29T23:30:00Z")          # 7:30 PM ET

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self._old = (dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR)
        dash.STATUS_DIR = os.path.join(self.root, "incentive-mm")
        dash.DASH_DIR = os.path.join(dash.STATUS_DIR, "dashboard")
        dash.CACHE_DIR = os.path.join(dash.DASH_DIR, "cache")
        os.makedirs(dash.CACHE_DIR)
        os.makedirs(os.path.join(self.root, "portfolio-digest"))

    def tearDown(self):
        dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR = self._old
        shutil.rmtree(self.root, ignore_errors=True)

    def test_without_kalshi_reads_the_card_has_the_emails_days(self):
        store = {f"2026-10-{d}": {"day": float(d), "bots": []} for d in range(20, 30)}
        with open(os.path.join(self.root, "portfolio-digest", "day_by_bot.json"), "w",
                  encoding="utf-8") as f:
            json.dump(store, f)
        a = dash.Builder(self.NOW, api=False, api_force=False)._account({})
        self.assertIsNone(a["live"])
        self.assertTrue(a["off"])
        self.assertEqual([e["date"] for e in a["email"]], [f"2026-10-{d}" for d in range(23, 30)])
        self.assertEqual(a["email"][-1]["day"], 29.0)
        os.remove(os.path.join(self.root, "portfolio-digest", "day_by_bot.json"))
        self.assertEqual(dash.Builder(self.NOW, api=False, api_force=False)._account({})["email"], [])

    @staticmethod
    def _pf():
        def row(ev, day):
            return {"event": ev, "day": day, "realized": day, "value_d": 0.0,
                    "value_now": 0.0, "note": ""}
        # since 7am: the IMM's rain -100, a crypto fleet +20, the high-temp bot
        # -30, a mention bot +5; perps -4, subaccount 1 +10, subaccount 2 -4
        return {"today": "2026-10-29", "first_run": False, "mark_basis": "last",
                "rows": [row("KXRAIN-26OCT29", -100.0), row("KXBTCD-26OCT2917", 20.0),
                         row("KXHIGHNY-26OCT29", -30.0), row("KXNBAMENTION-26OCT29LAL", 5.0)],
                "prior": {"equity_kalshi": 40000.0, "perps_equity": 100.0, "subs_equity": 1204.0,
                          "subs": {"1": 300.0, "2": 904.0}, "created_utc": "2026-10-29T11:00:02Z"},
                "equity_kalshi": 40500.0, "cash": 20000.0, "kalshi_positions_value": 20500.0,
                "perps_equity": 96.0, "perps": {"equity": 96.0, "positions": []},
                "subs_equity": 1210.0, "subs": {"accounts": {1: 310.0, 2: 900.0}, "moves": []},
                "sub_moves": 0.0, "sub_moves_by": {}, "account_value": 41806.0, "unpaid": None,
                "no_trade_cash": 0.0, "net_transfers": 0.0, "collateral_d": 0.0,
                "total_profit": 13306.0, "snapshot": {"created_utc": "2026-10-29T23:30:00Z"}}

    def test_the_live_read_is_the_digests_own(self):
        import send_portfolio_digest as spd
        calls = []

        def build(now_utc, prior_before=None, with_unpaid=True):
            calls.append((prior_before, with_unpaid))
            print("2026-10-29 23:30:01Z positions: 4 unsettled events")
            print("2026-10-29 23:30:02Z ! perps balance read failed: HTTP 503")
            return self._pf()

        D = {"markets": {"KXRAIN-26OCT29-NYC": {"ev": "KXRAIN-26OCT29", "pos": 3.0}}, "days": {}}
        out = io.StringIO()
        with mock.patch.object(spd, "build_portfolio", build), \
                mock.patch.object(spd, "_SERIES_CATS", {}), contextlib.redirect_stdout(out):
            a = dash.account_now(D, self.NOW)
        self.assertEqual(out.getvalue(), "")            # the digest's log stays out
        self.assertEqual(calls, [("2026-10-30", False)])  # from this morning's snapshot, no scan
        self.assertEqual(a["warn"], ["! perps balance read failed: HTTP 503"])
        self.assertEqual([b[:2] for b in a["bots"]],
                         [["IMM", -100.0], ["Crypto", 16.0], ["Weather", -34.0], ["Other", 15.0]])
        self.assertEqual((a["day"], a["resid"], a["value"], a["app"]), (502.0, 605.0, 41806.0, 40596.0))
        self.assertEqual(a["since"], _ts("2026-10-29T11:00:02Z"))


class LastTradeBasisTests(unittest.TestCase):
    """Jack 2026-10-29: "have the dash price open positions at last traded,
    instead of Valued at the mid to be consistent" -- a position is valued at
    Kalshi's last trade once the snapshots carry it, the change of basis is
    no P&L, and the mark-outs stay on the bot's mark. Back 2026-11-09 ("if
    kalshi uses last-traded then conform to last-traded"): these fixtures
    sit on 10/30, so LAST_TRADE_FROM is moved before them; the real cutoff's
    own test is the last one."""

    NOW = _ts("2026-10-30T20:00:00Z")

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = (dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR)
        self._old_from = dash.LAST_TRADE_FROM
        dash.LAST_TRADE_FROM = 0.0
        dash.STATUS_DIR = self.dir
        dash.DASH_DIR = os.path.join(self.dir, "dashboard")
        dash.CACHE_DIR = os.path.join(dash.DASH_DIR, "cache")
        for d in ("2026-10-29", "2026-10-30"):
            with open(os.path.join(self.dir, f"cycle_log_{d}.csv"), "w", encoding="utf-8",
                      newline="") as f:
                f.write(",".join(dash._CYCLE_FIELDS) + "\n")
                for ts in (f"{d}T04:00:00Z", f"{d}T04:00:30Z"):
                    f.write(",".join(str(x) for x in CycleParseTests._row(
                        ts, "KXA-1", 0.1, 864, 10, 10, 50, 52)) + "\n")
        # held 10 @ 40 all day on a 50c mid; the bot starts recording the last
        # trade at 12:03Z (60), which then moves to 65
        self._marks("2026-10-30", [("03:58", 50), ("04:03", 50), ("11:58", 50),
                                   ("12:03", 50, 60), ("16:03", 51, 65), ("19:58", 52, 65)])
        fill = {"ts": _ts("2026-10-30T11:30:00Z"), "fill_id": "f1", "ticker": "KXA-1",
                "event_ticker": "KXA", "side": "yes", "action": "buy", "count": 1,
                "yes_price_cents": 48, "is_taker": False, "our_book_side": "bid",
                "is_pad": False, "pos_before": 10, "pos_after": 11}
        with open(os.path.join(self.dir, "fills_2026-10-30.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(fill) + "\n")
        with open(os.path.join(self.dir, "imm_state.json"), "w", encoding="utf-8") as f:
            json.dump({"selected_tickers": ["KXA-1"], "own_pos": {"KXA-1": 10},
                       "own_avg": {"KXA-1": 40}}, f)
        with open(os.path.join(self.dir, "status_incentive_mm.json"), "w", encoding="utf-8") as f:
            json.dump({"updated_at": "2026-10-30T19:59:00Z", "mode": "LIVE"}, f)

    def tearDown(self):
        dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR = self._old
        dash.LAST_TRADE_FROM = self._old_from
        shutil.rmtree(self.dir, ignore_errors=True)

    def _marks(self, day, snaps):
        with open(os.path.join(self.dir, f"marks_{day}.jsonl"), "w", encoding="utf-8") as f:
            for s in snaps:
                r = {"ts": f"{day}T{s[0]}:00+00:00", "ticker": "KXA-1", "series": "KXA",
                     "event_ticker": "KXA", "pos": 10, "avg_cents": 40, "mark_cents": s[1],
                     "realized_dollars": 0.0}
                if len(s) > 2:
                    r["last_cents"] = s[2]
                f.write(json.dumps(r) + "\n")

    def test_the_parser_values_at_the_last_trade_and_finds_the_switch(self):
        q = {"k": ("KXA-1", _ts("2026-10-30T12:00:00Z"), 900)}
        val = dash.parse_marks_file(os.path.join(self.dir, "marks_2026-10-30.jsonl"),
                                    keep_hours=True, queries=q)
        self.assertEqual(val["last"][1]["KXA-1"][2], 65.0)
        self.assertEqual(val["last_mids"], {"KXA-1": 52.0})
        self.assertEqual(val["switch"], (_ts("2026-10-30T12:03:00Z"), {"KXA-1": (1.0, 10.0)}))
        self.assertEqual(val["lastkey"][:2], (False, True))
        self.assertEqual(q["k"][1], 50.0)                # the mark-out reads the mark

    def test_the_switch_is_no_pnl_and_the_last_trade_is_the_value(self):
        b = dash.Builder(self.NOW, api=False, api_force=False)
        m = b.build()
        self.assertEqual(m["last_from"], round(_ts("2026-10-30T12:03:00Z")))
        a = m["markets"]["KXA-1"]
        self.assertEqual(a["mark"], 65.0)
        self.assertAlmostEqual(a["u"], 10 * (65 - 40) / 100, places=6)
        # today: 50 -> 50 on the mark before the switch, 60 -> 65 after it; the
        # switch's 50 -> 60 (+$1.00) is the change of basis, no P&L
        w = a["w"]["today"]
        self.assertAlmostEqual(w["pnl"], 10 * (65 - 60) / 100, places=6)
        self.assertAlmostEqual(m["curves"]["today"][-1][2], 0.5, places=2)
        day = next(r for r in m["history"] if r["d"] == "2026-10-30")
        self.assertAlmostEqual(day["pnl"], 0.5, places=2)
        # the mark-outs stay on the bot's mark: bought 1 @ 48, mark 50 at 12:03
        self.assertAlmostEqual(w["mk"], 1 * (50 - 48) / 100, places=6)
        self.assertEqual(b.now_values["KXA-1"], (52.0, "held"))

    def test_a_switch_between_two_files_is_found(self):
        self._marks("2026-10-29", [("04:03", 50), ("23:58", 50)])
        self._marks("2026-10-30", [("00:03", 50, 60), ("19:58", 52, 65)])
        b = dash.Builder(self.NOW, api=False, api_force=False)
        b.load()
        self.assertEqual(b.switch, (_ts("2026-10-30T00:03:00Z"), {"KXA-1": (1.0, 10.0)}))
        # a window from before it to after it leaves the +$1.00 out
        mk, _e = b.window_markets(_ts("2026-10-29T20:00:00Z"), self.NOW)
        self.assertAlmostEqual(mk["KXA-1"]["pnl"], 0.5, places=6)

    def test_the_reverted_deploys_rows_stay_on_the_mark(self):
        # the 10/29 deploy wrote last_cents 02:18-02:31Z 10/30 and was
        # reverted: those rows are valued at the mark, so the switch is the
        # first snapshot at or after the real cutoff
        dash.LAST_TRADE_FROM = self._old_from
        self.assertEqual(dash.LAST_TRADE_FROM, _ts("2026-11-09T00:00:00Z"))
        path = os.path.join(self.dir, "marks_2026-10-30.jsonl")
        val = dash.parse_marks_file(path, keep_hours=False)
        self.assertIsNone(val["switch"])
        self.assertEqual(val["last"][1]["KXA-1"][2], 52.0)      # the mark
        self.assertEqual(val["lastkey"][:2], (False, False))
        self._marks("2026-11-10", [("02:13", 50), ("02:18", 50, 60), ("03:03", 51, 65)])
        val = dash.parse_marks_file(os.path.join(self.dir, "marks_2026-11-10.jsonl"),
                                    keep_hours=False)
        self.assertEqual(val["switch"], (_ts("2026-11-10T02:18:00Z"), {"KXA-1": (1.0, 10.0)}))
        self.assertEqual(val["last"][1]["KXA-1"][2], 65.0)


class RenderTests(unittest.TestCase):
    def test_data_cannot_close_the_script_tag(self):
        page = dash.render({"x": "</script><script>alert(1)</script>", "timing": {}})
        body = page.split("const D = ", 1)[1]
        self.assertNotIn("</script><script>alert", body.split("\n", 1)[0])
        self.assertIn("<\\/script>", body.split("\n", 1)[0])


class EventRunsTests(unittest.TestCase):
    """Jack 2026-11-14: "add a section of running events quoted
    chronologically by recency"."""

    H = int(_ts("2026-11-14T00:00:00Z") // 3600)

    def runs(self, rest, rs=None, now_h=20):
        return dash.event_runs(rest, rs or {}, lambda t: t.rsplit("-", 1)[0],
                               (self.H + now_h) * 3600.0 + 600, gap_h=3)

    def test_the_newest_run_with_short_gaps_bridged(self):
        H = self.H
        rest = {"KXA-1": {H + 1: 3600.0, H + 2: 3600.0,
                          # 3 idle hours (H+3..H+5): a new run from H+6
                          H + 6: 900.0, H + 7: 3600.0,
                          # 2 idle hours (the Thursday pause): the same run
                          H + 10: 3600.0},
                "KXA-2": {H + 6: 0.0}}
        rs = {"KXA-1": {H + 6: (H + 6) * 3600 + 2700}}
        r = self.runs(rest, rs)["KXA"]
        self.assertEqual(r["since"], (H + 6) * 3600.0 + 2700)
        self.assertTrue(r["exact"])
        self.assertEqual(r["first"], (H + 1) * 3600.0)         # no rs for H+1, next hour full
        self.assertTrue(r["older"])                           # the history's first hour

    def test_without_rs_the_start_is_estimated_from_the_first_hours_share(self):
        H = self.H
        rest = {"KXB-1": {H + 4: 900.0, H + 5: 3600.0}, "KXC-1": {H + 2: 7200.0}}
        out = self.runs(rest)
        self.assertEqual(out["KXB"]["since"], (H + 5) * 3600.0 - 900.0)   # a quarter of H+4
        self.assertFalse(out["KXB"]["exact"])
        self.assertFalse(out["KXB"]["older"])
        # no full hour after it: the hour's start
        late = self.runs({"KXD-1": {H + 20: 100.0}, "KXC-1": {H + 2: 1.0}})["KXD"]
        self.assertEqual(late["since"], (H + 20) * 3600.0)
        # several markets: the event's earliest
        two = self.runs({"KXE-1": {H + 8: 10.0}, "KXE-2": {H + 8: 10.0}, "KXC-1": {H: 1.0}},
                        {"KXE-1": {H + 8: (H + 8) * 3600 + 900}, "KXE-2": {H + 8: (H + 8) * 3600 + 60}})
        self.assertEqual(two["KXE"]["since"], (H + 8) * 3600.0 + 60)


def _day_row(**kw):
    """A daily_markets row (DAY_FIELDS order) from keyword values."""
    base = dict.fromkeys(dash.DAY_FIELDS, 0)
    base.update(pos0=None, pos1=None, mk0=None, mk1=None)
    base.update(kw)
    return [base[k] for k in dash.DAY_FIELDS]


def _archive_day(root, iso, rows, ok=True):
    d = datetime.strptime(iso, "%Y-%m-%d").date()
    from datetime import timedelta
    s, e = dash.et_midnight(d), dash.et_midnight(d + timedelta(days=1))
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, iso + ".json"), "w", encoding="utf-8") as f:
        json.dump({"v": 1, "s": s, "e": e, "ok": ok, "f": list(dash.DAY_FIELDS),
                   "fx": list(dash.FX_KEYS), "m": rows}, f)
    return s, e


class DayArchiveTests(unittest.TestCase):
    """Since inception (Jack 2026-11-23: "also add a since inception"; 11/24:
    "yes do it overnight"): full ET days saved once, summed later."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = (dash.CACHE_DIR, dash.DAY_ARCHIVE_DIR, dash.DAY_FILES_LAST, dash.STATUS_DIR)
        dash.CACHE_DIR = os.path.join(self.dir, "cache")
        dash.DAY_ARCHIVE_DIR = None
        self.root = dash.day_archive_dir()

    def tearDown(self):
        dash.CACHE_DIR, dash.DAY_ARCHIVE_DIR, dash.DAY_FILES_LAST, dash.STATUS_DIR = self._old
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_archive_dir_follows_the_cache(self):
        self.assertEqual(self.root, os.path.join(self.dir, "cache", "day_archive"))

    def test_only_full_days_are_saved_and_rewritten_on_change(self):
        from datetime import date
        y0, t0 = dash.et_midnight(date(2026, 9, 27)), dash.et_midnight(date(2026, 9, 28))
        days = {
            "2026-09-27": {"s": y0, "e": t0, "ok": True, "m": {"KXA-1": _day_row(rew=1.5)}},
            "2026-09-28": {"s": t0, "e": t0 + 3600, "ok": True, "m": {"KXA-1": _day_row(rew=0.1)}},
        }
        self.assertEqual(dash.archive_days(days), ["2026-09-27"])
        self.assertEqual(dash.archived_days(), {"2026-09-27"})
        self.assertEqual(dash.archive_days(days), [])             # unchanged: no write
        days["2026-09-27"]["m"]["KXA-1"] = _day_row(rew=1.75)      # a later build knows more
        self.assertEqual(dash.archive_days(days), ["2026-09-27"])
        # the backfill writes only the days it is given
        self.assertEqual(dash.archive_days(days, only=set()), [])

    def test_dst_day_is_full(self):
        from datetime import date
        s, e = dash.et_midnight(date(2026, 11, 1)), dash.et_midnight(date(2026, 11, 2))
        self.assertEqual(e - s, 25 * 3600)
        self.assertTrue(dash.full_day("2026-11-01", {"s": s, "e": e}))
        self.assertFalse(dash.full_day("2026-11-01", {"s": s, "e": e - 3600}))

    def test_inception_base_sums_the_days_before_the_window(self):
        s1, e1 = _archive_day(self.root, "2026-07-20", {
            "KXA-1": _day_row(rew=2.0, rest=10.0),
            "KXOLD-1": _day_row(rew=0.5, pnl=-1.0, fills=2, cts=20, usd=9.0, settled="settled NO",
                                fx=[0.1, 20, 0.2, 20, 0.3, 20, 0.4, 20]),
        }, ok=False)
        _archive_day(self.root, "2026-09-10", {"KXA-1": _day_row(rew=1.0, pnl=3.0, du=2.0, real=1.0)})
        _archive_day(self.root, "2026-10-30", {"KXA-1": _day_row(rew=100.0)})   # inside the window
        sums, dtot = dash.inception_base("2026-10-26")
        ix = {k: i for i, k in enumerate(dash.INC_SUM)}
        self.assertEqual(sorted(dtot), ["2026-07-20", "2026-09-10"])
        self.assertAlmostEqual(sums["KXA-1"][ix["rew"]], 3.0)
        self.assertAlmostEqual(sums["KXA-1"][ix["pnl"]], 3.0)
        self.assertAlmostEqual(sums["KXA-1"][ix["rest_s"]], 10.0 * (e1 - s1))
        self.assertEqual(sums["KXOLD-1"][-1], "settled NO")
        self.assertAlmostEqual(sums["KXOLD-1"][ix["mt"]], 0.4)
        self.assertEqual(dtot["2026-07-20"][:3], [2.5, -1.0, False])
        # a later day is added on to the cached sums; an edited one re-sums
        _archive_day(self.root, "2026-10-01", {"KXA-1": _day_row(rew=4.0)})
        sums, dtot = dash.inception_base("2026-10-26")
        self.assertAlmostEqual(sums["KXA-1"][ix["rew"]], 7.0)
        _archive_day(self.root, "2026-07-20", {"KXA-1": _day_row(rew=20.0)})
        sums, dtot = dash.inception_base("2026-10-26")
        self.assertAlmostEqual(sums["KXA-1"][ix["rew"]], 25.0)
        self.assertNotIn("KXOLD-1", sums)
        self.assertIsNone(dash.inception_base("2026-07-01"))

    def test_history_days_before_the_window_come_from_memory(self):
        # a day the 10-minute build still rewrites must not churn the cached
        # sums: it is added from the build's own rows, not its file
        from datetime import date
        _archive_day(self.root, "2026-07-12", {"KXA-1": _day_row(rew=1.0)})
        s0, e0 = dash.et_midnight(date(2026, 8, 29)), dash.et_midnight(date(2026, 8, 30))
        days = {"2026-08-29": {"s": s0, "e": e0, "ok": True, "m": {"KXA-1": _day_row(rew=5.0, pnl=2.0)}}}
        b = dash.Builder(_ts("2026-09-28T20:00:00Z"), api=False, api_force=False)
        b.now = _ts("2026-09-28T20:00:00Z")
        with mock.patch.object(dash, "day_files", return_value=[("2026-07-11", "x")]):
            meta, mk, dtot = b.inception_window(days, {})
        self.assertEqual(sorted(dtot), ["2026-07-12", "2026-08-29"])
        self.assertAlmostEqual(mk["KXA-1"]["rew"], 6.0)
        self.assertAlmostEqual(mk["KXA-1"]["pnl"], 2.0)
        with open(os.path.join(dash.CACHE_DIR, dash.INC_CACHE), "rb") as fh:
            import pickle
            self.assertEqual([k[0] for k in pickle.load(fh)["k"]], ["2026-07-12"])
        self.assertIn("2026-08-29.json", os.listdir(self.root))     # still saved
        self.assertIn("47 days not saved", meta["desc"])           # Jul 13 - Aug 28

    def test_backfill_plan(self):
        from datetime import date
        cyc = [f"2026-07-{d:02d}" for d in range(11, 25)] + ["2026-07-27", "2026-07-28"]
        plan = dash.backfill_plan(cyc, {"2026-07-15"}, date(2026, 8, 20), keep=30, chunk=3)
        # the last UTC day (07-24, 07-28) has no next-day log; 07-15 is saved;
        # 07-21 is the history's (30 days before 08-20)
        self.assertEqual(plan, [["2026-07-11", "2026-07-12", "2026-07-13"], ["2026-07-14"],
                                ["2026-07-16", "2026-07-17", "2026-07-18"], ["2026-07-19", "2026-07-20"]])

    def test_day_files_cap(self):
        dash.STATUS_DIR = self.dir
        for d in ("2026-07-11", "2026-07-12", "2026-07-13"):
            open(os.path.join(self.dir, f"cycle_log_{d}.csv"), "w").close()
        dash.DAY_FILES_LAST = "2026-07-12"
        self.assertEqual([d for d, _p in dash.day_files("cycle_log", "csv", "2026-07-11")],
                         ["2026-07-11", "2026-07-12"])
        dash.DAY_FILES_LAST = None
        self.assertEqual(len(dash.day_files("cycle_log", "csv", "2026-07-11")), 3)


class BuilderIntegrationTests(unittest.TestCase):
    """One synthetic ET day through the whole Builder."""

    NOW = _ts("2026-09-28T20:00:00Z")

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = (dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR)
        dash.STATUS_DIR = self.dir
        dash.DASH_DIR = os.path.join(self.dir, "dashboard")
        dash.CACHE_DIR = os.path.join(dash.DASH_DIR, "cache")
        d = "2026-09-28"
        cyc = []
        for i, ts in enumerate(("2026-09-28T04:00:00Z", "2026-09-28T04:00:30Z", "2026-09-28T04:01:00Z")):
            cyc.append(CycleParseTests._row(ts, "KXA-1", 0.1, 864, 10, 10, 50, 52))
        with open(os.path.join(self.dir, f"cycle_log_{d}.csv"), "w", encoding="utf-8", newline="") as f:
            f.write(",".join(dash._CYCLE_FIELDS) + "\n")
            for r in cyc:
                f.write(",".join(str(x) for x in r) + "\n")

        def mark(ts, t, pos, avg, mk):
            return {"ts": ts, "ticker": t, "series": t.split("-")[0], "event_ticker": t.rsplit("-", 1)[0],
                    "pos": pos, "avg_cents": avg, "mark_cents": mk, "realized_dollars": 0.0}
        marks = [
            mark("2026-09-28T03:58:00+00:00", "KXA-1", 10, 40, 50),
            mark("2026-09-28T04:03:00+00:00", "KXA-1", 10, 40, 55),
            mark("2026-09-28T04:03:00+00:00", "KXB-1", 5, 20, 30),     # later offset manually
            mark("2026-09-28T04:03:00+00:00", "KXC-1", -4, 30, 50),    # later settles YES
            mark("2026-09-28T04:03:00+00:00", "KXV-1", -40, 56, 2),    # vanishes at 12:02, no record
            mark("2026-09-28T10:33:00+00:00", "KXA-1", 15, 43.33, 45),
            mark("2026-09-28T10:33:00+00:00", "KXB-1", 5, 20, 31),
            mark("2026-09-28T10:33:00+00:00", "KXC-1", -4, 30, 55),
            mark("2026-09-28T10:33:00+00:00", "KXV-1", -40, 56, 2),
            mark("2026-09-28T10:33:00+00:00", "KXP-1", 7, 10, 12),     # a blip: gone 12:02, back 14:00
            mark("2026-09-28T12:02:00+00:00", "KXA-1", 15, 43.33, 50),
            mark("2026-09-28T12:02:00+00:00", "KXC-1", -4, 30, 60),
            mark("2026-09-28T14:00:00+00:00", "KXA-1", 15, 43.33, 52),
            mark("2026-09-28T14:00:00+00:00", "KXC-1", -4, 30, 62),
            mark("2026-09-28T14:00:00+00:00", "KXP-1", 7, 10, 13),
            mark("2026-09-28T19:58:00+00:00", "KXA-1", 15, 43.33, 60),
            mark("2026-09-28T19:58:00+00:00", "KXP-1", 7, 10, 14),
        ]
        self._jsonl(f"marks_{d}.jsonl", marks)
        self._jsonl(f"realized_{d}.jsonl", [
            {"ts": "2026-09-28T15:00:05+00:00", "ticker": "KXC-1", "event_ticker": "KXC",
             "realized_delta_dollars": -2.8},
        ])
        self._jsonl(f"settlements_{d}.jsonl", [
            {"ts": "2026-09-28T12:00:00+00:00", "ticker": "KXB-1", "event_ticker": "KXB",
             "result": "manual_offset", "settle_price_cents": None, "own_pos_at_settle": 5,
             "own_avg_cents": 20, "market_realized_dollars": 0.0},
            {"ts": "2026-09-28T15:00:05+00:00", "ticker": "KXC-1", "event_ticker": "KXC",
             "result": "yes", "settle_price_cents": 100.0, "own_pos_at_settle": -4,
             "own_avg_cents": 30, "market_realized_dollars": -2.8},
        ])
        f1 = {"ts": _ts("2026-09-28T10:00:00Z"), "fill_id": "f1", "ticker": "KXA-1",
              "event_ticker": "KXA", "side": "yes", "action": "buy", "count": 5,
              "yes_price_cents": 50, "is_taker": False, "our_book_side": "bid", "is_pad": False,
              "pos_before": 10, "pos_after": 15}
        # the sink sometimes writes a fill twice around the UTC file roll
        self._jsonl(f"fills_{d}.jsonl", [f1, dict(f1)])
        self._jsonl(f"guard_skips_{d}.jsonl", [
            {"ts": "2026-09-28T19:00:00+00:00", "kind": "enter", "ticker": "KXA-1", "prev": None,
             "guard": "band_both_out", "inputs": {}, "run_id": "r1"},
            {"ts": "2026-09-28T19:10:00+00:00", "kind": "enter", "ticker": "KXD-1", "prev": None,
             "guard": "fill_burst", "inputs": {}, "run_id": "r1"},
            {"ts": "2026-09-28T19:20:00+00:00", "kind": "clear", "ticker": "KXA-1", "prev": "band_both_out",
             "guard": None, "run_id": "r1"},
        ])
        with open(os.path.join(self.dir, "imm_state.json"), "w", encoding="utf-8") as f:
            json.dump({"selected_tickers": ["KXA-1"], "own_pos": {"KXA-1": 15}, "own_avg": {"KXA-1": 43.33},
                       "toxic_halt_until": {"KXA-1|bid": self.NOW + 600, "KXZ-1|ask": self.NOW - 5},
                       "reward_est_today": 1.0, "pnl_today_carry": -1.0}, f)
        with open(os.path.join(self.dir, "status_incentive_mm.json"), "w", encoding="utf-8") as f:
            json.dump({"updated_at": "2026-09-28T19:59:00Z", "mode": "LIVE"}, f)

    def tearDown(self):
        dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR = self._old
        shutil.rmtree(self.dir, ignore_errors=True)

    def _jsonl(self, name, rows):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def test_the_model_carries_what_the_scoreboard_and_the_strip_read(self):
        """Jack 2026-12-28: "Build all"."""
        with open(os.path.join(self.dir, "status_incentive_mm.json"), "w", encoding="utf-8") as f:
            json.dump({"updated_at": "2026-09-28T19:59:00Z", "mode": "LIVE", "pnl_today": -12.5}, f)
        m = dash.Builder(self.NOW, api=False, api_force=False).build()
        self.assertEqual(m["same_time"], [])                       # the position log starts today: no earlier day
        self.assertEqual((m["floor"]["usd"], m["floor"]["from"]), (1.0, None))
        self.assertEqual((m["bot"]["status_pnl"], m["bot"]["status_at"]), (-12.5, _ts("2026-09-28T19:59:00Z")))
        os.remove(os.path.join(self.dir, "status_incentive_mm.json"))
        self.assertIsNone(dash.Builder(self.NOW, api=False, api_force=False).build()["bot"]["status_pnl"])

    def test_today_window(self):
        b = dash.Builder(self.NOW, api=False, api_force=False)
        m = b.build()
        a, bb, c = (m["markets"][t]["w"]["today"] for t in ("KXA-1", "KXB-1", "KXC-1"))
        # rewards: two 30s gaps at 0.1 x $864/day
        self.assertAlmostEqual(a["rew"], 2 * 0.1 * 864 * 30 / 86400, places=3)
        # KXA: start snapshot 04:03 (u = 10 x 15c), end 19:58 (u = 15 x 16.67c)
        self.assertAlmostEqual(a["pnl"], 15 * (60 - 43.33) / 100 - 10 * (55 - 40) / 100, places=3)
        # KXB left by an offset row, no API to resolve it: a transfer at its
        # last mark -- the only P&L is the mark move 04:03 -> 10:33 (30 -> 31)
        self.assertAlmostEqual(bb["pnl"], 5 * (31 - 30) / 100, places=6)
        # KXC settled YES short 4 from a 50c mark: -4 x (100 - 50) / 100
        self.assertAlmostEqual(c["pnl"], -2.0, places=6)
        self.assertEqual(c.get("settled"), "settled YES")
        # the fill's 30-min mark-out: bought 5 @ 50, mark 45 at 10:33 (the
        # duplicated sink row counts once)
        self.assertAlmostEqual(a["mk"], 5 * (45 - 50) / 100, places=6)
        self.assertEqual(a["fills"], 1)
        # the curve ends on the window total
        self.assertAlmostEqual(m["curves"]["today"][-1][2],
                               sum(v["w"].get("today", {}).get("pnl", 0) for v in m["markets"].values()),
                               places=1)

    def test_since_inception_adds_the_archived_days(self):
        # Jack 2026-11-23: "also add a since inception". A day saved before
        # the 30-day window (Aug 30 here) adds to it; a market only the saved
        # days hold goes on the page compact, not as a full market
        root = dash.day_archive_dir()
        _archive_day(root, "2026-08-01", {
            "KXA-1": _day_row(rew=2.0, pnl=1.0, fills=1, cts=5, usd=2.5),
            "KXOLD-1": _day_row(rew=0.5, settled="settled NO"),
        }, ok=False)
        b = dash.Builder(self.NOW, api=False, api_force=False)
        m = b.build()
        w = m["windows"]["all"]
        self.assertEqual(w["label"], "Since inception")
        self.assertEqual(w["start"], _ts("2026-08-01T04:00:00Z"))
        self.assertIn("trading P&L from Mon Sep 28", w["desc"])
        a, a30 = m["markets"]["KXA-1"]["w"]["all"], m["markets"]["KXA-1"]["w"]["30d"]
        self.assertAlmostEqual(a["rew"], a30["rew"] + 2.0, places=3)
        self.assertAlmostEqual(a["pnl"], a30["pnl"] + 1.0, places=3)
        self.assertEqual(a["fills"], a30["fills"] + 1)
        self.assertNotIn("buy", a)
        self.assertNotIn("KXOLD-1", m["markets"])
        inc = m["inc"]
        self.assertEqual(inc["f"][0], "rew")
        self.assertEqual(inc["m"]["KXOLD-1"][0], 0.5)
        self.assertEqual(inc["m"]["KXOLD-1"][-1], "settled NO")
        self.assertIn("KXOLD", inc["fam"])
        # the curve starts flat at inception and ends on the window's totals
        c = m["curves"]["all"]
        self.assertEqual(c[0][1:], [0.0, 0.0])
        tot_rew = sum(v["w"].get("all", {}).get("rew", 0) for v in m["markets"].values()) + 0.5
        self.assertAlmostEqual(c[-1][1], tot_rew, places=1)
        # Aug 2-29 (before the 30-day window's Aug 30) are not saved: said so
        self.assertTrue(w["desc"].endswith("; 28 days not saved"), w["desc"])
        # saved days that start after the first cycle log (the backfill has
        # not run): no button yet
        os.remove(os.path.join(root, "2026-08-01.json"))
        _archive_day(root, "2026-09-26", {"KXA-1": _day_row(rew=1.0)})
        open(os.path.join(self.dir, "cycle_log_2026-08-10.csv"), "w").close()
        self.assertNotIn("all", dash.Builder(self.NOW, api=False, api_force=False).build()["windows"])
        os.remove(os.path.join(self.dir, "cycle_log_2026-08-10.csv"))
        # a page with no archived day before the window has no such window
        shutil.rmtree(root)
        m2 = dash.Builder(self.NOW, api=False, api_force=False).build()
        self.assertNotIn("all", m2["windows"])
        self.assertIsNone(m2["inc"])

    def test_cash_chart_files_each_move_under_its_source(self):
        # Jack 2026-11-14: "what families are drawing cash or adding cash".
        # A replayed day cached between two 7am snapshots: the IMM's own fill
        # (its fill id is in the bot's log) goes to its family, another bot's
        # fill to that bot, a settlement of a market the IMM held to its
        # family; the rest of the cash move is reward credits
        import imm_cash
        old_pf = dash.PF_SNAPSHOT_DIR
        dash.PF_SNAPSHOT_DIR = self.dir
        self.addCleanup(setattr, dash, "PF_SNAPSHOT_DIR", old_pf)
        for d in ("2026-09-27", "2026-09-28"):
            with open(os.path.join(self.dir, f"pf_snapshot_{d}.json"), "w", encoding="utf-8") as f:
                json.dump({"date": d, "created_utc": d + "T11:00:00Z"}, f)
        a0 = {"ts": _ts("2026-09-27T11:00:00Z"), "cash": 1000.0, "R": 0.0, "dep": 0.0, "wd": 0.0, "src": "7am"}
        a1 = dict(a0, ts=_ts("2026-09-28T11:00:00Z"), cash=1000.0)
        seg = {"v": imm_cash.SEG_VERSION, "d0": "2026-09-27", "d1": "2026-09-28", "a0": a0, "a1": a1,
               "flows": [[_ts("2026-09-28T09:00:00Z"), "KXBTCD-26SEP2817-T1", "buy", -7.0, "zz"],
                         [_ts("2026-09-28T10:00:00Z"), "KXA-1", "buy", -2.5, "f1"],
                         [_ts("2026-09-28T10:30:00Z"), "KXC-1", "settle", 4.0, None]],
               "fills": 2, "setts": 1, "mism": 0}
        os.makedirs(dash.CACHE_DIR, exist_ok=True)
        with open(imm_cash.seg_path(dash.CACHE_DIR, "2026-09-27"), "w", encoding="utf-8") as f:
            json.dump(seg, f)
        m = dash.Builder(self.NOW, api=False, api_force=False).build()
        C = m["cash"]
        by = {}
        for _b, s, k, v in C["cells"]:
            by[(C["src"][s], C["k"][k])] = round(by.get((C["src"][s], C["k"][k]), 0.0) + v, 2)
        fam = m["markets"]["KXA-1"]["fam"]
        self.assertEqual(by[(fam, "buy")], -2.5)
        self.assertEqual(by[("Crypto bots", "buy")], -7.0)
        self.assertEqual(by[(m["markets"]["KXC-1"]["fam"], "settle")], 4.0)
        self.assertEqual(by[("Reward credits", "reward")], 5.5)        # 1000 -> 1000 less -5.5 of moves
        self.assertEqual(C["path"][-1], [round(a1["ts"]), 1000.0])
        self.assertNotIn("cash", m["acct"].get("live") or {})

    def test_events_section_lists_the_quoted_event_and_the_upcoming_ones(self):
        # Jack 2026-11-14: "add a section of running events quoted
        # chronologically by recency, and upcoming events that expect to be
        # quoted"
        b = dash.Builder(self.NOW, api=False, api_force=False)
        up = lambda k, s, start: {"series": s, "label": s + "-X", "events": [s + "-X"], "n_ev": 1,
                                  "n": 3, "n_yes": 3 if k == "yes" else 0,
                                  "n_maybe": 3 if k == "maybe" else 0, "n_no": 3 if k == "no" else 0,
                                  "kind": k, "why_maybe": "", "why_no": "", "quote": k,
                                  "pool": 300.0, "pool_day": 100.0, "start": start,
                                  "end": self.NOW + 5 * 86400, "est": 4.0, "est_day": 1.0,
                                  "est_src": ""}
        b.upcoming_fn = lambda: {"rows": [up("yes", "KXLATE", self.NOW + 7200),
                                          up("maybe", "KXSOON", self.NOW + 600),
                                          up("no", "KXNOPE", self.NOW + 60)],
                                 "renewals": [4, 50.0], "n_new": 9, "n_events": 3, "books": 3,
                                 "horizon_days": 14.0}
        E = b.build()["evq"]
        self.assertEqual([r["ev"] for r in E["live"]], ["KXA"])
        r = E["live"][0]
        # the fixture's first credited cycle is 04:00:30Z (the 04:00:00 one has no gap before it)
        self.assertEqual((r["since"], r["ex"], r["nq"], r["two"]), (round(_ts("2026-09-28T04:00:30Z")), 1, 1, 1))
        self.assertEqual(r["first"], r["since"])
        self.assertEqual([x["series"] for x in E["up"]["rows"]], ["KXSOON", "KXLATE"])     # soonest first
        self.assertEqual([x["series"] for x in E["up"]["no"]], ["KXNOPE"])
        self.assertEqual(E["up"]["n_no"], 1)
        json.dumps(E)

    def test_halts_and_guards(self):
        m = dash.Builder(self.NOW, api=False, api_force=False).build()
        self.assertEqual([x["t"] for x in m["halts"]["side"]], ["KXA-1"])      # expired one dropped
        self.assertEqual({g["t"] for g in m["halts"]["guards"]}, {"KXD-1"})    # KXA-1 cleared
        self.assertTrue(m["halts"]["guards"][0]["risk"])
        self.assertIn("KXA-1", m["halts"]["by_market"])

    def test_event_halt_is_listed_once_for_a_quoted_member(self):
        p = os.path.join(self.dir, "imm_state.json")
        with open(p, encoding="utf-8") as f:
            st = json.load(f)
        st["toxic_event_halt_until"] = {"KXA": self.NOW + 600}
        with open(p, "w", encoding="utf-8") as f:
            json.dump(st, f)
        m = dash.Builder(self.NOW, api=False, api_force=False).build()
        # KXA-1 is both selected and in the last cycle
        self.assertEqual(m["halts"]["by_market"]["KXA-1"].count("toxic event halt"), 1)

    def test_no_projection_while_the_bot_is_not_cycling(self):
        # the fixture's last cycle is 04:01Z, sixteen hours before NOW
        m = dash.Builder(self.NOW, api=False, api_force=False).build()
        self.assertIn("not cycling since 00:01 ET", m["proj"]["na"])
        from unittest import mock
        b = dash.Builder(_ts("2026-09-28T04:05:00Z"), api=False, api_force=False)
        with mock.patch.object(dash, "_imm_mod", None):
            p = b.build()["proj"]
        # no bot module (the API sections import it): current size all day
        self.assertFalse(p["sched"])
        self.assertEqual(p["markets"], 1)
        # KXA-1 at 0.1 x $864/day from 00:05 ET to midnight
        self.assertAlmostEqual(p["rest"], 0.1 * 864 * (86400 - 300) / 86400, places=2)

    def test_summary_is_the_cards_own_sums(self):
        # the morning email reads this file (Jack 2026-10-02: "yesterday RAW
        # will equal the dashboard's total trading P&L"): each window total is
        # the page's own sum over its market rows, each day its day card's
        m = dash.Builder(self.NOW, api=False, api_force=False).build()
        s = dash.summary_of(m)
        for key in ("today", "7d"):
            w = s["windows"][key]
            for k in ("rew", "pnl", "real", "du"):
                self.assertAlmostEqual(
                    w[k], sum(v["w"].get(key, {}).get(k, 0) for v in m["markets"].values()),
                    places=2, msg=(key, k))
            self.assertEqual(w["start"], m["windows"][key]["start"])
            self.assertEqual(w["pnl_na"], m["windows"][key]["pnl_na"])
        self.assertEqual(s["windows"]["today"]["fills"], 1)
        self.assertNotIn("e", s["windows"]["today"])         # per event: yesterday, 7 days
        e7, ev = s["windows"]["7d"]["e"], m["markets"]["KXC-1"]["ev"]
        self.assertAlmostEqual(e7[ev][1], sum(v["w"].get("7d", {}).get("pnl", 0)
                                              for v in m["markets"].values() if v["ev"] == ev),
                               places=4)
        self.assertAlmostEqual(sum(p for _r, p in e7.values()), s["windows"]["7d"]["pnl"], places=2)
        day = {r["d"]: r for r in s["days"]}["2026-09-28"]
        self.assertTrue(day["live"])                          # 16:00 ET: still running
        f, rows = m["day_fields"], m["days"]["2026-09-28"]["m"].values()
        self.assertEqual(day["ok"], m["days"]["2026-09-28"]["ok"])
        self.assertAlmostEqual(day["rew"], sum(r[f.index("rew")] for r in rows), places=2)
        if day["ok"]:
            self.assertAlmostEqual(day["pnl"], sum(r[f.index("pnl")] for r in rows), places=2)
        else:
            self.assertIsNone(day["pnl"])
        # written beside the page, whole or not at all
        p = os.path.join(self.dir, dash.SUMMARY_NAME)
        dash.write_summary(m, p)
        with open(p, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), json.loads(json.dumps(s)))
        self.assertFalse(os.path.exists(p + ".tmp"))

    def test_second_run_uses_nothing_stale(self):
        dash.Builder(self.NOW, api=False, api_force=False).build()
        m2 = dash.Builder(self.NOW, api=False, api_force=False).build()
        self.assertAlmostEqual(m2["markets"]["KXC-1"]["w"]["today"]["pnl"], -2.0, places=6)

    def test_rows_after_now_are_ignored(self):
        # the bot keeps writing while a (slow) build runs: a snapshot stamped
        # after the build's "now" must not push the window's end edge back to
        # an older snapshot (9/30: today read +$6.76 here vs +$71.05 in history)
        with open(os.path.join(self.dir, "marks_2026-09-28.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": "2026-09-28T20:03:00+00:00", "ticker": "KXA-1", "pos": 15,
                                "avg_cents": 43.33, "mark_cents": 90}) + "\n")
        m = dash.Builder(self.NOW, api=False, api_force=False).build()
        self.assertEqual(m["edges"]["today"][1], _ts("2026-09-28T19:58:00Z"))
        self.assertFalse(m["warnings"])
        a = m["markets"]["KXA-1"]["w"]["today"]
        self.assertAlmostEqual(a["pnl"], 15 * (60 - 43.33) / 100 - 10 * (55 - 40) / 100, places=3)
        h = {r["d"]: r for r in m["history"]}["2026-09-28"]
        self.assertAlmostEqual(h["pnl"], sum(v["w"].get("today", {}).get("pnl", 0)
                                             for v in m["markets"].values()), places=1)

    def test_every_history_day_matches_its_window(self):
        m = dash.Builder(self.NOW, api=False, api_force=False).build()
        d = m["days"]["2026-09-28"]
        f = m["day_fields"]
        self.assertTrue(d["ok"])
        for t, row in d["m"].items():
            w = m["markets"][t]["w"]["today"]
            self.assertAlmostEqual(row[f.index("pnl")], w["pnl"], places=3)
            self.assertAlmostEqual(row[f.index("rew")], w["rew"], places=3)
            self.assertEqual(row[f.index("fills")], w.get("fills", 0))

    def _exits(self, lookup):
        b = dash.Builder(self.NOW, api=lookup is not None, api_force=False)
        b.load()
        if lookup is not None:
            b.market_lookup = lambda tickers: {t: lookup[t] for t in tickers if t in lookup}
        b.build_exits()
        return b

    def test_vanished_position_is_an_exit_and_a_blip_is_not(self):
        b = self._exits(None)
        kinds = {(e["t"], e["kind"]) for e in b.exits}
        self.assertIn(("KXV-1", "vanish"), kinds)
        self.assertIn(("KXB-1", "offset"), kinds)
        self.assertNotIn("KXP-1", {e["t"] for e in b.exits})       # back 90 min later
        self.assertNotIn("KXC-1", {e["t"] for e in b.exits})       # a yes/no settlement row
        # no API: out at the last mark -- the P&L stops at the 10:33 mark
        v = [e for e in b.exits if e["t"] == "KXV-1"][0]
        self.assertFalse(v["realized"])
        self.assertAlmostEqual(v["amount"], -40 * (2 - 56) / 100, places=6)
        mk, _e = b.window_markets(*[b.windows["today"][k] for k in ("start", "end")])
        self.assertAlmostEqual(mk["KXV-1"]["pnl"], 0.0, places=6)

    def test_scalar_settlement_behind_an_offset_row_is_realized(self):
        # Kalshi: KXB-1 settled SCALAR at 12c; KXV-1 settled NO
        b = self._exits({
            "KXB-1": {"ticker": "KXB-1", "status": "finalized", "result": "scalar",
                      "settlement_value_dollars": "0.1200", "settlement_ts": "2026-09-28T11:59:00Z"},
            "KXV-1": {"ticker": "KXV-1", "status": "finalized", "result": "no",
                      "settlement_ts": "2026-09-28T11:00:00Z"}})
        ex = {e["t"]: e for e in b.exits}
        self.assertTrue(ex["KXB-1"]["realized"])
        self.assertAlmostEqual(ex["KXB-1"]["amount"], 5 * (12 - 20) / 100, places=6)
        self.assertEqual(ex["KXB-1"]["label"], "settled scalar 12.0c")
        mk, _e = b.window_markets(b.windows["today"]["start"], b.windows["today"]["end"])
        # long 5 from a 30c mark at 04:03 to a 12c settlement
        self.assertAlmostEqual(mk["KXB-1"]["pnl"], 5 * (12 - 30) / 100, places=6)
        self.assertAlmostEqual(mk["KXB-1"]["real"], 5 * (12 - 20) / 100, places=6)
        # short 40 from a 2c mark (it opened before the window at 56c) to a NO settlement
        self.assertAlmostEqual(mk["KXV-1"]["pnl"], -40 * (0 - 2) / 100 - 0.0, places=6)
        self.assertEqual(mk["KXV-1"]["settled"], "settled NO")

    # ---- the drivers view: P&L explain, mark-outs, worst cases, curves ----------
    def _assert_explain_adds_up(self, w):
        new = w["pnl"] - w.get("cr", 0.0) - w.get("cs", 0.0)
        self.assertAlmostEqual(w.get("cr", 0.0) + w.get("cs", 0.0) + new, w["pnl"], places=9)
        return new

    def test_trading_pnl_explain(self):
        m = dash.Builder(self.NOW, api=False, api_force=False).build()
        w = {t: m["markets"][t]["w"]["today"] for t in ("KXA-1", "KXB-1", "KXC-1", "KXV-1", "KXP-1")}
        # KXA: 10 carried from a 55c start mark to the 60c end mark; the day's
        # own fill (bought 5 @ 50) is worth 5 x 10c at the end
        self.assertAlmostEqual(w["KXA-1"]["cr"], 10 * (60 - 55) / 100, places=6)
        self.assertNotIn("cs", w["KXA-1"])
        self.assertAlmostEqual(self._assert_explain_adds_up(w["KXA-1"]), 5 * (60 - 50) / 100, places=2)
        # KXB: carried 30 -> 31 then out at that last mark (no API): all carry
        self.assertAlmostEqual(w["KXB-1"]["cr"], 5 * (31 - 30) / 100, places=6)
        self.assertAlmostEqual(self._assert_explain_adds_up(w["KXB-1"]), 0.0, places=9)
        # KXC: short 4 from a 50c start mark, settled YES: all settlement carry
        self.assertAlmostEqual(w["KXC-1"]["cs"], -4 * (100 - 50) / 100, places=6)
        self.assertAlmostEqual(self._assert_explain_adds_up(w["KXC-1"]), 0.0, places=9)
        # KXV: out at its unchanged 2c mark; KXP: no start position, all "new"
        self.assertAlmostEqual(w["KXV-1"]["pnl"], 0.0, places=9)
        self.assertNotIn("cr", w["KXP-1"])
        self.assertAlmostEqual(self._assert_explain_adds_up(w["KXP-1"]), w["KXP-1"]["pnl"], places=9)

    def test_explain_on_settlements_resolved_by_kalshi(self):
        b = self._exits({
            "KXB-1": {"ticker": "KXB-1", "status": "finalized", "result": "scalar",
                      "settlement_value_dollars": "0.1200", "settlement_ts": "2026-09-28T11:59:00Z"},
            "KXV-1": {"ticker": "KXV-1", "status": "finalized", "result": "no",
                      "settlement_ts": "2026-09-28T11:00:00Z"}})
        mk, _e = b.window_markets(b.windows["today"]["start"], b.windows["today"]["end"])
        self.assertAlmostEqual(mk["KXB-1"]["cs"], 5 * (12 - 30) / 100, places=6)
        self.assertAlmostEqual(mk["KXB-1"]["cs"], mk["KXB-1"]["pnl"], places=9)
        self.assertAlmostEqual(mk["KXV-1"]["cs"], -40 * (0 - 2) / 100, places=6)
        self.assertEqual(mk["KXV-1"]["cr"], 0.0)

    def test_multi_horizon_markouts(self):
        m = dash.Builder(self.NOW, api=False, api_force=False).build()
        a = m["markets"]["KXA-1"]["w"]["today"]
        # bought 5 @ 50 at 10:00: the first KXA-1 snapshot after 10:05 is
        # 10:33 -- too late for the 5-minute read; 4h = the 14:00 mark (52c);
        # to date = the 60c mark the bot holds it at now
        self.assertNotIn("m5", a)
        self.assertAlmostEqual(a["m4"], 5 * (52 - 50) / 100, places=6)
        self.assertAlmostEqual(a["mt"], 5 * (60 - 50) / 100, places=6)
        self.assertEqual(a["mt_cts"], 5)
        self.assertNotIn("fe", a)                  # no arrival book on this fill row
        f = [x for x in m["fills"] if x["t"] == "KXA-1"][0]
        self.assertEqual((f["mkc"], f["m4c"], f["mtc"]), (-5.0, 2.0, 10.0))
        self.assertNotIn("m5c", f)
        # a second build answers nothing twice and keeps every horizon
        m2 = dash.Builder(self.NOW, api=False, api_force=False).build()
        self.assertEqual(m2["markets"]["KXA-1"]["w"]["today"].get("m4"), a["m4"])

    def _closed_market_fill(self):
        with open(os.path.join(self.dir, "fills_2026-09-28.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": _ts("2026-09-28T11:00:00Z"), "fill_id": "f9", "ticker": "KXE-1",
                                "event_ticker": "KXE", "side": "yes", "action": "sell", "count": 3,
                                "yes_price_cents": 41, "is_taker": False, "our_book_side": "ask",
                                "is_pad": False, "pos_before": 0, "pos_after": -3,
                                "ext_bid": 38, "ext_ask": 42}) + "\n")

    def _with_records(self, records, events=None):
        b = dash.Builder(self.NOW, api=True, api_force=False)
        b.load()
        b.market_lookup = lambda tickers: {t: records[t] for t in tickers if t in records}
        b.event_lookup = lambda ev: (events or {}).get(ev)
        b.build_exits()
        b.fetch_market_meta()
        b.build_now_values()
        return b

    def test_edge_and_to_date_on_a_market_no_longer_held(self):
        self._closed_market_fill()
        b = self._with_records({"KXE-1": {"ticker": "KXE-1", "event_ticker": "KXE", "strike_type": "greater",
                                          "floor_strike": 5, "market_type": "binary", "yes_bid_dollars": "0.3500",
                                          "yes_ask_dollars": "0.3700", "last_price_dollars": "0.3600"}})
        self.assertEqual(b.now_values["KXE-1"], (36.0, "market"))
        mk, _e = b.window_markets(b.windows["today"]["start"], b.windows["today"]["end"])
        e = mk["KXE-1"]
        # sold 3 @ 41 into a 38 x 42 book: 1c of edge; the market is 36 now
        self.assertAlmostEqual(e["fe"], 3 * 1 / 100, places=6)
        self.assertEqual(e["fe_cts"], 3)
        self.assertAlmostEqual(e["mt"], 3 * (41 - 36) / 100, places=6)
        # the market records are cached: a second build reads nothing new
        calls = []
        b2 = dash.Builder(self.NOW, api=True, api_force=False)
        b2.load()
        b2.market_lookup = lambda tickers: calls.append(list(tickers)) or {}
        b2.event_lookup = lambda ev: None
        b2.fetch_market_meta()
        self.assertFalse(any("KXE-1" in c for c in calls))

    def test_worst_case_now_uses_kalshi_structure(self):
        recs = {"KXA-1": {"ticker": "KXA-1", "event_ticker": "KXA", "strike_type": "greater",
                          "floor_strike": 10, "market_type": "binary"},
                "KXP-1": {"ticker": "KXP-1", "event_ticker": "KXP", "strike_type": "custom",
                          "custom_strike": {"Word": "x"}, "market_type": "binary"}}
        b = self._with_records(recs, {"KXP": {"mutually_exclusive": False, "markets": [{}, {}]}})
        self.assertEqual(b.struct_of("KXA-1"), ("greater", 10.0, None, "binary"))
        self.assertEqual(b.evmeta["KXP"]["me"], False)
        held = [(t, p, mk) for t, (p, _a, mk) in b.last_snap[1].items()]
        wc = b.worst_by_event(held)
        self.assertEqual(wc["KXA"], [-9.0, -9.0, "strikes"])          # long 15 @ 60
        self.assertEqual(wc["KXP"], [-0.98, -0.98, "independent"])    # long 7 @ 14

    def test_the_model_carries_the_fill_day_context(self):
        m = dash.Builder(self.NOW, api=False, api_force=False).build()
        fd = m["fday"]
        self.assertEqual(fd["h0"], int((self.NOW - dash.HISTORY_DAYS * 86400) // 3600))
        self.assertIsInstance(fd["rest"], dict)
        self.assertIsInstance(fd["mult"], dict)
        n = int(self.NOW // 3600) + 1 - fd["h0"]
        for arr in fd["rest"].values():
            self.assertEqual(len(arr), n)

    def test_family_curves_end_on_the_window_totals(self):
        m = dash.Builder(self.NOW, api=False, api_force=False).build()
        fc = m["fcurves"]["today"]
        self.assertEqual(fc["x"][0], round(m["windows"]["today"]["start"]))
        self.assertEqual(fc["x"][-1], round(m["windows"]["today"]["end"]))
        fam = fc["f"]["Other prints"]
        tot_p = sum(v["w"]["today"]["pnl"] for v in m["markets"].values() if "today" in v["w"])
        tot_r = sum(v["w"]["today"]["rew"] for v in m["markets"].values() if "today" in v["w"])
        self.assertAlmostEqual(fam["p"][-1], tot_p, places=1)
        self.assertAlmostEqual(fam["r"][-1], tot_r, places=2)
        self.assertEqual(len(fam["p"]), len(fc["x"]))
        # the day view's curve is the same
        self.assertEqual(m["days"]["2026-09-28"]["fc"]["f"]["Other prints"]["p"][-1], fam["p"][-1])

    def test_day_rows_carry_the_explain_and_the_book_at_the_close(self):
        m = dash.Builder(self.NOW, api=False, api_force=False).build()
        d, f = m["days"]["2026-09-28"], m["day_fields"]
        for t, row in d["m"].items():
            w = m["markets"][t]["w"]["today"]
            self.assertAlmostEqual(row[f.index("cr")], w.get("cr", 0.0), places=4)
            self.assertAlmostEqual(row[f.index("cs")], w.get("cs", 0.0), places=4)
        fx = d["m"]["KXA-1"][f.index("fx")]
        self.assertEqual(dict(zip(m["fx_keys"], fx))["m4"], round(5 * (52 - 50) / 100, 3))
        self.assertEqual(d["m"]["KXC-1"][f.index("fx")], 0)            # no fills that day
        # held at the close: KXA-1 and KXP-1, no structure read (no API) -> gross
        self.assertEqual(set(d["wc"]), {"KXA", "KXP"})
        self.assertEqual(d["wc"]["KXA"][2], "unknown")
        self.assertGreaterEqual(d["nq"], 1)

    def test_scalar_settlement_booked_by_the_bot_counts_once(self):
        # since 2026-09-29 the bot books a scalar settlement itself: a
        # realized delta plus a "scalar" settlements row, which is no exit
        d = "2026-09-28"

        def add(name, rows):
            with open(os.path.join(self.dir, f"{name}_{d}.jsonl"), "a", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r) + "\n")
        for ts in ("2026-09-28T04:03:00+00:00", "2026-09-28T10:33:00+00:00"):
            add("marks", [{"ts": ts, "ticker": "KXS-1", "series": "KXS", "event_ticker": "KXS",
                           "pos": -90, "avg_cents": 16, "mark_cents": 82, "realized_dollars": 0.0}])
        add("realized", [{"ts": "2026-09-28T12:05:00+00:00", "ticker": "KXS-1", "event_ticker": "KXS",
                          "realized_delta_dollars": 3.6}])
        add("settlements", [{"ts": "2026-09-28T12:05:00+00:00", "ticker": "KXS-1", "event_ticker": "KXS",
                             "result": "scalar", "settle_price_cents": 12.0, "own_pos_at_settle": -90,
                             "own_avg_cents": 16, "market_realized_dollars": 3.6, "via": "settle_loop"}])
        b = self._exits(None)
        self.assertNotIn("KXS-1", {e["t"] for e in b.exits})
        mk, _e = b.window_markets(b.windows["today"]["start"], b.windows["today"]["end"])
        # short 90 from an 82c mark to a 12c settlement, counted once
        self.assertAlmostEqual(mk["KXS-1"]["pnl"], -90 * (12 - 82) / 100, places=6)
        self.assertAlmostEqual(mk["KXS-1"]["real"], 3.6, places=6)
        self.assertEqual(mk["KXS-1"]["settled"], "settled scalar 12.0c")


class BookedBackTests(unittest.TestCase):
    """Jack 2027-01-01: "Do 2" -- a position the bot dropped on a bad read and
    booked back is not a loss of the day it returned, and the day's P&L is
    given at the middle of the book beside the last trade's."""

    NOW = _ts("2027-01-01T20:00:00Z")
    LINE = ("2027-01-01 11:53:31Z [IMM] own-book take-back: KXR-1 own {} -> {} (account {}); the +100.00 @ 24.00c "
            "dropped 01-01 02:31Z as offset by hand never left the account (Kalshi's position is unchanged since "
            "before it), realized {}\n")

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = (dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR)
        dash.STATUS_DIR = self.dir
        dash.DASH_DIR = os.path.join(self.dir, "dashboard")
        dash.CACHE_DIR = os.path.join(dash.DASH_DIR, "cache")
        # the PC's own tasks and the bot's dark list are not this class's, and slow on a busy PC
        for obj, name, val in ((dash, "task_states", lambda run=None: {}),
                               (dash.Builder, "_dark", lambda _self: (None, "not read"))):
            p = mock.patch.object(obj, name, val)
            p.start()
            self.addCleanup(p.stop)
        for d, stamps in (("2026-12-31", ("05:03:00", "12:03:00", "23:58:00")),
                          ("2027-01-01", ("00:03:00", "02:28:00", "02:31:00", "02:33:00", "05:03:00", "11:48:00",
                                          "11:53:10", "11:55:00", "19:58:00"))):
            self.write_cycles(d, stamps)
        # KXA: 10 @ 40 throughout. KXR: 100 @ 24, off the book 02:31Z to 11:53Z 1/01, which are two
        # ET days. Each snapshot: (bot's mark, last trade)
        self.a = [("2026-12-31", "05:03", 50, 55), ("2026-12-31", "23:58", 50, 58), ("2027-01-01", "00:03", 50, 58),
                  ("2027-01-01", "02:28", 50, 59), ("2027-01-01", "02:33", 50, 59), ("2027-01-01", "05:03", 50, 60),
                  ("2027-01-01", "11:48", 51, 60), ("2027-01-01", "11:53", 51, 65), ("2027-01-01", "19:58", 52, 65)]
        self.r = [("2026-12-31", "05:03", 21, 19), ("2026-12-31", "23:58", 21, 19), ("2027-01-01", "00:03", 20, 18),
                  ("2027-01-01", "02:28", 20, 18), ("2027-01-01", "11:53", 20, 18), ("2027-01-01", "19:58", 21, 16)]
        self.write_marks({s[:2]: (100, 24) for s in self.r})
        self._jsonl("settlements_2027-01-01.jsonl", [self.drop()])
        self.write_log(self.LINE.format("+0.00 @ 0.00c", "+100.00 @ 24.00c", "+100.00", "+0.00"))
        with open(os.path.join(self.dir, "imm_state.json"), "w", encoding="utf-8") as f:
            json.dump({"selected_tickers": ["KXA-1"], "own_pos": {"KXA-1": 10, "KXR-1": 100},
                       "own_avg": {"KXA-1": 40, "KXR-1": 24}}, f)
        with open(os.path.join(self.dir, "status_incentive_mm.json"), "w", encoding="utf-8") as f:
            json.dump({"updated_at": "2027-01-01T19:59:00Z", "mode": "LIVE"}, f)

    def tearDown(self):
        dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR = self._old
        shutil.rmtree(self.dir, ignore_errors=True)

    _jsonl = BuilderIntegrationTests._jsonl

    def write_cycles(self, d, stamps):
        with open(os.path.join(self.dir, f"cycle_log_{d}.csv"), "w", encoding="utf-8", newline="") as f:
            f.write(",".join(dash._CYCLE_FIELDS) + "\n")
            for ts in stamps:
                f.write(",".join(str(x) for x in CycleParseTests._row(
                    f"{d}T{ts}Z", "KXA-1", 0.1, 864, 10, 10, 50, 52)) + "\n")

    @staticmethod
    def drop(ticker="KXR-1", pos=100, avg=24):
        return {"ts": "2027-01-01T02:31:30+00:00", "ticker": ticker, "event_ticker": "KXR", "result": "manual_offset",
                "settle_price_cents": None, "own_pos_at_settle": pos, "own_avg_cents": avg,
                "market_realized_dollars": 0.0}

    def write_marks(self, lots):
        """`lots`: {(day, hh:mm): (pos, avg)} of KXR-1; its marks are self.r's, or the nearest before."""
        rows = {}
        for d, hm, mk, last in self.a:
            rows.setdefault(d, []).append((hm, "KXA-1", 10, 40, mk, last))
        for (d, hm), (pos, avg) in lots.items():
            mk, last = [s[2:] for s in self.r if s[:2] <= (d, hm)][-1]
            rows.setdefault(d, []).append((hm, "KXR-1", pos, avg, mk, last))
        for d, rr in rows.items():
            self._jsonl(f"marks_{d}.jsonl", [
                {"ts": f"{d}T{hm}:30+00:00", "ticker": t, "series": t[:3], "event_ticker": t[:3], "pos": pos,
                 "avg_cents": avg, "mark_cents": mk, "last_cents": last, "realized_dollars": 0.0}
                for hm, t, pos, avg, mk, last in sorted(rr)])
            end = min(self.NOW, _ts(f"{d}T00:00:00Z") + 86400)         # when the bot wrote its last row
            os.utime(os.path.join(self.dir, f"marks_{d}.jsonl"), (end, end))

    def write_log(self, text):
        p = os.path.join(self.dir, "incentive-mm-20261230-000000.log")
        with open(p, "w", encoding="utf-8") as f:
            f.write("2027-01-01 11:53:00Z [IMM] cycle 9\n" + text + "2027-01-01 11:55:00Z [IMM] cycle 10\n")
        os.utime(p, (self.NOW, self.NOW))

    def build(self, **kw):
        b = dash.Builder(self.NOW, api=False, api_force=False)
        return b, b.build()

    def day(self, m, iso, t="KXR-1"):
        row = m["days"][iso]["m"].get(t)
        return row[m["day_fields"].index("pnl")] if row else 0.0

    def hist(self, m, iso):
        return {r["d"]: r for r in m["history"]}[iso]

    # the lot itself: 19 -> 18 on 12/31, 18 -> 16 on 1/01; its cost (24) is neither day's business
    def assert_the_lot_reads_right(self, m):
        self.assertAlmostEqual(self.day(m, "2026-12-31"), -1.0, places=6)
        self.assertAlmostEqual(self.day(m, "2027-01-01"), -2.0, places=6)
        self.assertAlmostEqual(m["markets"]["KXR-1"]["w"]["today"]["pnl"], -2.0, places=6)
        self.assertFalse(m["markets"]["KXR-1"]["w"]["today"].get("settled"))

    def test_a_lot_booked_back_costs_only_what_the_price_did(self):
        b, m = self.build()
        self.assert_the_lot_reads_right(m)
        out, back = [e for e in b.exits if e["t"] == "KXR-1"]
        self.assertEqual((out["kind"], back["kind"], out["pos"], back["pos"]), ("offset", "return", 100, -100))
        self.assertEqual(out["ts"], _ts("2027-01-01T02:31:00Z") - 0.5)
        self.assertEqual((back["ts"], out["back"]), (_ts("2027-01-01T11:53:10Z") - 0.5,) * 2)
        self.assertAlmostEqual(out["amount"] + back["amount"], 0.0, places=9)
        self.assertEqual((out["label"], back["label"]), ("off the book until Jan 01 06:53 ET", "back on the book"))
        # the day's own total and the curve say the same as the market rows
        self.assertAlmostEqual(self.hist(m, "2027-01-01")["pnl"], -2.0 + 0.5, places=2)
        self.assertAlmostEqual(m["curves"]["today"][-1][2], -1.5, places=2)

    def test_the_old_way_with_the_switch_off(self):
        with mock.patch.dict(os.environ, {"IMM_DASH_RETURNS": "0"}):
            b, m = self.build()
        self.assertEqual([e["kind"] for e in b.exits], ["offset"])
        self.assertAlmostEqual(self.day(m, "2027-01-01"), 100 * (16 - 24) / 100, places=6)
        self.assertFalse(os.path.exists(os.path.join(dash.CACHE_DIR, "take_backs.json")))

    def test_without_the_bots_line_the_same_lot_back_unfilled_is_the_return(self):
        os.remove(os.path.join(self.dir, "incentive-mm-20261230-000000.log"))
        b, m = self.build()
        self.assert_the_lot_reads_right(m)
        self.assertEqual([e["kind"] for e in b.exits], ["offset", "return"])

    def test_the_same_lot_bought_again_is_not_a_return(self):
        os.remove(os.path.join(self.dir, "incentive-mm-20261230-000000.log"))
        self._jsonl("fills_2027-01-01.jsonl", [
            {"ts": _ts("2027-01-01T11:50:00Z"), "fill_id": "f1", "ticker": "KXR-1", "event_ticker": "KXR",
             "side": "yes", "action": "buy", "count": 100, "yes_price_cents": 24, "is_taker": False,
             "our_book_side": "bid", "is_pad": False, "pos_before": 0, "pos_after": 100}])
        b, m = self.build()
        self.assertEqual([e["kind"] for e in b.exits], ["offset"])
        self.assertAlmostEqual(self.day(m, "2027-01-01"), 100 * (16 - 24) / 100, places=6)     # bought at 24, now 16

    def test_a_lot_booked_back_onto_a_position_sold_since(self):
        # sold 40 @ 20 while the lot was away: the return closes them (-$1.60) and leaves 60 @ 24
        lots = {s[:2]: (100, 24) for s in self.r[:4]}
        lots.update({("2027-01-01", "05:03"): (-40, 20), ("2027-01-01", "11:48"): (-40, 20),
                     ("2027-01-01", "11:53"): (60, 24), ("2027-01-01", "19:58"): (60, 24)})
        self.write_marks(lots)
        self._jsonl("realized_2027-01-01.jsonl", [
            {"ts": "2027-01-01T11:54:10+00:00", "ticker": "KXR-1", "event_ticker": "KXR",
             "realized_delta_dollars": -1.6}])
        self.write_log(self.LINE.format("-40.00 @ 20.00c", "+60.00 @ 24.00c", "+60.00", "-1.60"))
        _b, m = self.build()
        # net 60 held all day by the account, 18 -> 16
        self.assertAlmostEqual(self.day(m, "2027-01-01"), 60 * (16 - 18) / 100, places=6)

    def test_a_return_outlives_the_record_of_its_drop(self):
        self.build()
        with open(os.path.join(dash.CACHE_DIR, "take_backs.json"), encoding="utf-8") as f:
            kept = json.load(f)
        self.assertEqual([r["lot"] for r in kept["rows"]], [[100.0, 24.0, 18.0, 20.0]])
        os.remove(os.path.join(self.dir, "settlements_2027-01-01.jsonl"))
        os.remove(os.path.join(self.dir, "marks_2026-12-31.jsonl"))
        self.a = self.a[5:]
        self.write_marks({s[:2]: (100, 24) for s in self.r[4:]})
        b, m = self.build()
        self.assertEqual([(e["kind"], e["pos"]) for e in b.exits if e["t"] == "KXR-1"], [("return", -100.0)])
        self.assertAlmostEqual(m["markets"]["KXR-1"]["w"]["today"]["pnl"], -2.0, places=6)

    def test_kalshis_later_settlement_counts_once(self):
        self.write_marks({s[:2]: (100, 24) for s in self.r[:-1]})            # settled NO before 19:58
        self._jsonl("settlements_2027-01-01.jsonl", [
            self.drop(), {"ts": "2027-01-01T19:00:00+00:00", "ticker": "KXR-1", "event_ticker": "KXR", "result": "no",
                          "settle_price_cents": 0.0, "own_pos_at_settle": 100, "own_avg_cents": 24,
                          "market_realized_dollars": -24.0}])
        self._jsonl("realized_2027-01-01.jsonl", [
            {"ts": "2027-01-01T19:00:00+00:00", "ticker": "KXR-1", "event_ticker": "KXR",
             "realized_delta_dollars": -24.0}])
        b = dash.Builder(self.NOW, api=True, api_force=False)
        b.load()
        asked = []
        b.market_lookup = lambda tickers: asked.extend(tickers) or {
            "KXR-1": {"ticker": "KXR-1", "status": "finalized", "result": "no",
                      "settlement_ts": "2027-01-01T18:59:00Z"}}
        b.build_exits()
        self.assertEqual(asked, [])                                          # the account never lost it
        mk, _e = b.window_markets(b.windows["today"]["start"], b.windows["today"]["end"])
        self.assertAlmostEqual(mk["KXR-1"]["pnl"], 100 * (0 - 18) / 100, places=6)
        self.assertEqual(mk["KXR-1"]["settled"], "settled NO")

    def test_the_bots_log_is_read_on_and_only_for_a_drop_with_no_return(self):
        p = os.path.join(self.dir, "x.log")
        good = self.LINE.format("+0.00 @ 0.00c", "+100.00 @ 24.00c", "+100.00", "+0.00").encode()
        other = (b"2027-01-01 11:53:31Z [IMM] own-book take-back: KXQ-1 the +7.00 @ 5.00c dropped 01-01 02:31Z is NOT "
                 b"taken back: the account's position changed after the drop\n"
                 b"2027-01-01 11:53:31Z [IMM] own-book take-back: KXQ-1: read failed ('503'); again in 5 min\n")
        short = good.replace(b"KXR-1", b"KXS-1").replace(b"the +100.00 @ 24.00c", b"the -15.50 @ 7.25c")
        whole = other * 3 + good + other * 3 + short
        with open(p, "wb") as f:
            f.write(whole + good[:60])                                       # the last line still being written
        want = [{"ts": _ts("2027-01-01T11:53:31Z"), "t": "KXR-1", "pos": 100.0, "avg": 24.0},
                {"ts": _ts("2027-01-01T11:53:31Z"), "t": "KXS-1", "pos": -15.5, "avg": 7.25}]
        for chunk in (dash.TAKE_BACK_CHUNK, 500):                            # a chunk may cut a line in two
            with mock.patch.object(dash, "TAKE_BACK_CHUNK", chunk):
                self.assertEqual(dash.read_take_backs(p), (want, len(whole)))
        with open(p, "ab") as f:
            f.write(good[60:])
        self.assertEqual(dash.read_take_backs(p, len(whole)), (want[:1], len(whole) + len(good)))
        self.assertEqual(dash.read_take_backs(p, 10 ** 9)[0], want + want[:1])      # a new file under the name
        # with every drop's return found, the next build opens no log
        self.build()
        with mock.patch.object(dash, "read_take_backs", side_effect=AssertionError("read again")):
            _b, m = self.build()
        self.assert_the_lot_reads_right(m)

    # ---- the middle of the book ---------------------------------------------------
    def test_the_days_pnl_at_the_middle_of_the_book(self):
        b, m = self.build()
        # 1/01: KXR 20 -> 21 on 100, KXA 50 -> 52 on 10, against 18 -> 16 and 60 -> 65 at the last trade
        d, h = m["days"]["2027-01-01"], self.hist(m, "2027-01-01")
        self.assertAlmostEqual(h["pnl"], -2.0 + 0.5, places=2)
        self.assertAlmostEqual(h["pnl_mid"], 1.0 + 0.2, places=2)
        self.assertAlmostEqual(h["net_mid"] - h["net"], 2.7, places=2)
        self.assertAlmostEqual(d["mid_gap"], 2.7, places=2)
        self.assertAlmostEqual(m["windows"]["today"]["mid_gap"], 2.7, places=2)
        # 12/31: the lot went 21 -> 20, KXA stood still at 50 (its last trade 55 -> 60)
        h = self.hist(m, "2026-12-31")
        self.assertAlmostEqual(h["pnl"], -1.0 + 0.5, places=2)
        self.assertAlmostEqual(h["pnl_mid"], -1.0, places=2)
        s = dash.summary_of(m)
        self.assertAlmostEqual(s["windows"]["today"]["pnl_mid"], 1.2, places=2)
        self.assertEqual({r["d"]: r["pnl_mid"] for r in s["days"]}["2026-12-31"], -1.0)

    def test_the_middle_off(self):
        with mock.patch.dict(os.environ, {"IMM_DASH_MID": "0"}):
            _b, m = self.build()
        self.assertIsNone(m["windows"]["today"]["mid_gap"])
        self.assertNotIn("pnl_mid", self.hist(m, "2027-01-01"))
        self.assertIsNone(dash.summary_of(m)["windows"]["today"]["pnl_mid"])
        self.assert_the_lot_reads_right(m)

    def test_one_read_of_a_past_file_gives_what_the_whole_parse_gives(self):
        for d in ("2026-12-31", "2027-01-01"):
            path = os.path.join(self.dir, f"marks_{d}.jsonl")
            val = dash.parse_marks_file(path, keep_hours=False)
            got = dash.mid_rows(path, [g[:6] for g in val["gone"]])
            self.assertEqual((got["dmid"], got["gone"]), (val["dmid"], val["gone"]), d)
        self.assertEqual([g[6] for g in val["gone"]], [20.0])

    def test_past_files_fill_in_one_a_build_newest_first(self):
        self.write_cycles("2026-12-30", ("05:00:00",))
        self.a.insert(0, ("2026-12-30", "05:03", 50, 54))
        self.r.insert(0, ("2026-12-30", "05:03", 21, 20))
        self.write_marks({s[:2]: (100, 24) for s in self.r})
        whole = dash.parse_marks_file

        def before_this_change(*a, **k):
            val = dict(whole(*a, **k))
            val.pop("dmid")
            return dict(val, gone=[g[:6] for g in val["gone"]], came=[c[:2] for c in val["came"]])
        with mock.patch.object(dash, "parse_marks_file", before_this_change):
            _b, m = self.build()
        self.assertNotIn("pnl_mid", self.hist(m, "2027-01-01"))
        have = []
        for _ in range(2):
            _b, m = self.build()
            have.append([r["d"] for r in m["history"] if r.get("pnl_mid") is not None])
            self.assert_the_lot_reads_right(m)
        self.assertEqual(have, [["2026-12-31", "2027-01-01"], ["2026-12-30", "2026-12-31", "2027-01-01"]])
        self.assertAlmostEqual(self.hist(m, "2026-12-30")["pnl_mid"], 0.0, places=2)
        self.assertIsNotNone(m["windows"]["today"]["mid_gap"])

    # ---- the middle since inception (Jack 2027-01-01: "Yes") ---------------------
    def test_since_inception_adds_the_archived_days_gaps_to_the_30_day_windows(self):
        b = dash.Builder(self.NOW, api=False, api_force=False)
        ends = {0.0: 0.0, 10.0: 4.0, 20.0: 2.5}
        b.mid_diff, b.exits = dict(ends), []
        s, e = dash.et_midnight(dash._iso_date("2026-12-30")), dash.et_midnight(dash._iso_date("2026-12-31"))
        days = {"2026-12-30": {"s": s, "e": e, "ok": True, "e0": 0.0, "e1": 10.0, "mid_gap": 4.0},
                "2026-12-31": {"s": e, "e": e + 3600, "ok": True, "e0": 10.0, "e1": 20.0, "mid_gap": -1.5}}
        wins = {"30d": ({}, (0.0, 20.0, True)), "all": ({}, (-5.0, 20.0, True))}
        # before the last trade was the basis the two are one; a day with no P&L adds none
        inc = {"2026-09-10": [0, 5.0, True], "2026-11-20": [0, 1.0, True], "2026-11-21": [0, 0.0, False],
               "2026-12-01": [0, 2.0, True]}
        got = b.mid_windows(wins, days, inc)
        self.assertEqual(got["30d"], {"mid_gap": 2.5, "mid_wait": 0})
        self.assertEqual(got["all"], {"mid_gap": None, "mid_wait": 2})
        self.assertEqual(dash.load_day_mid(), {"2026-12-30": 4.0})            # a whole day is kept, a running one not
        dash.save_day_mid({"2026-11-20": -7.0, "2026-12-01": 1.25})
        self.assertEqual(b.mid_windows(wins, days, inc)["all"], {"mid_gap": -3.25, "mid_wait": 0})
        # the 30-day window still waiting for a file: both say how many days
        del b.mid_diff[0.0]
        days["2026-12-30"]["mid_gap"] = None
        got = b.mid_windows(wins, days, inc)
        self.assertEqual([got[k] for k in ("30d", "all")], [{"mid_gap": None, "mid_wait": 1}] * 2)
        with mock.patch.dict(os.environ, {"IMM_DASH_MID": "0"}):
            got = b.mid_windows(wins, days, inc)
        self.assertEqual([got[k] for k in ("30d", "all")], [{"mid_gap": None, "mid_wait": 0}] * 2)

    def test_the_one_off_gives_the_gaps_the_build_gives(self):
        os.remove(os.path.join(self.dir, "incentive-mm-20261230-000000.log"))
        _b, m = self.build()
        want = m["days"]["2026-12-31"]["mid_gap"]
        self.assertAlmostEqual(want, -0.5, places=2)
        root = dash.day_archive_dir()
        self.assertIn("2026-12-31", dash.archived_days())
        os.remove(os.path.join(dash.CACHE_DIR, dash.DAY_MID))
        self.assertEqual(dash.fill_day_mid(only=["2026-12-31"]), {"2026-12-31": want})
        self.assertEqual(dash.load_day_mid(), {})                             # a check saves nothing
        with mock.patch.object(dash, "HISTORY_DAYS", -10 ** 4):               # every archived day is past the history
            self.assertEqual(dash.fill_day_mid(), {"2026-12-31": want})
            self.assertEqual(dash.load_day_mid(), {"2026-12-31": want})
            self.assertEqual(dash.fill_day_mid(), {})                         # nothing left to do
        # an archived P&L holding a transfer the files do not show: named, left out
        os.remove(os.path.join(dash.CACHE_DIR, dash.DAY_MID))
        _archive_day(root, "2026-12-31", {"KXR-1": _day_row(pnl=3.0, xfer=3.0)})
        self.assertEqual(dash.fill_day_mid(only=["2026-12-31"]), {})

    def test_one_pass_over_files_finds_what_the_whole_parse_finds(self):
        paths = [os.path.join(self.dir, f"marks_{d}.jsonl") for d in ("2026-12-31", "2027-01-01")]
        vals = [dash.parse_marks_file(p, keep_hours=False) for p in paths]
        got = dash.mid_scan(paths, self.NOW)
        self.assertEqual(sorted(got["dmid"].items()), [x for v in vals for x in v["dmid"]])
        for k in ("gone", "came"):
            self.assertEqual([x for x in got[k] if x in vals[0][k] + vals[1][k]], vals[0][k] + vals[1][k], k)
        cut = vals[1]["dmid"][0][0]
        self.assertEqual(max(dash.mid_scan(paths, cut)["dmid"]), cut)         # nothing after `until`


class ShortWindowTests(unittest.TestCase):
    """The Movers' 15 min / 30 min / 1 hour / 3 hours: between two 5-minute
    position snapshots, with the rewards of the cycles in between."""

    BASE = _ts("2026-09-28T16:00:30Z")
    CYCLE_USD = 0.1 * 864 * 30 / 86400       # KXA-1's accrual per 30 s cycle

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = (dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR)
        dash.STATUS_DIR = self.dir
        dash.DASH_DIR = os.path.join(self.dir, "dashboard")
        dash.CACHE_DIR = os.path.join(dash.DASH_DIR, "cache")

    def tearDown(self):
        dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR = self._old
        shutil.rmtree(self.dir, ignore_errors=True)

    def _day(self, day, t0, t1, mtime=None, base=None):
        """Cycles every 30 s over [t0, t1] (KXA-1 at 0.1 x $864/day) and a
        snapshot half a second into every fifth-minute cycle from `base`,
        as the bot stamps them: KXA-1 long 10 @ 40c, its mark up 1c a
        snapshot from 40c at `base`; KXB-1 short 5, its mark flat."""
        base = self.BASE if base is None else base
        cyc, marks = [], []
        ts = t0
        while ts <= t1:
            cyc.append(CycleParseTests._row(
                datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "KXA-1", 0.1, 864))
            if (ts - base) % 300 == 0:
                s = datetime.fromtimestamp(ts + 0.5, timezone.utc).isoformat()
                marks.append({"ts": s, "ticker": "KXA-1", "pos": 10, "avg_cents": 40,
                              "mark_cents": 40 + (ts - base) / 300})
                marks.append({"ts": s, "ticker": "KXB-1", "pos": -5, "avg_cents": 60, "mark_cents": 55})
            ts += 30
        paths = [os.path.join(self.dir, f"cycle_log_{day}.csv"), os.path.join(self.dir, f"marks_{day}.jsonl")]
        with open(paths[0], "w", encoding="utf-8", newline="") as f:
            f.write(",".join(dash._CYCLE_FIELDS) + "\n")
            for r in cyc:
                f.write(",".join(str(x) for x in r) + "\n")
        with open(paths[1], "w", encoding="utf-8") as f:
            for r in marks:
                f.write(json.dumps(r) + "\n")
        if mtime is not None:                    # a completed day file
            for p in paths:
                os.utime(p, (mtime, mtime))

    def _fill(self, day, ts):
        with open(os.path.join(self.dir, f"fills_{day}.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": ts, "fill_id": f"f{ts}", "ticker": "KXA-1", "event_ticker": "KXA",
                                "side": "yes", "action": "buy", "count": 1, "yes_price_cents": 50,
                                "is_taker": False, "our_book_side": "bid", "is_pad": False}) + "\n")

    def test_windows_run_between_snapshots(self):
        self._day("2026-09-28", _ts("2026-09-28T16:00:00Z"), _ts("2026-09-28T19:59:30Z"))
        self._fill("2026-09-28", _ts("2026-09-28T19:35:00Z"))       # in the 30 min, not the 15
        m = dash.Builder(_ts("2026-09-28T20:00:00Z"), api=False, api_force=False).build()
        end = _ts("2026-09-28T19:55:30Z") + 0.5                       # the newest snapshot
        for key, mins in (("m15", 15), ("m30", 30), ("h1", 60), ("h3", 180)):
            w, a = m["windows"][key], m["markets"]["KXA-1"]["w"][key]
            self.assertEqual((w["start"], w["end"]), (end - mins * 60, end), key)
            self.assertFalse(w["pnl_na"], key)
            self.assertTrue(w.get("hidden"), key)                   # not a page-window button
            # long 10, the mark up 1c per 5-minute snapshot
            self.assertAlmostEqual(a["pnl"], 10 * (mins / 5) / 100, places=6, msg=key)
            # the cycles stamped after the start snapshot, up to the end one
            self.assertAlmostEqual(a["rew"], mins * 2 * self.CYCLE_USD, places=4, msg=key)
            self.assertEqual((a["mk0"], a["mk1"]), (40 + (w["start"] - 0.5 - self.BASE) / 300,
                                                    40 + (end - 0.5 - self.BASE) / 300), key)
        self.assertEqual(m["windows"]["m15"]["desc"], "3:40 PM to 3:55 PM ET")
        self.assertNotIn("fills", m["markets"]["KXA-1"]["w"]["m15"])
        self.assertEqual(m["markets"]["KXA-1"]["w"]["m30"]["fills"], 1)
        # a flat short position neither moved nor earned: not on the page
        self.assertFalse(set(m["markets"]["KXB-1"]["w"]) & {"m15", "m30", "h1", "h3"})
        self.assertIn("today", m["markets"]["KXB-1"]["w"])
        # the page windows are untouched: today's rewards are every credited cycle
        self.assertAlmostEqual(m["markets"]["KXA-1"]["w"]["today"]["rew"], (480 - 1) * self.CYCLE_USD, places=4)

    def test_no_recent_snapshot_ends_now_without_pnl(self):
        self._day("2026-09-28", _ts("2026-09-28T16:00:00Z"), _ts("2026-09-28T19:59:30Z"))
        now = _ts("2026-09-28T20:30:00Z")                            # 34.5 min after the last one
        m = dash.Builder(now, api=False, api_force=False).build()
        w = m["windows"]["h1"]
        self.assertEqual((w["start"], w["end"]), (now - 3600, now))
        self.assertTrue(w["pnl_na"])
        self.assertIn("no position snapshot since 3:55 PM ET", w["desc"])
        # the bot's last half hour of cycles still counts
        self.assertAlmostEqual(m["markets"]["KXA-1"]["w"]["h1"]["rew"], 59 * self.CYCLE_USD, places=4)

    def test_a_window_across_utc_midnight_reads_the_cached_tail(self):
        # the 3 hours at 01:00Z reach back into yesterday's completed file
        now, base = _ts("2026-09-29T01:00:00Z"), _ts("2026-09-28T21:00:30Z")
        self._day("2026-09-28", _ts("2026-09-28T21:00:00Z"), _ts("2026-09-28T23:59:30Z"),
                  mtime=now - 3000, base=base)
        self._day("2026-09-29", _ts("2026-09-29T00:00:00Z"), _ts("2026-09-29T00:59:30Z"), base=base)
        files = {"cycle": "cycle_log_2026-09-28.csv", "marks": "marks_2026-09-28.jsonl"}

        def h3():
            m = dash.Builder(now, api=False, api_force=False).build()
            return m["windows"]["h3"]["start"], m["markets"]["KXA-1"]["w"]["h3"]

        def cached(name):
            with open(os.path.join(dash.CACHE_DIR, f"{name}.pkl"), "rb") as f:
                return dash.pickle.load(f)

        start, first = h3()
        self.assertEqual(start, _ts("2026-09-28T21:55:30Z") + 0.5)
        self.assertAlmostEqual(first["pnl"], 10 * 36 / 100, places=6)
        # every cycle in between but 00:00:00Z, the first of its file (no gap before it)
        self.assertAlmostEqual(first["rew"], (360 - 1) * self.CYCLE_USD, places=4)
        for name, fn in files.items():
            self.assertTrue(cached(name)["files"][fn]["val"]["fine"], name)
        self.assertEqual(h3(), (start, first))                      # the second build reads the cache
        # an entry cached before the tail was kept is parsed again, once
        for name, fn in files.items():
            blob = cached(name)
            blob["files"][fn]["val"].pop("fine")
            with open(os.path.join(dash.CACHE_DIR, f"{name}.pkl"), "wb") as f:
                dash.pickle.dump(blob, f)
        self.assertEqual(h3(), (start, first))
        for name, fn in files.items():
            self.assertTrue(cached(name)["files"][fn]["val"]["fine"], name)
        # once the windows have moved past it the tail leaves the cache
        dash.Builder(_ts("2026-09-29T06:00:00Z"), api=False, api_force=False).build()
        for name, fn in files.items():
            self.assertFalse(cached(name)["files"][fn]["val"]["fine"], name)


class DarkListTests(unittest.TestCase):
    """D.dark, the DARK MARKETS section (P3 of the hand-intervention study,
    Jack 2026-12-03: "Build P1 and P3"): imm_why.dark_list by reason, each
    reason trimmed to its DARK_PER_GROUP biggest markets after imm_why has
    counted what is worth a look; a failed build is (None, why), never a
    broken page. imm_why is a stand-in (its own tests: test_imm_why)."""
    NOW = datetime(2026, 12, 3, 16, 0, tzinfo=timezone.utc).timestamp()

    def _dark(self, dark_list, imm=True):
        import sys
        import types
        b = dash.Builder(self.NOW, api=False, api_force=False)
        with mock.patch.dict(sys.modules, {"imm_why": types.SimpleNamespace(dark_list=dark_list)}), \
                mock.patch.object(dash, "_import_imm", lambda: (None, object() if imm else None)):
            return b, b._dark()

    def test_each_reason_keeps_its_biggest_markets(self):
        n = dash.DARK_PER_GROUP + 5
        d = {"n_dark": n, "n_look": 7, "look_usd": 1.0,
             "by_reason": [{"code": "caps_full", "deliberate": False, "n": n, "n_look": 7,
                            "markets": [{"ticker": f"KXZZ-{i}", "est_per_day": 2.0 - i / 100}
                                        for i in range(n)]}]}
        seen = []
        _b, (got, err) = self._dark(lambda now: seen.append(now) or d)
        self.assertIsNone(err)
        self.assertEqual(seen, [datetime(2026, 12, 3, 16, 0, tzinfo=timezone.utc)])
        g = got["by_reason"][0]
        self.assertEqual([m["ticker"] for m in g["markets"]],
                         [f"KXZZ-{i}" for i in range(dash.DARK_PER_GROUP)])
        self.assertEqual((got["n_look"], g["n_look"], g["n"]), (7, 7, n))   # counted before the trim

    def test_a_failed_build_is_none_and_why(self):
        def boom(now):
            raise RuntimeError("no cycle log")
        b, got = self._dark(boom)
        self.assertEqual(got, (None, "RuntimeError: no cycle log"))
        self.assertTrue(any(w.startswith("dark markets: RuntimeError") for w in b.warnings), b.warnings)
        _b, got = self._dark(boom, imm=False)
        self.assertEqual(got, (None, "incentive_mm did not import"))



class LiveResumeTests(unittest.TestCase):
    """Jack 2026-12-12: "make the build faster so it doesn't take 20 min". A
    growing day file is read on from where the last build stopped (a
    LiveCheckpoints): the result must be the whole parse's, exactly, at any
    cut (mid-line too), with the cut-off time and fine_from moving on."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = dash.CACHE_DIR
        dash.CACHE_DIR = os.path.join(self.dir, "cache")

    def tearDown(self):
        dash.CACHE_DIR = self._old
        shutil.rmtree(self.dir, ignore_errors=True)

    def _cycle_bytes(self):
        lines = [",".join(dash._CYCLE_FIELDS)]
        t0 = _ts("2026-09-28T04:00:00Z")
        k = 0
        for c in range(60):
            ts = t0 + 30 * c + (1200 if c >= 40 else 0)       # one gap past MAX_DT
            stamp = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            for j, t in enumerate(("KXA-1", "KXB-1", "KXC-1", "KXD-1")):
                if (c + j) % 7 == 0:
                    continue                                  # not quoted this cycle
                k += 1
                r = CycleParseTests._row(stamp, t, 0.05 * (1 + (k % 5)), 864,
                                         10 * (k % 3), 5 * (k % 2), 40, 45 if k % 2 else "")
                r[32] = "run1" if c < 25 else "run2"
                lines.append(",".join(str(x) for x in r))
        return ("\n".join(lines) + "\n").encode("utf-8"), t0

    def _write(self, path, data):
        with open(path, "wb") as f:
            f.write(data)

    def test_cycle_resume_matches_the_whole_parse(self):
        data, t0 = self._cycle_bytes()
        path = os.path.join(self.dir, "cycle_log_2026-09-28.csv")
        ref_path = os.path.join(self.dir, "ref", "cycle_log_2026-09-28.csv")
        os.makedirs(os.path.dirname(ref_path))
        n = len(data)
        cuts = [n // 9 + 3, n // 5, n // 3 - 7, n // 2, 2 * n // 3 + 11, 5 * n // 6, n]
        for i, cut in enumerate(cuts):
            mt = t0 + 3000 * (i + 1) / len(cuts) + (600 if cut == n else 0)
            ff = t0 + 300 * i
            self._write(path, data[:cut])
            live = dash.LiveCheckpoints("cyc")                # from disk each time
            got = dash.parse_cycle_file(path, keep_last=True, max_ts=mt, fine_from=ff,
                                        live=live, whole=True)
            live.save()
            # the whole parse of the same complete lines
            self._write(ref_path, data[:data.rfind(b"\n", 0, cut) + 1])
            want = dash.parse_cycle_file(ref_path, keep_last=True, max_ts=mt, fine_from=ff)
            self.assertEqual(repr(got), repr(want), f"cut {i} at byte {cut}")
            self.assertTrue(want["hourly"] and want["cycles"])
        # read on to the end, no cut-off: the plain whole parse
        got = dash.parse_cycle_file(path, keep_last=True, fine_from=t0 + 1800,
                                    live=dash.LiveCheckpoints("cyc"), whole=True)
        want = dash.parse_cycle_file(path, keep_last=True, fine_from=t0 + 1800)
        self.assertEqual(repr(got), repr(want))
        self.assertTrue(want["fine"] and want["last"] and want["rest"])

    def test_cycle_checkpoint_is_not_used_when_it_does_not_fit(self):
        data, t0 = self._cycle_bytes()
        path = os.path.join(self.dir, "cycle_log_2026-09-28.csv")
        self._write(path, data[:len(data) // 2])
        live = dash.LiveCheckpoints("cyc")
        dash.parse_cycle_file(path, keep_last=True, max_ts=t0 + 900, fine_from=t0,
                              live=live, whole=True)
        live.save()
        self.assertIsNotNone(dash.LiveCheckpoints("cyc").get(path, t0 + 900))
        # an earlier cut-off than the one read to
        self.assertIsNone(dash.LiveCheckpoints("cyc").get(path, t0 + 600))
        # the same file rewritten (same length, other bytes before the offset)
        self._write(path, data[:len(data) // 2].replace(b"KXA-1", b"KXZ-1", 1))
        self.assertIsNone(dash.LiveCheckpoints("cyc").get(path, t0 + 900))
        # cut shorter than the offset
        self._write(path, data[:100])
        self.assertIsNone(dash.LiveCheckpoints("cyc").get(path, t0 + 900))
        # and a parse that cannot use it still gives the whole parse
        self._write(path, data)
        got = dash.parse_cycle_file(path, keep_last=True, max_ts=t0 + 900, fine_from=t0,
                                    live=dash.LiveCheckpoints("cyc"), whole=True)
        self.assertEqual(repr(got), repr(dash.parse_cycle_file(
            path, keep_last=True, max_ts=t0 + 900, fine_from=t0)))

    def test_marks_resume_matches_the_whole_parse(self):
        t0 = _ts("2026-09-28T04:00:00Z")
        lines = []
        for c in range(40):
            stamp = datetime.fromtimestamp(t0 + 300 * c, timezone.utc).isoformat()
            for j, t in enumerate(("KXA-1", "KXB-1", "KXC-1")):
                if (c + 2 * j) % 9 == 0:
                    continue                      # out of the book for a snapshot
                lines.append(json.dumps({"ts": stamp, "ticker": t, "pos": 5 + j, "avg_cents": 40,
                                         "mark_cents": 40 + (c + j) % 6}))
        data = ("\n".join(lines) + "\n").encode("utf-8")
        path = os.path.join(self.dir, "marks_2026-09-28.jsonl")
        ref_path = os.path.join(self.dir, "ref", "marks_2026-09-28.jsonl")
        os.makedirs(os.path.dirname(ref_path))

        def queries():
            return {f"q{i}": (t, t0 + 170 * i, 300) for i, t in
                    enumerate(("KXA-1", "KXB-1", "KXC-1") * 8)}
        n = len(data)
        cuts = [n // 7 + 5, n // 3, n // 2 - 3, 3 * n // 4, n]
        for i, cut in enumerate(cuts):
            mt = t0 + 12000 * (i + 1) / len(cuts) - 1
            self._write(path, data[:cut])
            live = dash.LiveCheckpoints("mk")
            qa, qb = queries(), queries()
            got = dash.parse_marks_file(path, keep_hours=True, queries=qa, max_ts=mt,
                                        fine_from=t0 + 3600, live=live, whole=True)
            live.save()
            self._write(ref_path, data[:data.rfind(b"\n", 0, cut) + 1])
            want = dash.parse_marks_file(ref_path, keep_hours=True, queries=qb, max_ts=mt,
                                         fine_from=t0 + 3600)
            self.assertEqual(repr(got), repr(want), f"cut {i} at byte {cut}")
            self.assertEqual(qa, qb)
            self.assertTrue(want["totals"] and want["gone"])
        self.assertTrue(any(v[0] == "ok" for v in qa.values()))


class StuckMarkoutTests(unittest.TestCase):
    """A fill minutes before 00:00 UTC whose market then leaves the book: its
    mark-out window ends in the next day's file with no mark. Once a file's
    snapshots are past the window it is final (no mark); it was held open
    until the next day's file completed, and the day before's whole marks
    file was re-read in every build meanwhile (2026-12-12)."""

    NOW = _ts("2026-10-30T20:00:00Z")

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = (dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR)
        dash.STATUS_DIR = self.dir
        dash.DASH_DIR = os.path.join(self.dir, "dashboard")
        dash.CACHE_DIR = os.path.join(dash.DASH_DIR, "cache")
        for d in ("2026-10-29", "2026-10-30"):
            with open(os.path.join(self.dir, f"cycle_log_{d}.csv"), "w", encoding="utf-8",
                      newline="") as f:
                f.write(",".join(dash._CYCLE_FIELDS) + "\n")
                for ts in (f"{d}T04:00:00Z", f"{d}T04:00:30Z"):
                    f.write(",".join(str(x) for x in CycleParseTests._row(
                        ts, "KXA-1", 0.1, 864, 10, 10, 50, 52)) + "\n")
        # KXB-1 is in the book to 23:50, then gone; KXA-1 stays
        self._marks("2026-10-29", [("23:45", ("KXA-1", "KXB-1")), ("23:50", ("KXA-1", "KXB-1")),
                                   ("23:59", ("KXA-1",))])
        self._marks("2026-10-30", [("00:04", ("KXA-1",)), ("04:00", ("KXA-1",)),
                                   ("19:58", ("KXA-1",))])
        fill = {"ts": _ts("2026-10-29T23:52:00Z"), "fill_id": "f1", "ticker": "KXB-1",
                "event_ticker": "KXB", "side": "yes", "action": "buy", "count": 1,
                "yes_price_cents": 48, "is_taker": False, "our_book_side": "bid",
                "is_pad": False, "pos_before": 0, "pos_after": 1}
        with open(os.path.join(self.dir, "fills_2026-10-29.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(fill) + "\n")
        with open(os.path.join(self.dir, "imm_state.json"), "w", encoding="utf-8") as f:
            json.dump({"selected_tickers": ["KXA-1"], "own_pos": {"KXA-1": 10},
                       "own_avg": {"KXA-1": 40}}, f)
        with open(os.path.join(self.dir, "status_incentive_mm.json"), "w", encoding="utf-8") as f:
            json.dump({"updated_at": "2026-10-30T19:59:00Z", "mode": "LIVE"}, f)
        old = self.NOW - 12 * 3600                 # 10/29's files sat still: complete
        for name in ("cycle_log_2026-10-29.csv", "marks_2026-10-29.jsonl", "fills_2026-10-29.jsonl"):
            os.utime(os.path.join(self.dir, name), (old, old))

    def tearDown(self):
        dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR = self._old
        shutil.rmtree(self.dir, ignore_errors=True)

    def _marks(self, day, snaps):
        with open(os.path.join(self.dir, f"marks_{day}.jsonl"), "w", encoding="utf-8") as f:
            for hm, tickers in snaps:
                for t in tickers:
                    f.write(json.dumps({"ts": f"{day}T{hm}:00+00:00", "ticker": t, "pos": 10,
                                        "avg_cents": 40, "mark_cents": 50}) + "\n")

    def test_a_query_past_its_window_is_final_and_the_day_before_is_not_re_read(self):
        dash.Builder(self.NOW, api=False, api_force=False).load()
        mk = dash.load_json(os.path.join(dash.CACHE_DIR, "markouts_h.json"), {})
        fid = [k for k in mk if "f1" in k]
        self.assertEqual(len(fid), 1)
        self.assertEqual(mk[fid[0]], {"m5": None, "mk": None, "m4": None})
        with mock.patch.object(dash, "parse_marks_file", wraps=dash.parse_marks_file) as pm:
            dash.Builder(self.NOW + 600, api=False, api_force=False).load()
        read = [os.path.basename(c.args[0]) for c in pm.call_args_list]
        self.assertEqual(read, ["marks_2026-10-30.jsonl"])


class AssemblySpeedTests(unittest.TestCase):
    """The page assembly's shortcuts (Jack 2026-12-13: "make the page
    assembly faster too") answer exactly what the code they replace did:
    the same floats, in the same order."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = (dash.STATUS_DIR, dash.CACHE_DIR, dash._imm_mod)
        dash.STATUS_DIR = dash.CACHE_DIR = self.dir
        dash._imm_mod = None

    def tearDown(self):
        dash.STATUS_DIR, dash.CACHE_DIR, dash._imm_mod = self._old
        shutil.rmtree(self.dir, ignore_errors=True)

    @staticmethod
    def _hours_builder(seed=7):
        import random
        from collections import defaultdict
        rnd = random.Random(seed)
        b = dash.Builder.__new__(dash.Builder)
        b.hourly = defaultdict(lambda: defaultdict(float))
        b.rest = defaultdict(lambda: defaultdict(float))
        h_lo = int(_ts("2026-10-01T00:00:00Z") // 3600)
        for src in (b.hourly, b.rest):
            for k in range(60):
                hs = list(range(h_lo + rnd.randrange(0, 200), h_lo + rnd.randrange(200, 260)))
                rnd.shuffle(hs)                      # dict order is not hour order
                d = src[f"KXT{k}-{k % 3}"]
                for h in hs[:rnd.randrange(0, 40)]:
                    d[h] = rnd.choice([0.0, rnd.uniform(-1, 1) * 10 ** rnd.randrange(-4, 3), 0.1, 0.2, 0.3])
                if k % 5 == 0 and len(hs) > 50:      # two hours that cancel: a 0 sum
                    d[hs[45]], d[hs[46]] = 0.7, -0.7
        return b, h_lo

    @staticmethod
    def _old_window(b, w0, w1):
        """window_markets' own loop before hour_sums."""
        import math
        h0, h1 = int(w0 // 3600), int(math.ceil(w1 / 3600.0))
        out = ({}, {})
        for src, dst in ((b.hourly, out[0]), (b.rest, out[1])):
            for t, hs in src.items():
                s_ = 0.0
                for h, v in hs.items():
                    if h0 <= h < h1:
                        s_ += v
                if s_:
                    dst[t] = s_
        return out

    @staticmethod
    def _old_days(b, days):
        """daily_markets' bucketing before hour_sums."""
        import math
        from collections import defaultdict
        hour_day = {}
        for iso, a, e in days:
            for h in range(int(a // 3600), int(math.ceil(e / 3600.0))):
                hour_day[h] = iso
        rew = defaultdict(lambda: defaultdict(float))
        rest = defaultdict(lambda: defaultdict(float))
        for src, dst in ((b.hourly, rew), (b.rest, rest)):
            for t, hs in src.items():
                for h, v in hs.items():
                    k = hour_day.get(h)
                    if k is not None:
                        dst[k][t] += v
        return {iso: (dict(rew.get(iso, {})), dict(rest.get(iso, {}))) for iso, _a, _e in days}

    @staticmethod
    def _same(a, b):
        """Equal dicts in the same order, float for float (repr: -0.0 too)."""
        return [(k, repr(v)) for k, v in a.items()] == [(k, repr(v)) for k, v in b.items()]

    def test_hour_sums_match_the_window_and_day_loops(self):
        b, h_lo = self._hours_builder()
        t0 = h_lo * 3600.0
        spans = [(t0 + 20 * 3600, t0 + 44 * 3600), (t0 + 30 * 3600 + 900, t0 + 210 * 3600 + 1234.5),
                 (t0, t0 + 260 * 3600), (t0 + 100 * 3600, t0 + 100 * 3600 + 1)]
        # consecutive days; the third ends mid-hour and the fourth starts in
        # that hour (the later day takes it); the last ends at "now"
        days = [("d1", t0 + 24 * 3600, t0 + 48 * 3600), ("d2", t0 + 48 * 3600, t0 + 72 * 3600),
                ("d3", t0 + 72 * 3600, t0 + 96 * 3600 + 1800), ("d4", t0 + 96 * 3600, t0 + 120 * 3600),
                ("d5", t0 + 120 * 3600, t0 + 131 * 3600 + 77.0)]
        win, day = b.hour_sums(spans, days)
        self.assertEqual(len(win), len(spans))
        for (w0, w1), got in zip(spans, win):
            want = self._old_window(b, w0, w1)
            self.assertTrue(self._same(got[0], want[0]) and self._same(got[1], want[1]), (w0, w1))
        want_days = self._old_days(b, days)
        self.assertEqual(list(day), [d[0] for d in days])
        for iso, (r, s) in want_days.items():
            self.assertTrue(self._same(day[iso][0], r) and self._same(day[iso][1], s), iso)
        self.assertTrue(any(v == 0.0 for r, _s in day.values() for v in r.values()))  # zeros kept for days
        self.assertTrue(all(v for r, s in win for d in (r, s) for v in d.values()))   # never for windows
        # either part alone
        self.assertEqual(b.hour_sums(days=days)[1].keys(), day.keys())
        self.assertEqual(b.hour_sums(spans)[1], {})

    def test_family_memo_follows_the_series_records(self):
        b = dash.Builder.__new__(dash.Builder)
        b._fam_memo = None
        names = ["KXZZZQ", "KXEARNINGSMENTIONCCL", "KXLEXMAYOR", "KXAMZNCC", "KXRAIND"]
        for s in names:
            self.assertEqual(b.fam(s), dash.family_of(s))
        before = b.fam("KXZZZQ")
        with open(os.path.join(self.dir, dash.SERIES_META_CACHE), "w", encoding="utf-8") as f:
            json.dump({"at": 0, "series": {"KXZZZQ": {"c": "Elections", "t": ["US Elections"], "s": []}}}, f)
        dash.series_meta(force=True)                 # a refresh mid-build
        self.assertEqual(b.fam("KXZZZQ")[0], "Elections")
        self.assertNotEqual(before[0], "Elections")
        for s in names:
            self.assertEqual(b.fam(s), dash.family_of(s))
        b2 = dash.Builder.__new__(dash.Builder)       # each build starts its own memo
        b2._fam_memo = None
        self.assertEqual(b2.fam("KXZZZQ"), dash.family_of("KXZZZQ"))

    def test_worst_case_memo_follows_the_market_records(self):
        b = dash.Builder.__new__(dash.Builder)
        b.mrec = {"KXA-1": {"ev": "KXA", "st": "greater", "lo": 10, "hi": None, "mt": "binary"},
                  "KXA-2": {"ev": "KXA", "st": "greater", "lo": 20, "hi": None, "mt": "binary"}}
        b.evmeta = {}
        held = [("KXA-1", 10.0, 70.0), ("KXA-2", -10.0, 50.0)]
        first = b.worst_by_event(held)
        self.assertEqual(first, b.worst_by_event(held))
        self.assertEqual(first["KXA"][2], "strikes")
        b.mrec = {}                                   # new records: worked out again
        self.assertEqual(b.worst_by_event(held)["KXA"][2], "unknown")

    def test_archive_confirms_an_unchanged_day_without_reading_it(self):
        from datetime import date
        old_arch = dash.DAY_ARCHIVE_DIR
        dash.DAY_ARCHIVE_DIR = None
        try:
            y0, t0 = dash.et_midnight(date(2026, 9, 27)), dash.et_midnight(date(2026, 9, 28))
            days = {"2026-09-27": {"s": y0, "e": t0, "ok": True, "m": {"KXA-1": _day_row(rew=1.5)}}}
            self.assertEqual(dash.archive_days(days), ["2026-09-27"])
            path = os.path.join(dash.day_archive_dir(), "2026-09-27.json")
            real_open = open
            with mock.patch("builtins.open", side_effect=lambda p, *a, **k: real_open(p, *a, **k)) as mo:
                self.assertEqual(dash.archive_days(days), [])             # unchanged: no write
            self.assertNotIn(path, [c.args[0] for c in mo.call_args_list])  # and no read
            # a file changed behind the index's back is read and put right
            with open(path, "w", encoding="utf-8") as f:
                f.write("{}")
            self.assertEqual(dash.archive_days(days), ["2026-09-27"])
            days["2026-09-27"]["m"]["KXA-1"] = _day_row(rew=1.75)      # a later build knows more
            self.assertEqual(dash.archive_days(days), ["2026-09-27"])
            self.assertEqual(dash.archive_days(days), [])
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["m"]["KXA-1"], _day_row(rew=1.75))
        finally:
            dash.DAY_ARCHIVE_DIR = old_arch

    def test_num_is_unchanged(self):
        def old(x, dp):
            v = round(dash._f(x), dp)
            return int(v) if v == int(v) else v
        for x in (0.0, -0.0, 1.0, 2.5, -3.14159, 1e-9, 123456.789, float("inf"), float("-inf"),
                  float("nan"), None, "", "3.5", "x", 7, True, 0.0005, -0.00049):
            for dp in (1, 2, 3):
                self.assertEqual(repr(dash._num(x, dp)), repr(old(x, dp)), (x, dp))



class FastCoresTests(unittest.TestCase):
    """fast_cores: the build opts out of the efficient cores unless switched off."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = dash.DASH_DIR
        dash.DASH_DIR = self.dir
        self.calls = []

    def tearDown(self):
        dash.DASH_DIR = self._old
        shutil.rmtree(self.dir, ignore_errors=True)

    def _k32(self, ok=True):
        test = self

        class _Fn:
            def __init__(self, ret):
                self.ret = ret

            def __call__(self, *a):
                test.calls.append(a)
                return self.ret

        class _K32:
            GetCurrentProcess = _Fn(-1)
            SetProcessInformation = _Fn(1 if ok else 0)
        return _K32()

    def test_opts_out_of_power_throttling(self):
        if sys.platform != "win32":
            self.skipTest("Windows only")
        with mock.patch.dict(os.environ, {"IMM_DASH_FAST_CORES": "1"}), \
                mock.patch("ctypes.WinDLL", return_value=self._k32()):
            self.assertEqual(dash.fast_cores(), "fast cores (power throttling off)")
        (_h, cls, ref, size), = [c for c in self.calls if len(c) == 4]
        st = ref._obj
        self.assertEqual((cls, st.Version, st.ControlMask, st.StateMask, size), (4, 1, 1, 0, 12))

    def test_switched_off_by_env_or_file_never_calls_windows(self):
        with mock.patch.dict(os.environ, {"IMM_DASH_FAST_CORES": "0"}), \
                mock.patch("ctypes.WinDLL", return_value=self._k32()):
            self.assertIn("IMM_DASH_FAST_CORES=0", dash.fast_cores())
        with open(os.path.join(self.dir, dash.FAST_CORES_OFF), "w"):
            pass
        with mock.patch.dict(os.environ, {"IMM_DASH_FAST_CORES": "1"}), \
                mock.patch("ctypes.WinDLL", return_value=self._k32()):
            out = dash.fast_cores()
        self.assertTrue(out.startswith("left to"), out)
        self.assertEqual(self.calls, [])

    def test_a_refusal_or_an_error_never_raises(self):
        if sys.platform != "win32":
            self.skipTest("Windows only")
        with mock.patch.dict(os.environ, {"IMM_DASH_FAST_CORES": "1"}):
            with mock.patch("ctypes.WinDLL", return_value=self._k32(ok=False)):
                self.assertIn("SetProcessInformation error", dash.fast_cores())
            with mock.patch("ctypes.WinDLL", side_effect=OSError("no kernel32")):
                self.assertIn("left to Windows (OSError", dash.fast_cores())


class AccountReadAheadTests(unittest.TestCase):
    """Jack 2026-12-13: "Yes" -- the account read's Kalshi part runs on its
    own thread from the start of the build (AccountRead), beside the
    assembly: the same card, the same warnings, the build's log untouched."""

    NOW = AccountCardTests.NOW

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self._old = (dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR)
        dash.STATUS_DIR = os.path.join(self.root, "incentive-mm")
        dash.DASH_DIR = os.path.join(dash.STATUS_DIR, "dashboard")
        dash.CACHE_DIR = os.path.join(dash.DASH_DIR, "cache")
        os.makedirs(dash.CACHE_DIR)
        os.makedirs(os.path.join(self.root, "portfolio-digest"))
        self.stdout0 = sys.stdout
        self.D = {"markets": {"KXRAIN-26OCT29-NYC": {"ev": "KXRAIN-26OCT29", "pos": 3.0}}, "days": {}}
        self.go = threading.Event()
        self.calls = []

    def tearDown(self):
        self.go.set()
        sys.stdout = self.stdout0
        dash.STATUS_DIR, dash.DASH_DIR, dash.CACHE_DIR = self._old
        shutil.rmtree(self.root, ignore_errors=True)

    def _build(self, fail=False):
        def build(now_utc, prior_before=None, with_unpaid=True):
            self.calls.append((now_utc, prior_before, with_unpaid))
            self.assertTrue(self.go.wait(10))
            print("2026-10-29 23:30:01Z positions: 4 unsettled events")
            print("2026-10-29 23:30:02Z ! perps balance read failed: HTTP 503")
            if fail:
                raise RuntimeError("HTTP 503 on /portfolio/balance")
            return AccountCardTests._pf()
        return build

    def _patches(self, build):
        import send_portfolio_digest as spd
        return contextlib.ExitStack(), [mock.patch.object(spd, "build_portfolio", build),
                                        mock.patch.object(spd, "_SERIES_CATS", {})]

    def test_the_card_is_the_one_the_read_alone_makes(self):
        stack, ps = self._patches(self._build())
        with stack:
            for pch in ps:
                stack.enter_context(pch)
            self.go.set()
            alone = dash.account_now(self.D, self.NOW)
            self.go.clear()
            log = io.StringIO()
            with contextlib.redirect_stdout(log):
                pre = dash.AccountRead(self.NOW)
                print("the build logs while the read runs")    # the task log keeps it
                self.go.set()
                ahead = dash.account_now(self.D, self.NOW + 999, pre=pre)   # the read's own time
                self.assertIs(sys.stdout, log)                  # the stream is back
        self.assertEqual(ahead, alone)
        self.assertEqual(ahead["warn"], ["! perps balance read failed: HTTP 503"])
        self.assertEqual([c[1:] for c in self.calls], [("2026-10-30", False)] * 2)
        text = log.getvalue()
        self.assertIn("the build logs while the read runs", text)
        self.assertIn("account read ran beside the build", text)
        self.assertNotIn("unsettled events", text)               # the digest's lines stay out
        self.assertNotIn("perps balance", text)

    def test_a_failed_read_raises_where_the_page_takes_it(self):
        stack, ps = self._patches(self._build(fail=True))
        with stack:
            for pch in ps:
                stack.enter_context(pch)
            with contextlib.redirect_stdout(io.StringIO()) as log:
                pre = dash.AccountRead(self.NOW)
                self.go.set()
                with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
                    dash.account_now(self.D, self.NOW, pre=pre)
                self.assertIs(sys.stdout, log)

    def test_the_build_starts_it_only_when_the_account_is_due(self):
        path = dash._api_cache_path("account")
        stack, ps = self._patches(self._build())
        with stack:
            for pch in ps:
                stack.enter_context(pch)
            self.go.set()
            with open(path, "wb") as f:                      # read 1 minute ago: inside the TTL
                pickle.dump({"at": time.time() - 60, "val": {"value": 1.0}}, f)
            self.assertIsNone(dash.Builder(self.NOW, api=True, api_force=False)._start_account_read())
            self.assertIsNone(dash.Builder(self.NOW, api=False, api_force=True)._start_account_read())
            forced = dash.Builder(self.NOW, api=True, api_force=True)._start_account_read()
            self.assertIsInstance(forced, dash.AccountRead)
            forced.result()
            with open(path, "wb") as f:                      # past the TTL
                pickle.dump({"at": time.time() - dash.ACCOUNT_TTL_MIN * 60 - 1, "val": {}}, f)
            b = dash.Builder(self.NOW, api=True, api_force=False)
            pre = b._start_account_read()
            self.assertIsInstance(pre, dash.AccountRead)
            pre.result()
            with mock.patch.dict(os.environ, {"IMM_DASH_ACCOUNT_AHEAD": "0"}):
                self.assertIsNone(b._start_account_read())
        self.assertIs(sys.stdout, self.stdout0)

    def test_the_account_card_takes_the_read_and_a_failed_build_puts_the_stream_back(self):
        path = dash._api_cache_path("account")
        with open(path, "wb") as f:
            pickle.dump({"at": 0.0, "val": {"value": 1.0}}, f)
        stack, ps = self._patches(self._build())
        with stack:
            for pch in ps:
                stack.enter_context(pch)
            self.go.set()
            alone = dash.account_now(self.D, self.NOW)
            alone.pop("cash", None)
            with contextlib.redirect_stdout(io.StringIO()) as log:
                b = dash.Builder(self.NOW, api=True, api_force=False)
                b.acct_read = dash.AccountRead(self.NOW)
                a = b._account(self.D)
                self.assertIs(sys.stdout, log)
            self.assertEqual(a["live"], alone)
            self.assertIsNone(a["err"])
            self.assertEqual(len(self.calls), 2)
            # a build that fails puts the task log's stream back
            with open(path, "wb") as f:
                pickle.dump({"at": 0.0, "val": {}}, f)
            with contextlib.redirect_stdout(io.StringIO()) as log:
                b = dash.Builder(self.NOW, api=True, api_force=False)
                with mock.patch.object(b, "_build", side_effect=ValueError("boom")):
                    with self.assertRaises(ValueError):
                        b.build()
                self.assertIs(sys.stdout, log)
                b.acct_read.thread.join(10)
        self.assertIs(sys.stdout, self.stdout0)

class TestLineupReadsTheTaskState(unittest.TestCase):
    """Jack 2026-12-28: "Do all", to "remove the false alerts". Three jobs
    whose scheduled tasks are disabled read "did not send today" in red every
    day; a row now knows its task's state and a disabled one is not late."""

    CSV = ('"\\KL imm new-programs","N/A","Disabled"\r\n"\\KL imm toxic-halts","12/29/2026 7:15:00 AM","Ready"\r\n'
           '"\\Microsoft\\Windows\\Defrag\\ScheduledDefrag","N/A","Ready"\r\n"TaskName","Next Run Time","Status"\r\n\r\n')

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm_lineup_test_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(setattr, dash, "STATUS_DIR", dash.STATUS_DIR)
        dash.STATUS_DIR = self.dir
        self.now = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc).timestamp()      # 10:00 ET

    def touch(self, name, text=""):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as f:
            f.write(text)

    def rows(self, states):
        return {r["label"]: r for r in dash.lineup_rows(self.now, states)}

    def test_one_schtasks_call_gives_every_tasks_state(self):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(stdout=self.CSV)
        self.assertEqual(dash.task_states(run), {"KL imm new-programs": "Disabled", "KL imm toxic-halts": "Ready",
                                                "Microsoft\\Windows\\Defrag\\ScheduledDefrag": "Ready"})
        self.assertEqual(calls, [["schtasks", "/query", "/fo", "csv", "/nh"]])

    def test_a_read_that_fails_or_is_switched_off_gives_nothing(self):
        def boom(cmd, **kw):
            raise OSError("no schtasks")
        with mock.patch.object(dash, "log") as said:
            self.assertEqual(dash.task_states(boom), {})
        self.assertIn("task states not read (OSError)", said.call_args[0][0])
        with mock.patch.object(dash, "TASK_STATES_ON", False):
            self.assertEqual(dash.task_states(lambda *a, **k: self.fail("read while off")), {})

    def test_a_disabled_task_is_off_with_its_last_send_and_a_live_one_is_not(self):
        self.touch("imm_new_programs_sent_2026-11-20.marker")
        self.touch("imm_new_programs_sent_2026-11-27.marker")
        self.touch("new-programs-task.log", "Traceback (most recent call last):\nValueError: old trouble\n")
        self.touch("imm_quote_gaps_sent_2026-10-11.marker")
        self.touch("quote-gaps-task.log", "RuntimeError: still broken\n")
        self.touch("imm_toxic_halts_sent_2026-12-28.marker")
        rows = self.rows({"KL imm new-programs": "Disabled", "KL imm quote-gaps": "Ready", "KL imm toxic-halts": "Ready"})
        new = rows["New programs email"]
        self.assertEqual((new["ok"], new["ever"], new.get("off"), new.get("last"), new["note"]),
                         (False, True, True, "2026-11-27", ""))                # an old error of a stopped job is no news
        gaps = rows["Quotes & overrides"]                                         # its task is live: late is late
        self.assertEqual((gaps["ok"], gaps["ever"], gaps.get("off"), gaps["note"]),
                         (False, True, None, "RuntimeError: still broken"))
        tox = next(r for k, r in rows.items() if k.startswith("Toxic-halts run"))
        self.assertEqual((tox["ok"], tox.get("off")), (True, None))
        self.assertIsNone(rows["Portfolio + IMM digest"].get("off"))              # no task named: as before

    def test_an_unread_state_alerts_as_before(self):
        self.touch("imm_new_programs_sent_2026-11-27.marker")
        row = self.rows({})["New programs email"]
        self.assertEqual((row["ok"], row["ever"], row.get("off")), (False, True, None))

    def test_every_job_names_a_time_and_at_most_one_task(self):
        for label, marker, logname, at, task in dash.LINEUP:
            self.assertRegex(at, r"^\d\d:\d\d$", label)
            self.assertTrue(task is None or task.startswith("KL "), label)


class TestTheNewLineupRows(unittest.TestCase):
    """Jack 2026-12-28: "Build all", to "the 04:30 daily review and the 07:50
    rewards pull are not rows". The review's marker is a path of its own:
    daily_review/<the day reviewed>/sent.marker."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm_lineup2_test_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(setattr, dash, "STATUS_DIR", dash.STATUS_DIR)
        dash.STATUS_DIR = self.dir
        self.now = datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc).timestamp()      # 10:00 ET

    def touch(self, *parts, text=""):
        p = os.path.join(self.dir, *parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)

    def row(self, label, states=None):
        return next(r for r in dash.lineup_rows(self.now, states or {}) if r["label"] == label)

    def test_the_review_is_sent_when_yesterdays_folder_holds_its_marker(self):
        r = self.row("Daily review email")
        self.assertEqual((r["ok"], r["ever"], r["at"], r["log_mtime"]), (False, False, "06:45", None))
        self.touch("daily_review", "2026-12-26", "sent.marker")
        self.touch("daily_review", "2026-12-27", "run.log", text="Traceback (most recent call last):\nRuntimeError: Claude login\n")
        r = self.row("Daily review email")                          # sent before, not today: late, with its error
        self.assertEqual((r["ok"], r["ever"], r["note"]), (False, True, "RuntimeError: Claude login"))
        self.assertIsNotNone(r["log_mtime"])
        self.touch("daily_review", "2026-12-28", "sent.marker")     # today's folder is tomorrow's review
        self.assertFalse(self.row("Daily review email")["ok"])
        self.touch("daily_review", "2026-12-27", "sent.marker")
        r = self.row("Daily review email")
        self.assertEqual((r["ok"], r["note"]), (True, ""))
        off = self.row("Daily review email", {"KL imm daily-review": "Disabled"})
        self.assertEqual((off.get("off"), off.get("last")), (True, "2026-12-28"))

    def test_the_rewards_pull_is_a_row_by_its_log(self):
        r = self.row("Rewards pull from Kalshi")
        self.assertEqual((r["ok"], r["at"], r["log_mtime"]), (None, "07:50", None))
        self.touch("reward-recon-task.log", text="wrote reward_calibration.json\n")
        self.assertIsNotNone(self.row("Rewards pull from Kalshi")["log_mtime"])

    def test_the_older_rows_read_as_before(self):
        self.touch("imm_new_programs_sent_2026-12-28.marker")
        self.touch("imm_quote_gaps_sent_2026-10-11.marker")
        self.assertTrue(self.row("New programs email")["ok"])
        r = self.row("Quotes & overrides", {"KL imm quote-gaps": "Disabled"})
        self.assertEqual((r["ok"], r["off"], r["last"]), (False, True, "2026-10-11"))
        self.assertEqual([x[3] for x in dash.LINEUP], sorted(x[3] for x in dash.LINEUP))     # in the day's order


class TestTheFloorTheSameHourAndThe90DayBar(unittest.TestCase):
    """Jack 2026-12-28: "Build all"."""

    def test_the_floor_follows_the_bots_own_switch(self):
        import payout_floor as pf
        d = tempfile.mkdtemp(prefix="imm_floor_test_")
        self.addCleanup(shutil.rmtree, d, True)
        self.addCleanup(setattr, dash, "STATUS_DIR", dash.STATUS_DIR)
        keep = (pf._sw, pf._seen, pf.error)
        self.addCleanup(lambda: [setattr(pf, k, v) for k, v in zip(("_sw", "_seen", "error"), keep)])
        dash.STATUS_DIR = d
        now = datetime(2027, 1, 5, tzinfo=timezone.utc).timestamp()
        got = dash.payout_floor_now(now)
        self.assertEqual((got["usd"], got["from"]), (1.0, None))
        self.assertIn("$1.00", got["text"])
        with open(os.path.join(d, pf.FILE), "w", encoding="utf-8") as f:
            json.dump({"effective_at": "2027-01-02T05:00:00Z", "running_periods": True}, f)
        got = dash.payout_floor_now(now)
        self.assertEqual((got["usd"], got["from"]), (0.01, datetime(2027, 1, 2, 5, tzinfo=timezone.utc).timestamp()))
        before = dash.payout_floor_now(datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp())
        self.assertEqual((before["usd"], before["from"]), (1.0, got["from"]))       # a date set, not yet in force
        with mock.patch.object(pf, "load", side_effect=OSError("disk")), mock.patch.object(dash, "log") as said:
            self.assertEqual(dash.payout_floor_now(now), {"usd": 1.0, "from": None, "text": ""})
        self.assertIn("payout floor not read (OSError: disk)", said.call_args[0][0])

    def test_a_market_held_at_the_entry_bar_says_which_bar(self):
        # Jack 2027-01-01: "why payout floor still? I thought that ended"
        import payout_floor as pf
        d = tempfile.mkdtemp(prefix="imm_floor_test_")
        self.addCleanup(shutil.rmtree, d, True)
        self.addCleanup(setattr, dash, "STATUS_DIR", dash.STATUS_DIR)
        keep = (pf._sw, pf._seen, pf.error)
        self.addCleanup(lambda: [setattr(pf, k, v) for k, v in zip(("_sw", "_seen", "error"), keep)])
        dash.STATUS_DIR = d
        with open(os.path.join(d, pf.FILE), "w", encoding="utf-8") as f:
            json.dump({"effective_at": "2027-01-01T05:00:00Z", "new_bar_per_day": 0.1}, f)

        def row(t, half, bar, q, ts="2027-01-01T19:53:59+00:00", dec="payout_floor"):
            r = {"ticker": t, "series": "KXA", "decision": dec, "ts": ts, "floor_bar": bar, "qdays": q,
                 "est_dollars_per_day": 0.05}
            return dict(r, payout_bar_half=half) if half else r
        rows = [row("KXA-1", "new", 0.64, 6.38), row("KXA-2", "new", 0.64, 6.38), row("KXA-3", "new", 0.03, 0.15),
                row("KXA-4", "today", 1.1, 6.38), row("KXA-5", None, 1.1, 2.0),
                row("KXA-6", "new", 0.64, 6.38, dec="selected")]
        day, old = "below our $0.10 a day bar", "below our old $1.10 a period bar (test half, to Jan 15)"
        self.assertEqual(dash.entry_bar_labels(rows),
                         {"KXA-1": day, "KXA-2": day, "KXA-3": day, "KXA-4": old,
                          "KXA-5": "below Kalshi's $1 payout minimum"})
        # past the test both halves face the day bar
        self.assertEqual(dash.entry_bar_labels([row("KXA-4", "today", 0.64, 6.38, "2027-01-15T06:00:00+00:00")]),
                         {"KXA-4": day})

        class B:
            snapshot = rows
            fam = staticmethod(lambda s: ("Fam", "g"))
        self.assertEqual(dash.Builder._decision_mix(B()),
                         {"Fam": {day: [3, 0.15], old: [1, 0.05], "selected": [1, 0.05],
                                  "below Kalshi's $1 payout minimum": [1, 0.05]}})
        # ended early (Jack 2027-01-01: "set the test half to .1 too"): a row scored before it
        # still reads as the bar it faced, one scored after as the day bar
        with open(os.path.join(d, pf.FILE), "w", encoding="utf-8") as f:
            json.dump({"effective_at": "2027-01-01T05:00:00Z", "new_bar_per_day": 0.1, "split_days": 0}, f)
        self.assertEqual(dash.entry_bar_labels([row("KXA-4", "today", 1.1, 6.38), row("KXA-5", "today", 0.63, 6.34),
                                                row("KXA-6", "today", 0.01, 0.05), row("KXA-7", "new", 0.63, 6.34)]),
                         {"KXA-4": "below our old $1.10 a period bar", "KXA-5": day, "KXA-6": day, "KXA-7": day})

    def test_the_not_quoted_table_leaves_out_what_was_chosen_to_quote(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(dash.__file__)),
                               "imm_dashboard_template.html"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('if (d === "selected") { nSel += dm[f][d][0]; continue; }', src)
        self.assertIn(" others were chosen to quote", src)

    class Book:
        """What same_time reads of the builder: the clock, the snapshots' reach and the curve."""
        def __init__(self, now, first_snap, hole=None):
            self.now, self.first, self.hole, self.asked = now, first_snap, hole, []

        def total_u_at(self, t):
            if t < self.first:
                return (self.first, 0.0)                 # the nearest it has: far from t
            if self.hole and self.hole[0] <= t < self.hole[1]:
                return (self.hole[1], 0.0)               # the bot was down: the next snapshot is hours on
            return (t + 120.0, 0.0)

        def curve(self, w0, w1, step):
            self.asked.append((w0, w1, step))
            d = datetime.fromtimestamp(w0, dash.ET).day
            return [[round(w0), 0.0, 0.0], [round(w1), 10.0 * d, -1.0 * d]]

    def test_each_earlier_day_is_read_from_its_own_midnight_to_this_time_of_day(self):
        now = datetime(2026, 12, 28, 15, 30, tzinfo=timezone.utc).timestamp()       # 10:30 ET
        mid = lambda day: dash.et_midnight(datetime(2026, 12, day).date())
        b = self.Book(now, first_snap=mid(24) - 600, hole=(mid(26) + 10 * 3600, mid(26) + 14 * 3600))
        got = dash.Builder.same_time(b)
        self.assertEqual(got, [{"d": "2026-12-27", "rew": 270.0, "pnl": -27.0},      # newest first
                               {"d": "2026-12-25", "rew": 250.0, "pnl": -25.0},
                               {"d": "2026-12-24", "rew": 240.0, "pnl": -24.0}])     # 12/26: down at 10:30; 12/23-: no log
        self.assertEqual(b.asked[0], (mid(27), mid(27) + 10.5 * 3600, 10.5 * 3600))
        self.assertEqual(len(dash.Builder.same_time(self.Book(now, first_snap=0.0), days=3)), 3)
        self.assertEqual(dash.Builder.same_time(self.Book(mid(28), first_snap=0.0)), [])        # at midnight: nothing yet

    def test_the_promising_series_are_priced_over_90_days_for_the_alerts_bar(self):
        import imm_unquoted as iu
        rows = [{"series": "KXGOOD", "x1": 9.0, "x3": 20.0, "call": "ADD"}, {"series": "KXDULL", "x1": 0.1, "x3": 0.2, "call": "PASS"}]
        res = {"rows": [dict(r) for r in rows], "blocked": [{"series": "KXSTOP", "x1": 50.0, "x3": 90.0, "call": "DON'T QUOTE"}]}

        def price(rs, status_dir, now_ts):
            for r in rs:
                r["x1_90d"] = 6.5
        with mock.patch.object(iu, "score_all", return_value=res), mock.patch.object(iu, "price_90d", side_effect=price) as p90, \
                mock.patch.object(iu, "promising", side_effect=lambda r: r["call"] == "ADD"), mock.patch.object(dash, "log"):
            out = dash.fetch_unquoted(None, None, datetime(2026, 12, 28, tzinfo=timezone.utc), [{"series": "KXGOOD"}])
            self.assertEqual([r["series"] for r in p90.call_args[0][0]], ["KXGOOD"])            # only what the alert could name
            self.assertEqual(p90.call_args[0][1], dash.STATUS_DIR)
            self.assertEqual([r.get("x1_90d") for r in out["rows"]], [6.5, None])
            self.assertNotIn("x1_90d", out["blocked"][0])
            with mock.patch.object(dash, "UNQUOTED_90D", False):
                dash.fetch_unquoted(None, None, datetime(2026, 12, 28, tzinfo=timezone.utc), [{"series": "KXGOOD"}])
            self.assertEqual(p90.call_count, 1)
        self.assertEqual(dash.UNQUOTED_ALERT_90D, 5.0)             # the review's bar for an enrolment


class TestNewLaunchesArePricedOver90Days(unittest.TestCase):
    """Jack 2026-12-28: "1-5", to "the new-launches alert still fires on
    today's $/day, the flaw just fixed in the worth-adding alert"."""

    def groups(self):
        g = lambda ser, flag, est, pool, end: {"ser": ser, "flag": flag, "g_est": est, "pool": pool, "end": end}
        return {"24": [g("KXNEW", "promising", 12.0, 200.0, 1000.0)],
                "72": [g("KXNEW", "promising", 14.0, 300.0, 2000.0), g("KXBOOST", "promising", 9.0, 90.0, 500.0),
                       g("KXPOOL", "unestimated pool", None, 50.0, 500.0), g("KXQUIET", "", 3.0, 10.0, 500.0)],
                "168": []}

    def test_each_promising_launch_carries_its_90_day_figure(self):
        import imm_unquoted as iu
        seen = []

        def price(rows, status_dir, now):
            seen.append(([dict(r) for r in rows], status_dir, now))
            for r in rows:
                r["x1_90d"] = {"KXNEW": 6.5, "KXBOOST": None}[r["series"]]     # the second: its read failed
        gs = self.groups()
        with mock.patch.object(iu, "price_90d", side_effect=price), mock.patch.object(dash, "log") as said:
            self.assertEqual(dash.price_launches_90d(gs, 777.0), 1)
        rows, where, now = seen[0]
        self.assertEqual((where, now), (dash.STATUS_DIR, 777.0))
        self.assertEqual(sorted((r["series"], r["x1"], r["pool"], r["end"]) for r in rows),
                         [("KXBOOST", 9.0, 90.0, 500.0), ("KXNEW", 14.0, 300.0, 2000.0)])     # one read a series: its widest window
        self.assertEqual([g["g_est_90d"] for g in gs["24"] + gs["72"][:2]], [6.5, 6.5, None])
        self.assertTrue(all("g_est_90d" not in g for g in gs["72"][2:]))        # not in the alert: not priced
        said.assert_not_called()

    def test_nothing_to_price_the_switch_and_a_failed_read(self):
        import imm_unquoted as iu
        with mock.patch.object(iu, "price_90d") as p90, mock.patch.object(dash, "log") as said:
            self.assertEqual(dash.price_launches_90d({"72": [{"ser": "KXQUIET", "flag": ""}]}, 1.0), 0)
            self.assertEqual(dash.price_launches_90d({}, 1.0), 0)
            self.assertEqual(dash.price_launches_90d(None, 1.0), 0)
            with mock.patch.object(dash, "UNQUOTED_90D", False):
                gs = self.groups()
                self.assertEqual(dash.price_launches_90d(gs, 1.0), 0)
                self.assertNotIn("g_est_90d", gs["72"][0])                      # the alert then names it at today's figure
            p90.assert_not_called()
            p90.side_effect = OSError("program list locked")
            gs = self.groups()
            self.assertEqual(dash.price_launches_90d(gs, 1.0), 0)
            self.assertNotIn("g_est_90d", gs["72"][0])
        self.assertIn("new launches not priced over 90 days (OSError: program list locked)", said.call_args[0][0])



if __name__ == "__main__":
    unittest.main()
