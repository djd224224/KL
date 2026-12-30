"""--pace-off tests for pvd_wave_tune.py (temp list, stubbed touches and dashboard; no network).
Jack 2026-12-03: "Standing rule" -- a 2028-wave market pacing under $0.75 on two reads from about hour 19
of its period goes off for the rest of that period, and its size comes back at its next relight."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import importlib.util, io, json, os, sys, tempfile, unittest
from unittest import mock
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
R1, R2 = "KXRPRESPRIMARY-28IN-TMAS", "KXRPRESPRIMARY-28IA-TCAR"


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


NOW = datetime.now(timezone.utc)
PS = iso(NOW - timedelta(hours=30))           # 30 h into the period
PS_NEW = iso(NOW - timedelta(hours=1))        # the next period, 1 h in


def load():
    spec = importlib.util.spec_from_file_location("pvd_wave_tune_poff_t", os.path.join(HERE, "pvd_wave_tune.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def entry(**kw):
    e = {"bid_max": 7, "ask_min": 2, "size": 300, "bid_size": 4500, "ask_size": 0, "stop": "2099-01-01T00:00:00Z",
         "period_start": PS, "follow_book": True, "added": f"scan {PS[:16]}Z (relit; ROI 0.1%/day)"}
    e.update(kw)
    return e


class PaceOffTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.lst = os.path.join(self.d, "list.json")
        json.dump({"markets": {R1: entry(), R2: entry()}}, open(self.lst, "w"))
        self.touch = {R1: (4.0, 5.0, 0.0), R2: (4.0, 5.0, 0.0)}
        self.proj = {R1: 0.31, R2: 0.90}
        self.row = {}                    # per-ticker overrides of the dashboard row
        self.dash_up = True
        self.dash_period = PS
        self.rest = {}

    def run_tune(self, extra=("--pace-off", "0.75", "--pace-off-gap-min", "0"), env=None):
        mod = load()
        mod.LIST, mod.LOCK = self.lst, os.path.join(self.d, "scan.lock")
        mod.read_touches = lambda ts_: (dict(self.touch), 0)

        def dash(url):
            if not self.dash_up:
                raise OSError("connection refused")
            rows = []
            for t, p in self.proj.items():
                r = {"ticker": t, "period": self.dash_period, "proj_period": p, "period_est": 0.05,
                     "est_src": "bot", "active": True, "rest_ct": 4272, "ustate": "", "pos": 0}
                r.update(self.row.get(t) or {})
                rows.append(r)
            return {"now": datetime.now(timezone.utc).isoformat(), "rows": rows}
        mod.read_dash = dash
        mod.read_resting_usd = lambda: json.loads(json.dumps(self.rest))
        old, sys.argv = sys.argv, ["x", "--series", "KXRPRESPRIMARY", "--since", "2026-11-13T17:30:00Z", "--write",
                                   "--bank-url", "http://127.0.0.1:1/data", *extra]
        old_env = os.environ.get("PVD_PACE_OFF")
        if env is not None:
            os.environ["PVD_PACE_OFF"] = env
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                self.assertEqual(mod.main(), 0)
        finally:
            sys.argv = old
            if env is not None:
                if old_env is None:
                    os.environ.pop("PVD_PACE_OFF", None)
                else:
                    os.environ["PVD_PACE_OFF"] = old_env
        with open(self.lst) as fh:
            return json.load(fh)["markets"], buf.getvalue()

    def edit(self, t, **kw):
        cur = json.load(open(self.lst))
        cur["markets"][t].update(kw)
        json.dump(cur, open(self.lst, "w"))

    # ---- the rule
    def test_two_reads_under_075_turn_it_off_and_one_over_is_not_judged(self):
        L, out = self.run_tune()
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (4500, 0))     # a first read: nothing yet
        self.assertEqual(L[R1]["pace_off"]["reads"], 1)
        self.assertNotIn("pre", L[R1]["pace_off"])
        self.assertIn("0 off for the period (0 new), 1 on a first read", out)
        L, out = self.run_tune()
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (0, 0))
        self.assertEqual(L[R1]["pace_off"]["pre"], {"bid_size": 4500, "ask_size": 0})
        self.assertEqual(L[R1]["pace_off"]["period"], PS)
        self.assertIn("pacing $0.31 this period (30 h in), under $0.75 on 2 reads", L[R1]["pace_off"]["why"])
        self.assertIn("1 off for the period (1 new), 0 on a first read", out)
        self.assertEqual(L[R1]["size"], 300)                                    # size kept: 0 is the sides
        # R2 paces $0.90: never judged
        self.assertNotIn("pace_off", L[R2])
        self.assertEqual(L[R2]["bid_size"], 4500)

    def test_under_the_one_cent_minimum_the_line_is_ten_cents_a_day(self):
        # Jack 2026-12-30: "Yes", to "Move the listing bars and pauses to a per-day rate"
        import payout_floor
        for name, val in (("load", lambda *a, **k: False),
                          ("_sw", payout_floor.Switch(NOW - timedelta(days=3)))):
            p = mock.patch.object(payout_floor, name, val)
            p.start()
            self.addCleanup(p.stop)
        week = iso(NOW - timedelta(hours=30) + timedelta(days=7))
        self.edit(R1, stop=week)                    # a 7-day period: $0.70; R1 paces $0.31
        self.edit(R2, stop=week)
        self.proj[R2] = 0.72                        # under today's $0.75, over $0.70
        self.run_tune()
        L, out = self.run_tune()
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (0, 0))
        self.assertIn("under $0.70 on 2 reads", L[R1]["pace_off"]["why"])
        self.assertIn("($0.10 a day: Kalshi pays from $0.01 now)", L[R1]["pace_off"]["why"])
        self.assertNotIn("pace_off", L[R2])
        self.assertIn("pace off on $ a day x the period's days", out)

    def test_under_the_one_cent_minimum_a_short_period_keeps_what_todays_line_turned_off(self):
        import payout_floor
        for name, val in (("load", lambda *a, **k: False),
                          ("_sw", payout_floor.Switch(NOW - timedelta(days=3)))):
            p = mock.patch.object(payout_floor, name, val)
            p.start()
            self.addCleanup(p.stop)
        for t in (R1, R2):
            self.edit(t, stop=iso(NOW + timedelta(hours=18)))     # a 2-day period: $0.20
        self.run_tune()
        L, _ = self.run_tune()
        self.assertEqual(L[R1]["bid_size"], 4500)                 # $0.31 over 2 days: it stays on
        self.assertNotIn("pace_off", L[R1])
        self.proj[R1] = 0.15
        self.run_tune()
        L, _ = self.run_tune()
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (0, 0))
        # a wave with no pace-off has none under the new minimum either
        self.edit(R2, stop=iso(NOW + timedelta(hours=18)))
        self.proj[R2] = 0.01
        self.run_tune(extra=())
        L, _ = self.run_tune(extra=())
        self.assertEqual(L[R2]["bid_size"], 4500)

    def test_a_quick_second_run_is_not_a_second_read(self):
        self.run_tune(extra=("--pace-off", "0.75"))
        L, out = self.run_tune(extra=("--pace-off", "0.75"))                    # default gap 10 min
        self.assertEqual(L[R1]["pace_off"]["reads"], 1)
        self.assertEqual(L[R1]["bid_size"], 4500)

    def test_a_read_10_min_later_counts(self):
        self.run_tune(extra=("--pace-off", "0.75"))
        cur = json.load(open(self.lst))
        cur["markets"][R1]["pace_off"]["last"] = iso(datetime.now(timezone.utc) - timedelta(minutes=11))
        json.dump(cur, open(self.lst, "w"))
        L, _ = self.run_tune(extra=("--pace-off", "0.75"))
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (0, 0))

    def test_a_read_over_the_line_resets_the_count(self):
        self.run_tune()
        self.proj[R1] = 0.80
        L, _ = self.run_tune()
        self.assertNotIn("pace_off", L[R1])
        self.proj[R1] = 0.31
        L, _ = self.run_tune()
        self.assertEqual(L[R1]["pace_off"]["reads"], 1)
        self.assertEqual(L[R1]["bid_size"], 4500)

    def test_not_before_hour_19(self):
        ps = iso(NOW - timedelta(hours=10))
        self.edit(R1, period_start=ps, added=f"scan {ps[:16]}Z (relit)")
        self.dash_period = ps
        for _ in range(3):
            L, _ = self.run_tune()
        self.assertNotIn("pace_off", L[R1])
        self.assertEqual(L[R1]["bid_size"], 4500)

    def test_a_market_listed_mid_period_gets_its_19_hours_from_the_listing(self):
        added = iso(NOW - timedelta(hours=5))
        self.edit(R1, added=f"scan {added[:16]}Z (new; ROI 0.1%/day)")
        for _ in range(3):
            L, _ = self.run_tune()
        self.assertNotIn("pace_off", L[R1])

    def test_only_markets_quoting_to_earn_are_judged(self):
        for over in ({"ustate": "unwinding"}, {"ustate": "unwinding, nothing resting"}, {"rest_ct": 0},
                     {"active": False}, {"est_src": "scan"}, {"period": "2026-11-25T05:00:00Z"}):
            self.setUp()
            self.row = {R1: over}
            for _ in range(3):
                L, _ = self.run_tune()
            self.assertNotIn("pace_off", L[R1], over)
            self.assertEqual(L[R1]["bid_size"], 4500, over)

    # ---- for the rest of the period
    def test_it_holds_for_the_period_as_the_pace_moves(self):
        self.run_tune()
        self.run_tune()
        self.proj[R1] = 1.50
        self.row = {R1: {"rest_ct": 0}}                                         # off: nothing rests
        L, _ = self.run_tune()
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (0, 0))
        self.assertIn("pre", L[R1]["pace_off"])

    def test_idempotent_no_rewrite(self):
        self.run_tune()
        L1, _ = self.run_tune()
        import time
        time.sleep(1.1)
        L2, out = self.run_tune()
        self.assertEqual(L1[R1], L2[R1])
        self.assertNotIn("WROTE", out)
        self.assertIn("1 off for the period (0 new)", out)

    def test_the_next_period_brings_its_size_back(self):
        self.run_tune()
        self.run_tune()
        self.edit(R1, period_start=PS_NEW, added=f"scan {PS_NEW[:16]}Z (relit; ROI 0.1%/day)")
        self.dash_period = PS_NEW
        L, out = self.run_tune()
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (4500, 0))
        self.assertNotIn("pace_off", L[R1])
        self.assertIn("WROTE", out)

    def test_dashboard_down_no_new_reads_and_the_offs_stand(self):
        self.run_tune()
        self.run_tune()                                                         # R1 off
        self.proj[R1], self.proj[R2] = 0.31, 0.40
        self.dash_up = False
        L, out = self.run_tune()
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (0, 0))
        self.assertNotIn("pace_off", L[R2])                                     # no read without the pace
        self.assertIn("pace unknown: no new reads", out)

    def test_dashboard_down_a_pending_read_stands(self):
        self.proj[R2] = 0.40
        self.run_tune()
        self.dash_up = False
        L, _ = self.run_tune()
        self.assertEqual(L[R2]["pace_off"]["reads"], 1)

    # ---- undo
    def test_kill_switch_undoes_every_off(self):
        self.run_tune()
        self.run_tune()
        L, out = self.run_tune(env="0")
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (4500, 0))
        self.assertNotIn("pace_off", L[R1])
        self.assertIn("pace off: off (PVD_PACE_OFF=0): 1 offs undone", out)

    def test_unset_undoes_every_off(self):
        self.run_tune()
        self.run_tune()
        L, out = self.run_tune(extra=())
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (4500, 0))
        self.assertNotIn("pace_off", L[R1])
        self.assertIn("pace off: off: 1 offs undone", out)

    def test_sizes_changed_by_hand_stand(self):
        self.run_tune()
        self.run_tune()
        self.edit(R1, bid_size=900, ask_size=0)                                 # a by-hand resize while off
        L, _ = self.run_tune(extra=())
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (900, 0))

    def test_a_pinned_market_is_left_alone(self):
        for _ in range(3):
            L, _ = self.run_tune(extra=("--pace-off", "0.75", "--pace-off-gap-min", "0", "--pin", f"{R1}:200"))
        self.assertNotIn("pace_off", L[R1])
        self.assertEqual(L[R1]["size"], 200)

    # ---- with the $ cap (Jack 2026-12-04, "Yes, all three": not judged while the cap holds it -- its pace
    # is the cut's; VT-RWAR read $0.73 at its $1k cut while averaging $1.12 for the week)
    def test_a_live_cut_is_not_judged(self):
        cap = ("--cap-usd", "100", "--pace-off", "0.75", "--pace-off-gap-min", "0")
        self.proj[R1] = 2.0                                                     # pacing past $1.30: cut
        self.rest = {R1: {"bid": [4500, 180.0], "ask": [0, 0.0]}}
        L, _ = self.run_tune(extra=cap)
        cut = (L[R1]["bid_size"], L[R1]["ask_size"])
        self.assertEqual(cut, (2500, 0))                                        # $100 at 4c
        self.proj[R1] = 0.31                                                    # the pace at the cut
        for _ in range(3):
            L, out = self.run_tune(extra=cap)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), cut)
        self.assertNotIn("pace_off", L[R1])
        self.assertIn("0 off for the period (0 new), 0 on a first read, 1 under the line not judged while the $ cap "
                      "holds them", out)
        self.assertNotIn("pace_off", L[R2])                                     # R2 ($0.90) as before
        self.proj[R1] = 0.90                                                    # over the line: not counted
        L, out = self.run_tune(extra=cap)
        self.assertIn("0 on a first read, 0 under the line not judged", out)

    def test_released_in_the_last_30_min_is_not_judged_then_it_is(self):
        cap = ("--cap-usd", "100", "--pace-off", "0.75", "--pace-off-gap-min", "0")
        rel = lambda m: {"period": PS, "since": iso(NOW - timedelta(hours=2)),
                         "released": iso(datetime.now(timezone.utc) - timedelta(minutes=m))}
        self.edit(R1, usd_cap=rel(10))
        for _ in range(2):
            L, _ = self.run_tune(extra=cap)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (4500, 0))
        self.assertNotIn("pace_off", L[R1])
        self.edit(R1, usd_cap=rel(31))
        for _ in range(2):
            L, _ = self.run_tune(extra=cap)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (0, 0))       # at its own size: judged
        self.assertIn("released", L[R1]["usd_cap"])

    def test_a_hard_market_with_steps_left_is_not_judged_and_at_the_max_it_is(self):
        f = os.path.join(self.d, "cap.json")
        json.dump({R1: 100}, open(f, "w"))
        hard = ("--cap-usd", "1000", "--cap-usd-file", f, "--cap-usd-file-hard", "--cap-usd-step", "500",
                "--pace-off", "0.75", "--pace-off-gap-min", "0")
        self.rest = {R1: {"bid": [2500, 100.0], "ask": [0, 0.0]}}
        for _ in range(3):
            L, _ = self.run_tune(extra=hard)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (2500, 0))   # cut to $100 at 4c
        self.assertTrue(L[R1]["usd_cap"]["hard"])
        self.assertNotIn("pace_off", L[R1])
        cur = json.load(open(self.lst))
        cur["markets"][R1]["usd_cap"]["lvl"] = 2500.0                           # stepped to the max
        json.dump(cur, open(self.lst, "w"))
        for _ in range(2):
            L, _ = self.run_tune(extra=hard)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (0, 0))
        self.assertEqual(L[R1]["pace_off"]["reads"], 2)
        # a hard market with the step off is judged as any other
        self.edit(R1, pace_off=None, usd_cap=None, bid_size=4500, ask_size=0)
        for _ in range(2):
            L, _ = self.run_tune(extra=hard[:5] + hard[7:])
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (0, 0))

    def test_an_own_step_is_judged_as_any_market_except_30_min_after_a_step(self):
        # (Jack 2026-12-04, "Yes, extend it") the own-size step works from $0.75: under it the pace-off's
        own = ("--cap-usd", "1000", "--cap-usd-step", "500", "--cap-usd-step-own", "0.75",
               "--pace-off", "0.75", "--pace-off-gap-min", "0")
        self.rest = {R1: {"bid": [4500, 180.0], "ask": [0, 0.0]}}
        self.proj[R1] = 0.80
        L, _ = self.run_tune(extra=own)
        self.assertTrue(L[R1]["usd_cap"]["own"])                                # its clock ($180 at 4c)
        self.assertNotIn("pace_off", L[R1])
        cur = json.load(open(self.lst))
        cur["markets"][R1]["usd_cap"].update({"lvl": 720.0, "steps": 1,
                                              "lvl_at": iso(datetime.now(timezone.utc) - timedelta(minutes=10))})
        json.dump(cur, open(self.lst, "w"))
        self.proj[R1] = 0.31                                                    # read 10 min after a step
        for _ in range(2):
            L, out = self.run_tune(extra=own)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (18000, 0))   # at its $720 level
        self.assertNotIn("pace_off", L[R1])
        self.assertIn("1 under the line not judged while the $ cap holds them", out)
        cur = json.load(open(self.lst))
        cur["markets"][R1]["usd_cap"]["lvl_at"] = iso(datetime.now(timezone.utc) - timedelta(minutes=31))
        json.dump(cur, open(self.lst, "w"))
        for _ in range(2):
            L, _ = self.run_tune(extra=own)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (0, 0))       # judged: off for the period
        self.assertEqual(L[R1]["pace_off"]["pre"], {"bid_size": 18000, "ask_size": 0})

    # ---- STEP BEFORE OFF (Jack 2026-12-23: "Change the general rule. Size should step up on any
    # markets. Not just .75 to 1"): with the own-size step from $0.01 a slow market steps first

    OWN_ANY = ("--cap-usd", "1000", "--cap-usd-step", "500", "--cap-usd-step-own", "0.01",
               "--pace-off", "0.75", "--pace-off-gap-min", "0")

    def _age(self, minutes, **kw):
        cur = json.load(open(self.lst))
        t_ = iso(datetime.now(timezone.utc) - timedelta(minutes=minutes))
        cur["markets"][R1]["usd_cap"].update({"since": t_, "lvl_at": t_, **kw})
        json.dump(cur, open(self.lst, "w"))

    def test_a_slow_market_steps_to_the_most_before_the_pace_off_judges_it(self):
        self.proj[R1] = 0.31                                                    # 30 h in, under both lines
        self.rest = {R1: {"bid": [4500, 180.0], "ask": [0, 0.0]}}               # $180 at 4c
        for _ in range(3):                                                      # reads enough to turn it off
            L, out = self.run_tune(extra=self.OWN_ANY)
        self.assertNotIn("pace_off", L[R1])
        self.assertTrue(L[R1]["usd_cap"]["own"])
        self.assertIn("1 under the line not judged while the $ cap holds them", out)
        for want in (680, 1180, 1680, 2180, 2500):
            self._age(31)
            L, _ = self.run_tune(extra=self.OWN_ANY)
            self.assertEqual(L[R1]["usd_cap"]["lvl"], want)
            self.assertNotIn("pace_off", L[R1])
            self.rest[R1] = {"bid": [L[R1]["bid_size"], L[R1]["bid_size"] * 0.04], "ask": [0, 0.0]}
        for _ in range(2):                                                      # 30 min at the most: not yet
            L, _ = self.run_tune(extra=self.OWN_ANY)
        self.assertNotIn("pace_off", L[R1])
        self._age(31)
        for _ in range(2):                                                      # nothing left to step: judged
            L, _ = self.run_tune(extra=self.OWN_ANY)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (0, 0))
        self.assertIn("pace_off", L[R1])

    def test_a_market_that_cannot_step_is_judged_after_two_clocks(self):
        self.proj[R1] = 0.31
        self.rest = {R1: {"bid": [500, 20.0], "ask": [0, 0.0]}}                 # under half its $180: no step
        self.run_tune(extra=self.OWN_ANY)
        self._age(45)
        for _ in range(2):
            L, _ = self.run_tune(extra=self.OWN_ANY)
        self.assertNotIn("pace_off", L[R1])
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        self._age(61)
        for _ in range(2):
            L, _ = self.run_tune(extra=self.OWN_ANY)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (0, 0))

    def test_a_pace_out_of_the_steps_band_is_judged_as_before(self):
        # the band from $0.75 (the 12/04 rule): $0.31 is the pace-off's, its clock and level or not
        self.rest = {R1: {"bid": [4500, 180.0], "ask": [0, 0.0]}}
        own75 = tuple("0.75" if x == "0.01" else x for x in self.OWN_ANY)
        self.proj[R1] = 0.80
        self.run_tune(extra=own75)
        self._age(31, lvl=720.0, steps=1)
        self.proj[R1] = 0.31
        for _ in range(2):
            L, _ = self.run_tune(extra=own75)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (0, 0))

    def test_a_market_already_off_stays_off_under_the_wider_band(self):
        for _ in range(2):
            L, _ = self.run_tune()
        self.assertIn("pace_off", L[R1])
        self.rest = {R1: {"bid": [4500, 180.0], "ask": [0, 0.0]}}
        for _ in range(2):
            L, _ = self.run_tune(extra=self.OWN_ANY)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (0, 0))

    # ---- WHAT IT DID (P4, 2026-12-04: "it reports what it did instead of asking")
    def test_each_new_off_is_recorded_once(self):
        log = os.path.join(self.d, "w", "pace_off.jsonl")
        ex = ("--pace-off", "0.75", "--pace-off-gap-min", "0", "--pace-off-log", log)
        _L, out = self.run_tune(extra=ex)
        self.assertFalse(os.path.exists(log))                                  # a first read: no off
        self.assertNotIn("PACE OFF:", out)
        _L, out = self.run_tune(extra=ex)
        rows = [json.loads(x) for x in open(log, encoding="utf-8")]
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["ticker"], r["proj"], r["reads"], r["period"], r["under"]), (R1, 0.31, 2, PS, 0.75))
        self.assertEqual(r["pre"], {"bid_size": 4500, "ask_size": 0})
        self.assertGreaterEqual(r["hours_in"], 29.9)
        self.assertIn(f"PACE OFF: 1 market(s) off for the period, recorded in {log}", out)
        # the next run keeps the off and records nothing new
        _L, out = self.run_tune(extra=ex)
        self.assertEqual(len(open(log, encoding="utf-8").read().splitlines()), 1)
        self.assertNotIn("PACE OFF:", out)

    def test_the_record_sits_beside_the_wave_history(self):
        hist = os.path.join(self.d, "wave", "history.json")
        ex = ("--pace-off", "0.75", "--pace-off-gap-min", "0", "--bank-hist", hist)
        self.run_tune(extra=ex)
        self.run_tune(extra=ex)
        self.assertEqual(len(open(os.path.join(self.d, "wave", "pace_off.jsonl"), encoding="utf-8")
                             .read().splitlines()), 1)
        # "" = no record (the offs stand all the same)
        self.proj[R2] = 0.20
        L, out = self.run_tune(extra=ex + ("--pace-off-log", ""))
        L, out = self.run_tune(extra=ex + ("--pace-off-log", ""))
        self.assertEqual((L[R2]["bid_size"], L[R2]["ask_size"]), (0, 0))
        self.assertEqual(len(open(os.path.join(self.d, "wave", "pace_off.jsonl"), encoding="utf-8")
                             .read().splitlines()), 1)
        self.assertNotIn("PACE OFF:", out)


if __name__ == "__main__":
    unittest.main()
