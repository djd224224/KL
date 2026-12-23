"""pvd_scan.py A WAVE OF NAMED EVENTS (Jack 2026-12-17: "KX30YRRATEEVENT-13JAN271315,
KX2YRRATEEVENT-13JAN270845, why isnt it quoting? quote these with a fair"): a wave whose
registry entry names "events" lists only those Kalshi events' markets, every period. No network."""
import os
import sys
import unittest
from datetime import datetime, timezone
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


class AnotherWavesSeries(unittest.TestCase):
    """2026-12-22: KXPRESSTATE (w1111-elec2028) is a prefix of KXPRESSTATEPERSON, its own wave."""

    def test_a_longer_name_another_wave_lists_is_not_taken(self):
        pref = ("KXDPRESPRIMARY", "KXPRESSTATE")
        with mock.patch.object(ps, "OTHER_SERIES", frozenset({"KXPRESSTATEPERSON"})):
            self.assertTrue(ps.by_prefix("KXPRESSTATE", pref))
            self.assertFalse(ps.by_prefix("KXPRESSTATEPERSON", pref))
            self.assertTrue(ps.by_prefix("KXPRESSTATEPERSON2", pref))     # by exact name only
            self.assertFalse(ps.by_prefix("KXSENATENOM", pref))
        with mock.patch.object(ps, "OTHER_SERIES", frozenset()):          # none named: by prefix, as before
            self.assertTrue(ps.by_prefix("KXPRESSTATEPERSON", pref))

    def test_its_live_entries_are_not_charged_to_this_wave(self):
        now = datetime(2026, 12, 23, 21, 0, tzinfo=timezone.utc)
        e = {"added": "scan 2026-12-23T20:15Z (new)", "stop": "2026-12-27T05:00:00Z", "coll_usd": 100}
        L = {"KXPRESSTATE-WI-28-D": dict(e), "KXPRESSTATEPERSON-WI-28-JOSS": dict(e, coll_usd=700)}
        with mock.patch.object(ps, "OWN_SERIES", ("KXPRESSTATE",)), mock.patch.object(ps, "market_cap_of", lambda t: 0):
            with mock.patch.object(ps, "OTHER_SERIES", frozenset({"KXPRESSTATEPERSON"})):
                self.assertEqual(ps.own_live_collateral(L, now, {}), 100)
            with mock.patch.object(ps, "OTHER_SERIES", frozenset()):
                self.assertEqual(ps.own_live_collateral(L, now, {}), 800)

    def test_the_candidate_loop_reads_it(self):
        src = open(ps.__file__, encoding="utf-8").read()
        self.assertIn("member = (by_prefix(s, SERIES_PREFIXES) if SERIES_PREFIXES", src)
        self.assertNotIn("s.startswith(x) for x in SERIES_PREFIXES", src)


if __name__ == "__main__":
    unittest.main()
