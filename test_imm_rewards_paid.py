#!/usr/bin/env python3
"""imm_rewards_paid: the "Rewards paid against modelled" block of the two morning
emails (Jack 2026-12-28, "Build all": "compare them by finished program period").
Fixed dates and made-up amounts; nothing here reads a file or the clock."""
import unittest
from datetime import date, timedelta

import imm_test_sandbox  # never the live run-logs: every test module installs it
imm_test_sandbox.install()  # before any KL import
import imm_rewards_paid as rp  # noqa: E402


def recent(days=28, to="2026-12-28", paid=110.0, est=100.0, **kw):
    """A `recent` block of flat days; kw replaces keys."""
    ds = [(date.fromisoformat(to) - timedelta(days=i)).isoformat() for i in range(days)][::-1]
    r = {"from": ds[0], "to": to, "days": days, "paid": paid * days, "est": est * days, "n_paid": days, "n_est": days,
         "ratio": round(paid / est, 4), "by_day": {d: {"paid": paid, "est": est, "n_paid": 1, "n_est": 1} for d in ds},
         "series": {"KXA": {"paid": paid * days, "est": est * days, "n_paid": days, "n_est": days}}}
    r.update(kw)
    return r


class BlockTests(unittest.TestCase):
    TODAY = "2026-12-29"

    def test_a_credit_day_is_the_periods_that_ended_the_day_before(self):
        r = recent()
        r["by_day"]["2026-12-28"].update(paid=90.4)
        self.assertEqual(rp.day_rows(r)[0], ("2026-12-27", 90.4, 100.0))
        text = "\n".join(rp.text(r, self.TODAY))
        self.assertIn("Kalshi paid $3,080 for the program periods that ended Mon 11/30 to Sun 12/27; "
                      "the model had $2,800: paid 110% of modelled.", text)
        self.assertRegex(text, r"ended Sun 12/27 +paid +\$90 +modelled +\$100 +-\$10\n")
        self.assertRegex(text, r"7 days +paid +\$750 +modelled +\$700 +\+\$50 +\(107%\)")
        self.assertIn("Credits through Mon 12/28. ", text)
        self.assertEqual(text.count("  ended "), rp.DAYS_SHOWN)       # and no day further back
        text.encode("ascii")

    def test_only_the_totals_get_a_percentage(self):
        page = rp.html(recent(), self.TODAY)
        self.assertIn('<td align="left">Sun 12/27</td><td>$110</td><td>$100</td><td>+$10</td>', page)
        self.assertIn("<td>$770</td><td>$700</td><td>+$70 (110%)</td>", page)
        self.assertIn("<td>$3,080</td><td>$2,800</td><td>+$280 (110%)</td>", page)

    def test_a_day_nothing_was_paid_is_a_row_of_its_own(self):
        r = recent()
        r["by_day"]["2026-12-28"].update(paid=0.0)
        self.assertIn('<td align="left">Sun 12/27</td><td>$0</td><td>$100</td><td>-$100</td>', rp.html(r, self.TODAY))

    def test_the_spread_is_over_whole_weeks(self):
        rows = [("d", 200.0, 100.0)] + [("d", 100.0, 100.0)] * 7       # one day at double
        lo, hi = rp.spread(rows)
        self.assertAlmostEqual(lo, 1.0)
        self.assertAlmostEqual(hi, 8 / 7)
        self.assertIsNone(rp.spread(rows[:7]))                         # one week is no range
        self.assertIsNone(rp.spread([("d", 1.0, 0.0)] * 9))
        self.assertIn("any 7 days in a row came to 110% to 110%", rp.note(recent(), self.TODAY))

    def test_the_series_far_apart_are_named_and_the_near_ones_are_not(self):
        ser = {"KXLOW": (900.0, 1000.0), "KXHIGH": (90.0, 6.0), "KXNEAR": (980.0, 1000.0), "KXSMALL": (1.0, 15.0),
               "KXM1": (150.0, 100.0), "KXM2": (140.0, 100.0), "KXM3": (130.0, 100.0)}
        r = recent(series={k: {"paid": p, "est": e} for k, (p, e) in ser.items()})
        less, more = rp.gaps(r)
        self.assertEqual([x[0] for x in less], ["KXLOW"])              # KXNEAR is 2% off, KXSMALL $14
        self.assertEqual([x[0] for x in more], ["KXHIGH", "KXM1", "KXM2", "KXM3"])
        self.assertEqual(rp.gap_lines(r), [
            "Paid less than modelled over the 28 days: KXLOW $900 against $1,000.",
            "Paid more than modelled over the 28 days: KXHIGH $90 against $6, KXM1 $150 against $100, "
            "KXM2 $140 against $100, and 1 more."])
        self.assertEqual(rp.gap_lines(recent(series={})), [])

    def test_the_fold_keeps_the_totals_and_the_note(self):
        r = recent()
        brief = rp.html(r, self.TODAY, brief=True)
        for words in ("paid 110% of modelled", "The last 7 days: $770 paid of $700 modelled, 110%.", "Credits through"):
            self.assertIn(words, brief)
        self.assertNotIn("<table", brief)
        self.assertNotIn("KXA", brief)
        self.assertLess(len(brief), len(rp.html(r, self.TODAY)))

    def test_a_file_older_than_the_days_prints_its_totals(self):
        r = recent()
        del r["by_day"]
        for body in ("\n".join(rp.text(r, self.TODAY)), rp.html(r, self.TODAY), rp.html(r, self.TODAY, brief=True)):
            self.assertIn("paid 110% of modelled", body)
            for words in ("7 days in a row", "The last 7 days", "<table", "  ended "):
                self.assertNotIn(words, body)

    def test_old_credits_say_how_far_back_they_stop(self):
        self.assertIn("Credits through Mon 12/28.", rp.note(recent(), "2026-12-29"))
        self.assertIn("Credits through Mon 12/28, 3 days back.", rp.note(recent(), "2026-12-31"))

    def test_nothing_to_compare_is_one_line(self):
        for r in (None, {}, recent(ratio=None)):
            self.assertEqual(len(rp.text(r, self.TODAY)), 1)
            self.assertIn("Not read: no paid-against-modelled figures", rp.text(r, self.TODAY)[0])
            self.assertIn("Not read: no paid-against-modelled figures", rp.html(r, self.TODAY))


if __name__ == "__main__":
    unittest.main()
