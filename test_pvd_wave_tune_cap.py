"""--cap-usd tests for pvd_wave_tune.py (temp list, stubbed touches and dashboard; no network).
Jack 2026-12-02: "If any market quoting more than $500 worth of contracts and pacing above early bank
payout threshold, move it down to $500"."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import importlib.util, io, json, os, sys, tempfile, unittest
from unittest import mock
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
R1, R2 = "KXRPRESPRIMARY-28IA-JDV", "KXRPRESPRIMARY-28IA-MRUB"
PS = "2026-12-02T05:00:00Z"


def load():
    spec = importlib.util.spec_from_file_location("pvd_wave_tune_cap_t", os.path.join(HERE, "pvd_wave_tune.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def entry(**kw):
    e = {"bid_max": 45, "ask_min": 46, "size": 1000, "stop": "2099-01-01T00:00:00Z", "period_start": PS,
         "follow_book": True}
    e.update(kw)
    return e


def usd(e, touch):
    yb, ya = touch[0], touch[1]
    b = 0 if e.get("bid_size") == 0 else int(e.get("bid_size") or e.get("size"))
    a = 0 if e.get("ask_size") == 0 else int(e.get("ask_size") or e.get("size"))
    return (b * yb + a * (100 - ya)) / 100.0


class CapTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.lst = os.path.join(self.d, "list.json")
        json.dump({"markets": {R1: entry(), R2: entry()}}, open(self.lst, "w"))
        self.touch = {R1: (40.0, 42.0, 0.0), R2: (40.0, 42.0, 0.0)}
        self.proj = {R1: 2.50, R2: 1.20}
        self.dash_up = True
        self.dash_period = PS
        self.est_src = "bot"
        self.pos = {}
        # what each market RESTS on Kalshi now: {ticker: {"bid": [contracts, $], "ask": [...]}}
        self.rest = {R1: {"bid": [1000, 400.0], "ask": [1000, 580.0]}, R2: {"bid": [1000, 400.0], "ask": [1000, 580.0]}}
        self.rest_fails = False
        self.row = {}                    # per-ticker overrides of the dashboard row

    def run_tune(self, extra=("--cap-usd", "500"), env=None):
        mod = load()
        mod.LIST, mod.LOCK = self.lst, os.path.join(self.d, "scan.lock")
        mod.CORR_STATUS = os.path.join(self.d, "corr_groups.json")
        mod.read_touches = lambda ts_: (dict(self.touch), 0)

        def dash(url):
            if not self.dash_up:
                raise OSError("connection refused")
            return {"now": datetime.now(timezone.utc).isoformat(),
                    "rows": [dict({"ticker": t, "period": self.dash_period, "proj_period": p, "period_est": 0.2,
                                   "est_src": self.est_src, "pos": self.pos.get(t, 0), "active": True,
                                   "rest_ct": 1000, "ustate": ""}, **(self.row.get(t) or {}))
                             for t, p in self.proj.items()]}
        mod.read_dash = dash

        def rest():
            if self.rest_fails:
                raise OSError("read failed")
            return json.loads(json.dumps(self.rest))
        mod.read_resting_usd = rest
        old, sys.argv = sys.argv, ["x", "--series", "KXRPRESPRIMARY", "--since", "2026-11-13T17:30:00Z", "--write",
                                   "--bank-url", "http://127.0.0.1:1/data", *extra]
        old_env = os.environ.get("PVD_CAP_USD")
        if env is not None:
            os.environ["PVD_CAP_USD"] = env
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                self.assertEqual(mod.main(), 0)
        finally:
            sys.argv = old
            if env is not None:
                if old_env is None:
                    os.environ.pop("PVD_CAP_USD", None)
                else:
                    os.environ["PVD_CAP_USD"] = old_env
        with open(self.lst) as fh:
            return json.load(fh)["markets"], buf.getvalue()

    def test_a_market_pacing_past_the_threshold_is_cut_to_500_and_one_under_is_not(self):
        L, out = self.run_tune()
        # R1: 1000 x 40c + 1000 x 58c = $980 -> x 500/980: 510 a side, $499.80
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (510, 510))
        self.assertLessEqual(usd(L[R1], self.touch[R1]), 500.0)
        self.assertEqual(L[R1]["usd_cap"]["pre"], {"bid_size": None, "ask_size": None})
        self.assertEqual(L[R1]["size"], 1000)
        # R2 paces $1.20, under $1.30: untouched
        self.assertNotIn("bid_size", L[R2])
        self.assertNotIn("usd_cap", L[R2])
        self.assertIn("$ cap $500 (pacing >= $1.30, resting more): 1 capped (1 new, 0 re-cut 60+ min after a release, "
                      "$480 cut by the touch)", out)
        self.assertEqual(L[R1]["usd_cap"]["rest_usd"], 980.0)
        self.assertIn("resting $980 on Kalshi", L[R1]["usd_cap"]["why"])

    def test_a_market_on_its_own_cap_is_cut_to_that(self):
        # Jack 2026-12-04 "Yes, size up the 32" (cap $1.5k for those markets): R1 on the file at
        # $800 is cut to $800, not the wave's $500; a series entry covers R2 the same way
        f = os.path.join(self.d, "cap.json")
        json.dump({R1: 800}, open(f, "w"))
        L, out = self.run_tune(extra=("--cap-usd", "500", "--cap-usd-file", f))
        # R1: $980 -> x 800/980: 816 a side, $799.68
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (816, 816))
        self.assertLessEqual(usd(L[R1], self.touch[R1]), 800.0)
        self.assertGreater(usd(L[R1], self.touch[R1]), 500.0)
        self.assertIn("1 market(s)/series on their own cap", out)
        # a series entry: R1's $980 is under its series' $1,000 -- nothing cut
        json.dump({"KXRPRESPRIMARY": 1000, R2: 300}, open(f, "w"))
        self.setUp()
        L, out = self.run_tune(extra=("--cap-usd", "500", "--cap-usd-file", f))
        self.assertNotIn("bid_size", L[R1])
        self.assertNotIn("usd_cap", L[R1])
        # unreadable file: the wave's cap for every market
        open(f, "w").write("{not json")
        self.setUp()
        L, out = self.run_tune(extra=("--cap-usd", "500", "--cap-usd-file", f))
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (510, 510))
        self.assertIn("$ cap file unreadable", out)

    def test_hard_a_market_in_the_file_is_cut_by_its_listing_at_any_pace_and_never_released(self):
        # Jack 2026-12-04 "Yes, list at $1.5k": a released giant listed at $7-11k pushed its name over the
        # bot's $75k name bid cap and rested NOTHING, so the paced cap (resting > $X) never cut it back
        f = os.path.join(self.d, "cap.json")
        json.dump({R1: 800}, open(f, "w"))
        hard = ("--cap-usd", "500", "--cap-usd-file", f, "--cap-usd-file-hard")
        self.proj[R1] = 0.50                               # under the bank line and the release
        self.rest[R1] = {"bid": [0, 0.0], "ask": [0, 0.0]}  # resting nothing
        L, _ = self.run_tune(extra=("--cap-usd", "500", "--cap-usd-file", f))
        self.assertNotIn("bid_size", L[R1])                # the paced cap: not cut
        L, out = self.run_tune(extra=hard)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (816, 816))
        self.assertTrue(L[R1]["usd_cap"]["hard"])
        self.assertIn("HARD by the listing", out)
        self.assertNotIn("bid_size", L[R2])                # not in the file: the paced rule (R2 paces $1.20)
        # never released, however long and however low it paces
        L[R1]["usd_cap"]["since"] = (datetime.now(timezone.utc) - timedelta(minutes=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
        json.dump({"markets": L}, open(self.lst, "w"))
        L, out = self.run_tune(extra=hard)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (816, 816))
        self.assertNotIn("released", L[R1]["usd_cap"])
        self.assertIn("0 released", out)
        # dashboard down: still cut (the listing is the test)
        self.dash_up = False
        L, _ = self.run_tune(extra=hard)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (816, 816))
        # a market released before the flag was on is cut at once, not after the re-cut wait
        self.dash_up = True
        self.setUp()
        L, _ = self.run_tune()                             # cut at $2.50 (the paced rule)
        self.assertEqual(L[R1]["bid_size"], 510)
        self.proj[R1] = 1.05
        stamp = (datetime.now(timezone.utc) - timedelta(minutes=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
        L[R1]["usd_cap"]["since"] = stamp
        json.dump({"markets": L}, open(self.lst, "w"))
        L, _ = self.run_tune()
        self.assertIn("released", L[R1]["usd_cap"])
        self.assertNotIn("bid_size", L[R1])
        json.dump({R1: 800}, open(f, "w"))
        L, _ = self.run_tune(extra=hard)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (816, 816))
        self.assertEqual(L[R1]["usd_cap"].get("flips"), 1)
        # flag off again: back to the paced rule (released 1 h after the hard cut is judged afresh)
        L, out = self.run_tune(extra=("--cap-usd", "500", "--cap-usd-file", f))
        self.assertNotIn("HARD", out)

    def _back(self, L, t, key, minutes=31):
        L[t]["usd_cap"][key] = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        json.dump({"markets": L}, open(self.lst, "w"))

    def _cent_minimum(self, **kw):
        """Kalshi's $0.01 minimum on since before the fixture's period (payout_floor's switch)."""
        import payout_floor
        for name, val in (("load", lambda *a, **k: False),
                          ("_sw", payout_floor.Switch(datetime(2026, 12, 1, tzinfo=timezone.utc), **kw))):
            p = mock.patch.object(payout_floor, name, val)
            p.start()
            self.addCleanup(p.stop)

    def test_under_the_one_cent_minimum_a_hard_market_takes_no_step(self):
        # Jack 2026-12-30: "Yes", to "stop the steps and top-ups that exist to cross $1 and keep
        # sizes where they are"
        f = os.path.join(self.d, "cap.json")
        json.dump({R1: 800}, open(f, "w"))
        self.proj[R1] = 0.60
        self._cent_minimum()
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (816, 816))   # its listing cut, as ever
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        L, out = self.run_tune(extra=self._step_args(f))
        self.assertNotIn("lvl", L[R1]["usd_cap"])                              # 31 min on, pacing $0.60: no step
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (816, 816))
        self.assertIn("2 in a period under Kalshi's $0.01 minimum: no size step to reach $1 there", out)

    def test_under_the_one_cent_minimum_no_own_size_step_and_no_limit_step(self):
        self.proj[R1] = 0.80
        self._cent_minimum()
        L, _ = self.run_tune(extra=self._own())
        self.assertNotIn("usd_cap", L[R1])                                     # not even its clock
        self.assertNotIn("bid_size", L[R1])
        self._lists_more_than_it_may_rest()
        L, _ = self.run_tune(extra=self._limit())
        self._age(L)
        L, out = self.run_tune(extra=self._limit())
        self.assertNotIn("usd_max", L[R1])                                     # its $ limit stays at the base
        self.assertIn("limit over $500 on 0 (0 stepped)", out)
        # ...and with the wave rules kept (payout_floor.py set --no-wave-rules) it steps as today
        self._cent_minimum(wave=None)
        self.proj[R1] = 0.80
        self.rest[R1] = {"bid": [1000, 400.0], "ask": [1000, 580.0]}
        L, _ = self.run_tune(extra=self._own())
        self.assertTrue(L[R1]["usd_cap"]["own"])

    def _step_args(self, f, *more):
        return ("--cap-usd", "500", "--cap-usd-file", f, "--cap-usd-file-hard", "--cap-usd-step", "500", *more)

    def test_step_a_hard_market_under_1_steps_up_500_to_2500_and_is_listed_at_its_level(self):
        # Jack 2026-12-04: "can go up to $2.5k if needed" (after "Yes, list at $1.5k")
        f = os.path.join(self.d, "cap.json")
        json.dump({R1: 800}, open(f, "w"))
        self.proj[R1] = 0.60
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (816, 816))   # cut to $800; no step on the cut's run
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertNotIn("lvl", L[R1]["usd_cap"])                              # < 30 min at its level
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        L, out = self.run_tune(extra=self._step_args(f))
        # $800 -> $1,300: R1 lists $980 at its own sizes, so it is sized UP to $1,300 (x 1300/980)
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1300)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (1326, 1326))
        self.assertIn("1 stepped", out)
        L, _ = self.run_tune(extra=self._step_args(f))                         # the clock starts again
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1300)
        self.assertEqual(L[R1]["bid_size"], 1326)
        for want, size in ((1800, 1836), (2300, 2346), (2500, 2551), (2500, 2551)):
            n_ = L[R1]["bid_size"]                                         # (it rests what it lists)
            self.rest[R1] = {"bid": [n_, n_ * 0.40], "ask": [n_, n_ * 0.58]}
            self._back(L, R1, "lvl_at")
            L, _ = self.run_tune(extra=self._step_args(f))
            self.assertEqual(L[R1]["usd_cap"]["lvl"], want)
            self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (size, size))
        self.assertEqual(L[R1]["usd_cap"]["steps"], 4)
        self.assertNotIn("bid_size", L[R2])                                    # not in the file
        # pacing back over $1: it stays where it is (steps only go up)
        self.proj[R1] = 3.0
        self._back(L, R1, "lvl_at")
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 2500)
        # step off: the level is dropped, the file's cap again
        L, _ = self.run_tune(extra=("--cap-usd", "500", "--cap-usd-file", f, "--cap-usd-file-hard"))
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (816, 816))
        self.assertNotIn("lvl", L[R1]["usd_cap"])

    def test_step_holds_on_the_name_room_on_nothing_resting_and_over_1(self):
        f = os.path.join(self.d, "cap.json")
        json.dump({R1: 800}, open(f, "w"))
        self.proj[R1] = 0.60
        L, _ = self.run_tune(extra=self._step_args(f))
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        # the name (KXRPRESPRIMARY ...-JDV) rests $400 of bids: + $500 passes a $800 room
        L, out = self.run_tune(extra=self._step_args(f, "--cap-usd-step-name-room", "800"))
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        self.assertEqual(L[R1]["bid_size"], 816)
        self.assertIn("1 held by the name room", out)
        # resting under half its level: its pace is not the level's
        self.rest[R1] = {"bid": [300, 120.0], "ask": [300, 174.0]}
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        # pacing $1 or more: not needed
        self.rest[R1] = {"bid": [816, 326.4], "ask": [816, 473.3]}
        self.proj[R1] = 1.00
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        # the pace is the bot's own estimate only
        self.proj[R1], self.est_src = 0.60, "scan"
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        self.est_src = "bot"
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1300)

    def test_step_a_market_listing_under_its_cap_is_held_and_steps_from_what_it_lists(self):
        # the 32's sized-up markets list under their $1.5k: nothing to cut, but under $1 they need more too
        f = os.path.join(self.d, "cap.json")
        json.dump({R1: 1500}, open(f, "w"))
        self.proj[R1] = 0.60
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertNotIn("bid_size", L[R1])                                    # $980 < $1,500: nothing to cut
        self.assertIn("nothing to cut", L[R1]["usd_cap"]["why"])               # but held: its clock runs
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        L, out = self.run_tune(extra=self._step_args(f))
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1480)                        # $980 + $500
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (1510, 1510))  # x 1480/980
        # without the step it is never held (as before)
        self.setUp()
        L, _ = self.run_tune(extra=("--cap-usd", "500", "--cap-usd-file", f, "--cap-usd-file-hard"))
        self.assertNotIn("usd_cap", L[R1])

    def test_step_clock_starts_when_a_market_goes_on_the_file(self):
        # 12/04 sandbox: the 42 flippers, held since their $1k cut (an old "since"), stepped $1.5k -> $2k
        # on their first run on the file, on a pace measured at $1k
        L, _ = self.run_tune()                                                 # the paced cut ($500)
        self.assertEqual(L[R1]["bid_size"], 510)
        self._back(L, R1, "since", minutes=120)
        self.proj[R1] = 0.60
        f = os.path.join(self.d, "cap.json")
        json.dump({R1: 800}, open(f, "w"))
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (816, 816))   # on the file: $800, no step
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        L, _ = self.run_tune(extra=self._step_args(f))                         # still < 30 min at $800
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        json.dump({R1: 900}, open(f, "w"))                                     # the file's $ changes: clock again
        self._back(L, R1, "lvl_at")
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        self._back(L, R1, "lvl_at")
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1400)                        # $900 + $500

    def test_step_level_carries_into_the_next_period_and_its_clock_starts_again(self):
        f = os.path.join(self.d, "cap.json")
        json.dump({R1: 800}, open(f, "w"))
        self.proj[R1] = 0.60
        L, _ = self.run_tune(extra=self._step_args(f))
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1300)
        self._back(L, R1, "lvl_at", minutes=120)
        self.dash_period = "2026-12-09T05:00:00Z"
        for t in L:
            L[t]["period_start"] = "2026-12-09T05:00:00Z"
        json.dump({"markets": L}, open(self.lst, "w"))
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertEqual(L[R1]["usd_cap"]["period"], "2026-12-09T05:00:00Z")
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1300)                        # carried, not stepped
        self.assertEqual(L[R1]["bid_size"], 1326)
        L, _ = self.run_tune(extra=self._step_args(f))                         # lvl_at is old, the period's record new
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1300)

    def test_a_level_the_scan_carries_onto_a_relit_entry_lists_there(self):
        # Jack 2026-12-06 ("yes, build it"): the scan relists a market for its new period as a FRESH entry
        # (its own sizes, no "pre"/"set"/"period"), carrying only the hard level's record
        # (pvd_scan.LVL_KEYS). The tune lists it AT its level on its first run, its clock afresh.
        f = os.path.join(self.d, "cap.json")
        json.dump({R1: 800}, open(f, "w"))
        self.proj[R1] = 0.60
        self.dash_period = "2026-12-09T05:00:00Z"
        old_at = (datetime.now(timezone.utc) - timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        rec = {"lvl": 1300.0, "lvl_at": old_at, "lvl_why": "x", "steps": 1, "cap": 800.0}
        json.dump({"markets": {R1: entry(period_start="2026-12-09T05:00:00Z", usd_cap=dict(rec)),
                               R2: entry(period_start="2026-12-09T05:00:00Z")}}, open(self.lst, "w"))
        L, out = self.run_tune(extra=self._step_args(f))
        uc = L[R1]["usd_cap"]
        self.assertEqual((uc["lvl"], uc["period"], uc["steps"], uc["lvl_at"]),
                         (1300, "2026-12-09T05:00:00Z", 1, old_at))           # carried, not stepped
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (1326, 1326))   # $980 sized UP to $1,300
        # ...and its step clock starts with the period: no step in the period's first 30 min
        L, _ = self.run_tune(extra=self._step_args(f))
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1300)
        # the same record without the step on: the level is dropped, the file's $800 cut
        json.dump({"markets": {R1: entry(period_start="2026-12-09T05:00:00Z", usd_cap=dict(rec))}},
                  open(self.lst, "w"))
        L, _ = self.run_tune(extra=("--cap-usd", "500", "--cap-usd-file", f, "--cap-usd-file-hard"))
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        self.assertEqual(L[R1]["bid_size"], 816)

    def test_idempotent_no_rewrite(self):
        L1, _ = self.run_tune()
        L2, out = self.run_tune()
        self.assertEqual(L1[R1], L2[R1])
        self.assertNotIn("WROTE", out)                  # nothing changed: nothing written
        self.assertIn("1 capped (0 new", out)

    def test_a_held_cut_is_not_rewritten_a_second_later(self):
        # each 15-min pass re-stamped every held cut's note, so the list was rewritten every pass
        import time
        L1, _ = self.run_tune()
        time.sleep(1.1)
        L2, out = self.run_tune()
        self.assertEqual(L2[R1]["usd_cap"], L1[R1]["usd_cap"])
        self.assertNotIn("WROTE", out)

    def test_it_holds_for_the_period_as_the_pace_moves(self):
        self.run_tune()
        self.proj[R1] = 1.15                               # under $1.30 but over the $1.10 release
        L, _ = self.run_tune()
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (510, 510))
        self.touch[R1] = (5.0, 60.0, 0.0)                  # 1000 x 5 + 1000 x 40 = $450: under, nothing cut
        L, _ = self.run_tune()
        self.assertNotIn("bid_size", L[R1])
        self.assertIn("nothing to cut", L[R1]["usd_cap"]["why"])
        self.touch[R1] = (40.0, 42.0, 0.0)                 # back over: cut again though it paces $1.15
        L, _ = self.run_tune()
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (510, 510))

    def test_released_under_1_10_after_30_min_and_not_cut_again_this_period(self):
        self.run_tune()
        self.proj[R1] = 1.05
        L, _ = self.run_tune()                             # < 30 min since the cut: held
        self.assertEqual(L[R1]["bid_size"], 510)
        L[R1]["usd_cap"]["since"] = (datetime.now(timezone.utc) - timedelta(minutes=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
        json.dump({"markets": L}, open(self.lst, "w"))
        L, out = self.run_tune()
        self.assertNotIn("bid_size", L[R1])
        self.assertEqual(L[R1]["size"], 1000)
        self.assertIn("released", L[R1]["usd_cap"])
        self.assertIn("1 released under $1.10", out)
        self.proj[R1] = 3.0
        L, _ = self.run_tune()
        self.assertNotIn("bid_size", L[R1])                # released for the period
        self.dash_period = "2026-12-09T05:00:00Z"          # (a row of another period is not this one's pace)
        for t in L:
            L[t]["period_start"] = "2026-12-09T05:00:00Z"  # a new period: judged afresh
        json.dump({"markets": L}, open(self.lst, "w"))
        L, _ = self.run_tune()
        self.assertEqual(L[R1]["bid_size"], 510)

    def _release(self, mins_ago=61):
        """cut R1, then release it (paced $1.05 31 min after the cut), the release stamped mins_ago."""
        L, _ = self.run_tune()
        if "set" in L[R1]["usd_cap"]:
            L[R1]["usd_cap"]["since"] = (datetime.now(timezone.utc) - timedelta(minutes=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
            json.dump({"markets": L}, open(self.lst, "w"))
        self.proj[R1] = 1.05
        L, _ = self.run_tune()
        self.assertIn("released", L[R1]["usd_cap"])
        self.assertNotIn("bid_size", L[R1])
        L[R1]["usd_cap"]["released"] = (datetime.now(timezone.utc) - timedelta(minutes=mins_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
        json.dump({"markets": L}, open(self.lst, "w"))
        return L

    def test_recut_an_hour_after_the_release_when_it_qualifies_again(self):
        # Jack 2026-12-02: "yes recut, 1 hour after their releave, and allow it to flip back and forth"
        self._release(mins_ago=59)
        self.proj[R1] = 3.0
        L, out = self.run_tune()                           # 59 min after the release: still released
        self.assertNotIn("bid_size", L[R1])
        self.assertIn("released", L[R1]["usd_cap"])
        L[R1]["usd_cap"]["released"] = (datetime.now(timezone.utc) - timedelta(minutes=61)).strftime("%Y-%m-%dT%H:%M:%SZ")
        json.dump({"markets": L}, open(self.lst, "w"))
        L, out = self.run_tune()                           # 61 min: judged afresh, cut again
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (510, 510))
        self.assertEqual(L[R1]["usd_cap"]["flips"], 1)
        self.assertNotIn("released", L[R1]["usd_cap"])
        self.assertIn("1 capped (0 new, 1 re-cut 60+ min after a release", out)
        L2, out2 = self.run_tune()                         # held from then on, no churn
        self.assertEqual(L2[R1], L[R1])
        self.assertNotIn("WROTE", out2)

    def test_it_flips_back_and_forth(self):
        self._release()
        self.proj[R1] = 3.0
        L, _ = self.run_tune()                             # re-cut 1
        self.assertEqual(L[R1]["usd_cap"]["flips"], 1)
        self.proj[R1] = 1.05
        L[R1]["usd_cap"]["since"] = (datetime.now(timezone.utc) - timedelta(minutes=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
        json.dump({"markets": L}, open(self.lst, "w"))
        L, _ = self.run_tune()                             # released again, the flip count kept
        self.assertIn("released", L[R1]["usd_cap"])
        self.assertEqual(L[R1]["usd_cap"]["flips"], 1)
        self.assertIn("judged afresh after 60 min", L[R1]["usd_cap"]["why"])
        L[R1]["usd_cap"]["released"] = (datetime.now(timezone.utc) - timedelta(minutes=61)).strftime("%Y-%m-%dT%H:%M:%SZ")
        json.dump({"markets": L}, open(self.lst, "w"))
        self.proj[R1] = 2.0
        L, _ = self.run_tune()                             # re-cut 2
        self.assertEqual(L[R1]["bid_size"], 510)
        self.assertEqual(L[R1]["usd_cap"]["flips"], 2)

    # ---- FLIP -> STEP (Jack 2026-12-04, "Yes, all three": a cut market pacing under $1.10 steps up $500,
    # to $2.5k at most, instead of bouncing back to full size)
    def _fs(self, *more):
        return ("--cap-usd", "500", "--cap-usd-step", "500", "--cap-usd-step-max", "1500", *more)

    def _big(self):
        """R1 listed $2,940 (3000 a side, bid 40c / ask 58c), resting $980."""
        cur = json.load(open(self.lst))
        cur["markets"][R1]["size"] = 3000
        json.dump(cur, open(self.lst, "w"))

    def test_flip_step_a_cut_under_1_10_steps_up_instead_of_a_release_and_is_released_at_the_max(self):
        self._big()
        L, _ = self.run_tune(extra=self._fs())
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (510, 510))      # $2,940 -> $500
        self.proj[R1] = 1.05
        self._back(L, R1, "since")
        L, out = self.run_tune(extra=self._fs())
        self.assertNotIn("released", L[R1]["usd_cap"])
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1000)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (1020, 1020))    # 3000 x 1000/2940
        self.assertIn("instead of a release", L[R1]["usd_cap"]["lvl_why"])
        self.assertIn("flip -> step $500 under $1.10 to $1,500: 1 stepped, 1 cut(s) above $500, "
                      "0 held by the name room", out)
        L, _ = self.run_tune(extra=self._fs())                                     # < 30 min since the step
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1000)
        self.assertEqual(L[R1]["bid_size"], 1020)
        self._back(L, R1, "lvl_at")
        L, _ = self.run_tune(extra=self._fs())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1500)
        self.assertEqual(L[R1]["bid_size"], 1530)
        self.assertEqual(L[R1]["usd_cap"]["steps"], 2)
        L, _ = self.run_tune(extra=self._fs())                                     # at the max < 30 min: held
        self.assertEqual(L[R1]["bid_size"], 1530)
        self.assertNotIn("released", L[R1]["usd_cap"])
        self._back(L, R1, "lvl_at")
        L, out = self.run_tune(extra=self._fs())                                   # at the max 30+ min: released
        self.assertNotIn("bid_size", L[R1])
        self.assertIn("released", L[R1]["usd_cap"])
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1500)                            # the level kept
        self.assertIn("at its $1,500 level, the most", L[R1]["usd_cap"]["why"])
        self.assertIn("1 released under $1.10", out)
        # re-cut an hour later at its level, not the wave's $500
        self.proj[R1] = 3.0
        L[R1]["usd_cap"]["released"] = (datetime.now(timezone.utc) - timedelta(minutes=61)).strftime("%Y-%m-%dT%H:%M:%SZ")
        json.dump({"markets": L}, open(self.lst, "w"))
        L, _ = self.run_tune(extra=self._fs())
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (1530, 1530))
        self.assertEqual(L[R1]["usd_cap"]["flips"], 1)
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1500)
        self.assertNotIn("bid_size", L[R2])                                        # R2 never cut

    def test_flip_step_over_1_10_holds_its_level_and_a_new_period_starts_at_the_cap(self):
        self._big()
        self.run_tune(extra=self._fs())
        self.proj[R1] = 1.05
        L = json.load(open(self.lst))["markets"]
        self._back(L, R1, "since")
        L, _ = self.run_tune(extra=self._fs())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1000)
        self.proj[R1] = 1.20                                                       # over $1.10 at $1k: stays there
        self._back(L, R1, "lvl_at")
        L, _ = self.run_tune(extra=self._fs())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1000)
        self.assertEqual(L[R1]["bid_size"], 1020)
        self.assertNotIn("released", L[R1]["usd_cap"])
        L2, out2 = self.run_tune(extra=self._fs())                                 # no churn
        self.assertEqual(L2[R1], L[R1])
        self.assertNotIn("WROTE", out2)
        # a new period: judged afresh at the wave's cap
        self.proj[R1] = 2.5
        self.dash_period = "2026-12-09T05:00:00Z"
        for t in L2:
            L2[t]["period_start"] = "2026-12-09T05:00:00Z"
        json.dump({"markets": L2}, open(self.lst, "w"))
        L, _ = self.run_tune(extra=self._fs())
        self.assertEqual(L[R1]["bid_size"], 510)
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        # the step off: flips as before (the 12/02 rule)
        self.proj[R1] = 1.05
        self._back(L, R1, "since")
        L, _ = self.run_tune()
        self.assertIn("released", L[R1]["usd_cap"])

    def test_flip_step_holds_on_nothing_resting_and_on_the_name_room(self):
        self._big()
        self.run_tune(extra=self._fs())
        self.proj[R1] = 1.05
        self.rest[R1] = {"bid": [100, 40.0], "ask": [100, 58.0]}                   # $98: under half its $500
        L = json.load(open(self.lst))["markets"]
        self._back(L, R1, "since")
        L, _ = self.run_tune(extra=self._fs())
        self.assertNotIn("lvl", L[R1]["usd_cap"])                                  # not stepped
        self.assertNotIn("released", L[R1]["usd_cap"])                             # nor released: held at $500
        self.assertEqual(L[R1]["bid_size"], 510)
        self.rest[R1] = {"bid": [1000, 400.0], "ask": [1000, 580.0]}
        L, out = self.run_tune(extra=self._fs("--cap-usd-step-name-room", "500"))  # $400 + $500 > $500
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        self.assertIn("1 held by the name room", out)
        L, _ = self.run_tune(extra=self._fs())                                     # the default room: stepped
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1000)

    # ---- OWN-SIZE STEP (Jack 2026-12-04, "Yes, extend it": a market no cap holds that paces under $1 at
    # its own size steps up $500 too, to $2.5k -- 6 of the 2028 wave's 30 under $1 at 19:12Z were never cut)
    def _own(self, *more):
        return ("--cap-usd", "500", "--cap-usd-step", "500", "--cap-usd-step-own", "0.75", *more)

    def _own_stepped(self):
        """R1 ($980 at its own size, pacing $0.80): its clock, then its first step to $1,480."""
        self.proj[R1] = 0.80
        L, _ = self.run_tune(extra=self._own())
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        L, out = self.run_tune(extra=self._own())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1480)
        return L, out

    def test_own_step_a_market_under_1_at_its_own_size_steps_500_to_the_max(self):
        self.proj[R1] = 0.80
        L, out = self.run_tune(extra=self._own())
        self.assertTrue(L[R1]["usd_cap"]["own"])                               # its clock: nothing changed
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        self.assertNotIn("bid_size", L[R1])
        self.assertIn("own-size step clock", L[R1]["usd_cap"]["why"])
        self.assertNotIn("usd_cap", L[R2])                                     # R2 paces $1.20
        self.assertIn("; own-size step $500 from $0.75 to under $1.00 (to $2,500): 1 on it (clock or level), "
                      "0 stepped, 0 held by the name room", out)
        L, _ = self.run_tune(extra=self._own())
        self.assertNotIn("lvl", L[R1]["usd_cap"])                              # < 30 min on its clock
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        L, out = self.run_tune(extra=self._own())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1480)                        # $980 + $500
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (1510, 1510))  # x 1480/980
        self.assertEqual(L[R1]["usd_cap"]["pre"], {"bid_size": None, "ask_size": None})
        self.assertIn("own-size step", L[R1]["usd_cap"]["lvl_why"])
        self.assertIn("1 on it (clock or level), 1 stepped", out)
        L2, out2 = self.run_tune(extra=self._own())                            # no churn
        self.assertEqual(L2[R1], L[R1])
        self.assertNotIn("WROTE", out2)
        for want, size in ((1980, 2020), (2480, 2530), (2500, 2551), (2500, 2551)):
            n_ = L[R1]["bid_size"]                                         # (it rests what it lists)
            self.rest[R1] = {"bid": [n_, n_ * 0.40], "ask": [n_, n_ * 0.58]}
            self._back(L, R1, "lvl_at")
            L, _ = self.run_tune(extra=self._own())
            self.assertEqual(L[R1]["usd_cap"]["lvl"], want)
            self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (size, size))
        self.assertEqual(L[R1]["usd_cap"]["steps"], 4)
        # pacing over $1 (even past the bank line): it stays at its level -- steps only go up, no cut
        self.proj[R1] = 3.0
        self._back(L, R1, "lvl_at")
        L, _ = self.run_tune(extra=self._own())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 2500)
        self.assertEqual(L[R1]["bid_size"], 2551)
        self.assertNotIn("usd_cap", L[R2])

    # -- STEP BY THE NEED (--cap-usd-step-aim, Jack 2026-12-23: "Don't step up by just 500, step up the
    # amount needed up to 2.5"). The stub's rows have accrued $0.20.
    def _need(self, *more):
        return self._own("--cap-usd-step-own", "0.01", "--cap-usd-step-aim", "1.20", *more)

    def _need_step(self, proj, *more, **row):
        self.proj[R1] = proj
        if row:
            self.row[R1] = row
        L, _ = self.run_tune(extra=self._need(*more))
        self.assertNotIn("lvl", L[R1]["usd_cap"])                              # its 30-min clock first
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        return self.run_tune(extra=self._need(*more))

    def test_need_one_step_to_what_1_20_takes(self):
        # $980 accrues 0.80 - 0.20 = $0.60 more; $1.00 more takes 980 / 0.60 = $1,633.3
        L, out = self._need_step(0.80)
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1634)
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (1667, 1667))
        self.assertIn("own-size step by the need (to pace $1.20, at most $2,500; $500 past it) from $0.01", out)
        self.proj[R1] = 1.21                                                    # there: it stays
        self._back(L, R1, "lvl_at")
        L, _ = self.run_tune(extra=self._need())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1634)

    def test_need_a_small_need_is_a_small_step(self):
        L, _ = self._need_step(0.99, period_est=0.0)                            # 980 x 1.2 / 0.99
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1188)

    def test_need_a_slow_market_goes_to_2500_in_one_step(self):
        L, _ = self._need_step(0.31)
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 2500)
        self.assertEqual(L[R1]["usd_cap"]["steps"], 1)

    def test_need_diluted_after_its_step_it_steps_again_by_what_it_then_needs(self):
        L, _ = self._need_step(0.80)
        n_ = L[R1]["bid_size"]
        self.rest[R1] = {"bid": [n_, n_ * 0.40], "ask": [n_, n_ * 0.58]}
        self.proj[R1] = 0.95
        self._back(L, R1, "lvl_at")
        L, _ = self.run_tune(extra=self._need())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 2179)                         # 1634 x 1.00 / 0.75

    def test_need_nothing_accruing_at_its_size_steps_by_500(self):
        L, _ = self._need_step(0.20)                                            # all of it accrued already
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1480)

    def test_need_over_the_name_room_falls_back_to_500_then_holds(self):
        # R1 rests $400 of bids: +$1,520 to $2,500 is past $1,000 of room, +$500 is not
        L, _ = self._need_step(0.31, "--cap-usd-step-name-room", "1000")
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1480)

    def test_need_past_2500_a_series_own_ceiling_steps_by_500(self):
        top = ("--cap-usd-step-max-series", R1.split("-")[0] + ":3500")
        L, _ = self._need_step(0.31, *top)
        for want in (2500, 3000, 3500, 3500):
            self.assertEqual(L[R1]["usd_cap"]["lvl"], want)
            n_ = L[R1]["bid_size"]
            self.rest[R1] = {"bid": [n_, n_ * 0.40], "ask": [n_, n_ * 0.58]}
            self._back(L, R1, "lvl_at")
            L, _ = self.run_tune(extra=self._need(*top))

    def test_need_a_step_is_never_shorter_than_before_when_the_need_is_past_2500(self):
        # a crypto strike's file $2,250 and steps of $750 to $7,500: far under $1 it goes to $3,000 as
        # before, not to $2,500
        f = os.path.join(self.d, "cap.json")
        json.dump({R1: 2250}, open(f, "w"))
        x = ("--cap-usd", "500", "--cap-usd-file", f, "--cap-usd-file-hard", "--cap-usd-step", "750",
             "--cap-usd-step-max", "7500", "--cap-usd-step-aim", "1.20")
        first = json.load(open(self.lst))
        first["markets"][R1]["size"] = 3000                                  # $2,940 at its own size: cut to $2,250
        self.rest[R1] = {"bid": [2295, 918.0], "ask": [2295, 1331.1]}
        for proj, want in ((0.31, 3000), (0.99, 2849), (1.05, None)):        # 2,250 x 1.00 / 0.79 = $2,848.1
            with self.subTest(proj=proj):
                json.dump(first, open(self.lst, "w"))
                self.proj[R1] = proj
                L, _ = self.run_tune(extra=x)
                self.assertEqual(L[R1]["bid_size"], 2295)
                self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
                L, _ = self.run_tune(extra=x)
                self.assertEqual(L[R1]["usd_cap"].get("lvl"), want)

    def test_need_a_paced_cut_steps_by_it_too(self):
        # R1 paces $3 resting $980: cut to $500; then $0.70 at the cut: 500 x 1.00 / 0.50 = $1,000 (it lists $980)
        x = ("--cap-usd", "500", "--cap-usd-step", "500", "--cap-usd-step-aim", "1.20")
        self.proj[R1] = 3.0
        L, _ = self.run_tune(extra=x)
        self.assertEqual(L[R1]["bid_size"], 510)
        self.rest[R1] = {"bid": [510, 204.0], "ask": [510, 295.8]}
        self.proj[R1] = 0.90                                                    # 500 x 1.00 / 0.70 = $714.3
        self._back(L, R1, "since")
        L, out = self.run_tune(extra=x)
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 715)
        self.assertIn("flip -> step by the need", out)

    # -- THE CANDIDATE UNWIND (Jack 2026-12-23): the bot buys a person back across the states; its bids
    # step to $1 while they unwind --
    def _unw(self, keys=("person:2028:JDV",), age_min=1, mark=True):
        at = datetime.now(timezone.utc) - timedelta(minutes=age_min)
        json.dump({"generated_at": at.isoformat(), "groups": {
            k: dict({"net_signed": -8710.0}, **({"unwinding": True} if mark else {})) for k in keys}},
            open(os.path.join(self.d, "corr_groups.json"), "w"))

    def test_unwind_a_market_being_bought_back_steps_as_the_bot_marks_it(self):
        # R1 short 300, its bid alone resting at full size (1,000 x 40c), pacing $0.80
        self.pos, self.row = {R1: -300}, {R1: {"ustate": "unwinding"}}
        self.rest[R1] = {"bid": [1300, 520.0], "ask": [0, 0.0]}
        first = open(self.lst).read()
        for case, setup, steps in (("no file", None, False), ("not marked", dict(mark=False), False),
                                   ("another person", dict(keys=("person:2028:RDES", "rain:2026-12")), False),
                                   ("stale", dict(age_min=45), False), ("marked", {}, True)):
            with self.subTest(case=case):
                open(self.lst, "w").write(first)
                if setup is not None:
                    self._unw(**setup)
                if not steps:
                    self.proj[R1] = 0.80
                    L, out = self.run_tune(extra=self._need())
                    self.assertNotIn("usd_cap", L[R1])                # not even its 30-min clock
                    self.assertNotIn("buying back JDV", out)
                    continue
                L, out = self._need_step(0.80)
                self.assertEqual(L[R1]["usd_cap"]["lvl"], 1634)      # 980 x 1.00 / 0.60, both sides counted
                self.assertEqual(L[R1]["bid_size"], 1667)
                self.assertIn("the bot is buying back JDV: its unwinding markets step too", out)
        self.row = {R1: {"ustate": "unwinding, nothing resting"}}     # nothing up: nothing to read
        open(self.lst, "w").write(first)
        L, _ = self.run_tune(extra=self._need())
        self.assertNotIn("usd_cap", L[R1])

    def test_unwind_an_old_clock_starts_again_when_it_starts_and_ends(self):
        # R1's clock is hours old, its pace ($0.14) read while only its 300-lot close rested: the first
        # run under the mark must not step on it (980 x 1.20 / 0.14 = the full $2,500)
        self.pos, self.row = {R1: -300}, {R1: {"ustate": "unwinding", "period_est": 0.0}}
        self.rest[R1] = {"bid": [1000, 400.0], "ask": [1000, 580.0]}
        old = "2026-12-02T06:00:00Z"
        json.dump({"markets": {R1: entry(usd_cap={"period": PS, "since": old, "lvl_at": old, "own": True}),
                               R2: entry()}}, open(self.lst, "w"))
        self.proj[R1] = 0.14
        self._unw()
        L, _ = self.run_tune(extra=self._need())
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        self.assertIs(L[R1]["usd_cap"]["unw"], True)
        self.assertNotEqual(L[R1]["usd_cap"]["lvl_at"], old)
        self.proj[R1] = 0.90                                       # 30 min on, its pace at the full size
        self._back(L, R1, "lvl_at")
        L, _ = self.run_tune(extra=self._need())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1307)            # 980 x 1.20 / 0.90
        self._back(L, R1, "lvl_at")                                # it ends: the clock once more
        back = L[R1]["usd_cap"]["lvl_at"]
        os.remove(os.path.join(self.d, "corr_groups.json"))
        self.pos, self.row = {}, {}
        L, _ = self.run_tune(extra=self._need())
        self.assertNotIn("unw", L[R1]["usd_cap"])
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1307)
        self.assertNotEqual(L[R1]["usd_cap"]["lvl_at"], back)

    def test_unwind_a_level_set_on_the_asks_starts_again_on_the_bid(self):
        # R1 rested its ask alone at $1,071; the bot now rests its bid alone (300 x 40c = $120)
        def flip():
            L = {R1: entry(bid_size=300, ask_size=1847, usd_cap={
                "period": PS, "since": "2026-12-02T06:00:00Z", "own": True, "lvl": 1071.0, "steps": 1,
                "lvl_at": "2026-12-02T07:00:00Z", "one": {"side": "ask", "since": "2026-12-02T06:00:00Z"}}),
                R2: entry()}
            json.dump({"markets": L}, open(self.lst, "w"))
            self.rest[R1] = {"bid": [300, 120.0], "ask": [0, 0.0]}
            self.proj[R1] = 0.40
            L, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01", "--cap-usd-step-aim", "1.20"))
            self.assertEqual(L[R1]["usd_cap"]["one"]["seen"], "bid")
            self._one_back(L)
            return self.run_tune(extra=self._os("--cap-usd-step-own", "0.01", "--cap-usd-step-aim", "1.20"))[0]
        L = flip()                                                     # no mark: the level moves over whole
        self.assertEqual(L[R1]["usd_cap"]["one"]["side"], "bid")
        self.assertEqual((L[R1]["usd_cap"]["lvl"], L[R1]["bid_size"]), (1071.0, 2677))
        self._unw()
        L = flip()
        self.assertEqual(L[R1]["usd_cap"]["one"]["side"], "bid")
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 120.0)
        self.assertEqual(L[R1]["bid_size"], 300)
        self._back(L, R1, "lvl_at")                                    # 31 min on: straight to its need
        L, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01", "--cap-usd-step-aim", "1.20"))
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 600)                 # 120 x 1.00 / 0.20
        self.assertEqual(L[R1]["bid_size"], 1500)

    def test_unwind_who_is_marked(self):
        mod = load()
        p = os.path.join(self.d, "corr_groups.json")
        self.assertEqual(mod.person_unwinding(p), frozenset())
        self._unw(("person:2028:RDES", "rain:2026-12"))
        k = mod.person_unwinding(p)
        self.assertEqual(k, {"person:2028:RDES"})
        for t, want in (("KXRPRESPRIMARY-28FL-RDES", True), ("KXPRESSTATEPERSON-FL-28-RDES", True),
                        ("KXPRESNOMR-28-RDES", True), ("KXRPRESPRIMARY-32FL-RDES", False),
                        ("KXRPRESPRIMARY-28FL-JDV", False), ("KXSENATENOM-FLR-28-RDES", False),
                        ("KXRPRESPRIMARY", False)):
            self.assertIs(bool(mod.person_unwound(t, k)), want, t)
            self.assertFalse(mod.person_unwound(t, frozenset()), t)
        open(p, "w").write("{not json")
        self.assertEqual(mod.person_unwinding(p), frozenset())
        # the series are the bot's own (_CORR_PERSON), read from its source: no bot import here
        import re
        with open(os.path.join(HERE, "incentive_mm.py"), encoding="utf-8") as fh:
            src = re.search(r"_CORR_PERSON = frozenset\(\{(.*?)\}\)", fh.read(), re.S).group(1)
        self.assertEqual(mod.PERSON_SERIES, frozenset(re.findall(r'"(\w+)"', src)))

    # -- ONE SIDE (--cap-usd-step-own-one-side, Jack 2026-12-18/19: a one-sided strike uses the full
    # $2,500 on the side it can quote) --
    def _os(self, *more):
        return self._own("--cap-usd-step-own-one-side", *more)

    def _bid_only(self, n=1000):
        self.rest[R1] = {"bid": [n, n * 0.40], "ask": [0, 0.0]}

    def _one_back(self, L, t=R1, minutes=11):
        L[t]["usd_cap"]["one"]["at"] = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        json.dump({"markets": L}, open(self.lst, "w"))

    def _alone(self):
        """R1 rests its bid only (1,000 x 40c = $400 of the $980 it lists), seen so on two reads 11 min apart."""
        self.proj[R1] = 0.40
        self._bid_only()
        L, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
        self.assertEqual(L[R1]["usd_cap"]["one"]["seen"], "bid")               # a first sight: nothing yet
        self.assertNotIn("side", L[R1]["usd_cap"]["one"])
        self._one_back(L)
        L, out = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
        self.assertEqual(L[R1]["usd_cap"]["one"]["side"], "bid")
        self.assertIn("1 counted on the one side they rest", out)
        self.assertNotIn("bid_size", L[R1])                                    # counted, not re-sized
        return L

    def test_one_side_steps_to_2500_on_the_side_it_rests(self):
        L = self._alone()
        for want in (900, 1400, 1900, 2400, 2500, 2500):
            self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
            L, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
            self.assertEqual(L[R1]["usd_cap"]["lvl"], want)
            self.assertAlmostEqual(L[R1]["bid_size"] * 0.40, want, delta=0.5)  # all of it on the bid
            self.assertNotIn("ask_size", L[R1])                                # the ask keeps its own size
            self._bid_only(L[R1]["bid_size"])
        L2, out2 = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
        self.assertEqual(L2[R1], L[R1])
        self.assertNotIn("WROTE", out2)

    def test_a_series_own_step_ceiling(self):
        # Jack 2026-12-18: $5,000 a strike on the FX and Treasury ladders only
        self._own_ceiling(R1.split("-")[0], 3000)
        L, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))     # the ceiling gone: back to the wave's
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 2500)

    def test_another_series_own_step_ceiling_changes_nothing_here(self):
        self._own_ceiling("KXOTHER", 2500)

    def _own_ceiling(self, ser, top):
        L, got = self._alone(), []
        for _ in range(7):
            self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
            L, out = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01",
                                                  "--cap-usd-step-max-series", ser + ":3000"))
            got.append(L[R1]["usd_cap"]["lvl"])
            self._bid_only(L[R1]["bid_size"])
        self.assertEqual((max(got), got[-1]), (top, top), got)
        self.assertAlmostEqual(L[R1]["bid_size"] * 0.40, top, delta=0.5)
        self.assertIn(f"(to $2,500, $3,000 on {ser}", out)

    def _limit(self, *more):
        return self._os("--cap-usd-step-own", "0.01", "--cap-usd-step-max", "500", "--limit-base", "500",
                        "--cap-usd-step-max-series", R1.split("-")[0] + ":2000", *more)

    def _lists_more_than_it_may_rest(self, rest=500.0, proj=0.40):
        # 1,000 x 40c + 1,000 x 58c = $980 listed, the bot holds it at $500
        self.proj[R1] = proj
        self.rest[R1] = {"bid": [int(rest / 0.8), rest / 2], "ask": [int(rest / 1.16), rest / 2]}

    def test_limit_steps_500_at_a_time_while_it_paces_under_1(self):
        self._lists_more_than_it_may_rest()
        L, out = self.run_tune(extra=self._limit())
        self.assertEqual((L[R1]["usd_max"]["usd"], L[R1]["usd_cap"].get("lvl")), (500.0, None))     # the clock
        self.assertIn("limit over $500 on 0 (0 stepped)", out)
        sizes = (L[R1].get("bid_size"), L[R1].get("ask_size"), L[R1]["size"])
        L, _ = self.run_tune(extra=self._limit())
        self.assertEqual(L[R1]["usd_max"]["usd"], 500.0)                       # inside its 30 min
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at"); self._age(L)
        L, out = self.run_tune(extra=self._limit())
        self.assertEqual(L[R1]["usd_max"]["usd"], 1000.0)
        self.assertIn("resting $500 of $500: -> $1,000 (at most $2,000)", L[R1]["usd_max"]["why"])
        self.assertIn("limit over $500 on 1 (1 stepped)", out)
        self.assertEqual((L[R1].get("bid_size"), L[R1].get("ask_size"), L[R1]["size"]), sizes)    # its sizes as they were
        self.assertIsNone(L[R1]["usd_cap"].get("lvl"))

    def test_limit_stops_at_1_dollar_and_is_kept(self):
        self._lists_more_than_it_may_rest()
        L, _ = self.run_tune(extra=self._limit())
        self._age(L)
        L, _ = self.run_tune(extra=self._limit())
        self.assertEqual(L[R1]["usd_max"]["usd"], 1000.0)
        self._lists_more_than_it_may_rest(rest=980.0, proj=1.05)
        self._age(L)
        for _ in range(2):
            L, _ = self.run_tune(extra=self._limit())
            self.assertEqual(L[R1]["usd_max"]["usd"], 1000.0)                  # paced: no step, and not taken back

    def test_limit_holds_for_a_strike_already_at_1_dollar_or_not_filling_it(self):
        for rest, proj in ((500.0, 1.10), (400.0, 0.40)):                      # paced / resting 80% of its limit
            with self.subTest(rest=rest, proj=proj):
                self._lists_more_than_it_may_rest(rest, proj)
                for _ in range(2):
                    L, _ = self.run_tune(extra=self._limit())
                    self._age(L)
                self.assertNotIn("usd_max", L[R1])

    def test_limit_unknown_pace_failed_read_or_a_position_is_no_step(self):
        self._lists_more_than_it_may_rest()
        L, _ = self.run_tune(extra=self._limit())
        for k, v in (("rest_fails", True), ("dash_up", False), ("pos", {R1: 5}), ("est_src", "model")):
            with self.subTest(k=k):
                old = getattr(self, k)
                setattr(self, k, v)
                self._age(L)
                L, _ = self.run_tune(extra=self._limit())
                self.assertEqual(L[R1]["usd_max"]["usd"], 500.0)
                setattr(self, k, old)

    def test_limit_follows_the_level_and_tops_at_the_ceiling(self):
        self._alone()
        got = []
        L = self._live()
        for _ in range(5):
            self._back(L, R1, "since"); self._back(L, R1, "lvl_at"); self._age(L)
            L, _ = self.run_tune(extra=self._limit())
            got.append((L[R1]["usd_cap"]["lvl"], L[R1]["usd_max"]["usd"]))
            self._bid_only(L[R1]["bid_size"])
        self.assertEqual(got, [(900, 900), (1400, 1400), (1900, 1900), (2000, 2000), (2000, 2000)])

    def test_limit_is_the_periods_and_goes_with_the_setting(self):
        self._lists_more_than_it_may_rest()
        L, _ = self.run_tune(extra=self._limit())
        self._age(L)
        L, _ = self.run_tune(extra=self._limit())
        self.assertEqual(L[R1]["usd_max"]["usd"], 1000.0)
        L2, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))    # no series ceiling: no limit record
        self.assertNotIn("usd_max", L2[R1])
        L[R1]["usd_max"]["period"] = "2026-11-01T00:00:00Z"                    # another period's: started over
        self._put(L)
        L, _ = self.run_tune(extra=self._limit())
        self.assertEqual(L[R1]["usd_max"]["usd"], 500.0)

    def _near(self, proj, n, *more, top="3000", one=True):
        """R1 one-sided on its own-size steps, series ceiling $2,000, close-to-$1 ceiling $3,000: n runs 31 min
        apart at pace `proj` from where the list stands -> [(level, limit)]."""
        self.proj[R1], got, out = proj, [], ""
        for _ in range(n):
            L = self._live()
            if L[R1].get("usd_cap"):
                self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
            L, out = self.run_tune(extra=self._limit("--cap-usd-near-max-series", R1.split("-")[0] + ":" + top, *more))
            got.append((L[R1]["usd_cap"].get("lvl"), (L[R1].get("usd_max") or {}).get("usd")))
            self._bid_only(L[R1].get("bid_size") or 1000)
        return got, out, L

    def test_close_to_1_dollar_steps_past_the_series_ceiling(self):
        """Jack 2026-12-19: "Any still quoting but close (.8 pacing or more) can go higher up to 8k"."""
        self._alone()
        got, _, _ = self._near(0.79, 6)
        self.assertEqual(got[-2:], [(2000, 2000), (2000, 2000)])                # under $0.80: its series' own
        got, out, _ = self._near(0.80, 4)
        self.assertEqual(got, [(2500, 2500), (3000, 3000), (3000, 3000), (3000, 3000)])
        self.assertIn("close to $1 ($0.80+) on to $3,000: 1 past the series' own cap", out)
        for proj in (1.02, 0.60, None):                                        # past $1, under $0.80, pace unknown:
            got, _, _ = self._near(proj, 2)                                    # what it has, for its period
            self.assertEqual(got, [(3000, 3000)] * 2, proj)
        L = self._live()
        L[R1]["usd_max"]["period"] = L[R1]["usd_cap"]["period"] = "2026-11-01T00:00:00Z"
        self._put(L)
        got, _, _ = self._near(0.60, 1)                                        # a new period starts over
        self.assertNotEqual(got[0], (3000, 3000))

    def test_close_to_1_dollar_part_way_holds_outside_the_band(self):
        self._alone()
        self._near(0.79, 5)
        self.assertEqual(self._near(0.95, 1)[0], [(2500, 2500)])
        self.assertEqual(self._near(0.70, 3)[0], [(2500, 2500)] * 3)           # not close now: no further, not back
        self.assertEqual(self._near(0.99, 2)[0], [(3000, 3000)] * 2)

    def test_close_to_1_dollar_off(self):
        self._alone()
        with mock.patch.dict(os.environ, {"PVD_CAP_NEAR": "0"}):
            got, out, _ = self._near(0.90, 6)
        self.assertEqual(got[-1], (2000, 2000))
        self.assertIn("close to $1: off (PVD_CAP_NEAR=0)", out)
        L, out = self.run_tune(extra=self._limit())                             # the setting unset
        self.assertNotIn("close to $1", out)
        for bad in ("KXFOO:0", "KXFOO:10001", ":500"):
            with self.assertRaises(SystemExit):
                self.run_tune(extra=self._limit("--cap-usd-near-max-series", bad))

    def test_close_to_1_dollar_needs_the_series_own_ceiling(self):
        # a series with no ceiling of its own (metals): the near one alone moves nothing
        self._alone()
        self.proj[R1] = 0.90
        for _ in range(6):
            L = self._live()
            self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
            L, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01", "--cap-usd-near-max-series",
                                                R1.split("-")[0] + ":8000"))
            self._bid_only(L[R1]["bid_size"])
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 2500)

    def test_limit_of_a_hard_listed_market_never_follows_its_level(self):
        # Jack 2026-12-18: "Crypto and s&p can go up to 3000 if necessary": 69 crypto strikes listed
        # $3,000-5,250 on their hard levels while resting $2,500 at $1+; their limits must not jump
        f = os.path.join(self.d, "cap.json")
        json.dump({R1: 800}, open(f, "w"))
        args = self._step_args(f, "--cap-usd-step-max", "7500", "--limit-base", "500",
                               "--cap-usd-step-max-series", R1.split("-")[0] + ":600")
        self.proj[R1] = 1.20
        self.rest[R1] = {"bid": [625, 250.0], "ask": [431, 250.0]}             # $500: all it may rest
        L, _ = self.run_tune(extra=args)
        L[R1]["usd_cap"].update({"lvl": 900.0, "lvl_at": L[R1]["usd_cap"]["since"]})
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        L, out = self.run_tune(extra=args)
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 900.0)                        # the listing as it was...
        self.assertNotIn("usd_max", L[R1])                                      # ...and at $1+ no limit step
        self.assertIn("limit over $500 on 0 (0 stepped)", out)
        self.proj[R1] = 0.90                                                    # under $1: its clock first
        L, _ = self.run_tune(extra=args)
        self.assertEqual(L[R1]["usd_max"]["usd"], 500.0)
        self._age(L)
        self.proj[R1] = 1.05                                                    # back at $1: the clock starts over
        L, _ = self.run_tune(extra=args)
        self.assertNotIn("usd_max", L[R1])
        self.proj[R1] = 0.90                                                    # still under 30 min on: one step
        L, _ = self.run_tune(extra=args)
        self._age(L)
        L, out = self.run_tune(extra=args)
        self.assertEqual(L[R1]["usd_max"]["usd"], 600.0)
        self.assertIn("limit over $500 on 1 (1 stepped)", out)
        self._age(L)
        L, _ = self.run_tune(extra=args)
        self.assertEqual(L[R1]["usd_max"]["usd"], 600.0)
        self.assertGreater(L[R1]["usd_cap"]["lvl"], 600.0)                      # the level keeps its own ceiling

    def _live(self):
        with open(self.lst, encoding="utf-8") as fh:
            return json.load(fh)["markets"]

    def _put(self, L):
        with open(self.lst, encoding="utf-8") as fh:
            cur = json.load(fh)
        cur["markets"].update(L)
        with open(self.lst, "w", encoding="utf-8") as fh:
            json.dump(cur, fh)

    def _age(self, L):
        """The limit's clock 31 min back, on the list."""
        if isinstance(L[R1].get("usd_max"), dict):
            L[R1]["usd_max"]["at"] = (datetime.now(timezone.utc) - timedelta(minutes=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self._put(L)

    def test_a_bad_series_step_ceiling_stops_the_tune(self):
        for bad in ("KXFOO:0", "KXFOO:10001", ":500", "KXFOO:nan"):
            with self.assertRaises(SystemExit):
                self.run_tune(extra=self._os("--cap-usd-step-max-series", bad))

    def test_one_side_the_fault_without_the_flag(self):
        # as it was: $400 rests of a $980 level, under half, so it never steps
        self.proj[R1] = 0.80
        self._bid_only()
        L, _ = self.run_tune(extra=self._own())
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        L, _ = self.run_tune(extra=self._own())
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        self.assertNotIn("one", L[R1]["usd_cap"])

    def test_one_side_the_ask_alone(self):
        self.proj[R1] = 0.80
        self.rest[R1] = {"bid": [0, 0.0], "ask": [1000, 580.0]}
        L, _ = self.run_tune(extra=self._os())
        self._one_back(L)
        L, _ = self.run_tune(extra=self._os())
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        L, _ = self.run_tune(extra=self._os())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1080)                        # $580 + $500
        self.assertEqual(L[R1]["ask_size"], 1862)
        self.assertNotIn("bid_size", L[R1])
        self.assertIn("the ask alone, 1000 x 58c", L[R1]["usd_cap"]["why"])

    def test_one_side_a_short_gap_changes_nothing_and_both_sides_come_back_the_same_way(self):
        L = self._alone()
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        L, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 900)
        both = {"bid": [2250, 900.0], "ask": [1000, 580.0]}
        self.rest[R1] = both                                                   # both rest on one read: still alone
        L, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
        self.assertEqual((L[R1]["usd_cap"]["one"]["side"], L[R1]["usd_cap"]["one"]["seen"]), ("bid", "two"))
        self.assertEqual(L[R1]["bid_size"], 2250)
        self._bid_only(2250)                                                   # gone again: the pending read drops
        L, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
        self.assertNotIn("seen", L[R1]["usd_cap"]["one"])
        self.rest[R1] = both
        L, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
        self._one_back(L)
        L, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))     # both on two reads: both counted
        self.assertNotIn("one", L[R1]["usd_cap"])
        self.assertLessEqual(usd(L[R1], self.touch[R1]), 900.0)                # its $900 over the two sides
        self.assertGreater(usd(L[R1], self.touch[R1]), 898.0)

    def test_one_side_unknown_reads_leave_it_as_it_is(self):
        L = self._alone()
        one = L[R1]["usd_cap"]["one"]
        self.rest[R1] = {"bid": [0, 0.0], "ask": [0, 0.0]}                     # nothing rests: no news
        L, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
        self.assertEqual(L[R1]["usd_cap"]["one"], one)
        self.rest_fails = True
        L, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
        self.assertEqual(L[R1]["usd_cap"]["one"], one)
        self.rest_fails, self.dash_up = False, False
        L, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
        self.assertEqual(L[R1]["usd_cap"]["one"], one)

    def test_one_side_a_held_market_counts_both(self):
        L = self._alone()
        self.pos[R1] = -40
        L, out = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
        self.assertNotIn("one", L[R1]["usd_cap"])
        self.assertIn("0 counted on the one side they rest", out)

    def test_one_side_an_off_side_is_not_a_one_sided_market(self):
        d = json.load(open(self.lst)); d["markets"][R1]["ask_size"] = 0; json.dump(d, open(self.lst, "w"))
        self.proj[R1] = 0.80
        self._bid_only()
        L, _ = self.run_tune(extra=self._os())
        self.assertNotIn("one", L[R1]["usd_cap"])                              # the off side costs nothing as it is

    def test_one_side_a_level_set_by_hand_over_both_sides_comes_down_to_the_max(self):
        # 12/19 01:29Z: 47 strikes' levels were raised over both sides so the side that rests lists $2,500
        L = self._alone()
        self._back(L, R1, "since")
        L[R1]["usd_cap"]["lvl"] = 6125.0
        L[R1]["usd_cap"]["one"] = {"seen": "bid", "at": L[R1]["usd_cap"]["since"]}
        hand = json.loads(json.dumps(L))
        hand[R1]["usd_cap"]["one"]["at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        json.dump({"markets": hand}, open(self.lst, "w"))
        L1, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
        self.assertEqual(L1[R1]["usd_cap"]["lvl"], 6125.0)                     # a first sight: as it was set
        self.assertAlmostEqual(L1[R1]["bid_size"] * 0.40, 2500, delta=1)
        json.dump({"markets": L}, open(self.lst, "w"))
        L2, _ = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
        self.assertEqual(L2[R1]["usd_cap"]["lvl"], 2500)
        self.assertEqual(L2[R1]["bid_size"], 6250)                             # the same $2,500 on the bid

    def test_one_side_pacing_1_already_keeps_the_size_it_rests(self):
        # its $1,480 level over both sides rests $604 of bid and paces $1.10: no size-up it doesn't need
        for proj, lvl in ((1.10, 604.0), (0.80, 1480.0)):
            json.dump({"markets": {R1: entry(), R2: entry()}}, open(self.lst, "w"))
            self.rest[R1] = {"bid": [1000, 400.0], "ask": [1000, 580.0]}
            L, _ = self._own_stepped()
            self.proj[R1] = proj
            self._bid_only(1510)
            L, _ = self.run_tune(extra=self._os())
            self.assertEqual(L[R1]["usd_cap"]["lvl"], 1480)
            self._one_back(L)
            L, _ = self.run_tune(extra=self._os())
            self.assertEqual(L[R1]["usd_cap"]["one"]["side"], "bid")
            self.assertEqual(L[R1]["usd_cap"]["lvl"], lvl)
            self.assertAlmostEqual(L[R1]["bid_size"] * 0.40, lvl, delta=0.5)
            L2, _ = self.run_tune(extra=self._os())                            # and it holds there
            self.assertEqual(L2[R1], L[R1])

    def test_one_side_takes_over_a_cut_its_resting_side_is_under(self):
        # a $1,000 cut of a $1,960 listing whose ask rests nothing: $800 of bid alone is under the level
        d = json.load(open(self.lst))
        d["markets"][R1].update(size=2000, usd_cap={"period": PS, "since": "2026-12-02T06:00:00Z", "lvl": 1000.0,
                                                    "one": {"side": "bid", "since": "2026-12-02T06:00:00Z"}})
        json.dump(d, open(self.lst, "w"))
        self.proj[R1] = 0.80
        self._bid_only(1020)
        L, out = self.run_tune(extra=self._os())
        self.assertTrue(L[R1]["usd_cap"]["own"])
        self.assertEqual(L[R1]["usd_cap"]["paced"]["lvl"], 1000.0)
        self.assertIn("1 taken from a cut that no longer binds", out)

    def test_one_side_off_unset_and_by_its_switch(self):
        L = self._alone()
        os.environ["PVD_CAP_STEP_ONE_SIDE"] = "0"
        try:
            L, out = self.run_tune(extra=self._os("--cap-usd-step-own", "0.01"))
        finally:
            os.environ.pop("PVD_CAP_STEP_ONE_SIDE")
        self.assertNotIn("one", L[R1]["usd_cap"])
        self.assertIn("one side: off (PVD_CAP_STEP_ONE_SIDE=0)", out)
        L = self._alone()
        L, out = self.run_tune(extra=self._own("--cap-usd-step-own", "0.01"))
        self.assertNotIn("one", L[R1]["usd_cap"])
        self.assertNotIn("counted on the one side", out)

    def test_own_step_clock_dropped_at_1_before_a_step_and_cuts_as_before(self):
        self.proj[R1] = 0.80
        L, _ = self.run_tune(extra=self._own())
        self.assertTrue(L[R1]["usd_cap"]["own"])
        self.proj[R1] = 1.00                                                   # $1 before a step: dropped
        L, _ = self.run_tune(extra=self._own())
        self.assertNotIn("usd_cap", L[R1])
        self.proj[R1] = 0.80                                                   # back under: a new clock
        L, _ = self.run_tune(extra=self._own())
        self.assertTrue(L[R1]["usd_cap"]["own"])
        self.proj[R1] = 2.50                                                   # past the bank line: the paced cut
        L, _ = self.run_tune(extra=self._own())
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (510, 510))
        self.assertNotIn("own", L[R1]["usd_cap"])
        self.proj[R1] = 0.80                                                   # a cut market is the paced cap's
        L, _ = self.run_tune(extra=self._own())
        self.assertEqual(L[R1]["bid_size"], 510)
        self.assertNotIn("own", L[R1]["usd_cap"])

    def test_own_step_holds_and_who_is_left_alone(self):
        self.proj[R1] = 0.70                                                   # under $0.75: the pace-off's
        L, _ = self.run_tune(extra=self._own())
        self.assertNotIn("usd_cap", L[R1])
        self.proj[R1] = 0.80
        for row in ({"ustate": "unwinding"}, {"active": False}, {"rest_ct": 0}):  # not quoting to earn
            self.row[R1] = row
            L, _ = self.run_tune(extra=self._own())
            self.assertNotIn("usd_cap", L[R1])
        self.row = {}
        self.est_src = "scan"                                                  # the bot's own pace only
        L, _ = self.run_tune(extra=self._own())
        self.assertNotIn("usd_cap", L[R1])
        self.est_src = "bot"
        L, out = self.run_tune(extra=self._own("--cap-usd-step-own-skip", "KXRPRESPRIMARY,KXFOO"))
        self.assertNotIn("usd_cap", L[R1])
        self.assertIn("(to $2,500, not KXFOO, KXRPRESPRIMARY): 0 on it", out)
        L, _ = self.run_tune(extra=self._own())
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        self.rest[R1] = {"bid": [300, 120.0], "ask": [300, 174.0]}             # $294: under half its $980
        L, _ = self.run_tune(extra=self._own())
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        self.rest[R1] = {"bid": [1000, 400.0], "ask": [1000, 580.0]}
        L, out = self.run_tune(extra=self._own("--cap-usd-step-name-room", "800"))  # $400 + $500 > $800
        self.assertNotIn("lvl", L[R1]["usd_cap"])
        self.assertIn("(clock or level), 0 stepped, 1 held by the name room", out)
        L, _ = self.run_tune(extra=self._own())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1480)

    def test_own_step_listed_at_its_level_as_the_touch_moves(self):
        self._own_stepped()
        self.touch[R1] = (40.0, 70.0)                                          # its own size: $700 -> sized up
        L, _ = self.run_tune(extra=self._own())
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (2114, 2114))
        self.touch[R1] = (70.0, 10.0)                                          # its own size: $1,600 -> cut
        L, _ = self.run_tune(extra=self._own())
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (925, 925))
        self.assertAlmostEqual(usd(L[R1], self.touch[R1]), 1480.0, delta=1.0)
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1480)

    def test_own_step_off_unset_and_a_new_period_start_at_its_own_size(self):
        self._own_stepped()
        old = os.environ.get("PVD_CAP_STEP_OWN")
        os.environ["PVD_CAP_STEP_OWN"] = "0"
        try:
            L, out = self.run_tune(extra=self._own())
        finally:
            if old is None:
                os.environ.pop("PVD_CAP_STEP_OWN", None)
            else:
                os.environ["PVD_CAP_STEP_OWN"] = old
        self.assertNotIn("bid_size", L[R1])
        self.assertNotIn("usd_cap", L[R1])
        self.assertIn("own-size step: off (PVD_CAP_STEP_OWN=0)", out)
        self._own_stepped()
        L, out = self.run_tune(extra=("--cap-usd", "500", "--cap-usd-step", "500"))    # unset
        self.assertNotIn("bid_size", L[R1])
        self.assertNotIn("usd_cap", L[R1])
        self.assertNotIn("own-size step", out)
        L, _ = self._own_stepped()
        self.dash_period = "2026-12-09T05:00:00Z"                              # a new period
        for t in L:
            L[t]["period_start"] = "2026-12-09T05:00:00Z"
        json.dump({"markets": L}, open(self.lst, "w"))
        L, _ = self.run_tune(extra=self._own())
        self.assertNotIn("bid_size", L[R1])                                    # its own size again
        self.assertTrue(L[R1]["usd_cap"]["own"])                               # on a new clock
        self.assertNotIn("lvl", L[R1]["usd_cap"])

    # ---- OWN-SIZE STEP TAKEOVER (Jack 2026-12-05, "Yes but also for republican primaries and any presidential
    # election waves too": a paced cut whose level no longer binds is the own-size step's -- 12/05 03:35Z, 7 D
    # primaries at their own $1.2-1.5k under $1.5-2k levels, pacing $0.93-0.99, that neither step reached)
    def _ot(self, *more):
        return ("--cap-usd", "500", "--cap-usd-step", "500", "--cap-usd-step-own", "0.75", *more)

    def _taken(self):
        """R1 listed $2,940, cut to $500, stepped to a $1,000 level; the touch moves its own listing to $780
        (3000 x 13c + 3000 x 13c), under its level; then it paces $0.90: taken over."""
        self._big()
        L, _ = self.run_tune(extra=self._ot())
        self.assertEqual(L[R1]["bid_size"], 510)
        self.proj[R1] = 1.05
        self._back(L, R1, "since")
        L, _ = self.run_tune(extra=self._ot())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1000)
        self.assertEqual(L[R1]["bid_size"], 1020)
        self.touch[R1] = (13.0, 87.0)
        L, _ = self.run_tune(extra=self._ot())                                 # $780 under $1,000: nothing to cut
        self.assertNotIn("bid_size", L[R1])
        self.assertNotIn("own", L[R1]["usd_cap"])                               # $1.05: not in the band
        self.paced_since = L[R1]["usd_cap"]["since"]
        self.proj[R1] = 0.90
        L, out = self.run_tune(extra=self._ot())
        return L, out

    def test_own_takeover_a_cut_that_no_longer_binds_steps_from_its_own_size(self):
        L, out = self._taken()
        u = L[R1]["usd_cap"]
        self.assertTrue(u["own"])
        self.assertNotIn("lvl", u)                                              # a fresh clock, no level yet
        self.assertEqual(u["paced"]["lvl"], 1000)                               # its cut rides along
        self.assertEqual(u["paced"]["since"], self.paced_since)
        self.assertNotEqual(u["since"], self.paced_since)
        self.assertNotIn("bid_size", L[R1])                                     # its own size, unchanged
        self.assertIn("under its $1,000 cut level (taken from the cut): own-size step clock", u["why"])
        self.assertIn("1 on it (clock or level), 0 stepped, 0 held by the name room, "
                      "1 taken from a cut that no longer binds", out)
        self.assertIn("flip -> step $500 under $1.10 to $2,500: 0 stepped, 0 cut(s) above $500", out)
        L2, out2 = self.run_tune(extra=self._ot())                              # no churn; < 30 min: no step
        self.assertEqual(L2[R1], L[R1])
        self.assertNotIn("WROTE", out2)
        self.assertIn("0 taken from a cut", out2)
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        L, out = self.run_tune(extra=self._ot())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1280)                         # $780 + $500
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (4923, 4923))  # sized past its own 3000
        self.assertIn("own-size step", L[R1]["usd_cap"]["lvl_why"])
        self.assertEqual(L[R1]["usd_cap"]["paced"]["lvl"], 1000)
        self.assertIn("1 stepped", out)
        self.assertNotIn("usd_cap", L[R2])

    def test_own_takeover_dropped_clock_gives_the_cut_back(self):
        L, _ = self._taken()
        self.assertTrue(L[R1]["usd_cap"]["own"])
        self.proj[R1] = 1.00                                                    # $1 before a step
        L, _ = self.run_tune(extra=self._ot())
        u = L[R1]["usd_cap"]
        self.assertNotIn("own", u)
        self.assertEqual(u["lvl"], 1000)                                        # its cut record is back
        self.assertEqual(u["since"], self.paced_since)
        self.assertNotIn("bid_size", L[R1])                                     # $780: still nothing to cut
        self.touch[R1] = (40.0, 42.0)                                           # its own $2,940 again: cut to its level
        L, _ = self.run_tune(extra=self._ot())
        self.assertEqual(L[R1]["bid_size"], 1020)
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1000)
        # the kill switch on a taken-over clock: its cut record back too
        self.touch[R1] = (13.0, 87.0)
        self.proj[R1] = 0.90
        L, _ = self.run_tune(extra=self._ot())
        self.assertTrue(L[R1]["usd_cap"]["own"])
        old = os.environ.get("PVD_CAP_STEP_OWN")
        os.environ["PVD_CAP_STEP_OWN"] = "0"
        try:
            L, _ = self.run_tune(extra=self._ot())
        finally:
            if old is None:
                os.environ.pop("PVD_CAP_STEP_OWN", None)
            else:
                os.environ["PVD_CAP_STEP_OWN"] = old
        self.assertNotIn("own", L[R1]["usd_cap"])
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1000)

    def test_own_takeover_left_alone_when_the_cut_binds_or_out_of_scope(self):
        self._big()
        L, _ = self.run_tune(extra=self._ot())
        self.proj[R1] = 1.05
        self._back(L, R1, "since")
        L, _ = self.run_tune(extra=self._ot())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1000)
        self.proj[R1] = 0.90                                                    # $2,940 over its $1,000: the cut binds
        L, out = self.run_tune(extra=self._ot())
        self.assertNotIn("own", L[R1]["usd_cap"])
        self.assertEqual(L[R1]["bid_size"], 1020)
        self.assertIn("0 taken from a cut", out)
        self.touch[R1] = (13.0, 87.0)                                           # $780 under its level
        self.proj[R1] = 0.70                                                    # under $0.75: the pace-off's
        L, _ = self.run_tune(extra=self._ot())
        self.assertNotIn("own", L[R1]["usd_cap"])
        self.proj[R1] = 0.90
        self.row[R1] = {"ustate": "unwinding"}                                  # not quoting to earn
        L, _ = self.run_tune(extra=self._ot())
        self.assertNotIn("own", L[R1]["usd_cap"])
        self.row = {}
        L, out = self.run_tune(extra=self._ot("--cap-usd-step-own-only", "KXFOO,KXBAR"))
        self.assertNotIn("own", L[R1]["usd_cap"])
        self.assertIn("(to $2,500, only KXBAR, KXFOO): 0 on it", out)
        L, _ = self.run_tune(extra=self._ot("--cap-usd-step-own-skip", "KXRPRESPRIMARY"))
        self.assertNotIn("own", L[R1]["usd_cap"])
        L, out = self.run_tune(extra=self._ot("--cap-usd-step-own-only", "KXRPRESPRIMARY"))
        self.assertTrue(L[R1]["usd_cap"]["own"])
        self.assertIn("1 taken from a cut that no longer binds", out)

    def _stuck(self, *more, size=1000, mins_ago=240):
        """R1 released at its $2,500 level mins_ago, then pacing $0.60; run once with a $6,000 series ceiling."""
        ago = lambda m: (datetime.now(timezone.utc) - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")
        cur = json.load(open(self.lst))
        cur["markets"][R1]["size"] = size
        self.was = {"period": cur["markets"][R1].get("period_start") or "wave-1104", "since": ago(300),
                    "released": ago(mins_ago), "why": "at its $2,500 level, the most", "lvl": 2500.0, "steps": 3,
                    "lvl_why": "$2,000 -> $2,500"}
        cur["markets"][R1]["usd_cap"] = dict(self.was)
        json.dump(cur, open(self.lst, "w"))
        self.proj[R1] = 0.60
        return self.run_tune(extra=self._st(*more))

    def _st(self, *more):
        return self._os("--cap-usd-step-own", "0.01", "--cap-usd-step-max-series", "KXRPRESPRIMARY:6000", *more)

    def test_a_released_strike_under_1_with_room_steps_again(self):
        """Jack 2026-12-19, "fix the 7 stuck": released at $2,500, the most then; the most is $6,000 now"""
        L, out = self._stuck()
        u = L[R1]["usd_cap"]
        self.assertTrue(u["own"])
        self.assertNotIn("released", u)
        self.assertNotIn("lvl", u)                                              # a fresh clock at its own size
        self.assertEqual(u["paced"], self.was)                                  # its release rides along
        self.assertNotIn("bid_size", L[R1])
        self.assertIn("under the $6,000 it can step to (taken from its release)", u["why"])
        self.assertIn("0 taken from a cut that no longer binds, 1 taken from a release", out)
        L2, out = self.run_tune(extra=self._st())                               # under 30 min: no step, no churn
        self.assertEqual(L2[R1], L[R1])
        self.assertNotIn("from a release", out)
        self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
        L, _ = self.run_tune(extra=self._st())
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 1480)                         # $980 + $500, past its own 1,000
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (1510, 1510))

    def test_a_released_one_sided_strike_steps_on_the_side_it_rests(self):
        """CAD 28JAN27 T14300: 5,550 listed a side, the bid alone resting ~$2,400. Both sides' listing is
        past the most here; the side that rests is not."""
        self._bid_only(8000)
        L, _ = self._stuck(size=8000)                                           # bid $3,200, both $7,840
        self.assertTrue(L[R1]["usd_cap"]["own"])
        self._one_back(L)
        L, _ = self.run_tune(extra=self._st())
        self.assertEqual(L[R1]["usd_cap"]["one"]["side"], "bid")
        for _ in range(9):
            self._back(L, R1, "since"); self._back(L, R1, "lvl_at")
            for k in ("usd_max",):
                if k in L[R1]:
                    L[R1][k]["at"] = self.was["since"]
            json.dump({"markets": L}, open(self.lst, "w"))
            L, _ = self.run_tune(extra=self._st())
            self._bid_only(L[R1].get("bid_size") or 8000)
        self.assertEqual(L[R1]["usd_cap"]["lvl"], 6000)                         # to the most, and no further
        self.assertEqual(L[R1]["usd_max"]["usd"], 6000)

    def test_a_released_strike_back_at_1_keeps_its_release(self):
        L, _ = self._stuck()
        self.proj[R1] = 1.02                                                    # $1 before a first step
        L, _ = self.run_tune(extra=self._st())
        self.assertEqual(L[R1]["usd_cap"], self.was)                            # released, level and all: not cut
        self.assertNotIn("bid_size", L[R1])
        self.proj[R1] = 0.95                                                    # under it again: a fresh clock again
        L, _ = self.run_tune(extra=self._st())
        self.assertTrue(L[R1]["usd_cap"]["own"])
        self.assertEqual(L[R1]["usd_cap"]["paced"], self.was)

    def test_a_released_strike_left_alone(self):
        for kw, more in (({"size": 8000}, ()),                                  # $7,840 listed: no room to step
                         ({"mins_ago": 20}, ()),                                # released 20 min ago: not judged yet
                         ({}, ("--cap-usd-step-own-skip", "KXRPRESPRIMARY"))):  # out of scope
            L, out = self._stuck(*more, **kw)
            self.assertEqual(L[R1]["usd_cap"], self.was, (kw, more))
            self.assertNotIn("from a release", out)
        self.row[R1] = {"ustate": "unwinding"}                                  # not quoting to earn
        L, _ = self._stuck()
        self.assertEqual(L[R1]["usd_cap"], self.was)

    def test_own_only_limits_a_new_clock_too(self):
        self.proj[R1] = 0.80
        L, _ = self.run_tune(extra=self._ot("--cap-usd-step-own-only", "KXFOO"))
        self.assertNotIn("usd_cap", L[R1])
        L, _ = self.run_tune(extra=self._ot("--cap-usd-step-own-only", "KXFOO,KXRPRESPRIMARY"))
        self.assertTrue(L[R1]["usd_cap"]["own"])
        L, _ = self.run_tune(extra=self._ot("--cap-usd-step-own-only", "KXFOO"))   # out of scope: clock dropped
        self.assertNotIn("usd_cap", L[R1])

    def test_judged_afresh_but_not_qualifying_stays_released(self):
        L0 = self._release()
        self.proj[R1] = 1.20                               # under the $1.30 bank line: not cut again
        L, out = self.run_tune()
        self.assertNotIn("bid_size", L[R1])
        self.assertEqual(L[R1]["usd_cap"], L0[R1]["usd_cap"])
        self.proj[R1] = 3.0
        self.rest[R1] = {"bid": [1000, 200.0], "ask": [500, 290.0]}   # resting $490: under the cap, not cut
        L, out = self.run_tune()
        self.assertNotIn("bid_size", L[R1])
        self.assertIn("released", L[R1]["usd_cap"])
        self.assertIn("0 re-cut", out)

    def test_recut_off_keeps_the_old_released_for_the_period(self):
        self._release()
        self.proj[R1] = 3.0
        L, out = self.run_tune(extra=("--cap-usd", "500", "--cap-usd-recut-min", "-1"))
        self.assertNotIn("bid_size", L[R1])
        self.assertIn("released", L[R1]["usd_cap"])
        self.assertIn("re-cut (off)", out)

    def test_dashboard_down_no_new_cut_and_the_old_one_stands(self):
        self.dash_up = False
        L, out = self.run_tune()
        self.assertNotIn("bid_size", L[R1])
        self.assertIn("pace unknown: no new cuts", out)
        self.dash_up = True
        self.run_tune()
        self.dash_up = False
        L, _ = self.run_tune()
        self.assertEqual(L[R1]["bid_size"], 510)

    def test_unset_or_the_kill_switch_undoes_the_cut(self):
        self.run_tune()
        L, out = self.run_tune(env="0")
        self.assertNotIn("bid_size", L[R1])
        self.assertNotIn("usd_cap", L[R1])
        self.assertIn("$ cap: off (PVD_CAP_USD=0): 1 cuts undone", out)
        self.run_tune()
        L, _ = self.run_tune(extra=())
        self.assertNotIn("bid_size", L[R1])
        self.assertEqual(L[R1]["size"], 1000)

    def test_an_off_side_stays_off_and_is_not_counted(self):
        L0 = json.load(open(self.lst))["markets"]
        L0[R1].update({"bid_size": 2000, "ask_size": 0})
        json.dump({"markets": L0}, open(self.lst, "w"))
        L, _ = self.run_tune()
        # 2000 x 40c = $800 -> 1250
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (1250, 0))
        self.assertEqual(L[R1]["usd_cap"]["pre"], {"bid_size": 2000})

    def test_sizes_changed_by_hand_since_the_cut_stand_and_are_cut_again(self):
        self.run_tune()
        L0 = json.load(open(self.lst))["markets"]
        L0[R1]["bid_size"] = 3000                          # someone set it after the cut
        json.dump({"markets": L0}, open(self.lst, "w"))
        L, _ = self.run_tune()
        # 3000 x 40 + 510 x 58 = $1,495.80 -> x 0.3343: 1002 / 170
        self.assertEqual(L[R1]["usd_cap"]["pre"], {"bid_size": 3000, "ask_size": 510})
        self.assertLessEqual(usd(L[R1], self.touch[R1]), 500.0)
        self.assertGreater(usd(L[R1], self.touch[R1]), 499.0)

    def test_after_the_side_multiples_and_the_bank_step_without_churn(self):
        sf = os.path.join(self.d, "side.json")
        json.dump({R1: {"bid": 2, "ask": 1}}, open(sf, "w"))
        extra = ("--cap-usd", "500", "--side-mult-file", sf, "--bank-size", "1000", "--no-drop", "--hold-max",
                 "--bank-max", "1000")
        L, out = self.run_tune(extra=extra)
        # the side multiple first: bid 2000 x 40 + ask 1000 x 58 = $1,380 -> x 0.3623: 724 / 362
        self.assertEqual((L[R1]["bid_size"], L[R1]["ask_size"]), (724, 362))
        self.assertEqual(L[R1]["usd_cap"]["pre"], {"bid_size": 2000, "ask_size": None})
        cheap1 = L[R1].get("cheap")
        L2, out2 = self.run_tune(extra=extra)
        self.assertEqual(L2[R1], L[R1])                     # the side-mult step saw its own 2000, no churn
        self.assertEqual(L2[R1].get("cheap"), cheap1)
        self.assertNotIn("WROTE", out2)

    def test_a_pinned_market_is_left_alone(self):
        self.run_tune()
        L, _ = self.run_tune(extra=("--cap-usd", "500", "--pin", f"{R1}:200"))
        self.assertEqual(L[R1]["size"], 200)
        self.assertNotIn("bid_size", L[R1])
        self.assertNotIn("usd_cap", L[R1])


class CapRestingTests(CapTests):
    """12/02 05:00-06:31Z: the cut was judged on the LISTED sizes, which the bot often does not rest
    (KXRPRESPRIMARY-28IN-TCAR: 39,375 listed, 750 resting): a new cut needs Kalshi resting > $X."""

    def test_listed_over_but_resting_under_is_not_cut(self):
        self.rest[R1] = {"bid": [750, 300.0], "ask": [0, 0.0]}
        L, _ = self.run_tune()
        self.assertNotIn("bid_size", L[R1])
        self.assertNotIn("usd_cap", L[R1])

    def test_a_market_with_no_resting_orders_is_not_cut(self):
        self.rest = {}
        L, _ = self.run_tune()
        self.assertNotIn("usd_cap", L[R1])

    def test_resting_read_fails_no_new_cut_and_a_held_one_stands(self):
        self.rest_fails = True
        L, out = self.run_tune()
        self.assertNotIn("usd_cap", L[R1])
        self.assertIn("resting read failed", out)
        self.rest_fails = False
        self.run_tune()
        self.rest_fails = True
        L, _ = self.run_tune()
        self.assertEqual(L[R1]["bid_size"], 510)

    def test_a_pace_not_from_the_bot_makes_no_new_cut(self):
        self.est_src = ""
        L, _ = self.run_tune()
        self.assertNotIn("usd_cap", L[R1])

    def test_the_contracts_closing_a_position_are_left_out(self):
        self.pos[R1] = 1000                                # long 1,000: the 1,000-lot ask closes it
        L, _ = self.run_tune()                             # adding: the $400 bid only
        self.assertNotIn("usd_cap", L[R1])
        self.pos[R1] = 500                                 # half the ask closes: $400 + $290
        L, _ = self.run_tune()
        self.assertEqual(L[R1]["usd_cap"]["rest_usd"], 690.0)


if __name__ == "__main__":
    unittest.main()
