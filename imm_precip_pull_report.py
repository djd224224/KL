#!/usr/bin/env python3
"""The precipitation-day ladders' pull test: its score, and its stop rule (incentive_mm THE
PULL'S SPLIT TEST; Jack 2026-12-23: "Do all", to "Split-test a 10c pull on the precipitation
ladders ... run it 28 days, not 7, and pick the winner on 4-hour mark-out per contract, not on
share against the fair", review R-261222-03).

A fixed half of the cities (a hash of the city code, on every series alike) pulls a side once
its touch sits 10c past our fair; the other half stays at 20c. Full ET days 2026-12-24 to
2027-01-20; the bot goes back to 20c everywhere at 00:00 ET on 1/21 by itself.

Read from the dashboard's day archive (a row per market and ET day), per half:
  mark-out   cents a contract, 4 hours after our fills (+ = the fills made money)
  rewards    modelled $ per $1,000 resting

Verdicts:
  STOP       the 10c half's rewards per $1k resting were 25% or more under the 20c half's on
             3 days running. --enforce writes precip_pull_test_off.txt in the bot's STATUS_DIR:
             20c everywhere, no restart. A day with under MIN_REST resting in either half (the
             bot down, a gap between programs) has no reading: it neither adds to a run nor
             ends one
  OFF        the off file is there and the stop rule did not put it there
  RUNNING    before day 28
  10C WINS / 20C WINS
             day 28: the half with the better mark-out a contract. The 90% range of the
             difference (a bootstrap over cities) stands beside it: with 0 inside it the two
             are too close to call, and the record says so
  NO READ    day 28 with no 4-hour mark-out in one half
Before the test (11/30 to 12/22) the halves' rewards per $1k ran 0.98x and were under 0.75x on
one day; they had only 38 and 46 fills, so expect a wide range.

  python imm_precip_pull_report.py [--day YYYY-MM-DD] [--enforce [--dry]]

--day: score through it (default: the newest archived day). --enforce: exit 3 when it ended the
test. Read-only otherwise: no Kalshi call, nothing in the bot touched."""
import argparse
import hashlib
import json
import os
import random
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

import imm_review as rv

START = date(2026, 12, 24)                  # the first full ET day
DAYS = 28
SHOW_AFTER_DAYS = 14                        # the review's row stays this long past the read day
STOP_RATIO = 0.75
STOP_DAYS = 3
MIN_REST = 100.0                            # $ resting (the day's average) for a reading
SERIES = ("KXPRECIPDAYSWEEKDAYS", "KXPRECIPNIGHTSWEEKENDS")
FAIR_FILE = "precip_days_fair.json"         # its "series": what the writer enrolled since
OFF_FILE = "precip_pull_test_off.txt"       # incentive_mm.PRECIP_DAYS_PULL_OFF_FILE
BOOT_N = 2000
SEED = 20261224
KEYS = ("rew", "rest", "pnl", "fills", "cts", "m4", "m4_cts")
KEY, LABEL = "precip-pull", "Precipitation pull 10c / 20c"


def city_of(ticker: str) -> str:
    return ticker.rsplit("-", 1)[-1]


def tight(ticker: str) -> bool:
    """incentive_mm.precip_pull_tight, recomputed (the review never imports the bot)."""
    return hashlib.sha256(("precip-pull:" + city_of(ticker)).encode()).digest()[0] % 2 == 1


def series_set(status_dir: str) -> set:
    out = set(SERIES)
    try:
        with open(os.path.join(status_dir, FAIR_FILE), encoding="utf-8") as fh:
            out |= {str(s) for s in json.load(fh).get("series") or ()}
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return out


def per_1k(a) -> float:
    return 1000.0 * a["rew"] / a["rest"] if a["rest"] > 0 else 0.0


def ratio(a10, a20):
    """The 10c half's rewards per $1k resting over the 20c half's; None: no reading."""
    if min(a10["rest"], a20["rest"]) < MIN_REST or a20["rew"] <= 0:
        return None
    return per_1k(a10) / per_1k(a20)


def cents(a):
    """The 4-hour mark-out, cents a contract; None without contracts."""
    return 100.0 * a["m4"] / a["m4_cts"] if a["m4_cts"] > 0 else None


def boot_range(cities: dict):
    """The 90% range of (10c - 20c) mark-out a contract, each half's cities drawn again."""
    halves = [[c for (h, _city), c in sorted(cities.items()) if h == half] for half in (True, False)]
    if not all(halves):
        return None
    rng, got = random.Random(SEED), []
    for _ in range(BOOT_N):
        v = []
        for half in halves:
            a = Counter()
            for c in rng.choices(half, k=len(half)):
                a["m4"] += c["m4"]
                a["m4_cts"] += c["m4_cts"]
            v.append(cents(a))
        if None not in v:
            got.append(v[0] - v[1])
    if len(got) < BOOT_N / 2:
        return None
    got.sort()
    return got[int(0.05 * len(got))], got[int(0.95 * len(got)) - 1]


def build(status_dir: str, through: date) -> dict:
    """The test's score through ET day `through` (or its last day, or the day it stopped)."""
    names = series_set(status_dir)
    have = set(rv.archive_days())
    last = min(through, START + timedelta(days=DAYS - 1))
    tot = {True: Counter(), False: Counter()}
    cities = defaultdict(Counter)
    daily, run, stop_day, d = [], 0, None, START
    while d <= last and stop_day is None:
        blob = rv.load_archive(d.isoformat()) if d.isoformat() in have else None
        day = {True: Counter(), False: Counter()}
        for t, v in rv.market_rows(blob or {}):
            if rv.series_of(t) not in names:
                continue
            h = tight(t)
            day[h]["markets"] += 1
            for k in KEYS:
                x = rv._f(v.get(k))
                day[h][k] += x
                cities[(h, city_of(t))][k] += x
        for h in tot:
            tot[h].update(day[h])
        q = ratio(day[True], day[False])
        if q is not None:
            run = run + 1 if q <= STOP_RATIO else 0
            if run >= STOP_DAYS:
                stop_day = d
        daily.append({"day": d, "ratio": q, "t10": day[True], "t20": day[False]})
        d += timedelta(days=1)
    m10, m20 = cents(tot[True]), cents(tot[False])
    s = {"n_days": len(daily), "daily": daily, "t10": tot[True], "t20": tot[False], "m10": m10, "m20": m20,
         "ratio": ratio(tot[True], tot[False]), "run": run, "stop_day": stop_day,
         "range": boot_range(cities) if None not in (m10, m20) else None}
    if stop_day is not None:
        s["verdict"] = "STOP"
    elif len(daily) < DAYS:
        s["verdict"] = "OFF" if os.path.exists(os.path.join(status_dir, OFF_FILE)) else "RUNNING"
    elif None in (m10, m20):
        s["verdict"] = "NO READ"
    else:
        s["verdict"] = "10C WINS" if m10 > m20 else "20C WINS"
    return s


def record_of(s: dict) -> str:
    def half(m, a):
        return f"{m:+.1f}c ({a['m4_cts']:,.0f} contracts)" if m is not None else "no fills"
    out = (f"day {s['n_days']} of {DAYS}; 4 h mark-out a contract: 10c half {half(s['m10'], s['t10'])}, "
           f"20c half {half(s['m20'], s['t20'])}")
    r = s["range"]
    if r:
        out += f", 90% range of the gap {r[0]:+.1f}c to {r[1]:+.1f}c"
        if r[0] <= 0 <= r[1]:
            out += " (too close to call)"
    if s["ratio"] is not None:
        out += f"; rewards per $1k 10c/20c {s['ratio']:.2f}x"
    if s["stop_day"]:
        out += f"; stop rule fired {s['stop_day']:%m/%d}"
    elif s["run"]:
        out += f", {s['run']} day(s) running at {STOP_RATIO:g}x or less"
    return out


def review_rows(status_dir: str, day: date) -> list:
    """Evidence section 1c's row (imm_review.sec_tests), scored through `day`; [] before the
    first full day and SHOW_AFTER_DAYS past the read day."""
    end = START + timedelta(days=DAYS)
    if not START <= day < end + timedelta(days=SHOW_AFTER_DAYS):
        return []
    s = build(status_dir, day)
    y, both = Counter(), Counter()
    if s["daily"][-1]["day"] == day:
        for h in ("t10", "t20"):
            y.update(s["daily"][-1][h])
    for h in ("t10", "t20"):
        both.update(s[h])
    return [{
        "key": KEY, "label": LABEL, "kind": "ab", "status": s["verdict"],
        "series": sorted(series_set(status_dir)),
        "how": "15 of 33 cities pull at 10c from the fair, the rest at 20c (a hash of the city; "
               "imm_precip_pull_report.py)",
        "until": rv.et_bounds(end)[0], "days_left": float(max(0, DAYS - s["n_days"])),
        "since_from": START.isoformat(),
        "day": {"net": y["rew"] + y["pnl"], "rew": y["rew"], "pnl": y["pnl"], "markets": y["markets"]},
        "d7": {}, "since": {"net": both["rew"] + both["pnl"], "rew": both["rew"], "pnl": both["pnl"],
                            "days": s["n_days"]},
        "per_day_7": None, "per_day_before": None,
        "stop_rule": (f"STOP: 10c half's rewards per $1k {1 - STOP_RATIO:.0%}+ under, {STOP_DAYS} days "
                      f"running; winner on day {DAYS}, 4 h mark-out"),
        "record": record_of(s), "verdict": s["verdict"]}]


def enforce(status_dir: str, s: dict, dry: bool = False) -> int:
    """The stop rule: write the bot's off file once it fired. 3 = it ended the test now."""
    path = os.path.join(status_dir, OFF_FILE)
    if s["verdict"] != "STOP" or os.path.exists(path):
        print(f"precip pull test: {s['verdict']}, nothing to do; {record_of(s)}")
        return 0
    last = [x for x in s["daily"] if x["ratio"] is not None][-STOP_DAYS:]
    why = (f"The 10c half's rewards per $1k resting were {1 - STOP_RATIO:.0%} or more under the 20c half's on "
           f"{STOP_DAYS} days running ({', '.join(f'{x_day(x)} {x_ratio(x)}' for x in last)}). {record_of(s)}")
    if dry:
        print(f"precip pull test: would end it. {why}")
        return 0
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"{datetime.now().astimezone().isoformat()} imm_precip_pull_report.py --enforce: {why}\n")
    print(f"precip pull test ENDED: every city pulls at 20c again. {why}")
    return 3


def x_day(x) -> str:
    return f"{x['day']:%m/%d}"


def x_ratio(x) -> str:
    return "no reading" if x["ratio"] is None else f"{x['ratio']:.2f}x"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The precipitation pull test's score and stop rule")
    ap.add_argument("--day", help="score through this ET day (default: the newest archived one)")
    ap.add_argument("--enforce", action="store_true", help="end the test when its stop rule fired (exit 3)")
    ap.add_argument("--dry", action="store_true", help="with --enforce: say it, write nothing")
    a = ap.parse_args(argv)
    if not rv.STATUS_DIR:
        print("! no STATUS_DIR")
        return 1
    days = rv.archive_days()
    day = date.fromisoformat(a.day or (days[-1] if days else START.isoformat()))
    if day < START:
        print(f"precip pull test: its first full day is {START}; nothing to score through {day}")
        return 0
    s = build(rv.STATUS_DIR, day)
    if a.enforce:
        return enforce(rv.STATUS_DIR, s, a.dry)
    for x in s["daily"]:
        print(f"{x['day']}  rewards per $1k {per_1k(x['t10']):6.2f} / {per_1k(x['t20']):6.2f} ({x_ratio(x)})  "
              f"contracts {x['t10']['cts']:,.0f} / {x['t20']['cts']:,.0f}")
    print(f"{s['verdict']}: {record_of(s)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
