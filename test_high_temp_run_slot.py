"""Run-slot / day-of cutoff rules in high_temp_trading.py (2026-09-29).

high_temp_trading.py is a top-level script that talks to Kalshi on import,
so this test lifts the RUN SLOT block out of the source and executes it
against a fake clock. What it pins down:
  - morning runs trade every city; evening runs only with EVENING_ENABLED=true (off since 2026-11-09);
  - day-run orders expire at the city's own cutoff, never tomorrow;
  - a late run touches only the west cities, until 10:05 LOCAL, across DST;
  - the late run is a no-op when disabled, too late, or fired after 14:00 CT;
  - every cutoff sits at a fixed UTC time all year (Jack 2026-12-02: "pin
    the cutoffs to UTC now"); DAYOF_CUTOFF_CLOCK=local puts the local clock
    back. The run-slot hours stay on the CT clock, like the triggers;
  - no day run before 04:00 CT: it trades nothing, exits and alerts
    (Jack 2026-12-02: "Yes, add the guard").

    python -m unittest test_high_temp_run_slot
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import os
import re
import unittest
from datetime import datetime as _real_datetime, timedelta

import pytz

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "high_temp_trading.py")
CT = pytz.timezone("US/Central")

WEST = {"Los Angeles", "San Francisco", "Seattle", "Las Vegas", "San Diego",
        "Phoenix", "Denver"}
EAST = {"New York City", "Philadelphia", "Miami", "Atlanta", "Washington DC",
        "Boston", "Newark", "Trenton", "Louisville"}


def _read_src():
    with open(SRC, encoding="utf-8") as f:
        return f.read()


def _block():
    src = _read_src()
    start = src.index("CT_TZ = pytz.timezone('US/Central')")
    end = src.index("ACTIVE_CITIES = [c for c in CITY_COORDS")
    end = src.index("\n", end) + 1
    return src[start:end]


def _city_coords():
    """City names in the first `cities` dict of the script (every city the bot knows)."""
    src = _read_src()
    m = re.search(r"^cities = \{\n(.*?)^\}", src, re.S | re.M)
    return re.findall(r'^\s+"([^"]+)":\s+\(', m.group(1), re.M)


def run_block(now_ct, env=None):
    """Execute the RUN SLOT block with the wall clock at `now_ct` (naive CT)."""
    now = CT.localize(now_ct)

    class FakeDT(_real_datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.astimezone(CT).replace(tzinfo=None)

    env = dict(env or {})
    g = {
        "pytz": pytz, "timedelta": timedelta, "datetime": FakeDT,
        "os": type("os", (), {"environ": env}),
        "central_time": now,
        "variable": 1 if now.hour >= 14 else 0,
        "CITY_COORDS": {c: (0.0, 0.0) for c in _city_coords()},
    }
    exec(compile(_block(), SRC, "exec"), g)
    return g


class RunSlotTest(unittest.TestCase):
    def test_knows_24_cities_including_the_four_new_ones(self):
        cities = _city_coords()
        self.assertEqual(len(cities), 24)
        for c in ("San Diego", "Louisville", "Trenton", "Newark"):
            self.assertIn(c, cities)

    def test_morning_runs_trade_everything_until_the_old_cutoffs(self):
        for hhmm in ((5, 2), (7, 2)):
            g = run_block(_real_datetime(2026, 9, 29, *hhmm))
            self.assertEqual(g["RUN_SLOT"], "morning")
            self.assertEqual(set(g["ACTIVE_CITIES"]), set(g["CITY_COORDS"]))
            for c in g["ACTIVE_CITIES"]:
                cut = g["_dayof_cutoff"](c).astimezone(CT)
                want = 9 if c in EAST else 10
                self.assertEqual((cut.date().isoformat(), cut.hour, cut.minute),
                                 ("2026-09-29", want, 5), c)

    def test_winter_first_morning_run_expires_today_not_tomorrow(self):
        # 10:02 UTC = 04:02 CST: the old code rolled these to tomorrow 01:59.
        # Pinned to UTC, Chicago's cutoff is 15:05 UTC = 09:05 CST in winter.
        g = run_block(_real_datetime(2026, 11, 10, 4, 2))
        self.assertEqual(g["RUN_SLOT"], "morning")
        cut = g["_dayof_cutoff"]("Chicago").astimezone(CT)
        self.assertEqual((cut.day, cut.hour, cut.minute), (10, 9, 5))

    def test_late_morning_run_skips_cities_near_their_cutoff(self):
        g = run_block(_real_datetime(2026, 9, 29, 8, 50))   # East cutoff 09:05 CT
        self.assertEqual(g["RUN_SLOT"], "morning")
        self.assertFalse(EAST & set(g["ACTIVE_CITIES"]))
        self.assertIn("Chicago", g["ACTIVE_CITIES"])

    def test_scheduled_late_run_summer(self):
        g = run_block(_real_datetime(2026, 9, 29, 9, 7), {"KXHIGH_RUN_SLOT": "west_late"})
        self.assertEqual(g["RUN_SLOT"], "west_late")
        self.assertEqual(set(g["ACTIVE_CITIES"]), WEST)
        ct = {c: g["_dayof_cutoff"](c).astimezone(CT).strftime("%H:%M") for c in WEST}
        self.assertEqual(ct["Los Angeles"], "12:05")    # 10:05 PDT
        self.assertEqual(ct["San Diego"], "12:05")
        self.assertEqual(ct["Phoenix"], "12:05")        # 10:05 MST = PDT in summer
        self.assertEqual(ct["Denver"], "11:05")         # 10:05 MDT

    def test_scheduled_late_run_winter(self):
        # Pinned to UTC: 10:05 on each city's summer clock.
        g = run_block(_real_datetime(2026, 11, 10, 8, 7), {"KXHIGH_RUN_SLOT": "west_late"})
        self.assertEqual(set(g["ACTIVE_CITIES"]), WEST)
        ct = {c: g["_dayof_cutoff"](c).astimezone(CT).strftime("%H:%M") for c in WEST}
        self.assertEqual(ct["Seattle"], "11:05")        # 17:05 UTC = 09:05 PST
        self.assertEqual(ct["Phoenix"], "11:05")        # 10:05 MST, no DST: unchanged
        self.assertEqual(ct["Denver"], "10:05")         # 16:05 UTC = 09:05 MST

    def test_scheduled_late_run_winter_local_clock(self):
        g = run_block(_real_datetime(2026, 11, 10, 8, 7),
                      {"KXHIGH_RUN_SLOT": "west_late", "DAYOF_CUTOFF_CLOCK": "local"})
        self.assertEqual(set(g["ACTIVE_CITIES"]), WEST)
        ct = {c: g["_dayof_cutoff"](c).astimezone(CT).strftime("%H:%M") for c in WEST}
        self.assertEqual(ct["Seattle"], "12:05")        # 10:05 PST
        self.assertEqual(ct["Phoenix"], "11:05")        # 10:05 MST
        self.assertEqual(ct["Denver"], "11:05")

    def test_unlabeled_run_after_9_ct_is_held_to_west_rules(self):
        g = run_block(_real_datetime(2026, 9, 29, 10, 6))
        self.assertEqual(g["RUN_SLOT"], "west_late")
        self.assertEqual(set(g["ACTIVE_CITIES"]), WEST)

    def test_drifted_late_run_drops_cities_inside_min_lead(self):
        g = run_block(_real_datetime(2026, 9, 29, 10, 50), {"KXHIGH_RUN_SLOT": "west_late"})
        self.assertNotIn("Denver", g["ACTIVE_CITIES"])  # 11:05 CT is 15 min away
        self.assertIn("Los Angeles", g["ACTIVE_CITIES"])
        g = run_block(_real_datetime(2026, 9, 29, 11, 50), {"KXHIGH_RUN_SLOT": "west_late"})
        self.assertEqual(g["ACTIVE_CITIES"], [])

    def test_late_run_after_2pm_is_a_noop_not_an_evening_run(self):
        g = run_block(_real_datetime(2026, 9, 29, 14, 30), {"KXHIGH_RUN_SLOT": "west_late"})
        self.assertEqual(g["RUN_SLOT"], "west_late")
        self.assertEqual(g["ACTIVE_CITIES"], [])

    def test_kill_switch(self):
        for when, env in (((9, 7), {"KXHIGH_RUN_SLOT": "west_late"}), ((10, 6), {})):
            env = dict(env, WEST_LATE_ENABLED="false")
            g = run_block(_real_datetime(2026, 9, 29, *when), env)
            self.assertEqual(g["ACTIVE_CITIES"], [], when)

    def test_evening_runs_trade_everything_when_enabled(self):
        for hhmm in ((19, 2), (20, 2), (23, 2)):
            g = run_block(_real_datetime(2026, 9, 29, *hhmm), {"EVENING_ENABLED": "true"})
            self.assertEqual(g["RUN_SLOT"], "evening")
            self.assertEqual(set(g["ACTIVE_CITIES"]), set(g["CITY_COORDS"]))

    def test_evenings_off_by_default(self):
        # 2026-11-09 (Jack: "turn off evenings"): an evening run trades no
        # city unless EVENING_ENABLED=true, so it exits as a noop.
        for hhmm in ((19, 2), (20, 2), (21, 2), (22, 2), (23, 2)):
            for env in ({}, {"EVENING_ENABLED": "false"}, {"EVENING_ENABLED": "nope"}):
                g = run_block(_real_datetime(2026, 11, 9, *hhmm), env)
                self.assertEqual(g["RUN_SLOT"], "evening")
                self.assertFalse(g["EVENING_ENABLED"])
                self.assertEqual(g["ACTIVE_CITIES"], [], (hhmm, env))

    def test_evenings_off_leaves_day_runs_alone(self):
        g = run_block(_real_datetime(2026, 11, 9, 5, 2))
        self.assertEqual(g["RUN_SLOT"], "morning")
        self.assertEqual(set(g["ACTIVE_CITIES"]), set(g["CITY_COORDS"]))
        g = run_block(_real_datetime(2026, 11, 9, 9, 7), {"KXHIGH_RUN_SLOT": "west_late"})
        self.assertEqual(g["RUN_SLOT"], "west_late")
        self.assertIn("Los Angeles", g["ACTIVE_CITIES"])



def ct_at_utc(y, mo, d, h, mi):
    """Naive CT wall time of a UTC instant (what run_block takes)."""
    u = pytz.UTC.localize(_real_datetime(y, mo, d, h, mi))
    return u.astimezone(CT).replace(tzinfo=None)


def _night_block():
    """NIGHT block from NIGHT_PILOT_NAME through EXTRA_NIGHT_RUN."""
    src = _read_src()
    start = src.index('NIGHT_PILOT_NAME = "night_fresh_60min"')
    end = src.index("EXTRA_NIGHT_RUN = ", start)
    end = src.index("\n", end) + 1
    return src[start:end]


def run_night(now_ct, env=None):
    g = run_block(now_ct, env)
    exec(compile(_night_block(), SRC, "exec"), g)
    return g


class PinnedCutoffTest(unittest.TestCase):
    """Jack 2026-12-02: "pin the cutoffs to UTC now". The CT-clock cutoffs
    moved an hour later against the sun when DST ended on 2026-11-01; that
    extra hour lost -$496 in November (-6.5c/ct)."""

    # Morning runs at the fixed 10:02 / 12:02 UTC triggers, across both DST changes.
    DAYS = [(2026, 7, 15), (2026, 9, 29), (2026, 10, 31),
            (2026, 11, 1),     # DST ends 02:00 that morning
            (2026, 11, 2), (2026, 11, 10), (2026, 12, 25), (2027, 1, 15),
            (2027, 3, 13),
            (2027, 3, 14),     # DST returns 02:00 that morning
            (2027, 3, 15), (2027, 6, 1)]

    def _utc(self, g, city):
        return g["_dayof_cutoff"](city).astimezone(pytz.UTC)

    def test_cutoffs_are_the_same_utc_time_all_year(self):
        for y, mo, d in self.DAYS:
            for hhmm in ((10, 2), (12, 2)):
                g = run_block(ct_at_utc(y, mo, d, *hhmm))
                self.assertEqual(g["RUN_SLOT"], "morning", (y, mo, d))
                self.assertEqual(set(g["ACTIVE_CITIES"]), set(g["CITY_COORDS"]))
                for c in g["ACTIVE_CITIES"]:
                    u = self._utc(g, c)
                    want = (14, 5) if c in EAST else (15, 5)
                    self.assertEqual((u.date(), (u.hour, u.minute)),
                                     (_real_datetime(y, mo, d).date(), want), (c, y, mo, d))

    def test_winter_cutoffs_on_the_ct_clock(self):
        g = run_block(_real_datetime(2026, 11, 10, 4, 2))
        ny = g["_dayof_cutoff"]("New York City")
        chi = g["_dayof_cutoff"]("Chicago")
        self.assertEqual(ny.astimezone(CT).strftime("%H:%M %Z"), "08:05 CST")
        self.assertEqual(chi.strftime("%H:%M %Z"), "09:05 CST")   # printed in its own zone
        # The pre-trade peak check reads the CT hour of the cutoff.
        self.assertEqual((ny.astimezone(CT).hour, chi.astimezone(CT).hour), (8, 9))

    def test_summer_is_unchanged(self):
        for env in ({}, {"DAYOF_CUTOFF_CLOCK": "local"}):
            g = run_block(_real_datetime(2026, 9, 29, 5, 2), env)
            for c in g["ACTIVE_CITIES"]:
                cut = g["_dayof_cutoff"](c).astimezone(CT)
                self.assertEqual((cut.hour, cut.minute), ((9 if c in EAST else 10), 5), (c, env))

    def test_kill_switch_puts_the_local_clock_back(self):
        for val in ("local", "LOCAL", " Local "):
            g = run_block(_real_datetime(2026, 11, 10, 4, 2), {"DAYOF_CUTOFF_CLOCK": val})
            self.assertFalse(g["CUTOFF_PINNED"])
            self.assertEqual(self._utc(g, "New York City").strftime("%H:%M"), "15:05")
            self.assertEqual(self._utc(g, "Chicago").strftime("%H:%M"), "16:05")
        for val in ("utc", "", "nonsense"):
            g = run_block(_real_datetime(2026, 11, 10, 4, 2), {"DAYOF_CUTOFF_CLOCK": val})
            self.assertTrue(g["CUTOFF_PINNED"], val)

    def test_winter_late_morning_run_skips_cities_near_their_cutoff(self):
        # 13:50 UTC: 08:50 CDT in summer, 07:50 CST in winter -- same answer.
        for d in ((2026, 9, 29), (2026, 11, 10)):
            g = run_block(ct_at_utc(*d, 13, 50))
            self.assertEqual(g["RUN_SLOT"], "morning", d)
            self.assertFalse(EAST & set(g["ACTIVE_CITIES"]), d)   # 14:05 UTC is 15 min away
            self.assertIn("Chicago", g["ACTIVE_CITIES"])

    def test_slot_hours_stay_on_the_ct_clock(self):
        # The triggers keep CT clock times (05:02 / 07:02 CT mornings in both
        # seasons): both are morning runs that trade every city, and only a
        # run from 09:00 CT is a late run, summer and winter.
        for d in ((2026, 9, 29), (2026, 11, 10), (2027, 1, 15)):
            for hhmm in ((5, 4), (7, 4)):
                g = run_block(_real_datetime(*d, *hhmm))
                self.assertEqual(g["RUN_SLOT"], "morning", (d, hhmm))
                self.assertEqual(set(g["ACTIVE_CITIES"]), set(g["CITY_COORDS"]), (d, hhmm))
            g = run_block(_real_datetime(*d, 8, 7))
            self.assertEqual(g["RUN_SLOT"], "morning", d)
            g = run_block(_real_datetime(*d, 9, 7))
            self.assertEqual(g["RUN_SLOT"], "west_late", d)
            self.assertEqual(set(g["ACTIVE_CITIES"]), WEST, d)

    def test_winter_0704_ct_run_rests_an_hour_in_the_east(self):
        # 07:04 CST = 13:04 UTC; East cutoff 14:05 UTC, the rest 15:05 UTC.
        g = run_block(_real_datetime(2026, 11, 10, 7, 4))
        lead = {c: (g["_dayof_cutoff"](c) - CT.localize(_real_datetime(2026, 11, 10, 7, 4))).total_seconds() / 60
                for c in ("New York City", "Chicago")}
        self.assertEqual({c: round(v) for c, v in lead.items()}, {"New York City": 61, "Chicago": 121})

    def test_evening_base_hours_stay_on_the_ct_clock(self):
        env = {"EVENING_ENABLED": "true"}
        for d in ((2026, 9, 29), (2026, 11, 10), (2027, 1, 15)):
            for h in (20, 23):
                g = run_night(_real_datetime(*d, h, 2), env)
                self.assertEqual(g["RUN_SLOT"], "evening", (d, h))
                self.assertFalse(g["EXTRA_NIGHT_RUN"], (d, h))
            for h in (19, 21, 22):
                g = run_night(_real_datetime(*d, h, 2), env)
                self.assertTrue(g["EXTRA_NIGHT_RUN"], (d, h))


def _noop_block():
    """From `cities = ...` through the no-op exit (its first sys.exit)."""
    src = _read_src()
    start = src.index("cities = {c: CITY_COORDS[c] for c in ACTIVE_CITIES}")
    branch = src.index("if not ACTIVE_CITIES:", start)
    end = src.index("    sys.exit(0)\n", branch) + len("    sys.exit(0)\n")
    return src[start:end]


class _Exit(Exception):
    pass


def run_noop(now_ct, env=None):
    """Run the slot block and then its no-op exit with stubs; returns
    (globals, alerts, run rows, flushes, exited)."""
    g = run_block(now_ct, env)
    alerts, rows, flushes = [], [], []
    g.update({
        "_ALERTS": alerts,
        "alert": lambda cat, msg, ctx=None: alerts.append((cat, msg, ctx)),
        "upload_alerts_to_bq": lambda: flushes.append("bq"),
        "send_alert_notification": lambda: flushes.append("mail"),
        "write_run_row": lambda event, **k: rows.append((event, k)),
        "sys": type("sys", (), {"exit": staticmethod(lambda code=0: (_ for _ in ()).throw(_Exit(code)))}),
    })
    exited = False
    try:
        exec(compile(_noop_block(), SRC, "exec"), g)
    except _Exit:
        exited = True
    return g, alerts, rows, flushes, exited


class EarlyRunGuardTest(unittest.TestCase):
    """Jack 2026-12-02: "Yes, add the guard". A run just after midnight CT has
    variable=0, so without the guard it is a morning run that quotes every
    city on the new day's markets, evenings on or off."""

    EARLY = [(0, 2), (1, 2), (2, 30), (3, 59)]
    DAYS = [(2026, 9, 29), (2026, 11, 10), (2027, 3, 15)]   # CDT, CST, CDT again

    def test_no_day_run_before_4am_ct(self):
        for d in self.DAYS:
            for hhmm in self.EARLY:
                for env in ({}, {"KXHIGH_RUN_SLOT": "west_late"}, {"EVENING_ENABLED": "true"}):
                    g = run_block(_real_datetime(*d, *hhmm), env)
                    self.assertEqual(g["variable"], 0)
                    self.assertTrue(g["DAYOF_TOO_EARLY"], (d, hhmm, env))
                    self.assertEqual(g["ACTIVE_CITIES"], [], (d, hhmm, env))

    def test_the_0005_cdt_trigger_of_a_fixed_utc_cron(self):
        # 05:02 UTC on 2027-03-15 is 00:02 CDT: refused.
        g = run_block(ct_at_utc(2027, 3, 15, 5, 2))
        self.assertEqual((g["central_time"].hour, g["RUN_SLOT"]), (0, "morning"))
        self.assertEqual(g["ACTIVE_CITIES"], [])

    def test_real_day_runs_still_trade(self):
        # 04:04 CST is the earliest day run on record (11/01, 10:02 UTC).
        for d, hhmm in (((2026, 11, 1), (4, 4)), ((2026, 11, 10), (5, 4)), ((2026, 9, 29), (7, 4))):
            g = run_block(_real_datetime(*d, *hhmm))
            self.assertFalse(g["DAYOF_TOO_EARLY"], (d, hhmm))
            self.assertEqual(set(g["ACTIVE_CITIES"]), set(g["CITY_COORDS"]), (d, hhmm))

    def test_the_utc_morning_triggers_trade_every_city_all_year(self):
        # Since 2026-12-02 the morning job fires 10:02 / 12:02 UTC all year
        # (job time zone UTC): 04:02 / 06:02 CST, 05:02 / 07:02 CDT. 10:02
        # UTC in winter is the guard's tightest case: CT hour 4 passes.
        for d in ((2026, 12, 3), (2027, 1, 15), (2027, 3, 15), (2027, 7, 1)):
            for h in (10, 12):
                g = run_block(ct_at_utc(*d, h, 2))
                self.assertEqual((g["variable"], g["RUN_SLOT"]), (0, "morning"), (d, h))
                self.assertFalse(g["DAYOF_TOO_EARLY"], (d, h))
                self.assertEqual(set(g["ACTIVE_CITIES"]), set(g["CITY_COORDS"]), (d, h))

    def test_evenings_are_untouched(self):
        g = run_block(_real_datetime(2026, 11, 10, 23, 2), {"EVENING_ENABLED": "true"})
        self.assertFalse(g["DAYOF_TOO_EARLY"])
        self.assertEqual(set(g["ACTIVE_CITIES"]), set(g["CITY_COORDS"]))

    def test_guard_off_brings_back_the_midnight_morning_run(self):
        g = run_block(_real_datetime(2027, 3, 15, 0, 2), {"DAYOF_EARLIEST_HOUR_CT": "0"})
        self.assertFalse(g["DAYOF_TOO_EARLY"])
        self.assertEqual(set(g["ACTIVE_CITIES"]), set(g["CITY_COORDS"]))

    def test_too_early_run_exits_with_an_alert_and_a_noop_row(self):
        g, alerts, rows, flushes, exited = run_noop(_real_datetime(2027, 3, 15, 0, 2))
        self.assertTrue(exited)
        self.assertEqual([a[0] for a in alerts], ["DAYOF_TOO_EARLY"])
        self.assertIn("00:02 CDT", alerts[0][1])
        self.assertEqual(flushes, ["bq", "mail"])
        self.assertEqual([r[0] for r in rows], ["start", "end"])
        self.assertEqual((rows[1][1]["exit_status"], rows[1][1]["noop_reason"]), ("noop", "too_early"))
        # a too-early west_late run raises this alert, not WEST_LATE_NO_WINDOW
        _, alerts, _, _, _ = run_noop(_real_datetime(2027, 3, 15, 0, 2), {"KXHIGH_RUN_SLOT": "west_late"})
        self.assertEqual([a[0] for a in alerts], ["DAYOF_TOO_EARLY"])

    def test_an_ordinary_evening_noop_is_unchanged(self):
        g, alerts, rows, flushes, exited = run_noop(_real_datetime(2026, 11, 10, 20, 2))
        self.assertTrue(exited)
        self.assertEqual((alerts, flushes), ([], []))
        self.assertNotIn("noop_reason", rows[1][1])
        self.assertEqual(rows[1][1]["exit_status"], "noop")


if __name__ == "__main__":
    unittest.main()
