"""imm_share_days: the bot's share of Kalshi's incentive programs per ET day."""
import imm_test_sandbox  # never the live run-logs: imm_dashboard reaches incentive_mm
imm_test_sandbox.install()
import ast
import contextlib
import gzip
import io
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from datetime import datetime, timezone
from unittest import mock

import imm_reward_recon
import imm_share_days as S

DAY = 86400
T0 = 1790000000 - 1790000000 % DAY          # a UTC midnight: the days here run midnight to midnight UTC


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def program(*periods):
    """A market's record: (start, end, dollars) per period, in days from T0."""
    return {"start": iso(T0), "end": iso(T0 + DAY), "paid": False, "reward": 1,
            "periods": [[iso(T0 + a * DAY), iso(T0 + b * DAY), False] for a, b, _ in periods],
            "period_rewards": [None if w is None else w * 1e4 for _, _, w in periods]}


def day(n, **rew):
    return (f"2026-01-0{n + 1}", T0 + n * DAY, T0 + (n + 1) * DAY, {t.replace("_", "-"): r for t, r in rew.items()})


class Shares(unittest.TestCase):
    def test_a_period_is_spread_over_the_days_it_runs(self):
        out = S.shares([("KXA-1-X", program((0.5, 2.5, 200)))], [day(0), day(1), day(2), day(3)])
        self.assertEqual({k: v[5] for k, v in out.items()}, {"2026-01-01": 50, "2026-01-02": 100, "2026-01-03": 50})

    def test_markets_and_events_count_once_a_day(self):
        progs = [("KXA-1-X", program((0, 0.5, 10), (0.5, 1, 10))), ("KXA-1-Y", program((0, 1, 5))), ("KXB-1-X", program((0, 1, 5)))]
        out = S.shares(progs, [day(0, KXA_1_X=3.0, KXA_1_Y=1.0)])
        self.assertEqual(dict(zip(S.SHARES, out["2026-01-01"])),
                         {"mkts": 2, "of_mkts": 3, "evs": 1, "of_evs": 2, "rew": 4.0, "pool": 30.0, "pool_evs": 25.0, "pool_mkts": 25.0})

    def test_the_dollars_of_our_events_and_of_our_markets(self):
        """Our event's dollars take in its markets we earned nothing on; another day's or event's stay out."""
        progs = [("KXA-1-X", program((0, 2, 20))), ("KXB-1-X", program((0, 1, 100))), ("KXA-1-Y", program((0, 1, 5))),
                 ("KXA-2-X", program((0, 1, 40)))]
        out = S.shares(progs, [day(0, KXA_1_X=2.0), day(1)])
        self.assertEqual([v[4:] for v in out.values()], [[2.0, 155.0, 15.0, 10.0], [0, 10.0, 0, 0]])

    def test_the_markets_we_earned_nothing_on_for_the_days_asked(self):
        progs = [("KXA-1-X", program((0, 2, 20))), ("KXB-1-X", program((0, 1, 100))), ("KXA-1-Y", program((0, 1, 5), (1, 2, 7)))]
        days, missed = [day(0, KXA_1_X=2.0, KXB_1_X=0), day(1, KXA_1_Y=1.0)], {"2026-01-01": {}}
        out = S.shares(progs, days, missed)
        self.assertEqual(missed, {"2026-01-01": {"KXB-1-X": 100.0, "KXA-1-Y": 5.0}})
        self.assertEqual(out, S.shares(progs, days))

    def test_a_period_that_ends_at_midnight_is_not_the_next_days(self):
        out = S.shares([("KXA-1-X", program((0, 1, 10))), ("KXB-1-X", program((1, 2, 7)))], [day(0), day(1)])
        self.assertEqual([v[1] for v in out.values()], [1, 1])
        self.assertEqual([v[5] for v in out.values()], [10, 7])

    def test_ours_only_where_a_program_paid_that_day(self):
        progs = [("KXA-1-X", program((0, 1, 10))), ("KXB-1-X", program((1, 2, 10)))]
        out = S.shares(progs, [day(0, KXA_1_X=1.0, KXB_1_X=9.0, KXGONE_1_X=9.0)])
        self.assertEqual(out["2026-01-01"], [1, 1, 1, 1, 1.0, 10.0, 10.0, 10.0])

    def test_no_reward_no_periods_and_a_day_without_programs(self):
        progs = [("KXA-1-X", program((0, 1, None))), ("KXB-1-X", {"start": iso(T0), "end": iso(T0), "paid": True, "reward": 0}),
                 ("KXC-1-X", program((0, 0, 5)))]
        self.assertEqual(S.shares(progs, [day(0, KXA_1_X=1.0)]), {})


    def test_a_25_hour_day_takes_its_share(self):
        """2026-11-01, midnight to midnight ET, is 25 hours."""
        a, b, c = (datetime.fromisoformat(s).timestamp() for s in
                   ("2026-11-01T00:00:00-04:00", "2026-11-02T00:00:00-05:00", "2026-11-03T00:00:00-05:00"))
        rec = {"start": iso(a), "end": iso(c), "periods": [[iso(a), iso(c), False]], "period_rewards": [490000]}
        out = S.shares([("KXA-1-X", rec)], [("2026-11-01", a, b, {}), ("2026-11-02", b, c, {})])
        self.assertEqual([v[5] for v in out.values()], [25.0, 24.0])


class Files(unittest.TestCase):
    NO_BOOK = [None] * (len(S.BOOK) + len(S.MISSED))        # the days here are before the position log

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.dash = os.path.join(self.root, "dashboard")
        self.arch = os.path.join(self.dash, S.ARCHIVE)
        os.makedirs(self.arch)
        for n in range(3):
            self.archive(n, {"KXA-1-X": [0, 2.0], "KXB-1-X": [5, 0], "KXC-1-X": [5], "KXD-1-X": [5, None]})
        self.list({"KXA-1-X": program((0, 4, 40)), "KXB-1-X": program((0, 4, 40))}, T0 + 2.4 * DAY)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def archive(self, n, rows):
        with open(os.path.join(self.arch, f"2026-01-0{n + 1}.json"), "w") as f:
            json.dump({"v": 1, "s": T0 + n * DAY, "e": T0 + (n + 1) * DAY, "ok": False, "f": ["pnl", "rew"], "m": rows}, f)

    def list(self, recs, mtime):
        p = os.path.join(self.root, S.PROGRAMS)
        with open(p, "w") as f:
            json.dump(recs, f)
        os.utime(p, (mtime, mtime))

    def test_only_days_over_when_the_list_was_read(self):
        out = S.share_days(self.dash)
        self.assertEqual(out["f"], list(S.FIELDS))
        self.assertEqual(out["asof"], round(T0 + 2.4 * DAY))
        self.assertEqual(out["d"], {d: [1, 2, 1, 2, 2.0, 20.0, 10.0, 10.0] + self.NO_BOOK for d in ("2026-01-01", "2026-01-02")})
        self.assertFalse(os.path.exists(os.path.join(self.dash, S.MISSED_CACHE)))

    def test_kept_until_the_list_is_written_again(self):
        first = S.share_days(self.dash)
        with mock.patch.object(S, "shares", side_effect=AssertionError("worked out again")):
            self.assertEqual(S.share_days(self.dash), first)
        self.list({"KXA-1-X": program((0, 4, 40))}, T0 + 3.4 * DAY)
        self.assertEqual(S.share_days(self.dash)["d"]["2026-01-03"], [1, 1, 1, 1, 2.0, 10.0, 10.0, 10.0] + self.NO_BOOK)

    def test_a_broken_cache_is_worked_out_again(self):
        first = S.share_days(self.dash)
        for junk in ("", "[]", "{}", "null"):
            with open(os.path.join(self.dash, S.CACHE), "w") as f:
                f.write(junk)
            self.assertEqual(S.share_days(self.dash), first)

    def test_the_list_reads_as_json_does(self):
        recs = {"KXA-1-X": program((0, 1, 10)), "KXB-1-X": {"start": iso(T0), "end": iso(T0), "paid": True, "reward": 0},
                "KXC.5-1-é": program((0, 1, 5), (1, 2, None))}
        for text in (json.dumps(recs), json.dumps(recs, ensure_ascii=False)):
            got = dict(S.programs(text.encode("utf-8")))
            self.assertEqual(list(got.values()), list(recs.values()))
        self.assertEqual(list(S.programs(b"{}")), [])

    def test_the_list_as_its_writer_writes_it(self):
        def prog(t, a, b, dollars, kind="liquidity"):
            return {"id": f"{t}{a}{kind}", "market_ticker": t, "start_date": iso(T0 + a * DAY), "end_date": iso(T0 + b * DAY),
                    "period_reward": dollars * 10000, "paid_out": False, "incentive_type": kind}
        rows = [prog("KXA-1-X", 0, 1, 10), prog("KXA-1-X", 1, 2, 30), prog("KXB-1-X", 0, 2, 40), prog("KXV-1-X", 0, 2, 99, "volume")]
        bot = types.ModuleType("incentive_mm")
        bot.build_client = lambda: None
        with mock.patch.dict(sys.modules, {"incentive_mm": bot}), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.multiple(imm_reward_recon, STATUS_DIR=self.root, PROGRAM_CACHE=os.path.join(self.root, S.PROGRAMS),
                                    PROGRAM_HISTORY=os.path.join(self.root, "h.jsonl"), PROGRAM_PAGE_PACE_SECS=0.0,
                                    _program_page=lambda c, p: {"incentive_programs": [] if p.get("status") else rows}):
            self.assertEqual(imm_reward_recon.refresh_programs(), 3)
        with open(os.path.join(self.root, S.PROGRAMS), "rb") as f:
            raw = f.read()
        self.assertEqual(dict(S.programs(raw)), json.loads(raw))
        self.assertEqual(S.shares(S.programs(raw), [day(0, KXA_1_X=1.0), day(1)]),
                         {"2026-01-01": [1, 2, 1, 2, 1.0, 30.0, 10.0, 10.0], "2026-01-02": [0, 2, 0, 2, 0, 50.0, 0, 0]})


class Reasons(unittest.TestCase):
    """The days from 2026-09-07: the book, and why the bot missed the dollars it missed."""
    A = datetime.fromisoformat("2026-09-08T00:00:00-04:00").timestamp()     # 04:00 UTC

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.dash = os.path.join(self.root, "dashboard")
        os.makedirs(os.path.join(self.dash, S.ARCHIVE))
        self.n = 0

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def snap(self, day, *rows, gz=False, tail=""):
        """A UTC day's snapshot file: rows (time, ticker, decision)."""
        p = os.path.join(self.root, S.SNAPSHOTS % day)
        with gzip.open(p + ".gz", "wt") if gz else open(p, "w") as f:
            for hms, t, why in rows:
                f.write(json.dumps({"ts": f"{day}T{hms}Z", "ticker": t, "decision": why, "x": 1}) + "\n")
            f.write(tail)

    def why(self, missed, day=0):
        return S.reasons(self.root, self.A + day * DAY, self.A + (day + 1) * DAY, missed)

    def dash_days(self, count, usd=30.0):
        """`count` ET days from 09-08 on, each with KXA earned and KXB and KXC missed, read the morning after."""
        for n in range(count):
            rows = {"KXA-1-X": [2.0, -5.0, -3.0, 1.0, 400.0, 70], "KXB-1-X": [0, 1.5], "KXZ-1-X": [0.5, None, None, None, 100.0, 5]}
            with open(os.path.join(self.dash, S.ARCHIVE, f"2026-09-{8 + n:02d}.json"), "w") as f:
                json.dump({"s": self.A + n * DAY, "e": self.A + (n + 1) * DAY, "f": ["rew", "pnl", "cr", "cs", "rest", "cts"], "m": rows}, f)
        self.list(count, usd)

    def list(self, count, usd):
        def rec(w):
            a, b = self.A, self.A + count * DAY
            return {"periods": [[iso(a), iso(b), False]], "period_rewards": [w * count * 1e4]}
        p = os.path.join(self.root, S.PROGRAMS)
        self.n += 1
        with open(p, "w") as f:
            json.dump({t: {"start": iso(self.A), **rec(w)} for t, w in (("KXA-1-X", 10), ("KXB-1-X", usd), ("KXC-1-X", 10))}, f)
        os.utime(p, (self.A + count * DAY + 3600 + self.n,) * 2)

    def scan(self, day, *scans, tail=""):
        """A UTC day's gap scans: (time, {series: [(reason, dollars), ...]}) each."""
        with open(os.path.join(self.root, f"{S.SCANS}_{day}.jsonl"), "w") as f:
            for hms, by in scans:
                rows = [{"event": s + "-1", "series": s, "reason": why, "pool": usd} for s, rs in by.items() for why, usd in rs]
                f.write(json.dumps({"ts": f"{day}T{hms}Z", "source": "scan", "ctx": {}, "rows": rows}) + "\n")
            f.write(tail)

    def by_name(self, out, iso):
        return dict(zip(out["f"], out["d"][iso]))

    def test_an_et_day_reads_two_utc_files_and_only_its_own_hours(self):
        self.snap("2026-09-08", ("03:59:59.9", "KXA", "cutoff"), ("04:00:00", "KXA", "extreme_mid"), ("20:00:00", "KXA", "extreme_mid"), gz=True)
        self.snap("2026-09-09", ("03:59:59", "KXA", "payout_floor"), ("04:00:00", "KXA", "manual"), tail='{"ts": "2026-09-09T05:00')
        self.assertEqual(self.why({"KXA": 30.0}), {"extreme_mid": {"KXA": 20.0}, "payout_floor": {"KXA": 10.0}})

    def test_a_market_in_no_snapshot_was_never_a_candidate(self):
        self.snap("2026-09-08", ("12:00:00", "KXA", "cutoff"), ("12:00:00", "KXOURS", "selected"))
        self.assertEqual(self.why({"KXA": 1.0, "KXB": 2.0, "KXC": 4.0}), {"cutoff": {"KXA": 1.0}, S.NEVER: {"KXB": 2.0, "KXC": 4.0}})

    def test_a_series_markets_add_up_under_each_reason(self):
        self.snap("2026-09-08", ("12:00:00", "KXA-1-X", "cutoff"), ("12:00:00", "KXA-2-X", "cutoff"), ("13:00:00", "KXA-2-X", "manual"))
        self.assertEqual(self.why({"KXA-1-X": 1.0, "KXA-2-X": 4.0, "KXA-3-X": 5.0, "KXB-1-X": 7.0}),
                         {"cutoff": {"KXA": 3.0}, "manual": {"KXA": 2.0}, S.NEVER: {"KXA": 5.0, "KXB": 7.0}})

    def test_a_day_with_no_snapshot_has_no_reasons(self):
        self.assertEqual(self.why({"KXA": 1.0}), {})
        self.snap("2026-09-08", ("01:00:00", "KXA", "cutoff"))       # the evening before, ET
        self.assertEqual(self.why({"KXA": 1.0}), {})

    def test_the_groups_add_up_to_the_missed_dollars(self):
        why = {S.NEVER: {"KXA": 6.0, "KXB": 4.0}, "cutoff": {"KXA": 5.0}, "one_sided": {"KXC": 3.0}, "a_new_one": {"KXC": 1.0, "KXD": 1.0}}
        self.assertEqual(S.grouped(why, 20.0), [{"KXA": 6.0, "KXB": 4.0}, {}, {}, {"KXA": 5.0}, {"KXC": 4.0, "KXD": 1.0}])
        self.assertEqual([sum(g.values()) for g in S.grouped(why, 40.0)], [20.0, 0, 0, 10.0, 10.0])     # the list shows more for the day than it did
        for nothing in ({}, None, {"cutoff": {"KXA": 0.0}}, {"cutoff": {}}):
            self.assertIsNone(S.grouped(nothing, 20.0))

    def test_the_names_run_from_each_day_to_the_newest(self):
        def split(**never):
            return [never, {}, {}, {}, {}]
        days = {"2026-09-08": split(KXA=1.0, KXB=5.0), "2026-09-09": split(KXC=2.0), "2026-09-10": split(KXA=3.0, KXC=0.001)}
        got = S.names(days)
        self.assertEqual({k: g[0] for k, g in got.items()},
                         {"2026-09-10": [["KXA", 3.0]], "2026-09-09": [["KXA", 3.0], ["KXC", 2.0]], "2026-09-08": [["KXB", 5.0], ["KXA", 4.0], ["KXC", 2.0]]})
        self.assertEqual([g[1:] for g in got.values()], [[[]] * 4] * 3)
        with mock.patch.multiple(S, TOP=1, STARTS=1):                       # the newest starts, and the first for since inception
            self.assertEqual({k: g[0] for k, g in S.names(days).items()}, {"2026-09-10": [["KXA", 3.0]], "2026-09-08": [["KXB", 5.0]]})
        self.assertEqual(S.names({}), {})

    def test_no_names_from_before_a_day_whose_series_are_not_known(self):
        known, old = [{"KXA": 1.0}, {}, {}, {}, {}], [{S.NO_SERIES: 9.0}, {}, {}, {}, {}]
        self.assertEqual(list(S.names({"2026-09-08": known, "2026-09-09": old, "2026-09-10": known})), ["2026-09-10"])
        self.assertEqual(S.names({"2026-09-08": known, "2026-09-09": old}), {})

    def standing(self, *want, days=()):
        return S.standing(self.root, set(want), list(days))

    def test_standing_is_what_the_newest_scan_to_list_a_series_says(self):
        self.scan("2026-09-08", ("10:00:00", {"KXA": [("blocklisted", 5)], "KXOLD": [("frozen, under payout floor", 5)]}))
        self.scan("2026-09-09", ("10:00:00", {"KXA": [("blocklisted", 5)], "KXC": [("excluded family (open-scan)", 1)]}),
                  ("11:00:00", {"KXA": [("not in allowlist", 5)], "KXB": [("not in allowlist, under payout floor", 5)], "KXD": [("under payout floor", 5)]}),
                  tail='{"ts":"2026-09-09T12:00:00Z","rows":[{"series":"KXA","rea')
        self.assertEqual(self.standing("KXA", "KXB", "KXC", "KXD", "KXOLD", "KXNOWHERE"),
                         {"KXA": "unenrolled", "KXB": "unenrolled", "KXC": "blocked", "KXD": "enrolled", "KXOLD": "blocked"})

    def test_standing_goes_by_the_reason_with_the_most_dollars(self):
        self.scan("2026-09-08", ("10:00:00", {"KXA": [("not in allowlist", 3), ("blocklisted", 2), ("blocklisted", 2)], "KXB": [("not in allowlist", None), ("frozen", 1)]}))
        self.assertEqual(self.standing("KXA", "KXB"), {"KXA": "blocked", "KXB": "blocked"})

    def test_a_series_that_earned_since_its_last_scan_is_enrolled(self):
        self.scan("2026-09-08", ("10:00:00", {"KXA": [("not in allowlist", 5)], "KXB": [("not in allowlist", 5)]}))
        def earned(n, *tickers):
            return ("", self.A + n * DAY, self.A + (n + 1) * DAY, dict.fromkeys(tickers, 1.0), [])
        days = [earned(0, "KXA-1-X", "KXALLQUOTED-1-X"), earned(1, "KXB-1-X")]     # KXA's earning day began before the scan
        self.assertEqual(self.standing("KXA", "KXB", "KXALLQUOTED", days=days), {"KXA": "unenrolled", "KXB": "enrolled", "KXALLQUOTED": "enrolled"})

    def test_standing_reads_no_scan_older_than_its_days(self):
        for n in (8, 9, 10):
            self.scan(f"2026-09-{n:02d}", ("10:00:00", {f"KX{n}": [("blocklisted", 5)]}))
        with mock.patch.object(S, "SCAN_DAYS", 2):
            self.assertEqual(self.standing("KX8", "KX9", "KX10"), {"KX9": "blocked", "KX10": "blocked"})
        self.assertEqual(S.standing(os.path.join(self.root, "none"), {"KXA"}, []), {})

    def test_the_scans_words_are_the_ones_their_writers_use(self):
        src = {}
        for n in ("imm_unquoted.py", "imm_quote_gaps.py"):                  # read, not imported: they set the bot's environment
            with open(os.path.join(os.path.dirname(os.path.abspath(S.__file__)), n), encoding="utf-8") as f:
                src[n] = f.read()
        words = next(ast.literal_eval(x.value) for x in ast.parse(src["imm_unquoted.py"]).body
                     if isinstance(x, ast.Assign) and x.targets[0].id == "BLOCK_WORDS")
        self.assertEqual(S.BLOCKED, tuple(k for k, _ in words))
        self.assertIn(f'return "{S.OUTSIDE}"', src["imm_quote_gaps.py"])

    def test_the_book_and_the_reasons_of_a_day(self):
        self.dash_days(1)
        self.snap("2026-09-08", ("12:00:00", "KXB-1-X", "extreme_mid"), ("12:00:00", "KXA-1-X", "selected"))
        r = self.by_name(S.share_days(self.dash), "2026-09-08")
        self.assertEqual({k: r[k] for k in S.BOOK}, {"pnl": -3.5, "held": -2.0, "rest": 500.0, "rew_all": 2.5, "cts": 75})
        self.assertEqual({k: r[k] for k in S.MISSED}, {"miss_never": 10.0, "miss_extreme": 30.0, "miss_floor": 0, "miss_cutoff": 0, "miss_other": 0})
        self.assertAlmostEqual(r["pool"] - r["pool_mkts"], 40.0)

    def test_the_series_and_their_standing_go_out_with_the_days(self):
        self.dash_days(2)
        self.snap("2026-09-08", ("12:00:00", "KXB-1-X", "extreme_mid"))
        self.snap("2026-09-09", ("12:00:00", "KXB-1-X", "extreme_mid"))
        self.scan("2026-09-09", ("12:00:00", {"KXB": [("under payout floor", 5)], "KXC": [("blocklisted", 5)], "KXQ": [("blocklisted", 5)]}))
        out = S.share_days(self.dash)
        self.assertEqual(out["names"], {"2026-09-09": [[["KXC", 10.0]], [["KXB", 30.0]], [], [], []], "2026-09-08": [[["KXC", 20.0]], [["KXB", 60.0]], [], [], []]})
        self.assertEqual(out["st"], {"KXB": "enrolled", "KXC": "blocked"})
        for iso_, groups in out["names"].items():                           # a list's dollars are its days' own
            for k, g in zip(S.MISSED, groups):
                self.assertAlmostEqual(sum(v for _, v in g), sum(self.by_name(out, d)[k] for d in out["d"] if d >= iso_))

    def test_scans_that_will_not_read_leave_the_rest(self):
        self.dash_days(1)
        self.snap("2026-09-08", ("12:00:00", "KXB-1-X", "cutoff"))
        with open(os.path.join(self.root, f"{S.SCANS}_2026-09-08.jsonl.gz"), "wb") as f:
            f.write(gzip.compress(b"x" * 5000)[:-20])
        with contextlib.redirect_stdout(io.StringIO()) as said:
            out = S.share_days(self.dash)
        self.assertIn("! no standing for the series named", said.getvalue())
        self.assertIsNone(out["st"])
        self.assertEqual(out["names"], {"2026-09-08": [[["KXC", 10.0]], [], [], [["KXB", 30.0]], []]})

    def test_a_day_only_in_the_old_cache_keeps_its_reasons(self):
        self.dash_days(3)
        for n in range(8, 12):
            self.snap(f"2026-09-{n:02d}", ("12:00:00", "KXB-1-X", "cutoff"))
        os.makedirs(os.path.join(self.dash, "cache"), exist_ok=True)
        old = {"2026-09-08": {S.NEVER: 1.0, "cutoff": 1.0}, "2026-09-10": {S.NEVER: 1.0}}
        with open(os.path.join(self.dash, S.MISSED_OLD), "w") as f:
            json.dump(old, f)
        out = S.share_days(self.dash)                                       # two days a build: 09-10 and 09-09
        self.assertEqual([(self.by_name(out, d)["miss_never"], self.by_name(out, d)["miss_cutoff"]) for d in sorted(out["d"])], [(20.0, 20.0), (10.0, 30.0), (10.0, 30.0)])
        self.assertEqual(sorted(out["names"]), ["2026-09-09", "2026-09-10"])
        self.assertNotIn(S.NO_SERIES, out["st"])
        with contextlib.redirect_stdout(io.StringIO()):
            S.main([self.dash, "--backfill", "9"])
        out = S.share_days(self.dash)
        self.assertEqual((self.by_name(out, "2026-09-08")["miss_cutoff"], len(out["names"])), (30.0, 3))
        self.assertEqual(S.read_json(os.path.join(self.dash, S.MISSED_OLD)), old)

    def test_a_build_works_out_the_newest_days_and_a_backfill_the_rest(self):
        self.dash_days(5)
        for n in range(8, 14):
            self.snap(f"2026-09-{n:02d}", ("12:00:00", "KXB-1-X", "cutoff"))
        def done(out):
            return [d for d in sorted(out["d"]) if self.by_name(out, d)["miss_cutoff"] is not None]
        self.assertEqual(done(S.share_days(self.dash)), ["2026-09-11", "2026-09-12"])
        with mock.patch.object(S, "reasons", side_effect=AssertionError("the cached answer stands")):
            self.assertEqual(len(done(S.share_days(self.dash))), 2)
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(S.main([self.dash, "--backfill", "2"]), 0)
        self.assertIn("5 days in", said.getvalue())
        self.assertEqual(done(S.share_days(self.dash)), ["2026-09-09", "2026-09-10", "2026-09-11", "2026-09-12"])

    def test_a_days_reasons_are_read_once_and_follow_the_lists_dollars(self):
        self.dash_days(1)
        self.snap("2026-09-08", ("12:00:00", "KXB-1-X", "cutoff"))
        S.share_days(self.dash)
        self.list(1, 70.0)
        with mock.patch.object(S, "VERSION", S.VERSION + 1), mock.patch.object(S, "reasons", side_effect=AssertionError("read again")):
            r = self.by_name(S.share_days(self.dash), "2026-09-08")
        self.assertEqual((r["miss_cutoff"], r["miss_never"]), (60.0, 20.0))     # 80 missed, still 3 to 1

    def test_a_snapshot_file_that_will_not_read_is_tried_again(self):
        self.dash_days(1)
        with open(os.path.join(self.root, S.SNAPSHOTS % "2026-09-08" + ".gz"), "wb") as f:
            f.write(gzip.compress(b"x" * 5000)[:-20])
        with contextlib.redirect_stdout(io.StringIO()) as said:
            r = self.by_name(S.share_days(self.dash), "2026-09-08")
        self.assertIn("! no reasons for 2026-09-08", said.getvalue())
        self.assertEqual((r["mkts"], r["pnl"], r["miss_never"]), (1, -3.5, None))
        os.remove(os.path.join(self.root, S.SNAPSHOTS % "2026-09-08" + ".gz"))
        self.snap("2026-09-08", ("12:00:00", "KXB-1-X", "cutoff"))
        self.list(1, 30.0)
        self.assertEqual(self.by_name(S.share_days(self.dash), "2026-09-08")["miss_cutoff"], 30.0)

    def test_the_page_asks_for_fields_that_are_there(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(S.__file__)), "imm_dashboard_template.html"), encoding="utf-8") as f:
            page = f.read()
        for k in S.FIELDS + ("blocked: ", "unenrolled: ", "enrolled: "):
            self.assertIn(k if k.endswith(" ") else f'"{k}"', page)


if __name__ == "__main__":
    unittest.main()
