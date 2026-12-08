"""pvd_scan.py and the far CPI wave (Jack 2026-12-08: "build a CPI fair value and quote far-out CPI markets
(3M+)"): --series matches by PREFIX, so "KXCPI" alone reached KXCPIYOY, KXCPICORE and the core pilot's
KXCPICOREYOY -- series the bot's ".*CPI.*" pattern blocks. Now a pattern-blocked series never lists, except the
far CPI wave's own (incentive_mm.CPI_FAR_SERIES), whose markets list only while the far fair prices them.
No network: the reads are stubbed."""
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

_stubs = {m: sys.modules.pop(m) for m in ("incentive_mm", "kalshi_reads")
          if m in sys.modules and not getattr(sys.modules[m], "__file__", None)}
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs
import incentive_mm as imm  # noqa: E402
imm_test_sandbox.install(imm)
import pvd_scan as ps  # noqa: E402
sys.modules.update(_stubs)

FAR, NEAR = "KXCPI-27NOV-T0.2", "KXCPI-27JAN-T0.2"
BIN = "KXECONSTATCPI-27AUG11-E-0.3"
YOY, PILOT, OTHER = "KXCPIYOY-27NOV-T3.0", "KXCPICOREYOY-26DEC-T2.6", "KXFOO-28-A"


def zs(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


class CpiFarScan(unittest.TestCase):
    def cands(self, priced):
        now = datetime.now(timezone.utc)
        progs = [{"market_ticker": t, "incentive_type": "liquidity", "start_date": zs(now - timedelta(hours=2)),
                  "end_date": zs(now + timedelta(days=4)), "period_reward": 800000,
                  "target_size_fp": "1000.00", "discount_factor_bps": 5000}
                 for t in (FAR, NEAR, BIN, YOY, PILOT, OTHER)]
        got = {}

        def pick(client, cands, L, now_, summary):
            got.update(cands)
            return []
        state = {"mtime": 1.0, "events": {},
                 "markets": {t: {"p": 0.5, "event": t.rsplit("-", 1)[0], "boundary": False,
                                 "ts": time.time()} for t in priced}}
        lines = []
        with mock.patch.object(ps.snp, "fetch_programs_raw", lambda client: progs), \
                mock.patch.object(ps.imm, "_fair_reader_client", lambda: object()), \
                mock.patch.dict(ps.imm._cpi_far_state, state), \
                mock.patch.multiple(ps, SERIES_PREFIXES=("KXCPI", "KXECONSTATCPI", "KXFOO"),
                                    LIST=ps.LIST + ".cpifar-test-absent", HELD_RELIST=False, LEFT_OUT=None,
                                    STOP_CAP=None, SIM_HOURS=0, NEW_SINCE=now - timedelta(days=30),
                                    score_and_pick=pick, pool_clears=lambda t, pr, hrs: True,
                                    news_driven_out=lambda s: False, log=lines.append):
            try:
                ps.scan(False)
            except Exception:  # noqa: BLE001  (what runs after the pick reads files the test doesn't need)
                pass
        return set(got), lines

    def test_only_priced_far_markets_and_unblocked_series_list(self):
        got, lines = self.cands({FAR, BIN})
        self.assertEqual(got, {FAR, BIN, OTHER})
        self.assertTrue(any("blocked in the bot by name pattern: 2 series" in x
                            and "KXCPICOREYOY" in x and "KXCPIYOY" in x for x in lines), lines)
        self.assertTrue(any("far CPI: 1 market(s) not listed" in x for x in lines), lines)

    def test_no_far_fair_lists_no_cpi(self):
        got, _ = self.cands(set())
        self.assertEqual(got, {OTHER})

    def test_kill_switch(self):
        with mock.patch.object(imm, "CPI_FAR_SERIES", ()):
            got, _ = self.cands({FAR, BIN})
        self.assertEqual(got, {OTHER})


if __name__ == "__main__":
    unittest.main()
