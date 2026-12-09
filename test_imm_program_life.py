"""Tests for imm_program_life.py -- how long a series' reward programs pay and how
often they come back, for the IMM daily review (12/05; Jack: "Do this task here", on
"Review: price enrolment ideas over the program's life"). Every test writes its own
reward_programs.json in a temp dir: nothing reads or writes the live run-logs, and
no expectation moves with the clock (the cases sit at fixed instants)."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import imm_test_sandbox  # noqa: E402  first, before any KL module: never the live run-logs
imm_test_sandbox.install()
import imm_program_life as pl  # noqa: E402

H, D = 3600.0, 86400.0
NOW = datetime(2026, 12, 5, 9, 30, tzinfo=timezone.utc).timestamp()        # 04:30 ET 12/05: the 12/04 review
BOOST_END = datetime(2026, 12, 6, 5, 0, tzinfo=timezone.utc).timestamp()   # 12-06 00:00 ET


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rec(periods, reward: int, paid: bool = False) -> dict:
    """A market's record as imm_reward_recon.refresh_programs writes it."""
    ps = [[a, b, paid] for a, b in periods]
    return {"start": ps[0][0], "end": ps[-1][1], "paid": paid, "reward": reward, "periods": ps}


ISM_OCT = ("2026-10-05T16:02:27.76729Z", "2026-10-11T03:59:59.999999Z")   # Kalshi's own stamps, 5-digit fraction too
SA_OCT = ("2026-09-30T17:02:12.98372Z", "2026-10-04T03:59:59.999999Z")


def programs_1205() -> dict:
    """The 12/05 cases as the live file held them that morning (read 12/05): ISM's and
    South Africa's records as written, to the microsecond; OpenAI's ladder simplified to
    2 markets and one program a week, back to back, since 9/30 (the file's 8 markets
    hold 16 programs since 9/29 00:46Z)."""
    out = {}
    for i in range(15):   # ISM services: a $300 listing boost to 12/06 05:00Z, after one $1,500 October program
        out[f"KXUSISMSERV-27JAN07-T5{i:02d}"] = _rec([("2026-12-04T18:01:19Z", "2026-12-06T05:00:00Z")], 200000)
        out[f"KXUSISMSERV-26NOV04-T5{i:02d}"] = _rec([ISM_OCT], 1000000, True)
    for i in range(10):   # South Africa's trade balance (the 12/01 review said "Saudi"): its 2nd program since 9/30
        out[f"KXSATRADEBAL-26DEC31-T{i}"] = _rec([("2026-12-01T20:00:52Z", "2026-12-06T05:00:00Z")], 800000)
        out[f"KXSATRADEBAL-26OCT30-T{i}"] = _rec([SA_OCT], 600000, True)
    weeks = [(_iso(BOOST_END + 3 * D - (k + 1) * 7 * D), _iso(BOOST_END + 3 * D - k * 7 * D))
             for k in reversed(range(10))]
    for m in ("27FEB01", "27APR01"):   # OpenAI's agent ladder: a program every week, back to back, since 9/30
        out[f"KXOAIPERSONALAGENT-27JAN01-{m}"] = _rec(weeks, 950000)
    out["KXRAIN-26OCT-T1"] = _rec([("2026-10-20T04:00:00Z", "2026-10-29T08:00:00Z")], 100000)
    out["KXRAINNYC-26DEC05-T1"] = _rec([("2026-12-04T05:00:00Z", "2026-12-06T05:00:00Z")], 100000)
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.path = os.path.join(self.root, pl.FILE_NAME)
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(programs_1205(), fh)

    def lives(self, *series):
        lives, err = pl.life_for(series, self.path, NOW)
        self.assertIsNone(err)
        return lives


class LoadTests(Base):
    def test_only_the_wanted_series_and_never_a_longer_name(self):
        recs, err = pl.load(["KXRAIN", "KXUSISMSERV"], self.path)
        self.assertIsNone(err)
        self.assertEqual([t for t, _r in recs["KXRAIN"]], ["KXRAIN-26OCT-T1"])     # not KXRAINNYC's market
        self.assertEqual(len(recs["KXUSISMSERV"]), 30)
        self.assertNotIn("KXSATRADEBAL", recs)

    def test_a_file_it_cannot_read_is_an_error_never_no_program(self):
        recs, err = pl.load(["KXRAIN"], os.path.join(self.root, "nope.json"))
        self.assertEqual((dict(recs), err), ({}, "nope.json unreadable (FileNotFoundError)"))
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("[1, 2]")
        self.assertEqual(pl.load(["KXRAIN"], self.path)[1], f"{pl.FILE_NAME} is not a JSON object")
        self.assertEqual(pl.life_for(["KXRAIN"], self.path, NOW), ({}, f"{pl.FILE_NAME} is not a JSON object"))
        self.assertEqual(pl.load([], self.path)[1], None)                         # nothing wanted: nothing read

    def test_a_broken_record_is_skipped(self):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write('{"KXRAIN-1-T1": {"reward": 10000, "periods": [["2026-10-01T00:00:00Z", "2026-10-02T00:00:00Z"'
                     ', true]]}, "KXRAIN-2-T1": {"reward": 1')
        recs, err = pl.load(["KXRAIN"], self.path)
        self.assertIsNone(err)
        self.assertEqual([t for t, _r in recs["KXRAIN"]], ["KXRAIN-1-T1"])

    def test_the_sandbox_keeps_its_default_off_the_live_folder(self):
        self.assertFalse(imm_test_sandbox.is_live(pl.default_path()), pl.default_path())


class SummaryTests(Base):
    def test_periods_pay_the_reward_over_their_own_length(self):
        per = pl.periods_of([("KXUSISMSERV-27JAN07-T500", programs_1205()["KXUSISMSERV-27JAN07-T500"]),
                             ("KXA-1-T1", {"start": "2026-10-01T00:00:00Z", "end": "2026-10-03T00:00:00Z",
                                           "reward": 100000})])                    # no periods: its window
        self.assertEqual([p[1] for p in per], ["KXUSISMSERV-27JAN07", "KXA-1"])
        self.assertAlmostEqual(per[0][4], 20.0 * D / (BOOST_END - pl._ts("2026-12-04T18:01:19Z")))
        self.assertAlmostEqual(per[1][4], 5.0)

    def test_ism_services_is_a_listing_boost(self):
        life = self.lives("KXUSISMSERV")["KXUSISMSERV"]
        now, h = life["now"], life["history"]
        self.assertEqual((now["markets"], now["events"], now["pool_day"]), (15, 1, 205.84))  # the scan's $205.84
        self.assertEqual((now["ends_first"], now["ends_last"]), (BOOST_END, BOOST_END))
        self.assertAlmostEqual(now["left_usd"], 205.84 * 19.5 / 24, delta=0.01)
        self.assertEqual((h["programs"], h["days"], h["days_paid"], h["young"]), (2, 60.7, 6.1, False))
        self.assertEqual(h["since"], pl._ts(ISM_OCT[0]))                          # its first program, in 90 days
        self.assertAlmostEqual(h["paid_usd"], 1500 + 205.84 * (NOW - pl._ts("2026-12-04T18:01:19Z")) / D, delta=0.02)
        self.assertAlmostEqual(h["avg_day"], h["paid_usd"] * D / (NOW - h["since"]), delta=0.01)
        self.assertEqual(h["share_paid"], 0.101)

    def test_the_openai_ladder_pays_every_day(self):
        life = self.lives("KXOAIPERSONALAGENT")["KXOAIPERSONALAGENT"]
        self.assertAlmostEqual(life["now"]["pool_day"], 190 / 7, places=2)
        self.assertEqual(life["now"]["ends_last"], BOOST_END + 3 * D)
        h = life["history"]
        self.assertEqual((h["programs"], h["share_paid"]), (10, 1.0))
        self.assertAlmostEqual(h["avg_day"], 190 / 7, places=2)
        self.assertIsNone(pl.check("KXOAIPERSONALAGENT", life, NOW))
        self.assertEqual(pl.reasons(life, NOW), [])

    def test_a_series_nothing_pays_now(self):
        life = self.lives("KXRAIN")["KXRAIN"]
        self.assertNotIn("now", life)
        self.assertEqual((life["last_end"], life["next_start"]), (pl._ts("2026-10-29T08:00:00Z"), None))
        self.assertEqual(pl.reasons(life, NOW), ["no program pays it now (the last ended 10-29 04:00 ET)"])
        self.assertEqual(pl.check("KXRAIN", life, NOW),
                         "KXRAIN: no program pays it now (the last ended 10-29 04:00 ET). Price the plan on the next "
                         "90 days -- ~$0.22/day of listed pool: its 46-day average of $0.22/day -- not today's $/day, "
                         "or say why it will keep paying")
        self.assertIn("next 90d: pool ~$0.22/day (the average: nothing pays now)", pl.text(life, NOW))
        self.assertEqual(self.lives("KXNOSUCH")["KXNOSUCH"], {"markets": 0, "periods": 0})

    def test_a_new_series_is_averaged_over_30_days_and_called_new(self):
        # $30 paid over one day, 5.4 days ago: averaged over 30 days, not its 5, so a listing wave
        # does not average at its own rate
        life = pl.summarize([("KXNEW-1-T1", _rec([("2026-11-30T00:00:00Z", "2026-12-01T00:00:00Z")], 300000))],
                            NOW)
        h = life["history"]
        self.assertEqual((h["young"], h["seen"], h["days"], h["avg_day"], h["share_paid"]), (True, 5.4, 30.0, 1.0,
                                                                                               0.033))
        self.assertEqual(pl.reasons(life, NOW), ["no program pays it now (the last ended 11-30 19:00 ET)"])
        self.assertIn("5d of history (its first program 11-29: new, so averaged over 30d): 1 program(s), 1.0d paid "
                      "(3%), $30 = $1.00/day averaged", pl.text(life, NOW))
        self.assertEqual(pl.history_short(life), "30d: 1 progs, 3% paid, $1.00/day avg (new: first 11-29)")

    def test_history_stops_at_90_days(self):
        # $1/day from 100 to 80 days ago: only its last 10 days fall in the window
        life = pl.summarize([("KXOLD-1-T1", _rec([(_iso(NOW - 100 * D), _iso(NOW - 80 * D))], 200000))], NOW)
        h = life["history"]
        self.assertEqual((h["days"], h["since"], h["days_paid"], h["paid_usd"], h["young"]),
                         (90.0, NOW - 90 * D, 10.0, 10.0, False))
        self.assertEqual(pl._history_words(h), "90d of history: 1 program(s), 10.0d paid (11%), $10 = $0.11/day averaged")


class ForwardTests(Base):
    def test_the_next_90_days_are_what_pays_now_then_the_average(self):
        lives = self.lives("KXUSISMSERV", "KXOAIPERSONALAGENT", "KXRAIN", "KXNOSUCH")
        ism = lives["KXUSISMSERV"]
        left_d = (BOOST_END - NOW) / D
        want = (ism["now"]["left_usd"] + (90 - left_d) * ism["history"]["avg_day"]) / 90
        self.assertEqual(pl.forward(ism, NOW), round(want, 2))
        self.assertEqual(pl.forward(ism, NOW), 28.51)                     # not today's $205.84
        self.assertEqual(pl.forward(lives["KXOAIPERSONALAGENT"], NOW), 27.14)
        self.assertEqual(pl.forward(lives["KXRAIN"], NOW), 0.22)          # nothing now: the average alone
        self.assertIsNone(pl.forward(lives["KXNOSUCH"], NOW))
        self.assertIsNone(pl.forward(None, NOW))
        # a program paying past the 90 days counts 90 days of it
        long_ = pl.with_scan({"markets": 0, "periods": 0}, 10.0, NOW + 200 * D, NOW)
        self.assertEqual(pl.forward(long_, NOW), 10.0)
        self.assertEqual(pl.reasons(long_, NOW), [])

    def test_a_series_that_re_lists_is_not_short_lived_for_ending_soon(self):
        # 2.5 days on, the ladder's program ends in 31.5h, but a program paid it on every one of its days
        later = NOW + 2.5 * D
        oai = pl.life_for(["KXOAIPERSONALAGENT"], self.path, later)[0]["KXOAIPERSONALAGENT"]
        self.assertEqual(oai["now"]["ends_last"] - later, 31.5 * H)
        self.assertEqual(oai["history"]["share_paid"], 1.0)
        self.assertEqual(pl.reasons(oai, later), [])
        self.assertIsNone(pl.check("KXOAIPERSONALAGENT", oai, later))
        # a new series ending as soon is flagged: nothing yet says it re-lists
        new = pl.summarize([("KXNEW-1-T1", _rec([(_iso(NOW - 10 * D), _iso(NOW + 20 * H))], 1000000))], NOW)
        why = pl.reasons(new, NOW)
        self.assertEqual(why[0], "everything paying it now ends by 12-06 00:30 ET (12-06 05:30Z), 20h from now, and "
                                 "it is new (its first program 11-25)")
        self.assertTrue(why[1].startswith("today's $9/day comes to ~$"), why[1])
        self.assertTrue(why[1].endswith("over the next 90 days (new: its 10 days of programs averaged over 30)"), why[1])

    def test_a_boost_is_judged_on_the_next_90_days(self):
        lives = self.lives("KXUSISMSERV", "KXOAIPERSONALAGENT")
        self.assertEqual(pl.reasons(lives["KXUSISMSERV"], NOW)[1],
                         "today's $206/day is a short boost (~$28.51/day over the next 90 days)")
        self.assertFalse([w for w in pl.reasons(lives["KXOAIPERSONALAGENT"], NOW) if "boost" in w])


class ScanTests(Base):
    def test_a_program_listed_after_the_file_was_written(self):
        life = pl.with_scan(self.lives("KXRAIN")["KXRAIN"], 50.0, NOW + 30 * H, NOW)
        self.assertEqual(life["now"], {"markets": None, "events": None, "pool_day": 50.0, "ends_first": NOW + 30 * H,
                                       "ends_last": NOW + 30 * H, "left_usd": 62.5, "from_scan": True})
        self.assertIn("(from the hourly scan: listed after reward_programs.json was written)", pl.text(life, NOW))
        self.assertEqual(pl.reasons(life, NOW),
                         ["everything paying it now ends by 12-06 10:30 ET (12-06 15:30Z), 30h from now, and it paid "
                          "on only 20% of its last 46 days",
                          "today's $50/day is a short boost (~$0.91/day over the next 90 days)"])
        fresh = pl.with_scan({"markets": 0, "periods": 0}, 50.0, NOW + 30 * H, NOW)      # nothing in the file
        self.assertEqual(pl.check("KXNEW", fresh, NOW),
                         "KXNEW: everything paying it now ends by 12-06 10:30 ET (12-06 15:30Z), 30h from now, and "
                         "nothing before it is on record; today's $50/day comes to ~$0.69/day over the next 90 days "
                         "(nothing on record to average after it ends). Price the plan on the next 90 days -- "
                         "~$0.69/day of listed pool: what pays now until it ends, then nothing, as it has no history "
                         "-- not today's $/day, or say why it will keep paying")
        self.assertIn("next 90d: pool ~$0.69/day (what pays now until it ends, then nothing on record)",
                      pl.text(fresh, NOW))
        # five days of $50/day and nothing after is still ~$2.78/day over 90 days
        five = pl.with_scan({"markets": 0, "periods": 0}, 50.0, NOW + 5 * D, NOW)
        self.assertTrue(pl.check("KXNEW", five, NOW).startswith(
            "KXNEW: today's $50/day comes to ~$2.78/day over the next 90 days (nothing on record to average after "
            "it ends). "))

    def test_a_newer_program_carries_the_end(self):
        life = pl.with_scan(self.lives("KXUSISMSERV")["KXUSISMSERV"], 205.84, BOOST_END + 7 * D, NOW)
        self.assertEqual((life["now"]["ends_last"], life["now"]["file_end"]), (BOOST_END + 7 * D, BOOST_END))
        self.assertAlmostEqual(life["now"]["left_usd"], 205.84 * (19.5 / 24 + 7), delta=0.02)
        self.assertEqual(pl.reasons(life, NOW),                     # no longer ending in 48h; still a short boost
                         ["today's $206/day is a short boost (~$42.42/day over the next 90 days)"])
        self.assertIn("a newer program", pl.text(life, NOW))
        # the newer program's pool is the scan's: what pays now, and value()'s basis, as the scan's x1 is
        life = pl.with_scan(self.lives("KXUSISMSERV")["KXUSISMSERV"], 300.0, BOOST_END + 7 * D, NOW)
        self.assertEqual((life["now"]["pool_day"], life["now"]["file_pool"], life["now"]["left_usd"]),
                         (300.0, 205.84, 2267.25))
        self.assertEqual(pl.value(30.0, 300.0, life, NOW)["x1_90d"], 4.98)
        self.assertIn("a newer program; the file had $206/day)", pl.text(life, NOW, 30.0, 300.0))

    def test_a_scan_that_adds_nothing(self):
        base = self.lives("KXUSISMSERV")["KXUSISMSERV"]
        for pool, end in ((0.0, BOOST_END + D), (205.84, NOW - H), (205.84, None), (205.84, BOOST_END - 3 * H),
                          (205.84, "not a time")):
            self.assertEqual(pl.with_scan(base, pool, end, NOW), base, (pool, end))
        self.assertEqual(pl.with_scan(base, 205.84, _iso(BOOST_END + 7 * D), NOW)["now"]["ends_last"],
                         BOOST_END + 7 * D)                                       # an ISO end, as ideas rows keep it


class WordsTests(Base):
    def test_ends_read_in_et_and_utc(self):
        self.assertEqual(pl.both(BOOST_END), "12-06 00:00 ET (12-06 05:00Z)")
        self.assertEqual((pl.dur(19 * H), pl.dur(3.6 * D), pl.both(None)), ("19h", "3.6d", "n/a"))
        self.assertEqual(pl._event("KXUSISMSERV-27JAN07-T57.0"), "KXUSISMSERV-27JAN07")
        self.assertEqual(pl._event("KXFOO-26DEC"), "KXFOO-26DEC")

    def test_the_line_values_x1_over_the_next_90_days(self):
        life = self.lives("KXUSISMSERV")["KXUSISMSERV"]
        v = pl.value(30.28, 205.84, life, NOW)
        share = 30.28 / 205.84
        self.assertAlmostEqual(v["share"], share, places=4)
        self.assertAlmostEqual(v["x1_left"], share * life["now"]["left_usd"], delta=0.01)
        self.assertAlmostEqual(v["x1_avg"], share * life["history"]["avg_day"], delta=0.01)
        self.assertEqual(v["x1_90d"], round(share * 28.51, 2))
        self.assertEqual((v["x1_left"], v["x1_avg"], v["x1_90d"], v["r90"]), (24.6, 3.96, 4.19, 0.139))  # x1 now 30.28
        self.assertLess(v["x1_90d"], pl.ENROL_BAR)
        txt = pl.text(life, NOW, 30.28, 205.84)
        for want in ("pays $206/day now until 12-06 00:00 ET (12-06 05:00Z), 20h left, $167 of pool left (x1 ~$24.60 "
                     "of it)",
                     "61d of history (since its first program 10-05): 2 program(s), 6.1d paid (10%), $1,633 = "
                     "$26.89/day averaged",
                     "next 90d: pool ~$28.51/day (what pays now until it ends, then the average), x1 ~$4.19/day "
                     "(x1 now x 0.14), under the $5/day bar"):
            self.assertIn(want, txt)
        self.assertTrue(txt.endswith(" [MODELLED]"))
        self.assertEqual(pl.value(0, 205.84, life, NOW), {})
        self.assertEqual(pl.value(5.0, 0, {}, NOW), {})
        oai = self.lives("KXOAIPERSONALAGENT")["KXOAIPERSONALAGENT"]
        self.assertEqual(pl.value(6.2, 190 / 7, oai, NOW)["x1_90d"], 6.2)                 # it pays every day: x1 holds
        self.assertIn("x1 ~$6.20/day (x1 now x 1.00), clears the $5/day bar", pl.text(oai, NOW, 6.2, 190 / 7))

    def test_x1_is_carried_on_the_lifes_own_pools(self):
        # 12/05: the file had KXTOURCANCEL at $372/day (its December $170 read for every week), the scan $219/day. x1 is
        # scaled by the life's own next-90-days / now, never x1 over the scan's pool times the file's future
        oai = self.lives("KXOAIPERSONALAGENT")["KXOAIPERSONALAGENT"]
        self.assertEqual(pl.value(6.2, 15.0, oai, NOW),
                         {"share": 0.2284, "x1_left": 23.64, "x1_avg": 6.2, "x1_90d": 6.2, "r90": 1.0})  # not 11.22
        self.assertIn("pays $27/day now (the hourly scan prices $15/day) until 12-09", pl.text(oai, NOW, 6.2, 15.0))
        self.assertNotIn("the hourly scan prices", pl.text(oai, NOW, 6.2, 25.0))   # within 25%: one pool
        rain = self.lives("KXRAIN")["KXRAIN"]                     # nothing pays now: the scan's pool is the base
        self.assertEqual(pl.value(1.0, 10.0, rain, NOW), {"share": 0.1, "x1_avg": 0.02, "x1_90d": 0.02, "r90": 0.022})

    def test_the_cell(self):
        lives = self.lives("KXUSISMSERV", "KXRAIN", "KXNOSUCH")
        self.assertEqual(pl.short(lives["KXUSISMSERV"], NOW),
                         "to 12-06 00:00 ET (12-06 05:00Z), 20h; 61d: 2 progs, 10% paid, $26.89/day avg; next 90d "
                         "~$28.51/day")
        self.assertEqual(pl.short(lives["KXRAIN"], NOW),
                         "none now; 46d: 1 progs, 20% paid, $0.22/day avg; next 90d ~$0.22/day")
        self.assertEqual(pl.short(lives["KXNOSUCH"], NOW), "none on record")
        self.assertEqual(pl.history_short(lives["KXNOSUCH"]), "")

    def test_the_check_names_the_series_and_its_title(self):
        lives = self.lives("KXUSISMSERV", "KXSATRADEBAL", "KXNOSUCH")
        self.assertEqual(pl.check("KXSATRADEBAL", lives["KXSATRADEBAL"], NOW, title="South Africa Trade Balance"),
                         "KXSATRADEBAL (South Africa Trade Balance): everything paying it now ends by 12-06 00:00 ET "
                         "(12-06 05:00Z), 20h from now, and it paid on only 11% of its last 66 days; today's $183/day "
                         "is a short boost (~$20.53/day over the next 90 days). Price the plan on the next 90 days -- "
                         "~$20.53/day of listed pool: what pays now until it ends, then its 66-day average of "
                         "$19.05/day -- not today's $/day, or say why it will keep paying")
        self.assertEqual(pl.check("KXNOSUCH", lives["KXNOSUCH"], NOW),
                         "KXNOSUCH: no program on record for it, now or in reward_programs.json's history: an "
                         "enrolment buys nothing until one lists, so say why one will")
        # 3 days later the boost has ended: nothing pays it
        later = pl.life_for(["KXUSISMSERV"], self.path, NOW + 3 * D)[0]["KXUSISMSERV"]
        self.assertEqual(pl.reasons(later, NOW + 3 * D), ["no program pays it now (the last ended 12-06 00:00 ET)"])


class _PinnedClock:
    """pl.time with time() pinned; every other attribute is the real module (the
    project's clock pin: never freeze time globally)."""
    def __init__(self, now: float):
        self._now = now

    def time(self) -> float:
        return self._now

    def __getattr__(self, name):
        return getattr(time, name)


class PeriodRewardTests(Base):
    """Each period pays its own reward, period_rewards[i] (imm_reward_recon, c5ebae0),
    else the record's one `reward` (12/08; Jack: "Yes, switch it"). The record is
    KXTOURCANCEL's as the 12/05 file held it: three weeks that paid $100, $85 and $170,
    with `reward` its newest program's $170."""
    WEEKS = [("2026-11-01T00:00:00Z", "2026-11-08T00:00:00Z"), ("2026-11-08T00:00:00Z", "2026-11-15T00:00:00Z"),
             ("2026-11-15T00:00:00Z", "2026-11-22T00:00:00Z")]

    def rec(self, rewards):
        r = _rec(self.WEEKS, 1700000, True)
        if rewards is not None:
            r["period_rewards"] = rewards
        return r

    def week_usd(self, rewards):
        return [round(p[4] * 7, 6) for p in pl.periods_of([("KXTOURCANCEL-LOOP-T10", self.rec(rewards))])]

    def test_each_period_pays_its_own_reward(self):
        self.assertEqual(self.week_usd([1000000, 850000, 1700000]), [100.0, 85.0, 170.0])
        self.assertEqual(self.week_usd([1000000, 0, 1700000]), [100.0, 0.0, 170.0])    # a 0 is its own

    def test_a_period_without_its_own_reward_pays_the_records(self):
        self.assertEqual(self.week_usd([1000000, None, 1700000]), [100.0, 170.0, 170.0])
        for bad in (None, [1000000, 850000], "1000000", {"0": 1000000}):   # missing, not aligned, not a list
            self.assertEqual(self.week_usd(bad), [170.0, 170.0, 170.0], bad)
        no_periods = {"start": "2026-10-01T00:00:00Z", "end": "2026-10-03T00:00:00Z", "reward": 100000,
                      "period_rewards": [50000]}                    # no periods: its window, `reward`
        self.assertAlmostEqual(pl.periods_of([("KXA-1-T1", no_periods)])[0][4], 5.0)

    def test_the_history_pays_what_each_week_paid(self):
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump({"KXTOURCANCEL-LOOP-T10": self.rec([1000000, 850000, 1700000])}, fh)
        h = self.lives("KXTOURCANCEL")["KXTOURCANCEL"]["history"]
        self.assertEqual((h["programs"], h["days_paid"], h["paid_usd"]), (3, 21.0, 355.0))  # not 3 x $170


class CliTests(Base):
    def test_one_line_a_series_and_an_error_exit(self):
        # main() reads the clock: pinned at NOW, while the ISM boost still pays (it ended
        # 12-06 05:00Z, and from then on this line read "no program pays it now")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(pl, "time", _PinnedClock(NOW)):
            rc = pl.main(["KXUSISMSERV", "KXOAIPERSONALAGENT", "--path", self.path])
        self.assertEqual(rc, 0)
        lines = out.getvalue().splitlines()
        self.assertTrue(lines[0].startswith("KXUSISMSERV: "))
        self.assertTrue(lines[1].startswith("  plan check: KXUSISMSERV: everything paying it now ends by"), lines[1])
        self.assertTrue(any(ln.startswith("KXOAIPERSONALAGENT: ") for ln in lines))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pl.main(["KXRAIN", "--path", os.path.join(self.root, "nope.json")]), 1)


if __name__ == "__main__":
    unittest.main()
