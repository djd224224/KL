"""Tests for the TOXIC-FILL LIVE A/Bs (incentive_mm TOX_PAUSE / TOX_HALVE, Jack
2026-12-15: "Yes, build it", on the test plan of the 12/14-15 toxic-fill study):

  PAUSE  our maker fill on a side in AI & tech / Politics & approval / Weather &
         quakes opens a window; a coin flip on (market, side, trade id) pulls
         that side from fill + 60 s to fill + 61 min, or logs it (control).
  HALVE  a side whose mid moved over 5 min more than 0.5c toward it or 2c+ away
         opens an episode; a coin flip on (market, side, start) rests half its
         non-pad size until 5 min after the move ends, or logs it.

Both run on every unit since 2027-01-01 (Jack: "End the toxic fill pause AB and
Book-move halving AB test and turn both on 100%"); the coin flip's own tests stay,
for mode "ab".

A fake client, temp folders only (imm_test_sandbox).
Run: python -m unittest test_imm_tox_ab"""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()
import hashlib
import inspect
import os
import time
import unittest
from unittest import mock

import incentive_mm as imm
imm_test_sandbox.install(imm)
from incentive_mm import IncentiveMarketMaker, Quote, diff_orders  # noqa: E402

T = "KXOPENAIVSPEND-26DEC31-T5"        # a market in a pause family (patched below)
U = "KXHIGHNY-26DEC16-B40"
SALT_P, SALT_H = imm.TOX_PAUSE_SALT, imm.TOX_HALVE_SALT


def _clean():
    for p in (imm.IncentiveMarketMaker.PERSIST_PATH,
              imm.IncentiveMarketMaker.ORDER_JOURNAL_PATH):
        try:
            os.remove(imm_test_sandbox.refuse_live(p))
        except FileNotFoundError:
            pass


def _off(name):
    return os.path.join(imm.STATUS_DIR, name)


class Client:
    def __init__(self):
        self.created, self.amended = [], []

    def create_order(self, **kw):
        self.created.append(kw)
        return {"order": {"order_id": f"oid-{len(self.created)}"}}

    def amend_order(self, **kw):
        self.amended.append(kw)
        return {}


class _Base(unittest.TestCase):
    def setUp(self):
        _clean()
        self.addCleanup(_clean)
        for name in (imm.TOX_PAUSE_OFF_NAME, imm.TOX_HALVE_OFF_NAME):
            self.addCleanup(self._rm, _off(name))
        imm._off_files.clear()
        self.addCleanup(imm._off_files.clear)
        for name, v in (("OFF_FILE_TTL_S", 0.0), ("TOX_PAUSE", "ab"), ("TOX_HALVE", "ab"),
                        ("TOX_AB_FRAC", 0.5)):
            p = mock.patch.object(imm, name, v)
            p.start()
            self.addCleanup(p.stop)
        fam = {"KXOPENAIVSPEND": "AI & tech", "KXHIGHNY": "Weather & quakes"}
        p = mock.patch.object(imm, "series_family", lambda s: fam.get(s, "Sports & awards"))
        p.start()
        self.addCleanup(p.stop)
        self.bot = IncentiveMarketMaker(Client(), live=True)
        self.lines = []
        self.bot._sink = lambda name, rec: self.lines.append((name, dict(rec)))
        self.logs = []
        p = mock.patch.object(imm, "log", lambda m, *a, **k: self.logs.append(m))
        p.start()
        self.addCleanup(p.stop)
        self.now = time.time()

    @staticmethod
    def _rm(path):
        try:
            os.remove(imm_test_sandbox.refuse_live(path))
        except FileNotFoundError:
            pass

    def tox(self, ev=None, ab=None):
        return [r for n, r in self.lines if n == "tox_ab"
                and (ev is None or r.get("ev") == ev) and (ab is None or r.get("ab") == ab)]


# ---------------------------------------------------------------------------
# the knobs and the pure helpers
# ---------------------------------------------------------------------------

class TestKnobs(unittest.TestCase):
    def test_both_rules_run_on_every_unit_by_default_with_the_planned_numbers(self):
        """Jack 2027-01-01: "End the toxic fill pause AB and Book-move halving AB test and
        turn both on 100%"."""
        self.assertEqual((imm.TOX_PAUSE, imm.TOX_HALVE, imm.TOX_AB_FRAC), ("on", "on", 0.5))
        self.assertEqual(imm.TOX_PAUSE_FAMILIES,
                         ("AI & tech", "Politics & approval", "Weather & quakes"))
        self.assertEqual((imm.TOX_PAUSE_DELAY_S, imm.TOX_PAUSE_SECS), (60.0, 3600.0))
        self.assertEqual((imm.TOX_HALVE_LOOKBACK_S, imm.TOX_HALVE_TOL_S, imm.TOX_HALVE_TOWARD_C,
                          imm.TOX_HALVE_AWAY_C, imm.TOX_HALVE_TAIL_S, imm.TOX_HALVE_FACTOR),
                         (300.0, 900.0, 0.5, 2.0, 300.0, 0.5))
        self.assertEqual((imm.TOX_PAUSE_OFF_NAME, imm.TOX_HALVE_OFF_NAME),
                         ("tox_pause_off.txt", "tox_halve_off.txt"))

    def test_an_unknown_mode_is_off(self):
        for v, want in (("ab", "ab"), (" ON ", "on"), ("off", "off"), ("dry", "off"), ("1", "off")):
            with mock.patch.dict(os.environ, {"IMM_TOX_X": v}):
                self.assertEqual(imm._tox_mode("IMM_TOX_X"), want)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("IMM_TOX_X", None)
            self.assertEqual(imm._tox_mode("IMM_TOX_X"), "on")

    def test_the_config_hash_records_every_knob(self):
        for k in ("TOX_PAUSE", "TOX_HALVE", "TOX_AB_FRAC", "TOX_PAUSE_FAMILIES",
                  "TOX_PAUSE_DELAY_S", "TOX_PAUSE_SECS", "TOX_HALVE_LOOKBACK_S",
                  "TOX_HALVE_TOL_S", "TOX_HALVE_TOWARD_C", "TOX_HALVE_AWAY_C",
                  "TOX_HALVE_TAIL_S", "TOX_HALVE_FACTOR", "TOX_PAUSE_SALT", "TOX_HALVE_SALT"):
            self.assertIn(k, imm._CONFIG_CODE_KNOBS)

    def test_the_families_str_is_stable(self):
        """A sorted tuple, so the config hash does not move with the hash seed."""
        self.assertIsInstance(imm.TOX_PAUSE_FAMILIES, tuple)
        self.assertEqual(list(imm.TOX_PAUSE_FAMILIES), sorted(imm.TOX_PAUSE_FAMILIES))


class TestDraw(unittest.TestCase):
    def test_the_draw_is_the_tape_hash(self):
        key = f"{T}|bid|tid-1"
        h = hashlib.sha256(f"{key}|{SALT_P}".encode("utf-8")).hexdigest()
        u = int(h[:13], 16) / float(16 ** 13)
        self.assertEqual(imm.tox_ab_draw(key, SALT_P), (u < 0.5, u))

    def test_half_the_draws_are_treated(self):
        n = sum(imm.tox_ab_draw(f"{T}|bid|t{i}", SALT_P)[0] for i in range(4000))
        self.assertTrue(0.46 * 4000 <= n <= 0.54 * 4000, n)

    def test_frac_one_treats_all_and_zero_none(self):
        with mock.patch.object(imm, "TOX_AB_FRAC", 1.0):
            self.assertTrue(all(imm.tox_ab_draw(f"k{i}", SALT_H)[0] for i in range(200)))
        with mock.patch.object(imm, "TOX_AB_FRAC", 0.0):
            self.assertFalse(any(imm.tox_ab_draw(f"k{i}", SALT_H)[0] for i in range(200)))

    def test_the_two_tests_draw_apart(self):
        """Different salts: the pause and the halving are independent coins."""
        a = [imm.tox_ab_draw(f"k{i}", SALT_P)[1] for i in range(50)]
        b = [imm.tox_ab_draw(f"k{i}", SALT_H)[1] for i in range(50)]
        self.assertNotEqual(a, b)


class TestDrift(unittest.TestCase):
    """The replay's (durations.py) predicate: mid now less the last mid read at
    or before now - 5 min, within 15 min of that moment; + away from the side."""
    H = [(1000.0, 50.0)]

    def d(self, mid, now, side, h=None):
        return imm.tox_drift(self.H if h is None else h, mid, now, side)

    def test_the_sign_by_side(self):
        self.assertEqual(self.d(49.0, 1300.0, "bid"), -1.0)      # down: toward a bid
        self.assertEqual(self.d(49.0, 1300.0, "ask"), 1.0)       # down: away from an ask
        self.assertEqual(self.d(52.0, 1300.0, "ask"), -2.0)

    def test_toward_needs_more_than_half_a_cent(self):
        """d < -0.5 (1c+ on whole-cent books) or d >= 2: exactly as replayed."""
        self.assertFalse(imm.tox_moved(self.d(49.5, 1300.0, "bid")))
        self.assertTrue(imm.tox_moved(self.d(49.0, 1300.0, "bid")))
        self.assertFalse(imm.tox_moved(self.d(51.5, 1300.0, "bid")))
        self.assertTrue(imm.tox_moved(self.d(52.0, 1300.0, "bid")))
        self.assertFalse(imm.tox_moved(None))

    def test_no_read_old_enough_or_too_old(self):
        self.assertIsNone(self.d(49.0, 1299.0, "bid"))           # the read is after now - 5 min
        self.assertIsNotNone(self.d(49.0, 1000.0 + 300 + 900, "bid"))
        self.assertIsNone(self.d(49.0, 1000.0 + 300 + 900.5, "bid"))   # 15 min + stale
        self.assertIsNone(self.d(None, 1300.0, "bid"))           # no current mid

    def test_the_last_read_at_or_before_the_moment(self):
        h = [(1000.0, 50.0), (1100.0, 48.0), (1250.0, 47.0)]
        self.assertEqual(imm.tox_drift(h, 47.0, 1400.0, "bid"), -1.0)   # vs 48 at 1100
        self.assertEqual(imm.tox_drift(h, 47.0, 1360.0, "bid"), -3.0)   # vs 50 at 1000

    def test_the_mid(self):
        self.assertEqual(imm.tox_mid_of(40, 44), 42.0)
        self.assertIsNone(imm.tox_mid_of(44, 44))                # locked
        self.assertIsNone(imm.tox_mid_of(45, 44))                # crossed
        self.assertIsNone(imm.tox_mid_of(None, 44))


class TestHalveQuotes(unittest.TestCase):
    def test_non_pad_quotes_on_the_side_rest_half(self):
        qs = [Quote(T, "bid", 40, 1000), Quote(T, "bid", 39, 501), Quote(T, "bid", 1, 5000, is_pad=True),
              Quote(T, "ask", 45, 800), Quote(U, "bid", 40, 1000)]
        out, cut = imm.tox_halve_quotes(qs, {(T, "bid")}, 0.5)
        self.assertEqual([q.count for q in out], [500, 251, 5000, 800, 1000])
        self.assertEqual((out[0].keep_max, out[1].keep_max), (500.0, 251.0))
        self.assertIsNone(out[2].keep_max)                       # the pad as built
        self.assertEqual(out[3], qs[3])
        self.assertEqual(out[4], qs[4])
        self.assertEqual(cut, {(T, "bid"): [1501, 751]})

    def test_one_contract_stays_one(self):
        out, cut = imm.tox_halve_quotes([Quote(T, "ask", 60, 1)], {(T, "ask")}, 0.5)
        self.assertEqual((out[0].count, out[0].keep_max, cut), (1, None, {(T, "ask"): [1, 1]}))

    def test_a_tighter_keep_max_stays(self):
        out, _ = imm.tox_halve_quotes([Quote(T, "bid", 40, 1000, keep_max=300.0)], {(T, "bid")}, 0.5)
        self.assertEqual((out[0].count, out[0].keep_max), (500, 300.0))

    def test_the_diff_amends_down_then_back_up(self):
        """The cut is an amend down (keeps the queue place); the way back an
        amend up, as BACK OF THE LINE's +1 is."""
        now = time.time()
        rest = [{"order_id": "o1", "ticker": T, "side": "yes", "action": "buy",
                 "yes_price": 40, "remaining_count": 1000, "status": "resting"}]
        half, _ = imm.tox_halve_quotes([Quote(T, "bid", 40, 1000)], {(T, "bid")}, 0.5)
        with mock.patch.object(imm, "LADDER_MODE", "atref"):
            p, c, a = diff_orders(half, rest, {"o1": now}, now)
            self.assertEqual((p, c, [(o["order_id"], q.count) for o, q in a]), ([], [], [("o1", 500)]))
            rest[0]["remaining_count"] = 500
            self.assertEqual(diff_orders(half, rest, {"o1": now}, now), ([], [], []))
            p, c, a = diff_orders([Quote(T, "bid", 40, 1000)], rest, {"o1": now}, now)
            self.assertEqual((p, c, [(o["order_id"], q.count) for o, q in a]), ([], [], [("o1", 1000)]))


# ---------------------------------------------------------------------------
# the pause
# ---------------------------------------------------------------------------

class TestPause(_Base):
    def fill(self, ts, tid="tid-1", t=T, side="bid", px=40.0, ct=10.0):
        """The pause's queue entry as _tox_pause_note_fill writes it."""
        self.bot._tox_pending.append((ts, t, side, tid, ct, px, imm.series_family(imm.series_of(t))))

    def quotes(self):
        return [Quote(T, "bid", 40, 100), Quote(T, "bid", 1, 900, is_pad=True), Quote(T, "ask", 45, 100),
                Quote(U, "bid", 40, 100)]

    def test_a_maker_fill_queues_and_a_pad_taker_or_other_family_does_not(self):
        f = {"ts": self.now - 5, "trade_id": "tid-9", "order_id": "o9"}
        self.bot._tox_pause_note_fill(f, T, "yes", "buy", 10.0, 40.0, ("bid", 40, 10, 10), self.now)
        # whole seconds, as _fill_ts gives them (the fills sink's ts, the replay's)
        self.assertEqual(self.bot._tox_pending,
                         [(float(int(self.now - 5)), T, "bid", "tid-9", 10.0, 40.0, "AI & tech")])
        self.bot._tox_pending.clear()
        self.bot._tox_pause_note_fill(f, T, "yes", "buy", 10.0, 1.0, ("bid", 1, 10, 10), self.now)
        self.assertEqual(self.bot._tox_pending, [])             # a 1c pad
        self.bot._tox_pause_note_fill(f, "KXNBAGAME-26DEC16-LAL", "yes", "buy", 10.0, 40.0,
                                      ("bid", 40, 10, 10), self.now)
        self.assertEqual(self.bot._tox_pending, [])             # not a pause family
        old = {"ts": self.now - 3661, "trade_id": "tid-old"}
        self.bot._tox_pause_note_fill(old, T, "yes", "buy", 10.0, 40.0, ("bid", 40, 10, 10), self.now)
        self.assertEqual(self.bot._tox_pending, [])             # its window is over already

    def test_the_side_comes_from_kalshi_when_nothing_joins(self):
        f = {"ts": self.now, "trade_id": "tid-2"}
        self.bot._tox_pause_note_fill(f, T, "no", "buy", 5.0, 60.0, None, self.now)   # NO buy = our ask
        self.assertEqual(self.bot._tox_pending[0][2], "ask")

    def test_book_fill_queues_a_maker_fill_and_not_a_taker(self):
        f = {"ts": int(self.now), "trade_id": "tid-3", "order_id": "o3", "ticker": T,
             "side": "yes", "action": "buy", "count": 4, "yes_price": 40, "is_taker": False}
        self.bot._book_fill(f, self.now)
        self.assertEqual([p[3] for p in self.bot._tox_pending], ["tid-3"])
        f2 = dict(f, trade_id="tid-4", is_taker=True)
        self.bot._book_fill(f2, self.now)
        self.assertEqual([p[3] for p in self.bot._tox_pending], ["tid-3"])

    def test_the_pause_arm_pulls_the_hit_side_from_fill_plus_60s(self):
        with mock.patch.object(imm, "TOX_AB_FRAC", 1.0):
            self.fill(self.now)
            out = self.bot._tox_pause_step(self.quotes(), self.now + 30)
            self.assertEqual(len(out), 4)                        # before the pull
            out = self.bot._tox_pause_step(self.quotes(), self.now + 61)
            self.assertEqual([(q.ticker, q.book_side, q.price_cents) for q in out],
                             [(T, "ask", 45), (U, "bid", 40)])   # rungs and pads off, ask on
            out = self.bot._tox_pause_step(self.quotes(), self.now + 60 + 3599)
            self.assertEqual(len(out), 2)
            out = self.bot._tox_pause_step(self.quotes(), self.now + 60 + 3601)
            self.assertEqual(len(out), 4)                        # back
        op, cl = self.tox("open", "pause"), self.tox("close", "pause")
        self.assertEqual(len(op), 1)
        self.assertEqual((op[0]["arm"], op[0]["side"], op[0]["ticker"], op[0]["family"]),
                         ("pause", "bid", T, "AI & tech"))
        self.assertAlmostEqual(op[0]["window_at"], self.now + 60, places=2)
        self.assertAlmostEqual(op[0]["until"], self.now + 3660, places=2)
        self.assertEqual(op[0]["hkey"], f"{T}|bid|tid-1")
        self.assertEqual([c["reason"] for c in cl], ["end"])
        self.assertEqual(cl[0]["pull_ts"], round(self.now + 61, 1))
        self.assertEqual(self.bot.state.tox_pause_win, {})

    def test_the_control_arm_logs_the_same_window_and_pulls_nothing(self):
        with mock.patch.object(imm, "TOX_AB_FRAC", 0.0):
            self.fill(self.now)
            for dt in (60, 1800, 3659):
                self.assertEqual(len(self.bot._tox_pause_step(self.quotes(), self.now + dt)), 4)
            self.bot._tox_pause_step(self.quotes(), self.now + 3661)
        self.assertEqual([r["arm"] for r in self.tox("open")], ["control"])
        self.assertEqual([r["arm"] for r in self.tox("close")], ["control"])

    def test_the_arm_is_the_hash_of_market_side_and_trade(self):
        self.fill(self.now, tid="tid-77")
        self.bot._tox_pause_step([], self.now)
        treat, u = imm.tox_ab_draw(f"{T}|bid|tid-77", SALT_P)
        r = self.tox("open")[0]
        self.assertEqual((r["arm"], r["u"]), ("pause" if treat else "control", round(u, 8)))

    def test_a_lead_in_fill_runs_the_window_on_and_an_inside_fill_opens_nothing(self):
        with mock.patch.object(imm, "TOX_AB_FRAC", 1.0):
            self.fill(self.now, tid="a")
            self.bot._tox_pause_step([], self.now + 1)
            self.fill(self.now + 30, tid="b")                    # before the pull: runs it on
            self.bot._tox_pause_step([], self.now + 31)
            w = self.bot.state.tox_pause_win[f"{T}|bid"]
            self.assertAlmostEqual(w["a"], self.now + 60, places=2)
            self.assertAlmostEqual(w["until"], self.now + 3690, places=2)
            self.fill(self.now + 600, tid="c")                   # inside the pause
            self.bot._tox_pause_step([], self.now + 601)
            self.assertEqual((w["n_ext"], w["n_inside"]), (1, 1))
        self.assertEqual(len(self.tox("open")), 1)
        self.assertEqual([r["trade_id"] for r in self.tox("extend")], ["b"])

    def test_a_fill_after_the_window_opens_a_new_one(self):
        self.fill(self.now, tid="a")
        self.bot._tox_pause_step([], self.now + 1)
        self.fill(self.now + 3700, tid="z")
        self.bot._tox_pause_step([], self.now + 3701)            # same cycle: close, then open
        self.assertEqual([r["hkey"].split("|")[-1] for r in self.tox("open")], ["a", "z"])
        self.assertEqual([r["reason"] for r in self.tox("close")], ["end"])

    def test_the_queue_opens_in_ts_order(self):
        """Kalshi pages fills newest first: the oldest fill opens the window."""
        self.fill(self.now + 30, tid="newer")
        self.fill(self.now, tid="older")
        self.bot._tox_pause_step([], self.now + 31)
        self.assertEqual(self.tox("open")[0]["trade_id"], "older")
        self.assertEqual(self.tox("extend")[0]["trade_id"], "newer")

    def test_each_side_and_market_has_its_own_window(self):
        with mock.patch.object(imm, "TOX_AB_FRAC", 1.0):
            self.fill(self.now, side="ask")
            out = self.bot._tox_pause_step(self.quotes(), self.now + 61)
        self.assertEqual([(q.ticker, q.book_side) for q in out],
                         [(T, "bid"), (T, "bid"), (U, "bid")])

    def test_the_off_file_closes_every_window_and_pulls_nothing(self):
        with mock.patch.object(imm, "TOX_AB_FRAC", 1.0):
            self.fill(self.now)
            self.assertEqual(len(self.bot._tox_pause_step(self.quotes(), self.now + 61)), 2)
            open(_off(imm.TOX_PAUSE_OFF_NAME), "w").close()
            imm._off_files.clear()
            self.assertEqual(len(self.bot._tox_pause_step(self.quotes(), self.now + 62)), 4)
        self.assertEqual([r["reason"] for r in self.tox("close")], ["off"])
        self.assertEqual(self.bot.state.tox_pause_win, {})
        self.bot._tox_pause_note_fill({"ts": self.now, "trade_id": "x"}, T, "yes", "buy",
                                      1.0, 40.0, ("bid", 40, 1, 1), self.now)
        self.assertEqual(self.bot._tox_pending, [])

    def test_a_fast_tick_does_not_stamp_the_pull(self):
        with mock.patch.object(imm, "TOX_AB_FRAC", 1.0):
            self.fill(self.now)
            self.bot._tox_pause_step([], self.now + 61, fast_only=True)
            self.assertIsNone(self.bot.state.tox_pause_win[f"{T}|bid"]["pull_ts"])
            self.bot._tox_pause_step([], self.now + 90)
            self.assertEqual(self.bot.state.tox_pause_win[f"{T}|bid"]["pull_ts"], round(self.now + 90, 1))

    def test_a_held_side_keeps_its_draw_and_is_flagged(self):
        self.bot.state.toxic_halt_until[f"{T}|bid"] = self.now + 600
        with mock.patch.object(imm, "TOXIC_HALT", True):
            self.fill(self.now)
            self.bot._tox_pause_step([], self.now + 1)
        r = self.tox("open")[0]
        self.assertEqual(r["held"], "toxic")
        self.assertIn(r["arm"], ("pause", "control"))

    def test_open_windows_ride_a_restart(self):
        with mock.patch.object(imm, "TOX_AB_FRAC", 1.0):
            self.fill(self.now)
            self.bot._tox_pause_step([], self.now + 1)
        self.assertTrue(self.bot._save_persist())
        bot2 = IncentiveMarketMaker(Client(), live=True)
        w = bot2.state.tox_pause_win.get(f"{T}|bid")
        self.assertIsNotNone(w)
        self.assertEqual(w["arm"], "pause")
        self.assertAlmostEqual(w["until"], self.now + 3660, places=2)
        out = bot2._tox_pause_step([Quote(T, "bid", 40, 100)], self.now + 120)
        self.assertEqual(out, [])

    def test_a_failure_sends_the_quotes_as_built_and_says_so_once(self):
        self.fill(self.now)
        with mock.patch.object(self.bot, "_tox_pause_fill", side_effect=RuntimeError("boom")):
            qs = self.quotes()
            self.assertEqual(self.bot._tox_pause_step(qs, self.now + 61), qs)
            self.fill(self.now)
            self.bot._tox_pause_step(qs, self.now + 62)
        said = [m for m in self.logs if "toxic-fill A/B pause step failed" in m]
        self.assertEqual(len(said), 1)
        self.assertEqual(self.bot._tox_st["errors"], 2)

    def test_the_reward_rate_runs_into_the_window_only_while_it_is_on(self):
        self.fill(self.now)
        self.bot._tox_pause_step([], self.now + 1)
        w = self.bot.state.tox_pause_win[f"{T}|bid"]
        self.bot._tox_rate(T, 0.1, 864.0, self.now + 30)        # before the pull: nothing
        self.assertIsNone(w["rate_last"])
        self.bot._tox_rate(T, 0.1, 864.0, self.now + 61)
        self.bot._tox_rate(T, 0.1, 864.0, self.now + 161)       # 86.4 $/day x 100 s
        self.assertAlmostEqual(w["rate_usd"], 0.1)
        self.assertAlmostEqual(w["rate_s"], 100.0)
        self.bot._tox_rate(T, 0.1, 864.0, self.now + 1000)      # a gap over 300 s: not counted
        self.assertAlmostEqual(w["rate_s"], 100.0)


# ---------------------------------------------------------------------------
# the halving
# ---------------------------------------------------------------------------

class TestHalve(_Base):
    def read(self, t, bid, ask, at):
        self.bot._tox_observe(t, bid, ask, at)

    def quotes(self):
        return [Quote(T, "bid", 40, 1000), Quote(T, "bid", 1, 900, is_pad=True),
                Quote(T, "ask", 45, 600), Quote(U, "bid", 40, 100)]

    def move(self, frac):
        """T's mid falls 1c over 5 min: a move toward its bid (away from its ask)."""
        with mock.patch.object(imm, "TOX_AB_FRAC", frac):
            for dt in range(0, 301, 30):
                self.read(T, 42, 44, self.now + dt) if dt < 300 else self.read(T, 41, 43, self.now + dt)
            return self.bot._tox_halve_step(self.quotes(), self.now + 300)

    def test_a_move_toward_the_bid_halves_the_bid_rungs(self):
        out = self.move(1.0)
        self.assertEqual([(q.book_side, q.count, q.is_pad) for q in out],
                         [("bid", 500, False), ("bid", 900, True), ("ask", 600, False), ("bid", 100, False)])
        op = self.tox("open", "halve")
        self.assertEqual([(r["side"], r["arm"], r["quoting"], r["drift"], r["prev_mid"], r["mid"])
                          for r in op], [("bid", "halve", 1000, -1.0, 43.0, 42.0)])
        ep = self.bot._tox_ep[(T, "bid")]
        self.assertEqual((ep["cut_at"], ep["cut_max"], ep["cut_cycles"]), (self.now + 300, 500, 1))

    def test_the_control_arm_logs_and_cuts_nothing(self):
        out = self.move(0.0)
        self.assertEqual(out, self.quotes())
        self.assertEqual([r["arm"] for r in self.tox("open")], ["control"])

    def test_the_ask_side_is_not_moved_by_a_1c_fall(self):
        """-1c is 1c AWAY from the ask: under the 2c away bar."""
        self.move(1.0)
        self.assertNotIn((T, "ask"), self.bot._tox_ep)

    def test_the_episode_runs_to_5_min_after_the_move_ends(self):
        self.move(1.0)
        t0 = self.now + 300
        self.read(T, 41, 43, t0 + 300)          # 5 min on: the mid 5 min ago was the new one
        ep = self.bot._tox_ep[(T, "bid")]
        self.assertFalse(ep["moving"])
        self.assertEqual(ep["end"], t0 + 300)
        self.read(T, 41, 43, t0 + 599)
        self.assertIn((T, "bid"), self.bot._tox_ep)
        self.assertEqual(len(self.bot._tox_halve_step(self.quotes(), t0 + 599)), 4)
        self.assertEqual(self.bot._tox_halve_step(self.quotes(), t0 + 599)[0].count, 500)
        self.read(T, 41, 43, t0 + 600)
        self.assertNotIn((T, "bid"), self.bot._tox_ep)
        self.assertEqual(self.bot._tox_halve_step(self.quotes(), t0 + 600)[0].count, 1000)
        cl = self.tox("close", "halve")
        self.assertEqual([(r["reason"], r["start"], r["move_end"], r["moves"]) for r in cl],
                         [("end", round(self.now + 300, 1), round(t0 + 300, 1), 1)])

    def test_a_move_inside_the_tail_runs_the_same_episode_on(self):
        self.move(1.0)
        t0 = self.now + 300
        self.read(T, 41, 43, t0 + 300)                          # the move ends
        self.read(T, 40, 42, t0 + 400)                          # 1c more inside the tail
        ep = self.bot._tox_ep[(T, "bid")]
        self.assertEqual((ep["moving"], ep["moves"]), (True, 2))
        self.assertEqual(len(self.tox("open")), 1)

    def test_an_unread_market_is_judged_on_its_last_read(self):
        self.move(1.0)
        t0 = self.now + 300
        for dt in (60, 300, 600, 900):                          # the loop never reads T again
            self.bot._tox_halve_step([], t0 + dt)
        self.assertNotIn((T, "bid"), self.bot._tox_ep)
        self.assertEqual([r["reason"] for r in self.tox("close")], ["end"])

    def test_the_off_file_closes_every_episode_and_cuts_nothing(self):
        self.move(1.0)
        open(_off(imm.TOX_HALVE_OFF_NAME), "w").close()
        imm._off_files.clear()
        out = self.bot._tox_halve_step(self.quotes(), self.now + 330)
        self.assertEqual(out, self.quotes())
        self.assertEqual([r["reason"] for r in self.tox("close")], ["off"])
        self.assertEqual((self.bot._tox_ep, self.bot._tox_mid), ({}, {}))

    def test_no_book_no_episode(self):
        for dt in range(0, 601, 30):
            self.read(T, None, 44, self.now + dt)
        self.read(T, 44, 44, self.now + 630)                     # locked
        self.assertEqual(self.bot._tox_ep, {})

    def test_the_record_keeps_changes_and_a_beat(self):
        for dt in range(0, 200, 10):
            self.read(T, 40, 44, self.now + dt)
        h = list(self.bot._tox_mid[T])
        self.assertEqual([round(x - self.now) for x, _ in h], [0, 60, 120, 180])
        self.read(T, 41, 44, self.now + 195)
        self.assertEqual(self.bot._tox_mid[T][-1], (self.now + 195, 42.5))

    def test_the_draw_is_the_hash_of_market_side_and_start(self):
        self.move(0.5)
        r = self.tox("open")[0]
        treat, u = imm.tox_ab_draw(r["hkey"], SALT_H)
        self.assertEqual(r["hkey"], f"{T}|bid|{int(round((self.now + 300) * 1000))}")
        self.assertEqual((r["arm"], r["u"]), ("halve" if treat else "control", round(u, 8)))

    def test_a_failure_sends_the_quotes_as_built_and_says_so_once(self):
        self.move(1.0)
        with mock.patch.object(imm, "tox_halve_quotes", side_effect=RuntimeError("boom")):
            qs = self.quotes()
            self.assertEqual(self.bot._tox_halve_step(qs, self.now + 330), qs)
            self.assertEqual(self.bot._tox_halve_step(qs, self.now + 360), qs)
        self.assertEqual(len([m for m in self.logs if "halve step failed" in m]), 1)


class TestScorerAgrees(unittest.TestCase):
    """imm_tox_ab_report recomputes the bot's draws and prices its cut: the two
    must not drift apart."""

    def test_the_draw_and_the_cut(self):
        import imm_tox_ab_report as rep
        for k in (f"{T}|bid|tid-1", f"{U}|ask|1797379200000"):
            for salt in (SALT_P, SALT_H):
                self.assertEqual(rep.draw_of(k, salt), imm.tox_ab_draw(k, salt)[1])
        self.assertEqual(rep.HALVE_FACTOR, imm.TOX_HALVE_FACTOR)
        self.assertEqual(rep.POST_S, 1800.0)


# ---------------------------------------------------------------------------
# both rules on every unit (Jack 2027-01-01)
# ---------------------------------------------------------------------------

class TestOnForEveryUnit(_Base):
    """Jack 2027-01-01: "End the toxic fill pause AB and Book-move halving AB test and turn both on
    100%": mode "on", at the coin flip's own 0.5, so only the mode can treat every unit."""
    def setUp(self):
        super().setUp()
        for name in ("TOX_PAUSE", "TOX_HALVE"):
            p = mock.patch.object(imm, name, "on")
            p.start()
            self.addCleanup(p.stop)

    def control_tid(self, side="bid"):
        """A trade id the coin flip would have left alone."""
        return next(f"c{i}" for i in range(1000) if not imm.tox_ab_draw(f"{T}|{side}|c{i}", SALT_P)[0])

    def fill(self, ts, tid, t=T, side="bid"):
        self.bot._tox_pending.append((ts, t, side, tid, 10.0, 40.0, imm.series_family(imm.series_of(t))))

    def test_a_fill_the_coin_left_alone_pauses_its_side(self):
        self.fill(self.now, self.control_tid())
        qs = [Quote(T, "bid", 40, 100), Quote(T, "ask", 45, 100)]
        self.assertEqual(self.bot._tox_pause_step(qs, self.now + 61), [qs[1]])
        r = self.tox("open", "pause")[0]
        self.assertEqual((r["arm"], r["mode"], r["u"]), ("pause", "on", None))

    def test_every_fill_pauses(self):
        for i in range(40):
            self.fill(self.now, f"t{i}", t=f"KXOPENAIVSPEND-26DEC31-T{i}")
        self.bot._tox_pause_step([], self.now + 1)
        self.assertEqual([r["arm"] for r in self.tox("open", "pause")], ["pause"] * 40)

    def test_a_move_the_coin_left_alone_rests_half(self):
        # a start second the coin would have left alone, so "ab" would cut nothing here
        t0 = next(float(s) for s in range(int(self.now), int(self.now) + 1000)
                  if not imm.tox_ab_draw(f"{T}|bid|{(s + 300) * 1000}", SALT_H)[0])
        for dt in range(0, 300, 30):
            self.bot._tox_observe(T, 42, 44, t0 + dt)
        self.bot._tox_observe(T, 41, 43, t0 + 300)
        out = self.bot._tox_halve_step([Quote(T, "bid", 40, 1000), Quote(T, "ask", 45, 600)], t0 + 300)
        self.assertEqual([(q.book_side, q.count) for q in out], [("bid", 500), ("ask", 600)])
        r = self.tox("open", "halve")[0]
        self.assertEqual((r["arm"], r["mode"], r["u"]), ("halve", "on", None))
        self.assertFalse(imm.tox_ab_draw(r["hkey"], SALT_H)[0])

    def test_a_control_window_saved_by_the_test_runs_out_and_the_next_fill_pauses(self):
        tid = self.control_tid()
        with mock.patch.object(imm, "TOX_PAUSE", "ab"):
            self.fill(self.now, tid)
            self.bot._tox_pause_step([], self.now + 1)
        self.assertTrue(self.bot._save_persist())
        bot = self.bot = IncentiveMarketMaker(Client(), live=True)
        bot._sink = lambda name, rec: self.lines.append((name, dict(rec)))
        q = [Quote(T, "bid", 40, 100)]
        self.assertEqual(bot.state.tox_pause_win[f"{T}|bid"]["arm"], "control")
        self.assertEqual(bot._tox_pause_step(q, self.now + 1800), q)
        self.assertEqual(bot._tox_pause_step(q, self.now + 3661), q)
        self.assertEqual(bot.state.tox_pause_win, {})                     # an hour at most
        self.fill(self.now + 3700, tid)
        self.assertEqual(bot._tox_pause_step(q, self.now + 3761), [])

    def test_the_off_files_still_stop_both(self):
        for name in (imm.TOX_PAUSE_OFF_NAME, imm.TOX_HALVE_OFF_NAME):
            open(_off(name), "w").close()
        imm._off_files.clear()
        self.fill(self.now, "x")
        q = [Quote(T, "bid", 40, 1000)]
        self.assertEqual(self.bot._tox_pause_step(q, self.now + 61), q)
        for dt in range(0, 300, 30):
            self.bot._tox_observe(T, 42, 44, self.now + dt)
        self.bot._tox_observe(T, 41, 43, self.now + 300)
        self.assertEqual(self.bot._tox_halve_step(q, self.now + 300), q)


# ---------------------------------------------------------------------------
# the cycle's wiring
# ---------------------------------------------------------------------------

class TestWiring(unittest.TestCase):
    def test_the_cycle_runs_both_steps_in_place(self):
        src = inspect.getsource(IncentiveMarketMaker.run_cycle)
        pause = src.index("desired = self._tox_pause_step(desired, now_ts, fast_only)")
        halve = src.index("desired = self._tox_halve_step(desired, now_ts)")
        self.assertLess(src.index("self.bait_side_stopped(q.ticker"), pause)
        self.assertLess(pause, src.index("self.sweep_held(self._event_of(q.ticker)"))
        # after every sizing rule but the hard cap, which stays last (its own test)
        self.assertLess(src.index("desired = self._market_usd_cap(desired"), halve)
        self.assertLess(halve, src.index("hard_order_cap(desired)"))
        obs = src.index("self._tox_observe(t, ext_bid, ext_ask, now_ts)")
        self.assertLess(obs, src.index("# Mid-move circuit breaker"))
        self.assertLess(src.index("self._last_panel[t] = {"),
                        src.index("self._tox_rate(t, frac, meta.dollars_per_day, now_ts)"))

    def test_book_fill_notes_maker_fills_for_the_pause(self):
        src = inspect.getsource(IncentiveMarketMaker._book_fill)
        self.assertIn("self._tox_pause_note_fill(f, tkr, side, action, count, px_cents,", src)
        self.assertLess(src.index("join = self._log_fill("), src.index("self._tox_pause_note_fill("))

    def test_the_start_writes_a_boot_line_and_the_banner(self):
        src = inspect.getsource(IncentiveMarketMaker.run)
        self.assertIn('"ab": "boot"', src)
        self.assertIn("toxic-fill A/Bs (2026-12-15)", src)

    def test_the_status_block(self):
        bot = IncentiveMarketMaker(Client(), live=True)
        out = bot._latency_status()
        self.assertIn("tox_ab", out)
        self.assertEqual((out["tox_ab"]["pause"], out["tox_ab"]["halve"]), (imm.TOX_PAUSE, imm.TOX_HALVE))


if __name__ == "__main__":
    unittest.main()
