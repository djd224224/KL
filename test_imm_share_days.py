"""imm_share_days: the bot's share of Kalshi's incentive programs per ET day."""
import imm_test_sandbox  # never the live run-logs: imm_dashboard reaches incentive_mm
imm_test_sandbox.install()
import contextlib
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
        self.assertEqual(dict(zip(S.FIELDS, out["2026-01-01"])),
                         {"mkts": 2, "of_mkts": 3, "evs": 1, "of_evs": 2, "rew": 4.0, "pool": 30.0, "pool_evs": 25.0, "pool_mkts": 25.0})

    def test_the_dollars_of_our_events_and_of_our_markets(self):
        """Our event's dollars take in its markets we earned nothing on; another day's or event's stay out."""
        progs = [("KXA-1-X", program((0, 2, 20))), ("KXB-1-X", program((0, 1, 100))), ("KXA-1-Y", program((0, 1, 5))),
                 ("KXA-2-X", program((0, 1, 40)))]
        out = S.shares(progs, [day(0, KXA_1_X=2.0), day(1)])
        self.assertEqual([v[4:] for v in out.values()], [[2.0, 155.0, 15.0, 10.0], [0, 10.0, 0, 0]])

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
        self.assertEqual(out["d"], {d: [1, 2, 1, 2, 2.0, 20.0, 10.0, 10.0] for d in ("2026-01-01", "2026-01-02")})

    def test_kept_until_the_list_is_written_again(self):
        first = S.share_days(self.dash)
        with mock.patch.object(S, "shares", side_effect=AssertionError("worked out again")):
            self.assertEqual(S.share_days(self.dash), first)
        self.list({"KXA-1-X": program((0, 4, 40))}, T0 + 3.4 * DAY)
        self.assertEqual(S.share_days(self.dash)["d"]["2026-01-03"], [1, 1, 1, 1, 2.0, 10.0, 10.0, 10.0])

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


if __name__ == "__main__":
    unittest.main()
