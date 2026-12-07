"""Tests for imm_saturday_tracker's renderers (Jack 2026-09-21: the email was a
<pre> dump of DataFrame.to_string(); it must be real, legible tables now).

The frame under test is what build_rows() returns: one row per (et_date,
group) with the summed inputs _derive() works from. Values are chosen so the
derived metrics are the ones the assertions name (rent/fill = 100*rent/fills,
loss/fill = -100*settle_pnl/settled_cts, net/fill = the difference)."""
import json
import os
import re
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import numpy as np
import pandas as pd

import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-11-29)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import imm_saturday_tracker as sat
imm_test_sandbox.install(sat.imm)

# never read the box's live Saturday-gate verdict (see test_incentive_mm)
sat.imm.SAT_GATE_FILE = "sat_mult_gate.absent-under-test.json"
sat.imm.SAT_GATE_STATE.update(mtime=0.0, verdict="", mult=0.0, effective_from=None)
# the live config, for the tests that need the bot's own Saturday levels:
# x1.5 from 2026-09-12 (IMM_SAT_SIZE_MULT), x2 from 2026-10-03 (the gate file)
LIVE_GATE = dict(mtime=1.0, verdict="PASS", mult=2.0, effective_from=date(2026, 10, 3))


def live_levels(case: unittest.TestCase) -> None:
    """Configure the Saturday levels like the box: x1.5 base, x2 PASS from 10/03."""
    for p in (mock.patch.dict(sat.imm.SAT_GATE_STATE, LIVE_GATE),
              mock.patch.object(sat.imm, "SAT_SIZE_MULT", 1.5),
              mock.patch.object(sat.imm, "SAT_SIZE_MULT_GATED", 2.0)):
        p.start()
        case.addCleanup(p.stop)


def _row(et_date, group, day_type, partial, resting, rent, fills, settled_cts=0.0, settle_pnl=0.0,
         mo24_per_ct=None, mult=1.0):
    mo24_n = fills if mo24_per_ct is not None else 0.0
    return dict(et_date=et_date, group=group, day_type=day_type, partial=partial, resting=float(resting),
                rent=float(rent), fills=float(fills), settled_cts=float(settled_cts), settle_pnl=float(settle_pnl),
                mo24_w=(mo24_per_ct or 0.0) * mo24_n, mo24_n=float(mo24_n), mult=float(mult))


def _frame() -> pd.DataFrame:
    return pd.DataFrame([
        # long-dated: a full Saturday, a full weekday, a PARTIAL weekday, a full Sunday with settled losses
        _row("2026-09-19", "long-dated", "Saturday", False, 50000, 568.0, 5800, mo24_per_ct=-2.0, mult=1.5),
        _row("2026-09-18", "long-dated", "Weekday", False, 33000, 464.0, 5288, mo24_per_ct=-5.0),
        _row("2026-09-14", "long-dated", "Weekday", True, 35000, 298.0, 4293, settled_cts=800, settle_pnl=-35.6),
        _row("2026-09-13", "long-dated", "Sunday", False, 19333, 152.8, 2433, settled_cts=340, settle_pnl=-46.512),
        # excluded (control): Saturday with a settled GAIN (negative loss), plus a weekday
        _row("2026-09-19", "excluded", "Saturday", False, 813, 42.4, 1621, settled_cts=1500, settle_pnl=7.65, mult=0.86),
        _row("2026-09-18", "excluded", "Weekday", False, 1921, 56.0, 1743, settled_cts=1690, settle_pnl=-48.2, mult=0.86),
    ])


class RenderHtmlTests(unittest.TestCase):
    def setUp(self):
        self.g = _frame()
        self.html = sat.render_html(self.g, "2026-09-20")

    def test_real_tables_not_a_pre_dump(self):
        # knobs, 2 headline, 2 per-day, legend
        self.assertGreaterEqual(self.html.count("<table"), 6)
        self.assertNotIn("<pre", self.html)
        for label in ("Rent/fill", "Net/ct-day", "Mark-out 24h", "Settled %", "Mult"):
            self.assertIn(label, self.html)

    def test_saturday_rows_are_tinted(self):
        # headline (now + baseline + delta) x 2 groups + per-day Saturday x 2 groups
        self.assertGreaterEqual(self.html.count(sat._SAT_BG), 8)

    def test_partial_day_is_starred_muted_and_kept_out_of_the_pool(self):
        self.assertIn("2026-09-14*", self.html)
        self.assertNotIn("2026-09-18*", self.html)
        per_day, pooled_m, _ = sat._tables(self.g)
        self.assertEqual(pooled_m.loc[("long-dated", "Weekday"), "days"], 1)   # 9/14 excluded
        self.assertEqual(pooled_m.loc[("long-dated", "Saturday"), "days"], 1)

    def test_missing_values_render_as_a_dash_never_nan(self):
        self.assertIsNone(re.search(r"\bnan\b", self.html, re.I))
        self.assertIn("–", self.html)          # the Saturday row has no settled fills yet

    def test_baseline_row_and_delta_under_each_day_type(self):
        self.assertIn(sat.BASELINE_LABEL, self.html)
        self.assertIn("Δ vs baseline", self.html)
        # long-dated Saturday rent $/day: 568.0 now vs 137.6 baseline, green in the delta row
        self.assertIn(f'color:{sat.GOOD}">+430.4', self.html)
        # ...but rent per FILL fell: 9.79 vs 13.48 -> -3.69, red (the decision metric)
        self.assertIn(f'color:{sat.BAD}">-3.69', self.html)
        # a lower loss than baseline is GOOD: excluded Saturday -0.51 vs 2.63 -> -3.14, green
        self.assertIn(f'color:{sat.GOOD}">-3.14', self.html)
        # level rows leave rent plain: no coloured 9.79 anywhere
        self.assertNotIn('">9.79</span>', self.html)

    def test_negative_net_is_red_positive_green(self):
        # long-dated Sunday: rent/fill 6.28 - loss/fill 13.68 = -7.40
        self.assertIn(f'color:{sat.BAD}">-7.40', self.html)
        # excluded Saturday: 2.62 - (-0.51) = +3.13 net/fill, green
        self.assertIn(f'color:{sat.GOOD}">3.13', self.html)

    def test_the_newer_emails_palette(self):
        # Jack 2026-11-30 "Restyle": the cheap-side / nights / join-wait palette
        self.assertEqual((sat.INK, sat.MUTED, sat.LINE, sat.GOOD, sat.BAD),
                         ("#1f2328", "#59636e", "#d1d9e0", "#1a7f37", "#cf222e"))
        self.assertIn("<h2", self.html)
        for old in ("#0a7a2f", "#c0392b", "#f0f0f0"):
            self.assertNotIn(old, self.html)

    def test_knobs_block_states_the_live_config(self):
        self.assertIn("Saturday multiplier", self.html)
        self.assertIn(f"×{sat.imm.SAT_SIZE_MULT:g} on Saturdays", self.html)
        self.assertIn("Quiet hours", self.html)
        self.assertIn("2026-09-12 → 2026-09-20", self.html)

    def test_empty_window(self):
        html = sat.render_html(pd.DataFrame(), "2026-09-20")
        self.assertIn("no cycle-log rows", html)
        self.assertIn("<table", html)              # the knobs block still renders


class RenderTextTests(unittest.TestCase):
    def test_text_keeps_its_sections_and_partial_marker(self):
        text = sat.render(_frame(), "2026-09-20")
        self.assertIn("== per day: LONG-DATED", text)
        self.assertIn("== per day: EXCLUDED", text)
        self.assertIn("== pooled by day type since", text)
        self.assertIn("== baseline 2026-08-08..09-11", text)
        self.assertIn("2026-09-14*", text)
        self.assertNotIn("nan", text)

    def test_text_part_survives_a_cp1252_console(self):
        # the scheduled task prints the text to a cp1252-redirected stdout; a
        # stray glyph there raises UnicodeEncodeError BEFORE the email is sent
        # (the new-programs email failed exactly this way on 2026-09-16..18)
        text = sat.render(_frame(), "2026-09-20")
        text.encode("cp1252")
        self.assertIn(f"Saturday multiplier: x{sat.imm.SAT_SIZE_MULT:g}", text)
        self.assertIn("2026-09-12 -> 2026-09-20", text)


class HelperTests(unittest.TestCase):
    def test_hours_summary_collapses_runs(self):
        self.assertEqual(sat._hours_summary({h: 2.0 for h in range(10)}), "0-9 ET x2")
        self.assertEqual(sat._hours_summary({h: 2.0 for h in range(10)}, html=True), "0–9 ET ×2")
        self.assertEqual(sat._hours_summary({}), "off")
        self.assertEqual(sat._hours_summary({0: 2.0, 1: 2.0, 5: 0.5}), "0-1 ET x2; 5 ET x0.5")

    def test_fmt_and_colour(self):
        self.assertEqual(sat._fmt("resting", 12345.6), "12,346")
        self.assertEqual(sat._fmt("rent/fill", float("nan")), "–")
        self.assertEqual(sat._fmt("net/fill", 1.5, signed=True), "+1.50")
        self.assertNotIn("<span", sat._colour("resting", 5.0, "5"))         # unsigned column: no colour
        self.assertIn(sat.BAD, sat._colour("loss/fill", 2.0, "2.00"))       # a loss is red
        self.assertIn(sat.GOOD, sat._colour("net/ct-day", 0.5, "0.50"))
        self.assertNotIn("<span", sat._colour("rent/fill", -1.0, "-1.00"))          # level row: plain
        self.assertIn(sat.BAD, sat._colour("rent/fill", -1.0, "-1.00", delta=True))  # delta row: red


def _utc(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=timezone.utc)


def _blk(et_date, block, ct_h, rent_usd, fills, mark=-3.0, hm=1.0, settled_cts=0.0, settle_pnl=0.0):
    """One gate_blocks() row. Rates it produces: rent 1000*100*rent_usd/ct_h
    and fills 1000*fills/ct_h per 1k resting contract-hours; net = rent +
    fills*mark."""
    return dict(et_date=et_date, block=block, day_type=sat.day_type(et_date), hours=10 if block == "quiet" else 14,
                ct_h=float(ct_h), rent_usd=float(rent_usd), fills=float(fills), mk_w=float(mark) * float(fills),
                mk_n=float(fills), settled_cts=float(settled_cts), settle_pnl=float(settle_pnl),
                hm=float(hm) if block == "day" else np.nan)


WEEKDAYS = ("2026-09-15", "2026-09-16", "2026-09-17", "2026-09-18")
DONE = _utc(2026, 9, 21, 12)          # Saturday 9/19 ended 9/20 04:00Z; +24h passed


def _week(sat_quiet=None, sat_day=None, sat_date="2026-09-19", weekdays=WEEKDAYS):
    """Weekdays: quiet net 42.5 - 4*5 = 22.5, day net 51.4 - 11.4*3.5 = 11.4.
    Saturday default: quiet net 48.3 + 3*0.7 = 50.4, day net 44.1 - 6.8*3.2 = 22.3."""
    rows = []
    for d in weekdays:
        rows.append(_blk(d, "quiet", 400_000, 170, 1_600, mark=-5.0))
        rows.append(_blk(d, "day", 350_000, 180, 4_000, mark=-3.5))
    rows.append(_blk(sat_date, "quiet", **(sat_quiet or dict(ct_h=600_000, rent_usd=290, fills=1_800, mark=0.7))))
    rows.append(_blk(sat_date, "day", **(sat_day or dict(ct_h=590_000, rent_usd=260, fills=4_000, mark=-3.2, hm=1.49))))
    return pd.DataFrame(rows)


class GateEvaluateTests(unittest.TestCase):
    """The x2 gate (Jack 2026-09-26: "2x next saturday if today + prior
    saturdays show no sign of edge degradation") over gate_blocks-shaped frames."""

    def setUp(self):
        live_levels(self)

    def _failed(self, g):
        return {(c["saturday"], c["check"], c["block"]) for c in g["checks"] if c["ok"] is False}

    def test_a_saturday_with_its_premium_intact_passes(self):
        g = sat.evaluate_gate(_week(), DONE, "2026-09-20", 1.5)
        self.assertEqual(g["status"], "PASS", g["reason"])
        self.assertEqual(g["saturdays"], ["2026-09-19"])
        self.assertEqual({r["anchor"] for r in g["rows"]}, {"same week"})
        g4 = [c for c in g["checks"] if c["check"] == "G4 settled"][0]
        self.assertIsNone(g4["ok"])                   # nothing settled: not judged, not a fail
        day = [r for r in g["rows"] if r["block"] == "day"][0]
        self.assertAlmostEqual(day["sat"]["net_k"], 44.07 - 6.78 * 3.2, delta=0.1)
        self.assertAlmostEqual(day["wk"]["net_k"], 51.43 - 11.43 * 3.5, delta=0.1)

    def test_pending_until_the_saturday_is_a_day_plus_24h_old(self):
        g = sat.evaluate_gate(_week(), _utc(2026, 9, 21, 3, 59), "2026-09-20", 1.5)
        self.assertEqual(g["status"], "PENDING")
        self.assertTrue(all(c["ok"] is None for c in g["checks"] if c["saturday"] in ("2026-09-19", "pooled")))
        self.assertEqual(sat.evaluate_gate(_week(), _utc(2026, 9, 21, 4, 0), "2026-09-20", 1.5)["status"], "PASS")

    def test_d1_judges_each_level_in_dollars_against_the_one_below(self):
        # Jack 2026-10-26: "Yes switch" -- the 9/19 x1.5 week is the
        # reference (Saturday rent 550 vs 350 a weekday = 1.571x, mark-out
        # -115.4 vs -220 = 0.5245x); a x2 Saturday earning pro rata
        # (rent 734, mark-out -152.8) beats its x1.5 counterfactual (550 /
        # -115.4) by +146.6
        g = sat.evaluate_gate(_x2(1), AFTER_X2, "2026-10-18", 1.5)
        self.assertEqual(g["status"], "PASS", g["reason"])
        d1 = [c for c in g["checks"] if c["check"].startswith("D1")]
        self.assertEqual([(c["saturday"], c["check"], c["ok"]) for c in d1],
                         [("2026-10-03", "D1 dollars vs x1.5", True)])   # the lowest level has nothing below it
        self.assertAlmostEqual(d1[0]["value"], 146.6, delta=0.2)
        self.assertEqual(len(g["dollars"]), 1)
        self.assertAlmostEqual(g["dollars"][0]["d_rent"], 184.0, delta=0.2)
        # no G1 any more: a per-contract rate falls whenever the size rises
        self.assertFalse(any(c["check"].startswith("G1") for c in g["checks"]))
        # the same size earning what x1.5 did nets $0: not a loss
        g = sat.evaluate_gate(_x2(1, **X2_DILUTED), AFTER_X2, "2026-10-18", 1.5)
        self.assertEqual(g["status"], "PASS", g["reason"])
        # a x2 Saturday that made less than x1.5 would have fails
        bad = dict(sat_quiet=dict(ct_h=800_000, rent_usd=387, fills=2_400, mark=0.7),
                   sat_day=dict(ct_h=787_000, rent_usd=100, fills=5_300, mark=-3.2, hm=1.98))
        g = sat.evaluate_gate(_x2(1, **bad), AFTER_X2, "2026-10-18", 1.5)
        self.assertEqual(g["status"], "FAIL")
        self.assertEqual(self._failed(g), {("2026-10-03", "D1 dollars vs x1.5", "boosted")})
        self.assertIn("D1 dollars vs x1.5", g["reason"])
        self.assertIn("-$100 against x1.5", g["reason"])
        text = "\n".join(sat.gate_text(g, False))
        text.encode("cp1252")
        self.assertIn("2026-10-03 x2 vs x1.5: rent $487 vs $550", text)

    def test_g2_a_saturday_that_nets_negative_fails_even_above_weak_weekdays(self):
        rows = _week(sat_quiet=dict(ct_h=600_000, rent_usd=10, fills=1_800, mark=-9.0),
                     sat_day=dict(ct_h=590_000, rent_usd=10, fills=4_000, mark=-9.0, hm=1.49))
        g = sat.evaluate_gate(rows, DONE, "2026-09-20", 1.5)
        self.assertIn(("2026-09-19", "G2 net positive", "boosted"), self._failed(g))

    def test_g3_markouts_more_than_two_cents_worse_fail(self):
        worse = _week(sat_quiet=dict(ct_h=600_000, rent_usd=900, fills=1_800, mark=-6.5),
                      sat_day=dict(ct_h=590_000, rent_usd=900, fills=4_000, mark=-6.5, hm=1.49))
        g = sat.evaluate_gate(worse, DONE, "2026-09-20", 1.5)
        self.assertEqual(self._failed(g), {("2026-09-19", "G3 mark-out", "boosted")})   # rent keeps G2 green
        ok = _week(sat_quiet=dict(ct_h=600_000, rent_usd=900, fills=1_800, mark=-5.5),
                   sat_day=dict(ct_h=590_000, rent_usd=900, fills=4_000, mark=-5.5, hm=1.49))
        self.assertEqual(sat.evaluate_gate(ok, DONE, "2026-09-20", 1.5)["status"], "PASS")   # within 2c

    def test_g4_settled_loss_judged_only_past_the_minimum(self):
        small = _week(sat_day=dict(ct_h=590_000, rent_usd=260, fills=4_000, mark=-3.2, hm=1.49,
                                   settled_cts=400, settle_pnl=-400))
        g = sat.evaluate_gate(small, DONE, "2026-09-20", 1.5)
        self.assertEqual(g["status"], "PASS")
        big = _week(sat_day=dict(ct_h=590_000, rent_usd=260, fills=4_000, mark=-3.2, hm=1.49,
                                 settled_cts=800, settle_pnl=-200))      # 25c lost per settled fill > 9.5c rent
        g = sat.evaluate_gate(big, DONE, "2026-09-20", 1.5)
        self.assertEqual(self._failed(g), {("pooled", "G4 settled", "boosted")})

    def test_only_boosted_hours_are_judged(self):
        # 9/12: the knob went live ~09:10 ET, so its 0-9 block is not an observation
        rows = _week(sat_date="2026-09-12")
        g = sat.evaluate_gate(rows, _utc(2026, 9, 21, 12), "2026-09-20", 1.5)
        self.assertEqual([(r["saturday"], r["block"]) for r in g["rows"]], [("2026-09-12", "day")])
        self.assertEqual({r["anchor"] for r in g["rows"]}, {"all weekdays"})   # its own week predates the window
        # a Saturday whose day block shows no multiplier (knob off) is not
        # judged -- and says so: configured x1.5, it ran x1
        off = _week(sat_day=dict(ct_h=590_000, rent_usd=260, fills=4_000, mark=-3.2, hm=1.0))
        g = sat.evaluate_gate(off, DONE, "2026-09-20", 1.5)
        self.assertEqual((g["status"], g["saturdays"]), ("PENDING", []))
        self.assertEqual(g["unmeasured"], [dict(saturday="2026-09-19", level=1.5,
                                                why="ran at x1, configured x1.5")])
        self.assertIn("no Saturday could be measured (09/19 ran at x1, configured x1.5)", g["reason"])

    def test_every_boosted_saturday_must_pass(self):
        bad = dict(sat_quiet=dict(ct_h=800_000, rent_usd=387, fills=2_400, mark=0.7),
                   sat_day=dict(ct_h=787_000, rent_usd=100, fills=5_300, mark=-3.2, hm=1.98))
        rows = pd.concat([_x2(1), _week(sat_date=X2_WEEKS[1][0], weekdays=X2_WEEKS[1][1], **bad)],
                         ignore_index=True)
        g = sat.evaluate_gate(rows, AFTER_X2, "2026-10-18", 1.5)
        self.assertEqual(g["saturdays"], ["2026-09-19", "2026-10-03", "2026-10-10"])
        self.assertEqual(g["status"], "FAIL")
        self.assertEqual({c[0] for c in self._failed(g)}, {"2026-10-10"})

    def test_empty_window(self):
        self.assertEqual(sat.evaluate_gate(pd.DataFrame(), DONE, "2026-09-20", 1.5)["status"], "PENDING")


X2_WEEKS = (("2026-10-03", ("2026-09-29", "2026-09-30", "2026-10-01", "2026-10-02")),
            ("2026-10-10", ("2026-10-06", "2026-10-07", "2026-10-08", "2026-10-09")),
            ("2026-10-17", ("2026-10-13", "2026-10-14", "2026-10-15", "2026-10-16")))
AFTER_X2 = _utc(2026, 10, 19, 12)     # the Monday run after the third x2 Saturday
# an x2 Saturday that earns pro rata: the x1.5 default's rent per ct-h at 4/3 the size
X2_PRO_RATA = dict(sat_quiet=dict(ct_h=800_000, rent_usd=387, fills=2_400, mark=0.7),
                   sat_day=dict(ct_h=787_000, rent_usd=347, fills=5_300, mark=-3.2, hm=1.98))
# the same size earning the x1.5 rent: the extra contracts earned nothing
X2_DILUTED = dict(sat_quiet=dict(ct_h=800_000, rent_usd=290, fills=1_800, mark=0.7),
                  sat_day=dict(ct_h=787_000, rent_usd=260, fills=4_000, mark=-3.2, hm=1.98))


def _x2(n=3, **sat_blocks):
    """The 9/19 x1.5 week plus n x2 weeks (each Saturday's blocks from
    `sat_blocks`, default X2_PRO_RATA)."""
    frames = [_week()]
    for d, wk in X2_WEEKS[:n]:
        frames.append(_week(sat_date=d, weekdays=wk, **(sat_blocks or X2_PRO_RATA)))
    return pd.concat(frames, ignore_index=True)


class StepUpWatchTests(unittest.TestCase):
    """Jack 2026-09-28: "keep an eye on if i should increase it even further,
    after a few saturdays at 2x" -- report only, never the bot's knob."""

    def setUp(self):
        live_levels(self)

    def test_off_without_a_step_up_in_force(self):
        st = sat.evaluate_stepup(_x2(), AFTER_X2, "2026-10-18", 1.5, 0.0)
        self.assertEqual(st["status"], "OFF")
        self.assertEqual(sat.stepup_text(st), [])
        self.assertEqual(sat.stepup_subject(st), "")
        self.assertEqual(sat.evaluate_stepup(_x2(), AFTER_X2, "2026-10-18", 1.5, 1.5)["status"], "OFF")

    def test_watching_until_three_x2_saturdays(self):
        st = sat.evaluate_stepup(_week(), _utc(2026, 9, 28, 11, 40), "2026-09-27", 1.5, 2.0)
        self.assertEqual((st["status"], st["reason"]), ("WATCHING", "no Saturday at x2 yet"))
        for n in (1, 2):
            st = sat.evaluate_stepup(_x2(n), AFTER_X2, "2026-10-18", 1.5, 2.0)
            self.assertEqual(st["status"], "WATCHING")
            self.assertEqual(st["prev_saturdays"], ["2026-09-19"])
            self.assertIn(f"{n} of 3 Saturdays at x2 judged (", st["reason"])
            self.assertEqual(sat.stepup_subject(st), f" - x2 watch {n}/3")

    def test_raise_after_three_clean_x2_saturdays_earning_pro_rata(self):
        st = sat.evaluate_stepup(_x2(), AFTER_X2, "2026-10-18", 1.5, 2.0)
        self.assertEqual(st["status"], "RAISE", st["reason"])
        self.assertEqual(st["saturdays"], ["2026-10-03", "2026-10-10", "2026-10-17"])
        self.assertEqual((st["prev_mult"], st["next_mult"]), (1.5, 2.5))
        self.assertAlmostEqual(st["d_net"], 3 * 146.6, delta=0.6)        # D1 in dollars over x1.5
        self.assertEqual(len(st["dollars"]), 3)
        # Jack's 12/01 rule: the newest two both beat their weekdays with fills within 2c
        self.assertEqual(st["deciding"], ["2026-10-10", "2026-10-17"])
        self.assertEqual(st["reason"],
                         "the newest two Saturdays at x2 both beat their weekdays with fills within 2c of theirs "
                         "(10/10 passed (+$581 against +$130 a weekday); 10/17 passed (+$581 against +$130 a "
                         "weekday)): x2.5 is worth trying, back to x2 after any Saturday whose fills cost over 2c "
                         "more than its weekdays'")
        self.assertIn("IMM_SAT_SIZE_MULT_GATED=2.5", sat.stepup_how(st))
        self.assertEqual(sat.stepup_subject(st), " - step-up: x2.5 worth trying")
        # D1's sensitivity to its mark-out reference (x1.5 fills at 0.52x
        # their weekdays'): at 1x each x2 Saturday is 184 + (-152.8 + 220)
        self.assertAlmostEqual(st["d_net_mo1"], 3 * 251.2, delta=0.6)
        self.assertEqual(sat.d1_sensitivity(st),
                         "D1 rests on its reference: on the 1 x1.5 Saturdays with weekdays to compare, the fills cost "
                         "0.52x their weekdays' and the rent ran 1.57x. With the x1.5 fills costing what their "
                         "weekdays' did (1x), the same 3 Saturdays made +$754 against x1.5 instead of +$440.")

    def test_the_modelled_d1_no_longer_decides(self):
        # Jack 2026-12-07: "why is this recommending lower it when Saturday has been performing
        # well" -- the 12/07 email said DEGRADED on D1 alone (7 of its 8 failing Saturdays).
        # The extra size earning what x1.5 did (D1 $0), or less (D1 -$100), with the boosted
        # book beating its weekdays and fills within 2c: Jack's rule passes it
        st = sat.evaluate_stepup(_x2(**X2_DILUTED), AFTER_X2, "2026-10-18", 1.5, 2.0)
        self.assertAlmostEqual(st["d_net"], 0.0, delta=0.01)              # x2 made what x1.5 would have
        self.assertEqual(st["status"], "RAISE", st["reason"])
        bad_d1 = dict(sat_quiet=dict(ct_h=800_000, rent_usd=387, fills=2_400, mark=0.7),
                      sat_day=dict(ct_h=787_000, rent_usd=100, fills=5_300, mark=-3.2, hm=1.98))
        st = sat.evaluate_stepup(_x2(3, **bad_d1), AFTER_X2, "2026-10-18", 1.5, 2.0)
        self.assertEqual([c["ok"] for c in st["checks"] if c["check"].startswith("D1")], [False] * 3)
        self.assertEqual(st["status"], "RAISE", st["reason"])
        self.assertIn("10/17 passed (+$334 against +$130 a weekday)", st["reason"])
        # one such Saturday alone: still watching, never DEGRADED on a model
        self.assertEqual(sat.evaluate_stepup(_x2(1, **bad_d1), AFTER_X2, "2026-10-18", 1.5, 2.0)["status"],
                         "WATCHING")

    def test_degraded_only_when_the_newest_two_both_fall_short(self):
        trail = dict(sat_quiet=dict(ct_h=800_000, rent_usd=10, fills=1_800, mark=-9.0),
                     sat_day=dict(ct_h=787_000, rent_usd=10, fills=4_000, mark=-9.0, hm=1.98))
        rows = pd.concat([_x2(1)] + [_week(sat_date=d, weekdays=wk, **trail) for d, wk in X2_WEEKS[1:]],
                         ignore_index=True)
        st = sat.evaluate_stepup(rows, AFTER_X2, "2026-10-18", 1.5, 2.0)
        self.assertEqual(st["status"], "DEGRADED", st["reason"])
        self.assertEqual(st["deciding"], ["2026-10-10", "2026-10-17"])
        self.assertIn("the newest two Saturdays at x2 both fell short (10/10 fell short: made -$502 against +$130 "
                      "a weekday, fills cost over 2c more than its weekdays' (G3: ", st["reason"])
        self.assertTrue(st["reason"].endswith(" -- consider x1.5 back"), st["reason"])
        self.assertIn('"verdict": "FAIL"', sat.stepup_how(st))
        self.assertEqual(sat.stepup_subject(st), " - x2 DEGRADED: consider x1.5")
        self.assertTrue(sat._verdict_head(dict(stepup=st, gate={}, level_last=2.0)).startswith(
            "x2 DEGRADED by your 12/01 rule - consider x1.5 back (10/10 fell short: "))
        self.assertEqual(sat.stepup_status_line(st), st["reason"])
        # the newest one passing again: HOLD, not DEGRADED (an older failure does not decide)
        rows = pd.concat([_x2(1), _week(sat_date=X2_WEEKS[1][0], weekdays=X2_WEEKS[1][1], **trail),
                          _week(sat_date=X2_WEEKS[2][0], weekdays=X2_WEEKS[2][1], **X2_PRO_RATA)], ignore_index=True)
        st = sat.evaluate_stepup(rows, AFTER_X2, "2026-10-18", 1.5, 2.0)
        self.assertEqual(st["status"], "HOLD", st["reason"])
        self.assertIn("of the newest two Saturdays at x2, one passed and one fell short (10/10 fell short", st["reason"])
        self.assertTrue(st["reason"].endswith("10/17 passed (+$581 against +$130 a weekday)): hold x2"), st["reason"])
        self.assertEqual(sat.stepup_subject(st), " - x2 holds, no further step")
        self.assertEqual(sat.stepup_how(st), "")
        # fills over 2c worse alone (the book still beat its weekdays) is short too: G3
        g3 = dict(sat_quiet=dict(ct_h=600_000, rent_usd=900, fills=1_800, mark=-6.5),
                  sat_day=dict(ct_h=590_000, rent_usd=900, fills=4_000, mark=-6.5, hm=1.98))
        rows = pd.concat([_x2(1)] + [_week(sat_date=d, weekdays=wk, **g3) for d, wk in X2_WEEKS[1:]],
                         ignore_index=True)
        st = sat.evaluate_stepup(rows, AFTER_X2, "2026-10-18", 1.5, 2.0)
        self.assertEqual(st["status"], "DEGRADED", st["reason"])
        self.assertEqual([(m["beat"], m["g3_ok"]) for m in st["measured"]], [(True, True), (True, False), (True, False)])
        text = "\n".join(sat.measured_lines(st))
        self.assertIn("*", text)
        self.assertIn("G3 FAIL  -> SHORT", text)

    def test_levels_and_mixed_saturdays(self):
        # a Saturday configured x2 that ran part x1.5, part x2 (1.75) is
        # FLAGGED and not judged -- never re-levelled to x1.75 -- and as the
        # newest x2 Saturday it leaves the watch UNMEASURED
        mixed = dict(sat_quiet=X2_PRO_RATA["sat_quiet"], sat_day=dict(X2_PRO_RATA["sat_day"], hm=1.75))
        rows = pd.concat([_x2(2), _week(sat_date="2026-10-17", weekdays=X2_WEEKS[2][1], **mixed)],
                         ignore_index=True)
        st = sat.evaluate_stepup(rows, AFTER_X2, "2026-10-18", 1.5, 2.0)
        self.assertEqual(st["saturdays"], ["2026-10-03", "2026-10-10"])
        self.assertEqual(st["at_level"], ["2026-10-03", "2026-10-10", "2026-10-17"])
        self.assertEqual(st["unmeasured"], [dict(saturday="2026-10-17", level=2.0,
                                                 why="ran at x1.75, configured x2")])
        self.assertEqual((st["status"], st["since"]), ("UNMEASURED", "2026-10-17"))
        self.assertIn("10/17: ran at x1.75, configured x2", st["reason"])
        self.assertIn("the 2 judged before (10/03-10/10) made +$293 together against x1.5", st["reason"])
        self.assertEqual(sat.stepup_subject(st), " - step-up: not measured since 10/17")
        # within LEVEL_TOL of its level it is judged (x2 logs ~1.98)
        ok = dict(sat_quiet=X2_PRO_RATA["sat_quiet"], sat_day=dict(X2_PRO_RATA["sat_day"], hm=2.14))
        rows = pd.concat([_x2(2), _week(sat_date="2026-10-17", weekdays=X2_WEEKS[2][1], **ok)],
                         ignore_index=True)
        self.assertEqual(sat.evaluate_stepup(rows, AFTER_X2, "2026-10-18", 1.5, 2.0)["status"], "RAISE")
        # at x2.5 the comparison is the x2 Saturdays, and going back means x2
        # (levels as configured: the bot's rules, here handed in)
        x25 = dict(sat_quiet=dict(ct_h=1_000_000, rent_usd=480, fills=3_000, mark=0.7),
                   sat_day=dict(ct_h=985_000, rent_usd=434, fills=6_600, mark=-3.2, hm=2.47))
        rows = pd.concat([_x2(2), _week(sat_date="2026-10-17", weekdays=X2_WEEKS[2][1], **x25)],
                         ignore_index=True)
        levels = {"2026-09-19": 1.5, "2026-10-03": 2.0, "2026-10-10": 2.0, "2026-10-17": 2.5}
        st = sat.evaluate_stepup(rows, AFTER_X2, "2026-10-18", 1.5, 2.5, levels=levels)
        self.assertEqual((st["saturdays"], st["prev_mult"], st["next_mult"]), (["2026-10-17"], 2.0, 3.0))
        self.assertEqual(st["prev_saturdays"], ["2026-10-03", "2026-10-10"])

    def test_levels_are_the_configured_ones(self):
        # the bot's rules: x1 before 9/12, x1.5 from it, the gate's x2 from 10/03
        self.assertEqual([sat.configured_sat_level(d) for d in ("2026-09-05", "2026-09-12", "2026-09-26",
                                                                "2026-10-03", "2026-11-28")],
                         [1.0, 1.5, 1.5, 2.0, 2.0])
        with mock.patch.dict(sat.imm.SAT_GATE_STATE, dict(verdict="FAIL")):
            self.assertEqual(sat.configured_sat_level("2026-11-28"), 1.5)      # a FAIL keeps the base
        with mock.patch.object(sat.imm, "SAT_SIZE_MULT_GATED", 0.0):
            self.assertEqual(sat.configured_sat_level("2026-11-28"), 1.5)      # the restart-level kill

    def test_the_section_renders_in_text_html_and_subject(self):
        st = sat.evaluate_stepup(_x2(), AFTER_X2, "2026-10-18", 1.5, 2.0)
        text = sat.render(_frame(), "2026-10-18", sat.evaluate_gate(_x2(), AFTER_X2, "2026-10-18", 1.5), False, st)
        text.encode("cp1252")
        self.assertIn("== step-up watch: x2 -> x2.5?", text)
        self.assertIn("status: RAISE", text)
        self.assertNotIn("nan", text)
        html = sat.render_html(_frame(), "2026-10-18", None, False, st)
        self.assertIn("Step-up watch: ×2 → ×2.5?", html)
        self.assertIn(">RAISE<", html)
        self.assertIn("IMM_SAT_SIZE_MULT_GATED=2.5", html)
        self.assertNotIn("Step-up watch", sat.render_html(_frame(), "2026-10-18", None, False,
                                                          dict(st, status="OFF")))


class GateVerdictFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "sat_mult_gate.json")
        self.gate = sat.evaluate_gate(_week(), DONE, "2026-09-20", 1.5)

    def test_next_saturday_after(self):
        d = lambda s: datetime.strptime(s, "%Y-%m-%d").date()
        self.assertEqual(sat.next_saturday_after(d("2026-09-28")), d("2026-10-03"))   # Monday
        self.assertEqual(sat.next_saturday_after(d("2026-10-02")), d("2026-10-03"))   # Friday
        self.assertEqual(sat.next_saturday_after(d("2026-09-26")), d("2026-10-03"))   # a Saturday -> the next

    def test_written_once_and_read_back_by_the_bot_format(self):
        monday = _utc(2026, 9, 28, 11, 40)                 # the 07:40 ET run
        self.assertTrue(sat.write_gate_verdict(self.gate, monday, "2026-09-27", 1.5, 2.0, self.path))
        with open(self.path, encoding="utf-8") as f:
            v = json.load(f)
        self.assertEqual((v["verdict"], v["mult"], v["base_mult"], v["effective_from"]),
                         ("PASS", 2.0, 1.5, "2026-10-03"))
        self.assertEqual(v["saturdays"], ["2026-09-19"])
        self.assertTrue(v["checks"])
        # one-shot: the next Monday's run never overwrites; --gate-rewrite does
        fail = dict(self.gate, status="FAIL")
        self.assertFalse(sat.write_gate_verdict(fail, monday, "2026-09-27", 1.5, 2.0, self.path))
        self.assertTrue(sat.write_gate_verdict(fail, monday, "2026-09-27", 1.5, 2.0, self.path, overwrite=True))
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["verdict"], "FAIL")

    def test_pending_and_error_are_never_written(self):
        for status in ("PENDING", "ERROR"):
            self.assertFalse(sat.write_gate_verdict(dict(self.gate, status=status), DONE, "2026-09-20", 1.5, 2.0,
                                                    self.path, overwrite=True))
        self.assertFalse(os.path.exists(self.path))


class GateInputsTests(unittest.TestCase):
    def test_gate_blocks_counts_fills_in_logged_hours_only(self):
        # the parser records hour_mult (q_rows / hm_sum) outside the 0-9 quiet window only
        ser = pd.DataFrame([dict(et_date="2026-09-19", et_hour=h, series="KXTRUMPMENTION", sum_est_usd=240.0,
                                 sum_quoted=50_000.0, n_rows=50, q_rows=(50 if h >= 10 else 0),
                                 hm_sum=(75.0 if h >= 10 else 0.0)) for h in (3, 12)])
        cyc = pd.DataFrame([dict(et_date="2026-09-19", et_hour=h, n_cycles=50) for h in (3, 12)])
        scored = pd.DataFrame([dict(et_date="2026-09-19", et_hour=h, group="long-dated", cnt=10.0, mk_w=-20.0,
                                    mk_n=10.0, settled_cts=0.0, settle_pnl=np.nan) for h in (3, 12, 15)])
        b = sat.gate_blocks(ser, cyc, scored, "2026-09-20").set_index("block")
        self.assertEqual(b.loc["day", "fills"], 10.0)       # the 15:00 fill sits in an unlogged hour
        self.assertEqual(b.loc["quiet", "fills"], 10.0)
        self.assertAlmostEqual(b.loc["day", "ct_h"], 1_000.0)
        self.assertAlmostEqual(b.loc["day", "rent_usd"], 240.0 / 50 / 24)
        self.assertAlmostEqual(b.loc["day", "hm"], 1.5)
        self.assertTrue(np.isnan(b.loc["quiet", "hm"]))     # the parser records hour_mult outside 0-9 only

    def test_mark_falls_back_to_settlement_then_last_mid(self):
        t = 1_789_000_200                                   # on a 10-minute boundary
        mids = {"A": ([t, t + 86400], [40.0, 55.0]),       # 24h mid exists
                "B": ([t], [40.0]),                         # settled, no 24h mid
                "C": ([t, t + 3 * 3600], [40.0, 30.0])}     # unsettled, logged 3h after only
        fills = pd.DataFrame([dict(t=t, et_date="2026-09-19", et_hour=12, ticker=k, series="KXFOO",
                                   eff_side="yes", px=40.0, cnt=1.0) for k in ("A", "B", "C")])
        f = sat.score_fills(fills, mids, {"B": 0.0}).set_index("ticker")     # load_results(): settled NO
        self.assertEqual(f.loc["A", "mo24"], 15.0)
        self.assertEqual(f.loc["A", "mk"], 15.0)
        self.assertTrue(np.isnan(f.loc["B", "mo24"]))
        self.assertEqual(f.loc["B", "mk"], -40.0)           # settled NO: a YES bought at 40 marks to 0
        self.assertTrue(np.isnan(f.loc["C", "mo24"]))
        self.assertEqual(f.loc["C", "mk"], -10.0)           # last logged mid inside the 24h


class DatedQuietWindowTests(unittest.TestCase):
    """Jack 2026-10-02: the quiet hours go 0-9 ET x2 -> 0-8 ET x3 from
    2026-10-05 (IMM_HOUR_SIZE_MULT_NEXT / _FROM, read off the clock by the
    bot). Every block follows its own day's window; hour 9 is day from 10/5."""

    def setUp(self):
        for p in (mock.patch.object(sat.imm, "HOUR_SIZE_MULTS", sat.imm._parse_hour_mults("0-9:2.0")),
                  mock.patch.object(sat.imm, "HOUR_SIZE_MULTS_NEXT", sat.imm._parse_hour_mults("0-8:3.0")),
                  mock.patch.object(sat.imm, "HOUR_SIZE_MULT_FROM", datetime(2026, 10, 5).date())):
            p.start()
            self.addCleanup(p.stop)

    def test_quiet_hours_and_labels_follow_the_day(self):
        self.assertEqual(sat.quiet_hours("2026-10-04"), frozenset(range(10)))
        self.assertEqual(sat.quiet_hours("2026-10-05"), frozenset(range(9)))
        self.assertEqual(sat.block_label("quiet", "2026-10-03"), "0-9 ET")
        self.assertEqual(sat.block_label("day", "2026-10-03"), "10-23 ET")
        self.assertEqual(sat.block_label("quiet", "2026-10-10"), "0-8 ET")
        self.assertEqual(sat.block_label("day", "2026-10-10"), "9-23 ET")
        # nothing boosted configured -> the blocks keep their historical 0-9
        with mock.patch.object(sat.imm, "HOUR_SIZE_MULTS", {}), \
                mock.patch.object(sat.imm, "HOUR_SIZE_MULTS_NEXT", {}):
            self.assertEqual(sat.quiet_hours("2026-10-10"), sat.QUIET_HOURS)

    def test_gate_blocks_put_hour_9_by_its_own_day(self):
        days = ("2026-10-02", "2026-10-05")
        ser = pd.DataFrame([dict(et_date=d, et_hour=h, series="KXTRUMPMENTION", sum_est_usd=240.0,
                                 sum_quoted=50_000.0, n_rows=50, q_rows=0, hm_sum=0.0)
                            for d in days for h in (8, 9, 10)])
        cyc = pd.DataFrame([dict(et_date=d, et_hour=h, n_cycles=50) for d in days for h in (8, 9, 10)])
        b = sat.gate_blocks(ser, cyc, None, "2026-10-06").set_index(["et_date", "block"])
        self.assertEqual(b.loc[("2026-10-02", "quiet"), "hours"], 2)     # 8, 9
        self.assertEqual(b.loc[("2026-10-02", "day"), "hours"], 1)       # 10
        self.assertEqual(b.loc[("2026-10-05", "quiet"), "hours"], 1)     # 8
        self.assertEqual(b.loc[("2026-10-05", "day"), "hours"], 2)       # 9, 10

    def test_family_table_uses_each_days_window(self):
        days = ("2026-10-05", "2026-10-10")
        ser = pd.DataFrame([dict(et_date=d, et_hour=h, series="KXTRUMPMENTION", sum_est_usd=240.0,
                                 sum_quoted=(50_000.0 if h == 8 else 999_000.0), n_rows=50, q_rows=0, hm_sum=0.0)
                            for d in days for h in (8, 9)])
        cyc = pd.DataFrame([dict(et_date=d, et_hour=h, n_cycles=50) for d in days for h in (8, 9)])
        gate = {"rows": [dict(saturday="2026-10-10", block="quiet", anchor_dates=["2026-10-05"])]}
        out = sat.gate_family_table(ser, cyc, None, gate)
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(out[0]["sat"]["ct_h"], 1_000.0)          # 8am only: 9am is day from 10/5
        self.assertAlmostEqual(out[0]["wk"]["ct_h"], 1_000.0)
        # in dollars too (2026-11-30): the Saturday and a weekday, same hours
        self.assertAlmostEqual(out[0]["rent"], 240.0 / 50 / 24)
        self.assertAlmostEqual(out[0]["w_rent"], 240.0 / 50 / 24)
        self.assertAlmostEqual(out[0]["diff"], 0.0)

    def test_evening_hours_sit_out_of_the_saturday_level_read(self):
        # 2026-10-05: ET 18-21 x1.5 on the long-dated book. Its hours would
        # read a x2 Saturday as x2.25 and a weekday as x1.1 -- drop them.
        with mock.patch.object(sat.imm, "EVENING_SIZE_MULTS", {h: 1.5 for h in range(18, 22)}), \
                mock.patch.object(sat.imm, "EVENING_SIZE_MULT_FROM", datetime(2026, 10, 5).date()):
            rows = []
            for d, sat_m in (("2026-10-03", 2.0), ("2026-10-10", 2.0), ("2026-10-07", 1.0)):
                for h, ev in ((12, 1.0), (19, 1.5)):
                    m = sat_m * (ev if d >= "2026-10-05" else 1.0)
                    rows.append(dict(et_date=d, et_hour=h, series="KXTRUMPMENTION", sum_est_usd=240.0,
                                     sum_quoted=50_000.0, n_rows=50, q_rows=50, hm_sum=50 * m))
            ser = pd.DataFrame(rows)
            cyc = pd.DataFrame([dict(et_date=r["et_date"], et_hour=r["et_hour"], n_cycles=50) for r in rows])
            b = sat.gate_blocks(ser, cyc, None, "2026-10-11").set_index(["et_date", "block"])
            self.assertAlmostEqual(b.loc[("2026-10-03", "day"), "hm"], 2.0)    # before 10/5: both hours count
            self.assertAlmostEqual(b.loc[("2026-10-10", "day"), "hm"], 2.0)    # 19:00 (x3) sits out
            self.assertAlmostEqual(b.loc[("2026-10-07", "day"), "hm"], 1.0)    # a weekday reads x1
            self.assertAlmostEqual(b.loc[("2026-10-10", "day"), "ct_h"], 2_000.0)   # contract-hours kept

    def test_ladder_rows_sit_out_of_the_saturday_level_read(self):
        # 2026-10-06: sports ladders / escalators rest a flat x3 every hour,
        # x6 on a x2 Saturday -- they would read the Saturday as ~x4
        rows = []
        for d, sat_m in (("2026-10-10", 2.0), ("2026-10-07", 1.0)):
            for series, fam in (("KXTRUMPMENTION", 1.0), ("KXNFLLADDERREC", 3.0)):
                rows.append(dict(et_date=d, et_hour=12, series=series, sum_est_usd=240.0,
                                 sum_quoted=50_000.0, n_rows=50, q_rows=50, hm_sum=50 * sat_m * fam))
        ser = pd.DataFrame(rows)
        cyc = pd.DataFrame([dict(et_date=d, et_hour=12, n_cycles=50) for d in ("2026-10-10", "2026-10-07")])
        b = sat.gate_blocks(ser, cyc, None, "2026-10-11").set_index(["et_date", "block"])
        self.assertAlmostEqual(b.loc[("2026-10-10", "day"), "hm"], 2.0)
        self.assertAlmostEqual(b.loc[("2026-10-07", "day"), "hm"], 1.0)
        self.assertAlmostEqual(b.loc[("2026-10-10", "day"), "ct_h"], 2_000.0)   # contract-hours kept

    def test_knob_line_states_the_switch(self):
        before = sat._quiet_hours_line("2026-10-04")
        self.assertTrue(before.startswith("0-9 ET x2"), before)
        self.assertIn("from 2026-10-05: 0-8 ET x3", before)
        after = sat._quiet_hours_line("2026-10-11")
        self.assertTrue(after.startswith("0-8 ET x3"), after)
        self.assertIn("since 2026-10-05 (was 0-9 ET x2)", after)


class SettlementTests(unittest.TestCase):
    """Scalar / void settlements (2026-09-29): the NFL ladders / escalators
    settle "scalar" at a fractional value and a void refunds cost; load_results
    kept only yes / no rows, so those fills never counted as settled."""

    def _sink(self, rows):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with open(os.path.join(tmp.name, "settlements_2026-09-28.jsonl"), "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
            f.write("not json\n")
        old = sat.STATUS_DIR
        sat.STATUS_DIR = tmp.name
        self.addCleanup(setattr, sat, "STATUS_DIR", old)

    def test_load_results_reads_scalar_and_void_rows(self):
        self._sink([{"ticker": "Y", "result": "yes", "settle_price_cents": 100.0},
                    {"ticker": "N", "result": "no", "settle_price_cents": 0.0},
                    {"ticker": "S", "result": "scalar", "settle_price_cents": 21.6},
                    {"ticker": "Z", "result": "scalar", "settle_price_cents": 0.0},
                    {"ticker": "V", "result": "void", "settle_price_cents": 37.5},
                    {"ticker": "U", "result": "scalar", "settle_price_cents": None},
                    {"ticker": "M", "result": "manual_offset", "settle_price_cents": None}])
        self.assertEqual(sat.load_results(), {"Y": 100.0, "N": 0.0, "S": 21.6, "Z": 0.0, "V": sat.VOID})

    def test_settle_pnl_per_side_at_the_scalar_value_and_void_at_cost(self):
        t = 1_789_000_200
        fills = pd.DataFrame([dict(t=t, et_date="2026-09-27", et_hour=12, ticker=k, series="KXNFLFFPTSLADDER",
                                   eff_side=s, px=px, cnt=10.0)
                              for k, s, px in (("S", "yes", 16.0), ("S", "no", 84.0), ("V", "no", 60.0),
                                               ("Y", "yes", 30.0), ("O", "yes", 30.0))])
        f = sat.score_fills(fills, {}, {"S": 12.0, "V": sat.VOID, "Y": 100.0})
        pnl = f["settle_pnl"].tolist()
        self.assertAlmostEqual(pnl[0], 10 * (12.0 - 16.0) / 100)      # YES pays the value
        self.assertAlmostEqual(pnl[1], 10 * (88.0 - 84.0) / 100)      # NO pays 100 minus it
        self.assertEqual(pnl[2], 0.0)                                  # void: refunded at cost
        self.assertAlmostEqual(pnl[3], 7.0)                            # yes / no unchanged
        self.assertTrue(np.isnan(pnl[4]))                              # unsettled
        self.assertEqual(f["settled_cts"].tolist(), [10.0, 10.0, 10.0, 10.0, 0.0])
        # no 24h mid logged: the gate's mark falls back to the settlement
        self.assertEqual(f["mk"].tolist()[:4], [-4.0, 4.0, 0.0, 70.0])
        self.assertTrue(np.isnan(f["mk"].tolist()[4]))
        self.assertTrue(f["mo24"].isna().all())


class CycleCacheTests(unittest.TestCase):
    """The per-day parse cache (2026-10-02): it cached the live UTC day too and
    served that partial parse as complete once the day was past, so 9/12,
    9/14, 9/21 and 9/29 read as partial days. Only a complete log is cached
    now, keyed on its size + mtime."""
    DAY = "2026-09-29"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, val in (("STATUS_DIR", tmp.name), ("CACHE_DIR", os.path.join(tmp.name, "sat_tracker_cache")),
                          ("log", lambda msg: None)):
            p = mock.patch.object(sat, name, val)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(sat, "_parse_cycle_file", wraps=sat._parse_cycle_file)
        self.parse = p.start()
        self.addCleanup(p.stop)
        self.path = os.path.join(tmp.name, f"cycle_log_{self.DAY}.csv")
        self.sig_path = os.path.join(sat.CACHE_DIR, f"{self.DAY}_sig.json")

    def _append(self, hours, mtime, minutes=(0, 30)):
        """The bot's rows for UTC `hours` of DAY, one cycle per minute in
        `minutes` (one quoted long-dated market), then the mtime it leaves."""
        fresh = not os.path.exists(self.path)
        with open(self.path, "a", encoding="utf-8") as f:
            if fresh:
                f.write(",".join(sat.COLS) + "\n")
            for h in hours:
                for mi in minutes:
                    r = dict.fromkeys(sat.COLS, "0")
                    r.update(ts=f"{self.DAY}T{h:02d}:{mi:02d}:00Z", ticker="KXTRUMPMENTION-26OCT31-WORD",
                             ext_bid="40", ext_ask="42", est_frac="0.01", pool_per_day="240", quoted="50",
                             hour_mult="1.00")
                    f.write(",".join(r[c] for c in sat.COLS) + "\n")
        os.utime(self.path, (mtime.timestamp(), mtime.timestamp()))

    def _cycles(self, now) -> int:
        """Cycles load_cycle_data sees for DAY when it runs at `now`."""
        _ser, cyc, _mids = sat.load_cycle_data(self.DAY, now=now.timestamp())
        return int(cyc["n_cycles"].sum())

    def test_a_growing_log_is_never_served_from_a_stale_cache(self):
        # the 2026-09-29 03:09Z run: three hours logged so far, so nothing is cached
        self._append(range(3), _utc(2026, 9, 29, 3, 8))
        self.assertEqual(self._cycles(_utc(2026, 9, 29, 3, 9)), 6)
        self.assertFalse(os.path.exists(self.sig_path))
        # ...but the old loader cached exactly that parse, and its triple is still on disk
        for part, df in zip(sat.CACHE_PARTS, sat._parse_cycle_file(self.path)):
            df.to_csv(os.path.join(sat.CACHE_DIR, f"{self.DAY}_{part}.csv"), index=False)
        # the bot logs the rest of the day; the Monday run reads it a week later
        self._append(range(3, 24), _utc(2026, 9, 29, 23, 59))
        self.assertEqual(self._cycles(_utc(2026, 10, 5, 11, 40)), 48)
        self.assertTrue(os.path.exists(self.sig_path))           # the complete log is cached now

    def test_a_cached_log_that_changes_is_parsed_again(self):
        self._append(range(24), _utc(2026, 9, 29, 23, 59))
        monday = _utc(2026, 10, 5, 11, 40)
        self.assertEqual((self._cycles(monday), self._cycles(monday)), (48, 48))
        self.assertEqual(self.parse.call_count, 1)                    # the second run read the cache
        self._append([23], _utc(2026, 10, 2, 9, 0), minutes=(45,))   # e.g. restored from a fuller copy
        self.assertEqual(self._cycles(monday), 49)
        self.assertEqual(self.parse.call_count, 2)

    def test_a_compressed_log_reads_the_same_and_keeps_its_cache(self):
        # R-261124-03: imm_log_retention gzips a log in place once it is 35 days old
        import shutil
        import imm_log_retention as ret
        self._append(range(24), _utc(2026, 9, 29, 23, 59))
        monday = _utc(2026, 11, 5, 11, 40)
        first = sat.load_cycle_data(self.DAY, now=monday.timestamp())     # parsed from the plain log
        cached = sat.load_cycle_data(self.DAY, now=monday.timestamp())
        self.assertEqual(self.parse.call_count, 1)
        self.assertEqual(ret.compress_file(self.path)["action"], "compressed")
        self.assertFalse(os.path.exists(self.path))
        after = sat.load_cycle_data(self.DAY, now=monday.timestamp())
        self.assertEqual(self.parse.call_count, 1)                         # same sig: still the cache
        for a, b in zip(cached[:2], after[:2]):
            pd.testing.assert_frame_equal(a, b)
        self.assertEqual(cached[2], after[2])
        shutil.rmtree(sat.CACHE_DIR)
        cold = sat.load_cycle_data(self.DAY, now=monday.timestamp())       # parses the .gz itself
        self.assertEqual(self.parse.call_count, 2)
        for a, b in zip(first[:2], cold[:2]):
            pd.testing.assert_frame_equal(a, b)
        self.assertEqual(first[2], cold[2])
        self.assertEqual(int(cold[1]["n_cycles"].sum()), 48)

    def test_complete_once_its_day_is_over_and_the_log_has_settled(self):
        end = _utc(2026, 9, 30).timestamp()
        last = {"mtime_ns": int((end - 30) * 1e9)}                    # last write 23:59:30Z
        self.assertFalse(sat._log_complete(self.DAY, last, end + 599))
        self.assertTrue(sat._log_complete(self.DAY, last, end + 600))
        touched = {"mtime_ns": int((end + 300) * 1e9)}                # written to after its day
        self.assertFalse(sat._log_complete(self.DAY, touched, end + 899))
        self.assertTrue(sat._log_complete(self.DAY, touched, end + 901))


class GateRenderTests(unittest.TestCase):
    def setUp(self):
        live_levels(self)
        self.gate = sat.evaluate_gate(_week(), DONE, "2026-09-20", 1.5)

    def test_text_section_is_ascii_and_has_no_nan(self):
        text = sat.render(_frame(), "2026-09-20", self.gate, written=True)
        text.encode("cp1252")
        self.assertIn("== 2x gate", text)
        self.assertIn("status: PASS - verdict WRITTEN this run", text)
        self.assertNotIn("nan", text)
        self.assertIn("Saturday step-up:", text)

    def test_html_section(self):
        html = sat.render_html(_frame(), "2026-09-20", self.gate)
        self.assertIn("2× gate", html)
        self.assertIn("G2 net positive", html)
        self.assertIn("Judged in dollars (D1", html)
        self.assertIn(">PASS<", html)
        # a level with one below it gets the dollars table
        html = sat.render_html(_frame(), "2026-10-18", sat.evaluate_gate(_x2(1), AFTER_X2, "2026-10-18", 1.5))
        self.assertIn("In dollars (D1, modelled)", html)
        self.assertIn("×2 vs ×1.5", html)
        self.assertIn("+$147", html)

    def test_pending_rows_render_a_dash(self):
        g = sat.evaluate_gate(_week(sat_day=dict(ct_h=590_000, rent_usd=260, fills=4_000, mark=float("nan"),
                                                  hm=1.49)).assign(mk_n=lambda d: np.where(d["day_type"] == "Saturday", 0.0, d["mk_n"]),
                                                                   mk_w=lambda d: np.where(d["day_type"] == "Saturday", 0.0, d["mk_w"])),
                              _utc(2026, 9, 20, 12), "2026-09-20", 1.5)
        text = "\n".join(sat.gate_text(g, False))
        self.assertIn("PENDING", text)
        self.assertNotIn("nan", text)


SAT_1128 = "2026-11-28"
WEEK_1128 = ("2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27")
AFTER_1128 = _utc(2026, 11, 30, 12, 40)          # the Monday 07:40 ET run


def _book_frames(sat_hm=None, boosted=("KXBOOSTA", "KXBOOSTB")):
    """Parser-shaped (ser, cyc) for Sat 11/28 and its week, one 12:00 ET hour
    a day, 50 cycles. The x2 series hold 3% of the Saturday's contracts and 47%
    of its 10-23 ET rows; KXDPRESPRIMARY (a wave that runs x1 on Saturdays)
    holds the other 97% / 53% -- the 11/28 noon shape. `sat_hm`: override the
    boosted series' Saturday hour_mult (default x2)."""
    # weekday (quoted rows, contracts, $ rent) per series; on the Saturday the
    # boosted series rest twice the contracts for twice the rent
    spec = {"KXBOOSTA": (50, 1_000.0, 240.0), "KXBOOSTB": (3, 250.0, 60.0), "KXDPRESPRIMARY": (60, 82_000.0, 120.0)}
    rows = []
    for d in (SAT_1128,) + WEEK_1128:
        for s, (q, ct, est) in spec.items():
            up = d == SAT_1128 and s in boosted
            m = (2.0 if sat_hm is None else sat_hm) if up else 1.0
            rows.append(dict(et_date=d, et_hour=12, series=s, sum_est_usd=est * (2 if up else 1),
                             sum_quoted=ct * (2 if up else 1), n_rows=q, q_rows=float(q), hm_sum=q * m))
    cyc = pd.DataFrame([dict(et_date=d, et_hour=12, n_cycles=50) for d in (SAT_1128,) + WEEK_1128])
    return pd.DataFrame(rows), cyc


class BoostedBookTests(unittest.TestCase):
    """Jack 2026-11-30 ("Restyle + fix it"): a Saturday is judged on the
    series that carried its configured size, against the same series on its
    weekdays; its level comes from the bot's rules, not the diluted mean."""

    def setUp(self):
        live_levels(self)
        p = mock.patch.object(sat, "MIN_BOOSTED_SERIES", 2)
        p.start()
        self.addCleanup(p.stop)
        self.ser, self.cyc = _book_frames()

    def test_configured_level_holds_against_a_diluted_mean(self):
        # the old read: the whole group's mean hour_mult, 53% of rows at x1
        legacy = sat.gate_blocks(self.ser, self.cyc, None, "2026-11-29").set_index(["et_date", "block"])
        self.assertAlmostEqual(legacy.loc[(SAT_1128, "day"), "hm"], (100 + 6 + 60) / 113, places=6)   # 1.47: "x1.5"
        books = sat.boosted_books(self.ser, "2026-11-29")
        bk = books[SAT_1128]
        self.assertEqual((bk["level"], bk["series"], bk["measurable"], bk["flag"]),
                         (2.0, ["KXBOOSTA", "KXBOOSTB"], True, ""))
        self.assertAlmostEqual(bk["ran"], 2.0)
        self.assertAlmostEqual(bk["ct_share"], 100 * 2_500 / 84_500, places=6)      # 3%: 97% of contracts ran x1
        self.assertAlmostEqual(bk["row_share"], 100 * 53 / 113, places=6)            # 47%: 53% of rows ran x1
        self.assertEqual(bk["x1_top"][0]["series"], "KXDPRESPRIMARY")
        # its unit: the boosted series alone, on the Saturday and its weekdays
        blocks = sat.gate_blocks(self.ser, self.cyc, None, "2026-11-29", books)
        self.assertEqual(set(blocks["sat"]), {SAT_1128})
        u = blocks.set_index(["et_date", "block"])
        self.assertAlmostEqual(u.loc[(SAT_1128, "day"), "hm"], 2.0)
        self.assertAlmostEqual(u.loc[(SAT_1128, "day"), "ct_h"], 2_500 / 50)          # no x1 contracts
        self.assertAlmostEqual(u.loc[("2026-11-25", "day"), "ct_h"], 1_250 / 50)      # the same series, weekday
        usd = sat.saturday_usd(blocks, SAT_1128)
        self.assertAlmostEqual(usd["rent"], 2 * 300 / 50 / 24)                        # the wave's $120 is out
        self.assertAlmostEqual(usd["w_rent"], 300 / 50 / 24)
        self.assertEqual(usd["n_wk"], 5)
        g = sat.evaluate_gate(blocks, AFTER_1128, "2026-11-29", 1.5, books=books)
        self.assertEqual((g["saturdays"], g["levels"], g["unmeasured"]), ([SAT_1128], {SAT_1128: 2.0}, []))

    def test_x1_fills_leave_both_sides(self):
        books = sat.boosted_books(self.ser, "2026-11-29")
        scored = pd.DataFrame([dict(et_date=d, et_hour=12, group="long-dated", series=s, cnt=10.0, mk_w=-50.0,
                                    mk_n=10.0, settled_cts=0.0, settle_pnl=np.nan)
                               for d in (SAT_1128, "2026-11-25") for s in ("KXBOOSTA", "KXDPRESPRIMARY")])
        u = sat.gate_blocks(self.ser, self.cyc, scored, "2026-11-29", books).set_index(["et_date", "block"])
        self.assertEqual(u.loc[(SAT_1128, "day"), "fills"], 10.0)                    # KXBOOSTA's only
        self.assertEqual(u.loc[("2026-11-25", "day"), "fills"], 10.0)

    def test_not_measured_when_nothing_carried_the_level(self):
        ser, cyc = _book_frames(sat_hm=1.5)                    # configured x2, the bot ran x1.5
        books = sat.boosted_books(ser, "2026-11-29")
        bk = books[SAT_1128]
        self.assertEqual((bk["n_boosted"], bk["measurable"]), (0, False))
        self.assertEqual(bk["why"], "no series carried x2 (ran at x1.5, configured x2)")
        blocks = sat.gate_blocks(ser, cyc, None, "2026-11-29", books)
        self.assertTrue(blocks.empty)
        g = sat.evaluate_gate(blocks, AFTER_1128, "2026-11-29", 1.5, books=books)
        self.assertEqual((g["status"], g["saturdays"]), ("PENDING", []))
        self.assertEqual([u["saturday"] for u in g["unmeasured"]], [SAT_1128])
        st = sat.evaluate_stepup(blocks, AFTER_1128, "2026-11-29", 1.5, 2.0, books=books)
        self.assertEqual((st["status"], st["since"], st["saturdays"]), ("UNMEASURED", SAT_1128, []))
        self.assertIn("1 Saturday at x2 not measured since 11/28", st["reason"])
        self.assertEqual(sat.verdict_words(st, g, 2.0), "step-up: not measured since 11/28")
        # a thin book is not measured either
        with mock.patch.object(sat, "MIN_BOOSTED_SERIES", 10):
            bk = sat.boosted_books(self.ser, "2026-11-29")[SAT_1128]
        self.assertEqual((bk["measurable"], bk["why"]), (False, "only 2 series carried x2 (fewer than 10)"))
        # the report says so instead of a verdict
        rep = sat.build_report(blocks, books, g, st, AFTER_1128, "2026-11-29")
        self.assertEqual(rep["pools"]["last"]["n"], 0)
        self.assertEqual(rep["takeaway"][0][0], "Verdict")
        self.assertIn("not measured since 11/28", rep["takeaway"][0][1])

    def test_subject_names_the_configured_level_and_the_verdict(self):
        books = sat.boosted_books(self.ser, "2026-11-29")
        blocks = sat.gate_blocks(self.ser, self.cyc, None, "2026-11-29", books)
        g = sat.evaluate_gate(blocks, AFTER_1128, "2026-11-29", 1.5, books=books)
        st = sat.evaluate_stepup(blocks, AFTER_1128, "2026-11-29", 1.5, 2.0, books=books)
        rep = sat.build_report(blocks, books, g, st, AFTER_1128, "2026-11-29")
        self.assertEqual(rep["level_last"], 2.0)                # not SAT_SIZE_MULT's 1.5
        subj = sat.email_subject("2026-11-29", rep["level_last"], g, False, st)
        self.assertTrue(subj.startswith("IMM Saturday x2 tracker - through 2026-11-29 - "), subj)
        self.assertEqual(subj, "IMM Saturday x2 tracker - through 2026-11-29 - x2 watch 1/3")
        self.assertEqual(sat.email_subject("2026-11-29", 2.0, dict(status="PASS"), False, dict(status="OFF")),
                         "IMM Saturday x2 tracker - through 2026-11-29 - x2 holds")
        self.assertEqual(sat.email_subject("2026-11-29", 2.0, dict(status="ERROR"), False, st),
                         "IMM Saturday x2 tracker - through 2026-11-29 - 2x gate ERROR")
        hold = dict(st, status="HOLD")
        self.assertEqual(sat.verdict_words(hold, g, 2.0), "x2 holds, no further step")
        with mock.patch.dict(sat.imm.SAT_GATE_STATE, dict(verdict="")):         # no step-up on file
            self.assertEqual(sat.build_report(blocks, books, g, None, AFTER_1128, "2026-11-29")["level_last"], 1.5)

    def test_html_puts_the_verdict_before_the_details(self):
        books = sat.boosted_books(self.ser, "2026-11-29")
        blocks = sat.gate_blocks(self.ser, self.cyc, None, "2026-11-29", books)
        g = sat.evaluate_gate(blocks, AFTER_1128, "2026-11-29", 1.5, books=books)
        st = sat.evaluate_stepup(blocks, AFTER_1128, "2026-11-29", 1.5, 2.0, books=books)
        prev = sat.evaluate_stepup(blocks, AFTER_1128 - timedelta(days=7), "2026-11-22", 1.5, 2.0, books=books)
        rep = sat.build_report(blocks, books, g, st, AFTER_1128, "2026-11-29", prev,
                               ("2026-11-23", "IMM Saturday x1.5 tracker - through 2026-11-22 - x2 DEGRADED: consider x1.5"))
        tk = dict(rep["takeaway"])
        self.assertEqual([lab for lab, _t in rep["takeaway"]], ["Verdict", "Measured", "Since last week"])
        self.assertTrue(tk["Verdict"].startswith("x2 holds"), tk["Verdict"])
        self.assertIn("on the series that carried x2, the 1 Saturday since 11/28 netted", tk["Measured"])
        self.assertIn("Those series were 3% of last Saturday's long-dated contracts", tk["Measured"])
        self.assertIn("11/28 added", tk["Since last week"])
        self.assertIn('last week\'s email said "x2 DEGRADED: consider x1.5" on the old whole-group read',
                      tk["Since last week"])
        html = sat.render_html(_frame(), "2026-11-29", g, False, st, rep)
        order = [f"<b>Verdict: {sat._esc(tk['Verdict'])}</b>", "<b>Measured:</b>", "Since last week:",
                 "The boosted book in dollars", "Step-up watch: ×2 → ×2.5?", "What this can",
                 ">Details<", "Each Saturday, boosted book", "2× gate re-check", "Per day — long-dated",
                 "Column legend"]
        at = [html.find(s) for s in order]
        self.assertNotIn(-1, at, dict(zip(order, at)))
        self.assertEqual(at, sorted(at), dict(zip(order, at)))
        self.assertIsNone(re.search(r"\bnan\b", html, re.I))
        # the summary: last Saturday, Saturday vs its weekdays, the share that carried it
        summary = html[html.find("The boosted book in dollars"):html.find("Step-up watch")]
        self.assertIn("Last Saturday", summary)
        self.assertIn("3% of contracts", summary)
        # the text part: the same order, ASCII
        text = sat.render(_frame(), "2026-11-29", g, False, st, rep)
        text.encode("cp1252")
        t_at = [text.find(s) for s in ("VERDICT: x2 holds", "MEASURED: on the series", "Since last week: ",
                                       "== the boosted book in dollars",
                                       "== step-up watch", "== what this can't see", "DETAILS",
                                       "== each Saturday, boosted book", "== 2x gate", "== per day: LONG-DATED")]
        self.assertNotIn(-1, t_at)
        self.assertEqual(t_at, sorted(t_at))
        self.assertNotIn("nan", text)


def _preview_window():
    """A window shaped like the 2026-11-29 preview: every ET day 9/12-11/29 in
    both groups, the x1.5 Saturdays 9/19 + 9/26 and the x2 ones 10/03-11/28
    (four of them losing to x1.5, so the verdict text is long), books with
    the x1 shares, twelve families and the drivers. Returns render_html's and
    render's inputs."""
    days = pd.date_range("2026-09-12", "2026-11-29").strftime("%Y-%m-%d")
    g = pd.DataFrame([_row(d, grp, sat.day_type(d), False, 50_000 + i, 500.0 + i, 5_000 + i, settled_cts=900,
                           settle_pnl=-30.0 - i, mo24_per_ct=-2.5, mult=1.5 if grp == "long-dated" else 1.0)
                      for i, d in enumerate(days) for grp in sat.GROUPS])
    sats = pd.date_range("2026-09-19", "2026-11-28", freq="7D").strftime("%Y-%m-%d")
    bad = dict(sat_quiet=dict(ct_h=800_000, rent_usd=387, fills=2_400, mark=0.7),
               sat_day=dict(ct_h=787_000, rent_usd=100, fills=5_300, mark=-3.2, hm=1.98))
    frames = []
    for i, s in enumerate(sats):
        d = datetime.strptime(s, "%Y-%m-%d")
        wk = [(d - timedelta(days=k)).strftime("%Y-%m-%d") for k in (5, 4, 3, 2)]
        kw = ({} if s < "2026-10-03" else (bad if i % 3 == 0 else X2_PRO_RATA))
        frames.append(_week(sat_date=s, weekdays=wk, **kw))
    blocks = pd.concat(frames, ignore_index=True)
    x1 = [dict(series=f"KXWAVE{k}PRIMARY", m=1.0, ct_share=10.0, rent_share=3.0) for k in range(6)]
    books = {s: dict(level=sat.configured_sat_level(s), series=["KXA"], n_boosted=250, n_series=330, ran=1.98, flag="",
                     ct_share=5.0, row_share=50.0, rent_share=60.0, x1_rent=100.0, x1_top=x1, measurable=True, why="")
             for s in sats}
    now = _utc(2026, 11, 30, 12, 40)
    gate = sat.evaluate_gate(blocks, now, "2026-11-29", 1.5, books=books)
    fam = lambda k: dict(saturday="2026-11-28", fam=f"KXFAMILY{k}", share=5.0, sat={}, wk={}, rent=150.0, mo=-120.0,
                         net=30.0, w_rent=50.0, w_mo=-20.0, w_net=30.0, diff=0.0)
    gate["families"] = [fam(k) for k in range(12)]
    st = sat.evaluate_stepup(blocks, now, "2026-11-29", 1.5, 2.0, books=books)
    st["drivers"] = {s: [fam(k) for k in range(3)] for s in sats[-3:]}
    prev = sat.evaluate_stepup(blocks, now - timedelta(days=7), "2026-11-22", 1.5, 2.0, books=books)
    rep = sat.build_report(blocks, books, gate, st, now, "2026-11-29", prev,
                           ("2026-11-23", "IMM Saturday x1.5 tracker - through 2026-11-22 - x2 DEGRADED: consider x1.5"))
    return g, gate, st, rep


class HtmlSizeTests(unittest.TestCase):
    """Coordinator 2026-11-30: "Get the HTML body under 100 KB without
    dropping anything above 'Details'" -- Gmail clips at ~102 KB; it was
    ~480 KB. The text part keeps every row."""

    def setUp(self):
        live_levels(self)
        self.g, self.gate, self.st, self.rep = _preview_window()

    def test_the_preview_window_stays_under_100_kb_at_the_spec_limits(self):
        html = sat.render_html(self.g, "2026-11-29", self.gate, False, self.st, self.rep)
        self.assertLess(len(html.encode("utf-8")), sat.HTML_MAX_BYTES)
        self.assertEqual(sat.HTML_MAX_BYTES, 100_000)
        # the spec tier: per day the last 4 weeks (11/02 on), said so
        self.assertIn("2026-11-02", html)
        self.assertNotIn("2026-10-30", html)                       # a Friday: per-day rows only
        self.assertIn("The last 4 weeks (11/02–11/29); every day since 09/12 is in the text part", html)
        # every Saturday in the each-Saturday table (no trim at this tier)
        self.assertNotIn("Each Saturday, boosted book</h4><p", html)
        self.assertIn("2026-09-19", html)
        # per-block rates and checks: the last 4 judged Saturdays, not repeated by the step-up
        self.assertIn("Per-block rates and checks: the last 4 judged Saturdays (11/07-11/28)", html)
        self.assertEqual(html.count("G2 net positive"), 4)
        self.assertIn("the rates and checks the 2× gate re-check above shows for them are not repeated", html)
        # the family table: the top 8 of 12
        self.assertEqual(sum(html.count(f"<td>KXFAMILY{k}</td>") for k in range(12)), 8)
        self.assertNotIn("<td>KXFAMILY8</td>", html)
        # the gate's D1 rows point to the step-up's (the same rows), shown once
        self.assertIn("the step-up watch above shows the same per-Saturday rows", html)
        # nothing above Details is dropped: the verdict, the summary, every D1 row, the drivers
        top = html[:html.find(">Details<")]
        self.assertIn(sat._esc(self.rep["takeaway"][0][1]), top)
        for r in self.st["dollars"]:
            self.assertIn(f">{r['saturday']}<", top)
        self.assertEqual(top.count("KXFAMILY0"), 3)                 # the drivers, three Saturdays

    def test_the_verdict_is_three_short_lines_and_names_the_deciding_saturdays(self):
        # coordinator 2026-11-30: Verdict / Measured / Modelled, then Since
        # last week. Since 2026-12-07 the verdict is Jack's 12/01 rule: the
        # window's three D1 failures (10/10, 10/31, 11/21) decide nothing; the
        # newest two (11/21, 11/28) beat their weekdays with fills within 2c
        self.assertEqual([lab for lab, _t in self.rep["takeaway"]],
                         ["Verdict", "Measured", "Modelled", "Since last week"])
        self.assertEqual(self.st["status"], "RAISE", self.st["reason"])
        self.assertEqual(sum(1 for c in self.st["checks"] if c["ok"] is False and c["check"].startswith("D1")), 3)
        html = sat.render_html(self.g, "2026-11-29", self.gate, False, self.st, self.rep)
        top = html[:html.find(">Details<")]
        self.assertIn("<b>Verdict: x2 holds, and your 12/01 rule says x2.5 is worth trying (RAISE: 11/21 passed "
                      "(+$334 against +$130 a weekday); 11/28 passed (+$581 against +$130 a weekday)).</b><br>"
                      "<b>Measured:</b> on the series that carried x2, the 9 Saturdays since 10/03 netted", top)
        self.assertIn("<br><b>Modelled:</b> D1 (shown, not judged) says the 9 x2 Saturdays made", top)
        self.assertIn(sat._esc(self.st["reason"]), top)               # the status line names the two
        self.assertIn("Your 12/01 rule, newest first", top)
        self.assertIn("decides", top)
        self.assertLess(len(html.encode("utf-8")), sat.HTML_MAX_BYTES)
        text = sat.render(self.g, "2026-11-29", self.gate, False, self.st, self.rep)
        t_top, t_det = text.split("DETAILS", 1)
        for s in ("VERDICT: x2 holds, and your 12/01 rule says x2.5 is worth trying (RAISE: 11/21 passed",
                  "\nMEASURED: on the series", "\nMODELLED: D1 (shown, not judged) says", "\nSince last week: ",
                  "status: RAISE - the newest two Saturdays at x2 both beat their weekdays",
                  "  * 2026-11-28  Sat +$581  weekday +$130  beat  G3 ok  -> pass"):
            self.assertIn(s, t_top)

    def test_modelled_says_when_the_sign_rests_on_the_reference(self):
        st = dict(status="DEGRADED", cur_mult=2.0, prev_mult=1.5, d_net=-1236.0, d_net_mo1=343.0,
                  dollars=[{}] * 9)
        self.assertEqual(sat._modelled_line(dict(stepup=st)),
                         "D1 (shown, not judged) says the 9 x2 Saturdays made -$1,236 together against what x1.5 "
                         "would have; with x1.5 "
                         "fills costing what weekday fills cost it is +$343 - the step's value is not settled.")
        self.assertTrue(sat._modelled_line(dict(stepup=dict(st, d_net_mo1=-80.0))).endswith(
            "it is -$80 - the sign holds either way."))
        self.assertEqual(sat._modelled_line(dict(stepup=dict(st, d_net=None))), "")

    def test_the_text_part_keeps_everything(self):
        text = sat.render(self.g, "2026-11-29", self.gate, False, self.st, self.rep)
        text.encode("cp1252")
        for d in ("2026-09-12", "2026-09-14", "2026-10-30", "2026-11-29"):
            self.assertIn(d, text)
        self.assertEqual(text.count("G2 net positive"), 2 * 11 - 2)  # the gate's 11 + the step-up's 9
        self.assertIn("KXFAMILY11", text)

    def test_a_bigger_window_steps_down_a_tier_and_says_so(self):
        spec = sat._render_html(self.g, "2026-11-29", self.gate, False, self.st, self.rep, *sat.HTML_TIERS[0])
        with mock.patch.object(sat, "HTML_MAX_BYTES", len(spec.encode("utf-8"))):   # the spec no longer fits
            html = sat.render_html(self.g, "2026-11-29", self.gate, False, self.st, self.rep)
        self.assertLess(len(html.encode("utf-8")), len(spec.encode("utf-8")))
        self.assertIn("The last 2 weeks (11/16–11/29); every day since 09/12 is in the text part", html)
        self.assertNotIn("2026-11-15", html)                       # a Sunday: per-day rows only
        self.assertNotIn("Each Saturday, boosted book</h4><p", html)  # 11 Saturdays fit the tier's 12
        # the tightest tier trims the each-Saturday rows too, and says so
        last = sat._render_html(self.g, "2026-11-29", self.gate, False, self.st, self.rep, *sat.HTML_TIERS[-1])
        self.assertIn("The last 8 Saturdays; every Saturday since 09/19 is in the text part", last)
        self.assertIn("The last 7 days (11/23–11/29)", last)


def _whole_file_parse(path):
    """The parse as it was before 2026-12-01 (all 34 columns, one frame): the
    v1 cache entries on disk came from it, so the streamed parse must match."""
    df = pd.read_csv(path, names=sat.COLS, header=None, dtype=str, engine="c", on_bad_lines="skip")
    df = df[df["ts"] != "ts"]
    ts = pd.to_datetime(df["ts"], utc=True, errors="coerce")
    df = df[ts.notna()].copy()
    ts = ts[ts.notna()]
    for c in ("ext_bid", "ext_ask", "est_frac", "pool_per_day", "quoted", "hour_mult"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    et = ts.dt.tz_convert("America/New_York")
    df["et_date"] = et.dt.strftime("%Y-%m-%d")
    df["et_hour"] = et.dt.hour
    df["series"] = df["ticker"].str.split("-").str[0]
    df["quoted"] = df["quoted"].fillna(0.0)
    df["est_usd"] = df["est_frac"].fillna(0.0) * df["pool_per_day"].fillna(0.0)
    q = df[df["quoted"] > 0]
    ser = df.groupby(["et_date", "et_hour", "series"]).agg(
        sum_est_usd=("est_usd", "sum"), sum_quoted=("quoted", "sum"), n_rows=("ts", "size")).reset_index()
    qd = q[~q["et_hour"].between(0, 9)]
    hm = qd.groupby(["et_date", "et_hour", "series"]).agg(
        q_rows=("ts", "size"), hm_sum=("hour_mult", "sum")).reset_index()
    ser = ser.merge(hm, on=["et_date", "et_hour", "series"], how="left").fillna({"q_rows": 0, "hm_sum": 0.0})
    cyc = df.groupby(["et_date", "et_hour"])["ts"].nunique().reset_index(name="n_cycles")
    df["b10"] = (ts.astype("int64") // 10**9 // 600 * 600).values
    df["mid"] = (df["ext_bid"] + df["ext_ask"]) / 2.0
    mids = df.dropna(subset=["mid"]).groupby(["ticker", "b10"])["mid"].mean().reset_index()
    return ser, cyc, mids


class StreamedParseTests(unittest.TestCase):
    """2026-12-01: the parse streams PARSE_COLS in chunks (a 0.9 GB day read
    as one 34-column string frame took ~10 GB on a 16 GB box shared with the
    live bot). Same output as the whole-file parse, so the cache stays v1."""

    def test_chunked_parse_matches_the_whole_file_parse(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "cycle_log_2026-11-28.csv")
        rng = np.random.default_rng(7)
        with open(path, "w", encoding="utf-8") as f:
            f.write(",".join(sat.COLS) + "\n")
            for i in range(400):
                r = dict.fromkeys(sat.COLS, "")
                h, mi = divmod(i * 7, 60)
                r.update(ts=f"2026-11-28T{h % 24:02d}:{mi:02d}:{i % 3 * 10:02d}Z",
                         ticker=["KXDPRESPRIMARY-28-X", "KXBOOSTA-26DEC-Y", "KXEURUSDEVENT-26-Z"][i % 3],
                         ext_bid=str(int(rng.integers(1, 50))), ext_ask=str(int(rng.integers(50, 99))) if i % 11 else "",
                         est_frac=f"{rng.random():.4f}", pool_per_day="240", quoted=str(int(rng.integers(0, 3)) * 50),
                         hour_mult=["1.00", "2.00", ""][i % 3])
                f.write(",".join(r[c] for c in sat.COLS) + "\n")
                if i == 150:
                    f.write(",".join(sat.COLS) + "\n")              # an inline header (schema change)
                if i == 200:
                    f.write("not,a,timestamp\n")                     # a torn row
                if i == 250:                                         # two rows run together: too many fields
                    f.write(",".join(r[c] for c in sat.COLS) + "," + ",".join(r[c] for c in sat.COLS) + "\n")
                if i == 300:                                         # an old 13-column row
                    f.write(",".join(r[c] for c in sat.COLS[:13]) + "\n")
        old = _whole_file_parse(path)
        for chunk in (7, 64, 10**6):
            new = sat._parse_cycle_file(path, chunk_rows=chunk)
            for a, b in zip(old, new):
                pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True),
                                              check_dtype=False, check_exact=False, rtol=1e-9)

    def test_only_the_filled_tickers_mids_are_kept(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, val in (("STATUS_DIR", tmp.name), ("CACHE_DIR", os.path.join(tmp.name, "sat_tracker_cache")),
                          ("log", lambda msg: None)):
            p = mock.patch.object(sat, name, val)
            p.start()
            self.addCleanup(p.stop)
        with open(os.path.join(tmp.name, "cycle_log_2026-09-29.csv"), "w", encoding="utf-8") as f:
            f.write(",".join(sat.COLS) + "\n")
            for tk in ("KXA-1", "KXB-1"):
                r = dict.fromkeys(sat.COLS, "0")
                r.update(ts="2026-09-29T12:00:00Z", ticker=tk, ext_bid="40", ext_ask="42", quoted="5")
                f.write(",".join(r[c] for c in sat.COLS) + "\n")
        now = _utc(2026, 10, 5).timestamp()
        ser, cyc, mids = sat.load_cycle_data("2026-09-29", now=now, tickers={"KXA-1"})
        self.assertEqual(set(mids), {"KXA-1"})
        self.assertEqual(set(ser["series"]), {"KXA", "KXB"})            # the series sums keep every ticker
        _s, _c, every = sat.load_cycle_data("2026-09-29", now=now)       # from the cache: every mid kept there
        self.assertEqual(set(every), {"KXA-1", "KXB-1"})


if __name__ == "__main__":
    unittest.main()
