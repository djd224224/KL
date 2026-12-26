"""Tests for send_mlb_nights_report.py -- the numbers, on a synthetic
STATUS_DIR (fills, cycle log, guard sink, selection snapshot, run config, bot
state), marks and reward programs handed in. No network: the Kalshi reads are
stubbed in every test."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from collections import Counter
from datetime import date, datetime, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import send_mlb_nights_report as mr

HEAD = ("ts,ticker,ext_bid,ext_ask,yes_depth,no_depth,target,est_frac,qual_sides,acct_pos,"
        "own_pos,pool_per_day,quoted,own_bid_ct,own_ask_ct,own_bid_top,own_ask_top,own_pad_bid_ct,"
        "own_pad_ask_ct,want_bid_ct,want_ask_ct,want_pad_ct,hour_mult,rung_lo,room_buy,room_sell,"
        "vol24h,discount,is_scan,is_sticky,reduce_only,fast,run_id,config_hash")
A = "KXMLBNEXTTEAM-26GSPRINGER4-TOR"
B = "KXMLBNEXTTEAM-26MKING34-NYM"
OTHER = "KXGTEMP-27-T1.5"
NEW = "KXNEWONE"
N1 = "KXNEWONE-26NOV28-T1"
N2 = "KXNEWONE-26NOV28-T2"
A2 = "KXMLBNEXTTEAM-26PALONSO25-NYM"
A3 = "KXMLBNEXTTEAM-26PALONSO25-BOS"


def crow(ts, t, bid, ask, frac, pool, bct=60, act=60):
    cols = [ts, t, str(bid), str(ask), "1000", "1000", "1000", str(frac), "2", "0", "0",
            str(pool), "1", str(bct), str(act)] + ["0"] * 17 + ["run1", "cfg1"]
    return ",".join(cols)


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


def fill(ts, fid, t, series, side, action, n, px, obs):
    return {"ts": ts.timestamp(), "fill_id": fid, "ticker": t, "series": series, "side": side,
            "action": action, "count": float(n), "yes_price_cents": float(px), "is_taker": False,
            "our_book_side": obs}


def cfg_row(ts, run_id, members, enable=True, until="2026-12-03 05:00:00+00:00"):
    c = {"IMM_SCAN_TOP_N": "0"}
    if members is not None:
        c.update({"code:ASTEST_MLB_SERIES": "frozenset({" + ", ".join(f"'{m}'" for m in members) + "})",
                  "code:ASTEST_MLB_ENABLE": enable, "code:ASTEST_MLB_UNTIL": until,
                  "code:ASTEST_MLB_WINDOW_ET": "('00:00', '07:00')"})
    return json.dumps({"ts": ts, "run_id": run_id, "git_sha": "x", "config": c})


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mlbn_")
        for p in (mock.patch.object(mr, "STATUS_DIR", self.tmp),
                  mock.patch.object(mr, "OUT_DIR", os.path.join(self.tmp, "mlb_nights")),
                  # never the network: the API reads are stubbed (a test may hand its own in)
                  mock.patch.object(mr, "fetch_marks", lambda ts: {}),
                  mock.patch.object(mr, "fetch_programs", lambda ts, now: {}),
                  mock.patch.object(mr, "fetch_series_programs", lambda s, now: {})):
            p.start()
            self.addCleanup(p.stop)

    def write(self, name, lines):
        with open(os.path.join(self.tmp, name), "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")


class TestMlbNightsReport(_Base):
    """The one-series report (no run config: the KXMLBNEXTTEAM fallback)."""
    DAY = date(2026, 11, 27)                     # EST: the night is 05:00-12:00Z

    def setUp(self):
        super().setUp()
        # cycles 30 s apart from 05:00:00Z; a 20-minute outage at 06:00 (capped
        # at 900 s); a cycle after the window (12:30Z) and one before (04:30Z)
        rows = [HEAD]
        stamps = ["2026-11-27T04:30:00Z", "2026-11-27T05:00:00Z", "2026-11-27T05:00:30Z",
                  "2026-11-27T05:01:00Z", "2026-11-27T05:21:00Z", "2026-11-27T12:30:00Z"]
        for s in stamps:
            rows.append(crow(s, OTHER, 40, 44, 0.5, 100.0))          # other series: ts only
            if s in ("2026-11-27T05:00:30Z", "2026-11-27T05:01:00Z", "2026-11-27T05:21:00Z"):
                rows.append(crow(s, A, 10, 14, 0.10, 400.0))
            if s == "2026-11-27T05:01:00Z":
                rows.append(crow(s, B, 40, 50, 0.05, 300.0))
        self.write("cycle_log_2026-11-27.csv", rows)
        fills = [
            # bought 60 YES at 12c on A in the window (05:10Z)
            fill(utc(2026, 11, 27, 5, 10), "f1", A, "KXMLBNEXTTEAM", "yes", "buy", 60, 12, "bid"),
            # the same fill twice (the WS feed and the poll)
            fill(utc(2026, 11, 27, 5, 10), "f1", A, "KXMLBNEXTTEAM", "yes", "buy", 60, 12, "bid"),
            # sold 20 YES at 48c on B (06:30Z)
            fill(utc(2026, 11, 27, 6, 30), "f2", B, "KXMLBNEXTTEAM", "no", "buy", 20, 48, "ask"),
            # after the window and another series: never in the night
            fill(utc(2026, 11, 27, 13, 0), "f3", A, "KXMLBNEXTTEAM", "yes", "buy", 5, 11, "bid"),
            fill(utc(2026, 11, 27, 5, 30), "f4", OTHER, "KXGTEMP", "yes", "buy", 9, 40, "bid")]
        self.write("fills_2026-11-27.jsonl", [json.dumps(f) for f in fills])
        guards = [{"ts": "2026-11-27T05:10:02+00:00", "kind": "enter", "ticker": A,
                   "guard": "astest_fill_pause"},
                  {"ts": "2026-11-27T05:10:02+00:00", "kind": "exit", "ticker": A,
                   "guard": "astest_fill_pause"},
                  {"ts": "2026-11-27T12:01:00+00:00", "kind": "enter", "ticker": A,
                   "guard": "astest_window"}]
        self.write("guard_skips_2026-11-27.jsonl", [json.dumps(g) for g in guards])
        self.marks = {A: {"bid": 20.0, "ask": 30.0, "last": 25.0, "status": "active", "result": ""},
                      B: {"bid": 40.0, "ask": 50.0, "last": 44.0, "status": "active", "result": ""}}
        self.now = utc(2026, 11, 27, 12, 15)                         # 07:15 ET

    def test_with_no_run_config_the_end_is_the_codes_default(self):
        self.assertEqual(mr.pilot_end(utc(2026, 12, 1, 12, 15)), (mr.PILOT_END, "the code's default"))

    def test_the_night_is_00_to_07_et(self):
        self.assertEqual(mr.night_bounds(self.DAY), (utc(2026, 11, 27, 5, 0), utc(2026, 11, 27, 12, 0)))
        self.assertEqual(mr.night_bounds(self.DAY, ("00:00", "24:00")),
                         (utc(2026, 11, 27, 5, 0), utc(2026, 11, 28, 5, 0)))

    def test_rewards_are_the_reconcilers_accrual_for_the_window(self):
        cyc = mr.scan_cycles("KXMLBNEXTTEAM", *mr.night_bounds(self.DAY), today=date(2026, 11, 28))
        # A: 05:00:30 (30 s), 05:01:00 (30 s), 05:21:00 (20 min -> capped 900 s)
        exp_a = 0.10 * 400.0 * (30 + 30 + 900) / 86400.0
        exp_b = 0.05 * 300.0 * 30 / 86400.0
        self.assertAlmostEqual(cyc[A]["est"], exp_a, places=9)
        self.assertAlmostEqual(cyc[B]["est"], exp_b, places=9)
        self.assertEqual(cyc[A]["cycles"], 3)
        self.assertEqual((cyc[A]["first_mid"], cyc[A]["last_mid"]), (12.0, 12.0))
        self.assertNotIn(OTHER, cyc)
        # cached for a finished day: the same answer from the cache, no rescan
        cpath = os.path.join(mr.OUT_DIR, "cycle_cache.json")
        self.assertTrue(os.path.exists(cpath))
        with mock.patch.object(mr, "_scan_day", side_effect=AssertionError("rescanned")):
            again = mr.scan_cycles("KXMLBNEXTTEAM", *mr.night_bounds(self.DAY), today=date(2026, 11, 28))
        self.assertAlmostEqual(again[A]["est"], exp_a, places=9)
        # another series on the same day joins the day's entry; MLB's stays
        oth = mr.scan_cycles("KXGTEMP", *mr.night_bounds(self.DAY), today=date(2026, 11, 28))
        self.assertIn(OTHER, oth)
        with open(cpath, encoding="utf-8") as fh:
            self.assertEqual(set(json.load(fh)["2026-11-27"]["series"]), {"KXMLBNEXTTEAM", "KXGTEMP"})
        # the running day is never cached
        mr.scan_cycles("KXMLBNEXTTEAM", *mr.night_bounds(self.DAY), today=date(2026, 11, 27))
        with open(cpath, encoding="utf-8") as fh:
            self.assertEqual(list(json.load(fh)), ["2026-11-27"])

    def test_trading_is_every_fill_marked_to_the_last_trade(self):
        subject, page, text, ctx = mr.build(self.DAY, self.now, marks=self.marks)
        n = ctx["night"]
        self.assertEqual(len(n["fills"]), 2)                         # f1 once, f2; not f3/f4
        exp = 60 * (25 - 12) / 100.0 + (-1) * 20 * (44 - 48) / 100.0   # +7.80 +0.80
        self.assertAlmostEqual(n["pnl"], exp, places=9)
        self.assertEqual((n["bought"], n["sold"]), (60.0, 20.0))
        self.assertAlmostEqual(n["net"], n["rew"] + n["pnl"], places=9)
        # since start also holds the 13:00Z fill (to the run's now: it is later)
        later = mr.build(self.DAY, utc(2026, 11, 27, 13, 30), marks=self.marks)[3]
        self.assertEqual(len(later["since"]["fills"]), 3)
        pos = {p["ticker"]: p for p in later["since"]["positions"]}
        self.assertEqual(pos[A]["net"], 65.0)
        self.assertAlmostEqual(pos[A]["avg"], (60 * 12 + 5 * 11) / 65.0, places=9)
        self.assertEqual(pos[B]["net"], -20.0)
        # a settled market marks at 100/0
        settled = dict(self.marks, **{A: {"bid": None, "ask": None, "last": 99.0, "status": "finalized",
                                          "result": "yes"}})
        s = mr.build(self.DAY, self.now, marks=settled)[3]["night"]
        self.assertAlmostEqual(s["pnl"], 60 * (100 - 12) / 100.0 + 0.80, places=9)
        self.assertIn("Nights pilot, Fri Nov 27:", subject)
        self.assertIn("2 fills", subject)
        self.assertIn("1 of 1 series quoted", subject)
        self.assertIn("GSPRINGER to TOR", page)
        self.assertEqual(ctx["source"], "no run config found: KXMLBNEXTTEAM only")
        stops = page.split("Stops this night")[1]
        self.assertIn("fill pause (event aside 15 min)", stops)       # the stop that fired
        self.assertNotIn("astest_window", stops)                     # the window itself is no stop
        self.assertTrue(all(ord(c) < 128 for c in subject + page + text))   # the task console is cp1252

    def test_status_stop_file_halt_and_the_end(self):
        self.assertEqual(mr.build(self.DAY, self.now, marks=self.marks)[3]["status"], "ON")
        with open(os.path.join(self.tmp, "imm_state.json"), "w", encoding="utf-8") as fh:
            json.dump({"twk_halt_day": {"ASTEST:MLB": "2026-11-27"}}, fh)
        self.assertIn("HALTED 2026-11-27", mr.build(self.DAY, self.now, marks=self.marks)[3]["status"])
        open(os.path.join(self.tmp, mr.STOP_FILE), "w").close()
        self.assertEqual(mr.build(self.DAY, self.now, marks=self.marks)[3]["status"], "STOPPED (stop file)")
        os.remove(os.path.join(self.tmp, mr.STOP_FILE))
        os.remove(os.path.join(self.tmp, "imm_state.json"))
        end = mr.build(date(2026, 12, 3), utc(2026, 12, 3, 12, 15), marks=self.marks)[3]
        self.assertEqual(end["status"], "ENDED")
        self.assertEqual((end["nights_done"], end["nights_left"]), (6, 0))
        self.assertEqual(end["members_tonight"], [])                 # 12/03's window opens at the end
        first = mr.build(self.DAY, self.now, marks=self.marks)[3]
        self.assertEqual((first["nights_done"], first["nights_left"]), (1, 5))

    def test_an_empty_night_and_one_email_a_day(self):
        subject, page, text, ctx = mr.build(date(2026, 11, 28), utc(2026, 11, 28, 12, 15), marks={})
        self.assertEqual(ctx["night"]["fills"], [])
        self.assertIn("No fills this night.", page)
        self.assertIn("0 fills", subject)
        sent = []
        with mock.patch.object(mr, "send", lambda s, p, t: sent.append(s) or True):
            self.assertEqual(mr.main(["--day", "2026-11-27"]), 0)
            self.assertEqual(mr.main(["--day", "2026-11-27"]), 0)       # the marker: no resend
            self.assertEqual(len(sent), 1)
            self.assertEqual(mr.main(["--day", "2026-11-27", "--force"]), 0)
            self.assertEqual(len(sent), 2)
            self.assertEqual(mr.main(["--day", "2026-11-27", "--dry"]), 0)
            self.assertEqual(len(sent), 2)
            self.assertEqual(mr.main(["--day", "2026-11-27", "--test"]), 0)
            self.assertTrue(sent[-1].startswith("[TEST] "))
            # a check on named series sends but never writes the day's marker
            self.assertEqual(mr.main(["--day", "2026-11-30", "--series", "KXGTEMP"]), 0)
            self.assertFalse(os.path.exists(os.path.join(mr.OUT_DIR, "sent_2026-11-30.marker")))
            self.assertTrue(os.path.exists(os.path.join(mr.OUT_DIR, "report_2026-11-30_KXGTEMP.html")))
        with mock.patch.object(mr, "send", lambda s, p, t: False):
            self.assertEqual(mr.main(["--day", "2026-11-29"]), 1)       # a failed send: rc 1
            self.assertFalse(os.path.exists(os.path.join(mr.OUT_DIR, "sent_2026-11-29.marker")))

    def records(self):
        p = os.path.join(mr.OUT_DIR, mr.RECORD)
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as fh:
            return [json.loads(x) for x in fh if x.strip()]

    def test_a_real_send_records_its_night_and_only_a_real_send(self):
        # Jack 2026-12-08: "Yes, build it" -- the next email re-marks this night against what this one said
        sent = []
        with mock.patch.object(mr, "send", lambda s, p, t: sent.append(s) or True), \
                mock.patch.object(mr, "fetch_marks", lambda ts: self.marks):
            for argv in (["--dry"], ["--test"], ["--series", "KXMLBNEXTTEAM"]):
                self.assertEqual(mr.main(["--day", "2026-11-27"] + argv, now=self.now), 0)
            self.assertEqual(self.records(), [])                    # checks and tests never write it
            self.assertEqual(mr.main(["--day", "2026-11-27"], now=self.now), 0)
            self.assertEqual(mr.main(["--day", "2026-11-27", "--force", "--window", "00:00-06:00"], now=self.now), 0)
            recs = self.records()                                   # nor does a send on another window
            self.assertEqual(len(recs), 1)
            r = recs[0]
            self.assertEqual((r["night"], r["at"], r["pnl"]), ("2026-11-27", self.now.isoformat(), 8.6))
            self.assertAlmostEqual(r["net"], r["rew"] + r["pnl"], places=3)
            self.assertEqual(r["series"]["KXMLBNEXTTEAM"]["pnl"], 8.6)
            self.assertEqual([(f["key"], f["mark"], f["pnl"]) for f in r["fills"]],
                             [(f"{A}|00:10|12|60", 25.0, 7.8), (f"{B}|01:30|48|20", 44.0, 0.8)])
            # a forced resend later appends; the night's record stays the first (the email that went out)
            later = utc(2026, 11, 27, 18, 0)
            self.assertEqual(mr.main(["--day", "2026-11-27", "--force"], now=later), 0)
            self.assertEqual(len(self.records()), 2)
            self.assertEqual(mr.night_record(self.DAY)["at"], self.now.isoformat())
            self.assertIsNone(mr.night_record(date(2026, 11, 26)))

    def test_the_night_before_is_re_marked_against_its_own_email(self):
        with mock.patch.object(mr, "send", lambda s, p, t: True), \
                mock.patch.object(mr, "fetch_marks", lambda ts: self.marks):
            self.assertEqual(mr.main(["--day", "2026-11-27"], now=self.now), 0)   # said +8.60 of trading
        first = mr.build(self.DAY, self.now, marks=self.marks)
        self.assertIsNone(first[3]["prev"])                          # the first night has none before it
        self.assertNotIn("re-marked", first[0] + first[1])
        # by the next morning A settled NO (bought 60 at 12c) and B YES (sold 20 at 48c)
        marks = {A: {"bid": None, "ask": None, "last": 1.0, "status": "finalized", "result": "no"},
                 B: {"bid": None, "ask": None, "last": 99.0, "status": "finalized", "result": "yes"}}
        nxt = utc(2026, 11, 28, 12, 15)
        subject, page, text, ctx = mr.build(date(2026, 11, 28), nxt, marks=marks)
        p = ctx["prev"]
        self.assertEqual(p["day"], self.DAY)
        self.assertAlmostEqual(p["now"]["pnl"], -7.2 - 10.4, places=9)
        self.assertAlmostEqual(p["moved"], -17.6 - 8.6, places=9)
        self.assertAlmostEqual(p["now"]["rew"], ctx["since"]["rew"], places=9)   # its rewards are the window's
        self.assertEqual([(m["ticker"], m["then"], m["now"]) for m in p["movers"]], [(A, 25.0, 0.0), (B, 44.0, 100.0)])
        self.assertAlmostEqual(p["movers"][0]["moved"], -15.0, places=9)
        self.assertEqual([s for s, _ in p["past_bar"]], ["KXMLBNEXTTEAM"])   # -17.60 + its rewards < -15
        self.assertIn(f"Fri's night re-marked {mr.usd(p['now']['net'])}", subject)
        self.assertIn("Night of Fri Nov 27, re-marked now", page)
        sentence = mr.prev_sentence(p)
        self.assertIn(sentence.replace("'", "&#x27;"), page)
        self.assertIn(sentence, text)
        self.assertIn("Its own email (07:15 ET Nov 27) said", sentence)
        self.assertIn("(trading +$8.60 at its marks): its fills have moved -$26.20 since.", sentence)
        self.assertIn("Most: KXMLBNEXTTEAM GSPRINGER to TOR bought 60 at 12c, 25c then, 0c now (-$15.00)", sentence)
        self.assertIn("Past the -$15.00 night bar now: KXMLBNEXTTEAM", sentence)
        self.assertTrue(all(ord(c) < 128 for c in subject + page + text))   # the task console is cp1252
        # no record of the night before: said plainly, and the re-mark still shows
        os.remove(os.path.join(mr.OUT_DIR, mr.RECORD))
        p2 = mr.build(date(2026, 11, 28), nxt, marks=marks)[3]["prev"]
        self.assertIsNone(p2["moved"])
        self.assertEqual(p2["movers"], [])
        self.assertIn("is not on record", mr.prev_sentence(p2))
        # a quiet morning after: no member past the bar
        calm = mr.build(date(2026, 11, 28), nxt, marks=self.marks)[3]["prev"]
        self.assertEqual(calm["past_bar"], [])
        self.assertIn("No member is past the -$15.00 night bar now.", mr.prev_sentence(calm))


class TestNightFamily(_Base):
    """Every series in the family: members from the bot's run config, one
    cycle-log pass for all of them, each series from its own first night."""

    def setUp(self):
        super().setUp()
        # r0 predates the family; r1 (11/26) has MLB; r2 (11/27 19:56Z) adds
        # KXNEWONE; r3 (11/28 13:00Z) switches the family off
        self.write("config_history_2026-11-26.jsonl", [
            cfg_row("2026-11-26T04:45:14+00:00", "r0", None),
            cfg_row("2026-11-26T14:57:24+00:00", "r1", ["KXMLBNEXTTEAM"])])
        self.write("config_history_2026-11-27.jsonl", [
            cfg_row("2026-11-27T19:56:49+00:00", "r2", ["KXMLBNEXTTEAM", NEW])])
        self.write("config_history_2026-11-28.jsonl", [
            cfg_row("2026-11-28T13:00:00+00:00", "r3", ["KXMLBNEXTTEAM", NEW], enable=False)])
        # 11/27: MLB quoted; KXNEWONE quoted too, but before it joined
        self.write("cycle_log_2026-11-27.csv", [
            HEAD, crow("2026-11-27T05:00:00Z", OTHER, 40, 44, 0.5, 100.0),
            crow("2026-11-27T05:00:30Z", A, 10, 14, 0.10, 400.0),
            crow("2026-11-27T05:00:30Z", N1, 30, 40, 0.30, 500.0),
            crow("2026-11-27T05:01:00Z", A, 10, 14, 0.10, 400.0),
            crow("2026-11-27T05:01:30Z", OTHER, 40, 44, 0.5, 100.0)])
        # 11/28: both series in the window
        self.write("cycle_log_2026-11-28.csv", [
            HEAD, crow("2026-11-28T04:59:30Z", OTHER, 40, 44, 0.5, 100.0),
            crow("2026-11-28T05:00:00Z", OTHER, 40, 44, 0.5, 100.0),
            crow("2026-11-28T05:00:30Z", A2, 20, 30, 0.10, 400.0),
            crow("2026-11-28T05:00:30Z", N1, 30, 40, 0.20, 300.0),
            crow("2026-11-28T05:01:00Z", A2, 20, 30, 0.10, 400.0),
            crow("2026-11-28T05:01:00Z", N1, 30, 40, 0.20, 300.0),
            crow("2026-11-28T12:30:00Z", OTHER, 40, 44, 0.5, 100.0)])
        self.write("fills_2026-11-27.jsonl", [
            json.dumps(fill(utc(2026, 11, 27, 5, 10), "m1", A, "KXMLBNEXTTEAM", "yes", "buy", 60, 12, "bid")),
            json.dumps(fill(utc(2026, 11, 27, 6, 0), "x1", N1, NEW, "yes", "buy", 10, 35, "bid"))])
        self.write("fills_2026-11-28.jsonl", [
            json.dumps(fill(utc(2026, 11, 28, 5, 20), "n1", N1, NEW, "no", "buy", 60, 38, "ask"))])
        snap = []
        for ts in ("2026-11-28T05:10:00.100000+00:00", "2026-11-28T05:20:00.100000+00:00"):
            for t, dec in ((N1, "selected"), (N2, "payout_floor"), (A2, "selected"), (A3, "extreme_mid")):
                snap.append(json.dumps({"ts": ts, "ticker": t, "decision": dec, "est_frac": 0.1,
                                        "series": mr.series_of(t)}))
        snap.append(json.dumps({"ts": "2026-11-28T13:00:00.100000+00:00", "ticker": N2, "decision": "one_sided",
                                "series": NEW}))                  # after the window
        self.write("selection_snapshot_2026-11-28.jsonl", snap)
        self.marks = {A: {"bid": 20.0, "ask": 30.0, "last": 25.0, "status": "active", "result": ""},
                      A2: {"bid": 20.0, "ask": 30.0, "last": 25.0, "status": "active", "result": ""},
                      N1: {"bid": 30.0, "ask": 40.0, "last": 34.0, "status": "active", "result": ""}}
        self.programs = {A: (utc(2026, 11, 25, 5).timestamp(), utc(2026, 12, 3, 4, 59).timestamp()),
                         A2: (utc(2026, 11, 25, 5).timestamp(), utc(2026, 12, 3, 4, 59).timestamp()),
                         N1: (utc(2026, 11, 26, 17).timestamp(), utc(2026, 11, 29, 5).timestamp())}
        self.now = utc(2026, 11, 28, 12, 15)

    def test_the_emails_run_to_the_run_configs_end(self):
        # Jack 2026-11-30: "Yes, fix it here". The launcher moved the end to 12/31 (7ec0168), but the
        # send check read the code's 12/03 and the task ended 12/03 23:59: no email from 12/04
        sent = []
        with mock.patch.object(mr, "send", lambda s, p, t: sent.append(s) or True):
            # these runs end 12/03 05:00Z (00:00 ET): the 12/03 morning is the last report
            self.assertEqual(mr.main([], now=utc(2026, 12, 3, 12, 15)), 0)
            self.assertEqual(mr.main([], now=utc(2026, 12, 4, 12, 15)), 0)
            self.assertEqual(len(sent), 1)
            # the 11/30 run, with the launcher's 12/31
            self.write("config_history_2026-11-30.jsonl", [
                cfg_row("2026-11-30T14:48:00+00:00", "r4", ["KXMLBNEXTTEAM", NEW],
                        until="2026-12-31 05:00:00+00:00")])
            self.assertEqual(mr.pilot_end(utc(2026, 12, 5, 12, 15)),
                             (utc(2026, 12, 31, 5), "the bot's run config"))
            self.assertEqual(mr.main([], now=utc(2026, 12, 5, 12, 15)), 0)
            self.assertEqual(mr.main([], now=utc(2026, 12, 31, 12, 15)), 0)  # 07:15 ET the day it ends: the last
            self.assertEqual(mr.main([], now=utc(2027, 1, 1, 12, 15)), 0)    # the day after: nothing
            self.assertEqual(len(sent), 3)
        self.assertTrue(os.path.exists(os.path.join(mr.OUT_DIR, "sent_2026-12-05.marker")))
        self.assertTrue(os.path.exists(os.path.join(mr.OUT_DIR, "sent_2026-12-31.marker")))
        self.assertFalse(os.path.exists(os.path.join(mr.OUT_DIR, "sent_2027-01-01.marker")))
        # the email's body reads the same end
        self.assertEqual(mr.family(date(2026, 12, 5), utc(2026, 12, 5, 12, 15))["until"],
                         utc(2026, 12, 31, 5).timestamp())

    def test_members_come_from_the_run_config(self):
        fam = mr.family(date(2026, 11, 29), utc(2026, 11, 29, 12, 15))
        self.assertEqual(fam["source"], "the bot's run config")
        self.assertEqual(fam["members"][date(2026, 11, 27)], {"KXMLBNEXTTEAM"})      # r1
        self.assertEqual(fam["members"][date(2026, 11, 28)], {"KXMLBNEXTTEAM", NEW})  # r2
        self.assertEqual(fam["members"][date(2026, 11, 29)], set())                   # r3: off
        self.assertEqual(fam["first"], {"KXMLBNEXTTEAM": date(2026, 11, 27), NEW: date(2026, 11, 28)})
        self.assertEqual(fam["last"][NEW], date(2026, 11, 28))
        self.assertEqual(fam["window"], ("00:00", "07:00"))
        self.assertEqual(fam["until"], utc(2026, 12, 3, 5).timestamp())
        # a run's UNTIL ends membership from the first window opening at it
        runs = [{"ts": utc(2026, 11, 27).timestamp(), "members": frozenset({NEW}),
                 "until": utc(2026, 11, 29, 5).timestamp(), "window": None}]
        self.assertEqual(mr.night_members(runs, date(2026, 11, 28), ("00:00", "07:00")), {NEW})
        self.assertEqual(mr.night_members(runs, date(2026, 11, 29), ("00:00", "07:00")), set())
        # the repr and a comma list both parse
        self.assertEqual(mr._parse_members("frozenset({'KXA', 'KXB'})"), frozenset({"KXA", "KXB"}))
        self.assertEqual(mr._parse_members("frozenset()"), frozenset())
        self.assertEqual(mr._parse_members("KXA, KXB"), frozenset({"KXA", "KXB"}))
        self.assertIsNone(mr._parse_members(None))

    def test_every_series_from_its_own_first_night_in_one_pass(self):
        calls = []
        real = mr._scan_day

        def counted(path, series):
            calls.append((os.path.basename(path), sorted(mr._as_set(series))))
            return real(path, series)

        with mock.patch.object(mr, "_scan_day", counted):
            subject, page, text, ctx = mr.build(date(2026, 11, 28), self.now, marks=self.marks,
                                                programs=self.programs)
        # one scan per day file, every series that needs the day in it
        self.assertEqual(calls, [("cycle_log_2026-11-27.csv", ["KXMLBNEXTTEAM"]),
                                 ("cycle_log_2026-11-28.csv", ["KXMLBNEXTTEAM", NEW])])
        rows = {r["series"]: r for r in ctx["rows"]}
        self.assertEqual(ctx["members_tonight"], ["KXMLBNEXTTEAM", NEW])
        new = rows[NEW]
        self.assertEqual(new["first"], date(2026, 11, 28))
        # since start: only its own nights -- not the 11/27 fill or accrual
        self.assertEqual([f["ticker"] for f in new["since"]["fills"]], [N1])
        self.assertAlmostEqual(new["since"]["rew"], 0.20 * 300.0 * 60 / 86400.0, places=9)
        self.assertAlmostEqual(new["night"]["pnl"], -60 * (34 - 38) / 100.0, places=9)   # sold 38, now 34
        mlb = rows["KXMLBNEXTTEAM"]
        self.assertEqual(len(mlb["since"]["fills"]), 1)              # its 11/27 fill
        self.assertEqual(mlb["night"]["fills"], [])
        self.assertEqual(mlb["nights"], 2)
        # family totals are the series' sums
        self.assertAlmostEqual(ctx["night"]["net"], new["night"]["net"] + mlb["night"]["net"], places=9)
        self.assertAlmostEqual(ctx["since"]["net"], new["since"]["net"] + mlb["since"]["net"], places=9)
        self.assertEqual(ctx["series_quoted"], 2)
        # why markets sat out: the window's decisions only
        self.assertEqual((new["candidates"], dict(new["reasons"])), (2, {"payout_floor": 1}))
        self.assertEqual((mlb["candidates"], dict(mlb["reasons"])), (2, {"extreme_mid": 1}))
        self.assertIn("2 of 2 series quoted", subject)
        self.assertIn("By series", page)
        self.assertIn("from Nov 28", page)
        self.assertIn("sat out: under the $1 floor 1", page)
        self.assertIn(f"  {NEW}: 1 of 2 markets, 1 fills", text)
        self.assertTrue(all(ord(c) < 128 for c in subject + page + text))

    def test_a_series_out_of_the_family_keeps_its_since_start(self):
        ctx = mr.build(date(2026, 11, 29), utc(2026, 11, 29, 12, 15), marks=self.marks,
                       programs=self.programs)[3]
        self.assertEqual(ctx["members_tonight"], [])
        rows = {r["series"]: r for r in ctx["rows"]}
        self.assertFalse(rows[NEW]["member"])
        self.assertEqual(len(rows[NEW]["since"]["fills"]), 1)        # its night of 11/28
        self.assertIn("not in the family tonight", mr.build(
            date(2026, 11, 29), utc(2026, 11, 29, 12, 15), marks=self.marks, programs=self.programs)[1])

    def test_payout_floor_holds_each_market_period_against_one_dollar(self):
        w = ("00:00", "07:00")
        n27, n28 = date(2026, 11, 27), date(2026, 11, 28)
        p_long = (utc(2026, 11, 25, 5).timestamp(), utc(2026, 12, 3, 5).timestamp())
        p1 = (utc(2026, 11, 22, 5).timestamp(), utc(2026, 11, 28, 5).timestamp())   # ends as 11/28 opens
        p2 = (utc(2026, 11, 28, 5).timestamp(), utc(2026, 11, 29, 5).timestamp())
        reads = [(utc(2026, 11, 27, 12, 15).timestamp(), {"M-B": p1}),
                 (utc(2026, 11, 28, 12, 15).timestamp(), {"M-A": p_long, "M-B": p2, "M-C": p_long})]
        by_night = {"M-A": {n27: 0.6, n28: 0.6},          # one period, past $1
                    "M-B": {n27: 0.6, n28: 0.3},          # p1 closed under $1; p2 open, no nights left
                    "M-C": {n28: 0.4},                    # on pace: 4 more nights at 0.4
                    "M-D": {n28: 0.5}}                    # no read covers it
        fv = mr.floor_view(by_night, reads, n28, w, utc(2026, 12, 3, 5).timestamp(), utc(2026, 11, 28, 12, 15))
        self.assertEqual((fv["open"]["mkts"], fv["open"]["past"], fv["open"]["on_pace"]), (3, 1, 1))
        self.assertEqual((fv["closed"]["n"], fv["closed"]["past"]), (1, 0))
        self.assertAlmostEqual(fv["closed"]["under_usd"], 0.6, places=9)
        self.assertAlmostEqual(fv["unknown_usd"], 0.5, places=9)
        self.assertEqual(mr.nights_left_in(p2[1], utc(2026, 12, 3, 5).timestamp(), n28, w), 0)
        self.assertEqual(mr.nights_left_in(p_long[1], utc(2026, 12, 3, 5).timestamp(), n28, w), 4)
        # a night's period comes from the read made after it when one covers it
        self.assertEqual(mr.period_of("M-B", utc(2026, 11, 27, 5).timestamp(), reads), p1)
        cell = mr._floor_cell(fv)
        self.assertIn("1/3 past $1, 1 on pace", cell)
        self.assertIn("closed: 0/1 reached $1", cell)

    def test_a_period_under_the_one_cent_minimum_is_held_against_that(self):
        w = ("00:00", "07:00")
        n1, n6 = date(2027, 1, 1), date(2027, 1, 6)
        old = (utc(2026, 12, 30, 5).timestamp(), utc(2027, 1, 4, 5).timestamp())
        new = (utc(2027, 1, 5, 5).timestamp(), utc(2027, 1, 12, 5).timestamp())
        by_night = {"M-A": {n1: 0.3, n6: 0.3}}
        reads = [(utc(2027, 1, 1, 13).timestamp(), {"M-A": old}), (utc(2027, 1, 6, 13).timestamp(), {"M-A": new})]
        look = lambda: mr.floor_view(by_night, reads, n6, w, utc(2027, 1, 7, 5).timestamp(), utc(2027, 1, 6, 13))
        fv = look()
        self.assertEqual((fv["open"]["past"], fv["closed"]["past"]), (0, 0))
        self.assertIn("past $1", mr._floor_cell(fv))
        with mock.patch.object(mr.payout_floor, "_sw", mr.payout_floor.Switch(utc(2027, 1, 5, 5))):
            fv = look()
            self.assertEqual((fv["open"]["mkts"], fv["open"]["past"]), (1, 1))
            self.assertEqual((fv["closed"]["n"], fv["closed"]["past"]), (1, 0))      # its period had $1.00
            self.assertIn("1/1 past its minimum", mr._floor_cell(fv))

    def test_program_reads_are_kept_for_later_runs(self):
        self.assertEqual(mr.program_reads(self.now, None), [])
        mr.keep_programs(self.now, self.programs)
        reads = mr.program_reads(utc(2026, 11, 29, 12, 15), {N1: (1.0, 2.0)})
        self.assertEqual(len(reads), 2)
        self.assertEqual(reads[0][1][N1], self.programs[N1])
        self.assertEqual(reads[1][1][N1], (1.0, 2.0))
        # a run that reads them keeps them; a failed read keeps nothing
        with mock.patch.object(mr, "fetch_programs", lambda ts, now: dict(self.programs)):
            mr.build(date(2026, 11, 28), self.now, marks=self.marks)
        with mock.patch.object(mr, "fetch_programs", lambda ts, now: None):
            page = mr.build(date(2026, 11, 28), self.now, marks=self.marks)[1]
        with open(os.path.join(mr.OUT_DIR, "programs_seen.jsonl"), encoding="utf-8") as fh:
            self.assertEqual(len(fh.read().splitlines()), 2)
        self.assertIn("this run's program read failed", page)

    def test_selection_reads_only_the_window(self):
        sel = mr.load_selection({NEW}, *mr.night_bounds(date(2026, 11, 28)))
        self.assertEqual(sel[NEW][N2], Counter({"payout_floor": 2}))
        self.assertNotIn("KXMLBNEXTTEAM", sel)

    def test_each_member_shows_its_reward_program(self):
        # Jack 2026-12-08: "Yes, add it" -- a member with no program earns nothing, and the "sat
        # out" reasons cannot say why: a market with none never reaches the bot's selection
        seen = []
        live_end = utc(2026, 12, 3, 4, 59).timestamp()
        sp = {"KXMLBNEXTTEAM": {"live": 2, "live_lo": live_end, "live_hi": live_end, "next_n": 0,
                                "next_start": None, "last_end": None},
              NEW: {"live": 0, "live_lo": None, "live_hi": None, "next_n": 0, "next_start": None,
                    "last_end": utc(2026, 11, 28, 5).timestamp()}}
        with mock.patch.object(mr, "fetch_series_programs", lambda s, now: seen.append(sorted(s)) or sp):
            subject, page, text, ctx = mr.build(date(2026, 11, 28), self.now, marks=self.marks)
        self.assertEqual(seen, [["KXMLBNEXTTEAM", NEW]])          # tonight's members, one read a run
        rows = {r["series"]: r for r in ctx["rows"]}
        self.assertEqual(rows[NEW]["program"], sp[NEW])
        self.assertIs(ctx["series_programs"], sp)
        self.assertIn("reward program (Kalshi, now)", page)
        self.assertIn("live on 2 markets to Dec 2 23:59 ET", page)
        self.assertIn("<b>none since Nov 28 00:00 ET</b>", page)
        self.assertEqual(ctx["program_summary"],
                         "Reward programs on Kalshi now: 1 of 2 members has one live; 1 has none and none "
                         f"coming (none since Nov 28 00:00 ET: {NEW}). The bot quotes only markets with a "
                         "live program, so a member with none earns nothing until Kalshi lists a new one.")
        self.assertIn(ctx["program_summary"], page)
        self.assertIn(ctx["program_summary"], text)
        self.assertIn(f"  {NEW}: 1 of 2 markets, 1 fills", text)
        self.assertIn("; program: none since Nov 28 00:00 ET", text)
        self.assertIn("; program: live on 2 markets to Dec 2 23:59 ET", text)
        self.assertTrue(all(ord(c) < 128 for c in subject + page + text))

    def test_a_failed_members_read_says_not_read(self):
        with mock.patch.object(mr, "fetch_series_programs", lambda s, now: None):
            page, text = mr.build(date(2026, 11, 28), self.now, marks=self.marks)[1:3]
        self.assertIn("Reward programs: not read (kalshi_reads unavailable).", page)
        self.assertIn("; program: not read", text)

    def test_handed_programs_skip_the_members_read(self):
        with mock.patch.object(mr, "fetch_series_programs", side_effect=AssertionError("read")):
            _, page, text, ctx = mr.build(date(2026, 11, 28), self.now, marks=self.marks,
                                          programs=self.programs)
        self.assertIsNone(ctx["series_programs"])
        self.assertEqual(ctx["program_summary"], "")
        self.assertNotIn("program:", text)
        self.assertNotIn("Reward programs", page)


def prog(t, start, end, paid=False, kind="liquidity"):
    z = lambda d: d.isoformat().replace("+00:00", "Z")  # noqa: E731
    return {"market_ticker": t, "start_date": z(start), "end_date": z(end), "paid_out": paid,
            "incentive_type": kind}


class TestSeriesPrograms(unittest.TestCase):
    """Each member's programs from one per-series read (Jack 2026-12-08: "Yes, add it")."""
    NOW = utc(2026, 12, 8, 21)

    def test_view_sorts_live_coming_and_ended(self):
        ps = [prog("KXA-1", utc(2026, 12, 1, 5), utc(2026, 12, 13, 5)),
              prog("KXA-1", utc(2026, 12, 5, 5), utc(2026, 12, 15, 5)),     # overlapping: the later end
              prog("KXA-2", utc(2026, 12, 1, 5), utc(2026, 12, 10, 5)),
              prog("KXA-3", utc(2026, 12, 9, 5), utc(2026, 12, 12, 5)),     # not started
              prog("KXA-3", utc(2026, 12, 10, 5), utc(2026, 12, 12, 5)),
              prog("KXA-4", utc(2026, 11, 26, 5), utc(2026, 11, 29, 5)),    # ended
              prog("KXA-4", utc(2026, 11, 20, 5), utc(2026, 11, 23, 5)),
              prog("KXA-5", utc(2026, 12, 1, 5), utc(2026, 12, 13, 5), paid=True),   # paid out: not live
              prog("KXA-6", utc(2026, 12, 1, 5), utc(2026, 12, 13, 5), kind="volume"),
              prog("KXAB-1", utc(2026, 12, 1, 5), utc(2026, 12, 13, 5))]    # another series
        v = mr.series_program_view(ps, "KXA", self.NOW.timestamp())
        self.assertEqual(v, {"live": 2, "live_lo": utc(2026, 12, 10, 5).timestamp(),
                             "live_hi": utc(2026, 12, 15, 5).timestamp(), "next_n": 1,
                             "next_start": utc(2026, 12, 9, 5).timestamp(),
                             "last_end": utc(2026, 11, 29, 5).timestamp()})
        self.assertEqual(mr.program_words(v), "live on 2 markets to Dec 10 00:00 ET - Dec 15 00:00 ET; "
                                              "next on 1 market from Dec 9 00:00 ET")

    def test_words(self):
        e = utc(2026, 11, 29, 5).timestamp()
        one = utc(2026, 12, 13, 5).timestamp()
        self.assertEqual(mr.program_words(None), "not read")
        self.assertEqual(mr.program_words(mr.series_program_view([], "KXA", self.NOW.timestamp())),
                         "none on Kalshi")
        self.assertEqual(mr.program_words({"live": 0, "next_n": 0, "last_end": e}), "none since Nov 29 00:00 ET")
        self.assertEqual(mr.program_words({"live": 0, "next_n": 9, "next_start": utc(2026, 12, 9, 5).timestamp(),
                                           "last_end": e}),
                         "none live; next on 9 markets from Dec 9 00:00 ET (last ended Nov 29 00:00 ET)")
        self.assertEqual(mr.program_words({"live": 1, "live_lo": one, "live_hi": one, "next_n": 0}),
                         "live on 1 market to Dec 13 00:00 ET")

    def test_summary_groups_the_members_with_none(self):
        e1, e2 = utc(2026, 11, 29, 5).timestamp(), utc(2026, 12, 3, 5).timestamp()
        sp = {"KXL": {"live": 3, "live_lo": e2, "live_hi": e2, "next_n": 0},
              "KXN1": {"live": 0, "next_n": 0, "last_end": e2},
              "KXN2": {"live": 0, "next_n": 0, "last_end": e1},
              "KXN3": {"live": 0, "next_n": 0, "last_end": e1},
              "KXN4": {"live": 0, "next_n": 0, "last_end": None},
              "KXC": {"live": 0, "next_n": 2, "next_start": e2, "last_end": None}}
        self.assertEqual(
            mr.program_summary(["KXL", "KXN1", "KXN2", "KXN3", "KXN4", "KXC", "KXU"], sp),
            "Reward programs on Kalshi now: 1 of 7 members has one live; 1 has none live but one coming "
            "(KXC); 4 have none and none coming (none on Kalshi: KXN4; none since Nov 29 00:00 ET: KXN2, "
            "KXN3; none since Dec 3 00:00 ET: KXN1); 1 not read (KXU). The bot quotes only markets with a "
            "live program, so a member with none earns nothing until Kalshi lists a new one.")
        self.assertEqual(mr.program_summary([], sp), "")
        self.assertEqual(mr.program_summary(["KXL"], None), "Reward programs: not read (kalshi_reads unavailable).")
        self.assertEqual(mr.program_summary(["KXL"], sp), "Reward programs on Kalshi now: 1 of 1 members has one live.")

    def test_fetch_reads_each_series_and_leaves_out_a_failed_one(self):
        calls = []

        def fake(path, params=None, items_key="markets", **kw):
            calls.append((path, dict(params), items_key))
            if params["series_ticker"] == "KXBAD":
                raise RuntimeError("429")
            return [prog("KXA-1", utc(2026, 12, 1, 5), utc(2026, 12, 13, 5))]

        with mock.patch("kalshi_reads.kalshi_get_all", fake), contextlib.redirect_stdout(io.StringIO()) as out:
            got = mr.fetch_series_programs({"KXA", "KXBAD"}, self.NOW)
        self.assertEqual([c[1]["series_ticker"] for c in calls], ["KXA", "KXBAD"])
        self.assertEqual({c[0] for c in calls}, {"/incentive_programs"})
        self.assertEqual({c[2] for c in calls}, {"incentive_programs"})
        self.assertNotIn("status", calls[0][1])                     # every status, one read
        self.assertEqual(got["KXA"]["live"], 1)
        self.assertNotIn("KXBAD", got)                              # its cell says "not read"
        self.assertIn("KXBAD read failed", out.getvalue())
        self.assertEqual(mr.fetch_series_programs([], self.NOW), {})


class TestConsidered(_Base):
    """Considered for the family, not added (Jack 2026-11-30: "Nights pilot email should also
    share any events that were considered but not added, why they werent added, and their
    performance if they had been added"): the morning review's ideas scan, every night block."""
    DAY = date(2026, 11, 28)
    NOW = utc(2026, 11, 28, 12, 15)
    BAR = {"min_reward": 2.0, "min_contracts": 500, "fill_share": 0.3, "bot_worse_c": 2.0, "tape_days": 45}

    def block(self, series, passes=True, offered=False, **kw):
        b = {"series": series, "title": series.title(), "why_not_quoted": "not in allowlist", "passes": passes,
             "offered": offered, "bar": {"rewards": True, "quiet": True, "live": True, "data": True},
             "veto": None, "stop": None, "enroll_instead": False, "prize": 3.9, "trading": -0.1, "net": 3.8,
             "net_total": 11.4, "windows_left": 3, "jumps": {"in": 0.0, "rest": 6.0}, "contracts_day": 900.0,
             "own": None, "call": "WATCH"}
        b.update(kw)
        return b

    def scan(self, day="2026-11-27", generated="2026-11-28T09:35:00+00:00", **kw):
        d = os.path.join(self.tmp, "daily_review", day)
        os.makedirs(d, exist_ok=True)
        obj = {"day": day, "generated": generated, "bar": self.BAR}
        obj.update(kw)
        with open(os.path.join(d, "ideas.json"), "w", encoding="utf-8") as fh:
            json.dump(obj, fh)

    def test_the_intro_says_the_realisation_factor(self):
        # THE NIGHT REALISATION (2026-12-21): the table's rewards are after the scan's measured factor
        pool = {"pool_series": 158, "night_prize_ok": 2, "tested": 6, "untested": []}
        self.scan(night_blocks=[self.block("KXGOOD")], night_pool=pool)
        self.assertNotIn("the scan's figure x", mr.build(self.DAY, self.NOW, marks={})[1].replace("&#x27;", "'"))
        self.scan(night_blocks=[self.block("KXGOOD")], night_pool=pool,
                  bar=dict(self.BAR, night_realisation={"factor": 0.1927, "n": 24}))
        page = mr.build(self.DAY, self.NOW, marks={})[1].replace("&#x27;", "'")
        self.assertIn("A night's rewards here are the scan's figure x0.1927: what the first nights of 24 series "
                      "that joined the family earned against what their night block had said", page)
        self.scan(night_blocks=[self.block("KXGOOD")], night_pool=pool,
                  bar=dict(self.BAR, night_realisation={"factor": None, "n": 3, "why": "only 3"}))
        self.assertNotIn("the scan's figure x", mr.build(self.DAY, self.NOW, marks={})[1].replace("&#x27;", "'"))

    def test_every_series_with_why_and_a_modelled_night(self):
        rows = [self.block("KXGOOD", offered=True),
                self.block("KXTRUMPADMINLEAVE", offered=True),
                self.block("KXSOLO", offered=True),
                self.block("KXNOISY", passes=False, bar={"rewards": True, "quiet": False, "live": True, "data": True},
                           jumps={"in": 5.0, "rest": 5.0}, prize=4.0, trading=-1.0, net=3.0, net_total=9.0),
                self.block("KXCPICOREYOY", stop='Jack 2026-11-11: "stop quoting CPI" (4a2d4eb)'),
                self.block("KXLUV", veto="we quoted it 15 days (2026-07-28 to 2026-10-03): net -12.00",
                           own={"days": 15, "first": "2026-07-28", "last": "2026-10-03", "rew": 58.56,
                                "pnl": -70.56, "net": -12.0}),
                self.block("KXNIGHTREC", own={"days": 4, "first": "2026-11-01", "last": "2026-11-04",
                                              "rew": 9.0, "pnl": -2.0, "net": 7.0, "hours": "00-07 ET"},
                           own_all_day={"days": 20, "net": -50.0}),
                self.block("KXDAYONLY", own=None, own_all_day={"days": 6, "net": -8.0}),
                self.block("KXTINYNIGHT", passes=False, prize=0.8, net=0.7,
                           bar={"rewards": False, "quiet": True, "live": True, "data": False}, contracts_day=40.0),
                self.block("KXMLBNEXTTEAM")]                       # in the family tonight: left out
        self.scan(night_blocks=rows, night_pool={"pool_series": 158, "night_prize_ok": 10, "tested": 6,
                                                 "untested": ["KXWAITING"]})
        # the review's ledger: an idea offered for KXGOOD (its title names it), one answered no for the
        # admin-departure market (its title names no series: matched by its fingerprint), none for KXSOLO
        led = [{"op": "create", "id": "R-261127-09", "kind": "idea", "fingerprint": "idea-good-nights",
                "status": "proposed", "title": "Add KXGOOD to the overnight family", "day": "2026-11-27",
                "first_seen": "2026-11-27"},
               {"op": "create", "id": "R-261126-04", "kind": "idea", "fingerprint": "idea-trumpadminleave-nights",
                "status": "proposed", "title": "Add the administration-departure market to the nights",
                "day": "2026-11-26", "first_seen": "2026-11-26"},
               {"op": "decide", "id": "R-261126-04", "status": "rejected", "by": "jack", "note": "no"}]
        with open(os.path.join(self.tmp, "daily_review", "ledger.jsonl"), "w", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(x) + "\n" for x in led))
        subject, page, text, ctx = mr.build(self.DAY, self.NOW, marks={})
        self.assertIn("Considered for the family, not added", page)
        self.assertIn("158 paying series the bot does not quote, outside the family; 10 could earn $2+ a night", page)
        self.assertIn("1 waiting for a tape read (KXWAITING)", page)
        cons = ctx["considered"]
        self.assertTrue(cons["ledger_read"])
        got = {r["series"]: mr.why_not_added(r, self.BAR, cons["ideas"].get(r["series"]), cons["ledger_read"])
               for r in cons["rows"]}
        self.assertNotIn("KXMLBNEXTTEAM", got)
        self.assertEqual(got["KXGOOD"], "passes the bar: offered as R-261127-09 (2026-11-27), waiting on your yes")
        self.assertEqual(got["KXTRUMPADMINLEAVE"], "passes the bar; you answered R-261126-04 no")
        self.assertEqual(got["KXSOLO"], "passes the bar, but the review has not offered it")
        closed = {"id": "R-261125-03", "status": "closed", "first_seen": "2026-11-25"}       # not your answer
        self.assertEqual(mr.why_not_added(rows[0], self.BAR, closed, True), "passes the bar; R-261125-03 is closed")
        self.assertEqual(mr.why_not_added(rows[0], self.BAR, None, False),
                         "passes the bar (the review's ledger could not be read to say whether it was offered)")
        self.assertEqual(got["KXNOISY"], "fails: news lands at night: 5.0 jumps of 15c+ per 1,000 market-hours, "
                                         "5.0 the rest of the day")
        # a day stop is a note: the night family stands outside it (Jack 2026-12-06)
        self.assertEqual(got["KXCPICOREYOY"], 'passes the bar, but the review has not offered it (by day: Jack '
                                              '2026-11-11: "stop quoting CPI" (4a2d4eb); a night member stands '
                                              'outside the day blocks)')
        self.assertTrue(got["KXLUV"].startswith("vetoed: we quoted it 15 days"))
        self.assertEqual(got["KXTINYNIGHT"], "fails: rewards under $2 a night; too little tape: 40 contracts a "
                                             "day in the night")
        self.assertIn("$3.90 / ", page)                          # a night's modelled rewards
        self.assertIn("quoted 15 days (2026-07-28 to 2026-10-03): -$12.00", page)     # an older scan's row
        self.assertIn("quoted 4 nights 00-07 ET (2026-11-01 to 2026-11-04): +$7.00", page)
        self.assertIn("all day: 20 days, -$50.00", page)
        self.assertIn("never quoted at night", page)
        self.assertIn("KXGOOD: passes the bar: offered as R-261127-09 (2026-11-27), waiting on your yes; a night "
                      "if added: rewards $3.90, trading -$0.10, net +$3.80 (modelled)", text)
        self.assertIn("passes the bar, but the review has not offered it", page)
        self.assertTrue(ctx["considered"]["whole"])

    def test_an_older_scan_shows_its_top_blocks_and_says_so(self):
        self.scan(ideas=[dict(self.block("KXGOOD"), block="00-07"), dict(self.block("KXDAY"), block="12-17")],
                  near=[dict(self.block("KXNEAR", passes=False,
                                        bar={"rewards": True, "quiet": True, "live": False, "data": True}),
                             block="00-07")])
        _, page, text, ctx = mr.build(self.DAY, self.NOW, marks={})
        rows = ctx["considered"]["rows"]
        self.assertEqual([r["series"] for r in rows], ["KXGOOD", "KXNEAR"])    # night blocks only
        self.assertFalse(ctx["considered"]["whole"])
        self.assertIn("this scan kept only its top blocks", page)
        self.assertEqual(mr.why_not_added(rows[1], self.BAR), "fails: no night left before its program ends")
        self.assertIn("its top blocks only", text)

    def test_no_scan_or_a_stale_one_says_so(self):
        _, page, text, ctx = mr.build(self.DAY, self.NOW, marks={})
        self.assertIn("No ideas scan in the last 36 hours", page)
        self.assertIsNone(ctx["considered"]["scan_day"])
        self.scan(day="2026-11-25", generated="2026-11-25T09:35:00+00:00", night_blocks=[self.block("KXOLD")])
        _, page, _, ctx = mr.build(self.DAY, self.NOW, marks={})
        self.assertIn("No ideas scan in the last 36 hours", page)


if __name__ == "__main__":
    unittest.main()
