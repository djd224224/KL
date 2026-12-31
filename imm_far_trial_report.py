#!/usr/bin/env python3
"""The far-dated trial: its score, and its end rule (incentive_mm FAR-DATED TRIAL; Jack
2026-12-31: "Don't drop far dated trial. Build with KPI block lifted.").

Fifteen series that were not quoted before it, 100 a side, each only while what decides it is 60 days
off or more. The score, every hour of every ET day since START:
  rewards    modelled $ (the review's moat/hourly days)
  trading    our fills since START, marked to date: settled at the settlement, else at the
             last mark, so a day's figure moves until its markets settle. The positions these
             series held before the trial are not in it
  paid       Kalshi's credits on these series' events (reward_credits.csv, paid the day after
             each Reward Day): measured, and the figure to judge the size on at the read
  mark-out   cents a contract, 4 hours after our fills (pads and taker fills out)

Verdicts:
  STOP       net (rewards plus trading) at or under -$100 since START. --enforce writes
             far_trial_off.txt in the bot's STATUS_DIR: the fifteen are blocked, their
             positions ride, no restart
  OFF        the off file is there and the end rule did not put it there
  RUNNING    before day 90
  PAYS       day 90 on: net over $0. The trial runs on until Jack changes it
  LOSES      day 90 on: not over $0
  NO READ    day 90 on, under MIN_DAYS days with anything resting
The $100 pause inside a day is the bot's own (FAR_TRIAL_DAILY_LOSS), not this script's.

  python imm_far_trial_report.py [--day YYYY-MM-DD] [--enforce [--dry]]

--day: score through it (default: yesterday, ET). --enforce: exit 3 when it ended the trial.
Read-only otherwise: no Kalshi call, nothing in the bot touched."""
import argparse
import csv
import os
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import imm_quoted_windows as qw
import imm_review as rv

START = date(2027, 1, 1)                    # the first day scored
DAYS = 90                                   # the read
SHOW_AFTER_DAYS = 14                        # an ended trial's review row stays this long
STOP_LOSS = 100.0                           # $ net since START
MIN_DAYS = 30
SERIES = ("KXLUVA", "KXALKA", "KXDASH", "KXAMZNA", "KXUALA", "KXCTCA", "KXAALA", "KXMELIA", "KXACA",
          "KXHOODA", "KXLUV", "KXANTHROPICMILLENNIUM", "KXNFLSTADIUM", "KXCITYCHAMPS",
          "KXPRIMEENGCONSUMPTION")
OFF_FILE = "far_trial_off.txt"              # incentive_mm.FAR_TRIAL_OFF_FILE
KEY, LABEL = "far-trial", "Far-dated trial, 100 a side"
_STOPPED = re.compile(r"imm_far_trial_report\.py --enforce: stopped after (\d{4}-\d\d-\d\d)")


def stopped_after(status_dir: str):
    """(the off file is there, the day the end rule named in it or None)."""
    try:
        with open(os.path.join(status_dir, OFF_FILE), encoding="utf-8") as fh:
            m = _STOPPED.search(fh.read())
    except FileNotFoundError:
        return False, None
    return True, date.fromisoformat(m.group(1)) if m else None


def day_sums(status_dir: str, review_dir: str, days: list, now: datetime):
    """({ET day: its sums}, the days with no hourly file): rew, rest ($ hours), pnl, cts, m4,
    m4_cts, unvalued."""
    out = {d: Counter() for d in days}
    have, missing = qw.load_hourly(review_dir, days)
    for iso, rows in have.items():
        for r in rows:
            if r.get("series") in SERIES:
                out[date.fromisoformat(iso)]["rew"] += rv._f(r.get("rew"))
                out[date.fromisoformat(iso)]["rest"] += rv._f(r.get("rest_h"))
    t0, t1 = rv.et_bounds(days[0])[0], rv.et_bounds(days[-1])[1]
    fills = [(datetime.fromtimestamp(f["ts"], qw.ET).date(), f)
             for f in qw.load_fills(status_dir, t0, t1) if f["s"] in SERIES]
    if not fills:
        return out, missing
    cache = os.path.join(status_dir, "dashboard", "cache")
    value = qw.now_values({f["t"] for _d, f in fills}, qw.load_settlements(status_dir, t0, now.timestamp()),
                          qw.latest_held_marks(status_dir, now.timestamp())[0],
                          qw._load_json(os.path.join(cache, "markets_meta.json"), {}) or {})
    later = qw._load_json(os.path.join(cache, "markouts_h.json"), {}) or {}
    for d, f in fills:
        way, a, v = 1 if f["side"] == "bid" else -1, out[d], value.get(f["t"])
        a["cts"] += f["n"]
        if v is None:
            a["unvalued"] += f["n"]
        else:
            a["pnl"] += way * (v[0] - f["px"]) * f["n"] / 100.0
        m = (later.get(f["id"]) or {}).get("m4")
        if m and not f["pad"] and not f["taker"]:
            a["m4"] += way * (rv._f(m[0]) - f["px"]) * f["n"] / 100.0
            a["m4_cts"] += f["n"]
    return out, missing


def paid(status_dir: str, last: date) -> float:
    """Kalshi's liquidity credits on these series for the Reward Days START to `last`: each is
    credited the day after it ends."""
    a, b, tot = START.isoformat(), last.isoformat(), 0.0
    try:
        with open(os.path.join(status_dir, "reward_credits.csv"), encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                day = r.get("credit_date") or ""
                if a < day and (r.get("event_ticker") or "").split("-")[0] in SERIES \
                        and r.get("kind") == "Liquidity" \
                        and date.fromisoformat(day) - timedelta(days=1) <= date.fromisoformat(b):
                    tot += rv._f(r.get("amount"))
    except FileNotFoundError:
        pass
    return tot


def net(a) -> float:
    return a["rew"] + a["pnl"]


def cents(a):
    """The 4-hour mark-out, cents a contract; None without contracts."""
    return 100.0 * a["m4"] / a["m4_cts"] if a["m4_cts"] > 0 else None


def build(status_dir: str, through: date, now: datetime = None, review_dir: str = None) -> dict:
    """The trial's score through `through` (or the day it stopped after)."""
    off, stop_day = stopped_after(status_dir)
    last = min(x for x in (through, stop_day) if x)
    days = [START + timedelta(days=i) for i in range((last - START).days + 1)]
    got, missing = day_sums(status_dir, review_dir or rv.REVIEW_DIR, days, now or datetime.now(timezone.utc))
    tot = Counter()
    for a in got.values():
        tot.update(a)
    s = {"n_days": len(days), "daily": [{"day": d, "a": got[d]} for d in days], "tot": tot,
         "missing": missing, "paid": paid(status_dir, last),
         "n_quoted": sum(1 for a in got.values() if a["rest"] > 0)}
    if stop_day is None and not off and net(tot) <= -STOP_LOSS:
        stop_day = last
    s["stop_day"] = stop_day
    if stop_day is not None:
        s["verdict"] = "STOP"
    elif off:
        s["verdict"] = "OFF"
    elif len(days) < DAYS:
        s["verdict"] = "RUNNING"
    elif s["n_quoted"] < MIN_DAYS:
        s["verdict"] = "NO READ"
    else:
        s["verdict"] = "PAYS" if net(tot) > 0 else "LOSES"
    return s


def record_of(s: dict) -> str:
    t = s["tot"]
    m = "no fills" if cents(t) is None else f"{cents(t):+.1f}c on {t['m4_cts']:,.0f}"
    out = (f"day {s['n_days']}, read on day {DAYS}; net {rv.usd(net(t))} = rewards {rv.usd(t['rew'])} (modelled; Kalshi "
           f"paid {rv.usd(s['paid'])}) and trading {rv.usd(t['pnl'])}; {t['cts']:,.0f} contracts, 4 h mark-out {m}")
    if s["stop_day"]:
        out += f"; end rule fired {s['stop_day']:%m/%d}"
    if s["missing"]:
        out += f"; {len(s['missing'])} day(s) with no rewards file"
    if t["unvalued"]:
        out += f"; {t['unvalued']:,.0f} contracts without a mark"
    return out


def review_rows(status_dir: str, day: date) -> list:
    """Evidence section 1c's row (imm_review.sec_tests), scored through `day`; [] before the
    first day and SHOW_AFTER_DAYS past an end."""
    if day < START:
        return []
    s = build(status_dir, day)
    if s["stop_day"] and day >= s["stop_day"] + timedelta(days=SHOW_AFTER_DAYS):
        return []
    y = s["daily"][-1]["a"] if s["daily"][-1]["day"] == day else Counter()
    t = s["tot"]
    return [{
        "key": KEY, "label": LABEL, "kind": "ab", "status": s["verdict"], "series": sorted(SERIES),
        "how": "fifteen far-dated series at 100 a side, out 60 days before what decides them "
               "(imm_far_trial_report.py)",
        "until": rv.et_bounds(START + timedelta(days=DAYS))[0], "days_left": float(max(0, DAYS - s["n_days"])),
        "since_from": START.isoformat(),
        "day": {"net": net(y), "rew": y["rew"], "pnl": y["pnl"]},
        "d7": {}, "since": {"net": net(t), "rew": t["rew"], "pnl": t["pnl"], "days": s["n_days"]},
        "per_day_7": None, "per_day_before": None,
        "stop_rule": f"STOP: net at or under -${STOP_LOSS:g} since the start",
        "record": record_of(s), "verdict": s["verdict"]}]


def enforce(status_dir: str, s: dict, dry: bool = False) -> int:
    """The end rule: write the bot's off file once it fired. 3 = it ended the trial now."""
    if s["verdict"] != "STOP" or stopped_after(status_dir)[0]:
        print(f"far-dated trial: {s['verdict']}, nothing to do; {record_of(s)}")
        return 0
    why = f"Net {rv.usd(net(s['tot']))} since {START:%m/%d}, against -${STOP_LOSS:g}. {record_of(s)}"
    if dry:
        print(f"far-dated trial: would end it. {why}")
        return 0
    with open(os.path.join(status_dir, OFF_FILE), "w", encoding="utf-8") as fh:
        fh.write(f"{datetime.now().astimezone().isoformat()} imm_far_trial_report.py --enforce: stopped after "
                 f"{s['stop_day']}. {why}\n")
    print(f"far-dated trial ENDED: its series are blocked, their positions ride. {why}")
    return 3


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The far-dated trial: its score and end rule")
    ap.add_argument("--day", help="score through this ET day (default: yesterday)")
    ap.add_argument("--enforce", action="store_true", help="end the trial when its end rule fired (exit 3)")
    ap.add_argument("--dry", action="store_true", help="with --enforce: say it, write nothing")
    a = ap.parse_args(argv)
    if not rv.STATUS_DIR:
        print("! no STATUS_DIR")
        return 1
    day = date.fromisoformat(a.day) if a.day else datetime.now(qw.ET).date() - timedelta(days=1)
    if day < START:
        print(f"far-dated trial: the first day scored is {START}; nothing to score through {day}")
        return 0
    s = build(rv.STATUS_DIR, day)
    if a.enforce:
        return enforce(rv.STATUS_DIR, s, a.dry)
    for x in s["daily"]:
        b = x["a"]
        print(f"{x['day']}  rewards {rv.usd(b['rew'])}  trading {rv.usd(b['pnl'])}  net {rv.usd(net(b))}  "
              f"resting ${b['rest'] / 24.0:,.0f}  contracts {b['cts']:,.0f}")
    print(f"{s['verdict']}: {record_of(s)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
