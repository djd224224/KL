#!/usr/bin/env python3
"""Unit tests for imm_why.py (P3 of the hand-intervention study, Jack
2026-12-03: "Build P1 and P3" -- every dark market says why): the sink
readers (read back only as far as the window), the decision chain's binding
reason, and the dark list's groups.

Run: python -m unittest test_imm_why
"""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import json                                                          # noqa: E402
import os                                                            # noqa: E402
import shutil                                                        # noqa: E402
import tempfile                                                      # noqa: E402
import unittest                                                      # noqa: E402
from datetime import datetime, timezone                              # noqa: E402
from types import SimpleNamespace                                    # noqa: E402
from unittest import mock                                            # noqa: E402

import imm_why as why                                                # noqa: E402
imm = why.imm
imm_test_sandbox.install(imm)

HEAD = "ts,ticker,own_bid_ct,own_ask_ct,own_pad_bid_ct,own_pad_ask_ct,want_bid_ct,want_ask_ct," \
       "want_pad_ct,room_buy,room_sell,reduce_only"


class _Dir(unittest.TestCase):
    """The sinks in a temp STATUS_DIR."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        p = mock.patch.object(imm, "STATUS_DIR", self.d)
        p.start()
        self.addCleanup(p.stop)

    def write(self, name, lines):
        with open(os.path.join(self.d, name), "w", encoding="utf-8", newline="") as f:
            f.write("".join(ln + "\n" for ln in lines))
        return os.path.join(self.d, name)


class TestTailSince(_Dir):
    def test_it_reads_back_only_to_the_window_chunk_by_chunk(self):
        rows = [f"2026-12-03T10:{m:02d}:00,KXA-{m},1" for m in range(60)]
        p = self.write("x.csv", rows)
        with mock.patch.object(why, "READ_CHUNK", 64):        # many chunks
            got = why._tail_since(p, "2026-12-03T10:45:00", why._csv_ts, 1 << 20)
        self.assertEqual([g.decode() for g in got], rows[45:])

    def test_the_cap_bounds_the_read_and_a_partial_line_is_dropped(self):
        rows = [f"2026-12-03T10:{m:02d}:00,KXA-{m},1" for m in range(60)]
        p = self.write("x.csv", rows)
        with mock.patch.object(why, "READ_CHUNK", 64):
            got = why._tail_since(p, "2026-12-03T10:00:00", why._csv_ts, 200)
        self.assertTrue(got)
        self.assertLess(len(got), 60)
        self.assertEqual([g.decode() for g in got], rows[-len(got):])   # whole lines, the newest
        self.assertEqual(why._tail_since(os.path.join(self.d, "none.csv"), "", why._csv_ts, 100), [])

    def test_a_json_rows_time_is_read_without_parsing_it(self):
        self.assertEqual(why._json_ts(b'{"ts": "2026-12-03T16:02:17.024342+00:00", "ticker": "A"}'),
                         "2026-12-03T16:02:17")
        self.assertEqual(why._json_ts(b'{"ticker": "A"}'), "9999")

    def test_a_last_line_not_ended_yet_waits_for_the_next_read(self):
        # a read while the bot is mid-row must not take the front half for a
        # row (json.loads on half a row would stop the whole dark list)
        rows = ["2026-12-03T10:00:00,KXA-1,1", "2026-12-03T10:01:00,KXA-2,1"]
        p = self.write("y.csv", rows)
        with open(p, "a", encoding="utf-8", newline="") as f:
            f.write("2026-12-03T10:02:00,KXA-")
        got = why._tail_since(p, "2026-12-03T10:00:00", why._csv_ts, 1 << 20)
        self.assertEqual([g.decode() for g in got], rows)
        self.assertEqual([g.decode() for g in why._tail(p, 1 << 20)], rows)
        with open(p, "wb") as f:                                 # CRLF rows read the same
            f.write(b"a\r\nb\r\n")
        self.assertEqual(why._tail(p, 1 << 20), [b"a", b"b"])


class TestCycleRows(_Dir):
    NOW = datetime(2026, 12, 3, 0, 20, tzinfo=timezone.utc)

    def row(self, ts, t, bid=0, want=10):
        return f"{ts},{t},{bid},0,0,0,{want},{want},0,100,100,0"

    def setUp(self):
        super().setUp()
        self.write("cycle_log_2026-12-02.csv", [
            HEAD,
            self.row("2026-12-02T23:10:00Z", "KXA-1", bid=5),     # before the window
            self.row("2026-12-02T23:30:00Z", "KXA-1", bid=5),     # A's newest that rested
            self.row("2026-12-02T23:40:00Z", "KXB-1"),
            self.row("2026-12-02T23:50:00Z", "KXA-1")])
        self.write("cycle_log_2026-12-03.csv", [
            HEAD,
            self.row("2026-12-03T00:05:00Z", "KXA-1"),
            self.row("2026-12-03T00:10:00Z", "KXB-1", bid=3),
            self.row("2026-12-03T00:15:00Z", "KXC-1")])

    def test_a_window_across_midnight_reads_both_days_and_keeps_two_rows_a_market(self):
        out, newest = why.cycle_rows(self.NOW, 60)
        self.assertEqual(newest, "2026-12-03T00:15:00Z")
        self.assertEqual([r["ts"] for r in out["KXA-1"]], ["2026-12-02T23:30:00Z", "2026-12-03T00:05:00Z"])
        self.assertEqual([r["ts"] for r in out["KXB-1"]], ["2026-12-03T00:10:00Z"])   # newest rested
        self.assertEqual([r["ts"] for r in out["KXC-1"]], ["2026-12-03T00:15:00Z"])
        self.assertEqual(why._resting(out["KXA-1"][0]), 5.0)

    def test_a_short_window_and_a_ticker_filter(self):
        out, _ = why.cycle_rows(self.NOW, 15)                    # since 00:05, today only
        self.assertEqual([r["ts"] for r in out["KXA-1"]], ["2026-12-03T00:05:00Z"])
        out, _ = why.cycle_rows(self.NOW, 60, ["KXB-1"])
        self.assertEqual(sorted(out), ["KXB-1"])

    def test_a_cycle_file_with_no_header_yet_is_skipped(self):
        # an empty day's file, or one whose header is cut short, raised at
        # header.index("ticker"); yesterday's rows still read
        for head in ("", "ts,tick"):
            with open(os.path.join(self.d, "cycle_log_2026-12-03.csv"), "w", encoding="utf-8") as f:
                f.write(head)
            out, newest = why.cycle_rows(self.NOW, 60)
            self.assertEqual(newest, "2026-12-02T23:50:00Z")
            self.assertEqual([r["ts"] for r in out["KXA-1"]],
                             ["2026-12-02T23:30:00Z", "2026-12-02T23:50:00Z"])


class TestLatestDecisions(_Dir):
    NOW = datetime(2026, 12, 3, 16, 30, tzinfo=timezone.utc)
    OLD = "2026-12-03T15:02:00.000001+00:00"
    SNAP = "2026-12-03T16:02:17.024342+00:00"

    def setUp(self):
        super().setUp()

        def r(ts, t, d):
            return json.dumps({"ts": ts, "ticker": t, "decision": d})
        self.write("selection_snapshot_2026-12-03.jsonl", [
            r(self.OLD, "KXA-1", "selected"), r(self.OLD, "KXB-1", "payout_floor"),
            r(self.SNAP, "KXA-1", "payout_floor"), r(self.SNAP, "KXB-1", "selected"),
            r(self.SNAP, "KXC-1", "cutoff")])
        self.write("selection_events_2026-12-03.jsonl", [
            r("2026-12-03T15:30:00.000000+00:00", "KXC-1", "selected"),   # before the snapshot
            r("2026-12-03T16:10:00.000000+00:00", "KXA-1", "selected")])

    def test_the_newest_block_then_the_changes_since(self):
        rows, snap = why.latest_decisions(self.NOW)
        self.assertEqual(snap, self.SNAP)
        self.assertEqual({t: r["decision"] for t, r in rows.items()},
                         {"KXA-1": "selected", "KXB-1": "selected", "KXC-1": "cutoff"})
        rows, _ = why.latest_decisions(self.NOW, ["KXC-1"])
        self.assertEqual(sorted(rows), ["KXC-1"])

    def test_a_torn_row_is_skipped_and_a_last_one_waits(self):
        def r(t, d):
            return json.dumps({"ts": self.SNAP, "ticker": t, "decision": d})
        p = self.write("selection_snapshot_2026-12-03.jsonl", [
            r("KXA-1", "payout_floor"), '{"ts": "' + self.SNAP + '", "ticker": "KXB-1", "deci',
            r("KXC-1", "cutoff")])
        with open(p, "a", encoding="utf-8", newline="") as f:     # the next block, being written
            f.write('{"ts": "2026-12-03T17:02:17.000001+00:00", "ticker": "KX')
        rows, snap = why.latest_decisions(self.NOW)
        self.assertEqual(snap, self.SNAP)
        self.assertEqual({t: x["decision"] for t, x in rows.items()},
                         {"KXA-1": "selected", "KXC-1": "cutoff"})   # KXA-1: its 16:10 change


class TestGuardHolds(_Dir):
    def test_the_last_cycle_snapshot_then_enters_less_clears(self):
        def r(**kw):
            return json.dumps(kw)
        self.write("guard_skips_2026-12-03.jsonl", [
            r(kind="cycle", ts="2026-12-03T15:00:00"),
            r(kind="snapshot", ts="2026-12-03T15:00:00", ticker="KXOLD-1", guard="cpi_fair"),
            r(kind="cycle", ts="2026-12-03T16:00:00"),
            r(kind="snapshot", ts="2026-12-03T16:00:00", ticker="KXA-1", guard="rt_fair"),
            r(kind="enter", ts="2026-12-03T16:05:00", ticker="KXB-1", guard="league_live"),
            r(kind="clear", ts="2026-12-03T16:06:00", ticker="KXA-1")])
        held = why.guard_holds(datetime(2026, 12, 3, 16, 30, tzinfo=timezone.utc))
        self.assertEqual({t: r["guard"] for t, r in held.items()}, {"KXB-1": "league_live"})

    def test_a_guard_that_let_go_within_the_grace_is_released(self):
        # the live rows of 2026-12-03: KXAPRPOTUS's morning stand-down, entered
        # 08:00 ET, cleared 12:00 ET (a clear row names no guard)
        def r(**kw):
            return json.dumps(kw)
        A = "KXAPRPOTUS-26DEC04-38.6"
        self.write("guard_skips_2026-12-03.jsonl", [
            r(kind="enter", ts="2026-12-03T13:00:08.621616+00:00", ticker=A, guard="aprpotus_blackout"),
            r(kind="enter", ts="2026-12-03T16:00:00+00:00", ticker="KXOLD-1", guard="family_hours"),
            r(kind="clear", ts="2026-12-03T16:45:00+00:00", ticker="KXOLD-1"),
            r(kind="enter", ts="2026-12-03T16:55:00+00:00", ticker="KXBACK-1", guard="league_live"),
            r(kind="clear", ts="2026-12-03T16:58:00+00:00", ticker="KXBACK-1"),
            r(kind="cycle", ts="2026-12-03T16:59:19.382936+00:00"),
            r(kind="snapshot", ts="2026-12-03T16:59:19.382936+00:00", ticker=A, guard="aprpotus_blackout"),
            r(kind="clear", ts="2026-12-03T17:00:31.628337+00:00", ticker=A),
            r(kind="enter", ts="2026-12-03T17:00:40+00:00", ticker="KXBACK-1", guard="league_live")])
        held, rel = why.guard_state(datetime(2026, 12, 3, 17, 1, tzinfo=timezone.utc))
        self.assertEqual(set(held), {"KXBACK-1"})                 # held again
        self.assertEqual(rel, {A: {"guard": "aprpotus_blackout",
                                   "ts": "2026-12-03T17:00:31.628337+00:00"}})   # KXOLD-1: 16 min ago


class TestSeriesDarkHoursLabels(unittest.TestCase):
    """A series' own stand-down hours (KXTRUMPPHOTO 17:00-00:00 ET, Jack
    2026-12-21) read by name here and as a blackout in the daily digest."""

    def test_the_guard_has_its_words_and_its_class(self):
        import imm_risk_controls as irc
        self.assertEqual(why.GUARDS["series_dark_hours"], "its series' own stand-down hours")
        self.assertIn("series_dark_hours", irc.BLACKOUT_GUARDS)
        self.assertIn("series_dark_hours", irc.GUARD_LABELS)


class TestExplain(unittest.TestCase):
    """The FIRST step that stops a market binds, with its fix."""

    T = "KXZZA-26DEC31-T5"
    NOW = datetime(2026, 12, 3, 16, 30, tzinfo=timezone.utc)

    def setUp(self):
        for name, val in (("EXTRA_ALLOW_SERIES", {"KXZZA"}), ("ALLOWLIST_ONLY", True),
                          ("info_risk_held", lambda s: None), ("market_stopped", lambda t, ts: None),
                          ("named_event_of", lambda t: None), ("pvd_entry", lambda t: None),
                          ("election_headcount_out", lambda s: None)):
            p = mock.patch.object(imm, name, val)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(imm.IncentiveMarketMaker, "_blocked", classmethod(lambda cls, t: False))
        p.start()
        self.addCleanup(p.stop)

    def ctx(self, dec=None, rows=None, holds=None, bot=None, t=None):
        t = t or self.T
        return {"now": self.NOW, "status": {"mode": "live"}, "status_age": 1.0,
                "decisions": {t: dec} if dec else {}, "holds": holds or {},
                "cycles": {t: rows} if rows else {}, "bot": bot, "minutes": 30.0,
                "snap_ts": "2026-12-03T16:02:17.024342+00:00"}

    @staticmethod
    def sel(**kw):
        d = {"decision": "selected", "ts": "2026-12-03T16:02:17", "dollars_per_day": 9.0,
             "est_dollars_per_day": 2.5}
        d.update(kw)
        return d

    @staticmethod
    def cyc(bid=0, want=10, room=100, ro=0):
        return {"ts": "2026-12-03T16:25:00Z", "own_bid_ct": str(bid), "own_ask_ct": "0",
                "own_pad_bid_ct": "0", "own_pad_ask_ct": "0", "want_bid_ct": str(want),
                "want_ask_ct": str(want), "want_pad_ct": "0", "room_buy": str(room),
                "room_sell": str(room), "reduce_only": str(ro)}

    def test_no_fresh_status_is_the_bot_down(self):
        c = self.ctx(self.sel())
        c["status_age"] = None
        self.assertEqual(why.explain(self.T, c)["binding"], "bot_down")

    def test_the_info_risk_gate_names_its_class_and_the_keep(self):
        v = {"kind": "runs or quits", "word": "run for",
             "why": "one person or office decides it, when it chooses (\"run for\")"}
        with mock.patch.object(imm, "info_risk_held", lambda s: v if s == "KXZZA" else None):
            r = why.explain(self.T, self.ctx(self.sel()))
        self.assertEqual(r["binding"], "info_risk")
        self.assertIn("--keep KXZZA", r["fix"])
        self.assertTrue(r["fix"].startswith("none: your rule (12/03)"))   # Jack's rule: by design
        self.assertTrue(r["dark"])

    def test_no_family_and_the_bots_own_screen(self):
        t = "KXZZB-26DEC31"
        self.assertEqual(why.explain(t, self.ctx(t=t))["binding"], "no_family")
        # the bot's screen has it (the open-scan tier, or a family this process did not load)
        for su, words in ((None, "by the open-scan tier"),
                          ("off", "by the bot's own screen (its family is not one this tool read)")):
            with mock.patch.object(imm, "scan_universe_reason", lambda tk, su=su: su):
                r = why.explain(t, self.ctx(self.sel(), [self.cyc(bid=5)], t=t))
            self.assertEqual(r["binding"], "quoting")
            self.assertEqual([x for n, x in r["steps"] if n == "admitted"], [words])

    def test_a_screen_decision_in_its_own_words_and_no_x0_size_step(self):
        r = why.explain(self.T, self.ctx(self.sel(decision="payout_floor", projected_total=0.4,
                                                   floor_bar=1.0,
                                                   floor_by_mult=[[0, 1, 0.0], [1, 1, 0.42],
                                                                  [3, 1, 0.9]])))
        self.assertEqual((r["binding"], r["why"]),
                         ("payout_floor", "projected $0.40 this period against its $1.00 bar; at "
                                          "each size step it earns x1 $0.42/day, x3 $0.90/day"))

    def test_a_guard_binds_before_the_cycles(self):
        h = {self.T: {"guard": "rt_fair", "ts": "2026-12-03T16:00:00",
                      "inputs": {"reason": "mid off fair"}}}
        r = why.explain(self.T, self.ctx(self.sel(), [self.cyc()], holds=h))
        self.assertEqual((r["binding"], r["why"]),
                         ("guard:rt_fair", "selected, but a guard holds it: its fair gate (rt_fair) "
                                           "stands it aside: mid off fair"))

    def test_a_bot_hold_is_named_not_placement_failing(self):
        # KXRT-DUNE 2026-12-03: the sweep breaker's hold read "placement failing"
        bot = SimpleNamespace(hold_reason=lambda t, ts: "the sweep breaker holds its event to "
                                                       "16:25Z (trip 3 of a chain)")
        r = why.explain(self.T, self.ctx(self.sel(), [self.cyc()], bot=bot))
        self.assertEqual((r["binding"], r["why"]),
                         ("hold", "selected, but the sweep breaker holds its event to 16:25Z "
                                  "(trip 3 of a chain)"))
        r = why.explain(self.T, self.ctx(self.sel(), None, bot=bot))        # no cycle row at all
        self.assertEqual(r["binding"], "hold")
        # resting within the window: quoting, whatever the hold says now
        r = why.explain(self.T, self.ctx(self.sel(), [self.cyc(bid=5), self.cyc()], bot=bot))
        self.assertEqual((r["binding"], r["dark"]), ("quoting", False))

    def test_a_guard_or_hold_that_just_let_go_is_not_placement_failing(self):
        # KXAPRPOTUS 2026-12-03: its 08-12 ET stand-down cleared at 17:00:31Z;
        # the list built at 17:01Z read its first cycle back (wanting 175,
        # resting 0) as placement failing -- it rested 125 / 50 at 17:02Z
        rel = {self.T: {"guard": "aprpotus_blackout", "ts": "2026-12-03T16:25:31.628337+00:00"}}

        def ex(rows, bot=None):
            c = self.ctx(self.sel(), rows, bot=bot)
            c["released"] = rel
            return why.explain(self.T, c)
        r = ex([self.cyc(want=175)])
        self.assertEqual((r["binding"], r["why"], r["fix"], r["dark"]),
                         ("released", "selected, just let go: the approval rating's morning "
                                      "stand-down (until 16:25Z); its first cycles back place again",
                          "none: it rests again within a few cycles", True))
        self.assertEqual(ex(None)["binding"], "released")         # no cycle row since
        # what the guard's end cannot explain keeps its own reason
        self.assertEqual(ex([self.cyc(want=0, room=0)])["binding"], "no_room")
        self.assertEqual(ex([self.cyc(want=0)])["binding"], "want_zero")
        self.assertEqual(ex([self.cyc(bid=5), self.cyc()])["binding"], "quoting")
        # one of the bot's own holds that ended within the grace (asked at its start)
        seen = []

        def hold_reason(t, ts):
            seen.append(ts)
            return "the sweep breaker holds its event to 16:25Z" if ts <= self.NOW.timestamp() - 300 else None
        r = why.explain(self.T, self.ctx(self.sel(), [self.cyc(want=10)],
                                         bot=SimpleNamespace(hold_reason=hold_reason)))
        self.assertEqual((r["binding"], r["why"]),
                         ("released", "selected, just let go: the sweep breaker holds its event to "
                                      "16:25Z (ended within the last 10 min); its first cycles back "
                                      "place again"))
        self.assertEqual(seen, [self.NOW.timestamp(), self.NOW.timestamp() - why.RELEASE_GRACE_MIN * 60])
        self.assertEqual(why.REASON_LABEL["released"], "just let go by a guard or hold")

    def test_a_market_gone_from_the_candidates_is_not_screened(self):
        # 2026-12-03: markets the refresh stopped screening (a "gone" row:
        # KX30YMORTW's) read "gone -- see the bot's log", needing a look
        r = why.explain(self.T, self.ctx({"decision": "gone", "prev": "selected",
                                          "ts": "2026-12-03T16:20:00.500000+00:00"}))
        self.assertEqual((r["binding"], r["fix"], r["decision"]),
                         ("not_screened", "none, if its program is over; otherwise the next "
                                          "refresh screens it", "gone"))
        self.assertEqual([x for n, x in r["steps"] if n == "screen"],
                         ["left the candidates at 2026-12-03T16:20Z (was selected)"])

    def test_the_open_scan_tiers_slots_in_words(self):
        r = why.explain(self.T, self.ctx(self.sel(decision="scan_top_n")))
        self.assertEqual((r["binding"], r["why"], r["fix"]),
                         ("scan_top_n", "the open-scan tier's slots went to markets that earn "
                                        "more", "none"))

    def test_a_politics_pause_relights_and_out_for_good_is_by_design(self):
        t = "KXZZP-26DEC31"
        e = {"why": "a 6c move on 400 contracts", "at": "2026-12-03T15:00:00Z"}
        for entry, want in (
                (dict(e, until="2026-12-03T18:00:00Z"),
                 ("news_pause", "the Politics news rule paused it to 2026-12-03 18:00Z",
                  "none: it relights at that time")),
                (e, ("news_out", "the Politics news rule has it out for good (its news moves it)",
                     "none: out on purpose (your 11/28 rule); IMM_POLITICS_NEWS_KEEP=KXZZP puts "
                     "it back"))):
            with mock.patch.object(imm, "POLITICS_AUTO_SERIES", {"KXZZP"}), \
                    mock.patch.object(imm, "POLITICS_NEWS_PAUSE_H", 0), \
                    mock.patch.object(imm, "politics_news_out",
                                      lambda s, now_ts=None, x=entry: x if s == "KXZZP" else None):
                r = why.explain(t, self.ctx(t=t))
            self.assertEqual((r["binding"], r["why"], r["fix"]), want)
        self.assertEqual(why.REASON_LABEL["news_out"], "news-driven out")

    def test_the_cycles_say_which_way_it_rests_nothing(self):
        def b(row):
            return why.explain(self.T, self.ctx(self.sel(), [row]))["binding"]
        self.assertEqual(b(self.cyc(want=10)), "not_resting")
        self.assertEqual(b(self.cyc(want=0)), "want_zero")
        self.assertEqual(b(self.cyc(want=0, room=0)), "no_room")
        self.assertEqual(b(self.cyc(ro=1)), "reduce_only")
        self.assertEqual(why.explain(self.T, self.ctx(self.sel()))["binding"], "not_worked")


class TestDarkList(unittest.TestCase):
    def test_reasons_that_need_a_decision_first_and_worth_a_look_counted_whole(self):
        res = {
            "KXA-1": {"binding": "no_room", "why": "caps", "fix": "your call: the event cap",
                      "est_per_day": 1.5, "pool_per_day": 9.0},
            "KXA-2": {"binding": "no_room", "why": "caps", "fix": "your call: the event cap",
                      "est_per_day": 0.5, "pool_per_day": 3.0},
            "KXB-1": {"binding": "guard:rt_fair", "why": "rt", "fix": "none: it clears by itself",
                      "est_per_day": 50.0, "pool_per_day": 60.0},
            "KXC-1": {"binding": "payout_floor", "why": "floor", "fix": "none: the playbook",
                      "est_per_day": 2.0, "pool_per_day": 4.0},
            "KXD-1": {"binding": "quoting", "why": "quoting", "fix": "none", "est_per_day": 9.0},
        }
        ctx = {"decisions": {t: {} for t in res}, "snap_ts": "2026-12-03T16:02:17+00:00",
               "cycle_newest": "2026-12-03T16:25:00Z"}

        def explain(t, c):
            r = dict(res[t], ticker=t)
            r["dark"] = r["binding"] != "quoting"
            return r
        with mock.patch.object(why, "context", lambda now, tk, minutes: ctx), \
                mock.patch.object(why, "explain", explain):
            d = why.dark_list(datetime(2026, 12, 3, 16, 30, tzinfo=timezone.utc))
        self.assertEqual((d["n_screened"], d["n_dark"], d["n_look"], d["look_usd"]), (5, 4, 1, 1.0))
        self.assertEqual([g["code"] for g in d["by_reason"]], ["no_room", "guard:rt_fair", "payout_floor"])
        g = d["by_reason"][0]
        self.assertEqual((g["n"], g["n_look"], g["est_per_day"], g["deliberate"], g["label"]),
                         (2, 1, 2.0, False, "caps full"))
        self.assertEqual([m["ticker"] for m in g["markets"]], ["KXA-1", "KXA-2"])
        self.assertEqual(d["by_reason"][1]["label"], "a guard holds it: its fair gate (rt_fair) stands it aside")
        self.assertTrue(d["by_reason"][1]["deliberate"])
        self.assertIn("DARK MARKETS: 4 of the 5 screened", why.dark_text(d))

    def test_gone_markets_leave_the_count_and_a_groups_fixes_that_differ(self):
        fix = ("none: your rule (12/03), one person or office decides it when it chooses; to "
               "quote it anyway: python imm_info_risk.py --keep {} --why \"...\" (it is on the "
               "Monday list)")
        res = {
            "KXR-1": {"binding": "info_risk", "why": "the info-risk gate holds it: a pick",
                      "fix": fix.format("KXR"), "est_per_day": 3.0, "pool_per_day": 5.0},
            "KXS-1": {"binding": "info_risk", "why": "the info-risk gate holds it: runs or quits",
                      "fix": fix.format("KXS"), "est_per_day": 1.0, "pool_per_day": 2.0},
            "KXT-1": {"binding": "hold", "why": "the sweep breaker holds it",
                      "fix": "none: it clears by itself when the hold ends", "est_per_day": 2.0},
            "KXU-1": {"binding": "mixed", "why": "u", "fix": "none: a", "est_per_day": 2.0},
            "KXU-2": {"binding": "mixed", "why": "u", "fix": "your call: b", "est_per_day": 1.0},
        }
        decisions = {t: {"decision": "selected"} for t in res}
        decisions["KXGONE-1"] = {"decision": "gone", "prev": "selected"}
        ctx = {"decisions": decisions, "snap_ts": "2026-12-03T16:02:17+00:00",
               "cycle_newest": "2026-12-03T16:25:00Z"}

        def explain(t, c):
            self.assertNotEqual(t, "KXGONE-1")                    # not screened now: not asked
            return dict(res[t], ticker=t, dark=True)
        with mock.patch.object(why, "context", lambda now, tk, minutes: ctx), \
                mock.patch.object(why, "explain", explain):
            d = why.dark_list(datetime(2026, 12, 3, 16, 30, tzinfo=timezone.utc))
        self.assertEqual((d["n_screened"], d["n_dark"], d["n_look"]), (5, 5, 2))
        g = {x["code"]: x for x in d["by_reason"]}
        # two series: the reason's fix, not the first market's --keep line
        self.assertEqual((g["info_risk"]["why"], g["info_risk"]["fix"], g["info_risk"]["deliberate"]),
                         (None, why.GROUP_FIX["info_risk"], True))
        self.assertEqual((g["hold"]["why"], g["hold"]["fix"], g["hold"]["deliberate"]),
                         ("the sweep breaker holds it", "none: it clears by itself when the hold "
                                                        "ends", True))
        # one market needs a decision: the group does, and shows that fix
        self.assertEqual((g["mixed"]["why"], g["mixed"]["fix"], g["mixed"]["deliberate"]),
                         ("u", "your call: b", False))
        self.assertEqual(d["by_reason"][0]["code"], "mixed")


if __name__ == "__main__":
    unittest.main()
