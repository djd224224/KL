"""pvd_scan.py OFFS END AT THE RELIGHT (Jack 2026-12-04, on 46 KXDPRESPRIMARY markets relit at the
12/04 05:00Z renewal still off by an old 0 in the 2028 wave's multiples file: "i thought every new
wave is fresh", then "Yes, do both"): a 0 ends when its market is listed for a new period, unless
the wave keeps it off. No network."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

_stubs = {m: sys.modules.pop(m) for m in ("incentive_mm", "kalshi_reads")
          if m in sys.modules and not getattr(sys.modules[m], "__file__", None)}
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import incentive_mm as imm  # noqa: E402,F401
imm_test_sandbox.install(imm)
import pvd_scan as ps  # noqa: E402
sys.modules.update(_stubs)


def _x(t, ext=False, mult=1.0, sized=None):
    return {"t": t, "ext": ext, "relit": not ext, "mult": mult, "sized": sized}


class OffsEnd(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="offs_end_")
        self.f = os.path.join(self.d, "size_mult_wt.json")
        with open(self.f, "w", encoding="utf-8") as fh:
            json.dump({"KXFOO-28HI-JTAL": 0, "KXFOO-28AK-MKEL": 0.0, "KXFOO-28CA-KHAR": 2.5,
                       "KXFOO-28IA-EXT": 0, "KXFOO-28NV-KEEP": 0, "KXBAR-28TX-ANY": 0,
                       "KXFOO-28ZZ-UNLISTED": 0}, fh)
        self.p = mock.patch.multiple(ps, OFFS_END=True, OFFS_FILE=self.f, MULT_FILE=self.f,
                                     KEEP_OFF={"KXFOO-28NV-KEEP", "KXBAR"}, log=lambda *a, **k: None)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def _file(self):
        with open(self.f, encoding="utf-8") as fh:
            return {k: float(v) for k, v in json.load(fh).items()}

    def test_a_relit_or_new_market_at_0_starts_afresh_unless_kept_off(self):
        taken = [_x("KXFOO-28HI-JTAL"), _x("KXFOO-28AK-MKEL"), _x("KXFOO-28CA-KHAR"),
                 _x("KXFOO-28IA-EXT", ext=True),               # same program past its stop: not a relight
                 _x("KXFOO-28NV-KEEP"), _x("KXBAR-28TX-ANY"),  # kept off: by ticker, by series
                 _x("KXFOO-28NEW-X")]                          # not in the file
        end, kept = ps.offs_ending(taken)
        self.assertEqual(sorted(end), ["KXFOO-28AK-MKEL", "KXFOO-28HI-JTAL"])
        self.assertEqual(sorted(kept), ["KXBAR-28TX-ANY", "KXFOO-28NV-KEEP"])
        self.assertEqual(ps.end_offs(end, kept), 2)
        f = self._file()
        self.assertNotIn("KXFOO-28HI-JTAL", f)
        self.assertNotIn("KXFOO-28AK-MKEL", f)
        self.assertEqual({k: f[k] for k in ("KXFOO-28CA-KHAR", "KXFOO-28IA-EXT", "KXFOO-28NV-KEEP",
                                            "KXBAR-28TX-ANY", "KXFOO-28ZZ-UNLISTED")},
                         {"KXFOO-28CA-KHAR": 2.5, "KXFOO-28IA-EXT": 0.0, "KXFOO-28NV-KEEP": 0.0,
                          "KXBAR-28TX-ANY": 0.0, "KXFOO-28ZZ-UNLISTED": 0.0})   # a market not relisted keeps it

    def test_an_ended_off_is_then_sized_up_to_the_bar_like_any_x1_market(self):
        taken = [_x("KXFOO-28HI-JTAL", mult=2.25, sized=(6750, 0))]
        self.assertEqual(ps.write_multiples(taken), 0)          # before: never lifts an off
        self.assertEqual(self._file()["KXFOO-28HI-JTAL"], 0.0)
        end, _kept = ps.offs_ending(taken)
        ps.end_offs(end)
        self.assertEqual(ps.write_multiples(taken), 1)
        self.assertEqual(self._file()["KXFOO-28HI-JTAL"], 2.25)

    def test_a_0_written_since_the_read_stays(self):
        end, _ = ps.offs_ending([_x("KXFOO-28HI-JTAL")])
        with open(self.f, "w", encoding="utf-8") as fh:
            json.dump({"KXFOO-28HI-JTAL": 1.5}, fh)                # a by-hand change in between
        self.assertEqual(ps.end_offs(end), 0)
        self.assertEqual(self._file(), {"KXFOO-28HI-JTAL": 1.5})

    def test_the_relit_entry_drops_the_old_0_sides_only_when_its_off_ended(self):
        old = {"size": 200, "bid_size": 0, "ask_size": 0}
        self.assertEqual(ps.carried_off_sides(old, ended=True), [])
        self.assertEqual(ps.carried_off_sides(old, ended=False), ["bid_size", "ask_size"])
        self.assertEqual(ps.carried_off_sides({"bid_size": 1, "ask_size": 300}, ended=False), ["bid_size"])

    def test_off_switch_and_no_file(self):
        with mock.patch.object(ps, "OFFS_END", False):
            self.assertEqual(ps.offs_ending([_x("KXFOO-28HI-JTAL")]), ([], []))
        with mock.patch.multiple(ps, OFFS_FILE=None, MULT_FILE=None):
            self.assertEqual(ps.offs_ending([_x("KXFOO-28HI-JTAL")]), ([], []))
            self.assertEqual(ps.end_offs(["KXFOO-28HI-JTAL"]), 0)


if __name__ == "__main__":
    unittest.main()
