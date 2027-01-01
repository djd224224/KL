"""Open scan off, its earners graduated, three losing classes cut (Jack
2026-10-03: "yes do 1 - 4 but also keep Jobs (+$16), travel (+$10) and
energy (+$5) and any other markets that are near-breakeven")."""
import dataclasses
import unittest
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-11-29)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import incentive_mm as imm
imm_test_sandbox.install(imm)

M = imm.IncentiveMarketMaker


def setUpModule():
    # The base-size split test runs on the wall clock from 2026-10-26 00:00
    # ET; its "test" half would read x1.5 in the size assertions here.
    # Pinned stopped (cached far ahead, so the stop file is never re-read).
    p = mock.patch.dict(imm._size_test_stop, {"checked": float("inf"), "stopped": True})
    p.start()
    unittest.addModuleCleanup(p.stop)


class ScanGraduateTests(unittest.TestCase):

    def test_graduates_are_allowed_and_not_blocked(self):
        # the 83 of 10/03, and KXSOFTWAREUNEMP (Jack 2026-10-25: "Enroll this too"),
        # less KXEIACRUDEW, taken out of the list (2d23c19, Jack 2026-11-19: "dont
        # quote, realtime pickoff risk?")
        self.assertEqual(len(imm.SCAN_GRADUATE_SERIES), 83)
        self.assertNotIn("KXEIACRUDEW", imm.SCAN_GRADUATE_SERIES)
        # ...less Netflix TV, cut BY NAME on 2026-11-01 (Jack: "Just the clear
        # two"): the blocklist beats its graduate entry, which stays so an
        # un-block is one line. (Oregon timber is sell-back only, not cut:
        # incentive_mm.SELL_BACK_ONLY_SERIES.)
        cut = set(imm._CUT_LOSERS_1101_SERIES)
        self.assertEqual(sorted(imm.SCAN_GRADUATE_SERIES & cut), ["KXNETFLIXTOPVIEWSTV"])
        # ...and the gas, diesel and natural gas graduates, cut on 2026-11-16
        # (Jack: "turn off gas and diesel markets from IMM", then "Block
        # natural gas too"), the same way
        fuel = {s for s in imm.SCAN_GRADUATE_SERIES
                if any(f"{s}-X".startswith(e) for e in imm._CUT_FUEL_ENTRIES)}
        self.assertEqual(sorted(fuel), ["KXAAAGASEOYNJ", "KXAAAGASMTX", "KXDIESELYE",
                                        "KXMARCELLUSGAS", "KXPAGAS"])
        cut |= fuel
        # ...and two cut since, the same way (their graduate entries stay):
        # - the endorsement markets, by name (c87834c, Jack 2026-11-26: "going
        #   forward, endorsements like KXMACRONENDORSE27-27APR18 should not quote
        #   as part of politics since they can be picked off easily");
        # - Utah's FHFA home price index, by its blocklist entry (323af33, Jack
        #   2026-11-28: "Block it").
        later = {"KXTRUMPENDORSEMENTS", "KXUTHOMEPRICE"}
        self.assertEqual(imm.SCAN_GRADUATE_SERIES & later, later)
        self.assertIn("KXUTHOMEPRICE", imm._CUT_1128_SERIES)
        cut |= later
        # ...and four by the 11/30 scan-graduate review, by their blocklist
        # entries (3973af5, Jack 2026-11-30: "Block it", of KXNERIVISITS; then
        # 72cd083, "Turn off 9/10/11")
        cut_1130 = imm.SCAN_GRADUATE_SERIES & set(imm._CUT_1130_SERIES)
        self.assertEqual(sorted(cut_1130), ["KXMAMDANIEO", "KXNERIVISITS",
                                            "KXNETFLIXTOPVIEWSMOVIE", "KXWYCOAL"])
        cut |= cut_1130
        for s in sorted(imm.SCAN_GRADUATE_SERIES - cut):
            self.assertTrue(M._allowed(f"{s}-X"), s)
            self.assertFalse(M._blocked(f"{s}-X"), s)
        for s in sorted(imm.SCAN_GRADUATE_SERIES & cut):
            self.assertFalse(M._allowed(f"{s}-X"), s)
            self.assertTrue(M._blocked(f"{s}-X"), s)
        for s in ("KXTRUMPENDORSEMENTS", "KXSUEZWEEKLY", "KXORBOFHARVEST",
                  "KXCFNAI", "KXNYCSUBWAY", "KXWYCOAL", "KXOER", "KXSOFTWAREUNEMP"):
            self.assertTrue(imm.scan_graduate_series(s), s)

    def test_the_scan_losers_stay_out_of_the_normal_book(self):
        # KXEOWEEK is allowlisted by the Trump weekly pilot since 2026-10-11
        # (incentive_mm.TWK_ENABLE, Jack: "yes pilot both, $40/day halt") --
        # by name, under the pilot's guards, not as a graduate -- so the cut
        # is checked with the pilot's ALLOW_SERIES entry taken out, as
        # IMM_TWK_ENABLE=0 leaves it
        with mock.patch.object(imm, "ALLOW_SERIES",
                               imm.ALLOW_SERIES - imm.TWK_SERIES):
            for s in ("KXBILLSSIGNED", "KXDIESELMON", "KXDIESELELECT",
                      "KXTOP10BBSPOTS", "KXUSHOMEINVENT", "KXEOWEEK"):
                self.assertFalse(imm.scan_graduate_series(s), s)
                self.assertFalse(M._allowed(f"{s}-X"), s)
        self.assertTrue(M._allowed("KXEOWEEK-X"))

    def test_three_strikes_per_event_like_the_scan(self):
        # ...but the shipping family's 5 (Jack 2026-10-31: "Raise to 5") and
        # the Hormuz weekly's 8 (Jack 2027-01-01: "Yes")
        self.assertEqual(imm.SCAN_GRADUATE_EVENT_TOP_N, imm.SCAN_EVENT_TOP_N)
        for s in sorted(imm.SCAN_GRADUATE_SERIES):
            n = 5 if s in imm.SHIPPING_EVENT_TOP_N_SERIES else 3
            self.assertEqual(imm.event_top_n_for(s), 8 if s == "KXHORMUZWEEKLY" else n, s)

    def test_no_yield_size_mode(self):
        for s in sorted(imm.SCAN_GRADUATE_SERIES):
            self.assertFalse(imm.yield_size_eligible(s), s)

    def test_software_unemployment_rests_x3_at_the_cap(self):
        # Jack 2026-10-25: "X3", sized as the resort snowfall series: x3 rungs
        # and the 150 cap, both literal (so out of the base-size split test),
        # on the graduate guard set without the archetype's shipping x2
        s = "KXSOFTWAREUNEMP"
        arch = imm.SERIES_OVERRIDES[imm.SCAN_GRADUATE_ARCHETYPE]
        x3 = imm.scale_levels(imm.SCAN_LEVELS or imm.LEVELS, 3.0)
        self.assertEqual(imm.SERIES_OVERRIDES[s],
                         dataclasses.replace(arch, size_mult=None, levels=x3,
                                             max_position=150))
        self.assertEqual(imm.series_levels(s), x3)
        self.assertEqual(imm.series_max_position(s), 150)
        self.assertEqual(imm.applied_mention_mult(s), 1.0)
        self.assertIsNone(imm.size_test_arm(s))
        self.assertTrue(imm.SERIES_OVERRIDES[s].safe_join)
        self.assertEqual(imm.event_top_n_for(s), 3)
        for k in ("SOFTWAREUNEMP_SIZE_MULT", "SOFTWAREUNEMP_MAX_POSITION"):
            self.assertIn(k, imm._CONFIG_CODE_KNOBS)
        # the other graduates keep the global ladder
        self.assertEqual(imm.series_levels("KXCFNAI"), imm.SCAN_LEVELS or imm.LEVELS)

    def test_members_clone_the_scan_guard_set(self):
        arch = imm.SERIES_OVERRIDES[imm.SCAN_GRADUATE_ARCHETYPE]
        self.assertTrue(arch.safe_join)
        self.assertEqual(arch.min_est_per_day, 0.0)
        self.assertEqual(arch.levels, imm.SCAN_LEVELS)
        self.assertEqual(arch.max_position, imm.SCAN_MAX_POSITION)
        # a gas graduate takes the graduate guard, not the gas-daily parent's
        # -- and never the archetype's OWN family size (KXSUEZWEEKLY x2 since
        # 2026-10-11, incentive_mm.FAMILY_X2_1011)
        guard = dataclasses.replace(arch, size_mult=None)
        for s in ("KXORBOFHARVEST", "KXAAAGASMTX"):
            saved = imm.SERIES_OVERRIDES.pop(s, None)
            try:
                imm.ensure_family_override(s)
                self.assertEqual(imm.SERIES_OVERRIDES[s], guard, s)
                self.assertEqual(imm.applied_mention_mult(s), 1.0, s)
            finally:
                imm.SERIES_OVERRIDES.pop(s, None)
                if saved is not None:
                    imm.SERIES_OVERRIDES[s] = saved


class CutSeriesTests(unittest.TestCase):

    def test_kpi_food_and_aaa_maxmin_are_frozen(self):
        for t in ("KXBA-26OCTDELIV-T50", "KXRBLX-26OCTDAU-T100",
                  "KXFSLRA-27JANBOOK-T50", "KXDKS-26Q3-T1", "KXPM-26OCT-T1",
                  "KXSBUXSAR-26NOV02-T5.1", "KXCHIPBURRITO-26NOV02-T9.8",
                  "KXWENBACONATOR-26NOV02-T8.73", "KXAMSAVO-26OCT10-T1.2",
                  "KXAAAGASMAXM-26OCT30-T3.5", "KXAAAGASMINM-26OCT31-T3",
                  "KXBA-X", "KXBA-26OCTDELIV"):
            self.assertTrue(M._blocked(t), t)

    def test_the_four_unblocked_kpi_series_wait_on_the_kpi_freeze(self):
        # Jack 2026-10-03: "unblock those four" -- Robinhood x2, First Solar,
        # Coinbase (positive over their whole history); the annual FSLRA stays.
        # Since 2026-11-08 the company-KPI freeze holds them again (0853106,
        # Jack: "turn off company KPIs from quoting in IMM"; it names these
        # four). They are still out of the 10/03 cut list, frozen by
        # COMPANY_KPI_BLOCK alone, and quote again once IMM_COMPANY_KPI_BLOCK=0
        # lifts it.
        four = ("KXHOOD", "KXHOODA", "KXFSLR", "KXCOINBASE")
        for s in four:
            self.assertNotIn(s, imm._CUT_KPI_SERIES, s)
            self.assertTrue(imm.company_kpi_series(s), s)
            self.assertTrue(M._blocked(f"{s}-26OCTFUNDED-T27"), s)
        with mock.patch.object(imm, "COMPANY_KPI_BLOCK", False):
            for s in four:
                self.assertFalse(M._blocked(f"{s}-26OCTFUNDED-T27"), s)
                self.assertTrue(M._allowed(f"{s}-X"), s)

    def test_one_series_per_entry_never_a_neighbour(self):
        # the trailing dash: a KPI name that prefixes another series. The
        # 2026-11-16 gas and diesel cut is a PREFIX on purpose and takes
        # KXAAAGASMTX too; the exact entries are checked with it lifted.
        unfuel = tuple(p for p in imm.SERIES_BLOCKLIST_PREFIXES
                       if p not in imm._CUT_FUEL_ENTRIES)
        self.assertTrue(M._blocked("KXAAAGASMTX-26OCT31-T3"))
        with mock.patch.object(imm, "SERIES_BLOCKLIST_PREFIXES", unfuel):
            for t in ("KXBABELMANDEBWEEKLY-26OCT11-T30",   # KXBA
                      "KXCMGFT-26NOV08-T100", "KXCMGCC-26NOV07-T100",  # KXCMG
                      "KXAMZNCC-26NOV07-T100",              # KXAMZN
                      "KXDGCC-26NOV07-T100",                # KXDG
                      "KXLOWCC-26NOV07-T100",               # KXLOW
                      "KXBKFT-26NOV08-T100", "KXYUMTBFT-26NOV08-T95",
                      "KXAAAGASMTX-26OCT31-T3"):
                self.assertFalse(M._blocked(t), t)
        # KXAAAGASM itself (MINM / MAXM's neighbour) is cut on its own since
        # 2026-10-25 (Jack: "Cut KXAAAGASM")
        self.assertTrue(M._blocked("KXAAAGASM-26OCT31-T3.1"))

    def test_the_mcdonalds_prices_join_the_food_cut(self):
        # review R-261203-01 (Jack 2026-12-04: "Yes, do those"): the 10/03 food
        # cut named 10 Spice Data menu-price series by exact name; the Egg
        # McMuffin and Big Mac monthlies are the same class and were blocked
        # nowhere, so the scans kept offering them as clean enrolments
        for s in ("KXMCDSEGGMCMUFFN", "KXMCDSBIGMAC"):
            self.assertIn(s, imm._CUT_FOOD_SERIES, s)
            self.assertIn(f"{s}-", imm.SERIES_BLOCKLIST_PREFIXES, s)
            for t in (f"{s}-27JAN02-T4.50", f"{s}-27JAN02", f"{s}-X"):
                self.assertTrue(M._blocked(t), t)
                self.assertFalse(M._allowed(t), t)
        # exact entries, like the rest of the cut: a longer name is not theirs
        for t in ("KXMCDSBIGMACMEAL-27JAN02-T9", "KXMCDSEGGMCMUFFNX-27JAN02-T5"):
            self.assertFalse(any(t.startswith(f"{s}-") for s in imm._CUT_FOOD_SERIES), t)


if __name__ == "__main__":
    unittest.main()
