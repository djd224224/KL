"""NO POST-VOTE QUOTING (Jack 2026-12-12: "Yes fix it. no more post-vote quoting"): pvd_scan's
election mode -- no --series, no --no-vote-check, the "KL pvd-scan" task -- lists nothing and
exits before it reads a program; a wave's scan (--no-vote-check) runs as before;
PVD_SCAN_POST_VOTE=1 restores the election mode. No network."""
import sys
import unittest
from unittest import mock

# test_pvd_waves puts stand-ins for incentive_mm / kalshi_reads in sys.modules: import
# the real ones here, and put the stand-ins back after (as test_pvd_scan_tiers does)
_stubs = {m: sys.modules.pop(m) for m in ("incentive_mm", "kalshi_reads")
          if m in sys.modules and not getattr(sys.modules[m], "__file__", None)}
import imm_test_sandbox  # noqa: E402  never the live run-logs
imm_test_sandbox.install()  # before any KL import
import pvd_scan as ps  # noqa: E402
sys.modules.update(_stubs)


class PostVoteOff(unittest.TestCase):
    def setUp(self):
        self._vc, self._pv = ps.VOTE_CHECK, ps.POST_VOTE
        self.addCleanup(self._restore)

    def _restore(self):
        ps.VOTE_CHECK, ps.POST_VOTE = self._vc, self._pv

    def _main(self, argv):
        """main() with `argv`; (its return, whether it reached the scan)."""
        with mock.patch.object(sys, "argv", ["pvd_scan.py"] + argv), \
                mock.patch.object(ps, "scan", return_value=7) as sc, \
                mock.patch.object(ps, "log"), \
                mock.patch.object(ps.os.path, "exists", return_value=False), \
                mock.patch.object(ps, "open", mock.mock_open(), create=True), \
                mock.patch.object(ps.os, "remove"):
            rc = ps.main()
        return rc, sc.called

    def test_the_default_is_off(self):
        self.assertFalse(ps.POST_VOTE)

    def test_the_election_mode_lists_nothing(self):
        ps.POST_VOTE = False
        self.assertEqual(self._main(["--write"]), (0, False))
        self.assertEqual(self._main([]), (0, False))                       # a dry run too
        self.assertEqual(self._main(["--series", "KXFOO", "--write"]), (0, False))   # vote check on

    def test_a_waves_scan_runs(self):
        ps.POST_VOTE = False
        self.assertEqual(self._main(["--series", "KXFOO", "--no-vote-check", "--write"]), (7, True))

    def test_the_switch_restores_the_election_mode(self):
        ps.POST_VOTE = True
        self.assertEqual(self._main(["--write"]), (7, True))


if __name__ == "__main__":
    unittest.main()
