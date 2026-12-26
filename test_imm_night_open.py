#!/usr/bin/env python3
"""Tests for NIGHT FAMILY OPEN (Jack 2026-12-06: "evaluate markets only based
on their night time behaviors, be open to all markets even if they're normally
blocked given nighttime is different"): a live member of the night family
(astest_family == "MLB") stands outside every block a series carries for how
it trades by day -- the blocklist cuts, the series / event patterns, the
company-KPI and Carbon Arc family blocks, the ended YouTube pilots,
FREEZE_SERIES -- and answers only to another bot's book, a strike leg that
pays nothing and an election night session's skips. The stop file, the
pilot's end, a non-member or IMM_NIGHT_OPEN=0 put every block back.

Run: python -m unittest test_imm_night_open
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()
import incentive_mm as imm  # noqa: E402
imm_test_sandbox.install(imm)
import test_incentive_mm as tim                                     # noqa: E402
from test_incentive_mm import FakeClient, _clean_persist             # noqa: E402

IMM = imm.IncentiveMarketMaker


def setUpModule():
    tim.setUpModule()


def tearDownModule():
    tim.tearDownModule()


MEMBER = "KXNIGHTTEST"                 # a night member carrying every day block
OTHER = "KXDAYTEST"                    # the same blocks, not a member
T = f"{MEMBER}-68DEC07-T5"
T_OTHER = f"{OTHER}-68DEC07-T5"


class NightOpenBase(unittest.TestCase):
    def setUp(self):
        stop = os.path.join(imm.STATUS_DIR, imm.ASTEST_MLB_STOP_FILE)
        if os.path.exists(stop):
            os.remove(stop)
        self.addCleanup(lambda s=stop: os.path.exists(s) and os.remove(s))
        for p in (mock.patch.dict(imm._astest_family_stop["MLB"],
                                  {"checked": 0.0, "stopped": False}),
                  mock.patch.object(imm, "ASTEST_ENABLE", True),
                  mock.patch.object(imm, "ASTEST_MLB_ENABLE", True),
                  mock.patch.object(imm, "ASTEST_MLB_UNTIL_TS", float("inf")),
                  mock.patch.object(imm, "ASTEST_MLB_SERIES",
                                    {"KXMLBNEXTTEAM", MEMBER, "KXBTCMAXMON", "KXMLBMENTION",
                                     "KXB200WS", "KXHIGHNY", "KXETHY"}),
                  mock.patch.object(imm, "NIGHT_OPEN", True)):
            p.start()
            self.addCleanup(p.stop)

    def _stop(self):
        with open(os.path.join(imm.STATUS_DIR, imm.ASTEST_MLB_STOP_FILE), "w") as fh:
            fh.write("stop")
        imm._astest_family_stop["MLB"]["checked"] = 0.0

    def day_blocks(self, kinds):
        """Patch the named day blocks on for MEMBER and OTHER."""
        both = {MEMBER, OTHER}
        patches = {
            "prefix": mock.patch.object(imm, "SERIES_BLOCKLIST_PREFIXES",
                                        imm.SERIES_BLOCKLIST_PREFIXES
                                        + (f"{MEMBER}-", f"{OTHER}-")),
            "series_pattern": mock.patch.object(imm, "series_pattern_blocked",
                                                lambda s: s in both),
            "event_pattern": mock.patch.object(imm, "event_pattern_blocked",
                                               lambda t: imm.series_of(t) in both),
            "company_kpi": mock.patch.object(imm, "company_kpi_series", lambda s: s in both),
            "ca_family": mock.patch.object(imm, "ca_family_blocked", lambda s: s in both),
            "freeze": mock.patch.object(imm, "FREEZE_SERIES", frozenset(both)),
            "yt2": mock.patch.multiple(imm, YT2_ENDED=True, yt2_series=lambda s: s in both),
        }
        for k in kinds:
            p = patches[k]
            p.start()
            self.addCleanup(p.stop)


class DayBlocksStandAside(NightOpenBase):
    KINDS = ("prefix", "series_pattern", "event_pattern", "company_kpi",
             "ca_family", "freeze", "yt2")

    def test_each_day_block_alone_stands_aside_for_a_member_only(self):
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                self.doCleanups()
                self.setUp()
                self.day_blocks([kind])
                self.assertTrue(imm.night_open_series(MEMBER))
                self.assertFalse(IMM._blocked(T), kind)
                self.assertFalse(IMM._blocked(f"{MEMBER}-X"), kind)      # the family probe
                self.assertTrue(IMM._allowed(T), kind)
                self.assertFalse(imm.night_open_series(OTHER))
                self.assertTrue(IMM._blocked(T_OTHER), kind)
                self.assertFalse(IMM._allowed(T_OTHER), kind)

    def test_every_day_block_at_once(self):
        self.day_blocks(self.KINDS)
        self.assertFalse(IMM._blocked(T))
        self.assertTrue(IMM._allowed(T))
        self.assertTrue(IMM._blocked(T_OTHER))

    def test_the_stop_file_the_end_and_the_switch_put_every_block_back(self):
        self.day_blocks(self.KINDS)
        self.assertFalse(IMM._blocked(T))
        # the family's stop file
        self._stop()
        self.assertFalse(imm.night_open_series(MEMBER))
        self.assertTrue(IMM._blocked(T))
        os.remove(os.path.join(imm.STATUS_DIR, imm.ASTEST_MLB_STOP_FILE))
        imm._astest_family_stop["MLB"]["checked"] = 0.0
        self.assertFalse(IMM._blocked(T))
        # the pilot's end
        with mock.patch.object(imm, "ASTEST_MLB_UNTIL_TS", 0.0):
            self.assertFalse(imm.night_open_series(MEMBER))
            self.assertTrue(IMM._blocked(T))
        # the family or every AS family off
        with mock.patch.object(imm, "ASTEST_MLB_ENABLE", False):
            self.assertTrue(IMM._blocked(T))
        with mock.patch.object(imm, "ASTEST_ENABLE", False):
            self.assertTrue(IMM._blocked(T))
        # IMM_NIGHT_OPEN=0
        with mock.patch.object(imm, "NIGHT_OPEN", False):
            self.assertFalse(imm.night_open_series(MEMBER))
            self.assertTrue(IMM._blocked(T))
        self.assertFalse(IMM._blocked(T))

    def test_a_member_with_no_day_block_is_unchanged(self):
        self.assertFalse(IMM._blocked(T))
        self.assertFalse(IMM._blocked("KXMLBNEXTTEAM-68GSPRINGER4-TOR"))


class EarningsDatesNeverQuote(NightOpenBase):
    """Jack 2026-12-26 on KXMETAEARN, a nights member: "don't quote this shape
    again" -- the week a company reports, or the day it files."""
    # the 40 of the 18,356 series in Kalshi's 12/26 catalog
    TICKERS = ("AMZN", "APLD", "ASTS", "BE", "COIN", "CRWV", "IONQ", "META", "MSFT", "OKLO",
               "ORCL", "PANW", "PLTR", "RDDT", "RGTI", "RIOT", "RKLB", "SMCI", "TSLA")
    DATES = tuple(f"KX{t}{x}" for t in TICKERS for x in ("EARN", "10QK")) + (
        "KXSPCXEARN", "KXNVDA10Q", "KXNVDADELAY")
    # names near it that are other shapes
    OTHERS = ("KXMICHELINEARN", "KXMETAEPS", "KXMETAREV", "KXBRKBEPS", "KXNVDADCREV", "KXADBEREV",
              "KXAVGOEPS", "KXEARNINGSMENTIONMETA", "KXMENTIONEARNNKE", "KXAHEG", "KXAHEMOM",
              "KXBTC10K", MEMBER)

    def test_a_night_member_of_the_shape_is_blocked_with_the_window_open(self):
        self.assertEqual(len(self.DATES), 41)
        with mock.patch.object(imm, "ASTEST_MLB_SERIES", set(self.DATES) | {MEMBER}):
            for s in self.DATES:
                with self.subTest(s=s):
                    t = f"{s}-Q42068-29JAN69"
                    self.assertTrue(imm.night_open_series(s))        # a live member...
                    self.assertTrue(IMM._blocked(t))                 # ...and still never quoted
                    self.assertTrue(IMM._blocked(f"{s}-X"))
                    self.assertFalse(IMM._allowed(t))
            self.assertFalse(IMM._blocked(T))                        # another member is

    def test_the_hand_list_a_named_event_and_a_wave_do_not_admit_it(self):
        t = "KXMETAEARN-Q42068-29JAN69"
        with mock.patch.object(imm, "ALLOW_SERIES", set(imm.ALLOW_SERIES) | {"KXMETAEARN"}), \
                mock.patch.object(imm, "named_event_of", lambda x: "KXMETAEARN-Q42068"), \
                mock.patch.object(imm, "pvd_entry", lambda *a, **k: {"wave": "w"}):
            self.assertTrue(IMM._blocked(t))
            self.assertFalse(IMM._allowed(t))

    def test_what_a_company_reports_is_another_shape(self):
        for s in self.OTHERS:
            with self.subTest(s=s):
                self.assertFalse(imm.earnings_date_series(s))

    def test_the_enrollers_see_it_and_the_switch_lifts_it(self):
        for s in self.DATES:
            self.assertTrue(imm.series_pattern_blocked(s), s)
        with mock.patch.object(imm, "ASTEST_MLB_SERIES", {"KXMETAEARN"}), \
                mock.patch.object(imm, "EARNINGS_DATE_BLOCK", False):
            self.assertFalse(IMM._blocked("KXMETAEARN-Q42068-29JAN69"))

    def test_a_future_one_under_another_name_is_caught_by_its_verdict(self):
        s = "KXWHENNKEREPORTS"
        held = {s: {"verdict": "hold", "kind": imm.EARNINGS_DATE_KIND},
                MEMBER: {"verdict": "hold", "kind": "a pick"}}
        with mock.patch.object(imm, "ASTEST_MLB_SERIES", {s, MEMBER}), \
                mock.patch.dict(imm.INFO_RISK_HELD, held, clear=True), \
                mock.patch.object(imm, "INFO_RISK_GATE", True):
            self.assertTrue(IMM._blocked(f"{s}-68DEC07"))
            # another held class keeps its nights (Jack 2026-12-10)
            self.assertFalse(IMM._blocked(T))
        self.assertFalse(imm.earnings_date_series(s))

    def test_the_launcher_names_none_and_the_labels_agree(self):
        import re
        import imm_info_risk as ir
        self.assertEqual(ir.EARNINGS_DATE_KIND, imm.EARNINGS_DATE_KIND)
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "run_incentive_mm.ps1"), encoding="utf-8-sig") as fh:
            lists = re.findall(r"set IMM_ASTEST_MLB_SERIES=([A-Z0-9,]+)", fh.read())
        self.assertEqual(len(lists), 1)
        members = lists[0].split(",")
        self.assertIn("KXDOJEPSTEINLIST", members)
        self.assertEqual([s for s in members if imm.earnings_date_series(s)], [])


class OtherBotsBooksStayBlocked(NightOpenBase):
    def test_another_bots_book_stays_blocked_for_a_member(self):
        for t in ("KXBTCMAXMON-BTC-68DEC31-12000000", "KXETHY-68DEC31-B5000",
                  "KXMLBMENTION-68APR01NYYBOS-HR", "KXB200WS-68DEC11-T2.5",
                  "KXHIGHNY-68DEC07-B45.5"):
            with self.subTest(t=t):
                self.assertTrue(imm.night_open_series(imm.series_of(t)), t)
                self.assertTrue(imm.night_open_blocked(t), t)
                self.assertTrue(IMM._blocked(t), t)
                self.assertFalse(IMM._allowed(t), t)

    def test_the_imms_own_high_family_is_not_another_bots(self):
        with mock.patch.dict(imm._hight_state, {"series": {"KXHIGHNY": {}}}), \
                mock.patch.object(imm, "HIGHT_ENABLE", True):
            self.assertTrue(imm.hight_series("KXHIGHNY"))
            self.assertFalse(imm.night_open_blocked("KXHIGHNY-68DEC07-B45.5"))
            self.assertFalse(IMM._blocked("KXHIGHNY-68DEC07-B45.5"))

    def test_a_leg_that_pays_nothing_and_an_ens_skip_stay_blocked(self):
        self.day_blocks(("prefix",))
        nqe = f"{MEMBER}-68DEC07-NQE"
        self.assertIn("NQE", imm.MARKET_BLOCK_SUFFIXES)
        self.assertTrue(IMM._blocked(nqe))
        self.assertFalse(IMM._blocked(f"{MEMBER}-68DEC07"))         # the event: one dash
        with mock.patch.object(imm, "ENS_SKIP_MARKETS", frozenset({T})):
            self.assertTrue(IMM._blocked(T))

    def test_every_owned_prefix_is_on_the_code_blocklist(self):
        """The kept list mirrors ownership entries of SERIES_BLOCKLIST_PREFIXES:
        a member never reaches past a block another bot's book relies on."""
        for p in imm.OWNED_ELSEWHERE_PREFIXES:
            self.assertTrue(any(p.startswith(q) for q in imm.SERIES_BLOCKLIST_PREFIXES), p)


class CaFamilyUnwindSkipsAMember(NightOpenBase):
    """A held market of a Carbon Arc family turned off unwinds at breakeven by
    day -- not a night member's: the member is not off."""

    def _want(self):
        _clean_persist()
        c = FakeClient()
        close = c.markets["KXGOOD-99DEC31-A"]["close_time"]
        for t in (T, T_OTHER):
            c.markets[t] = {"ticker": t, "event_ticker": t.rsplit("-", 1)[0],
                            "status": "active", "close_time": close,
                            "yes_bid_dollars": "0.4000", "yes_ask_dollars": "0.5000",
                            "volume_fp": "500.00"}
            c.positions[t] = 120.0
        bot = IMM(client=c, live=False)
        for t in (T, T_OTHER):
            bot.pnl.pos[t], bot.pnl.avg[t] = 120.0, 45.0
        with mock.patch.object(imm, "log", lambda *_a, **_k: None):
            bot._ca_family_unwind_manage({}, dict(c.positions))
        return set(bot._ca_family_unwind)

    def test_a_member_rides_a_non_member_unwinds(self):
        self.day_blocks(("ca_family",))
        self.assertEqual(self._want(), {T_OTHER})
        with mock.patch.object(imm, "NIGHT_OPEN", False):
            self.assertEqual(self._want(), {T, T_OTHER})


class AMemberKeepsItsOwnBlackout(unittest.TestCase):
    """The night family's override replaces a series' own; a member's own dark
    window inside 00:00-07:00 ET (the gas monthly's AAA print, 03:05-04:00 ET)
    is kept beside it (NIGHT_INNER_BLACKOUT)."""

    @staticmethod
    def et(h, mi=30, d=7):                                   # Mon 2026-12-07 ET
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo
        return datetime(2026, 12, d, h, mi, tzinfo=ZoneInfo("America/New_York")
                        ).astimezone(timezone.utc)

    def dark(self, series, d=7):
        return "".join("D" if imm.series_in_blackout(series, self.et(h, d=d)) else "q"
                       for h in range(24))

    def test_the_kept_window_and_the_familys_both_hold(self):
        ov = imm.SeriesOverride(blackout_et=("07:00", "00:00"))
        with mock.patch.dict(imm.SERIES_OVERRIDES, {MEMBER: ov}),                 mock.patch.dict(imm.NIGHT_INNER_BLACKOUT, {MEMBER: (("03:05", "04:00"), False)}):
            self.assertEqual(self.dark(MEMBER), "qqqDqqq" + "D" * 17)
            self.assertFalse(imm.series_in_blackout(MEMBER, self.et(3, 4)))
            self.assertTrue(imm.series_in_blackout(MEMBER, self.et(3, 5)))
            self.assertFalse(imm.series_in_blackout(MEMBER, self.et(4, 0)))
        with mock.patch.dict(imm.SERIES_OVERRIDES, {MEMBER: ov}),                 mock.patch.dict(imm.NIGHT_INNER_BLACKOUT, {MEMBER: (("03:05", "04:00"), True)}):
            self.assertEqual(self.dark(MEMBER, d=12), "q" * 7 + "D" * 17)   # a Saturday
        with mock.patch.dict(imm.SERIES_OVERRIDES, {MEMBER: ov}):
            self.assertEqual(self.dark(MEMBER), "q" * 7 + "D" * 17)

    def test_a_malformed_window_is_never_inside(self):
        with mock.patch.dict(imm.NIGHT_INNER_BLACKOUT, {MEMBER: (("3am", "4am"), False)}):
            self.assertFalse(imm.series_in_blackout(MEMBER, self.et(3)))
        with mock.patch.dict(imm.NIGHT_INNER_BLACKOUT, {MEMBER: (None, False)}):
            self.assertFalse(imm.series_in_blackout(MEMBER, self.et(3)))

    def test_the_gas_monthly_joining_keeps_the_aaa_print_blackout(self):
        """A fresh import with KXAAAGASMAXM on the family: the AAA print
        blackout is captured as the family's override replaces it."""
        import subprocess
        import json as _json
        code = ("import json, sys; sys.path.insert(0, '.'); import imm_test_sandbox; "
                "imm_test_sandbox.install(); import incentive_mm as imm; "
                "imm_test_sandbox.install(imm); "
                "print('RESULT ' + json.dumps({'inner': {s: list(w) for s, (w, _wd) in "
                "imm.NIGHT_INNER_BLACKOUT.items()}, 'ov': list(imm.SERIES_OVERRIDES"
                "['KXAAAGASMAXM'].blackout_et)}))")
        env = dict(os.environ, IMM_ASTEST_MLB_SERIES="KXMLBNEXTTEAM,KXAAAGASMAXM")
        env.pop("IMM_AAA_PRINT_SERIES", None)
        env.pop("IMM_AAA_BLACKOUT_ET", None)
        out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                             text=True, timeout=300,
                             cwd=os.path.dirname(os.path.abspath(__file__)))
        line = [x for x in out.stdout.splitlines() if x.startswith("RESULT ")]
        self.assertTrue(line, out.stderr[-2000:])
        got = _json.loads(line[-1][len("RESULT "):])
        self.assertEqual(got["ov"], ["07:00", "00:00"])
        self.assertEqual(got["inner"], {"KXAAAGASMAXM": ["03:05", "04:00"]})


EPS = "KXZZZZEPS"                      # a company results series (KX<ticker>EPS), a member
EV_EPS = f"{EPS}-26Q4"
EPS_OUT = "KXYYYYEPS"                  # the same class, not a member


def _utc(s):
    return imm.parse_iso_utc(s)


class NightReleaseCutoff(NightOpenBase):
    """NIGHT COMPANY RELEASE CUTOFF (Jack 2026-12-09: "Yes, build it", after
    "why am i quoting broadcom eps"): a live night member of the company class
    is out at the earlier of its release on file and Kalshi's expected
    expiration, less OVERRIDE_BUFFER_MIN; a release before the open takes the
    whole night; no date -> stood down. KXAVGOEPS-26Q4 read cutoff None with
    the results due 12/09 21:15Z and its program paying to 12/11 05:00Z."""

    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(imm, "ASTEST_MLB_SERIES", imm.ASTEST_MLB_SERIES | {EPS}),
                  mock.patch.object(imm, "NIGHT_RELEASE_CUTOFF", True),
                  mock.patch.dict(imm.EVENT_START_OVERRIDES),
                  mock.patch.dict(imm._config_gaps, clear=True),
                  mock.patch.object(imm, "_write_config_gaps", lambda: None),
                  mock.patch.object(imm, "company_kpi_tagged", lambda: frozenset())):
            p.start()
            self.addCleanup(p.stop)
        imm.EVENT_START_OVERRIDES.pop(EV_EPS, None)
        imm._release_guard_warned.discard(EV_EPS)
        self.addCleanup(imm._release_guard_warned.discard, EV_EPS)

    def adj(self, market, series=EPS, ev=EV_EPS, cutoff=None):
        why = []
        c = imm.apply_series_cutoff_adjustments(series, ev, cutoff, market=market,
                                                moved_by=why)
        return c, imm.cutoff_source_after(imm.CUTOFF_SRC_NONE, why, c)

    SRC = "stop:its company release (night family)"

    def test_broadcoms_shape_is_out_before_kalshis_expected_release(self):
        c, src = self.adj({"expected_expiration_time": "2026-12-09T21:15:00Z"})
        self.assertEqual(c, _utc("2026-12-09T21:05:00Z"))        # 16:15 ET less 10 min
        self.assertEqual(src, self.SRC)
        self.assertEqual(imm.cutoff_src_kind(src), "stop")

    def test_the_earlier_of_the_release_on_file_and_kalshis_wins(self):
        mkt = {"expected_expiration_time": "2026-12-09T21:15:00Z"}
        imm.EVENT_START_OVERRIDES[EV_EPS] = _utc("2026-12-09T21:00:00Z")   # Nasdaq 4pm
        self.assertEqual(self.adj(mkt)[0], _utc("2026-12-09T20:50:00Z"))
        imm.EVENT_START_OVERRIDES[EV_EPS] = _utc("2026-12-09T22:00:00Z")   # later on file
        self.assertEqual(self.adj(mkt)[0], _utc("2026-12-09T21:05:00Z"))
        self.assertEqual(self.adj({})[0], _utc("2026-12-09T21:50:00Z"))    # the file alone

    def test_a_release_before_the_open_takes_its_whole_night(self):
        # Nasdaq's "before open" anchor (7am ET) and an 08:30 ET expectation:
        # out at 00:00 ET that day, not 06:50 / 08:20 inside the window
        for exp in ("2026-12-10T12:00:00Z", "2026-12-10T13:30:00Z", "2026-12-10T11:00:00Z"):
            self.assertEqual(self.adj({"expected_expiration_time": exp})[0],
                             _utc("2026-12-10T05:00:00Z"), exp)
        # 09:30 ET on is after the open: release less the buffer
        self.assertEqual(self.adj({"expected_expiration_time": "2026-12-10T14:30:00Z"})[0],
                         _utc("2026-12-10T14:20:00Z"))
        # a summer day: 00:00 EDT is 04:00Z
        self.assertEqual(self.adj({"expected_expiration_time": "2027-07-20T11:00:00Z"})[0],
                         _utc("2027-07-20T04:00:00Z"))

    def test_no_date_stands_it_down(self):
        for mkt in ({}, {"expected_expiration_time": ""}, None,
                    {"expected_expiration_time": "2026-12-31T23:59:00Z"}):  # the placeholder
            imm._release_guard_warned.discard(EV_EPS)
            c, src = self.adj(mkt)
            self.assertEqual(c, imm.RELEASE_GUARD_UNKNOWN, mkt)
            self.assertEqual(src, "unknown:no release date on file or from Kalshi")
        self.assertIn("fail closed", imm._config_gaps[EV_EPS]["msg"])

    def test_an_earlier_cutoff_stays(self):
        early = _utc("2026-12-08T05:00:00Z")
        c, src = self.adj({"expected_expiration_time": "2026-12-09T21:15:00Z"}, cutoff=early)
        self.assertEqual((c, src), (early, imm.CUTOFF_SRC_NONE))

    def test_only_a_live_company_member(self):
        mkt = {"expected_expiration_time": "2026-12-09T21:15:00Z"}
        self.assertIsNone(self.adj(mkt, series=EPS_OUT, ev=f"{EPS_OUT}-26Q4")[0])  # not a member
        self.assertIsNone(self.adj(mkt, series=MEMBER, ev=f"{MEMBER}-68DEC07")[0])  # not company
        with mock.patch.object(imm, "NIGHT_RELEASE_CUTOFF", False):
            self.assertIsNone(self.adj(mkt)[0])
        with mock.patch.object(imm, "NIGHT_OPEN", False):
            self.assertIsNone(self.adj(mkt)[0])
        self._stop()
        self.assertIsNone(self.adj(mkt)[0])

    def test_the_company_class(self):
        for s in ("KXAVGOEPS", "KXADBEEPS", "KXORCLREV", "KXDKS"):    # name / snapshot
            self.assertTrue(imm.company_release_class(s), s)
        for s in ("KXGPT", "KXMLBNEXTTEAM", "KXBASEDAPPREV", "KXNVDACHARGE", "KXAVGOEPSX"):
            self.assertFalse(imm.company_release_class(s), s)
        with mock.patch.object(imm, "company_kpi_tagged", lambda: frozenset({"KXNEWKPI"})):
            self.assertTrue(imm.company_release_class("KXNEWKPI"))           # Kalshi's tag
        with mock.patch.object(imm, "COMPANY_KPI_BLOCK", False):
            self.assertFalse(imm.company_kpi_series("KXDKS"))
            self.assertTrue(imm.company_release_class("KXDKS"))              # block off: still the class

    def test_a_config_knob_on_by_default(self):
        self.assertIn("NIGHT_RELEASE_CUTOFF", imm._CONFIG_CODE_KNOBS)
        with open(imm.__file__, encoding="utf-8") as fh:
            line = [ln for ln in fh if ln.startswith("NIGHT_RELEASE_CUTOFF = ")][0]
        self.assertIn('"IMM_NIGHT_RELEASE_CUTOFF", "1"', line)


class NightReleaseCutoffRefresh(unittest.TestCase):
    """The rule through the universe refresh: the fixture market as a night
    company member, dated by Kalshi's expected expiration alone."""

    T = "KXGOOD-99DEC31-A"
    EV = "KXGOOD-99DEC31"

    def setUp(self):
        _clean_persist()
        stop = os.path.join(imm.STATUS_DIR, imm.ASTEST_MLB_STOP_FILE)
        if os.path.exists(stop):
            os.remove(stop)
        for p in (mock.patch.dict(imm._astest_family_stop["MLB"],
                                  {"checked": 0.0, "stopped": False}),
                  mock.patch.object(imm, "ASTEST_ENABLE", True),
                  mock.patch.object(imm, "ASTEST_MLB_ENABLE", True),
                  mock.patch.object(imm, "ASTEST_MLB_UNTIL_TS", float("inf")),
                  mock.patch.object(imm, "ASTEST_MLB_SERIES", {"KXGOOD"}),
                  mock.patch.object(imm, "NIGHT_OPEN", True),
                  mock.patch.object(imm, "NIGHT_RELEASE_CUTOFF", True),
                  mock.patch.object(imm, "company_release_class", lambda s: s == "KXGOOD"),
                  mock.patch.dict(imm._config_gaps, clear=True),
                  mock.patch.object(imm, "_write_config_gaps", lambda: None)):
            p.start()
            self.addCleanup(p.stop)
        imm._release_guard_warned.discard(self.EV)
        self.addCleanup(imm._release_guard_warned.discard, self.EV)
        self.client = FakeClient()
        self.rows = []

    def _snap(self, exp):
        self.client.markets[self.T]["expected_expiration_time"] = exp
        bot = IMM(client=self.client, live=False)
        bot._sink = lambda name, rec: self.rows.append((name, dict(rec)))
        bot.state.universe_at = 0
        bot._selection_snap_at = 0
        bot.run_cycle()
        snap = {r["ticker"]: r for n, r in self.rows if n == "selection_snapshot"}
        return bot, snap[self.T]

    def test_selected_to_its_release(self):
        # an afternoon release a month out (after 09:30 ET whatever the DST)
        day = (imm.datetime.now(imm.timezone.utc) + imm.timedelta(days=30)).date()
        exp = imm.ET.localize(imm.datetime(day.year, day.month, day.day, 16, 15))
        bot, row = self._snap(exp.astimezone(imm.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.assertIn(self.T, bot.state.selected)
        want = exp.astimezone(imm.timezone.utc) - imm.timedelta(minutes=imm.OVERRIDE_BUFFER_MIN)
        self.assertEqual(bot.state.selected[self.T].cutoff, want)
        self.assertEqual(row["cutoff_src"], "stop:its company release (night family)")

    def test_past_its_release_it_is_out(self):
        past = (imm.datetime.now(imm.timezone.utc) - imm.timedelta(hours=8))
        bot, row = self._snap(past.strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.assertNotIn(self.T, bot.state.selected)
        self.assertEqual(row["decision"], "cutoff")


class TheSwitch(unittest.TestCase):
    def test_on_by_default(self):
        if "IMM_NIGHT_OPEN" not in os.environ:
            self.assertTrue(imm.NIGHT_OPEN)


if __name__ == "__main__":
    unittest.main()
