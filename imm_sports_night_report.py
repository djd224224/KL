#!/usr/bin/env python3
"""The sports season ladders' overnight size: its score, and its stop rule (incentive_mm SPORTS
SEASON LADDERS x1.5 OVERNIGHT; Jack 2026-12-29: "Do 3", to "Quote sports season ladders at 1.5x,
midnight-7 AM ET, for 14 days", review R-261218-05).

Eight season-total and seeding ladders rest 1.5x their size 00:00-06:59 ET on the nights of
2026-12-30 to 2027-01-12; the bot goes back by itself at 00:00 ET on 1/13. A night's score, in
the hours a program paid:
  rewards    modelled $ (the review's moat/hourly days)
  trading    our fills of those hours, marked to date: settled at the settlement, else at the
             last mark, so a night's figure moves until its markets settle
  mark-out   cents a contract, 4 hours after our fills (pads and taker fills out)
The 28 nights before it, by the same method, are what it is read against.

Verdicts:
  STOP       net under $0 on 3 nights running. --enforce writes sports_night_off.txt in the
             bot's STATUS_DIR: the usual size, no restart. A night with under MIN_REST resting
             (no program, the bot down) has no reading: it neither adds to a run nor ends one
  OFF        the off file is there and the stop rule did not put it there
  RUNNING    before night 14
  KEEP       night 14: net per $1k resting at or above the 28 nights before, and the mark-out
             no worse than MARKOUT_BAR_C. A proposal: the size still ends on 1/13
  NOT KEPT   night 14, either one missed
  NO READ    under MIN_NIGHTS nights quoted

  python imm_sports_night_report.py [--day YYYY-MM-DD] [--enforce [--dry]]

--day: score through it (default: yesterday, ET). --enforce: exit 3 when it ended the trial.
Read-only otherwise: no Kalshi call, nothing in the bot touched."""
import argparse
import os
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import imm_quoted_windows as qw
import imm_review as rv

START = date(2026, 12, 30)                  # the first night
DAYS = 14
BASE_DAYS = 28                              # the nights before it
SHOW_AFTER_DAYS = 14                        # the review's row stays this long past the read day
LAST_HOUR = 6                               # ET hours 0-6 (incentive_mm.SPORTS_NIGHT_ET)
STOP_DAYS = 3
MIN_REST = 100.0                            # $ resting (the night's average) for a reading
MIN_NIGHTS = 5
MARKOUT_BAR_C = -3.4                        # the sports group's nights when it was proposed
SERIES = ("KXNCAAFPLAYOFF", "KXNCAAFTFUT", "KXNCAAMBBOTHQUAL", "KXNCAAMBTEAMSQUAL",
          "KXNCAAWBCONFSTREAK", "KXNFLSZNRECORD", "KXNHLSEASONGOALS", "KXNHLSEASONPPTS")
OFF_FILE = "sports_night_off.txt"           # incentive_mm.SPORTS_NIGHT_OFF_FILE
KEY, LABEL = "sports-night", "Sports season ladders x1.5 overnight"
_STOPPED = re.compile(r"imm_sports_night_report\.py --enforce: stopped after the night of (\d{4}-\d\d-\d\d)")


def stopped_after(status_dir: str):
    """(the off file is there, the night the stop rule named in it or None)."""
    try:
        with open(os.path.join(status_dir, OFF_FILE), encoding="utf-8") as fh:
            m = _STOPPED.search(fh.read())
    except FileNotFoundError:
        return False, None
    return True, date.fromisoformat(m.group(1)) if m else None


def nights(status_dir: str, review_dir: str, days: list, now: datetime) -> dict:
    """{ET day: its night's sums}: rew, rest ($ hours), pnl, cts, m4, m4_cts, unvalued."""
    out = {d: Counter() for d in days}
    paid = set()
    for iso, rows in qw.load_hourly(review_dir, days)[0].items():
        d = date.fromisoformat(iso)
        for r in rows:
            h = int(rv._f(r.get("hour")))
            if r.get("series") in SERIES and h <= LAST_HOUR and rv._f(r.get("pool")) > 0:
                paid.add((r["series"], d, h))
                out[d]["rew"] += rv._f(r.get("rew"))
                out[d]["rest"] += rv._f(r.get("rest_h"))
    t0, t1 = rv.et_bounds(days[0])[0], rv.et_bounds(days[-1])[1]
    fills = []
    for f in qw.load_fills(status_dir, t0, t1):
        et = datetime.fromtimestamp(f["ts"], qw.ET)
        if (f["s"], et.date(), et.hour) in paid:
            fills.append((et.date(), f))
    if not fills:
        return out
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
    return out


def net(a) -> float:
    return a["rew"] + a["pnl"]


def per_1k(a):
    """Net $ a day per $1,000 resting; None with nothing resting."""
    return 24000.0 * net(a) / a["rest"] if a["rest"] > 0 else None


def cents(a):
    """The 4-hour mark-out, cents a contract; None without contracts."""
    return 100.0 * a["m4"] / a["m4_cts"] if a["m4_cts"] > 0 else None


def quoted(a) -> bool:
    return a["rest"] / (LAST_HOUR + 1) >= MIN_REST


def build(status_dir: str, through: date, now: datetime = None, review_dir: str = None) -> dict:
    """The trial's score through the night of `through` (or its last night, or the one it
    stopped after)."""
    off, stop_day = stopped_after(status_dir)
    last = min(x for x in (through, START + timedelta(days=DAYS - 1), stop_day) if x)
    n = (last - START).days + 1
    days = [START + timedelta(days=i) for i in range(-BASE_DAYS, n)]
    got = nights(status_dir, review_dir or rv.REVIEW_DIR, days, now or datetime.now(timezone.utc))
    base, tot, daily, run = Counter(), Counter(), [], 0
    for d in days:
        a = got[d]
        if d < START:
            base.update(a)
            continue
        tot.update(a)
        daily.append({"day": d, "a": a, "quoted": quoted(a)})
        if quoted(a):
            run = run + 1 if net(a) < 0 else 0
            if stop_day is None and run >= STOP_DAYS:
                stop_day = d
                break
    s = {"n_days": len(daily), "n_quoted": sum(x["quoted"] for x in daily), "daily": daily, "tot": tot,
         "base": base, "run": run, "stop_day": stop_day}
    k, k0, m = per_1k(tot), per_1k(base), cents(tot)
    if stop_day is not None:
        s["verdict"] = "STOP"
    elif off:
        s["verdict"] = "OFF"
    elif len(daily) < DAYS:
        s["verdict"] = "RUNNING"
    elif s["n_quoted"] < MIN_NIGHTS or k0 is None:
        s["verdict"] = "NO READ"
    else:
        s["verdict"] = "KEEP" if k >= k0 and (m is None or m >= MARKOUT_BAR_C) else "NOT KEPT"
    return s


def record_of(s: dict) -> str:
    def k(a):
        return "nothing resting" if per_1k(a) is None else rv.usd(per_1k(a))

    def m(a):
        return "no fills" if cents(a) is None else f"{cents(a):+.1f}c on {a['m4_cts']:,.0f}"
    out = (f"night {s['n_days']} of {DAYS}, {s['n_quoted']} quoted; net {rv.usd(net(s['tot']))}, per $1k a day "
           f"{k(s['tot'])} against {k(s['base'])} before; 4 h mark-out {m(s['tot'])} against {m(s['base'])}, "
           f"bar {MARKOUT_BAR_C:+.1f}c")
    if s["stop_day"]:
        out += f"; stop rule fired {s['stop_day']:%m/%d}"
    elif s["run"]:
        out += f"; {s['run']} night(s) running under $0"
    if s["tot"]["unvalued"]:
        out += f"; {s['tot']['unvalued']:,.0f} contracts without a mark"
    return out


def review_rows(status_dir: str, day: date) -> list:
    """Evidence section 1c's row (imm_review.sec_tests), scored through `day`; [] before the
    first night and SHOW_AFTER_DAYS past the read day."""
    end = START + timedelta(days=DAYS)
    if not START <= day < end + timedelta(days=SHOW_AFTER_DAYS):
        return []
    s = build(status_dir, day)
    y = s["daily"][-1]["a"] if s["daily"][-1]["day"] == day else Counter()
    t = s["tot"]
    return [{
        "key": KEY, "label": LABEL, "kind": "ab", "status": s["verdict"], "series": sorted(SERIES),
        "how": "eight season-total and seeding ladders rest 1.5x their size 00:00-06:59 ET "
               "(imm_sports_night_report.py)",
        "until": rv.et_bounds(end)[0], "days_left": float(max(0, DAYS - s["n_days"])),
        "since_from": START.isoformat(),
        "day": {"net": net(y), "rew": y["rew"], "pnl": y["pnl"]},
        "d7": {}, "since": {"net": net(t), "rew": t["rew"], "pnl": t["pnl"], "days": s["n_days"]},
        "per_day_7": None, "per_day_before": None,
        "stop_rule": f"STOP: net under $0, {STOP_DAYS} nights running; keep or not on night {DAYS}",
        "record": record_of(s), "verdict": s["verdict"]}]


def enforce(status_dir: str, s: dict, dry: bool = False) -> int:
    """The stop rule: write the bot's off file once it fired. 3 = it ended the trial now."""
    if s["verdict"] != "STOP" or stopped_after(status_dir)[0]:
        print(f"sports nights: {s['verdict']}, nothing to do; {record_of(s)}")
        return 0
    last = [x for x in s["daily"] if x["quoted"]][-STOP_DAYS:]
    why = (f"The ladders' nights ran net under $0 {STOP_DAYS} times running ("
           + ", ".join(f"{x['day']:%m/%d} {rv.usd(net(x['a']))}" for x in last) + f"). {record_of(s)}")
    if dry:
        print(f"sports nights: would end it. {why}")
        return 0
    with open(os.path.join(status_dir, OFF_FILE), "w", encoding="utf-8") as fh:
        fh.write(f"{datetime.now().astimezone().isoformat()} imm_sports_night_report.py --enforce: stopped after "
                 f"the night of {s['stop_day']}. {why}\n")
    print(f"sports nights ENDED: the ladders are back at their usual overnight size. {why}")
    return 3


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The sports ladders' overnight size: its score and stop rule")
    ap.add_argument("--day", help="score through the night of this ET day (default: yesterday)")
    ap.add_argument("--enforce", action="store_true", help="end the trial when its stop rule fired (exit 3)")
    ap.add_argument("--dry", action="store_true", help="with --enforce: say it, write nothing")
    a = ap.parse_args(argv)
    if not rv.STATUS_DIR:
        print("! no STATUS_DIR")
        return 1
    day = date.fromisoformat(a.day) if a.day else datetime.now(qw.ET).date() - timedelta(days=1)
    if day < START:
        print(f"sports nights: the first is {START}; nothing to score through {day}")
        return 0
    s = build(rv.STATUS_DIR, day)
    if a.enforce:
        return enforce(rv.STATUS_DIR, s, a.dry)
    for x in s["daily"]:
        b = x["a"]
        print(f"{x['day']}  rewards {rv.usd(b['rew'])}  trading {rv.usd(b['pnl'])}  net {rv.usd(net(b))}  "
              f"resting ${b['rest'] / (LAST_HOUR + 1):,.0f}  contracts {b['cts']:,.0f}"
              + ("" if x["quoted"] else "  (no reading)"))
    print(f"{s['verdict']}: {record_of(s)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
