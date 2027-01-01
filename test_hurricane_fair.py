"""Tests for hurricane_fair.py (the far-out Florida / Texas / Carolinas hurricane base rates).
No network: the table is static."""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()
import unittest

import hurricane_fair as hf

TICKERS = (
    [f"KXHURRLANDFL-31DEC27-C{c}" for c in (1, 2, 3)]
    + [f"KXHURRLANDTX-31DEC27-C{c}" for c in (1, 2)]
    + [f"KXHURRLAND{s}-{w}-C{c}" for s in ("NC", "SC")
       for w in ("01AUG27-30SEP27", "01SEP27-31OCT27") for c in (1, 3)]
    + [f"KXHURCROSS{z}-31DEC27-C{c}" for z in ("FLPN", "SWFL", "SEFL", "TPA") for c in (1, 2, 3)]
    + [f"KXHURCROSSJAX-31DEC27-C{c}" for c in (1, 2)] + ["KXHURCROSSORL-31DEC27-C1"])


class TestTable(unittest.TestCase):
    def test_every_2027_market_is_priced_and_its_band_holds_its_mean(self):
        self.assertEqual(len(TICKERS), 28)
        for t in TICKERS:
            lo, mid, hi = hf.band(t)
            self.assertLessEqual(lo, mid, t)
            self.assertLessEqual(mid, hi, t)
            self.assertGreaterEqual(hi, hf.MIN_ASK_C, t)

    def test_a_stronger_storm_is_never_likelier(self):
        for key, cats in hf.RATES.items():
            for a, b in ((1, 2), (2, 3)):
                for x, y in zip(cats[a], cats[b]):
                    self.assertGreaterEqual(x, y, key)

    def test_the_florida_numbers(self):
        self.assertEqual(hf.band("KXHURRLANDFL-31DEC27-C1")[::2], (33.9, 40.6))
        self.assertAlmostEqual(hf.band("KXHURRLANDFL-31DEC27-C1")[1], 36.67, places=2)
        # both Carolinas windows are priced apart
        self.assertNotEqual(hf.band("KXHURRLANDNC-01AUG27-30SEP27-C1"),
                            hf.band("KXHURRLANDNC-01SEP27-31OCT27-C1"))

    def test_what_the_table_does_not_hold_has_no_fair(self):
        for t in ("KXHURCROSSMEX-31DEC27-C1-YES",      # Mexico
                  "KXHURRLANDFL-31DEC27-C4",           # a category off the table
                  "KXHURRLANDFL-30NOV27-C1",           # another window
                  "KXHURRLANDFL-01AUG27-30SEP27-C1",   # Florida by season
                  "KXHURRLANDNC-31DEC27-C1",           # a Carolina by year
                  "KXHURRLANDNC-01AUG27-30SEP28-C1",   # two years
                  "KXHURRLANDFL-31DEC27", "KXHURRLANDFL", "", None):
            self.assertIsNone(hf.band(t), t)


if __name__ == "__main__":
    unittest.main()
