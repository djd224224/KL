"""Tests for imm_quoted_windows.py -- the sign-flip p, BH, the to-date value
order, the held snapshot, and a scan over a synthetic world (hourly moat,
fills, settlements, the dashboard's caches and day archive). No network, no
incentive_mm, nothing outside the temp dir."""
import csv
import itertools
import json
import os
import random
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, time as dtime, timedelta, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import imm_quoted_windows as qw

ET = qw.ET
DAY = date(2026, 11, 20)          # a Friday: the window's last day
FAM = lambda s: ("Fam " + s[:4], s)


def et_ts(d, hh, mm=0):
    return datetime.combine(d, dtime(hh, mm), tzinfo=ET).timestamp()


class World:
    """A STATUS_DIR with its dashboard cache and review dir."""

    def __init__(self, root):
        self.status = os.path.join(root, "run-logs", "incentive-mm")
        self.cache = os.path.join(self.status, "dashboard", "cache")
        self.review = os.path.join(self.status, "daily_review")
        os.makedirs(os.path.join(self.cache, "day_archive"))
        os.makedirs(os.path.join(self.review, "moat", "hourly"))
        self.hourly = {}             # iso -> rows
        self.fills = []
        self.settle = []
        self.meta = {}
        self.mkh = {}
        self.archive = {}            # iso -> {ticker: [rew, fills, m4]}

    def hour(self, d, series, h, rew, rest=100.0, pool=None, mult=1.0):
        self.hourly.setdefault(d.isoformat(), []).append(
            {"series": series, "hour": h, "rew": rew, "pool": pool if pool is not None else rew * 10,
             "rest_h": rest, "mkt_h": 1.0, "hour_mult": mult})

    def fill(self, d, hh, ticker, side, px, n, settle=None, m4=None, mm=30, pad=False, taker=False):
        t = et_ts(d, hh, mm)
        fid = f"f{len(self.fills)}"
        self.fills.append({"ts": t, "fill_id": fid, "ticker": ticker, "series": ticker.split("-")[0],
                           "event_ticker": ticker.rsplit("-", 1)[0], "our_book_side": side,
                           "yes_price_cents": px, "count": n, "is_taker": taker, "is_pad": pad})
        if settle is not None:
            self.settle.append({"ts": datetime.fromtimestamp(t + 3600, timezone.utc).isoformat(),
                                "ticker": ticker, "result": "yes" if settle == 100 else "no"})
        if m4 is not None:
            self.mkh[fid] = {"m5": [px, t + 300], "m4": [m4, t + 14400]}
        return fid

    def write(self):
        for iso, rows in self.hourly.items():
            with open(os.path.join(self.review, "moat", "hourly", iso + ".csv"), "w", newline="",
                      encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=["series", "hour", "rew", "pool", "rest_h", "mkt_h", "hour_mult"])
                w.writeheader()
                w.writerows(rows)
        by_u = {}
        for f in self.fills:
            by_u.setdefault(datetime.fromtimestamp(f["ts"], timezone.utc).date().isoformat(), []).append(f)
        for u, rows in by_u.items():
            with open(os.path.join(self.status, f"fills_{u}.jsonl"), "w", encoding="utf-8") as fh:
                fh.writelines(json.dumps(r) + "\n" for r in rows)
                fh.write(json.dumps(rows[0]) + "\n")        # the sink's roll-over duplicate
        by_u = {}
        for s in self.settle:
            by_u.setdefault(s["ts"][:10], []).append(s)
        for u, rows in by_u.items():
            with open(os.path.join(self.status, f"settlements_{u}.jsonl"), "w", encoding="utf-8") as fh:
                fh.writelines(json.dumps(r) + "\n" for r in rows)
        with open(os.path.join(self.cache, "markets_meta.json"), "w", encoding="utf-8") as fh:
            json.dump(self.meta, fh)
        with open(os.path.join(self.cache, "markouts_h.json"), "w", encoding="utf-8") as fh:
            json.dump(self.mkh, fh)
        f = ["rew", "pnl", "fills", "fx"]
        fxk = ["fe", "fe_cts", "m5", "m5_cts", "m4", "m4_cts", "mt", "mt_cts"]
        for iso, m in self.archive.items():
            rows = {t: [v[0], 0.0, v[1], [0, 0, 0, 0, v[2], 1, 0, 0]] for t, v in m.items()}
            with open(os.path.join(self.cache, "day_archive", iso + ".json"), "w", encoding="utf-8") as fh:
                json.dump({"f": f, "fx": fxk, "m": rows}, fh)

    def incidents(self, rows):
        """Write the review's incident registry (moat/incidents.json); `rows` may be raw text."""
        with open(os.path.join(self.review, "moat", "incidents.json"), "w", encoding="utf-8") as fh:
            fh.write(rows if isinstance(rows, str) else json.dumps({"version": 1, "incidents": rows}))

    def scan(self, day=DAY):
        return qw.scan(day, now=datetime.fromtimestamp(et_ts(day + timedelta(days=1), 4, 30), timezone.utc),
                       status_dir=self.status, cache_dir=self.cache, review_dir=self.review, family_fn=FAM)


class TestStats(unittest.TestCase):
    def test_sign_flip_matches_brute_force(self):
        rng = random.Random(3)
        for n in (1, 2, 5, 9, 12):
            xs = [rng.uniform(-3, 2) for _ in range(n)]
            obs = abs(sum(xs)) - 1e-9 * max(1.0, abs(sum(xs)))
            hit = sum(1 for sg in itertools.product((1, -1), repeat=n)
                      if abs(sum(s * x for s, x in zip(sg, xs))) >= obs)
            self.assertAlmostEqual(qw.sign_flip_p(xs), hit / 2.0 ** n, places=12)
        self.assertAlmostEqual(qw.sign_flip_p([1.0] * 5), 2 / 32)
        self.assertEqual(qw.sign_flip_p([1.0, -1.0]), 1.0)
        self.assertIsNone(qw.sign_flip_p([]))
        # 28 days, all the same sign: exact, and tiny
        self.assertAlmostEqual(qw.sign_flip_p([-4.0] * 28), 2 / 2.0 ** 28)
        # past the exact limit: sampled, seeded
        p = qw.sign_flip_p([1.0] * 16 + [-1.0] * 15)
        self.assertTrue(0.5 < p <= 1.0)

    def test_bh_and_the_share_model(self):
        self.assertEqual(qw.bh([0.01, None, 0.04, 0.03]), [0.03, None, 0.04, 0.04])
        g = qw.lean_gain(0.1)
        self.assertAlmostEqual(g, (0.15 / (0.15 + 0.9)) / 0.1)
        self.assertIsNone(qw.lean_gain(None))
        self.assertIsNone(qw.lean_gain(1.0))


class TestValues(unittest.TestCase):
    def test_now_values_take_the_settlement_then_the_bots_mark_then_the_record(self):
        meta = {"A": {"v": 40.0, "fin": False}, "B": {"v": 100.0, "fin": True}, "C": {"v": 40.0, "fin": False},
                "D": {"v": 33.0, "fin": False}}
        nv = qw.now_values(["A", "B", "C", "D", "E"], {"A": 0.0}, {"C": 55.0, "B": 10.0}, meta)
        self.assertEqual(nv, {"A": (0.0, "settled"), "B": (100.0, "settled"), "C": (55.0, "held"),
                              "D": (33.0, "market")})

    def test_the_held_snapshot_skips_a_half_written_one(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        now = datetime(2026, 11, 21, 9, 30, tzinfo=timezone.utc).timestamp()
        rows = [{"ts": "2026-11-21T09:00:00+00:00", "ticker": f"T{i}", "last_cents": 40 + i, "mark_cents": 1}
                for i in range(10)]
        rows += [{"ts": "2026-11-21T09:05:00+00:00", "ticker": f"T{i}", "last_cents": None, "mark_cents": 70}
                 for i in range(3)]
        with open(os.path.join(root, "marks_2026-11-21.jsonl"), "w", encoding="utf-8") as fh:
            fh.writelines(json.dumps(r) + "\n" for r in rows)
            fh.write('{"ts": "2026-11-21T09:05:00+00:00", "tick')        # cut mid-line
        held, at = qw.latest_held_marks(root, now)
        self.assertEqual(len(held), 10)
        self.assertEqual(held["T3"], 43.0)                               # Kalshi's last trade first
        self.assertEqual(at, datetime(2026, 11, 21, 9, tzinfo=timezone.utc).timestamp())


class TestScan(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.w = World(self.root)
        qw._FAM.clear()

    def ten_days(self):
        return [DAY - timedelta(days=i) for i in range(9, -1, -1)]

    def test_a_losing_morning_stands_down_and_a_quiet_afternoon_leans_in(self):
        w = self.w
        for i, d in enumerate(self.ten_days()):
            w.hour(d, "KXAAA", 8, 1.0)                      # 07-12: $1 of rewards ...
            w.hour(d, "KXAAA", 14, 10.0)                    # 12-17: $10, never a fill
            t = f"KXAAA-D{i}-T1"
            # ... and a 10-lot bought at 50c that settled NO: -$5 a morning, -0.5 of it by 4h
            w.fill(d, 8, t, "bid", 50.0, 10.0, settle=0, m4=45.0)
            w.archive[d.isoformat()] = {t: [11.0, 1, -0.5]}
            # KXEEE: two blocks earning alike per $ resting -- no lean-in either way
            w.hour(d, "KXEEE", 2, 4.0)
            w.hour(d, "KXEEE", 20, 4.0)
        w.write()
        res = w.scan()
        self.assertEqual(res["window"]["with_hours"], 10)
        self.assertEqual(len(res["window"]["missing"]), 18)          # a 28-day window, 10 kept
        self.assertFalse(res["tie_out"]["ok"])                         # KXEEE's $8 a day is not in the archive
        self.assertEqual(res["tie_out"]["days"], 10)
        self.assertEqual(res["tie_out"]["m4_max_diff"], 0.0)
        self.assertEqual(res["inputs"]["fills"], 10)                  # the roll-over duplicates dropped
        sd = res["stand_down"]
        self.assertEqual([(r["group"], r["block"]) for r in sd], [("KXAAA", "07-12")])
        r = sd[0]
        self.assertEqual((r["days"], r["net"], r["rew"], r["trading"]), (10, -40.0, 10.0, -50.0))
        self.assertEqual(r["mt_c"], -50.0)
        self.assertEqual(r["m4_c"], -5.0)
        self.assertEqual((r["pick"], r["carry"]), (-5.0, -45.0))     # the carry sank it, not the pick-off
        self.assertEqual(r["settled_share"], 1.0)
        self.assertAlmostEqual(r["p"], 2 / 1024)
        self.assertEqual(r["prize_day"], 4.0)
        self.assertEqual(r["events"], 10)
        self.assertEqual(r["weekday"]["days"] + r["weekday"]["weekend_days"], 10)
        self.assertEqual([h["h"] for h in r["hours"]], [8, 14])
        ln = res["lean_in"]
        self.assertEqual([(x["group"], x["block"]) for x in ln], [("KXAAA", "12-17")])
        self.assertEqual(ln[0]["turnover"], 0.0)
        self.assertAlmostEqual(ln[0]["p_rel"], 2 / 1024)                # ahead of the mornings every day
        g = qw.lean_gain(0.1)
        self.assertAlmostEqual(ln[0]["prize_day"], round(100.0 * (g - 1) / 10, 2))
        eee = {x["block"]: x for x in res["near"] + res["top"] if x["group"] == "KXEEE"}
        self.assertIn("not beyond the group's other hours", eee["00-07"]["why_not"])
        self.assertEqual(eee["00-07"]["p_rel"], 1.0)
        lines = "\n".join(qw.summary_lines(res))
        self.assertIn("STAND DOWN KXAAA (Fam KXAA) 07-12 ET", lines)
        self.assertIn("LEAN IN KXAAA (Fam KXAA) 12-17 ET", lines)
        self.assertIn("tie-out vs the day archive over 10 days", lines)

    def test_a_lean_in_past_the_total_size_cap_is_called_and_priced_as_an_upper_bound(self):
        # 12/09 (Jack: "Yes, fix it"): the bot's x5 total-size cap trims only the deep-reference
        # size (capped_ref_mult), never the hour multiple a lean-in sets; the scan refused any
        # block at x3.34+ ("near the cap"). A block resting at x4 now leans in, priced as an
        # upper bound; one at x1 keeps the plain price.
        w = self.w
        for i, d in enumerate(self.ten_days()):
            w.hour(d, "KXAAA", 8, 1.0, mult=4.0)
            w.hour(d, "KXAAA", 14, 10.0, mult=4.0)
            t = f"KXAAA-D{i}-T1"
            w.fill(d, 8, t, "bid", 50.0, 10.0, settle=0, m4=45.0)
            w.archive[d.isoformat()] = {t: [11.0, 1, -0.5]}
        w.write()
        res = w.scan()
        ln = res["lean_in"]
        self.assertEqual([(x["group"], x["block"], x["hour_mult"]) for x in ln], [("KXAAA", "12-17", 4.0)])
        self.assertIsNone(ln[0]["why_not"])
        self.assertAlmostEqual(ln[0]["prize_day"], round(100.0 * (qw.lean_gain(0.1) - 1) / 10, 2))
        self.assertIn("an upper bound: at x6 it passes the bot's x5 total-size cap", ln[0]["prize_basis"])
        r = dict(ln[0], hour_mult=1.0)
        self.assertNotIn("upper bound", qw.prize(r)[1])

    def test_a_lumpy_loser_stands_down_against_its_own_other_hours(self):
        # the RCP weekly's shape: the mornings lose big on 3 days of 10 (too
        # lumpy to clear zero) while the afternoons earn every day
        w = self.w
        for i, d in enumerate(self.ten_days()):
            w.hour(d, "KXRCP", 8, 1.0)
            w.hour(d, "KXRCP", 14, 5.0)
            if i in (2, 5, 8):
                w.fill(d, 8, f"KXRCP-W{i}-T1", "ask", 60.0, 50.0, settle=100)      # -$20
        w.write()
        res = w.scan()
        r = next(x for x in res["stand_down"] if x["group"] == "KXRCP")
        self.assertEqual((r["block"], r["net"], r["events"]), ("07-12", -50.0, 3))
        self.assertGreater(r["q"], qw.Q_MAX)                              # against zero: within the noise
        self.assertLessEqual(r["q_rel"], qw.Q_MAX)                        # against its afternoons: not
        self.assertLess(r["rel_diff"], 0)
        self.assertEqual(r["basis"], "against the group's other hours")
        self.assertEqual(r["prize_day"], 5.0)

    def test_a_mismatch_against_the_archive_is_flagged(self):
        w = self.w
        for i, d in enumerate(self.ten_days()):
            w.hour(d, "KXAAA", 8, 1.0)
            w.archive[d.isoformat()] = {"KXAAA-D-T1": [1.5, 0, 0.0]}     # the archive says $1.50
        w.write()
        res = w.scan()
        self.assertFalse(res["tie_out"]["ok"])
        self.assertIn("MISMATCH", "\n".join(qw.summary_lines(res)))

    def test_thin_changed_and_untestable_cells_are_not_called(self):
        w = self.w
        days = self.ten_days()
        for i, d in enumerate(days):
            # KXBBB evenings: every loss is one position (one event)
            w.hour(d, "KXBBB", 20, 0.5)
            w.fill(d, 20, "KXBBB-E1-T1", "bid", 60.0, 10.0, settle=0 if i == 0 else None)
            # KXCCC mornings lose, but stopped two days ago while its afternoons carry on
            if i < 8:
                w.hour(d, "KXCCC", 9, 1.0)
                w.fill(d, 9, f"KXCCC-D{i}-T1", "ask", 40.0, 10.0, settle=100)
            w.hour(d, "KXCCC", 15, 1.0)
            # KXDDD: four days only
            if i >= 6:
                w.hour(d, "KXDDD", 10, 5.0)
        w.write()
        res = w.scan()
        self.assertEqual(res["stand_down"], [])
        why = {(r["group"], r["block"]): r["why_not"] for r in res["near"] + res["losers"]}
        self.assertIn("THIN", why[("KXBBB", "17-24")])
        self.assertEqual([(r["group"], r["block"]) for r in res["losers"]], [("KXBBB", "17-24")])   # -$55: listed
        self.assertIn("LOSER KXBBB", " | ".join(qw.summary_lines(res)))
        self.assertIn("a change already made?", why[("KXCCC", "07-12")])
        self.assertNotIn(("KXDDD", "07-12"), why)
        cells = {(r["group"], r["block"]): r for r in res["top"]}
        self.assertNotIn(("KXDDD", "07-12"), cells)                      # 4 days: not tested

    def test_a_day_without_its_hours_is_left_out(self):
        w = self.w
        days = self.ten_days()
        for i, d in enumerate(days):
            w.hour(d, "KXAAA", 8, 1.0)
            w.fill(d, 8, f"KXAAA-D{i}-T1", "bid", 50.0, 10.0, settle=0)
        # a fill on a day the moat has no hours for: its loss must not count
        w.fill(DAY - timedelta(days=12), 8, "KXAAA-OLD-T1", "bid", 50.0, 10.0, settle=0)
        w.write()
        res = w.scan()
        r = next(x for x in res["stand_down"] + res["near"] + res["top"] if x["block"] == "07-12")
        self.assertEqual((r["days"], r["fills"]), (10, 10))
        self.assertEqual(res["inputs"]["fills"], 10)

    def test_a_group_resting_at_a_zero_pool_is_not_quoted(self):
        # 11/27: Carbon Arc *POS paid nothing from 11/12 while the bot rested breakeven unwinds
        # there until 11/25, and the dry run called its mornings a STAND DOWN
        w = self.w
        for i, d in enumerate(self.ten_days()):
            if i < 6:                                       # the program pays ...
                w.hour(d, "KXPOS", 8, 1.0)
                w.fill(d, 8, f"KXPOS-D{i}-T1", "bid", 50.0, 10.0, settle=0)      # -$5 a morning
            else:                                           # ... then ends: unwinds rest at a $0 pool
                w.hour(d, "KXPOS", 8, 0.0, rest=5000.0, pool=0.0)
                w.fill(d, 8, f"KXPOS-D{i}-T1", "ask", 40.0, 10.0, settle=100)    # an unwind, -$6
        w.write()
        res = w.scan()
        self.assertEqual(res["stand_down"], [])
        cell = next(r for r in res["near"] + res["losers"] + res["top"] if r["group"] == "KXPOS")
        self.assertFalse(cell["live"])
        self.assertEqual(cell["why_not"], "the group is not quoted now")
        self.assertEqual((cell["days"], cell["fills"], cell["trading"], cell["rew"]), (6, 6, -30.0, 6.0))
        self.assertEqual((cell["unpaid_fills"], cell["unpaid_trading"]), (4, -24.0))
        un = res["inputs"]["unpaid"]
        self.assertEqual((un["fills"], un["contracts"], un["trading"]), (4, 40.0, -24.0))
        self.assertEqual(un["top"][0]["group"], "KXPOS")
        self.assertGreater(un["rest_share"], 0.9)
        self.assertEqual(res["inputs"]["fills"], 10)                     # inputs and the tie-out see every fill
        self.assertIn("left out, no paying pool in the hour", "\n".join(qw.summary_lines(res)))

    def test_no_hours_yet(self):
        self.w.write()
        res = self.w.scan()
        self.assertEqual((res["tested"], res["stand_down"]), (0, []))
        self.assertIn("no hourly rows", res["note"])


class TestTaggedIncidents(unittest.TestCase):
    """Review R-261219-05 (Jack 2026-12-20: "do 1, 2, 7, 10"): on 12/19 the scan's biggest loser
    was one taker sweep whose rule had shipped the same day, and the review ruled a stand-down
    out by hand. A fill on a market-day inside a tagged incident's scope stays out of the cell."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.w = World(self.root)
        qw._FAM.clear()
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(qw.INCIDENTS_ENV, None)

    def days(self):
        return [DAY - timedelta(days=i) for i in range(9, -1, -1)]

    def sweep_world(self):
        """Mornings that earn $1 a day and trade flat, but for one 600-lot sold at 40c on day 5
        that settled YES (-$360); afternoons that earn $5 a day."""
        w, days = self.w, self.days()
        for i, d in enumerate(days):
            w.hour(d, "KXGEN", 8, 1.0)
            w.hour(d, "KXGEN", 14, 5.0)
            w.fill(d, 8, f"KXGEN-D{i}-T1", "bid", 50.0, 10.0, m4=50.0)        # flat: valued at its own price
            w.meta[f"KXGEN-D{i}-T1"] = {"v": 50.0, "fin": False}
        w.fill(days[5], 8, "KXGEN-SWEEP-T1", "ask", 40.0, 600.0, settle=100, m4=45.0, mm=45)
        return days

    def cell(self, res, group, block):
        seen = res["stand_down"] + res["lean_in"] + res["losers"] + res["near"] + res["top"] + res["incident_cells"]
        return next(r for r in seen if (r["group"], r["block"]) == (group, block))

    def test_one_incident_day_carried_the_loss_and_the_cell_stops_being_listed(self):
        days = self.sweep_world()
        self.w.write()
        before = self.w.scan()                               # no registry: today's read
        # ... and the mornings stand down: -$350, behind their afternoons on every day
        self.assertEqual([(r["group"], r["block"], r["net"]) for r in before["stand_down"]],
                         [("KXGEN", "07-12", -350.0)])
        self.assertIsNone(before["stand_down"][0]["incident"])
        self.assertIn("no incident registry", before["incidents"]["note"])
        self.assertIn("tagged incidents: no incident registry", "\n".join(qw.summary_lines(before)))

        self.w.incidents([{"id": "INC-T1", "status": "ruled", "title": "a sweep",
                           "scope": {"events": ["KXGEN-SWEEP"], "from": days[5].isoformat(),
                                     "to": days[5].isoformat()}}])
        res = self.w.scan()
        self.assertEqual(res["losers"], [])
        self.assertEqual(res["stand_down"], [])
        r = self.cell(res, "KXGEN", "07-12")
        self.assertEqual((r["net"], r["trading"], r["rew"], r["days"], r["fills"]), (10.0, 0.0, 10.0, 10, 10))
        inc = r["incident"]
        self.assertEqual((inc["days"], inc["fills"], inc["cts"], inc["trading"]), (1, 1, 600.0, -360.0))
        self.assertEqual(inc["ids"], [["INC-T1", "ruled"]])
        self.assertEqual((inc["net_all"], inc["trading_all"], inc["days_all"]), (-350.0, -360.0, 10))
        self.assertEqual(inc["net_day_all"], -35.0)
        self.assertTrue(inc["loser_all"] and inc["off_losers"])
        self.assertFalse(inc["open"])
        self.assertEqual([h["trading"] for h in r["hours"] if h["h"] == 8], [0.0])   # the hour profile too
        tot = res["incidents"]
        self.assertEqual((tot["fills"], tot["contracts"], tot["trading"], tot["market_days"], tot["cells"]),
                         (1, 600.0, -360.0, 1, 1))
        self.assertEqual(tot["by_id"], [{"id": "INC-T1", "status": "ruled", "fills": 1, "contracts": 600.0,
                                         "trading": -360.0}])
        self.assertEqual((res["counts"]["incident_cells"], res["counts"]["off_losers"]), (1, 1))
        # the inputs and the tie-out still see every fill
        self.assertEqual(res["inputs"]["fills"], before["inputs"]["fills"])
        self.assertEqual(res["tie_out"], before["tie_out"])
        lines = "\n".join(qw.summary_lines(res))
        self.assertIn("left out, tagged incidents (moat/incidents.json, 1 tagging", lines)
        self.assertIn("1 fills, 600.0 contracts, trading -360.00 to date on 1 market-days in 1 cells", lines)
        self.assertIn("incident days out: KXGEN (Fam KXGE) 07-12 ET: 1 day(s), INC-T1 (ruled), trading -360.00", lines)
        self.assertIn("With them net -350.00 (-35.00/day over 10 days", lines)
        self.assertIn("with them it clears the losers bar", lines)
        self.assertNotIn("STAND DOWN KXGEN", lines)
        self.assertNotIn("LOSER KXGEN", lines)

    def test_the_switch_counts_every_day_again(self):
        days = self.sweep_world()
        self.w.incidents([{"id": "INC-T1", "status": "ruled",
                           "scope": {"series": ["KXGEN"], "from": days[5].isoformat(), "to": days[5].isoformat()}}])
        self.w.write()
        os.environ[qw.INCIDENTS_ENV] = "0"
        res = self.w.scan()
        self.assertEqual([(r["group"], r["net"], r["incident"]) for r in res["stand_down"]],
                         [("KXGEN", -350.0, None)])
        self.assertFalse(res["incidents"]["on"])
        self.assertEqual((res["incidents"]["fills"], res["incident_cells"]), (0, []))
        self.assertIn(f"tagged incidents: off ({qw.INCIDENTS_ENV}=0)", "\n".join(qw.summary_lines(res)))
        os.environ[qw.INCIDENTS_ENV] = "1"
        self.assertEqual(self.w.scan()["stand_down"], [])

    def test_a_registry_that_cannot_be_read_counts_every_day_and_says_so(self):
        self.sweep_world()
        self.w.write()
        for bad in ('{"version": 1, "incidents": [', '["not", "a", "registry"]'):
            self.w.incidents(bad)
            res = self.w.scan()
            self.assertEqual([r["net"] for r in res["stand_down"]], [-350.0])
            self.assertIn("could not be used", res["incidents"]["note"])
            self.assertIn("every day counts", "\n".join(qw.summary_lines(res)))
        with mock.patch.dict(sys.modules, {"imm_review": None}):       # the matcher cannot be imported
            self.w.incidents([{"id": "INC-T1", "status": "ruled", "scope": {"series": ["KXGEN"]}}])
            res = self.w.scan()
            self.assertEqual([r["net"] for r in res["stand_down"]], [-350.0])
            self.assertIn("could not be used", res["incidents"]["note"])

    def test_the_scope_is_the_reviews_own(self):
        # a dropped incident tags nothing; one ended by "to" leaves the later days in; an entry
        # whose scope selects nothing is named and skipped; the first incident in the registry wins
        days = self.sweep_world()
        self.w.write()
        d5 = days[5].isoformat()
        for rows in ([{"id": "INC-D", "status": "dropped", "scope": {"series": ["KXGEN"]}}],
                     [{"id": "INC-E", "status": "ruled", "scope": {"series": ["KXGEN"], "to": days[4].isoformat()}},
                      {"id": "INC-X", "status": "open", "scope": {}}]):
            self.w.incidents(rows)
            res = self.w.scan()
            self.assertEqual(res["incidents"]["n"], len(rows))
            self.assertNotIn("INC-T1", json.dumps(res))
            r = self.cell(res, "KXGEN", "07-12")
            self.assertEqual(r["net"], -350.0, rows)          # the sweep on day 5 still counts
        self.assertEqual(res["incidents"]["tagging"], 1)
        self.assertEqual(len(res["incidents"]["errors"]), 1)
        self.assertIn("INC-X", res["incidents"]["errors"][0])
        self.assertEqual(r["incident"]["days"], 5)            # INC-E took days 0-4's flat fills, worth $0
        self.assertEqual(res["incident_cells"], [])           # ... so nothing is listed for it
        self.w.incidents([{"id": "INC-P", "status": "ruled", "scope": {"prefixes": ["KXGEN-SWEEP-T"], "from": d5}},
                          {"id": "INC-S", "status": "open", "scope": {"series_re": "^KXGEN$", "from": d5, "to": d5}}])
        res = self.w.scan()
        r = self.cell(res, "KXGEN", "07-12")
        self.assertEqual(r["incident"]["ids"], [["INC-P", "ruled"], ["INC-S", "open"]])
        self.assertEqual([(t["id"], t["trading"]) for t in res["incidents"]["by_id"]],
                         [("INC-P", -360.0), ("INC-S", 0.0)])
        self.assertTrue(r["incident"]["open"])

    def lumpy_world(self):
        w = self.w
        for i, d in enumerate(self.days()):
            w.hour(d, "KXRCP", 8, 1.0)
            w.hour(d, "KXRCP", 14, 5.0)
            if i in (2, 5, 8):
                w.fill(d, 8, f"KXRCP-W{i}-T1", "ask", 60.0, 50.0, settle=100)      # -$20
        w.write()

    def test_a_stand_down_made_of_incident_days_is_not_called(self):
        self.lumpy_world()
        res = self.w.scan()
        self.assertEqual([(r["group"], r["block"]) for r in res["stand_down"]], [("KXRCP", "07-12")])
        self.w.incidents([{"id": "INC-T2", "status": "ruled", "rule": "a cap",
                           "scope": {"events": ["KXRCP-W2", "KXRCP-W5"], "prefixes": ["KXRCP-W8-"]}}])
        res = self.w.scan()
        self.assertEqual(res["stand_down"], [])
        r = self.cell(res, "KXRCP", "07-12")
        self.assertEqual((r["net"], r["trading"], r["fills"], r["events"]), (10.0, 0.0, 0, 0))
        self.assertEqual((r["incident"]["days"], r["incident"]["trading"], r["incident"]["net_all"]),
                         (3, -60.0, -50.0))
        self.assertTrue(r["incident"]["off_losers"])
        # the afternoons are no longer measured against the incident's mornings
        aft = self.cell(res, "KXRCP", "12-17")
        self.assertEqual(aft["npk_rest"], r["npk"])

    def test_no_lean_in_over_an_open_incident(self):
        w = self.w
        for i, d in enumerate(self.days()):
            w.hour(d, "KXAAA", 8, 1.0)
            w.hour(d, "KXAAA", 14, 10.0)
            w.fill(d, 8, f"KXAAA-D{i}-T1", "bid", 50.0, 10.0, settle=0, m4=45.0)
            if i in (3, 6):
                w.fill(d, 14, f"KXAAA-X{i}-T1", "ask", 40.0, 100.0, settle=100)     # -$60 an afternoon
        w.write()
        scope = {"prefixes": ["KXAAA-X"]}
        self.w.incidents([{"id": "INC-T3", "status": "ruled", "scope": scope}])
        res = self.w.scan()
        self.assertEqual([(r["group"], r["block"]) for r in res["lean_in"]], [("KXAAA", "12-17")])
        self.assertIn("WITHOUT 2 incident day(s), INC-T3 (ruled): trading -120.00 on 200 contracts left out",
                      "\n".join(qw.summary_lines(res)))
        self.w.incidents([{"id": "INC-T3", "status": "open", "scope": scope}])
        res = self.w.scan()
        self.assertEqual(res["lean_in"], [])
        r = self.cell(res, "KXAAA", "12-17")
        self.assertIn("an OPEN incident", r["why_not"])
        self.assertIn("INC-T3 (OPEN, no rule yet)", r["why_not"])
        lines = "\n".join(qw.summary_lines(res))
        self.assertIn("OPEN: its incident has no rule yet", lines)
        # the mornings' stand-down has nothing to do with the incident and is still called
        self.assertEqual([(r["group"], r["block"]) for r in res["stand_down"]], [("KXAAA", "07-12")])

    def test_no_hours_yet_still_reports_the_registry(self):
        self.w.write()
        res = self.w.scan()
        self.assertEqual((res["incident_cells"], res["incidents"]["fills"]), ([], 0))


if __name__ == "__main__":
    unittest.main()
