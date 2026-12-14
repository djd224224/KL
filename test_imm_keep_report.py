"""Tests for imm_keep_report.py: the IMM breakers' kept sides read directly,
evidence section 3c of the IMM daily review and the change registry's keep
metrics (Jack 2026-12-13: "1, 2, 4"). Every test writes its own files in a
temp dir; nothing reads the live run-logs."""

import json
import os
import shutil
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

import imm_test_sandbox  # noqa: E402  never the live run-logs (2026-12-01)
imm_test_sandbox.install()  # before any KL import (2026-12-04)
import imm_keep_report as kr

DAY = date(2026, 12, 13)
T0, T1 = kr.et_bounds(DAY)
T = T0 + 10 * 3600.0                      # a trip at 15:00Z
HDR = "ts,ticker,ext_bid,ext_ask,yes_depth,no_depth,target,est_frac,pool_per_day,own_bid_ct,own_ask_ct"


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000000+00:00")


def fam(t: str) -> str:
    return "Fam " + t.split("-")[0]


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.rows = {"sweep": [], "tape": []}
        self.fills = []
        self.cycle = []
        self.excl = {"KXE-1": False}

    def trip(self, kind="tape", ts=T, ticker="KXE-1-A", hit="bid", kept=None, **kw):
        r = {"ev": "trip", "ts": ts, "mode": "on", "event": "KXE-1", "ticker": ticker,
             "hold_s": 60.0 if kind == "tape" else 600.0, "pull": [[ticker, "p-" + str(ts), hit, 40.0, 10.0]],
             "keep": {"side": "ask" if hit == "bid" else "bid", "markets": "all"},
             "kept": kept if kept is not None else [["KXE-1-A", "k1", "ask", 45.0, 20.0],
                                                     ["KXE-1-B", "k2", "ask", 55.0, 10.0]]}
        r["hits" if kind == "tape" else "side"] = hit
        if kind == "tape":
            r["ab"] = "pause"
        r.update(kw)
        self.rows[kind].append(r)
        return r

    def write(self):
        for kind, rows in self.rows.items():
            with open(os.path.join(self.d, f"ws_{kind}_2026-12-13.jsonl"), "w") as f:
                for r in rows:
                    f.write(json.dumps(r) + "\n")
        with open(os.path.join(self.d, "fills_2026-12-13.jsonl"), "w") as f:
            for r in self.fills:
                f.write(json.dumps(r) + "\n")
        with open(os.path.join(self.d, "cycle_log_2026-12-13.csv"), "w") as f:
            f.write(HDR + "\n")
            for ts, t, b, a in sorted(self.cycle):
                f.write(f"{iso(ts)},{t},{b},{a},1000,1000,100,0.5,86.4,100,100\n")
        with open(os.path.join(self.d, "event_exclusive.json"), "w") as f:
            json.dump({"events": {k: {"x": v, "at": 0} for k, v in self.excl.items()}}, f)

    def standard(self):
        """One tape trip keeping two asks; k1 filled 20 at 45c 10 s on, the mid
        42c 5 min on and 49c 4 h on."""
        self.trip()
        self.fills.append({"ts": T + 10, "order_id": "k1", "ticker": "KXE-1-A",
                           "our_book_side": "ask", "our_price_cents": 45, "count": 20.0})
        self.cycle += [(T - 60, "KXE-1-A", 40, 46), (T - 60, "KXE-1-B", 50, 56),
                       (T + 320, "KXE-1-A", 40, 44), (T + 4 * 3600 + 20, "KXE-1-A", 48, 50)]


class DayReportTests(Base):
    def test_fills_marks_rewards_and_slices(self):
        self.standard()
        self.write()
        r = kr.day_report(DAY, self.d, fam, now=T1 + 6 * 3600)
        tt = r["total"]
        # rewards: 86.4/day x 0.5 x half our score (our ask share 0.1 of 0.2), 164 s each, two markets
        self.assertAlmostEqual(tt["rew"], 2 * 86.4 * 0.5 * 0.5 * 164 / 86400, places=2)
        self.assertEqual((tt["windows"], tt["filled"], tt["ct"]), (2, 1, 20))
        self.assertAlmostEqual(tt["p5"], 0.60)               # sold YES at 45, mid 42
        self.assertAlmostEqual(tt["p4"], -0.80)              # mid 49 four hours on
        self.assertAlmostEqual(tt["pnow"], -0.80)
        self.assertAlmostEqual(tt["net"], round(tt["rew"] - 0.80, 2))
        self.assertEqual(sorted(r["slices"]), ["tape / hit market / not exclusive",
                                               "tape / other markets / not exclusive"])
        self.assertEqual((r["trips"], r["kept_orders"], r["takes"], r["final"]),
                         ({"tape": 1}, 2, 0, True))
        self.assertEqual(list(r["families"]), ["Fam KXE"])
        self.assertEqual(r["metrics"]["keep"]["net"], tt["net"])
        self.assertEqual(r["metrics"]["keep:sweep-other"]["windows"], 0)

    def test_not_final_before_the_4h_marks(self):
        self.standard()
        self.write()
        self.assertFalse(kr.day_report(DAY, self.d, fam, now=T1 + 3600)["final"])

    def test_a_take_ends_the_windows_rewards(self):
        self.standard()
        self.rows["tape"].append({"ev": "keep_taken", "ts": T + 40, "event": "KXE-1",
                                  "pull": [["KXE-1-B", "k2", "ask", 55.0, 10.0]]})
        self.write()
        r = kr.day_report(DAY, self.d, fam, now=T1 + 6 * 3600)
        self.assertEqual((r["takes"], r["taken_orders"]), (1, 1))
        rate = 86.4 * 0.5 * 0.5 / 86400
        self.assertAlmostEqual(r["slices"]["tape / other markets / not exclusive"]["rew"], round(40 * rate, 2))

    def test_a_burst_or_sweep_that_pulls_a_kept_order_is_a_take(self):
        self.standard()
        self.trip(kind="sweep", ts=T + 20, hit="ask", kept=[], took_hit=True)   # no keep, pulls k2
        self.rows["sweep"][-1]["pull"] = [["KXE-1-B", "k2", "ask", 55.0, 10.0]]
        self.rows["tape"].append({"ev": "trip", "ts": T + 300, "mode": "inside", "event": "KXE-1",
                                  "pull": [["KXE-1-A", "k1", "ask", 45.0, 20.0]]})   # after the hold
        self.write()
        r = kr.day_report(DAY, self.d, fam, now=T1 + 6 * 3600)
        self.assertEqual((r["takes"], r["taken_orders"]), (1, 1))

    def test_overlapping_trips_count_a_market_side_once(self):
        self.standard()
        self.trip(ts=T + 30)
        self.write()
        r = kr.day_report(DAY, self.d, fam, now=T1 + 6 * 3600)
        self.assertEqual(r["total"]["windows"], 4)
        self.assertAlmostEqual(r["total"]["kept_h"], round((2 * 164 + 2 * 30) / 3600, 2), places=2)

    def test_slices_by_kind_market_and_flag(self):
        self.excl = {"KXE-1": True}
        self.trip(kind="sweep", hit="bid", kept=[["KXE-1-B", "k3", "ask", 55.0, 10.0]])
        self.trip(ts=T + 1000, ticker="KXE-1-B", hit="bid",
                  kept=[["KXE-1-B", "k4", "ask", 55.0, 10.0]], event="KXE-2")
        self.write()
        r = kr.day_report(DAY, self.d, fam, now=T1 + 6 * 3600)
        self.assertEqual(sorted(r["slices"]), ["sweep / other markets / exclusive",
                                               "tape / hit market / unread"])
        self.assertEqual(r["metrics"]["keep:sweep-other"]["windows"], 1)
        self.assertTrue(kr.in_metric("keep:sweep-other", "sweep / other markets / not exclusive"))
        self.assertFalse(kr.in_metric("keep:sweep-other", "sweep / hit market / not exclusive"))

    def test_only_live_pause_trips_with_kept_orders_count(self):
        self.trip(mode="dry")
        self.trip(ab="control")
        self.trip(kept=[])
        self.trip(ts=T0 - 7200)                               # the day before
        self.write()
        r = kr.day_report(DAY, self.d, fam, now=T1 + 6 * 3600)
        self.assertEqual((r["kept_orders"], r["total"]["windows"]), (0, 0))


class CacheAndStatsTests(Base):
    def test_days_are_cached_final_days_reused_and_the_budget_holds(self):
        self.standard()
        self.write()
        days = [DAY - timedelta(days=i) for i in range(3)]
        got = kr.days_of(self.d, days, fam, budget=0, force=DAY)
        self.assertEqual(got[DAY.isoformat()]["kept_orders"], 2)
        for d in days[1:]:                    # no keeps: an empty report, no budget spent
            self.assertEqual(got[d.isoformat()]["kept_orders"], 0)
        self.assertTrue(os.path.exists(kr.cache_path(self.d, DAY)))
        v = kr.daily_values(self.d, days, "keep")
        self.assertEqual(v[DAY.isoformat()]["net"], got[DAY.isoformat()]["metrics"]["keep"]["net"])
        self.assertIsNone(kr.daily_values(self.d, [DAY + timedelta(days=5)], "keep")
                          [(DAY + timedelta(days=5)).isoformat()])

    def test_a_day_over_budget_keeps_its_cached_report(self):
        self.standard()
        self.write()
        old = {"day": DAY.isoformat(), "final": False, "kept_orders": 9, "metrics": {}}
        kr.save_day(self.d, old)
        got = kr.days_of(self.d, [DAY], fam, budget=0)
        self.assertEqual(got[DAY.isoformat()]["kept_orders"], 9)
        got = kr.days_of(self.d, [DAY], fam, budget=1)
        self.assertEqual(got[DAY.isoformat()]["kept_orders"], 2)

    def test_stats(self):
        self.assertEqual(kr.sign_flip_p([1.0, 2.0, 3.0]), 0.25)
        self.assertIsNone(kr.sign_flip_p([1.0]))
        self.assertIsNone(kr.mde1([1.0, 1.0]))
        self.assertAlmostEqual(kr.mde1([1.0, 3.0]), round(2.8 * 2 ** 0.5 / 2 ** 0.5, 2))
        self.assertEqual(kr.t1([1.0, 3.0]), 2.0)

    def test_run_and_render(self):
        self.standard()
        self.write()
        d = kr.run(DAY, self.d, fam, days=2)
        self.assertEqual(d["trail"]["keep"]["days"], 1)
        out = []
        kr.render(d, out.append)
        md = "\n".join(out)
        self.assertIn("## 3c. Kept sides of the breakers", md)
        self.assertIn("| tape / other markets / not exclusive |", md)
        out = []
        kr.render({}, out.append)
        self.assertIn("No report for the review day", "\n".join(out))


if __name__ == "__main__":
    unittest.main()
