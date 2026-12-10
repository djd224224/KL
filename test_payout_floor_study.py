"""payout_floor_study: the floored-away accrual from the recon's calibration, and the markets
the last FULL selection refresh held out as payout_floor; --cost: the market-period split,
the fills' attribution and valuation, the summaries, the held-out pool and the bar replay.
Temp files only."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import csv
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import payout_floor_study as pfs

CALIB = {"settled_cutoff": "2026-12-06T05:00:00Z",
         "post_amendment": {"cutover": "2026-08-01T19:13", "events": 3, "realization_factor": 1.07,
                            "series": {"KXRT": {"est": 10.0, "est_floor": 6.5, "n": 2},
                                       "KXA": {"est": 5.0, "est_floor": 5.0, "n": 1}}}}


def row(ts, ticker, decision, series="KXGRAMMY", rate=0.5, proj=0.8):
    return {"ts": ts, "ticker": ticker, "decision": decision, "series": series,
            "est_dollars_per_day": rate, "projected_total": proj}


class Study(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pfs-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_floored_away(self):
        fa = pfs.floored_away(CALIB)
        self.assertEqual((fa["est"], fa["est_floor"], fa["floored_away"], fa["share"]), (15.0, 11.5, 3.5, 0.2333))
        self.assertEqual((fa["days"], fa["per_day"]), (126.4, 0.03))        # 08-01 19:13 -> 12-06 05:00
        self.assertEqual(fa["top"], [{"series": "KXRT", "floored_away": 3.5, "events": 2}])

    def test_last_full_refresh_held_out(self):
        p = os.path.join(self.tmp, "selection_snapshot_2026-12-10.jsonl")
        full = [row("2026-12-10T17:00:00Z", f"KXG-{i}", "payout_floor" if i < 3 else "selected") for i in range(1000)]
        full.append(row("2026-12-10T17:00:00Z", "KXP-1", "payout_floor", series="KXPERF", rate=2.0, proj=0.05))
        partial = [row("2026-12-10T17:30:00Z", "KXG-1", "payout_floor")]        # a partial pass: skipped
        with open(p, "w", encoding="utf-8") as f:
            for r in full + partial:
                f.write(json.dumps(r) + "\n")
            f.write("not json\n")
        with mock.patch.object(pfs, "MIN_REFRESH_ROWS", 1000):
            s = pfs.study(self.tmp)
        ho = s["held_out"]
        self.assertEqual((ho["ts"], ho["markets"], ho["est_per_day"], ho["projected_total"]),
                         ("2026-12-10T17:00:00Z", 4, 3.5, 2.45))
        self.assertEqual(ho["projected_bands"], {"$0.50-1.10": 3, "under $0.10": 1})
        self.assertEqual([t["series"] for t in ho["top"]], ["KXPERF", "KXGRAMMY"])
        self.assertIn("error", s["floored_away"])                    # no calibration file here
        self.assertIn("Held out as payout_floor at the 2026-12-10T17:00:00Z refresh: 4 markets", pfs.render(s))


DAY = 86400.0


def prow(s, fam, start, acc, hrs=24.0, fills=0, pnl=0.0, wave=False, cts=0.0):
    return {"t": f"{s}-1", "s": s, "fam": fam, "wave": wave, "start": start, "end": start + DAY, "acc": acc,
            "hrs": hrs, "fills": fills, "cts": cts, "pnl": pnl, "unval_cts": 0.0}


def snap_line(ts, ticker, decision, est=0.0, sched=0.0, proj=0.0):
    return json.dumps({"ts": ts, "ticker": ticker, "series": ticker.split("-")[0], "event_ticker": ticker[:-2],
                       "decision": decision, "est_dollars_per_day": est, "floor_dollars_per_day": sched,
                       "projected_total": proj}) + "\n"


class CostPieces(unittest.TestCase):
    def test_cost_band(self):
        self.assertEqual([pfs.cost_band(a) for a in (0, -1, 0.05, 0.10, 0.2499, 0.25, 0.9, 1.0999, 1.10, 4.99, 5.0, 50)],
                         ["0", "0", "<0.10", "0.10-0.25", "0.10-0.25", "0.25-0.50", "0.90-1.10", "0.90-1.10",
                          "1.10-2", "2-5", "5+", "5+"])

    def test_split_hours_by_overlap(self):
        bounds = [(0.0, 5400.0), (5400.0, 18000.0)]               # 00:00-01:30, 01:30-05:00
        got, outside = pfs.split_hours(bounds, {"0": 1.0, "1": 2.0, "2": 3.0, "10": 5.0})
        self.assertEqual(outside, 5.0)                            # hour 10 is in no period
        self.assertAlmostEqual(got[0][0], 2.0)                    # hour 0 + half of hour 1
        self.assertAlmostEqual(got[0][1], 1.5)
        self.assertAlmostEqual(got[1][0], 4.0)                    # half of hour 1 + hour 2
        self.assertAlmostEqual(got[1][1], 1.5)

    def test_period_index(self):
        b, s = [(0.0, 10.0), (20.0, 30.0)], [0.0, 20.0]
        self.assertIsNone(pfs.period_index(None, [], 5))
        self.assertEqual([pfs.period_index(b, s, t) for t in (-1, 0, 9.9, 10, 15, 20, 29.9, 30)],
                         [-1, 0, 0, -1, -1, 1, 1, -1])

    def test_fill_pnl_by_book_side(self):
        self.assertAlmostEqual(pfs.fill_pnl({"side": "bid", "px": 40, "n": 10}, 100), 6.0)
        self.assertAlmostEqual(pfs.fill_pnl({"side": "ask", "px": 40, "n": 10}, 0), 4.0)
        self.assertAlmostEqual(pfs.fill_pnl({"side": "ask", "px": 40, "n": 10}, 100), -6.0)

    def test_hand_session(self):
        a = datetime(2026, 11, 3, 7, tzinfo=timezone.utc).timestamp()
        self.assertTrue(pfs.hand_session("KXSENATESEATSD-27-53", a, a + 3 * DAY))
        self.assertFalse(pfs.hand_session("KXSENATESEATSD-27-53", a + 30 * DAY, a + 31 * DAY))
        self.assertFalse(pfs.hand_session("KXSENATESEATSR-27-50", a, a + DAY))
        self.assertFalse(pfs.hand_session("KXSENATESEATSD-270-1", a, a + DAY))

    def test_summarize_cost(self):
        rows = [prow("KXA", "F1", 0.0, 0.5, fills=1, pnl=-2.0, cts=10),         # first half
                prow("KXA", "F1", 6 * DAY, 0.4),                                # second half
                prow("KXB", "F2", 1 * DAY, 3.0, hrs=48.0, fills=2, pnl=-1.0),   # paid band
                prow("KXB", "F2", 7 * DAY, 0.1, hrs=12.0, wave=True)]
        c = pfs.summarize_cost(rows, 0.0, 10 * DAY)
        self.assertEqual({b["band"]: b["n"] for b in c["bands"]}, {"0.10-0.25": 1, "0.25-0.50": 1, "0.50-0.90": 1, "2-5": 1})
        self.assertEqual((c["sub"]["n"], c["sub"]["acc"], c["sub"]["pnl"], c["sub"]["net"]), (3, 1.0, -2.0, -1.0))
        self.assertAlmostEqual(c["sub"]["no_fill_share"], 0.667)
        self.assertEqual((c["windfall"]["periods"], c["windfall"]["per_day"], c["windfall"]["wave_per_day"]), (3, 0.1, 0.01))
        self.assertEqual(c["windfall"]["by_family_per_day"], {"F1": 0.09, "F2": 0.01})
        self.assertEqual((c["worst"]["pnl"], c["worst"]["share_of_fill_loss"], c["worst"]["net_without"]), (-2.0, 1.0, 0.0))
        self.assertEqual((c["halves"]["first"]["sub"]["net"], c["halves"]["second"]["sub"]["net"]), (-1.5, 0.5))
        self.assertEqual(pfs.family_rates(c), {"F1": -1.0, "F2": 0.0})           # $ per quoted market-day
        self.assertEqual(c["wave_vs_bot"]["wave|under_0.90"]["n"], 1)

    def test_persistence(self):
        rows = []
        for k, p1, p2 in (("KXA", -3.0, -30.0), ("KXB", -2.0, -20.0), ("KXC", -1.0, -10.0)):
            rows += [prow(k, "F", 0.0, 0.2, pnl=p1, fills=1), prow(k, "F", 6 * DAY, 0.2, pnl=p2, fills=1)]
        p = pfs.persistence(rows, 5 * DAY, "s", min_qd=0.5)
        self.assertEqual((p["n"], p["rank_corr_fill_qd"], p["rank_corr_net_qd"]), (3, 1.0, 1.0))
        self.assertEqual(p["first_half_positive"]["n"], 0)
        self.assertEqual((p["first_half_negative"]["n"], p["first_half_negative"]["second_net"]), (3, -59.4))
        self.assertEqual(pfs.persistence(rows, 5 * DAY, "s")["n"], 0)            # under 10 quoted days a half

    def test_held_out_pool_and_bar_replay(self):
        tmp = tempfile.mkdtemp(prefix="pfs-")
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "selection_snapshot_2026-12-10.jsonl")
        with open(p, "w", encoding="utf-8") as f:
            f.write(snap_line("T1", "KXA-1", "payout_floor", est=1.0, sched=0.5, proj=0.3))
            f.write(snap_line("T1", "KXA-2", "payout_floor", est=0.2, proj=0.05))
            f.write(snap_line("T1", "KXB-1", "selected"))
            f.write(snap_line("T1", "KXB-2", "hopeless", est=0.4, proj=0.02))
            f.write(snap_line("T2", "KXA-1", "payout_floor", est=2.0, proj=0.6))
            f.write(snap_line("T2", "KXB-1", "selected"))
            f.write(snap_line("T2", "KXB-3", "selected"))
            f.write(snap_line("T3", "KXA-9", "payout_floor", est=9.0, proj=9.0))   # a partial pass: skipped
            f.write("not json\n")
        pools = pfs.held_out_pool([p], {"KXA": "F1", "KXB": "F2"}.get, min_rows=3)
        pf, hl = pools["payout_floor"], pools["hopeless"]
        self.assertEqual((pf["refreshes"], pf["avg_markets"], pf["avg_usd_per_day_x1"], pf["avg_usd_per_day_schedule"],
                          pf["distinct_markets"]), (2, 1.5, 1.6, 0.25, 2))
        self.assertEqual([(x["family"], x["avg_usd_per_day"], x["avg_markets"]) for x in pf["by_family"]], [("F1", 1.6, 1.5)])
        self.assertEqual((hl["avg_markets"], hl["avg_usd_per_day_x1"]), (0.5, 0.2))
        bars = {b["bar"]: b for b in pfs.bar_replay(pf, {"F1": -0.5})}
        self.assertEqual((bars[0.01]["markets"], bars[0.01]["reward"], bars[0.01]["fills"], bars[0.01]["net"]),
                         (1.5, 1.6, -0.75, 0.85))
        self.assertEqual((bars[0.25]["markets"], bars[0.25]["reward"]), (1.0, 1.5))
        self.assertEqual((bars[0.5]["markets"], bars[0.5]["reward"], bars[0.5]["net"]), (0.5, 1.0, 0.75))
        self.assertEqual(bars[1.1]["markets"], 0.0)
        n = pfs.net_pool(pf["by_family"], {"F1": -0.5})
        self.assertEqual((n["reward"], n["fills"], n["net"], n["reward_without_a_rate"]), (1.6, -0.75, 0.85, 0.0))
        self.assertEqual(pfs.net_pool(pf["by_family"], {})["reward_without_a_rate"], 1.6)


class RunCost(unittest.TestCase):
    """The whole --cost pass on a tiny status folder, with the fills readers stubbed."""

    def test_run_cost(self):
        tmp = tempfile.mkdtemp(prefix="pfs-")
        self.addCleanup(shutil.rmtree, tmp, True)
        sd = os.path.join(tmp, "incentive-mm")
        os.makedirs(sd)
        t0 = datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp()
        h0 = int(t0 // 3600)
        hs = datetime(2026, 11, 3, 7, tzinfo=timezone.utc).timestamp() // 3600
        open(os.path.join(sd, "fills_2026-10-01.jsonl"), "w").close()
        cache = {"cycle_log_2026-10-01.csv": {"sig": "x", "markets": {"KXA-1": {str(h0): 0.3, str(h0 + 1): 0.3}}},
                 "cycle_log_2026-11-03.csv": {"sig": "y", "markets": {"KXSENATESEATSD-27-53": {str(int(hs)): 0.5}}}}
        with open(os.path.join(sd, "reward_est_hourly_cache.json"), "w", encoding="utf-8") as f:
            json.dump(cache, f, separators=(",", ":"))
        progs = {"KXA-1": {"periods": [["2026-10-01T00:00:00Z", "2026-10-02T00:00:00Z", False]]},
                 "KXSENATESEATSD-27-53": {"periods": [["2026-11-03T07:00:00Z", "2026-11-04T07:00:00Z", False]]}}
        with open(os.path.join(sd, "reward_programs.json"), "w", encoding="utf-8") as f:
            json.dump(progs, f)
        with open(os.path.join(sd, "selection_snapshot_2026-12-10.jsonl"), "w", encoding="utf-8") as f:
            f.write(snap_line("T1", "KXA-2", "payout_floor", est=0.7, proj=0.4))
            f.write(snap_line("T1", "KXA-3", "selected"))
        fills = [{"id": "f1", "ts": t0 + 7200, "t": "KXA-1", "side": "bid", "px": 40, "n": 10, "taker": False, "pad": False},
                 {"id": "f2", "ts": t0 + 5 * DAY, "t": "KXA-1", "side": "bid", "px": 40, "n": 5, "taker": False, "pad": False}]
        out = os.path.join(tmp, "out")
        with mock.patch("imm_quoted_windows.load_fills", return_value=fills), \
                mock.patch("imm_quoted_windows.load_settlements", return_value={}), \
                mock.patch("imm_quoted_windows.latest_held_marks", return_value=({}, None)), \
                mock.patch("imm_quoted_windows.now_values", return_value={"KXA-1": (100.0, "settled")}), \
                mock.patch("imm_quoted_windows.default_family_fn", return_value=lambda s: ("F1", "G")), \
                mock.patch.object(pfs, "MIN_REFRESH_ROWS", 2):
            res = pfs.run_cost(sd, out, log=None, cut=datetime(2026, 11, 5, tzinfo=timezone.utc).timestamp())
        w, c = res["window"], res["cost"]
        self.assertEqual((w["from"][:10], w["hand_session_periods"], w["accrual_outside_periods"]), ("2026-10-01", 1, 0.0))
        self.assertEqual(w["fills_apart"]["outside its periods"]["fills"], 1)        # f2 is past its period
        self.assertEqual((c["sub"]["n"], c["sub"]["acc"], c["sub"]["pnl"]), (1, 0.6, 6.0))  # 10 lots bid 40c, settled 100c
        self.assertEqual((res["held_out"]["avg_markets"], res["held_out"]["avg_usd_per_day_x1"]), (1.0, 0.7))
        self.assertEqual(res["netted"]["whole window"]["fills"], 72.0)              # F1 made $6 in 2 quoted hours
        self.assertTrue(all(os.path.exists(f) for f in res["files"]))
        with open(res["files"][1], encoding="utf-8") as f:
            got = list(csv.reader(f))
        self.assertEqual((got[0][-1], len(got), sorted(r[-1] for r in got[1:])), ("hand_session", 3, ["0", "1"]))
        self.assertIn("WINDFALL", pfs.render_cost(res))


if __name__ == "__main__":
    unittest.main()
