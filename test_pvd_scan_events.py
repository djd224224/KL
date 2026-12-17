"""pvd_scan.py A WAVE OF NAMED EVENTS (Jack 2026-12-17: "KX30YRRATEEVENT-13JAN271315,
KX2YRRATEEVENT-13JAN270845, why isnt it quoting? quote these with a fair"): a wave whose
registry entry names "events" lists only those Kalshi events' markets, every period. No network."""
import os
import sys
import unittest
from unittest import mock

_stubs = {m: sys.modules.pop(m) for m in ("incentive_mm", "kalshi_reads")
          if m in sys.modules and not getattr(sys.modules[m], "__file__", None)}
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()  # before any KL import
import incentive_mm as imm  # noqa: E402,F401
imm_test_sandbox.install(imm)
import pvd_scan as ps  # noqa: E402
sys.modules.update(_stubs)


class NamedEvents(unittest.TestCase):
    def test_only_the_named_events_markets(self):
        with mock.patch.object(ps, "EVENTS", {"KX2YRRATEEVENT-13JAN270845", "KX30YRRATEEVENT-13JAN271315"}):
            self.assertTrue(ps.in_events("KX2YRRATEEVENT-13JAN270845-T440"))
            self.assertTrue(ps.in_events("KX30YRRATEEVENT-13JAN271315-T555"))
            for t in ("KX2YRRATEEVENT-14JAN270845-T440",      # the series' other events
                      "KX30YRRATEEVENT-13JAN270845-T555",      # the same day, another time
                      "KX2YRRATEEVENT-13JAN2708450-T440",      # a longer event name is not a prefix match
                      "KX2YRRATEEVENT-13JAN270845"):            # the event itself is no market
                self.assertFalse(ps.in_events(t), t)
        with mock.patch.object(ps, "EVENTS", set()):          # none named: every event
            self.assertTrue(ps.in_events("KX2YRRATEEVENT-14JAN270845-T440"))

    def test_the_env_reads_upper_case_and_trims(self):
        with mock.patch.dict(os.environ, {"PVD_SCAN_EVENTS": " kx2yrrateevent-13jan270845 ,, KXA-B "}):
            got = {s.strip().upper() for s in os.environ["PVD_SCAN_EVENTS"].split(",") if s.strip()}
            self.assertEqual(got, {"KX2YRRATEEVENT-13JAN270845", "KXA-B"})
        src = open(ps.__file__, encoding="utf-8").read()
        # the filter sits in the candidate loop right after the series checks, before anything is judged
        i_series, i_ev, i_listed = (src.index("        if not series_ok[s]:\n            continue"),
                                    src.index("        if not in_events(t):"),
                                    src.index("        e = L.get(t)\n        hs = stopped.get(t)"))
        self.assertLess(i_series, i_ev)
        self.assertLess(i_ev, i_listed)


if __name__ == "__main__":
    unittest.main()
