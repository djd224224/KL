"""Tests for imm_limits_audit.py. Run by module name only:

    python -m unittest test_imm_limits_audit

Sandboxed: every file lives in a temp dir, Kalshi is a fake reader, alerts go to a fake
sender, and subprocess.run is replaced so nothing can text or email. imm_test_sandbox is
installed before the audit is imported. Nothing here imports incentive_mm;
TestBotSourceDrift reads its source as text."""
import contextlib
import glob
import gzip
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# every test module installs the sandbox (test_imm_test_sandbox, rule of 12/03): the
# audit's own live paths (LIVE_STATUS_DIR, the --status-dir default) point at a temp
# folder before it is imported, and any write into the live run-logs is refused
import imm_test_sandbox  # noqa: E402
imm_test_sandbox.install()

import imm_limits_audit as A  # noqa: E402

T0 = datetime(2026, 12, 4, 12, 10, tzinfo=timezone.utc)
_TMP = None
_REAL_RUN = subprocess.run


def setUpModule():
    global _TMP
    _TMP = tempfile.mkdtemp(prefix="imm_limits_audit_test_")

    def _no_subprocess(*a, **kw):
        raise AssertionError(f"a test tried to run a subprocess: {a[:1]}")
    A.subprocess.run = _no_subprocess          # nothing texts or emails from here


def tearDownModule():
    A.subprocess.run = _REAL_RUN
    if _TMP and os.path.isdir(_TMP):
        shutil.rmtree(_TMP, ignore_errors=True)


def z(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def knobs(**over):
    k = A.resolve_knobs({}, _TMP)
    k.update(over)
    return k


def order(t, side, px, n, oid="o1"):
    return {"ticker": t, "side": side, "yes_c": float(px), "n": float(n), "id": oid,
            "created": "2026-12-04T12:07:58Z"}


def cfg(waves=None, cheap=None, switches=None, stops=None, crypto_stops=None, skipped=None, k=None):
    k = k or knobs()
    w, sk = A.load_wave_list({"markets": waves or {}}, k)
    c, _bad = A.load_cheap({"markets": cheap or {}}, k)
    for t in list(c):
        if t in w:
            c.pop(t)
    sk.update(skipped or {})
    sw = {A.HALT_FILE: None, A.UNWIND_ONLY_FILE: None, A.UNWIND_WAVES_FILE: None,
          A.UNWIND_WAVES_ONLY_FILE: None}
    sw.update(switches or {})
    return {"switches": sw, "waves": w, "skipped": sk, "cheap": c, "cheap_bad": {},
            "stops": stops or {}, "crypto_stops": crypto_stops or {}}


AHEAD = z(T0 + timedelta(days=3))
PAST = z(T0 - timedelta(hours=7))           # the stubs' 12/04 05:00Z
STUB = {"stop": AHEAD, "size": 40, "bid_size": 40, "ask_size": 40, "kind": "dead"}
FULL = {"stop": AHEAD, "bid_max": 10, "ask_min": 90, "size": 300, "kind": "dead"}


def rules(found):
    return sorted((f["rule"], f["side"]) for f in found)


class TestParseOrder(unittest.TestCase):
    def test_v2_shape(self):
        o = A.parse_order({"ticker": "KX-A", "book_side": "ask", "price_dollars": "0.0350",
                           "remaining_count_fp": "320.00", "order_id": "x",
                           "created_time": "2026-12-05T05:02:00Z"})
        self.assertEqual((o["side"], o["yes_c"], o["n"]), ("ask", 3.5, 320.0))

    def test_legacy_side_action(self):
        o = A.parse_order({"ticker": "KX-A", "side": "no", "action": "buy", "no_price": 97,
                           "remaining_count": 80})
        self.assertEqual((o["side"], o["yes_c"], o["n"]), ("ask", 3.0, 80.0))
        o = A.parse_order({"ticker": "KX-A", "side": "yes", "action": "buy", "yes_price": 4,
                           "count": 40})
        self.assertEqual((o["side"], o["yes_c"], o["n"]), ("bid", 4.0, 40.0))

    def test_no_price_dollars_and_subpenny(self):
        o = A.parse_order({"ticker": "KX-A", "book_side": "bid", "no_price_dollars": "0.997",
                           "remaining_count": 5})
        self.assertAlmostEqual(o["yes_c"], 0.3, places=6)

    def test_unreadable(self):
        self.assertIsNone(A.parse_order({"ticker": "KX-A", "book_side": "bid"}))
        self.assertIsNone(A.parse_order({"ticker": "KX-A", "side": "maybe", "action": "buy",
                                         "yes_price": 4}))


class TestLoadWaveList(unittest.TestCase):
    def test_sizes_off_and_cap(self):
        w, sk = A.load_wave_list({"markets": {
            "KX-A": dict(FULL, bid_size=0, ask_size=600),
            "KX-B": dict(FULL, max_position=50)}}, knobs())
        a = w["KX-A"]
        self.assertEqual((a["bsize"], a["asize"], a["off"]), (1, 600, {"bid"}))
        self.assertEqual(a["max_pos"], 40 * 600 / 40)
        self.assertEqual(w["KX-B"]["max_pos"], 50.0)
        self.assertEqual(sk, {})

    def test_no_limits_loads_off(self):
        w, sk = A.load_wave_list({"markets": {"KX-A": STUB}}, knobs())
        self.assertTrue(w["KX-A"]["no_limits"])
        self.assertEqual(w["KX-A"]["off"], {"bid", "ask"})
        w, sk = A.load_wave_list({"markets": {"KX-A": STUB}}, knobs(no_limits_off=False))
        self.assertNotIn("KX-A", w)
        self.assertIn("KX-A", sk)

    def test_stop_from_file_none_skipped_ens_ignored(self):
        doc = {"stop": AHEAD, "markets": {"KX-A": {"bid_max": 1, "ask_min": 99}}}
        w, sk = A.load_wave_list(doc, knobs())
        self.assertIn("KX-A", w)
        w, sk = A.load_wave_list({"markets": {"KX-A": {"bid_max": 1, "ask_min": 99}}}, knobs())
        self.assertIn("KX-A", sk)
        w, sk = A.load_wave_list({"markets": {"KXENS-1": FULL}}, knobs(ens_series=frozenset({"KXENS"})))
        self.assertEqual((w, sk), ({}, {}))

    def test_pvd_off(self):
        w, sk = A.load_wave_list({"markets": {"KX-A": FULL}}, knobs(pvd_enable=False))
        self.assertEqual(w, {})


class TestEvaluate(unittest.TestCase):
    def ev(self, c, orders, pos=None):
        b, w, cover = A.evaluate(T0, c, knobs(), orders, pos or {})
        return b, w, cover

    def test_the_12_04_stubs(self):
        # the leak's own shape: stub entries (no limits) whose stop had passed, quoting while flat
        c = cfg(waves={"KXDPRESPRIMARY-28DC-WMOO": dict(STUB, stop=PAST),
                       "KXDPRESPRIMARY-28NJ-JTAL": dict(STUB, stop=PAST)})
        os_ = [order("KXDPRESPRIMARY-28DC-WMOO", "bid", 3, 120, "a"),
               order("KXDPRESPRIMARY-28DC-WMOO", "ask", 4, 120, "b"),
               order("KXDPRESPRIMARY-28NJ-JTAL", "ask", 3, 120, "c")]
        b, _, _ = self.ev(c, os_)
        self.assertEqual(sorted((f["ticker"], f["rule"], f["side"]) for f in b), [
            ("KXDPRESPRIMARY-28DC-WMOO", "past_stop", "ask"),
            ("KXDPRESPRIMARY-28DC-WMOO", "past_stop", "bid"),
            ("KXDPRESPRIMARY-28NJ-JTAL", "past_stop", "ask")])
        # ...and with the stop still ahead: no limits = both sides off
        c = cfg(waves={"KXDPRESPRIMARY-28DC-WMOO": STUB})
        b, _, _ = self.ev(c, os_[:2])
        self.assertEqual(rules(b), [("no_limits", "ask"), ("no_limits", "bid")])
        # ...and before 0057a95 (the bot skipped it): its orders are the plain path's
        c = cfg(waves={"KXDPRESPRIMARY-28DC-WMOO": STUB}, k=knobs(no_limits_off=False))
        b, _, _ = A.evaluate(T0, c, knobs(no_limits_off=False), os_[:2], {})
        self.assertEqual(rules(b), [("skipped_entry", "*")])

    def test_closes_allowed(self):
        c = cfg(waves={"KX-A": STUB})
        b, _, _ = self.ev(c, [order("KX-A", "ask", 50, 70)], {"KX-A": 70})
        self.assertEqual(b, [])
        b, _, _ = self.ev(c, [order("KX-A", "ask", 50, 100)], {"KX-A": 70})
        self.assertEqual(rules(b), [("no_limits", "ask")])
        self.assertIn("past flat", b[0]["detail"])
        b, _, _ = self.ev(c, [order("KX-A", "bid", 50, 5)], {"KX-A": 70})
        self.assertEqual(rules(b), [("no_limits", "bid")])
        b, _, _ = self.ev(c, [order("KX-A", "bid", 50, 70.5)], {"KX-A": -70})   # tol 1
        self.assertEqual(b, [])

    def test_side_off(self):
        c = cfg(waves={"KX-A": dict(FULL, ask_size=0)})
        b, _, _ = self.ev(c, [order("KX-A", "ask", 95, 40), order("KX-A", "bid", 5, 300)])
        self.assertEqual(rules(b), [("side_off", "ask")])
        b, _, _ = self.ev(c, [order("KX-A", "ask", 95, 40)], {"KX-A": 40})
        self.assertEqual(b, [])

    def test_position_cap(self):
        c = cfg(waves={"KX-A": dict(FULL, bid_size=300, ask_size=300)})     # cap 300 a side
        b, _, _ = self.ev(c, [order("KX-A", "bid", 5, 100)], {"KX-A": 200})
        self.assertEqual(b, [])
        b, _, _ = self.ev(c, [order("KX-A", "bid", 5, 100)], {"KX-A": 250})
        self.assertEqual(rules(b), [("position_cap", "bid")])
        self.assertEqual(b[0]["cap"], 300.0)
        # flip_through: long 200, the ask rests 400 -> short 200 after, inside the cap
        b, _, _ = self.ev(c, [order("KX-A", "ask", 95, 400)], {"KX-A": 200})
        self.assertEqual(b, [])
        # held past the cap with nothing adding: a warning, not a breach
        b, w, _ = self.ev(c, [order("KX-A", "ask", 95, 10)], {"KX-A": 500})
        self.assertEqual(b, [])
        self.assertEqual([x["rule"] for x in w], ["held_over_cap"])

    def test_position_cap_scales_with_max_position(self):
        c = cfg(waves={"KX-A": dict(FULL, size=40, bid_size=40, ask_size=80, max_position=160)})
        # k = 160 / 80 = 2: long to 80, short to 160
        b, _, _ = self.ev(c, [order("KX-A", "bid", 5, 81.5)])
        self.assertEqual(rules(b), [("position_cap", "bid")])
        b, _, _ = self.ev(c, [order("KX-A", "ask", 95, 160)])
        self.assertEqual(b, [])

    def test_waves_switch(self):
        sw_ts = (T0 - timedelta(days=20)).timestamp()
        old = dict(FULL)                                              # no wave_added: covered
        new = dict(FULL, wave_added=z(T0 - timedelta(days=5)))       # after the switch
        c = cfg(waves={"KX-OLD": old, "KX-NEW": new}, switches={A.UNWIND_WAVES_ONLY_FILE: sw_ts})
        b, _, _ = self.ev(c, [order("KX-OLD", "bid", 5, 300), order("KX-NEW", "bid", 5, 300)])
        self.assertEqual(sorted((f["ticker"], f["rule"]) for f in b), [("KX-OLD", "waves_unwind")])
        # a newer wave's market unwinds once held 300+ (100+ from 11/28 until 12/11)
        b, _, _ = self.ev(c, [order("KX-NEW", "bid", 5, 50)], {"KX-NEW": 350})
        self.assertIn(("waves_unwind", "bid"), rules(b))      # (and past its 300 position cap)
        b, _, _ = self.ev(c, [order("KX-NEW", "ask", 95, 350)], {"KX-NEW": 350})
        self.assertEqual(b, [])
        # under 300 it quotes both sides: no breach (the 12/11 line), inside its position cap
        for held, n in ((150, 50), (299, 1)):
            b, _, _ = self.ev(c, [order("KX-NEW", "bid", 5, n)], {"KX-NEW": held})
            self.assertEqual(b, [], held)
        # the knob at 100 (the 11/28 line): 150 unwinds
        b, _, _ = A.evaluate(T0, c, knobs(wave_unwind_min=100.0), [order("KX-NEW", "bid", 5, 50)], {"KX-NEW": 150})
        self.assertEqual(rules(b), [("waves_unwind", "bid")])
        b, _, _ = self.ev(c, [order("KX-NEW", "bid", 5, 50)], {"KX-NEW": 60})
        self.assertEqual(b, [])
        # knob off: every listed market is covered
        b, _, _ = A.evaluate(T0, c, knobs(exempt_new=False), [order("KX-NEW", "bid", 5, 50)], {})
        self.assertEqual(rules(b), [("waves_unwind", "bid")])

    def test_waves_switch_in_dollars(self):
        """THE UNWIND LINE IN DOLLARS (Jack 2027-01-01: "instead of a contract threshold e.g.
        300, make it a dollar threshold of > $250"): what the position cost decides"""
        new = dict(FULL, size=9000, max_position=9000, wave_added=z(T0 - timedelta(days=5)))
        c = cfg(waves={"KX-NEW": new},
                switches={A.UNWIND_WAVES_ONLY_FILE: (T0 - timedelta(days=20)).timestamp()})

        def brk(held, avg, side="bid", k=None):
            cc = dict(c, own_avg={} if avg is None else {"KX-NEW": avg})
            b, _, _ = A.evaluate(T0, cc, k or knobs(), [order("KX-NEW", side, 5 if side == "bid" else 95, 50)],
                                 {"KX-NEW": held})
            return b

        self.assertEqual(brk(7000, 1.0), [])                       # 7,000 @ 1c is $70: quotes on
        self.assertEqual(brk(500, 50.0), [])                       # $250 is on the line, not past it
        b = brk(501, 50.0)
        self.assertEqual(rules(b), [("waves_unwind", "bid")])
        self.assertIn("held 501 that cost $250, over the $250 line", json.dumps(b))
        self.assertEqual(rules(brk(-280, 5.0, "ask")), [("waves_unwind", "ask")])   # $266 under 300 ct
        self.assertEqual(brk(-260, 5.0, "ask"), [])                # $247
        # its cost not known, or saved as 0: the contract line
        for avg in (None, 0.0):
            self.assertEqual(rules(brk(300, avg)), [("waves_unwind", "bid")], avg)
            self.assertEqual(brk(299, avg), [], avg)
        # the bot from before the rule (or the knob at 0): the contract line, whatever it cost
        old = knobs(wave_unwind_usd=0.0)
        self.assertEqual(rules(brk(7000, 1.0, k=old)), [("waves_unwind", "bid")])
        self.assertEqual(brk(-280, 5.0, "ask", k=old), [])
        # imm_state.json unread: not judged
        b, _, _ = A.evaluate(T0, dict(c, own_avg=None), knobs(), [order("KX-NEW", "bid", 5, 50)], {"KX-NEW": 7000})
        self.assertEqual(b, [])

    def test_the_dollar_line_is_the_running_bots(self):
        f = A.wave_unwind_usd_knob
        self.assertEqual(f({"WAVE_UNWIND_MIN_USD": "250.0"}, {})[0], 250.0)
        self.assertEqual(f({"WAVE_UNWIND_MIN_USD": "400"}, {"IMM_WAVE_UNWIND_MIN_USD": "9"})[0], 400.0)
        self.assertEqual(f({"MARKET_USD_CAP": "2500.0"}, {})[0], 0.0)      # a bot from before the rule
        self.assertEqual(f({}, {})[0], 250.0)
        self.assertEqual(f({}, {"IMM_WAVE_UNWIND_MIN_USD": "0"})[0], 0.0)

    def test_the_averages_come_from_the_bots_state(self):
        d = tempfile.mkdtemp(dir=_TMP)
        p = os.path.join(d, A.BOT_STATE_FILE)
        self.assertEqual(A.load_own_avg(p), {})                    # missing: no cost known
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"own_pos": {"KX-A": 7000}, "own_avg": {"KX-A": 1.0, "KX-B": None}}, fh)
        self.assertEqual(A.load_own_avg(p), {"KX-A": 1.0})
        now = T0
        self.assertEqual(A.read_config(d, knobs(), now)["own_avg"], {"KX-A": 1.0})
        self.assertEqual(A.read_config(d, knobs(wave_unwind_usd=0.0), now)["own_avg"], {})   # not read
        for bad in ({"own_avg": [1]}, {"own_pos": {}}, {"own_avg": {"KX-A": "x"}}):
            with open(p, "w", encoding="utf-8") as fh:
                json.dump(bad, fh)
            self.assertIsNone(A.load_own_avg(p), bad)              # there and unreadable

    def test_the_run_reads_the_dollar_line(self):
        """a whole run: a 7,000 long at 1c that bids is no breach under the dollar line; the
        same book under a bot from before the rule (its record has no such knob) is one"""
        sd = tempfile.mkdtemp(dir=_TMP)
        t = "KXDPRESPRIMARY-28DC-WMOO"
        e = dict(FULL, size=9000, max_position=9000, wave_added=z(T0 - timedelta(days=5)))
        with open(os.path.join(sd, A.PVD_FILE), "w", encoding="utf-8") as fh:
            json.dump({"stop": AHEAD, "markets": {t: e}}, fh)
        with open(os.path.join(sd, A.BOT_STATE_FILE), "w", encoding="utf-8") as fh:
            json.dump({"own_avg": {t: 1.0}}, fh)
        sw = os.path.join(sd, A.UNWIND_WAVES_ONLY_FILE)
        with open(sw, "w", encoding="utf-8"):
            pass
        old = (T0 - timedelta(days=20)).timestamp()
        os.utime(sw, (old, old))
        k = FakeKalshi([raw_order(t, "bid", "0.0100", 500)], [{"ticker": t, "position_fp": "7000.00"}])

        def run(code):
            with mock.patch.object(A, "bot_code_knobs", lambda meta: code):
                A.run(A.build_parser().parse_args(["run", "--status-dir", sd]), get=k, now=T0,
                      sender=lambda *a: 0)
            with open(os.path.join(sd, "limits_audit", "audit_2026-12-04.jsonl"), encoding="utf-8") as fh:
                return json.loads(fh.readlines()[-1])
        r = run({"WAVE_UNWIND_MIN_USD": "250.0"})
        self.assertEqual((r["ok"], r["by_rule"]), (True, {}), r)
        self.assertEqual((r["wave_unwind"]["usd"], r["wave_unwind"]["cost"]), (250.0, 1))
        r = run({"MARKET_USD_CAP": "2500.0"})
        self.assertEqual(r["by_rule"], {"waves_unwind": 1}, r)
        self.assertEqual((r["wave_unwind"]["usd"], r["wave_unwind"]["cost"]), (0.0, None))

    def test_candidate_unwind(self):
        """Jack 2026-12-26: "Yes", to "Should I teach the audit about the candidate buy-back,
        so it stops flagging these bids?" -- the 12/26 17:12Z email's own shape: DeSantis in
        Ohio, long 450 with 3,562 bid at 13c, net short 8,710 over all his states"""
        sw = {A.UNWIND_WAVES_ONLY_FILE: (T0 - timedelta(days=20)).timestamp()}
        new = dict(FULL, size=6000, max_position=6000, wave_added=z(T0 - timedelta(days=5)))
        oh, tx, ps = "KXRPRESPRIMARY-28OH-RDES", "KXRPRESPRIMARY-28TX-RDES", "KXPRESSTATEPERSON-OH-28-RDES"
        aoc = "KXDPRESPRIMARY-28NM-AOC"
        rds = frozenset({"person:2028:RDES"})
        waves = {t: new for t in (oh, tx, ps, aoc)}
        held = {oh: 450, tx: -9160}
        bid = [order(oh, "bid", 13, 3562)]
        breach = [("waves_unwind", "bid")]

        def ev(os_, pos=held, people=rds, waves=waves, more=None, stops=None):
            c = cfg(waves=waves, switches=dict(sw, **(more or {})), stops=stops)
            c["person_unwind"] = people
            b, _, cover = A.evaluate(T0, c, knobs(), os_, pos)
            return b, cover["person_unwind_long"]
        self.assertEqual(ev(bid), ([], [oh]))
        # nobody marked, or somebody else: the breach stands
        for people in (frozenset(), frozenset({"person:2028:MRUB"}), frozenset({"person:2032:RDES"})):
            b, left = ev(bid, people=people)
            self.assertEqual((rules(b), left), (breach, []), people)
        # marked, but the account is no longer net short on the person: the mark hides nothing
        for other in (-450, 0, 900):
            self.assertEqual(rules(ev(bid, pos={oh: 450, tx: other})[0]), breach, other)
        # the net is the person's over every series, and only that person's
        self.assertEqual(ev(bid, pos={oh: 450, ps: -9160}), ([], [oh]))
        self.assertEqual(rules(ev(bid, pos={oh: 450, aoc: -9160})[0]), breach)
        # another person's long beside it is judged as ever
        b, left = ev(bid + [order(aoc, "bid", 1.1, 2818)], pos=dict(held, **{aoc: 1279}))
        self.assertEqual([(f["ticker"], f["rule"]) for f in b], [(aoc, "waves_unwind")])
        self.assertEqual(left, [oh])
        # its asks still only close
        self.assertEqual(ev([order(oh, "ask", 95, 450)])[0], [])
        self.assertEqual(rules(ev([order(oh, "ask", 95, 900)])[0]), [("waves_unwind", "ask")])
        # a short is judged as ever: it buys back its own size and sells nothing more
        short = {oh: 450, tx: -4000}
        self.assertEqual(rules(ev([order(tx, "bid", 13, 4500)], pos=short)[0]), breach)
        self.assertEqual(rules(ev([order(tx, "ask", 95, 100)], pos=short)[0]), [("waves_unwind", "ask")])
        # every other rule still reads the long: its position cap, an OFF side, bot-wide
        # UNWIND_ONLY, HALT and a hand stop
        self.assertEqual(rules(ev([order(oh, "bid", 13, 5600)])[0]), [("position_cap", "bid")])
        off = dict(waves, **{oh: dict(new, bid_size=0)})
        self.assertIn(("side_off", "bid"), rules(ev(bid, waves=off)[0]))
        self.assertEqual(rules(ev(bid, more={A.UNWIND_ONLY_FILE: 1.0})[0]), [("unwind_only", "bid")])
        self.assertEqual(rules(ev(bid, more={A.HALT_FILE: 1.0})[0]), [("halt", "*")])
        self.assertEqual(rules(ev(bid, stops={oh: "by hand"})[0]), [("hand_stop", "*")])
        # a wave listed before the switch is covered whatever is held, as in the bot
        old = {n: v for n, v in new.items() if n != "wave_added"}
        self.assertEqual(rules(ev(bid, waves=dict(waves, **{oh: old}))[0]), breach)

    def test_person_key(self):
        for t, want in (("KXRPRESPRIMARY-28OH-RDES", "person:2028:RDES"),
                        ("KXPRESNOMR-28-RDES", "person:2028:RDES"),
                        ("KXPRESSTATEPERSON-OH-28-RDES", "person:2028:RDES"),
                        ("KXPRESSTATEPERSON-OHX-28-RDES", None), ("KXRPRESPRIMARY-OH-RDES", None),
                        ("KXRPRESPRIMARY-28OH", None), ("KXSENATERACE-OH-28-R", None), ("", None)):
            self.assertEqual(A.person_key_of(t), want, t)

    def test_load_person_unwind(self):
        p = os.path.join(tempfile.mkdtemp(dir=_TMP), A.CORR_STATUS_FILE)
        now = T0.timestamp()

        def put(doc):
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(doc if isinstance(doc, str) else json.dumps(doc))
            return A.load_person_unwind(p, now)
        self.assertEqual(A.load_person_unwind(p, now), frozenset())              # missing
        g = {"person:2028:RDES": {"unwinding": True}, "person:2028:AOC": {"cap": 7500},
             "rain:2026-12": {"unwinding": True}}
        self.assertEqual(put({"generated_at": T0.isoformat(), "groups": g}), {"person:2028:RDES"})
        self.assertEqual(put({"generated_at": (T0 - timedelta(seconds=1799)).isoformat(), "groups": g}),
                         {"person:2028:RDES"})
        for bad in ({"generated_at": (T0 - timedelta(seconds=1801)).isoformat(), "groups": g},
                    {"groups": g}, {"generated_at": T0.isoformat(), "groups": ["x"]}, "[]"):
            self.assertEqual(put(bad), frozenset(), bad)
        with mock.patch.object(A.time, "sleep", lambda s: None):
            self.assertEqual(put("{half a fi"), frozenset())                     # unreadable: nobody

    def test_wave_unwind_full_size(self):
        """Jack 2026-12-05: "when unwinding market waves, if the new quote is <50c then can
        rest full size, not just the size to unwind" -- under UNWIND_ONLY_WAVES the reducing
        side may rest up to max(position, its size as pvd_side_sizes gives it) while every
        order on it costs under the bot's line"""
        sw = {A.UNWIND_WAVES_ONLY_FILE: (T0 - timedelta(days=20)).timestamp()}
        e = dict(FULL, size=200)                     # 200 a side, k 1; no wave_added: covered
        c = cfg(waves={"KX-W": e, "KX-F": dict(e, flip_through=True),
                       "KX-FF": dict(e, flip_through=True, flip_to_flat=True),
                       "KX-OFF": dict(e, bid_size=0)}, switches=sw)
        on = knobs(unwind_full_c=50.0)

        def ev(os_, pos, k=on, cc=c):
            return A.evaluate(T0, cc, k, os_, pos)[0]
        # long 150, its ask at 51c (the NO costs 49c): the side's 200 (+ tol)
        self.assertEqual(ev([order("KX-W", "ask", 51, 200)], {"KX-W": 150}), [])
        b = ev([order("KX-W", "ask", 51, 202)], {"KX-W": 150})
        self.assertEqual(rules(b), [("waves_unwind", "ask")])
        self.assertIn("past the 200 its full size", b[0]["detail"])
        # the rule off or not in the bot: the position alone
        self.assertEqual(rules(ev([order("KX-W", "ask", 51, 200)], {"KX-W": 150}, knobs())),
                         [("waves_unwind", "ask")])
        self.assertEqual(rules(ev([order("KX-W", "ask", 51, 200)], {"KX-W": 150},
                                  knobs(unwind_full_c=0.0))), [("waves_unwind", "ask")])
        # 50c is not under 50c
        self.assertEqual(rules(ev([order("KX-W", "ask", 50, 200)], {"KX-W": 150})), [("waves_unwind", "ask")])
        # a short buying back at 27c (KXDPRESPRIMARY-28FL-JOSS's shape): the bid side's size
        self.assertEqual(ev([order("KX-W", "bid", 27, 200)], {"KX-W": -150}), [])
        self.assertEqual(rules(ev([order("KX-W", "bid", 55, 200)], {"KX-W": -150})), [("waves_unwind", "bid")])
        # the position bigger than the side: the position
        self.assertEqual(ev([order("KX-W", "ask", 51, 250)], {"KX-W": 250}), [])
        # flip_through: its size + the position; flip_to_flat: max(its size, the position)
        self.assertEqual(ev([order("KX-F", "ask", 51, 350)], {"KX-F": 150}), [])
        self.assertIn(("waves_unwind", "ask"), rules(ev([order("KX-F", "ask", 51, 352)], {"KX-F": 150})))
        self.assertEqual(ev([order("KX-FF", "ask", 51, 200)], {"KX-FF": 150}), [])
        self.assertEqual(rules(ev([order("KX-FF", "ask", 51, 350)], {"KX-FF": 150})), [("waves_unwind", "ask")])
        # an OFF side never goes past flat
        self.assertIn(("waves_unwind", "bid"), rules(ev([order("KX-OFF", "bid", 27, 200)], {"KX-OFF": -150})))
        # one order over the line beside one under it: the position
        self.assertEqual(rules(ev([order("KX-W", "ask", 51, 100), order("KX-W", "ask", 48, 100, oid="o2")],
                                  {"KX-W": 150})), [("waves_unwind", "ask")])
        # bot-wide UNWIND_ONLY: the position; with UNWIND_ONLY_EXCEPT_WAVES, full size again
        c2 = cfg(waves={"KX-W": e}, switches=dict(sw, **{A.UNWIND_ONLY_FILE: 1.0}))
        self.assertEqual(rules(ev([order("KX-W", "ask", 51, 200)], {"KX-W": 150}, on, c2)),
                         [("unwind_only", "ask"), ("waves_unwind", "ask")])
        c2["switches"][A.UNWIND_WAVES_FILE] = 1.0
        self.assertEqual(ev([order("KX-W", "ask", 51, 200)], {"KX-W": 150}, on, c2), [])
        # past its stop: closes at the position only
        c3 = cfg(waves={"KX-W": dict(e, stop=PAST)}, switches=sw)
        self.assertEqual(rules(ev([order("KX-W", "ask", 51, 200)], {"KX-W": 150}, on, c3)),
                         [("past_stop", "ask")])
        # no waves switch: the market quotes, the position cap judges it
        c4 = cfg(waves={"KX-W": e})
        self.assertEqual(ev([order("KX-W", "ask", 51, 200)], {"KX-W": 150}, on, c4), [])

    def test_unwind_only(self):
        c = cfg(waves={"KX-W": FULL}, cheap={"KX-C": {"stop": AHEAD, "side": "yes", "px": 2, "size": 500}},
                switches={A.UNWIND_ONLY_FILE: 1.0})
        os_ = [order("KX-P", "bid", 40, 10), order("KX-W", "bid", 5, 10), order("KX-C", "bid", 2, 10)]
        b, _, _ = self.ev(c, os_)
        self.assertEqual(sorted((f["ticker"], f["rule"]) for f in b),
                         [("KX-C", "unwind_only"), ("KX-P", "unwind_only"), ("KX-W", "unwind_only")])
        c["switches"][A.UNWIND_WAVES_FILE] = 1.0                     # ...except the waves
        b, _, _ = self.ev(c, os_)
        self.assertEqual(sorted((f["ticker"], f["rule"]) for f in b),
                         [("KX-C", "unwind_only"), ("KX-P", "unwind_only")])
        b, _, _ = self.ev(c, [order("KX-P", "ask", 60, 10)], {"KX-P": 10})
        self.assertEqual(b, [])

    def test_halt_and_hand_stops(self):
        c = cfg(switches={A.HALT_FILE: 1.0})
        b, _, _ = self.ev(c, [order("KX-P", "ask", 60, 10)], {"KX-P": 10})   # even a close
        self.assertEqual(rules(b), [("halt", "*")])
        c = cfg(stops={"KX-P": "Jack: out"})
        b, _, _ = self.ev(c, [order("KX-P", "ask", 60, 10)], {"KX-P": 10})
        self.assertEqual(rules(b), [("hand_stop", "*")])

    def test_stop_files_read(self):
        now = T0.timestamp()
        doc = {"tickers": {"KX-A": {"until": AHEAD, "why": "x"}, "KX-B": {"until": PAST},
                           "KX-C": "junk"}}
        self.assertEqual(A.load_stops(doc, now), {"KX-A": "x"})
        sd = tempfile.mkdtemp(dir=_TMP)
        k = A.resolve_knobs({}, sd)
        with open(k["crypto_stop_file"], "w", encoding="utf-8") as fh:
            json.dump({"tickers": {"KXBTCEVENT-1-T1": {"until": AHEAD}, "KXUSDJPYEVENT-1-T1":
                                   {"until": AHEAD}}}, fh)
        c = A.read_config(sd, k, T0)
        self.assertEqual(sorted(c["crypto_stops"]), ["KXBTCEVENT-1-T1"])   # crypto strikes only

    def test_cheap_book(self):
        c = cfg(cheap={"KX-Y": {"stop": AHEAD, "side": "yes", "px": 2, "size": 1000},
                       "KX-N": {"stop": AHEAD, "side": "no", "px": 1, "size": 1000},
                       "KX-S": {"stop": AHEAD, "side": "yes", "px": 0.3, "size": 1000}})
        ok = [order("KX-Y", "bid", 2, 1000), order("KX-N", "ask", 99, 1000), order("KX-S", "bid", 0.3, 5)]
        b, _, _ = self.ev(c, ok)
        self.assertEqual(b, [])
        b, _, _ = self.ev(c, [order("KX-Y", "bid", 3, 10), order("KX-N", "ask", 98, 10),
                              order("KX-S", "bid", 0.4, 5)])
        self.assertEqual(sorted((f["ticker"], f["side"]) for f in b),
                         [("KX-N", "ask"), ("KX-S", "bid"), ("KX-Y", "bid")])
        b, _, _ = self.ev(c, [order("KX-Y", "bid", 2, 1000)], {"KX-Y": 500})
        self.assertEqual(rules(b), [("cheap_book", "bid_size")])
        b, _, _ = self.ev(c, [order("KX-Y", "ask", 50, 10)])
        self.assertEqual(rules(b), [("cheap_book", "ask")])
        b, _, _ = self.ev(c, [order("KX-Y", "ask", 50, 500)], {"KX-Y": 500})   # its unwind
        self.assertEqual(b, [])

    def test_cheap_whole_cent_px_on_a_subpenny_book(self):
        # (live 12/05: KXMOONMAN-31-E px 2 size 4,000 rested 2,962 @ 2.7c = its $80;
        # KXSCOTUSPOWER-29-29JAN20-R8-1 px 1 size 15,000 rested 12,500 @ 1.2c = its $150)
        c = cfg(cheap={"KX-Y": {"stop": AHEAD, "side": "yes", "px": 2, "size": 4000},
                       "KX-N": {"stop": AHEAD, "side": "no", "px": 1, "size": 15000}})
        b, _, _ = self.ev(c, [order("KX-Y", "bid", 2.7, 2962), order("KX-N", "ask", 98.8, 12500)])
        self.assertEqual(b, [])
        b, _, _ = self.ev(c, [order("KX-Y", "bid", 2.9, 2758)])          # 2,758 x 2.9c = $79.98
        self.assertEqual(b, [])
        b, _, _ = self.ev(c, [order("KX-Y", "bid", 2.7, 3000)])          # $81 > $80
        self.assertEqual(rules(b), [("cheap_book", "bid_size")])
        b, _, _ = self.ev(c, [order("KX-Y", "bid", 2.7, 1500)], {"KX-Y": 1500})   # held counts
        self.assertEqual(rules(b), [("cheap_book", "bid_size")])
        b, _, _ = self.ev(c, [order("KX-Y", "bid", 3.0, 100), order("KX-N", "ask", 98.0, 100)])
        self.assertEqual(rules(b), [("cheap_book", "ask"), ("cheap_book", "bid")])

    def test_kept_rung_band(self):
        # (live 12/05 23:37Z: KXPRESSTATE-MA-28-R's 22,115 bid kept after its bid size went
        # 23,438 -> 20,000; the bot renews it at its TTL refresh, 1500 s)
        kb = knobs(count_band=0.2, refresh_secs=1500)
        c = cfg(waves={"KX-A": dict(FULL, size=250, bid_size=20000, ask_size=0)})

        def bid(n, age_s):
            o = order("KX-A", "bid", 5, n)
            o["created"] = z(T0 - timedelta(seconds=age_s))
            return o
        b, _, _ = A.evaluate(T0, c, kb, [bid(22115, 14 * 60)], {})
        self.assertEqual(b, [])                                   # young, inside 20%
        b, _, _ = A.evaluate(T0, c, kb, [bid(24500, 14 * 60)], {})
        self.assertEqual(rules(b), [("position_cap", "bid")])     # past the band
        b, _, _ = A.evaluate(T0, c, kb, [bid(22115, 1500 + 301)], {})
        self.assertEqual(rules(b), [("position_cap", "bid")])     # past its refresh
        b, _, _ = A.evaluate(T0, c, knobs(), [bid(22115, 60)], {})
        self.assertEqual(rules(b), [("position_cap", "bid")])     # offsets ladder: no band
        # "past flat" on a close gets the same band
        c = cfg(waves={"KX-W": STUB})
        o = order("KX-W", "ask", 50, 115)
        o["created"] = z(T0 - timedelta(minutes=3))
        b, _, _ = A.evaluate(T0, c, kb, [o], {"KX-W": 100})
        self.assertEqual(b, [])
        o["n"] = 125.0
        b, _, _ = A.evaluate(T0, c, kb, [o], {"KX-W": 100})
        self.assertEqual(rules(b), [("no_limits", "ask")])

    def test_knobs_from_the_bots_record(self):
        k = A.resolve_knobs({"IMM_LADDER_MODE": "atref", "IMM_ORDER_REFRESH_SECS": "1500"}, _TMP)
        self.assertEqual((k["count_band"], k["refresh_secs"]), (0.2, 1500))
        k = A.resolve_knobs({}, _TMP)
        self.assertEqual((k["count_band"], k["refresh_secs"]), (0.0, 420))

    def test_off_side_held_is_no_warning(self):
        c = cfg(waves={"KX-A": dict(FULL, ask_size=0)})
        b, w, _ = self.ev(c, [order("KX-A", "bid", 5, 300)], {"KX-A": -300})   # the close
        self.assertEqual((b, w), ([], []))

    def test_cheap_entry_bounds(self):
        c, bad = A.load_cheap({"markets": {
            "KX-1": {"stop": AHEAD, "side": "yes", "px": 3, "size": 10},       # px past max 2
            "KX-2": {"stop": AHEAD, "side": "up", "px": 1, "size": 10},
            "KX-3": {"stop": AHEAD, "side": "no", "px": 2, "size": 20000},     # $400 > $200
            "KX-4": {"stop": AHEAD, "side": "no", "px": 0.35, "size": 10}}}, knobs())
        self.assertEqual((c, sorted(bad)), ({}, ["KX-1", "KX-2", "KX-3", "KX-4"]))

    def test_trial_entry_bounds(self):
        # THE FOOT TRAFFIC LONGSHOT TRIAL (Jack 2026-12-10: "1-2c only"): a whole cent
        # and $100 a market at most (since 2026-12-23); "off" ignores the file
        doc = {"markets": {
            "KX-1": {"stop": AHEAD, "side": "no", "px": 2, "size": 5000},      # $100: in
            "KX-2": {"stop": AHEAD, "side": "no", "px": 1, "size": 10001},     # $100.01: out
            "KX-3": {"stop": AHEAD, "side": "no", "px": 0.5, "size": 100},     # sub-penny: out
            "KX-4": {"stop": AHEAD, "side": "yes", "px": 3, "size": 10}}}      # past 2c: out
        c, bad = A.load_cheap(doc, knobs(), trial=True)
        self.assertEqual((sorted(c), sorted(bad)), (["KX-1"], ["KX-2", "KX-3", "KX-4"]))
        self.assertEqual(c["KX-1"]["size"], 5000)
        self.assertEqual(A.load_cheap(doc, knobs(ca_trial_mode="off"), trial=True), ({}, {}))
        # the cheap-side list's own bounds are unchanged for the same rows
        c, _ = A.load_cheap(doc, knobs())
        self.assertEqual(sorted(c), ["KX-1", "KX-2", "KX-3"])

    def test_trial_file_read_and_checked(self):
        # read_config merges the trial's file into the cheap-side books (the cheap
        # list and the waves keep their own entries), so its rungs are checked
        d = tempfile.mkdtemp()
        try:
            with open(os.path.join(d, A.CA_TRIAL_FILE), "w", encoding="utf-8") as fh:
                json.dump({"markets": {"KX-T": {"stop": AHEAD, "side": "no", "px": 2, "size": 5000},
                                       "KX-C": {"stop": AHEAD, "side": "no", "px": 1, "size": 100},
                                       "KX-B": {"stop": AHEAD, "side": "no", "px": 1, "size": 12000}}}, fh)
            with open(os.path.join(d, A.CHEAP_FILE), "w", encoding="utf-8") as fh:
                json.dump({"markets": {"KX-C": {"stop": AHEAD, "side": "yes", "px": 1, "size": 10}}}, fh)
            k = knobs(market_stop_file=os.path.join(d, "ms.json"),
                      crypto_stop_file=os.path.join(d, "cs.json"))
            c = A.read_config(d, k, datetime.now(timezone.utc))
            self.assertEqual(c["cheap"]["KX-T"]["size"], 5000)
            self.assertEqual(c["cheap"]["KX-C"]["side"], "yes")       # the cheap-side list's entry
            self.assertIn("KX-B", c["cheap_bad"])                     # $120: past the trial's $100
            # a NO bid (a YES ask) past the 2c rung's price is a breach (its price, and
            # its $100 at 3c); at 98c it is not
            b, _, _ = self.ev(c, [order("KX-T", "ask", 97, 5000)])
            self.assertEqual(sorted(x["key"] for x in b),
                             ["cheap_book|KX-T|ask", "cheap_book|KX-T|ask_size"])
            b, _, _ = self.ev(c, [order("KX-T", "ask", 98, 5000)])
            self.assertEqual(b, [])
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_longshot_trial_file_read_and_checked(self):
        # THE LONGSHOT TRIAL (Jack 2026-12-14: "Yes, build it"): its list is read after
        # the foot traffic trial's (a ticker on both keeps that entry), $50 a market at
        # most; "off" ignores it
        d = tempfile.mkdtemp()
        try:
            with open(os.path.join(d, A.LS_TRIAL_FILE), "w", encoding="utf-8") as fh:
                json.dump({"markets": {"KX-L": {"stop": AHEAD, "side": "yes", "px": 1, "size": 4000},
                                       "KX-T": {"stop": AHEAD, "side": "yes", "px": 1, "size": 100},
                                       "KX-B": {"stop": AHEAD, "side": "yes", "px": 2, "size": 3000}}}, fh)
            with open(os.path.join(d, A.CA_TRIAL_FILE), "w", encoding="utf-8") as fh:
                json.dump({"markets": {"KX-T": {"stop": AHEAD, "side": "no", "px": 2, "size": 2500}}}, fh)
            files = dict(market_stop_file=os.path.join(d, "ms.json"), crypto_stop_file=os.path.join(d, "cs.json"))
            c = A.read_config(d, knobs(**files), datetime.now(timezone.utc))
            self.assertEqual(c["cheap"]["KX-L"]["size"], 4000)
            self.assertEqual(c["cheap"]["KX-T"]["side"], "no")         # the foot traffic trial's entry
            self.assertIn("KX-B", c["cheap_bad"])                       # $60: past its $50
            b, _, _ = self.ev(c, [order("KX-L", "bid", 1, 4000)])
            self.assertEqual(b, [])
            b, _, _ = self.ev(c, [order("KX-L", "bid", 3, 4000)])       # past its 1c rung
            self.assertTrue(b)
            c = A.read_config(d, knobs(ls_trial_mode="off", **files), datetime.now(timezone.utc))
            self.assertNotIn("KX-L", c["cheap"])
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_both_lists_wave_wins(self):
        c = cfg(waves={"KX-A": FULL}, cheap={"KX-A": {"stop": AHEAD, "side": "yes", "px": 2, "size": 5}})
        self.assertEqual(c["cheap"], {})
        b, _, _ = self.ev(c, [order("KX-A", "bid", 5, 300)])
        self.assertEqual(b, [])

    def test_plain_path_not_checked(self):
        b, w, cover = self.ev(cfg(waves={"KX-A": FULL}), [order("KX-P", "bid", 40, 999999)])
        self.assertEqual((b, w), ([], []))
        self.assertEqual((cover["plain_path"], cover["listed"]), (1, 0))


class TestUsdBasis(unittest.TestCase):
    """DOLLAR BASIS (review R-261216-02; Jack 2026-12-17: "do 1,2, ...", 2026-12-19: "Do audit fix
    and change reward ledger email"): an entry the wave tuner's $ cap sized is judged in the
    dollars the bot caps, not the contracts the list says at this minute's price."""

    T = "KXRPRESPRIMARY-28OR-RKHA"
    FX = "KXEURUSDEVENT-27JAN270930-T10525"

    def setUp(self):
        self.k = knobs(usd_cap=2500.0, usd_cap_series={"KXEURUSDEVENT": 5000.0}, usd_basis=True,
                       count_band=0.2, refresh_secs=1500)

    def entry(self, written=None, **over):
        written = written or T0 - timedelta(minutes=4)
        e = dict(FULL, bid_size=55555, ask_size=0, flip_through=True, follow_book=True, kind="live",
                 usd_cap={"pre": {"bid_size": None}, "set": {"bid_size": 55555}, "lvl": 1500.0,
                          "since": z(written)})
        e.update(over)
        return e

    def at(self, o, made):
        return dict(o, created=z(made))

    def ev(self, e, orders, pos=0.0, t=None, **k):
        t = t or self.T
        kk = dict(self.k, **k)
        b, w, _ = A.evaluate(T0, cfg(waves={t: e}, k=kk), kk, orders, {t: pos})
        return b, w

    def test_the_12_16_shape_is_a_warning_with_both_numbers(self):
        # 28OR-RKHA: 84,865 at 2.7c ($2,291) against a 55,555 list size, placed before the write
        o = self.at(order(self.T, "bid", 2.7, 84865), T0 - timedelta(minutes=9))
        b, w = self.ev(self.entry(), [o])
        self.assertEqual(b, [])
        self.assertEqual([(x["rule"], x["side"]) for x in w], [("inside_usd_cap", "bid")])
        self.assertEqual((w[0]["post"], w[0]["cap"], w[0]["add_usd"], w[0]["cap_usd"]),
                         (84865.0, 55555.0, 2291.36, 2500.0))
        self.assertIn("$2,291 of its $2,500", w[0]["detail"])
        self.assertIn("84865 > the list's 55555", w[0]["detail"])
        # ...and in contracts, as before the change, a breach
        b, _ = self.ev(self.entry(), [o], usd_basis=False)
        self.assertEqual(rules(b), [("position_cap", "bid")])
        self.assertNotIn("basis", b[0])

    def test_over_the_dollars_breaches_whatever_the_list_says(self):
        # two bots' bids at ~$2.4k each, inside a 200,000 list size and just re-listed
        e = self.entry(bid_size=200000)
        os_ = [self.at(order(self.T, "bid", 2.7, 88000, i), T0 - timedelta(minutes=9)) for i in ("a", "b")]
        b, w = self.ev(e, os_)
        self.assertEqual(rules(b), [("position_cap", "bid")])
        self.assertEqual((b[0]["basis"], b[0]["add_usd"], b[0]["cap_usd"]), ("usd", 4752.0, 2500.0))
        self.assertIn("$4,752 > $2,500 ($3,026 with the kept-rung band)", b[0]["detail"])
        self.assertEqual([x for x in w if x["rule"] == "inside_usd_cap"], [])

    def test_a_settled_list_keeps_the_contract_test(self):
        # 12/17's two bots on a market under $2,500 together: 28AL-GNEW 15,000 vs 8,100 at 8.5c,
        # the list 26 minutes old, the orders placed long after it
        wr = T0 - timedelta(minutes=26)
        e = self.entry(wr, bid_size=8100)
        os_ = [self.at(order(self.T, "bid", 8.5, 7500, i), T0 - timedelta(minutes=2)) for i in ("a", "b")]
        b, w = self.ev(e, os_)
        self.assertEqual(rules(b), [("position_cap", "bid")])
        self.assertNotIn("basis", b[0])
        # one of the two placed before the bot could have read that write: explained
        os_[0] = self.at(os_[0], wr + timedelta(seconds=A.USD_PLACED_AFTER_S))
        b, w = self.ev(e, os_)
        self.assertEqual((b, [x["rule"] for x in w]), ([], ["inside_usd_cap"]))
        os_[0] = self.at(os_[0], wr + timedelta(seconds=A.USD_PLACED_AFTER_S + 1))
        self.assertEqual(rules(self.ev(e, os_)[0]), [("position_cap", "bid")])
        # an order whose time can't be read explains nothing
        self.assertEqual(rules(self.ev(e, [dict(os_[0], created=""), os_[1]])[0]), [("position_cap", "bid")])

    def test_the_lists_age_line(self):
        o = [self.at(order(self.T, "bid", 8.5, 15000), T0 - timedelta(seconds=30))]
        young = self.entry(T0 - timedelta(seconds=A.USD_LIST_SETTLED_S - 1), bid_size=8100)
        old = self.entry(T0 - timedelta(seconds=A.USD_LIST_SETTLED_S), bid_size=8100)
        self.assertEqual(self.ev(young, o)[0], [])
        self.assertEqual(rules(self.ev(old, o)[0]), [("position_cap", "bid")])

    def test_both_sides_count_together(self):
        # 12/18's S&P strike: bid 2,943 at 35c + ask 14,690 at 90c = $2,499, inside; at 1.3x, past
        e = self.entry(bid_size=1176, ask_size=5882)
        mk = lambda m: [self.at(order(self.T, "bid", 35, 2943 * m, "a"), T0 - timedelta(minutes=60)),
                        self.at(order(self.T, "ask", 90, 14690 * m, "b"), T0 - timedelta(minutes=60))]
        b, w = self.ev(e, mk(1))
        self.assertEqual((b, [x["rule"] for x in w]), ([], ["inside_usd_cap"] * 2))
        b, _ = self.ev(e, mk(1.3))
        self.assertEqual(rules(b), [("position_cap", "ask"), ("position_cap", "bid")])
        self.assertEqual({f["add_usd"] for f in b}, {3248.77})

    def test_the_tolerance_and_the_kept_rung_band(self):
        e = self.entry(bid_size=10)
        old, young = T0 - timedelta(hours=2), T0 - timedelta(minutes=9)
        # $2,500 + 1% + $1 = $2,526; + the 20% band while every order is young: $3,026
        for usd, made, want in ((2525, old, 0), (2527, old, 1), (3025, young, 0), (3027, young, 1)):
            b, _ = self.ev(e, [self.at(order(self.T, "bid", 50, usd * 2), made)])
            self.assertEqual(len(b), want, (usd, made))

    def test_contracts_that_close_are_free(self):
        a = lambda px, n, i="a": self.at(order(self.T, "ask", px, n, i), T0 - timedelta(hours=1))
        self.assertEqual(A.adding_usd([], [a(40, 1000)], 1000.0), 0.0)
        self.assertEqual(A.adding_usd([], [a(40, 1000)], 400.0), 360.0)       # 600 x 60c
        # the cheapest ask closes first: 500 at 40c free, 500 at 90c add 10c each
        self.assertEqual(A.adding_usd([], [a(90, 500, "b"), a(40, 500)], 500.0), 50.0)
        b = lambda px, n, i="a": self.at(order(self.T, "bid", px, n, i), T0 - timedelta(hours=1))
        # the dearest bid closes a short first
        self.assertEqual(A.adding_usd([b(10, 500, "b"), b(60, 500)], [], -500.0), 50.0)
        self.assertEqual(A.adding_usd([b(60, 500)], [], 0.4), 300.0)
        # a closing ask beside a bid over the cap: the bid alone is the breach
        e = self.entry(bid_size=10, ask_size=10)
        hit, _ = self.ev(e, [b(50, 8000), a(60, 900, "c")], pos=1000.0)
        self.assertEqual(rules(hit), [("position_cap", "bid")])

    def test_a_series_own_cap_is_reached_in_steps(self):
        o = lambda usd: [self.at(order(self.FX, "bid", 50, usd * 2), T0 - timedelta(hours=1))]
        e = lambda **k: self.entry(bid_size=10, **k)
        step = lambda v: {"usd_max": {"usd": v, "at": z(T0)}}
        for usd, over, cap in ((4400, step(4500), None), (4600, step(4500), 4500.0),
                               (4400, {}, 2500.0), (2400, {}, None),
                               (5400, step(9000), 5000.0),            # never past the series' own
                               (4400, {"usd_max": "x"}, 2500.0)):
            b, _ = self.ev(e(**over), o(usd), t=self.FX)
            self.assertEqual([f["cap_usd"] for f in b], [] if cap is None else [cap], (usd, over))
        # close to $1 (Jack 2026-12-19, "up to 8k"): past the series' own, up to the near cap
        for usd, over, cap in ((7900, step(8000), None), (8200, step(9000), 8000.0), (7000, step(6500), 6500.0),
                               (4400, {}, 2500.0)):
            b, _ = self.ev(e(**over), o(usd), t=self.FX, usd_cap_near={self.FX.split("-")[0]: 8000.0})
            self.assertEqual([f["cap_usd"] for f in b], [] if cap is None else [cap], (usd, over))
        b, _ = self.ev(e(**step(8000)), [dict(x, ticker=self.T) for x in o(4400)],
                       usd_cap_near={self.T.split("-")[0]: 8000.0})       # no cap of its own: the near one is nothing
        self.assertEqual([f["cap_usd"] for f in b], [2500.0])
        # a step on a series with no cap of its own does nothing
        b, _ = self.ev(e(**step(4500)), [dict(x, ticker=self.T) for x in o(4400)])
        self.assertEqual([f["cap_usd"] for f in b], [2500.0])

    def others(self, written):
        """The entries the $ cap did not size: one it released, and one it never touched (its
        write is another tuner stamp)."""
        e = self.entry(written)
        return (dict(e, usd_cap=dict(e["usd_cap"], released=z(written))),
                dict({k: v for k, v in e.items() if k != "usd_cap"}, cheap=f"{z(written)}: touch"))

    def test_every_other_wave_entry_is_judged_in_dollars_too(self):
        """R-261221-01: 12/21 16:17:01Z, KXRPRESPRIMARY-28VT-TCAR's 80,642 at 2.4c ($1,935),
        placed 19 s after the write of 45,000 that the run read 50 s later."""
        wr = T0 - timedelta(seconds=50)
        o = [self.at(order(self.T, "bid", 2.4, 80642), wr + timedelta(seconds=19))]
        for ent in self.others(wr):
            ent = dict(ent, bid_size=45000)
            b, w = self.ev(ent, o)
            self.assertEqual((b, [x["rule"] for x in w]), ([], ["inside_usd_cap"]))
            self.assertIn("$1,935 of its $2,500", w[0]["detail"])
            # over the dollars it breaches, though the list allows the contracts
            b, _ = self.ev(dict(ent, bid_size=200000),
                           [self.at(order(self.T, "bid", 2.4, 130000), wr - timedelta(hours=1))])
            self.assertEqual([(f["rule"], f["basis"], f["add_usd"]) for f in b], [("position_cap", "usd", 3120.0)])
            # off, or a bot with no $ cap: contracts
            for k in ({"usd_basis": False}, {"usd_cap": 0.0}):
                self.assertEqual(rules(self.ev(ent, o, **k)[0]), [("position_cap", "bid")])
        self.assertEqual(rules(self.ev(self.entry(), [self.at(order(self.T, "bid", 2.7, 84865),
                         T0 - timedelta(minutes=9))], usd_cap=0.0)[0]), [("position_cap", "bid")])

    def test_an_old_order_past_a_settled_list_breaches_there(self):
        # the $ cap's own entries: an order older than the write explains itself while it rests.
        # Any other: only the list's first 5 minutes do, then the bot has had its cycles
        for secs, want in ((A.USD_LIST_SETTLED_S - 1, []), (A.USD_LIST_SETTLED_S, [("position_cap", "bid")])):
            wr = T0 - timedelta(seconds=secs)
            o = [self.at(order(self.T, "bid", 2.4, 80642), wr - timedelta(minutes=20))]
            for ent in self.others(wr):
                self.assertEqual(rules(self.ev(ent, o)[0]), want, secs)
            self.assertEqual(self.ev(self.entry(wr), o)[0], [])

    def test_the_caps_come_from_the_running_bot(self):
        code = {"MARKET_USD_CAP": "2500.0", "MARKET_USD_CAP_SERIES": "{'KXEURUSDEVENT': 6000.0, 'KXINXEVENT': 3000.0}"}
        got = A.usd_cap_knobs(code, {"IMM_MARKET_USD_CAP": "100"})
        self.assertEqual((got["usd_cap"], got["usd_cap_series"], got["usd_basis"]),
                         (2500.0, {"KXEURUSDEVENT": 6000.0, "KXINXEVENT": 3000.0}, True))
        got = A.usd_cap_knobs({}, {"IMM_MARKET_USD_CAP": "1500", "IMM_MARKET_USD_CAP_SERIES": "kxa:4000, KXB:3000"})
        self.assertEqual((got["usd_cap"], got["usd_cap_series"]), (1500.0, {"KXA": 4000.0, "KXB": 3000.0}))
        got = A.usd_cap_knobs({}, {})
        self.assertEqual((got["usd_cap"], got["usd_cap_series"], got["usd_cap_near"]), (2500.0, {}, {}))
        got = A.usd_cap_knobs(dict(code, MARKET_USD_CAP_NEAR_SERIES="{'KXINXEVENT': 8000.0}"), {})
        self.assertEqual(got["usd_cap_near"], {"KXINXEVENT": 8000.0})
        self.assertEqual(A.usd_cap_knobs({"MARKET_USD_CAP": "0.0"}, {})["usd_cap"], 0.0)
        for bad in ("{'KXA': ", "{'KXA': 'x'}", "KXA", "KXA:y", "[1]", "__import__('os')"):
            self.assertEqual(A.parse_series_usd(bad), {}, bad)
        with mock.patch.dict(os.environ, {"IMM_LIMITS_AUDIT_USD_BASIS": "0"}):
            self.assertFalse(A.usd_cap_knobs(code, {})["usd_basis"])


class TestWriteRace(unittest.TestCase):
    """Review R-261205-07 (Jack 2026-12-06: "do ... R-261205-07"). The audit's first evening
    recorded 4 breaches at 12/06 04:47:02Z, all one race: the wave tuner cut two bid sizes at
    04:46:29Z (usd cap, $2,500), the bot's orders from 04:44:10Z still rested, and the bot
    re-placed at 04:47:19Z. This replays that snapshot, as the live list and Kalshi had it."""

    NOW = datetime(2026, 12, 6, 4, 47, 2, tzinfo=timezone.utc)
    CUT = "2026-12-06T04:46:29Z"

    def entry(self, size, bid_size, pre_bid):
        return {"stop": "2026-12-11T05:00:00Z", "bid_max": 9, "ask_min": 5, "size": size,
                "bid_size": bid_size, "ask_size": 0, "flip_through": True, "follow_book": True,
                "kind": "live", "wave_added": "2026-11-11T12:13:09Z",
                "bank": "2026-12-04T05:32:42Z: banked $0.00 this period -> 825 a side (wave w1111-elec2028)",
                "cheap": "2026-12-04T05:32:42Z: touch 6.9x7 -> ask 0, bid 99000 (wave w1111-elec2028)",
                "scaled": "2026-12-04T05:05:10Z: sizes x2.75 (now x2.75) -> 550 a side (wave w1111-elec2028)",
                "scaled_at": "2026-12-04T05:05:10Z",
                "usd_cap": {"flips": 1, "lvl": 2500.0, "period": "2026-12-04T05:00:00Z",
                            "pre": {"bid_size": pre_bid}, "set": {"bid_size": bid_size},
                            "rest_usd": 5850.79, "since": self.CUT, "steps": 3,
                            "why": f"{self.CUT}: resting $5,851 on Kalshi; ... -> $2,500: bid {bid_size}"}}

    def setUp(self):
        self.k = knobs(count_band=0.2, refresh_secs=1500, unwind_full_c=50.0)
        self.c = cfg(waves={"KXDPRESPRIMARY-28ID-PBUT": self.entry(825, 36231, 99000),
                            "KXDPRESPRIMARY-28IN-RWAR": self.entry(600, 48076, 144000)},
                     switches={A.UNWIND_WAVES_ONLY_FILE: datetime(2026, 11, 8, tzinfo=timezone.utc).timestamp()},
                     k=self.k)
        self.pos = {"KXDPRESPRIMARY-28ID-PBUT": -600.0, "KXDPRESPRIMARY-28IN-RWAR": -600.0}

    def resting(self, made="2026-12-06T04:44:10.12064Z", pbut=85394):
        a = order("KXDPRESPRIMARY-28ID-PBUT", "bid", 6.9, pbut, "01a249aa-a590-71b0")
        b = order("KXDPRESPRIMARY-28IN-RWAR", "bid", 5.2, 113115, "01a249aa-a590-7948")
        a["created"], b["created"] = made, "2026-12-06T04:44:10.204325Z"
        return [a, b]

    def ev(self, os_, now=None, grace=120.0, c=None):
        return A.evaluate(now or self.NOW, c or self.c, self.k, os_, self.pos, write_grace=grace)

    def test_the_entry_stamps(self):
        w = self.c["waves"]["KXDPRESPRIMARY-28ID-PBUT"]
        self.assertEqual(A.iso_z(w["written"]), self.CUT)             # the usd cap, the newest
        self.assertEqual((w["bsize"], w["pre"]["bsize"]), (36231, 99000))
        raw = self.entry(825, 36231, 99000)
        raw["usd_cap"] = {"period": "p", "since": "2026-12-05T01:00:00Z", "released": "2026-12-05T03:00:00Z",
                          "why": "2026-12-05T03:00:00Z: pacing $0.80 at the cut: its sizes back"}
        ts, pre = A.entry_written(raw)
        self.assertEqual((A.iso_z(ts), pre), ("2026-12-05T03:00:00Z", None))   # a release: no pre
        raw["pinned"] = "2026-12-05T09:00:00Z: 300 a side (relight task)"
        self.assertEqual(A.iso_z(A.entry_written(raw)[0]), "2026-12-05T09:00:00Z")
        raw = {"pace_off": {"pre": {"ask_size": 0, "bid_size": 18000}, "set": {"ask_size": 0, "bid_size": 0},
                            "since": "2026-12-05T00:16:28Z", "why": "2026-12-05T00:16:28Z: pacing $0.67"}}
        self.assertEqual(A.entry_written(raw)[1], {"ask_size": 0, "bid_size": 18000})
        self.assertEqual(A.entry_written({"size": 40}, 1234.0), (1234.0, None))   # no stamp: the file's
        self.assertEqual(A.entry_written({"size": 40}), (None, None))

    def test_the_12_06_04_47_snapshot_reads_as_four_races(self):
        b, w, _ = self.ev(self.resting(), grace=0.0)                   # today's audit: 4 breaches
        self.assertEqual(sorted((f["ticker"][-4:], f["rule"]) for f in b),
                         [("PBUT", "position_cap"), ("PBUT", "waves_unwind"),
                          ("RWAR", "position_cap"), ("RWAR", "waves_unwind")])
        pc = [f for f in b if f["key"] == "position_cap|KXDPRESPRIMARY-28ID-PBUT|bid"][0]
        self.assertIn("84794 > cap 36231", pc["detail"])
        self.assertIn("43597.2 with the kept-rung band", pc["detail"])
        wu = [f for f in b if f["key"] == "waves_unwind|KXDPRESPRIMARY-28ID-PBUT|bid"][0]
        self.assertIn("past the 36831 its full size", wu["detail"])
        b, w, _ = self.ev(self.resting())                              # with the grace: 4 races
        self.assertEqual(b, [])
        races = sorted((x["race_rule"], x["ticker"][-4:]) for x in w if x["rule"] == "write_race")
        self.assertEqual(races, [("position_cap", "PBUT"), ("position_cap", "RWAR"),
                                 ("waves_unwind", "PBUT"), ("waves_unwind", "RWAR")])
        x = [x for x in w if x["key"] == "write_race|position_cap|KXDPRESPRIMARY-28ID-PBUT|bid"][0]
        self.assertEqual(x["written"], self.CUT)
        self.assertIn("rewritten at 2026-12-06T04:46:29Z, 33 s before this run", x["detail"])
        # ...and the bot's re-place at 04:47:19Z is inside the new size: nothing at 04:52Z
        b, w, _ = self.ev(self.resting(made="2026-12-06T04:47:19Z", pbut=34859)[:1],
                          now=self.NOW + timedelta(minutes=5))
        self.assertEqual((b, [x for x in w if x["rule"] == "write_race"]), ([], []))

    def test_an_order_placed_after_the_write_still_breaches(self):
        b, w, _ = self.ev(self.resting(made="2026-12-06T04:46:40Z")[:1])
        self.assertEqual(rules(b), [("position_cap", "bid"), ("waves_unwind", "bid")])
        self.assertEqual([x for x in w if x["rule"] == "write_race"], [])

    def test_past_the_grace_it_breaches(self):
        b, _, _ = self.ev(self.resting()[:1], now=datetime(2026, 12, 6, 4, 48, 29, tzinfo=timezone.utc))
        self.assertEqual(rules(b), [("position_cap", "bid"), ("waves_unwind", "bid")])
        b, _, _ = self.ev(self.resting()[:1], now=datetime(2026, 12, 6, 4, 48, 28, tzinfo=timezone.utc))
        self.assertEqual(b, [])                                        # 119 s: still the race

    def test_a_breach_at_the_old_sizes_too_stands(self):
        # 85,394 resting would have broken a 60,000 bid size as well: not the write's doing
        c = cfg(waves={"KXDPRESPRIMARY-28ID-PBUT": self.entry(825, 36231, 60000)},
                switches={A.UNWIND_WAVES_ONLY_FILE: datetime(2026, 11, 8, tzinfo=timezone.utc).timestamp()},
                k=self.k)
        b, w, _ = self.ev(self.resting()[:1], c=c)
        self.assertEqual(rules(b), [("position_cap", "bid"), ("waves_unwind", "bid")])

    def test_other_rules_and_the_kill_switch(self):
        # a past stop is not a size: it stands inside the grace
        e = dict(self.entry(825, 36231, 99000), stop="2026-12-06T04:40:00Z")
        c = cfg(waves={"KXDPRESPRIMARY-28ID-PBUT": e}, k=self.k)
        b, _, _ = self.ev(self.resting()[:1], c=c)
        self.assertEqual(rules(b), [("past_stop", "bid")])
        # a side cut to 0 (OFF) by the write: side_off is a race too
        e = dict(self.entry(825, 0, 99000))
        c = cfg(waves={"KXDPRESPRIMARY-28ID-PBUT": e}, k=self.k)
        b, w, _ = self.ev([dict(self.resting()[0], n=900.0)], c=c)
        self.assertEqual(b, [])
        self.assertEqual([x["race_rule"] for x in w if x["rule"] == "write_race"], ["side_off"])
        b, _, _ = self.ev([dict(self.resting()[0], n=900.0)], c=c, grace=0.0)
        self.assertEqual(rules(b), [("side_off", "bid")])
        # an order with no readable time is never excused
        b, _, _ = self.ev([dict(self.resting()[0], created="")])
        self.assertEqual(rules(b), [("position_cap", "bid"), ("waves_unwind", "bid")])

    def test_the_grace_knob(self):
        with mock.patch.dict(os.environ, {"IMM_LIMITS_AUDIT_WRITE_GRACE_SECS": "0"}):
            self.assertEqual(A.write_grace_default(), 0.0)
            self.assertEqual(A.build_parser().parse_args(["run"]).write_grace_secs, 0.0)
        with mock.patch.dict(os.environ, {"IMM_LIMITS_AUDIT_WRITE_GRACE_SECS": "x"}):
            self.assertEqual(A.write_grace_default(), A.WRITE_GRACE_S)
        with mock.patch.dict(os.environ, {"IMM_LIMITS_AUDIT_WRITE_GRACE_SECS": "-5"}):
            self.assertEqual(A.write_grace_default(), 0.0)
        env = dict(os.environ)
        env.pop("IMM_LIMITS_AUDIT_WRITE_GRACE_SECS", None)
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(A.write_grace_default(), 120.0)


class TestCheapListWrite(unittest.TestCase):
    """CHEAP LIST WRITE (review R-261211-07; Jack 2026-12-13: "Make the limits audit print the
    bot's own size (R-261211-07): yes"). The live 12/12 20:27:02Z run: the cheap scan's 20:25
    pass cut POPVOTEMOV-28NOV07-REP800T899 from 15,000 to 10,000 (its $1-floor top-up) and
    wrote the list at 20:26:19Z; the bot's 15,000 bid from 20:14:40Z still rested, and the bot
    re-placed 10,000 at 20:27:23Z. The audit confirmed it by day and emailed."""

    T = "POPVOTEMOV-28NOV07-REP800T899"
    NOW = datetime(2026, 12, 12, 20, 27, 2, tzinfo=timezone.utc)
    W = datetime(2026, 12, 12, 20, 26, 19, tzinfo=timezone.utc).timestamp()
    STOP = "2026-12-13T05:00:00Z"

    def entry(self, size, px=1):
        return {"side": "yes", "px": px, "size": size, "stop": self.STOP}

    def setUp(self):
        self.d = tempfile.mkdtemp(dir=_TMP)
        self.hist = os.path.join(self.d, "list_history.jsonl")
        self.k = knobs(market_stop_file=os.path.join(self.d, "ms.json"),
                       crypto_stop_file=os.path.join(self.d, "cs.json"), cheap_history_file=self.hist)
        self.write({self.T: self.entry(10000), "KX-SAME": self.entry(500, 2)},
                   [{self.T: self.entry(15000), "KX-SAME": self.entry(500, 2)},
                    {self.T: self.entry(10000), "KX-SAME": self.entry(500, 2)}])

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def write(self, markets, history):
        p = os.path.join(self.d, A.CHEAP_FILE)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"last_write": "cheap_scan.py 2026-12-12T20:25Z: test", "markets": markets}, fh)
        os.utime(p, (self.W, self.W))
        if history is not None:
            with open(self.hist, "w", encoding="utf-8") as fh:
                for i, m in enumerate(history):
                    fh.write(json.dumps({"at": f"2026-12-12T{19 + i}:25:02Z", "markets": m}) + "\n")
        elif os.path.exists(self.hist):
            os.remove(self.hist)

    def bid(self, n=15000, made="2026-12-12T20:14:40Z", t=None):
        o = order(t or self.T, "bid", 1, n, "01a2")
        o["created"] = made
        return o

    def ev(self, os_, now=None, grace=120.0, c=None):
        c = c or A.read_config(self.d, self.k, now or self.NOW)
        return A.evaluate(now or self.NOW, c, self.k, os_, {}, write_grace=grace)

    def test_the_list_stamps(self):
        c = A.read_config(self.d, self.k, self.NOW)
        e = c["cheap"][self.T]
        self.assertEqual((e["written"], e["pre"]["size"], e["size"]), (self.W, 15000, 10000))
        self.assertEqual((c["cheap"]["KX-SAME"]["written"], c["cheap"]["KX-SAME"]["pre"]), (None, None))
        self.assertTrue(c["cheap_race"])
        # the knob's default: the cheap scan's history beside the status dir
        self.assertEqual(A.resolve_knobs({}, r"C:\x\run-logs\incentive-mm")["cheap_history_file"],
                         os.path.join(r"C:\x\run-logs", "cheap-scan", "list_history.jsonl"))

    def test_a_market_that_just_joined_the_list(self):
        """R-261223-09: the ordinary book's orders on a market the 18:25Z scan of 12/23 listed,
        read before the bot's next cycle -- 24 "other side" findings in one run."""
        new = "KXLOCALELECTION-27CASANDIEGOCOUNCILD5S-GNGU"
        self.write({self.T: self.entry(10000), new: self.entry(3000, 2)},
                   [{self.T: self.entry(10000)}, {self.T: self.entry(10000), new: self.entry(3000, 2)}])
        old = dict(order(new, "ask", 12, 40, "a1"), created="2026-12-12T20:03:07Z")
        dear = dict(order(new, "bid", 5, 40, "b1"), created="2026-12-12T20:03:07Z")
        b, w, _ = self.ev([old, dear], grace=0.0)                     # until today: breaches
        self.assertEqual({f["key"] for f in b}, {f"cheap_book|{new}|ask", f"cheap_book|{new}|bid"})
        b, w, _ = self.ev([old, dear])
        self.assertEqual((b, {x["race_rule"] for x in w}, len(w)), ([], {"cheap_book"}, 2))
        # past the grace, or placed after the write: a breach
        late = datetime.fromtimestamp(self.W + 120, timezone.utc)
        self.assertEqual(len(self.ev([old, dear], now=late)[0]), 2)
        self.assertEqual(len(self.ev([dict(old, created="2026-12-12T20:26:40Z"), dear])[0]), 1)
        # a market the write left as it was, or one already a cheap book: the finding stands
        self.write({self.T: self.entry(10000), new: self.entry(3000, 2)},
                   [{self.T: self.entry(15000), new: self.entry(3000, 2)},
                    {self.T: self.entry(10000), new: self.entry(3000, 2)}])
        self.assertEqual([f["key"] for f in self.ev([old])[0]], [f"cheap_book|{new}|ask"])
        self.write({new: self.entry(3000, 2)}, [{new: self.entry(2000, 2)}, {new: self.entry(3000, 2)}])
        self.assertEqual([f["key"] for f in self.ev([old])[0]], [f"cheap_book|{new}|ask"])
        # the switch
        self.write({new: self.entry(3000, 2)}, [{}, {new: self.entry(3000, 2)}])
        with mock.patch.dict(os.environ, {"IMM_LIMITS_AUDIT_CHEAP_RACE": "0"}):
            self.assertEqual(len(self.ev([old])[0]), 1)

    def test_the_12_12_20_27_run_is_a_race_not_a_breach(self):
        b, _, _ = self.ev([self.bid()], grace=0.0)                    # until today: a breach
        self.assertEqual([f["key"] for f in b], [f"cheap_book|{self.T}|bid_size"])
        f = b[0]
        self.assertEqual((f["cap"], f["post"]), (10000.0, 15000.0))
        # R-261211-07: the list's write and the size the bot placed under
        self.assertEqual((f["written"], f["bot_size"], f["bot_size_from"]),
                         ("2026-12-12T20:26:19Z", 15000, "before the write"))
        b, w, _ = self.ev([self.bid()])                                # with the grace: a race
        self.assertEqual(b, [])
        x = [x for x in w if x["rule"] == "write_race"]
        self.assertEqual([(x0["key"], x0["race_rule"]) for x0 in x],
                         [(f"write_race|cheap_book|{self.T}|bid_size", "cheap_book")])
        self.assertIn("its cheap-side list entry was rewritten at 2026-12-12T20:26:19Z, 43 s before this run",
                      x[0]["detail"])
        # ...and the bot's 20:27:23Z re-place at 10,000 is inside the new size
        b, w, _ = self.ev([self.bid(10000, "2026-12-12T20:27:23Z")], now=self.NOW + timedelta(minutes=5))
        self.assertEqual((b, [x0 for x0 in w if x0["rule"] == "write_race"]), ([], []))

    def test_past_the_grace_after_the_write_or_past_the_old_size_it_breaches(self):
        b, _, _ = self.ev([self.bid()], now=datetime(2026, 12, 12, 20, 28, 19, tzinfo=timezone.utc))
        self.assertEqual(rules(b), [("cheap_book", "bid_size")])       # 120 s: past the grace
        b, _, _ = self.ev([self.bid()], now=datetime(2026, 12, 12, 20, 28, 18, tzinfo=timezone.utc))
        self.assertEqual(b, [])
        b, _, _ = self.ev([self.bid(made="2026-12-12T20:26:40Z")])      # placed after the write
        self.assertEqual(rules(b), [("cheap_book", "bid_size")])
        self.assertEqual((b[0]["bot_size"], b[0]["bot_size_from"]), (10000, "now"))
        b, _, _ = self.ev([self.bid(20000)])                           # past the 15,000 before it too
        self.assertEqual(rules(b), [("cheap_book", "bid_size")])
        b, _, _ = self.ev([self.bid(made="")])                         # no readable time: never excused
        self.assertEqual(rules(b), [("cheap_book", "bid_size")])

    def test_an_entry_the_write_left_alone_stands(self):
        b, w, _ = self.ev([self.bid(800, t="KX-SAME")])
        self.assertEqual([f["key"] for f in b], ["cheap_book|KX-SAME|bid_size"])
        self.assertEqual((b[0]["written"], b[0]["bot_size"], b[0]["bot_size_from"]), (None, 500, "now"))
        self.assertEqual([x for x in w if x["rule"] == "write_race"], [])

    def test_a_price_finding_is_never_a_race(self):
        b, _, _ = self.ev([dict(self.bid(5000), yes_c=2.0)])
        self.assertEqual(rules(b), [("cheap_book", "bid")])

    def test_the_kill_switch(self):
        with mock.patch.dict(os.environ, {"IMM_LIMITS_AUDIT_CHEAP_RACE": "0"}):
            c = A.read_config(self.d, self.k, self.NOW)
        self.assertFalse(c["cheap_race"])
        b, _, _ = self.ev([self.bid()], c=c)
        self.assertEqual(rules(b), [("cheap_book", "bid_size")])
        self.assertEqual(b[0]["bot_size"], 15000)                      # the fields stay

    def test_a_hand_edit_or_no_history(self):
        # the newest listing is not the file's (a hand edit): the file's mtime, nothing before
        self.write({self.T: self.entry(9000), "KX-SAME": self.entry(500, 2)},
                   [{self.T: self.entry(15000), "KX-SAME": self.entry(500, 2)},
                    {self.T: self.entry(10000), "KX-SAME": self.entry(500, 2)}])
        c = A.read_config(self.d, self.k, self.NOW)
        self.assertEqual((c["cheap"][self.T]["written"], c["cheap"][self.T]["pre"]), (self.W, None))
        b, w, _ = self.ev([self.bid()], c=c)                           # (1) + (2) judge it
        self.assertEqual(b, [])
        self.assertEqual([x["race_rule"] for x in w if x["rule"] == "write_race"], ["cheap_book"])
        b, _, _ = self.ev([self.bid()], c=c, grace=0.0)
        self.assertEqual((b[0]["bot_size"], b[0]["bot_size_from"]), (None, "unknown"))
        # no history file at all, and a history that is junk: the same
        self.write({self.T: self.entry(10000)}, None)
        self.assertEqual(A.read_config(self.d, self.k, self.NOW)["cheap"][self.T]["written"], self.W)
        with open(self.hist, "w", encoding="utf-8") as fh:
            fh.write("not json\n{\"at\": 1}\n")
        self.assertEqual(A.cheap_list_writes(self.hist, {self.T: self.entry(10000)}, self.W),
                         {self.T: (self.W, None)})
        # a market new to the list: no entry before it
        self.assertEqual(A.cheap_list_writes(self.hist, {}, self.W), {})
        self.write({self.T: self.entry(10000)}, [{}, {self.T: self.entry(10000)}])
        self.assertEqual(A.cheap_list_writes(self.hist, {self.T: self.entry(10000)}, self.W),
                         {self.T: (self.W, None)})

    def test_a_wave_entry_records_its_write_too(self):
        # position_cap: the wave entry's own stamp and "pre" (TestWriteRace's 12/06 snapshot)
        wr = TestWriteRace()
        wr.setUp()
        b, _, _ = wr.ev(wr.resting()[:1], grace=0.0)
        pc = [f for f in b if f["rule"] == "position_cap"][0]
        self.assertEqual((pc["written"], pc["bot_size"], pc["bot_size_from"]),
                         (wr.CUT, 99000, "before the write"))


class TestTrialListWrite(unittest.TestCase):
    """BOTH TRIALS' LISTS TOO (2026-12-15, of 4 "IMM LIMITS: breach confirmed" emails overnight
    12/14-15). The live 12/15 11:32:02Z snapshot: ca_ft_trial.py --trial ls wrote the longshot
    trial's list at 11:31:43Z, cutting KXTRUMPADMINLEAVE-26DEC31-BPUL from 2,000 at 2c ($40) to
    1,500 ($30); the bot's 2,000 bid from 11:17:32Z still rested, on the book at 2.0c -- its own
    cent, so the entry's dollars bound the size at 1,500. Until now the trial lists merged in
    with no write stamp at all and the finding stood: 3 of the 4 emails were this."""

    T = "KXTRUMPADMINLEAVE-26DEC31-BPUL"
    OTHER = "KXTRUMPADMINLEAVE-26DEC31-DBUR"     # the write left this one as it was
    NOW = datetime(2026, 12, 15, 11, 32, 2, tzinfo=timezone.utc)
    W = datetime(2026, 12, 15, 11, 31, 43, tzinfo=timezone.utc).timestamp()
    STOP = "2026-12-19T05:00:00Z"

    def entry(self, size, px=2):
        return {"side": "yes", "px": px, "size": size, "stop": self.STOP}

    def setUp(self):
        self.d = tempfile.mkdtemp(dir=_TMP)
        self.hist = os.path.join(self.d, "ls_history.jsonl")
        self.k = knobs(market_stop_file=os.path.join(self.d, "ms.json"),
                       crypto_stop_file=os.path.join(self.d, "cs.json"),
                       ls_trial_history_file=self.hist)
        self.write({self.T: self.entry(1500), self.OTHER: self.entry(2000, 1)},
                   [{self.T: self.entry(2000), self.OTHER: self.entry(2000, 1)},
                    {self.T: self.entry(1500), self.OTHER: self.entry(2000, 1)}])

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def write(self, markets, history):
        p = os.path.join(self.d, A.LS_TRIAL_FILE)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"last_write": "ca_ft_trial.py 2026-12-15T11:30Z: test",
                       "markets": markets}, fh)
        os.utime(p, (self.W, self.W))
        with open(self.hist, "w", encoding="utf-8") as fh:
            for i, m in enumerate(history):
                fh.write(json.dumps({"at": f"2026-12-15T11:{15 + i * 15:02d}:05Z",
                                     "markets": m}) + "\n")

    def bid(self, n=2000, made="2026-12-15T11:17:32Z", t=None, px=2.0):
        o = order(t or self.T, "bid", px, n, "01a2796c")
        o["created"] = made
        return o

    def ev(self, os_, now=None, grace=120.0, c=None):
        c = c or A.read_config(self.d, self.k, now or self.NOW)
        return A.evaluate(now or self.NOW, c, self.k, os_, {}, write_grace=grace)

    def test_the_trial_list_stamps(self):
        c = A.read_config(self.d, self.k, self.NOW)
        e = c["cheap"][self.T]
        self.assertEqual((e["written"], e["pre"]["size"], e["size"]), (self.W, 2000, 1500))
        self.assertEqual((c["cheap"][self.OTHER]["written"], c["cheap"][self.OTHER]["pre"]),
                         (None, None))
        # the knobs' defaults: each lister's own history, beside the status dir
        kk = A.resolve_knobs({}, os.path.join("C:", os.sep, "x", "run-logs", "incentive-mm"))
        base = os.path.join("C:", os.sep, "x", "run-logs")
        self.assertEqual((kk["ca_trial_history_file"], kk["ls_trial_history_file"]),
                         (os.path.join(base, "ca-ft-trial", "list_history.jsonl"),
                          os.path.join(base, "ls-trial", "list_history.jsonl")))

    def test_the_12_15_11_32_run_is_a_race_not_a_breach(self):
        b, _, _ = self.ev([self.bid()], grace=0.0)                     # until today: a breach
        self.assertEqual([f["key"] for f in b], [f"cheap_book|{self.T}|bid_size"])
        self.assertEqual((b[0]["cap"], b[0]["post"]), (1500.0, 2000.0))
        self.assertEqual((b[0]["written"], b[0]["bot_size"], b[0]["bot_size_from"]),
                         ("2026-12-15T11:31:43Z", 2000, "before the write"))
        b, w, _ = self.ev([self.bid()])                                # with the grace: a race
        self.assertEqual(b, [])
        x = [x0 for x0 in w if x0["rule"] == "write_race"]
        self.assertEqual([(x0["key"], x0["race_rule"]) for x0 in x],
                         [(f"write_race|cheap_book|{self.T}|bid_size", "cheap_book")])
        self.assertIn("its cheap-side list entry was rewritten at 2026-12-15T11:31:43Z, 19 s "
                      "before this run", x[0]["detail"])

    def test_a_rung_the_bot_does_not_fix_still_breaches(self):
        # past the grace (the next run, 5 min on): the bot had its cycle and did not re-size
        b, _, _ = self.ev([self.bid()], now=self.NOW + timedelta(minutes=5))
        self.assertEqual(rules(b), [("cheap_book", "bid_size")])
        # ...and the 12/15 08:56:27Z SBES case: placed AFTER the write, off a stale entry
        b, w, _ = self.ev([self.bid(made="2026-12-15T11:31:50Z")])
        self.assertEqual(rules(b), [("cheap_book", "bid_size")])
        self.assertEqual([x for x in w if x["rule"] == "write_race"], [])
        self.assertEqual((b[0]["bot_size"], b[0]["bot_size_from"]), (1500, "now"))

    def test_an_entry_the_write_left_alone_stands(self):
        b, w, _ = self.ev([self.bid(3000, t=self.OTHER, px=1.0)])
        self.assertEqual([f["key"] for f in b], [f"cheap_book|{self.OTHER}|bid_size"])
        self.assertEqual([x for x in w if x["rule"] == "write_race"], [])

    def test_the_foot_traffic_trial_list_stamps_the_same_way(self):
        hist = os.path.join(self.d, "ca_history.jsonl")
        k = knobs(market_stop_file=os.path.join(self.d, "ms.json"),
                  crypto_stop_file=os.path.join(self.d, "cs.json"),
                  ca_trial_history_file=hist)
        t = "KXBURGERKINGFT-26DEC-T1"
        p = os.path.join(self.d, A.CA_TRIAL_FILE)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"markets": {t: self.entry(1500)}}, fh)
        os.utime(p, (self.W, self.W))
        with open(hist, "w", encoding="utf-8") as fh:
            for m in ({t: self.entry(2000)}, {t: self.entry(1500)}):
                fh.write(json.dumps({"at": "2026-12-15T11:30:00Z", "markets": m}) + "\n")
        e = A.read_config(self.d, k, self.NOW)["cheap"][t]
        self.assertEqual((e["written"], e["pre"]["size"]), (self.W, 2000))

    def test_the_kill_switch_and_the_wave_list_still_wins(self):
        with mock.patch.dict(os.environ, {"IMM_LIMITS_AUDIT_CHEAP_RACE": "0"}):
            c = A.read_config(self.d, self.k, self.NOW)
        b, _, _ = self.ev([self.bid()], c=c)
        self.assertEqual(rules(b), [("cheap_book", "bid_size")])
        # a ticker on the wave list keeps its wave entry, trial stamp or not
        with open(os.path.join(self.d, A.PVD_FILE), "w", encoding="utf-8") as fh:
            json.dump({"markets": {self.T: {"kind": "live", "size": 100, "bid_max": 5,
                                            "ask_min": 95, "stop": self.STOP,
                                            "event": "KXTRUMPADMINLEAVE-26DEC31"}}}, fh)
        c = A.read_config(self.d, self.k, self.NOW)
        self.assertNotIn(self.T, c["cheap"])
        self.assertIn(self.T, c["waves"])


class TestJointWrite(unittest.TestCase):
    """JOINT WRITE (Jack 2026-12-11, of 11 "IMM LIMITS" emails that day: "Yes, build both").
    The live 12/12 03:17:02Z snapshot of KXDPRESPRIMARY-28TX-KHAR: the tuner's 03:16:25Z run
    turned the ask OFF in its cheap pass (touch 7.9x9: 91c a contract) and re-sized the bid in
    its $ cap step, both stamped 03:16:25Z; the $ cap's "pre" held only the bid (6750, the
    size after the cheap pass). The bot's 490 ask from 03:00:39Z still rested 37 s later and
    the bot cancelled it at 03:17:57Z, but the audit read a breach: the ask was 0 at "pre" too."""

    T = "KXDPRESPRIMARY-28TX-KHAR"
    NOW = datetime(2026, 12, 12, 3, 17, 2, tzinfo=timezone.utc)
    RUN = "2026-12-12T03:16:25Z"

    def entry(self, why_at=None):
        why_at = why_at or self.RUN
        return {"stop": "2026-12-18T05:00:00Z", "kind": "live", "wave_added": "2026-11-11T12:13:09Z",
                "bid_max": 10, "ask_min": 6, "size": 250, "bid_size": 18987, "ask_size": 0,
                "flip_through": True, "follow_book": True, "cheap_sides": ["ask_size", "bid_size"],
                "anchored": f"{self.RUN}: touch 7.9x9 -> limits 10/6 (were 11/7)",
                "cheap": f"{self.RUN}: touch 7.9x9 -> ask 0 (cap: 91c a contract), bid 6750 (x27) "
                         "(wave w1111-elec2028)",
                "scaled": "2026-12-11T05:07:01Z: sizes x1.25 (now x1.25) -> 250 a side (wave w1111-elec2028)",
                "scaled_at": "2026-12-11T05:07:01Z",
                "usd_cap": {"cap": 1500.0, "hard": True, "lvl": 1500.0, "period": "2026-12-11T05:00:00Z",
                            "pre": {"bid_size": 6750}, "set": {"bid_size": 18987}, "rest_usd": 0.0,
                            "since": "2026-12-11T05:07:01Z", "steps": 1, "usd": 533.25,
                            "why": f"{why_at}: resting $0 on Kalshi; listed $533 by the touch (bid 6750 x "
                                   "7.9c, ask 0 x 91c), pacing $3.73 -> $1,500: bid 18987 (wave w1111-elec2028)"}}

    def setUp(self):
        self.k = knobs(count_band=0.2, refresh_secs=1500, unwind_full_c=50.0)

    def ask(self, made="2026-12-12T03:00:39.361978Z"):
        o = order(self.T, "ask", 9, 490, "01a26832-07d8-72e2")
        o["created"] = made
        return [o]

    def ev(self, os_, now=None, grace=120.0, raw=None):
        c = cfg(waves={self.T: raw or self.entry()}, k=self.k)
        return A.evaluate(now or self.NOW, c, self.k, os_, {}, write_grace=grace)

    def test_the_stamps_of_a_joint_run(self):
        ts, pre = A.entry_written(self.entry())
        self.assertEqual((A.iso_z(ts), pre), (self.RUN, None))      # the cheap pass shares the time
        # the $ cap alone re-stamping later (04:18:19Z, as the live list had it): its "pre" stands
        ts, pre = A.entry_written(self.entry(why_at="2026-12-12T04:18:19Z"))
        self.assertEqual((A.iso_z(ts), pre), ("2026-12-12T04:18:19Z", {"bid_size": 6750}))
        # two stamps of the $ cap's own record ("since" and "why") are not a joint run
        raw = self.entry()
        raw["usd_cap"] = dict(raw["usd_cap"], since=self.RUN)
        raw["cheap"] = "2026-12-12T03:01:31Z: touch 8x10 -> ask 491 (x1.25), bid 6750 (x27)"
        self.assertEqual(A.entry_written(raw)[1], {"bid_size": 6750})
        # pace off and the $ cap in one run: neither "pre" is what the run replaced
        raw = self.entry()
        raw["cheap"] = "2026-12-12T03:01:31Z: touch 8x10 -> ask 491"
        raw["pace_off"] = {"pre": {"ask_size": 0, "bid_size": 18987}, "set": {"ask_size": 0, "bid_size": 0},
                           "since": self.RUN, "why": f"{self.RUN}: pacing $0.40"}
        self.assertEqual(A.entry_written(raw)[1], None)

    def test_the_03_17_02_snapshot_is_a_race_not_a_breach(self):
        b, w, _ = self.ev(self.ask())
        self.assertEqual(b, [])
        races = [x for x in w if x["rule"] == "write_race"]
        self.assertEqual([(x["race_rule"], x["side"], x["written"]) for x in races],
                         [("side_off", "ask", self.RUN)])
        self.assertIn("37 s before this run", races[0]["detail"])
        # the audit before the fix (no grace at all reads the same breach)
        b, _, _ = self.ev(self.ask(), grace=0.0)
        self.assertEqual(rules(b), [("side_off", "ask")])

    def test_what_still_breaches(self):
        # the bot has had its cycle: past the grace the same ask breaches
        b, _, _ = self.ev(self.ask(), now=datetime(2026, 12, 12, 3, 18, 26, tzinfo=timezone.utc))
        self.assertEqual(rules(b), [("side_off", "ask")])
        # an ask placed after the run turned the side off breaches inside the grace
        b, _, _ = self.ev(self.ask(made="2026-12-12T03:16:49Z"))
        self.assertEqual(rules(b), [("side_off", "ask")])
        # a later $ cap-only write keeps its "pre": an ask OFF since 03:16:25Z still resting
        # at 04:19:00Z is the bot's, not the write's
        b, w, _ = self.ev(self.ask(), now=datetime(2026, 12, 12, 4, 19, 0, tzinfo=timezone.utc),
                          raw=self.entry(why_at="2026-12-12T04:18:19Z"))
        self.assertEqual(rules(b), [("side_off", "ask")])
        self.assertEqual([x for x in w if x["rule"] == "write_race"], [])


class TestUnwindFullKnob(unittest.TestCase):
    """WAVE UNWIND AT FULL SIZE's cost line, as the running bot has it. The two 2026-12-05
    builds' definitions, verbatim."""
    SRC_COST = ('PVD_SIZE = _env_int("IMM_PVD_SIZE", 40)\n'
                'WAVE_UNWIND_FULL_COST_C = max(0.0, _env_float("IMM_WAVE_UNWIND_FULL_COST_C", 50.0))\n')
    SRC_UNDER = ('# IMM_WAVE_UNWIND_FULL_UNDER_C=0 turns it off.\n'
                 'WAVE_UNWIND_FULL_UNDER_C = max(0.0, _env_float("IMM_WAVE_UNWIND_FULL_UNDER_C", 50.0))\n'
                 '    "WAVE_UNWIND_FULL_UNDER_C",   # ...its closing order at full size under this cost\n')

    def test_the_bots_own_record_first(self):
        c, how = A.unwind_full_knob({"WAVE_UNWIND_FULL_UNDER_C": "40.0", "UNWIND_WAVES_HELD": "True"},
                                    {}, self.SRC_COST)
        self.assertEqual(c, 40.0)
        self.assertIn("code:WAVE_UNWIND_FULL_UNDER_C=40.0", how)
        self.assertEqual(A.unwind_full_knob({"WAVE_UNWIND_FULL_UNDER_C": "0.0"}, {}, self.SRC_UNDER)[0], 0.0)

    def test_else_the_source_with_the_launchers_env(self):
        self.assertEqual(A.unwind_full_knob({}, {}, self.SRC_COST)[0], 50.0)
        self.assertEqual(A.unwind_full_knob({}, {}, self.SRC_UNDER)[0], 50.0)
        self.assertEqual(A.unwind_full_knob({}, {"IMM_WAVE_UNWIND_FULL_UNDER_C": "0"}, self.SRC_UNDER)[0], 0.0)
        self.assertEqual(A.unwind_full_knob({}, {"IMM_WAVE_UNWIND_FULL_COST_C": "30"}, self.SRC_COST)[0], 30.0)
        self.assertEqual(A.unwind_full_knob({}, {"IMM_WAVE_UNWIND_FULL_COST_C": "-5"}, self.SRC_COST)[0], 0.0)
        # (the other build's name in the env does nothing)
        self.assertEqual(A.unwind_full_knob({}, {"IMM_WAVE_UNWIND_FULL_UNDER_C": "0"}, self.SRC_COST)[0], 50.0)

    def test_not_in_the_bot_unreadable_unrecognised(self):
        c, how = A.unwind_full_knob({}, {}, self.SRC_COST.splitlines()[0])
        self.assertEqual(c, 0.0)
        self.assertIn("not in the bot", how)
        self.assertEqual(A.unwind_full_knob({}, {}, None)[0], A.UNWIND_FULL_ASSUMED_C)
        self.assertEqual(A.unwind_full_knob({}, {}, 'WAVE_UNWIND_FULL_X = float(os.environ["Y"])\n')[0],
                         A.UNWIND_FULL_ASSUMED_C)

    def test_code_knobs_from_the_bots_row(self):
        p = os.path.join(_TMP, "config_history_2026-12-05.jsonl")
        rows = [{"run_id": "aaa", "mode": "LIVE", "config": {"code:WAVE_UNWIND_FULL_UNDER_C": 50.0,
                                                             "IMM_PVD": "1"}},
                {"run_id": "bbb", "mode": "LIVE", "config": {"code:UNWIND_WAVES_HELD": True}}]
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("\n".join(json.dumps(r) for r in rows) + "\n")
        self.assertEqual(A.bot_code_knobs({"path": p, "run_id": "aaa"}), {"WAVE_UNWIND_FULL_UNDER_C": "50.0"})
        self.assertEqual(A.bot_code_knobs({"path": p, "run_id": "bbb"}), {"UNWIND_WAVES_HELD": "True"})
        self.assertEqual(A.bot_code_knobs({"path": p, "run_id": "zzz"}), {})
        self.assertEqual(A.bot_code_knobs(None), {})
        self.assertEqual(A.bot_code_knobs({"path": os.path.join(_TMP, "nope.jsonl"), "run_id": "aaa"}), {})


class TestConfirmation(unittest.TestCase):
    def b(self, t="KX-A"):
        return {"key": f"no_limits|{t}|bid", "rule": "no_limits", "ticker": t, "side": "bid",
                "detail": "d", "orders": 1, "resting": 40.0, "pos": 0.0, "prices": [4.0],
                "ids": ["x"], "oldest": ""}

    def test_two_runs(self):
        st = {"open": {}}
        t = T0.timestamp()
        conf, new, cl = A.advance(st, [self.b()], t, 2, 120)
        self.assertEqual((len(conf), len(new)), (0, 0))
        conf, new, cl = A.advance(st, [self.b()], t + 60, 2, 120)            # too soon
        self.assertEqual((len(conf), len(new)), (0, 0))
        conf, new, cl = A.advance(st, [self.b()], t + 300, 2, 120)
        self.assertEqual((len(conf), len(new)), (1, 1))
        conf, new, cl = A.advance(st, [self.b()], t + 600, 2, 120)
        self.assertEqual((len(conf), len(new)), (1, 0))                     # alerts once
        conf, new, cl = A.advance(st, [], t + 900, 2, 120)
        self.assertEqual((len(conf), len(new), len(cl)), (0, 0, 1))
        conf, new, cl = A.advance(st, [self.b()], t + 1200, 2, 120)         # back: a new one
        self.assertEqual((len(conf), len(new)), (0, 0))

    def test_an_intermittent_breach_confirms_inside_the_grace(self):
        # R-261209-03: seen, missed 3 runs, seen again -> confirmed (with no grace it never was)
        t = T0.timestamp()
        for grace, want in ((6, 1), (0, 0)):
            st = {"open": {}}
            seen = []
            for i, hit in enumerate([1, 0, 0, 0, 1]):
                conf, new, cl = A.advance(st, [self.b()] if hit else [], t + 300 * i, 2, 120, grace)
                seen.append(len(new))
                if hit == 0 and grace:
                    self.assertEqual((conf, cl), ([], []))              # in its grace: not seen now
                    self.assertEqual(st["open"][self.b()["key"]]["missed"], i)
            self.assertEqual(sum(seen), want, grace)
        # confirmed, and in its grace: not in the confirmed list; seen again: no second alert
        st = {"open": {}}
        A.advance(st, [self.b()], t, 2, 120, 6)
        conf, new, cl = A.advance(st, [self.b()], t + 300, 2, 120, 6)
        self.assertEqual((len(conf), len(new)), (1, 1))
        conf, new, cl = A.advance(st, [], t + 600, 2, 120, 6)
        self.assertEqual((len(conf), len(new), len(cl)), (0, 0, 0))
        conf, new, cl = A.advance(st, [self.b()], t + 900, 2, 120, 6)
        self.assertEqual((len(conf), len(new), "missed" in st["open"][self.b()["key"]]), (1, 0, False))
        self.assertEqual(st["open"][self.b()["key"]]["runs"], 3)            # sightings only
        # past the grace it clears, once
        for i in range(1, 7):
            conf, new, cl = A.advance(st, [], t + 900 + 300 * i, 2, 120, 6)
            self.assertEqual(cl, [])
        conf, new, cl = A.advance(st, [], t + 900 + 300 * 7, 2, 120, 6)
        self.assertEqual(([c["key"] for c in cl], st["open"]), ([self.b()["key"]], {}))


class FakeKalshi:
    """/portfolio/orders and /portfolio/positions in pages; `fail` raises."""

    def __init__(self, orders, positions, page=2, fail=False, endless=False):
        self.orders, self.positions, self.page = orders, positions, page
        self.fail, self.endless, self.calls = fail, endless, []

    def __call__(self, path, params):
        self.calls.append((path, dict(params)))
        if self.fail:
            raise RuntimeError("HTTP 503 from the fake")
        rows = self.orders if path == "/portfolio/orders" else self.positions
        i = int(params.get("cursor") or 0)
        chunk = rows[i:i + self.page]
        nxt = str(i + self.page) if (i + self.page < len(rows) or self.endless) else ""
        key = "orders" if path == "/portfolio/orders" else "market_positions"
        return {key: chunk if chunk or not self.endless else rows[:1], "cursor": nxt}


def raw_order(t, book_side, dollars, n, coid="imm-r1-abc", oid="o"):
    return {"ticker": t, "book_side": book_side, "price_dollars": dollars, "remaining_count_fp": str(n),
            "client_order_id": coid, "order_id": oid, "status": "resting",
            "created_time": "2026-12-04T12:07:58Z"}


class TestRun(unittest.TestCase):
    def setUp(self):
        self.sd = tempfile.mkdtemp(dir=_TMP)
        self.od = os.path.join(self.sd, "limits_audit")
        with open(os.path.join(self.sd, A.PVD_FILE), "w", encoding="utf-8") as fh:
            json.dump({"stop": AHEAD, "markets": {"KXDPRESPRIMARY-28DC-WMOO": dict(STUB, stop=PAST),
                                                  "KX-OK": FULL}}, fh)
        self.sent = []

    def sender(self, text, subject, body, do_text):
        self.sent.append((text, subject, body, do_text))
        return 0

    def args(self, *extra):
        return A.build_parser().parse_args(["run", "--status-dir", self.sd, *extra])

    def rows(self):
        with open(os.path.join(self.od, "audit_2026-12-04.jsonl"), encoding="utf-8") as fh:
            return [json.loads(x) for x in fh]

    def state(self):
        with open(os.path.join(self.od, "state.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def flaky(self, *rcs):
        """A sender whose emails exit with rcs in turn, then 0."""
        it = iter(rcs)

        def send(text, subject, body, do_text):
            self.sent.append((text, subject, body, do_text))
            return next(it, 0)
        return send

    def test_flag_confirm_alert_once(self):
        k = FakeKalshi([raw_order("KXDPRESPRIMARY-28DC-WMOO", "ask", "0.0300", 120, oid="a"),
                        raw_order("KX-OK", "bid", "0.0500", 300, oid="b"),
                        raw_order("KX-FOREIGN", "bid", "0.0500", 9, coid="manual-1")], [])
        rc1 = A.run(self.args("--alert"), get=k, now=T0, sender=self.sender)
        rc2 = A.run(self.args("--alert"), get=k, now=T0 + timedelta(minutes=5), sender=self.sender)
        rc3 = A.run(self.args("--alert"), get=k, now=T0 + timedelta(minutes=10), sender=self.sender)
        self.assertEqual((rc1, rc2, rc3), (0, 1, 1))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("KXDPRESPRIMARY-28DC-WMOO", self.sent[0][0])
        self.assertFalse(self.sent[0][3])                              # email only by default
        with open(os.path.join(self.od, "audit_2026-12-04.jsonl"), encoding="utf-8") as fh:
            rows = [json.loads(x) for x in fh]
        self.assertEqual([r["breaches"] for r in rows], [1, 1, 1])
        self.assertEqual(rows[1]["new_confirmed"], ["past_stop|KXDPRESPRIMARY-28DC-WMOO|ask"])
        self.assertEqual(rows[0]["cover"]["orders"], 2)                # the manual order left out
        with open(os.path.join(self.od, "state.json"), encoding="utf-8") as fh:
            st = json.load(fh)
        self.assertIn("past_stop|KXDPRESPRIMARY-28DC-WMOO|ask", st["open"])
        # the order goes: cleared, exit 0
        k.orders = k.orders[1:]
        rc4 = A.run(self.args("--alert"), get=k, now=T0 + timedelta(minutes=15), sender=self.sender)
        self.assertEqual(rc4, 0)
        self.assertEqual(A.status(A.build_parser().parse_args(["status", "--status-dir", self.sd])), 0)

    def test_the_run_reads_the_candidate_unwind_from_the_bots_file(self):
        oh, tx = "KXRPRESPRIMARY-28OH-RDES", "KXRPRESPRIMARY-28TX-RDES"
        e = dict(FULL, size=6000, max_position=6000, wave_added=z(T0 - timedelta(days=5)))
        with open(os.path.join(self.sd, A.PVD_FILE), "w", encoding="utf-8") as fh:
            json.dump({"stop": AHEAD, "markets": {oh: e, tx: e}}, fh)
        sw = os.path.join(self.sd, A.UNWIND_WAVES_ONLY_FILE)
        with open(sw, "w", encoding="utf-8"):
            pass
        old = (T0 - timedelta(days=20)).timestamp()
        os.utime(sw, (old, old))
        k = FakeKalshi([raw_order(oh, "bid", "0.1300", 3562)],
                       [{"ticker": oh, "position_fp": "450.00"}, {"ticker": tx, "position_fp": "-9160.00"}])
        A.run(self.args(), get=k, now=T0, sender=self.sender)
        with open(os.path.join(self.sd, A.CORR_STATUS_FILE), "w", encoding="utf-8") as fh:
            json.dump({"generated_at": T0.isoformat(),
                       "groups": {"person:2028:RDES": {"unwinding": True}}}, fh)
        A.run(self.args(), get=k, now=T0 + timedelta(minutes=5), sender=self.sender)
        a, b = self.rows()
        self.assertEqual((a["by_rule"], a["person_unwind"], a["cover"]["person_unwind_long"]),
                         ({"waves_unwind": 1}, [], []))
        self.assertEqual((b["breaches"], b["person_unwind"], b["cover"]["person_unwind_long"]),
                         (0, ["person:2028:RDES"], [oh]))

    def bot_says(self, now, why="candidate unwind", pos=450.0, side="bid", rule="waves_unwind",
                 row_at=None):
        with open(os.path.join(self.sd, A.LIMIT_EXEMPT_FILE), "w", encoding="utf-8") as fh:
            json.dump({"generated_at": now.isoformat(), "exempt": [
                {"ticker": "KXRPRESPRIMARY-28OH-RDES", "rule": rule, "side": side, "why": why,
                 "pos": pos, "at": (row_at or now).isoformat()}]}, fh)

    def test_the_bots_own_reason(self):
        """THE BOT'S OWN REASON (R-261226-02): the 12/26 17:12Z shape under an exemption the
        audit was never taught is a named warning, and emails nothing; what doesn't match the
        account, is old, or is a reason the audit judges itself stays a breach"""
        oh = "KXRPRESPRIMARY-28OH-RDES"
        e = dict(FULL, size=6000, max_position=6000, wave_added=z(T0 - timedelta(days=5)))
        with open(os.path.join(self.sd, A.PVD_FILE), "w", encoding="utf-8") as fh:
            json.dump({"stop": AHEAD, "markets": {oh: e}}, fh)
        sw = os.path.join(self.sd, A.UNWIND_WAVES_ONLY_FILE)
        with open(sw, "w", encoding="utf-8"):
            pass
        old = (T0 - timedelta(days=20)).timestamp()
        os.utime(sw, (old, old))
        k = FakeKalshi([raw_order(oh, "bid", "0.1300", 3562)], [{"ticker": oh, "position_fp": "450.00"}])
        n = [0]

        def run(**kw):
            now = T0 + timedelta(minutes=5 * n[0])
            n[0] += 1
            self.bot_says(now, **kw)
            A.run(self.args("--alert"), get=k, now=now, sender=self.sender)
            return self.rows()[-1]
        for _ in range(3):
            r = run(why="some new exemption", pos=430.0)
            self.assertEqual((r["breaches"], r["warn_rules"]), (0, {"bot_exempt": 1}))
        self.assertEqual(self.sent, [])
        w = r["warns"][0]
        self.assertEqual((w["exempt_rule"], w["bot_reason"]), ("waves_unwind", "some new exemption"))
        self.assertIn("exempt by the bot's own record: some new exemption", w["detail"])
        self.assertEqual(r["bot_exempt"][0]["why"], "some new exemption")
        # each of these leaves the breach standing
        long_ago = T0 - timedelta(minutes=30)
        for kw in (dict(why="new", pos=300.0), dict(why="new", pos=-450.0), dict(why="new", side="ask"),
                   dict(why="new", rule="side_off"), dict(why="new", row_at=long_ago), dict(why=""),
                   dict(why="new", pos="x")):
            r = run(**kw)
            self.assertEqual((r["by_rule"], r["warn_rules"]), ({"waves_unwind": 1}, {}), kw)
        with mock.patch.dict(os.environ, {"IMM_LIMITS_AUDIT_READ_BOT_REASON": "0"}):
            self.assertEqual(run(why="new")["breaches"], 1)
        # the reason the audit tests itself: the account is not net short on the person, so it
        # stands, its line says what the bot gave, and a listing of the reason alone would not do
        r = run()
        self.assertEqual(r["breaches"], 1)
        self.assertIn("this audit tests that reason itself, and it did not hold", r["findings"][0]["detail"])
        with mock.patch.object(A, "AUDIT_JUDGED", frozenset()):
            self.assertEqual(run()["breaches"], 0)
        # the file: stale, unreadable or gone exempts nothing
        p = os.path.join(self.sd, A.LIMIT_EXEMPT_FILE)
        ts = T0.timestamp()
        self.bot_says(T0, why="new")
        self.assertEqual(len(A.load_bot_exempt(p, ts + A.BOT_EXEMPT_MAX_S)), 1)
        self.assertEqual(A.load_bot_exempt(p, ts + A.BOT_EXEMPT_MAX_S + 1), {})
        for text in ("{", "[]", '{"generated_at": "%s", "exempt": [1]}' % z(T0)):
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(text)
            self.assertEqual(A.load_bot_exempt(p, ts), {}, text)
        os.remove(p)
        self.assertEqual(A.load_bot_exempt(p, ts), {})

    def test_the_email_says_whether_the_bots_rule_moved(self):
        with open(os.path.join(HERE, "incentive_mm.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertEqual(A.bot_code_notes(["waves_unwind", "halt"], src),
                         ["waves_unwind: the bot's code for this rule is as the audit last matched it"])
        moved = src.replace("return covered and exempt is None", "return covered")
        note = A.bot_code_notes(["waves_unwind"], moved)[0]
        self.assertIn("CHANGED since the audit was last matched to it (_waves_switch_covers)", note)
        self.assertIn("could not be read", A.bot_code_notes(["waves_unwind"], None)[0])
        self.assertEqual(A.bot_code_notes(["halt"], src), [])
        r = {"key": "waves_unwind|KX-A|bid", "rule": "waves_unwind", "ticker": "KX-A", "side": "bid",
             "detail": "d", "resting": 1.0, "first_seen": T0.timestamp()}
        self.assertIn("Audit or bot? " + note, A.alert_text([r], [r], [note])[2])
        self.assertNotIn("Audit or bot?", A.alert_text([r], [r])[2])

    def test_the_code_print_reads_code_only(self):
        def p(body, head="    def f(self, t):\n"):
            return A.bot_code_print("class B:\n" + head + body + "\n    def g(self):\n        pass\n", "f")
        base = p('        """doc"""\n        return t + "a"\n')
        self.assertEqual(p('        """other\n        doc"""\n        # why\n        return t + "a"  # x\n'), base)
        self.assertNotEqual(p('        """doc"""\n        return t + "b"\n'), base)
        self.assertIsNone(A.bot_code_print("class B:\n    pass\n", "f"))

    def test_the_run_reads_the_dollar_caps_from_the_bots_row(self):
        made = T0 - timedelta(minutes=2, seconds=2)                    # raw_order's created_time
        e = dict(FULL, size=300, bid_size=300, ask_size=0,
                 usd_cap={"since": z(made + timedelta(seconds=30)), "set": {"bid_size": 300}})
        with open(os.path.join(self.sd, A.PVD_FILE), "w", encoding="utf-8") as fh:
            json.dump({"stop": AHEAD, "markets": {"KXA-1": e, "KXB-1": e}}, fh)
        with open(os.path.join(self.sd, "config_history_2026-12-04.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"run_id": "r1", "mode": "LIVE", "ts": z(T0), "config": {
                "IMM_PVD": "1", "code:MARKET_USD_CAP": 2500.0,
                "code:MARKET_USD_CAP_SERIES": "{'KXB': 5000.0}"}}) + "\n")
        k = FakeKalshi([raw_order("KXA-1", "bid", "0.0500", 40000, oid="a"),       # $2,000
                        raw_order("KXB-1", "bid", "0.0500", 80000, oid="b")], [])  # $4,000, no step
        for m in (5, 10):                      # (past the write grace: 90 s at T0)
            A.run(self.args("--alert"), get=k, now=T0 + timedelta(minutes=m), sender=self.sender)
        r = self.rows()[-1]
        self.assertEqual(r["usd_basis"], {"on": True, "cap": 2500.0, "series": 1})
        self.assertEqual(r["new_confirmed"], ["position_cap|KXB-1|bid"])
        self.assertEqual(r["findings"][0]["cap_usd"], 2500.0)
        self.assertEqual(r["warn_rules"], {"inside_usd_cap": 1})
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("KXA-1", "".join(str(x) for x in self.sent[0]))

    def test_no_alert_flag_sends_nothing(self):
        k = FakeKalshi([raw_order("KXDPRESPRIMARY-28DC-WMOO", "ask", "0.0300", 120)], [])
        for m in (0, 5, 10):
            A.run(self.args(), get=k, now=T0 + timedelta(minutes=m), sender=self.sender)
        self.assertEqual(self.sent, [])

    def test_read_failure_blind_alert_once(self):
        k = FakeKalshi([], [], fail=True)
        rcs = [A.run(self.args("--alert", "--blind-runs", "3"), get=k, now=T0 + timedelta(minutes=5 * i),
                     sender=self.sender) for i in range(5)]
        self.assertEqual(rcs, [3] * 5)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("BLIND", self.sent[0][0])
        k.fail = False
        self.assertEqual(A.run(self.args("--alert"), get=k, now=T0 + timedelta(minutes=30),
                               sender=self.sender), 0)
        with open(os.path.join(self.od, "state.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["fail_streak"], 0)

    def test_unreadable_list_is_a_read_failure(self):
        with open(os.path.join(self.sd, A.PVD_FILE), "w", encoding="utf-8") as fh:
            fh.write("{not json")
        rc = A.run(self.args(), get=FakeKalshi([], []), now=T0, sender=self.sender)
        self.assertEqual(rc, 3)

    def test_truncated_read(self):
        k = FakeKalshi([raw_order("KX-OK", "bid", "0.0500", 1)], [], page=1, endless=True)
        orders, truncated, bad = A.read_orders(k, pages=3)
        self.assertTrue(truncated)
        rc = A.run(self.args(), get=FakeKalshi([raw_order("KX-OK", "bid", "0.05", 1)] * 3, [], page=1,
                                               endless=True), now=T0, sender=self.sender)
        self.assertEqual(rc, 3)

    def test_deadline(self):
        t = [0.0]
        k = FakeKalshi([raw_order("KX-OK", "bid", "0.05", 1, oid=f"o{i}") for i in range(6)], [], page=1)

        def slow(path, params):
            t[0] += 10.0
            return k(path, params)
        with self.assertRaises(TimeoutError):
            A.read_orders(A.with_deadline(slow, 25.0, clock=lambda: t[0]))
        self.assertEqual(len(k.calls), 3)                          # at 0, 10, 20 s; refused at 30
        rc = A.run(self.args("--deadline-secs", "-1"), get=FakeKalshi([], []), now=T0, sender=self.sender)
        self.assertEqual(rc, 3)
        self.assertTrue(self.rows()[0]["err"].startswith("read: TimeoutError: run deadline"), self.rows()[0])

    def test_truncated_reads_in_a_row_alert_blind(self):
        k = FakeKalshi([raw_order("KX-OK", "bid", "0.05", 1)] * 3, [], page=1, endless=True)
        rcs = [A.run(self.args("--alert", "--blind-runs", "2"), get=k, now=T0 + timedelta(minutes=5 * i),
                     sender=self.sender) for i in range(3)]
        self.assertEqual(rcs, [3, 3, 3])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("truncated", self.sent[0][0])
        self.assertEqual([(r["ok"], r["fail_streak"]) for r in self.rows()], [(False, 1), (False, 2), (False, 3)])
        self.assertNotIn("last_ok", self.state())

    def test_check_crash_is_a_failed_run(self):
        def boom(*a, **kw):
            raise KeyError("bid_size")
        old, A.evaluate = A.evaluate, boom
        try:
            rcs = [A.run(self.args("--alert", "--blind-runs", "2"), get=FakeKalshi([], []),
                         now=T0 + timedelta(minutes=5 * i), sender=self.sender) for i in range(3)]
        finally:
            A.evaluate = old
        self.assertEqual(rcs, [3, 3, 3])
        self.assertEqual(len(self.sent), 1)                       # blind, once
        self.assertIn("BLIND", self.sent[0][0])
        rows = self.rows()
        self.assertTrue(rows[0]["err"].startswith("check: KeyError"), rows[0]["err"])
        self.assertEqual([r["fail_streak"] for r in rows], [1, 2, 3])
        self.assertEqual(rows[1]["blind_alert_rc"], 0)
        self.assertEqual(A.run(self.args("--alert"), get=FakeKalshi([], []), now=T0 + timedelta(minutes=20),
                               sender=self.sender), 0)
        self.assertEqual((self.state()["fail_streak"], self.state()["blind_alerted"]), (0, False))

    def test_a_failed_alert_email_is_sent_again(self):
        k = FakeKalshi([raw_order("KXDPRESPRIMARY-28DC-WMOO", "ask", "0.0300", 120)], [])
        send = self.flaky(1)                                       # the first email fails
        rcs = [A.run(self.args("--alert"), get=k, now=T0 + timedelta(minutes=m), sender=send)
               for m in (0, 5, 10, 15)]
        self.assertEqual(rcs, [0, 1, 1, 1])
        self.assertEqual(len(self.sent), 2)                        # failed at +5, sent at +10, then quiet
        self.assertEqual([r.get("alert_rc") for r in self.rows()], [None, 1, 0, None])
        st = self.state()["open"]["past_stop|KXDPRESPRIMARY-28DC-WMOO|ask"]
        self.assertEqual(st["alerted_at"], (T0 + timedelta(minutes=10)).timestamp())

    def test_a_failed_blind_email_is_sent_again(self):
        send = self.flaky(1)
        for i in range(5):
            A.run(self.args("--alert", "--blind-runs", "2"), get=FakeKalshi([], [], fail=True),
                  now=T0 + timedelta(minutes=5 * i), sender=send)
        self.assertEqual(len(self.sent), 2)                        # failed at run 2, sent at run 3
        self.assertEqual([r.get("blind_alert_rc") for r in self.rows()], [None, 1, 0, None, None])
        self.assertTrue(self.state()["blind_alerted"])

    def test_main_records_a_crash(self):
        sent = []

        def boom(args, **kw):
            raise RuntimeError("a bug in the audit")
        old_run, old_send = A.run, A.send_alert
        A.run = boom
        A.send_alert = lambda text, subject, body, do_text: sent.append(text) or 0
        try:
            with contextlib.redirect_stderr(io.StringIO()) as err:
                rcs = [A.main(["run", "--status-dir", self.sd, "--alert", "--blind-runs", "2"])
                       for _ in range(2)]
        finally:
            A.run, A.send_alert = old_run, old_send
        self.assertEqual(rcs, [3, 3])
        self.assertIn("a bug in the audit", err.getvalue())         # the traceback, for the task log
        self.assertEqual(len(sent), 1)
        self.assertIn("crash: RuntimeError", sent[0])
        self.assertEqual(self.state()["fail_streak"], 2)
        files = glob.glob(os.path.join(self.od, "audit_*.jsonl"))
        self.assertEqual(len(files), 1)
        with open(files[0], encoding="utf-8") as fh:
            errs = [json.loads(x)["err"] for x in fh]
        self.assertEqual([e.startswith("crash: RuntimeError: a bug") for e in errs], [True, True])

    def test_unwind_full_knob_in_the_row(self):
        src = os.path.join(self.sd, "bot_source.py")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(TestUnwindFullKnob.SRC_UNDER)
        old = A.BOT_SOURCE
        A.BOT_SOURCE = src
        try:
            A.run(self.args(), get=FakeKalshi([], []), now=T0, sender=self.sender)
            A.BOT_SOURCE = os.path.join(self.sd, "missing.py")
            A.run(self.args(), get=FakeKalshi([], []), now=T0 + timedelta(minutes=5), sender=self.sender)
        finally:
            A.BOT_SOURCE = old
        with open(os.path.join(self.od, "audit_2026-12-04.jsonl"), encoding="utf-8") as fh:
            rows = [json.loads(x) for x in fh]
        self.assertEqual(rows[0]["unwind_full"]["c"], 50.0)
        self.assertIn("IMM_WAVE_UNWIND_FULL_UNDER_C unset, default 50", rows[0]["unwind_full"]["how"])
        self.assertIn("unreadable", rows[1]["unwind_full"]["how"])

    def test_a_write_race_is_a_warning_in_the_row(self):
        # the list's KX-OK cut to 100 a bid at 12:09:30Z; the bot's 300 from 12:07:58Z still
        # rests 30 s later. With the grace: a warning; with --write-grace-secs 0: flagged.
        with open(os.path.join(self.sd, A.PVD_FILE), "w", encoding="utf-8") as fh:
            json.dump({"stop": AHEAD, "markets": {"KX-OK": dict(
                FULL, bid_size=100, ask_size=300,
                pace_off={"since": "2026-12-04T12:09:30Z", "pre": {"bid_size": 300},
                          "set": {"bid_size": 100}, "why": "2026-12-04T12:09:30Z: cut"})}}, fh)
        k = FakeKalshi([raw_order("KX-OK", "bid", "0.0500", 300, oid="b")], [])
        # (in contracts: in dollars the $15 is inside the cap, TestUsdBasis)
        with mock.patch.dict(os.environ, {"IMM_LIMITS_AUDIT_USD_BASIS": "0"}):
            A.run(self.args(), get=k, now=T0, sender=self.sender)
            A.run(self.args("--write-grace-secs", "0"), get=k, now=T0 + timedelta(seconds=1),
                  sender=self.sender)
        r = self.rows()
        self.assertEqual((r[0]["breaches"], r[0]["warn_rules"], r[0]["write_grace"]),
                         (0, {"write_race": 1}, 120.0))
        self.assertEqual(r[0]["warns"][0]["race_rule"], "position_cap")
        self.assertEqual((r[1]["breaches"], r[1]["by_rule"], r[1]["write_grace"]),
                         (1, {"position_cap": 1}, 0.0))

    def test_positions_paged_and_fp(self):
        k = FakeKalshi([], [{"ticker": "KX-A", "position_fp": "-70.00"}, {"ticker": "KX-B", "position": 5},
                            {"ticker": "KX-C", "position": 0}], page=2)
        pos, trunc = A.read_positions(k)
        self.assertEqual((pos, trunc), ({"KX-A": -70.0, "KX-B": 5.0}, False))


CLOSED = {"exchange_active": True, "trading_active": False, "exchange_index_statuses": [
    {"exchange_index": i, "exchange_active": True, "trading_active": False} for i in (0, 1, 2, 3)]}
OPEN = {"exchange_active": True, "trading_active": True, "exchange_index_statuses": [
    {"exchange_index": i, "exchange_active": True, "trading_active": True} for i in (0, 1, 2, 3)]}
SHARD2 = {"exchange_active": True, "trading_active": True, "exchange_index_statuses": [
    {"exchange_index": i, "exchange_active": True, "trading_active": i != 2} for i in (0, 1, 2, 3)]}


class TestConfirmByDay(unittest.TestCase):
    """CONFIRM BY DAY (R-261210-02): a breach seen --confirm-day-sightings times in one ET day,
    however far apart, confirms. The shape is 12/10's: cheap_book KXSTATE51-29-CO bid_size,
    50,000 lots at 0.3c (about $150) against its 40,000 ($120), a fresh order at 17:27,
    21:27 and 23:27 ET and 02:27 the next day, which the hour's grace never confirmed."""
    FAR = "2027-06-01T00:00:00Z"
    KEY = "cheap_book|KXSTATE51-29-CO|bid_size"
    START = datetime(2026, 12, 10, 22, 27, tzinfo=timezone.utc)          # 17:27 ET

    def setUp(self):
        self.sd = tempfile.mkdtemp(dir=_TMP)
        self.od = os.path.join(self.sd, "limits_audit")
        with open(os.path.join(self.sd, A.PVD_FILE), "w", encoding="utf-8") as fh:
            json.dump({"stop": self.FAR, "markets": {}}, fh)
        with open(os.path.join(self.sd, A.CHEAP_FILE), "w", encoding="utf-8") as fh:
            json.dump({"markets": {"KXSTATE51-29-CO": {"stop": self.FAR, "side": "yes", "px": 0.3,
                                                       "size": 40000}}}, fh)
        self.sent = []

    def sender(self, text, subject, body, do_text):
        self.sent.append((text, subject, body, do_text))
        return 0

    def at(self, hours):
        return self.START + timedelta(hours=hours)

    def replay(self, sightings, hours, *extra, sender=None, every_min=5):
        """A run every `every_min` minutes for `hours` from START; the rung rests (a fresh
        order each time) only on the runs at the sighting times. The runs' exit codes."""
        k = FakeKalshi([], [])
        rcs = []
        for i in range(int(hours * 60 / every_min) + 1):
            t = self.START + timedelta(minutes=every_min * i)
            hit = any(abs((t - s).total_seconds()) < 1 for s in sightings)
            k.orders = ([raw_order("KXSTATE51-29-CO", "bid", "0.0030", 50000, oid=f"o{i}")]
                        if hit else [])
            args = A.build_parser().parse_args(["run", "--status-dir", self.sd, "--alert", *extra])
            rcs.append(A.run(args, get=k, now=t, sender=sender or self.sender))
        return rcs

    def state(self):
        with open(os.path.join(self.od, "state.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def rows(self, day):
        with open(os.path.join(self.od, f"audit_{day}.jsonl"), encoding="utf-8") as fh:
            return [json.loads(x) for x in fh]

    def test_the_12_10_shape_confirms_once_at_the_third_sighting(self):
        s = [self.at(0), self.at(4), self.at(6), self.at(9)]       # 17:27, 21:27, 23:27, 02:27 ET
        rcs = self.replay(s, 9.7)
        self.assertEqual(len(self.sent), 1)
        text, subject, body, _ = self.sent[0]
        self.assertIn("KXSTATE51-29-CO", text)
        self.assertIn("(seen 3x today)", text)
        self.assertIn("confirmed by day: seen 3 times today, at 17:27, 21:27, 23:27 ET", body)
        i23 = 6 * 12                                                 # the 23:27 ET run
        self.assertEqual(rcs[i23], 1)
        self.assertEqual(rcs[i23 + 1], 0)                          # not seen now: in its grace
        self.assertEqual(sum(1 for rc in rcs if rc == 1), 1)
        row = [r for r in self.rows("2026-12-11") if r["ts"] == "2026-12-11T04:27:00Z"][0]
        self.assertEqual((row["day_confirm"], row["day_confirmed"], row["new_confirmed"]),
                         (3, [self.KEY], [self.KEY]))
        # 02:27 ET is a new ET day: one sighting, nothing confirmed by day
        ds = self.state()["day_sightings"]
        self.assertEqual((ds["day"], ds["keys"][self.KEY]["n"], ds["keys"][self.KEY]["confirmed"]),
                         ("2026-12-11", 1, False))

    def test_off_is_the_old_behaviour(self):
        s = [self.at(0), self.at(4), self.at(6), self.at(9)]
        self.replay(s, 9.7, "--confirm-day-sightings", "0")
        self.assertEqual(self.sent, [])                            # the gap the card named
        self.assertNotIn("day_sightings", self.state())
        with mock.patch.dict(os.environ, {"IMM_LIMITS_AUDIT_DAY_SIGHTINGS": "0"}):
            self.assertEqual(A.build_parser().parse_args(["run"]).confirm_day_sightings, 0)
        with mock.patch.dict(os.environ, {"IMM_LIMITS_AUDIT_DAY_SIGHTINGS": "x"}):
            self.assertEqual(A.build_parser().parse_args(["run"]).confirm_day_sightings, 3)

    def test_two_sightings_do_not_confirm(self):
        self.replay([self.at(0), self.at(4)], 6)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.state()["day_sightings"]["keys"][self.KEY]["n"], 2)

    def test_once_a_key_an_et_day(self):
        # sightings at 17:27, 19:27, 21:27 and 23:27 ET: the day path fires at 21:27 only
        self.replay([self.at(0), self.at(2), self.at(4), self.at(6)], 6.5)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("at 17:27, 19:27, 21:27 ET", self.sent[0][2])

    def test_confirmed_by_the_grace_path_does_not_confirm_by_day_again(self):
        # 17:27 and 17:37 confirm on the two-run path; a third sighting at 21:27 is quiet
        self.replay([self.at(0), self.at(1 / 6), self.at(4)], 5)
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("confirmed by day", self.sent[0][2])
        self.assertTrue(self.state()["day_sightings"]["keys"][self.KEY]["confirmed"])

    def test_a_failed_email_is_sent_again_on_the_next_sighting(self):
        rcs_out = iter([1])

        def flaky(text, subject, body, do_text):
            self.sent.append((text, subject, body, do_text))
            return next(rcs_out, 0)
        self.replay([self.at(0), self.at(2), self.at(4), self.at(6)], 6.5, sender=flaky)
        self.assertEqual(len(self.sent), 2)                        # 21:27 failed, 23:27 sent
        self.assertIn("seen 3 times today", self.sent[0][2])
        self.assertIn("seen 4 times today", self.sent[1][2])
        self.assertTrue(self.state()["day_sightings"]["keys"][self.KEY]["confirmed"])

    def test_the_count_starts_over_at_et_midnight(self):
        st = {"open": {}}
        b = [{"key": self.KEY}]
        t = datetime(2026, 12, 11, 4, 0, tzinfo=timezone.utc).timestamp()     # 23:00 ET 12/10
        self.assertEqual(A.count_day_sightings(st, b, t, 2), [])
        self.assertEqual(A.count_day_sightings(st, b, t + 1800, 2), [self.KEY])
        A.mark_day_confirmed(st, [self.KEY])
        self.assertEqual(A.count_day_sightings(st, b, t + 2400, 2), [])          # once a day
        self.assertEqual(A.count_day_sightings(st, b, t + 3660, 2), [])          # 00:01 ET 12/11
        self.assertEqual((st["day_sightings"]["day"], st["day_sightings"]["keys"][self.KEY]["n"]),
                         ("2026-12-11", 1))
        self.assertEqual(A.count_day_sightings(st, b, t + 7200, 2), [self.KEY])
        self.assertEqual(st["day_sightings"]["keys"][self.KEY]["at"], ["00:01", "01:00"])
        self.assertEqual(A.et_day_hm(datetime(2026, 7, 1, 3, 30, tzinfo=timezone.utc).timestamp()),
                         ("2026-06-30", "23:30"))                              # EDT


class FakeKalshiX(FakeKalshi):
    """FakeKalshi with GET /exchange/status: `status` is returned, or raised if an exception."""

    def __init__(self, *a, status=None, **kw):
        super().__init__(*a, **kw)
        self.status = OPEN if status is None else status

    def __call__(self, path, params):
        if path == "/exchange/status":
            self.calls.append((path, dict(params)))
            if isinstance(self.status, BaseException):
                raise self.status
            return self.status
        return super().__call__(path, params)


def xorder(t, book_side, dollars, n, xi, oid="o"):
    return dict(raw_order(t, book_side, dollars, n, oid=oid), exchange_index=xi)


class TestExchangeClosed(unittest.TestCase):
    """EXCHANGE CLOSED (Jack 2026-12-10: "Yes, build it"): Kalshi's Thursday 03:00-05:00 ET
    closure made four breach emails on 12/10 out of orders that could neither fill nor be
    amended; a finding on a shard Kalshi is not trading is a warning, not a breach."""
    setUp, sender, args, rows, state = (TestRun.setUp, TestRun.sender, TestRun.args,
                                        TestRun.rows, TestRun.state)
    W = "KXDPRESPRIMARY-28DC-WMOO"          # past its stop: any ask beyond flat is past_stop

    def run_at(self, k, minutes, *extra):
        return A.run(self.args("--alert", *extra), get=k, now=T0 + timedelta(minutes=minutes),
                     sender=self.sender)

    def test_reading_kalshis_status(self):
        self.assertEqual(A.exchange_paused(CLOSED), {-1})
        self.assertEqual(A.exchange_paused(dict(OPEN, exchange_active=False)), {-1})
        self.assertEqual(A.exchange_paused(OPEN), set())
        self.assertEqual(A.exchange_paused(SHARD2), {2})
        for bad in (None, [], {}, {"orders": []}, "closed"):
            self.assertIsNone(A.exchange_paused(bad), bad)
        self.assertEqual(A.read_exchange_paused(lambda p, q: CLOSED), ({-1}, "not trading: the whole exchange"))
        self.assertEqual(A.read_exchange_paused(lambda p, q: SHARD2), ({2}, "not trading: exchange index 2"))
        self.assertEqual(A.read_exchange_paused(lambda p, q: OPEN), (set(), "trading"))

        def boom(p, q):
            raise RuntimeError("HTTP 503")
        paused, note = A.read_exchange_paused(boom)
        self.assertIsNone(paused)
        self.assertTrue(note.startswith("status unread: RuntimeError"), note)

    def test_orders_and_findings_carry_the_shard(self):
        o = A.parse_order(xorder("KX-A", "bid", "0.05", 10, 2))
        self.assertEqual(o["xi"], 2)
        self.assertIsNone(A.parse_order(raw_order("KX-A", "bid", "0.05", 10))["xi"])
        f = A._finding("past_stop", "KX-A", "bid", [o, dict(o, xi=0)], 0.0, "d")
        self.assertEqual((f["xis"], f["xi_all"]), ([0, 2], True))
        f = A._finding("past_stop", "KX-A", "bid", [o, dict(o, xi=None)], 0.0, "d")
        self.assertEqual((f["xis"], f["xi_all"]), ([2], False))

    def test_split(self):
        def f(xis, xi_all=True):
            return {"key": f"position_cap|KX-{xis}|bid", "rule": "position_cap", "xis": xis,
                    "xi_all": xi_all, "detail": "d"}
        bs = [f([0]), f([2]), f([0, 2]), f([2], xi_all=False), f([], xi_all=False)]
        self.assertEqual(A.closure_split(bs, None), (bs, []))
        self.assertEqual(A.closure_split(bs, set()), (bs, []))
        keep, closed = A.closure_split(bs, {2})
        self.assertEqual([b["xis"] for b in keep], [[0], [0, 2], [2], []])
        self.assertEqual([(c["key"], c["rule"], c["closed_rule"], c["closed_key"]) for c in closed],
                         [("exchange_closed|position_cap|KX-[2]|bid", "exchange_closed",
                           "position_cap", "position_cap|KX-[2]|bid")])
        self.assertIn("Kalshi is not trading (exchange index 2)", closed[0]["detail"])
        keep, closed = A.closure_split(bs, {-1})
        self.assertEqual((keep, len(closed)), ([], 5))             # the whole exchange: every one

    def test_the_12_10_closure_sends_nothing_then_judges_again(self):
        """an ask past flat on a stopped entry, all through a closure: warnings, no email,
        exit 0; trading again: flagged, then confirmed and emailed two runs later"""
        k = FakeKalshiX([xorder(self.W, "ask", "0.0300", 120, 0, oid="a")], [], status=CLOSED)
        self.assertEqual([self.run_at(k, m) for m in (0, 5, 10)], [0, 0, 0])
        self.assertEqual(self.sent, [])
        rows = self.rows()
        self.assertEqual([r["breaches"] for r in rows], [0, 0, 0])
        self.assertEqual([r["warn_rules"] for r in rows], [{"exchange_closed": 1}] * 3)
        self.assertEqual(rows[0]["exchange"], {"paused": [-1], "note": "not trading: the whole exchange",
                                               "closed": 1})
        self.assertEqual(rows[0]["warns"][0]["closed_rule"], "past_stop")
        self.assertEqual(self.state()["open"], {})
        k.status = OPEN
        self.assertEqual(self.run_at(k, 15), 0)                    # trading again: flagged
        self.assertEqual(self.sent, [])
        self.assertEqual(self.run_at(k, 20), 1)                    # two runs: confirmed, emailed
        self.assertEqual(len(self.sent), 1)
        self.assertIn(self.W, self.sent[0][0])
        self.assertEqual(self.rows()[-1]["exchange"]["note"], "trading")

    def test_a_flag_before_the_closure_starts_over_after_it(self):
        k = FakeKalshiX([xorder(self.W, "ask", "0.0300", 120, 0, oid="a")], [])
        self.assertEqual(self.run_at(k, 0), 0)                     # flagged while trading
        k.status = CLOSED
        self.assertEqual(self.run_at(k, 5), 0)                     # the clock is dropped
        self.assertEqual(self.state()["open"], {})
        self.assertEqual(self.rows()[-1]["cleared"], [])           # not "cleared": closed
        k.status = OPEN
        self.assertEqual(self.run_at(k, 10), 0)                    # flagged again, not confirmed
        self.assertEqual(self.sent, [])

    def test_an_alerted_breach_stays_open_through_the_closure(self):
        k = FakeKalshiX([xorder(self.W, "ask", "0.0300", 120, 0, oid="a")], [])
        self.assertEqual([self.run_at(k, m) for m in (0, 5)], [0, 1])
        self.assertEqual(len(self.sent), 1)
        key = "past_stop|%s|ask" % self.W
        was = self.state()["open"][key]
        k.status = CLOSED
        self.assertEqual(self.run_at(k, 10), 1)                    # still open, still exit 1
        self.assertEqual(self.state()["open"][key], was)           # as it was
        self.assertEqual((self.rows()[-1]["cleared"], self.rows()[-1]["confirmed"]), ([], 1))
        k.status = OPEN
        self.assertEqual(self.run_at(k, 15), 1)
        self.assertEqual(len(self.sent), 1)                        # never alerted twice

    def test_another_shard_closed_judges_as_before(self):
        """Kalshi's crypto shard (2) paused: an order on the default shard (0) still breaches"""
        k = FakeKalshiX([xorder(self.W, "ask", "0.0300", 120, 0, oid="a")], [], status=SHARD2)
        self.assertEqual([self.run_at(k, m) for m in (0, 5)], [0, 1])
        self.assertEqual(len(self.sent), 1)
        self.sent.clear()
        shutil.rmtree(self.od, ignore_errors=True)                 # a fresh state
        k.orders = [xorder(self.W, "ask", "0.0300", 120, 2, oid="b")]
        self.assertEqual([self.run_at(k, m) for m in (10, 15)], [0, 0])   # on shard 2: closed
        self.assertEqual(self.sent, [])
        self.assertEqual(self.rows()[-1]["warn_rules"], {"exchange_closed": 1})

    def test_an_unread_status_or_the_switch_off_judges_as_before(self):
        for status, extra, note in ((RuntimeError("HTTP 503"), (), "status unread: RuntimeError"),
                                    ({"cursor": ""}, (), "status unreadable"),
                                    (CLOSED, ("--closure-check", "0"), "off (--closure-check 0)")):
            shutil.rmtree(self.od, ignore_errors=True)
            self.sent.clear()
            k = FakeKalshiX([xorder(self.W, "ask", "0.0300", 120, 0, oid="a")], [], status=status)
            self.assertEqual([self.run_at(k, m, *extra) for m in (0, 5)], [0, 1], note)
            self.assertEqual(len(self.sent), 1, note)
            self.assertTrue(self.rows()[-1]["exchange"]["note"].startswith(note), self.rows()[-1]["exchange"])
        with mock.patch.dict(os.environ, {"IMM_LIMITS_AUDIT_CLOSURE": "0"}):
            self.assertEqual(A.build_parser().parse_args(["run"]).closure_check, 0)
        with mock.patch.dict(os.environ, {"IMM_LIMITS_AUDIT_CLOSURE": "1"}):
            self.assertEqual(A.build_parser().parse_args(["run"]).closure_check, 1)


class TestPrune(unittest.TestCase):
    """RETENTION (Jack 2026-12-06: "Yes, add the 60-day retention prune"): day files past
    the keep go once a UTC day, each recorded before it goes; nothing else is touched."""

    NOW = datetime(2026, 12, 6, 0, 2, tzinfo=timezone.utc)

    def setUp(self):
        self.od = tempfile.mkdtemp(dir=_TMP)

    def day(self, d, rows=None, gz=False):
        rows = rows if rows is not None else [{"ts": f"{d}T00:02:00Z", "ok": True, "breaches": 0}]
        name = f"audit_{d}.jsonl" + (".gz" if gz else "")
        data = "".join(json.dumps(r) + "\n" for r in rows).encode("utf-8")
        with open(os.path.join(self.od, name), "wb") as fh:
            fh.write(gzip.compress(data) if gz else data)
        return name

    def names(self):
        return sorted(os.listdir(self.od))

    def logged(self):
        p = os.path.join(self.od, A.PRUNED_LOG)
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as fh:
            return [json.loads(x) for x in fh]

    def last(self):
        with open(os.path.join(self.od, A.PRUNE_LAST), encoding="utf-8") as fh:
            return json.load(fh)

    def test_keeps_60_days_and_records_each_file_before_it_goes(self):
        self.day("2026-10-05", [{"ts": "2026-10-05T00:02:00Z", "ok": True, "breaches": 0},
                                {"ts": "2026-10-05T00:07:00Z", "ok": False, "err": "read: x"},
                                {"ts": "2026-10-05T00:12:00Z", "ok": True, "breaches": 1,
                                 "new_confirmed": ["past_stop|KX-A|bid"]},
                                {"ts": "2026-10-05T00:17:00Z", "ok": True, "breaches": 1}])
        self.day("2026-10-06", gz=True)
        self.day("2026-10-07")                                 # the cutoff day itself: kept
        self.day("2026-12-06")
        others = ["state.json", "audit_notes.txt", "audit_2026-13-01.jsonl", "audit_2026-10-05.jsonl.bak",
                  "limits-x.log"]
        for n in others:
            with open(os.path.join(self.od, n), "w", encoding="utf-8") as fh:
                fh.write("{}")
        r = A.prune(self.od, 60, self.NOW)
        self.assertEqual((r["cutoff"], r["deleted"], r["kept"], r["oldest_kept"], r["errors"]),
                         ("2026-10-07", ["audit_2026-10-05.jsonl", "audit_2026-10-06.jsonl.gz"], 2, "2026-10-07", []))
        self.assertEqual(self.names(), sorted(others + ["audit_2026-10-07.jsonl", "audit_2026-12-06.jsonl",
                                                        A.PRUNED_LOG, A.PRUNE_LAST]))
        lines = self.logged()
        self.assertEqual([(x["file"], x["action"], x["rows"]) for x in lines],
                         [("audit_2026-10-05.jsonl", "delete", 4), ("audit_2026-10-06.jsonl.gz", "delete", 1)])
        x = lines[0]
        self.assertEqual((x["day"], x["failed"], x["breach_runs"], x["confirmed"], x["first"], x["last"],
                          x["keep_days"], x["cutoff"]),
                         ("2026-10-05", 1, 2, ["past_stop|KX-A|bid"], "2026-10-05T00:02:00Z", "2026-10-05T00:17:00Z",
                          60, "2026-10-07"))
        self.assertEqual(len(x["sha1"]), 40)
        last = self.last()
        self.assertEqual((last["day"], last["deleted"], last["bytes"], last["errors"]),
                         ("2026-12-06", r["deleted"], sum(y["bytes"] for y in lines), []))

    def test_once_a_utc_day(self):
        self.day("2026-10-01")
        self.assertEqual(A.prune(self.od, 60, self.NOW)["deleted"], ["audit_2026-10-01.jsonl"])
        self.day("2026-09-30")                                 # shows up later the same UTC day
        self.assertTrue(A.prune(self.od, 60, self.NOW + timedelta(hours=23))["skipped"])
        self.assertIn("audit_2026-09-30.jsonl", self.names())
        self.assertEqual(A.prune(self.od, 60, self.NOW + timedelta(days=1))["deleted"], ["audit_2026-09-30.jsonl"])
        self.assertEqual([x["file"] for x in self.logged()], ["audit_2026-10-01.jsonl", "audit_2026-09-30.jsonl"])

    def test_keep_zero_keeps_everything_and_a_small_keep_counts_as_7(self):
        self.day("2020-01-01")
        r = A.prune(self.od, 0, self.NOW)
        self.assertEqual((r["keep_days"], r["cutoff"], r["deleted"], r["kept"]), (0, None, [], 1))
        self.assertEqual((self.logged(), self.last()["keep_days"]), ([], 0))
        self.day("2026-12-01")
        self.day("2026-11-28")
        r = A.prune(self.od, 1, self.NOW + timedelta(days=1))
        self.assertEqual((r["keep_days"], r["cutoff"]), (7, "2026-11-30"))
        self.assertEqual(r["deleted"], ["audit_2020-01-01.jsonl", "audit_2026-11-28.jsonl"])
        self.assertIn("audit_2026-12-01.jsonl", self.names())

    def test_dry_run_changes_nothing(self):
        self.day("2026-01-01")
        before = self.names()
        self.assertEqual(A.prune(self.od, 60, self.NOW, dry_run=True)["deleted"], ["audit_2026-01-01.jsonl"])
        self.assertEqual(self.names(), before)                 # no record, no prune_last.json
        self.assertEqual(A.prune(self.od, 60, self.NOW)["deleted"], ["audit_2026-01-01.jsonl"])

    def test_a_file_that_wont_go_is_recorded_and_stays(self):
        self.day("2026-01-01")
        self.day("2026-01-02")
        real = os.remove

        def locked(path):
            if path.endswith("audit_2026-01-01.jsonl"):
                raise PermissionError(13, "in use")
            return real(path)
        with mock.patch.object(A.os, "remove", side_effect=locked):
            r = A.prune(self.od, 60, self.NOW)
        self.assertEqual(r["deleted"], ["audit_2026-01-02.jsonl"])
        self.assertEqual(len(r["errors"]), 1)
        self.assertTrue(r["errors"][0].startswith("audit_2026-01-01.jsonl: PermissionError"), r["errors"])
        self.assertIn("audit_2026-01-01.jsonl", self.names())
        self.assertEqual((r["kept"], r["oldest_kept"]), (1, "2026-01-01"))
        self.assertEqual([(x["file"], x["action"]) for x in self.logged()],
                         [("audit_2026-01-01.jsonl", "delete"), ("audit_2026-01-01.jsonl", "delete FAILED"),
                          ("audit_2026-01-02.jsonl", "delete")])
        self.assertEqual(self.last()["errors"], r["errors"])

    def test_main_prunes_after_every_run_and_keeps_its_exit_code(self):
        sd = tempfile.mkdtemp(dir=_TMP)
        od = os.path.join(sd, "limits_audit")
        os.makedirs(od)

        def old_file(days):
            n = f"audit_{(A.utc_now().date() - timedelta(days=days)).isoformat()}.jsonl"
            with open(os.path.join(od, n), "w", encoding="utf-8") as fh:
                fh.write('{"ok": true}\n')
            return n
        n1 = old_file(100)
        old_run = A.run
        A.run = lambda args, **kw: 1
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(A.main(["run", "--status-dir", sd]), 1)
        finally:
            A.run = old_run
        self.assertNotIn(n1, os.listdir(od))
        self.assertIn("1 day file(s) past 60 days deleted", out.getvalue())
        # a crash: recorded as a failed run, and the day's prune still runs
        os.remove(os.path.join(od, A.PRUNE_LAST))
        n2 = old_file(101)

        def boom(args, **kw):
            raise RuntimeError("a bug in the audit")
        A.run = boom
        try:
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(A.main(["run", "--status-dir", sd]), 3)
        finally:
            A.run = old_run
        self.assertNotIn(n2, os.listdir(od))
        with open(os.path.join(od, "state.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["fail_streak"], 1)
        # --keep-days 0 keeps everything
        os.remove(os.path.join(od, A.PRUNE_LAST))
        n3 = old_file(400)
        A.run = lambda args, **kw: 0
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(A.main(["run", "--status-dir", sd, "--keep-days", "0"]), 0)
        finally:
            A.run = old_run
        self.assertIn(n3, os.listdir(od))

    def test_a_prune_that_raises_never_changes_the_exit_code(self):
        sd = tempfile.mkdtemp(dir=_TMP)
        old_run = A.run
        A.run = lambda args, **kw: 0
        try:
            with mock.patch.object(A, "prune", side_effect=OSError("disk gone")), \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(A.main(["run", "--status-dir", sd]), 0)
        finally:
            A.run = old_run
        self.assertIn("disk gone", err.getvalue())             # the task log has it

    def test_keep_days_default_and_env(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("IMM_LIMITS_AUDIT_KEEP_DAYS", None)
            self.assertEqual(A.build_parser().parse_args(["run"]).keep_days, 60)
            self.assertEqual(A.build_parser().parse_args(["prune"]).keep_days, 60)
            os.environ["IMM_LIMITS_AUDIT_KEEP_DAYS"] = "90"
            self.assertEqual(A.build_parser().parse_args(["run"]).keep_days, 90)
            os.environ["IMM_LIMITS_AUDIT_KEEP_DAYS"] = "x"
            self.assertEqual(A.build_parser().parse_args(["run"]).keep_days, 60)

    def test_prune_command(self):
        self.day("2026-01-01")
        argv = ["prune", "--status-dir", self.od, "--out-dir", self.od]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(A.main(argv + ["--dry-run"]), 0)
        self.assertIn("would delete 1 day file(s)", out.getvalue())
        self.assertIn("audit_2026-01-01.jsonl", self.names())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(A.main(argv), 0)
        self.assertIn("deleted 1 day file(s)", out.getvalue())
        self.assertNotIn("audit_2026-01-01.jsonl", self.names())


class TestIndependence(unittest.TestCase):
    def test_never_imports_the_bot(self):
        with open(os.path.join(HERE, "imm_limits_audit.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertIsNone(re.search(r"^\s*(import|from)\s+incentive_mm\b", src, re.M))
        self.assertNotIn("incentive_mm", sys.modules)

    def test_live_dir_untouched_by_default_args_in_tests(self):
        # every test passes its own --status-dir; the parser's default stays the bot's own
        self.assertEqual(A.build_parser().parse_args(["run"]).status_dir,
                         os.environ.get("IMM_STATUS_DIR", A.LIVE_STATUS_DIR))


class TestBotSourceDrift(unittest.TestCase):
    """The rules and defaults this audit restates, as the bot's source says them today. A
    failure here means incentive_mm moved: re-read the rule and update imm_limits_audit."""

    @classmethod
    def setUpClass(cls):
        p = os.path.join(HERE, "incentive_mm.py")
        if not os.path.exists(p):
            raise unittest.SkipTest("incentive_mm.py not beside the test")
        with open(p, encoding="utf-8") as fh:
            cls.src = fh.read()

    def has(self, s):
        self.assertIn(s, self.src, f"the bot no longer says: {s}")

    def test_knob_defaults(self):
        for s in ('PVD_ENABLE = os.environ.get("IMM_PVD", "1") == "1"',
                  'PVD_SIZE = _env_int("IMM_PVD_SIZE", 40)',
                  'PVD_MAX_POSITION = _env_float("IMM_PVD_MAX_POSITION", 40)',
                  'PVD_ZERO_OFF = os.environ.get("IMM_PVD_ZERO_OFF", "1") != "0"',
                  'PVD_NO_LIMITS_OFF = os.environ.get("IMM_PVD_NO_LIMITS_OFF", "1") != "0"',
                  'UNWIND_WAVES_EXEMPT_NEW = os.environ.get("IMM_UNWIND_WAVES_EXEMPT_NEW", "1") != "0"',
                  'UNWIND_WAVES_HELD = os.environ.get("IMM_UNWIND_WAVES_HELD", "1") != "0"',
                  'WAVE_UNWIND_MIN_CONTRACTS = max(1.0, _env_float("IMM_WAVE_UNWIND_MIN_CONTRACTS", 300.0))',
                  'WAVE_UNWIND_MIN_USD = max(0.0, _env_float("IMM_WAVE_UNWIND_MIN_USD", 250.0))',
                  'CHEAP_MODE = os.environ.get("IMM_CHEAP_SIDE", "on").strip().lower()',
                  'CHEAP_PX_MAX = max(1, _env_int("IMM_CHEAP_PX_MAX", 2))',
                  'CHEAP_PX_MIN = min(1.0, max(0.1, _env_float("IMM_CHEAP_PX_MIN", 0.1)))',
                  'CHEAP_MAX_SIZE = max(1, _env_int("IMM_CHEAP_MAX_SIZE", 200000))',
                  'CHEAP_MAX_USD = _env_float("IMM_CHEAP_MAX_USD", 200.0)',
                  'CA_TRIAL_MODE = os.environ.get("IMM_CA_CHEAP_TRIAL", "on").strip().lower()',
                  'CA_TRIAL_MAX_USD = _env_float("IMM_CA_TRIAL_MAX_USD", 100.0)',
                  'LS_TRIAL_MODE = os.environ.get("IMM_LS_TRIAL", "on").strip().lower()',
                  'LS_TRIAL_MAX_USD = _env_float("IMM_LS_TRIAL_MAX_USD", 50.0)',
                  'CRYPTO_EVENT_FAIR = os.environ.get("IMM_CRYPTO_EVENT_FAIR", "1") == "1"',
                  '"IMM_ENS_EVENTS", "").split(",")',
                  'LADDER_MODE = os.environ.get("IMM_LADDER_MODE", "offsets").strip().lower()',
                  'ATREF_COUNT_TOL_FRAC = _env_float("IMM_ATREF_COUNT_TOL", 0.2)',
                  'ORDER_REFRESH_SECS = _env_int("IMM_ORDER_REFRESH_SECS", 420)'):
            self.has(s)
        self.assertEqual(set(A.KNOBS) - {"IMM_MARKET_STOP_FILE", "IMM_CRYPTO_EVENT_STOP_FILE"},
                         {"IMM_PVD", "IMM_PVD_SIZE", "IMM_PVD_MAX_POSITION", "IMM_PVD_ZERO_OFF",
                          "IMM_PVD_NO_LIMITS_OFF", "IMM_UNWIND_WAVES_EXEMPT_NEW", "IMM_UNWIND_WAVES_HELD",
                          "IMM_WAVE_UNWIND_MIN_CONTRACTS", "IMM_WAVE_UNWIND_MIN_USD",
                          "IMM_CHEAP_SIDE", "IMM_CHEAP_PX_MAX",
                          "IMM_CHEAP_PX_MIN", "IMM_CHEAP_MAX_SIZE", "IMM_CHEAP_MAX_USD",
                          "IMM_CA_CHEAP_TRIAL", "IMM_CA_TRIAL_MAX_USD",
                          "IMM_LS_TRIAL", "IMM_LS_TRIAL_MAX_USD",
                          "IMM_CRYPTO_EVENT_FAIR", "IMM_ENS_EVENTS", "IMM_LADDER_MODE",
                          "IMM_ATREF_COUNT_TOL", "IMM_ORDER_REFRESH_SECS",
                          "IMM_MARKET_USD_CAP", "IMM_MARKET_USD_CAP_SERIES",
                          "IMM_MARKET_USD_CAP_NEAR_SERIES"})

    def test_the_market_dollar_cap(self):
        """DOLLAR BASIS restates market_usd_cap, market_usd_cap_now and pvd_usd_max"""
        for s in ('MARKET_USD_CAP = max(0.0, _env_float("IMM_MARKET_USD_CAP", 2500.0))',
                  '    "IMM_MARKET_USD_CAP_SERIES",',
                  '    "IMM_MARKET_USD_CAP_NEAR_SERIES",',
                  'top = max(top, MARKET_USD_CAP_NEAR_SERIES.get((ticker or "").split("-")[0].upper(), 0.0))',
                  'return MARKET_USD_CAP_SERIES.get((ticker or "").split("-")[0].upper(), MARKET_USD_CAP)',
                  'stepped = (PVD_MARKETS.get(ticker) or {}).get("usd_max") or 0.0',
                  'return min(top, max(MARKET_USD_CAP, float(stepped)))',
                  'v = float(v["usd"] if isinstance(v, dict) else v)',
                  'return v if 0 < v <= 10000 else None',
                  'long_left = int(math.floor(held + 1e-9)) if held >= 1 else 0',
                  'short_left = int(math.floor(-held + 1e-9)) if held <= -1 else 0',
                  'add = {i: max(0, int(quotes[i].count) - free[i]) * unit[i] for i in idx}',
                  'if total <= cap + 1e-9:',
                  'return (px if q.book_side == "bid" else 100.0 - px) / 100.0'):
            self.has(s)
        # the running bot's record carries both (the audit's first source)
        self.assertRegex(self.src, r'"MARKET_USD_CAP",')
        self.assertRegex(self.src, r'"MARKET_USD_CAP_SERIES",')
        self.assertRegex(self.src, r'"MARKET_USD_CAP_NEAR_SERIES",')

    def test_exchange_status_reading(self):
        """EXCHANGE CLOSED restates incentive_mm.exchange_status_paused"""
        self.has("def exchange_status_paused(js) -> Optional[Set[int]]:")
        self.has('if not isinstance(js, dict) or "trading_active" not in js:')
        self.has('if js.get("trading_active") is False or js.get("exchange_active") is False:')
        self.has('for s in js.get("exchange_index_statuses") or []:')
        self.has('if s.get("trading_active") is False or s.get("exchange_active") is False:')
        self.has('out.add(int(s["exchange_index"]))')

    def test_names_and_files(self):
        self.has('CLIENT_ORDER_PREFIX = "imm"')
        self.has('_CRYPTO_ASSETS = ("SOL", "ETH", "BTC", "XRP", "ZEC", "HYPE", "DOGE", "BNB")')
        self.has('_CRYPTO_EVENT_RE = re.compile(r"^KX(" + "|".join(_CRYPTO_ASSETS) + r")EVENT$")')
        self.has('PVD_FILE = "post_vote_dead_books.json"')
        self.has('CHEAP_FILE = "cheap_side_books.json"')
        self.has('CA_TRIAL_FILE = "ca_cheap_trial.json"')
        self.has('LS_TRIAL_FILE = "longshot_trial.json"')
        # each trial's list loads after the ones before it, and a ticker on an earlier
        # list keeps that entry
        self.has('ls_trial = load_cheap_entries(lmtime, trial="ls")')
        for n in ("HALT", "UNWIND_ONLY", "UNWIND_ONLY_EXCEPT_WAVES", "UNWIND_ONLY_WAVES"):
            self.has(f'os.path.join(STATUS_DIR, "{n}")')
        self.has('os.path.join(STATUS_DIR, "market_stop.json")')
        self.has('os.path.join(STATUS_DIR, "crypto_event_stop.json")')
        # the primary's default; a mirror instance adds "-<letter>" (THE MIRROR, 2026-12-05,
        # MIRROR_RUNBOOK.md) -- this audit reads the primary's dir and account only
        self.has(r'"IMM_STATUS_DIR", r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm"')
        self.has('+ ("" if INSTANCE == imm_sibling.PRIMARY else f"-{INSTANCE}"))')

    def test_rules_restated(self):
        for s in (
                # the list loader: sizes, OFF sides, no limits, the cap
                'size = max(1, int(raw.get("size") or PVD_SIZE))',
                'bsize = max(1, int(raw.get("bid_size") or size))',
                '_zero = _v is not None and _v != "" and int(_v) <= 0',
                'off = ["bid", "ask"]          # whatever its sizes and PVD_ZERO_OFF say',
                'max_pos = float(raw.get("max_position") or PVD_MAX_POSITION * max(size, bsize, asize) / PVD_SIZE)',
                'if stop is None or series_of(t) in ENS_SERIES:',
                'fresh.setdefault(t, e)',
                # the position room of a listed market
                '_pv_k = pvd["max_pos"] / max(pvd["size"], pvd.get("bsize", 0), pvd.get("asize", 0), 1)',
                'pos_room_buy = min(pos_room_buy, max(0.0, pvd.get("bsize", pvd["size"]) * _pv_k - cap_pos))',
                'pos_room_sell = min(pos_room_sell, max(0.0, pvd.get("asize", pvd["size"]) * _pv_k + cap_pos))',
                # an OFF side rests only the close
                'b = int(-pos) if pos <= -1 else 0',
                'a = int(pos) if pos >= 1 else 0',
                # the switches
                'n = self.cancel_all_bot_orders()',
                'self._unwind_only and not (self._unwind_waves and listed))',
                'return wa is not None and float(wa) > float(self._unwind_waves_only_since or 0.0)',
                'covered = UNWIND_WAVES_HELD and wave_over_unwind_line(_p, self.pnl.avg.get(t))',
                'if avg is None or not 0.0 < float(avg) < 100.0:',
                'c = float(avg) if pos > 0 else 100.0 - float(avg)',
                'return usd > WAVE_UNWIND_MIN_USD + 1e-9',
                'return abs(float(pos)) >= WAVE_UNWIND_MIN_CONTRACTS',
                '"WAVE_UNWIND_MIN_USD",',                  # the running bot's record carries it
                # a list stop caps every listed market's cutoff, passed or not
                '_pvd = (PVD_MARKETS.get((market or {}).get("ticker") or "")',
                'cutoff = min(cutoff, _pvd["stop"])',
                # hand stops: nothing at all
                'if market_stopped(meta.ticker, now_ts):',
                'self.cancel_market_orders(t, resting)',
                # cheap-side books: the bounds, and a whole-cent px up inside its cent on a
                # sub-penny book, keeping the entry's dollars
                'or not 1 <= size <= CHEAP_MAX_SIZE or size * px / 100.0 > CHEAP_MAX_USD + 1e-9:',
                'hi = float(p) + 1.0 if limit is None else min(float(p) + 1.0, float(limit))',
                'n = int(max(0.0, min(float(n), math.floor(size * px / jp + 1e-9) - max(0.0, held))))',
                # the kept-rung band: a resting rung within ATREF_COUNT_TOL of what is wanted
                # stays until its TTL refresh
                'tol = max(1.0, ATREF_COUNT_TOL_FRAC * q.count)',
                'return abs(remaining - q.count) <= max(1.0, ATREF_COUNT_TOL_FRAC * q.count)',
                'stale = age > order_refresh_secs(oid) or ('):
            self.has(s)

    def test_candidate_unwind(self):
        """THE CANDIDATE UNWIND restates _waves_switch_covers' long, person_key_of and the mark"""
        for s in ('exempt = "candidate unwind" if _p >= 1 and self._person_unwinding(t) else None',
                  'return covered and exempt is None',
                  'CORR_STATUS_FILE = "corr_groups.json"',
                  'CORR_STATUS_SECS = 300.0',
                  '"generated_at": datetime.fromtimestamp(now_ts, timezone.utc).isoformat(),',
                  'if k in self._person_unwind and PERSON_UNWIND_MODE == "on":\n'
                  '                groups[k]["unwinding"] = True',
                  'or g["net"] > -1.0:',
                  'return ((f"person:20{p[2]}:{p[3]}", 1),)',
                  'return ((f"person:20{m.group(1)}:{p[2]}", 1),)'):
            self.has(s)
        m = re.search(r"^_CORR_PERSON = frozenset\(\{(.*?)\}\)", self.src, re.M | re.S)
        self.assertEqual(set(re.findall(r'"(\w+)"', m.group(1))), set(A.PERSON_SERIES))

    def test_the_pinned_rule_code(self):
        """THE BOT'S OWN REASON: the bot's code behind a pinned rule moved. Re-read it against
        this audit (a new exemption records itself with _limit_exempt; one the audit should test
        itself goes in evaluate() and AUDIT_JUDGED), then set the new print in BOT_RULE_CODE."""
        for rule, pins in A.BOT_RULE_CODE.items():
            self.assertIn(rule, A.RULES)
            for name, was in pins.items():
                self.assertEqual(A.bot_code_print(self.src, name), was, f"{rule}: {name}")
        self.has('LIMIT_EXEMPT_FILE = "limit_exemptions.json"')
        self.assertLess(float(re.search(r"^LIMIT_EXEMPT_SECS = ([0-9.]+)", self.src, re.M).group(1)),
                        A.BOT_EXEMPT_MAX_S / 3)
        named = set(re.findall(r'exempt = "([^"]+)" if', self.src))
        self.assertTrue(A.AUDIT_JUDGED <= named, named)

    def test_entry_size_stamps(self):
        """WRITE RACE reads the stamps the wave tuner writes when it changes an entry's sizes
        (pvd_wave_tune.py, not the bot). A failure here means the tuner moved: re-read how it
        stamps a size write and update STAMP_DICTS / STAMP_STRS / PRE_DICTS."""
        p = os.path.join(HERE, "pvd_wave_tune.py")
        if not os.path.exists(p):
            self.skipTest("pvd_wave_tune.py not beside the test")
        with open(p, encoding="utf-8") as fh:
            tune = fh.read()
        for s in ('stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")',
                  'e["scaled"] = f"{stamp}: sizes x',
                  'e["scaled_at"] = stamp',
                  'e["bank"] = (f"{stamp}: banked $',
                  'e["cheap"] = (f"{stamp}: touch ',
                  'e["pinned"] = (f"{stamp}',
                  'e["unpinned"] = f"{stamp}',
                  'e["tpause"] = {"mode": want, "since": stamp',
                  'rec_ = {"period": pk_, "since": since_}',
                  'rec_.update({"pre": pre_, "set": set_, "usd": round(usd_, 2),',
                  '"why": (f"{stamp}: "',
                  'e["usd_cap"] = {"period": pk_, "since": since_, "released": stamp,',
                  'rec_ = {"period": pk_, "since": stamp, "first": first_, "reads": reads_,'):
            self.assertIn(s, tune, f"the wave tuner no longer says: {s}")
        self.assertEqual((A.STAMP_DICTS, A.STAMP_STRS, A.PRE_DICTS),
                         (("usd_cap", "pace_off", "tpause"),
                          ("bank", "cheap", "scaled", "scaled_at", "pinned", "unpinned"),
                          ("usd_cap", "pace_off")))

    def test_wave_unwind_full_size(self):
        # what a listed market's reducing side may rest: pvd_side_sizes (flip_through: + the
        # position; flip_to_flat: max(size, position)), and the placement backstop refuses
        # anything over that side's cap (raised to the position under an unwind)
        for s in ('"flip": bool(raw.get("flip_through")),',
                  '"to_flat": bool(raw.get("flip_to_flat")),',
                  'if entry.get("flip") and abs(pos) >= 1:',
                  'a = max(a, int(pos))',
                  'a += int(pos)',
                  'b += int(-pos)',
                  'side_cap = max(side_cap, abs(_up))',
                  'if have_side + q.count > side_cap + 0.01:'):
            self.has(s)
        # WAVE UNWIND AT FULL SIZE (2026-12-05): once the bot has it, the audit must read its
        # knob, and the rule must still be one order costing under the line, reaching only
        # a selected live wave market under the waves' own switch
        if "WAVE_UNWIND_FULL_" not in self.src:
            return
        self.assertIsNotNone(A.UNWIND_FULL_RE.search(self.src),
                             "the bot has WAVE UNWIND AT FULL SIZE but the audit can't read its knob")
        self.assertRegex(self.src, r'cost = px if (?:\w+\.book_side|red) == "bid" else 100\.0 - px')
        self.assertRegex(self.src, r'if not cost < float\(\w+\) - 1e-9:')
        self.has("def _wave_unwind_full_ok(self, t: str) -> bool:")
        self.has("if self._unwind_only and not self._unwind_waves:")


class TestRunRecord(unittest.TestCase):
    """THE RUN RECORD (review R-261206-03; Jack 2026-12-07: "do 3"): a start row as a run's
    first act and an end row as its last, in runs_<UTC day>.jsonl, so a gap in the day file
    says why -- no start (the task started nothing) or a start with no end (hung or killed)."""

    def setUp(self):
        self.sd = tempfile.mkdtemp(dir=_TMP)
        self.od = os.path.join(self.sd, "limits_audit")

    def rows(self, od=None):
        od = od or self.od
        out = []
        for n in sorted(os.listdir(od) if os.path.isdir(od) else []):
            if A.RUNS_FILE_RE.match(n):
                with open(os.path.join(od, n), encoding="utf-8") as fh:
                    out += [json.loads(x) for x in fh]
        return out

    def main(self, fake_run, *extra):
        old_run = A.run
        A.run = fake_run
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return A.main(["run", "--status-dir", self.sd, *extra])
        finally:
            A.run = old_run

    def test_a_start_row_first_and_an_end_row_last_with_the_exit(self):
        seen = []

        def check(args, **kw):
            seen.append([r["ev"] for r in self.rows()])        # written before the check runs
            return 1
        self.assertEqual(self.main(check), 1)
        self.assertEqual(seen, [["start"]])
        start, end = self.rows()
        self.assertEqual((start["ev"], end["ev"]), ("start", "end"))
        self.assertEqual((start["pid"], end["pid"]), (os.getpid(), os.getpid()))
        self.assertEqual(end["exit"], 1)
        self.assertGreaterEqual(end["secs"], 0.0)
        self.assertNotIn("exit", start)
        for r in (start, end):
            self.assertRegex(r["at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
            self.assertIn("avail_mb", r)
            self.assertTrue(r["avail_mb"] is None or (isinstance(r["avail_mb"], int) and r["avail_mb"] > 0),
                            r["avail_mb"])
        self.assertEqual([n for n in os.listdir(self.od) if A.RUNS_FILE_RE.match(n)],
                         [f"runs_{A.utc_now().date().isoformat()}.jsonl"])     # the UTC day's file

    def test_a_crash_still_ends_with_its_exit_code(self):
        def boom(args, **kw):
            raise RuntimeError("a bug in the audit")
        self.assertEqual(self.main(boom), 3)
        self.assertEqual([(r["ev"], r.get("exit")) for r in self.rows()], [("start", None), ("end", 3)])

    def test_out_dir_and_only_the_run_command(self):
        od = tempfile.mkdtemp(dir=_TMP)
        self.assertEqual(self.main(lambda args, **kw: 0, "--out-dir", od), 0)
        self.assertEqual([r["ev"] for r in self.rows(od)], ["start", "end"])
        self.assertEqual(self.rows(), [])                        # nothing in the default dir
        with contextlib.redirect_stdout(io.StringIO()):
            A.main(["status", "--out-dir", od])
            A.main(["prune", "--status-dir", od, "--out-dir", od, "--dry-run"])
        self.assertEqual(len(self.rows(od)), 2)                  # status and prune record no run

    def test_the_record_never_costs_the_run_or_its_exit(self):
        with mock.patch.object(A, "_append_jsonl", side_effect=OSError("disk gone")):
            self.assertEqual(self.main(lambda args, **kw: 0), 0)
            self.assertEqual(self.main(lambda args, **kw: 3), 3)
        with mock.patch.object(A, "avail_mb", side_effect=RuntimeError("no")):
            self.assertEqual(self.main(lambda args, **kw: 0), 0)
        self.assertEqual(self.rows(), [])

    def test_free_memory_reads_on_this_box(self):
        mb = A.avail_mb()
        if sys.platform == "win32":
            self.assertIsInstance(mb, int)
            self.assertGreater(mb, 0)
        else:
            self.assertIsNone(mb)

    def test_the_prune_takes_old_run_records_and_says_what_they_held(self):
        od = tempfile.mkdtemp(dir=_TMP)
        now = datetime(2026, 12, 6, 0, 2, tzinfo=timezone.utc)
        rows = [{"ev": "start", "at": "2026-10-05T00:02:00Z"}, {"ev": "end", "at": "2026-10-05T00:02:31Z"},
                {"ev": "start", "at": "2026-10-05T00:07:00Z"}]
        for name in ("runs_2026-10-05.jsonl", "runs_2026-12-05.jsonl", "runs_notes.txt"):
            with open(os.path.join(od, name), "w", encoding="utf-8") as fh:
                fh.write("".join(json.dumps(r) + "\n" for r in rows))
        r = A.prune(od, 60, now)
        self.assertEqual(r["deleted"], ["runs_2026-10-05.jsonl"])
        self.assertEqual(sorted(os.listdir(od)), sorted(["runs_2026-12-05.jsonl", "runs_notes.txt",
                                                         A.PRUNED_LOG, A.PRUNE_LAST]))
        with open(os.path.join(od, A.PRUNED_LOG), encoding="utf-8") as fh:
            (line,) = [json.loads(x) for x in fh]
        self.assertEqual((line["file"], line["action"], line["rows"], line["starts"], line["ends"],
                          line["first"], line["last"]),
                         ("runs_2026-10-05.jsonl", "delete", 3, 2, 1, "2026-10-05T00:02:00Z",
                          "2026-10-05T00:07:00Z"))
        self.assertEqual(len(line["sha1"]), 40)


if __name__ == "__main__":
    unittest.main()
