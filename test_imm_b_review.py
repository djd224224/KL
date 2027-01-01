"""Tests for the daily review's account B section (imm_review 6g, Jack 2027-01-01: "Build both":
"Two-account reporting plus combined position caps; test stays at 5 contracts"). Every test builds
both bots' folders in a temp dir; nothing reads or writes the live tree, calls Kalshi, PowerShell
or git, or sends mail."""

import json
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs
imm_test_sandbox.install()
import imm_review as rv  # noqa: E402
import test_imm_review as tir  # noqa: E402  its Base: temp folders, no Kalshi, inbox or tape reads

DAY = date(2026, 12, 29)
RUN1, RUN2 = "aaaa1111", "bbbb2222"


def at(hh: int, mm: int = 0, ss: int = 0, day: date = DAY) -> float:
    """That ET wall time as an epoch."""
    return datetime(day.year, day.month, day.day, hh, mm, ss, tzinfo=rv.ET).timestamp()


def utc(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, timezone.utc)


class BBase(tir.Base):
    def setUp(self):
        super().setUp()
        self.b = self.status + "-b"
        os.makedirs(self.b)
        self.log = []
        env = {k: v for k, v in os.environ.items() if k not in ("IMM_REPORT_B", "IMM_REVIEW_ACCOUNT_B")}
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)

    # ---- B's (or A's) files -------------------------------------------------
    def put(self, name, text, folder=None, mode="w"):
        p = os.path.join(folder or self.b, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, mode, encoding="utf-8") as fh:
            fh.write(text)
        return p

    def state(self):
        self.put("imm_state.json", json.dumps({"own_pos": {}}))

    def line(self, ts, body):
        self.log.append((ts, f"{utc(ts):%Y-%m-%d %H:%M:%S}Z {body}"))

    def cycles(self, t0, t1, every=60, est=24.0, pnl=0.0, resting=20):
        t = t0
        while t <= t1:
            self.line(t, f"[IMM-B] 38/38 mkts quoted, {resting} resting, 0 amend, 0 cancel, 1 place, est ${est:.2f}/day "
                         f"reward share, P&L today ${pnl:+.2f} (real +0.00/unreal {pnl:+.2f}) ")
            t += every

    def start(self, ts, run=RUN1):
        self.line(ts, f"=== incentive_mm_v1.2 run={run} mode=LIVE config=be2ede14 ===")

    def flush(self, name=None):
        """The log in the order it was written, to the file of its first line's UTC day."""
        name = name or f"incentive-mm-{utc(self.log[0][0]).date()}.log"
        return self.put(name, "\n".join(x for _t, x in self.log) + "\n")

    def rows(self, sink, rows, folder=None):
        by = {}
        for ts, r in rows:
            by.setdefault(utc(ts).date().isoformat(), []).append(json.dumps(r))
        for u, L in by.items():
            self.put(f"{sink}_{u}.jsonl", "\n".join(L) + "\n", folder, "a")

    def order(self, ts, count, kind="place", run=RUN1, ticker="KXAAA-1-T1", **kw):
        return ts, {"ts": utc(ts).isoformat(), "kind": kind, "order_id": "01a2d10a-9b58", "ticker": ticker,
                    "book_side": "bid", "price_cents": 4, "count": count, "run_id": run, **kw}

    def config(self, ts, run, cap):
        cfg = {"IMM_MAX_POSITION": "5"}
        if cap is not None:
            cfg["IMM_HARD_ORDER_MAX"] = cap
        self.rows("config_history", [(ts, {"ts": utc(ts).isoformat(), "run_id": run, "config": cfg})])

    def fill(self, ts, side, count=5.0, px=4.0, fid="f1", ticker="KXAAA-1-T1", **kw):
        return ts, {"ts": int(ts), "fill_id": fid, "ticker": ticker, "our_book_side": side, "count": count,
                    "yes_price_cents": px, "our_price_cents": round(px), "is_taker": False, **kw}

    def sec(self, now=None):
        return rv.sec_account_b(DAY, now=at(0, 5, day=DAY + timedelta(days=1)) if now is None else now)

    def task(self, state):
        self.put("task_state.json", json.dumps({"KL other": {"s": "Ready"},
                                                **({rv.ACCOUNT_B_TASK: {"s": state}} if state else {})}), self.review)

    def flags(self, ab, tasks=None):
        return {f["fingerprint"]: f for f in rv.account_b_flags(DAY, ab, {"count": 2} if tasks is None else tasks)}

    def md(self, ab):
        L = []
        rv._ev_account_b({"account_b": ab}, L.append)
        text = "\n".join(L)
        text.encode("cp1252", errors="strict")
        return text


class LogTests(BBase):
    def test_minutes_starts_gaps_pnl_and_rewards(self):
        self.line(at(8) - 30, "launcher: starting incentive_mm live [instance b]")
        # the launcher stamps ET under a Z: 08:00 ET would read 03:00 ET
        self.log[-1] = (at(8) - 30, "2026-12-29 07:59:30Z launcher: starting incentive_mm live [instance b]")
        self.start(at(8))
        self.cycles(at(8, 1), at(9), est=24.0, pnl=1.5)
        self.start(at(9, 30), RUN2)
        self.cycles(at(9, 31), at(23, 59), est=48.0, pnl=-2.25)
        self.flush()
        lg = self.sec()["log"]
        self.assertEqual([x["run"] for x in lg["starts"]], [RUN1, RUN2])
        self.assertEqual([(g["from"], g["to"], g["min"], g["halt"]) for g in lg["gaps"]],
                         [(at(9), at(9, 30), 30.0, False)])
        self.assertEqual(lg["alive_min"], 60 + 14 * 60 + 30)           # 08:00-09:00, 09:30-24:00
        self.assertEqual(lg["quoting_min"], 59 + 14 * 60 + 28)
        self.assertEqual(lg["pnl"], -2.25)                             # one roll day: its last reading
        self.assertAlmostEqual(lg["reward_est"], 24 * 59 / 1440 + 48 * 868 / 1440, places=3)
        self.assertEqual(lg["window_min"], 1440.0)

    def test_the_pnl_counter_rolls_at_6am_et(self):
        self.cycles(at(0), at(3), pnl=10.0)
        self.cycles(at(3, 1), at(5, 59), pnl=14.0)
        self.cycles(at(6, 1), at(23, 59), pnl=-3.0)
        self.flush()
        self.assertEqual(self.sec()["log"]["pnl"], 1.0)                # +4 up to the roll, then -3

    def test_a_run_from_the_day_before_has_no_gap_and_an_old_one_is_no_gap_either(self):
        self.cycles(at(22, day=DAY - timedelta(days=1)), at(23, 59), every=300)
        self.flush()
        lg = self.sec()["log"]
        self.assertEqual((lg["gaps"], lg["alive_min"], lg["starts"]), ([], 1440.0, []))
        # last alive four days ago, started at 06:30: the time before its start is not an outage
        self.log = []
        for f in os.listdir(self.b):
            os.remove(os.path.join(self.b, f))
        self.cycles(at(9, day=DAY - timedelta(days=4)), at(9, 5, day=DAY - timedelta(days=4)))
        self.start(at(6, 30))
        self.cycles(at(6, 31), at(23, 59))
        self.flush()
        self.assertEqual(self.sec()["log"]["gaps"], [])

    def test_errors_by_kind_writes_and_the_burst(self):
        self.start(at(8))
        for i in range(30):                                            # a start's own list: not a burst
            self.line(at(8, 0, i), f"[IMM] ! KXAA{i}: no verified election day")
        for i in range(25):                                            # a data reader's tag: not a burst
            self.line(at(10, 0, i), "[rain-wknd] ! station APC unmapped")
        for i in range(25):                                            # Kalshi's closure: not a burst
            self.line(at(11, 0, i), '[IMM-B] ! place rejected (HttpError(409 Conflict)) {"error":{"code":'
                                    '"trading_is_paused"}}: KXAAA-1 BID 5x @ 4c')
        self.cycles(at(8, 1), at(9, 59))
        self.cycles(at(10, 1), at(10, 59))
        self.cycles(at(11, 1), at(23, 59))
        self.log.sort(key=lambda x: x[0])
        self.flush()
        ab = self.sec()
        self.assertEqual(ab["log"]["errors_n"], 80)
        self.assertEqual(ab["log"]["burst"]["n"], 0)
        self.assertEqual(ab["log"]["write_errors"], {"place rejected": 25})
        self.assertNotIn(f"ops:account-b-error-burst-{DAY}", self.flags(ab))
        # 20 refused orders right after a start, and a traceback: they count
        self.start(at(12), RUN2)
        for i in range(19):
            self.line(at(12, 1, i), "[IMM-B] ! place rejected (HttpError(401 Unauthorized)): KXAAA-1 BID 5x @ 4c")
        self.line(at(12, 2), "[IMM-B] something broke")
        self.log += [(at(12, 2), "Traceback (most recent call last):"), (at(12, 2), '  File "x.py", line 1'),
                     (at(12, 2), "KeyError: 'missing'")]
        self.log.sort(key=lambda x: x[0])
        self.flush()
        ab = self.sec()
        self.assertEqual(ab["log"]["burst"]["n"], 20)
        f = self.flags(ab)[f"ops:account-b-error-burst-{DAY}"]
        self.assertEqual(f["severity"], "P2")
        self.assertTrue(any("401" in x for x in f["evidence"]), f["evidence"])
        self.assertTrue(any(r["kind"].startswith("TRACEBACK KeyError") for r in ab["log"]["errors"]))

    def test_a_burst_bar_grows_with_what_it_sends(self):
        self.cycles(at(0), at(23, 59))
        self.flush()
        self.assertEqual(self.sec()["burst_bar"], rv.ACCOUNT_B_BURST_N)
        with mock.patch.object(rv, "_ab_orders", return_value={"placed": 144000, "amended": 0, "cancelled": 0}):
            self.assertEqual(self.sec()["burst_bar"], 50)              # 1,000 writes in 10 min x 5%

    def test_guard_lines_caps_alerts_and_the_cap_cut(self):
        self.cycles(at(8), at(23, 59))
        w = "[IMM-B] mirror: "
        self.line(at(9), w + "place NOT sent, KXAAA-1 BID 5x @ 4c: the sibling asks 4c")
        self.line(at(9, 1), w + "place NOT sent, KXBBB-1 BID 5x @ 4c: the sibling asks 4c (+6 more like it since the last line)")
        self.line(at(10), w + "the primary runs without the guard: cancelled 20; idle")
        self.line(at(11), w + "caps over both accounts: instance a holds 1,204 market(s), published 9s ago; since the last "
                              "line it cut the room of 3 market(s) and 1 event(s), and 2 group side(s) are at their cap only with both")
        self.line(at(12), "[IMM-B] ALERT [order_cap] global resting-order cap 20 reached")
        self.line(at(13), "[IMM-B] hard order cap: 53 quote(s) cut to 5 contracts this cycle (largest wanted 7800; IMM_HARD_ORDER_MAX)")
        self.line(at(13, 1), "[IMM-B] mirror inputs: copied gasbuddy_fair.json; removed -")
        self.log.sort(key=lambda x: x[0])
        self.flush()
        ab = self.sec()
        lg = ab["log"]
        self.assertEqual(lg["guard_refused"], 8)
        self.assertEqual(lg["alerts"], {"order_cap": 1})
        self.assertEqual((lg["cut"]["cycles"], lg["cut"]["to"], lg["cut"]["wanted"]), (1, 5, 7800.0))
        self.assertIn("1,204 market(s)", lg["caps"]["text"])
        self.assertTrue(lg["guard"][0]["idle"])                        # the idle line first
        self.assertEqual(lg["guard_kinds"], 2)
        md = self.md(ab)
        for x in ("held back by the self-trade guard: 8", "Caps over both accounts: 1 line(s)", "**idle**",
                  "order_cap x1", "the largest it asked for before the cut was 7,800"):
            self.assertIn(x, md)


class OrderTests(BBase):
    def test_each_order_is_judged_by_its_own_runs_cap(self):
        self.cycles(at(8), at(23, 59))
        self.flush()
        self.config(at(8), RUN1, "5")
        self.config(at(12), RUN2, "50")
        self.rows("orders", [self.order(at(8, 1), 5), self.order(at(8, 2), 3, "amend", total_count=9),
                             self.order(at(8, 3), 900, "cancel"), self.order(at(12, 1), 50, run=RUN2),
                             self.order(at(20, 1), 50, run=RUN2),       # past midnight UTC: the next file
                             self.order(at(1, day=DAY + timedelta(days=1)), 400)])      # not the day
        ab = self.sec()
        od = ab["orders"]
        self.assertEqual((od["placed"], od["amended"], od["cancelled"]), (3, 1, 1))
        self.assertEqual({z["run"]: (z["largest"], z["cap"], z["orders"]) for z in od["runs"]},
                         {RUN1: (5.0, 5, 2), RUN2: (50.0, 50, 2)})
        self.assertEqual((od["over_n"], od["over"]), (0, []))
        self.assertEqual(self.flags(ab), {})

    def test_an_order_over_the_cap_is_a_p0_and_the_list_is_capped(self):
        self.cycles(at(8), at(23, 59))
        self.flush()
        self.config(at(8), RUN1, "5")
        self.rows("orders", [self.order(at(8, 1, i % 60), 6 + i) for i in range(60)] + [self.order(at(9), 5)])
        ab = self.sec()
        self.assertEqual(ab["orders"]["over_n"], 60)                    # all counted
        self.assertEqual(len(ab["orders"]["over"]), rv.ACCOUNT_B_LIST)  # the largest listed
        f = self.flags(ab)[f"incident:account-b-over-cap-{DAY}"]
        self.assertEqual(f["severity"], "P0")
        self.assertIn("60 order(s)", f["title"])
        self.assertIn("65 contracts, cap 5", f["title"])
        self.assertIn("**OVER IT**", self.md(ab))

    def test_no_cap_on_file_is_said_not_guessed(self):
        self.cycles(at(8), at(23, 59))
        self.flush()
        self.config(at(8), RUN1, None)
        self.rows("orders", [self.order(at(8, 1), 7500), self.order(at(9), 5, run=RUN2)])
        ab = self.sec()
        self.assertEqual(self.flags(ab), {})
        md = self.md(ab)
        self.assertIn("**its settings on file name no hard cap**", md)
        self.assertIn("its settings are not on file", md)


class SharedTradeTests(BBase):
    def both(self, a, b):
        self.cycles(at(8), at(23, 59))
        self.flush()
        self.rows("fills", a, self.status)
        self.rows("fills", b)
        return self.sec()

    def test_fill_totals_count_a_fill_once(self):
        r = self.fill(at(9), "bid", 5, 4.0)
        ab = self.both([], [r, r, self.fill(at(10), "ask", 5, 90.0, "f2", is_taker=True)])
        self.assertEqual(ab["fills"], {"n": 2, "contracts": 10.0, "usd": 0.7, "taker": 1, "markets": 1})
        self.assertEqual(ab["shared_n"], 0)

    def test_the_same_second_or_id_on_opposite_sides_is_a_p1(self):
        ab = self.both([self.fill(at(9), "ask", fid="a1"), self.fill(at(10), "ask", fid="t9", px=6.0),
                        self.fill(at(11), "bid", fid="a3"),                       # the same side
                        self.fill(at(12), "ask", fid="a4", ticker="KXBBB-1"),     # another market
                        self.fill(at(13, 0, 2), "ask", fid="a5")],                # another second
                       [self.fill(at(9), "bid", fid="b1"), self.fill(at(10, 0, 4), "bid", fid="t9"),
                        self.fill(at(11), "bid", fid="b3"), self.fill(at(12), "bid", fid="b4"),
                        self.fill(at(13), "bid", fid="b5")])
        self.assertEqual([(x["by"], x["same_price"]) for x in ab["shared"]], [("same second", True), ("trade id", False)])
        f = self.flags(ab)[f"incident:account-b-shared-trade-{DAY}"]
        self.assertEqual(f["severity"], "P1")
        self.assertIn("2 trade(s) are in BOTH accounts' fills", f["title"])
        self.assertIn("prices differ", f["evidence"][1])
        self.assertIn("Trades in both accounts' fills: **2**", self.md(ab))

    def test_a_row_without_a_book_side_reads_its_action(self):
        a, b = self.fill(at(9), None), self.fill(at(9), None, fid="f2")
        a[1].update(side="no", action="buy")                            # buying No = asking Yes
        b[1].update(side="yes", action="buy")
        self.assertEqual(self.both([a], [b])["shared_n"], 1)


class DownTests(BBase):
    NOW = at(4, 30, day=DAY + timedelta(days=1))                        # the morning run

    def ab(self, until, now=None):
        self.cycles(at(8), until)
        self.flush()
        return self.sec(self.NOW if now is None else now)

    def test_down_now_is_a_p0_only_when_it_was_meant_to_run(self):
        ab = self.ab(at(20))
        self.task("Ready")
        f = self.flags(ab)
        self.assertEqual(set(f), {"ops:account-b-down"})                # one flag for one outage
        self.assertEqual(f["ops:account-b-down"]["severity"], "P0")
        self.assertIn("510 min before this pack", f["ops:account-b-down"]["title"])
        self.task("Disabled")
        self.assertEqual(self.flags(ab), {})
        self.assertEqual(set(self.flags(ab, {"error": "no task read"})), {"ops:account-b-down"})
        self.put("HALT", "stopped by Jack")
        self.task("Ready")
        ab = self.sec(self.NOW)
        self.assertEqual(self.flags(ab), {})
        self.assertIn("**HALT** since", self.md(ab))

    def test_running_now_is_quiet_and_a_gap_that_ended_is_a_p1(self):
        self.task("Running")
        self.assertEqual(self.flags(self.ab(self.NOW)), {})
        self.log = []
        self.cycles(at(8), at(9))
        self.cycles(at(9, 45), self.NOW)
        self.flush()
        f = self.flags(self.sec(self.NOW))
        self.assertEqual(set(f), {f"incident:account-b-gap-{DAY}"})
        self.assertEqual(f[f"incident:account-b-gap-{DAY}"]["severity"], "P1")
        self.assertIn("45 min", f[f"incident:account-b-gap-{DAY}"]["title"])

    def test_a_silence_under_a_halt_file_is_not_an_outage(self):
        self.task("Running")
        self.cycles(at(8), at(9))
        self.line(at(9, 1), "[IMM-B] HALT file present (x\\HALT); cancelled 20; idle")
        self.cycles(at(12), self.NOW)
        self.flush()
        ab = self.sec(self.NOW)
        self.assertEqual([g["halt"] for g in ab["log"]["gaps"]], [True])
        self.assertEqual(set(self.flags(ab)), {f"incident:account-b-halt-{DAY}"})      # the stop, not an outage

    def test_a_halt_file_is_a_p1_that_says_why(self):
        # 2027-01-01 07:17 ET: the test's watcher halted B (22 orders resting, over 20) and the
        # section said so with no flag
        self.task("Running")
        self.cycles(at(8), at(9))
        for i in range(5):
            self.line(at(9, 1 + i), f"[IMM-B] HALT file present (x\\HALT); cancelled {0 if i else 22}; idle")
        self.log += [(t, f"{utc(t):%Y-%m-%d %H:%M:%S}Z [IMM-B] HALT file present (x\\HALT); cancelled 0; idle")
                     for t in (self.NOW - 300, self.NOW)]
        self.flush()
        self.put("HALT", "5-contract test halted by b_watch: 22 orders resting, over 20")
        ab = self.sec(self.NOW)
        f = self.flags(ab)
        self.assertEqual(set(f), {f"incident:account-b-halt-{DAY}"})
        f = f[f"incident:account-b-halt-{DAY}"]
        self.assertEqual(f["severity"], "P1")
        self.assertIn("from 09:01 to 09:05 ET (5 cycles)", f["title"])
        self.assertIn("22 orders resting, over 20", f["evidence"][0])

    def test_an_account_clash_holds_it_down(self):
        self.task("Running")
        self.put("ACCOUNT_CLASH", "this key signs for the other account")
        ab = self.ab(self.NOW)
        f = self.flags(ab)["ops:account-b-down"]
        self.assertIn("ACCOUNT_CLASH file holds it idle", f["title"])
        self.assertIn("this key signs", f["evidence"][0])

    def test_an_old_day_says_nothing_about_now(self):
        self.task("Ready")
        ab = self.ab(at(23, 59), now=at(9, day=DAY + timedelta(days=5)))
        self.assertFalse(ab["live"])
        self.assertNotIn("stops", ab)
        self.assertEqual(self.flags(ab), {})
        self.assertNotIn("Now (", self.md(ab))

    def test_a_day_it_never_ran(self):
        self.task(None)                                                 # no task, no log
        ab = self.sec(self.NOW)
        self.assertFalse(ab["ran"])
        self.assertEqual(self.flags(ab), {})
        self.assertIn("it did not run", self.md(ab))
        self.task("Ready")                                              # its task is on: it should have
        self.assertEqual(set(self.flags(ab)), {"ops:account-b-down"})


class LimitsAuditTests(BBase):
    def test_its_own_audit_rows(self):
        self.cycles(at(8), at(23, 59))
        self.flush()
        self.assertNotIn("limits_audit", self.sec())
        rows = [(at(9, 5 * i), {"ts": utc(at(9, 5 * i)).isoformat(), "ok": True, "breaches": 1, "by_rule": {"size": 1},
                                "findings": [{"key": f"size|KX{j}|bid", "detail": "rests 9, cap 5"} for j in range(12)],
                                "new_confirmed": ["size|KX1|bid"] if i == 1 else []}) for i in range(3)]
        for ts, r in rows:
            self.put(f"limits_audit/audit_{utc(ts).date()}.jsonl", json.dumps(r) + "\n", mode="a")
        la = self.sec()["limits_audit"]
        self.assertEqual((la["runs"], la["breach_keys"], la["confirmed_n"]), (3, 12, 1))
        self.assertEqual(len(la["breaches"]), rv.ACCOUNT_B_LIST)
        self.assertIn("Its limits audit: 3 runs (0 failed), 12 breach(es) seen, 1 confirmed", self.md(self.sec()))


class PackTests(BBase):
    """collect with and without account B: off, or with no state, the pack is what it was."""

    def collect(self, **env):
        with mock.patch.object(rv, "_ps_json", return_value=[{"n": rv.ACCOUNT_B_TASK, "s": "Running", "r": 0, "l": "t"}]), \
                mock.patch.object(rv, "_run", return_value=(0, "")), mock.patch.dict(os.environ, env):
            ev = rv.collect(DAY, bootstrap_days=0, only=["payout_floor", "account_b", "flags"])
        d = os.path.join(self.review, DAY.isoformat())
        sd = os.path.join(d, "sections")
        with open(os.path.join(d, "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        return ev, md, sorted(os.listdir(sd))

    def b_day(self):
        self.cycles(at(8), at(23, 59))
        self.flush()
        self.config(at(8), RUN1, "5")
        self.rows("orders", [self.order(at(8, 1), 9)])

    def test_off_or_without_a_state_the_pack_is_unchanged(self):
        def same(x):
            ev, md, files = x
            drop = ("secs", "collected_at", "generated", "built", "self")
            return {k: v for k, v in ev.items() if k not in drop and not k.endswith("_at")}, files, \
                [ln for ln in md.splitlines() if "ollected" not in ln and " secs" not in ln and " s)" not in ln]
        base = self.collect()                                          # B's folder is there, empty
        self.assertNotIn("account_b", base[0])
        self.assertNotIn("6g.md", base[2])
        self.b_day()
        self.assertNotIn("account_b", self.collect()[0])                # files, but no state
        self.state()
        for env in ({"IMM_REPORT_B": "0"}, {"IMM_REVIEW_ACCOUNT_B": "0"}):
            got = self.collect(**env)
            self.assertNotIn("account_b", got[0])
            self.assertNotIn("Account B", got[1])
            self.assertEqual(sorted(got[0]), sorted(base[0]))
            self.assertEqual(json.dumps(got[0]["flags"], default=str), json.dumps(base[0]["flags"], default=str))
            self.assertEqual(same(got)[1:], same(base)[1:])

    def test_on_it_is_in_the_pack_its_sections_and_its_flags(self):
        self.b_day()
        self.state()
        ev, md, files = self.collect()
        self.assertEqual(ev["errors"], {})
        self.assertIn("## 6g. Account B (the second account", md)
        self.assertIn("6g.md", files)
        self.assertIn(f"incident:account-b-over-cap-{DAY}", md)
        self.assertEqual(ev["flags"]["flags"][0]["severity"], "P0")
        text, unknown = rv.evidence_text(json.loads(json.dumps(ev, default=str)), ["6g"])
        self.assertEqual(unknown, [])
        self.assertIn("**OVER IT**", text)

    def test_a_fault_in_it_costs_nothing_else(self):
        self.b_day()
        self.state()
        with mock.patch.object(rv, "_ab_orders", side_effect=RuntimeError("boom")):
            ev, md, _files = self.collect()
        self.assertIn("boom", ev["errors"]["account_b"])
        self.assertIn("ERROR: ", md)
        with mock.patch.object(rv, "account_b_flags", side_effect=KeyError("x")):
            ev, md, _files = self.collect()
        self.assertIn("ops:account-b-flags-failed", [f["fingerprint"] for f in ev["flags"]["flags"]])

    def test_the_section_stays_small_on_a_bad_day(self):
        self.start(at(8))
        for i in range(900):
            self.line(at(8, 10) + i * 20, f"[IMM-B] ! kind {'abcdefghij'[i % 10] * (1 + i // 10 % 9)} failed " + "x" * 400)
            self.line(at(8, 10) + i * 20, f"[IMM-B] mirror: note {'klmnopqrst'[i % 10] * (1 + i // 10 % 9)} " + "y" * 400)
        self.flush()
        self.config(at(8), RUN1, "5")
        self.rows("orders", [self.order(at(8, 1) + i, 6 + i, run=RUN1 if i % 2 else f"{i:08d}") for i in range(300)])
        ab = self.sec()
        self.assertGreater(ab["log"]["error_kinds"], 50)
        self.assertLess(len(self.md(ab)), 9000)
        self.assertLess(len(json.dumps(ab, default=str)), 25000)


if __name__ == "__main__":
    unittest.main()
