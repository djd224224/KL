#!/usr/bin/env python3
r"""imm_pilot_ends.py -- A PILOT'S END, ARMED (Jack 2026-12-07, "yes to all of these asks", of the
review's ask "Enrol KXSATRADEBAL at x1 as a pilot, with a release-calendar row for its print, and
end it at -$25 cumulative?").

    python imm_pilot_ends.py [--dry]        # one pass (run_imm_daily_review.ps1, after collect)
    python imm_pilot_ends.py show           # every pilot: its net so far against its end

THE FILE (the bot's STATUS_DIR), written by hand when a pilot is enrolled:
  pilot_ends.json  {"pilots": {"<SERIES>": {"from": "YYYY-MM-DD", "end_usd": -25, "why": "..."}}}
                   "from" is the first ET day that counts (the enrolment day); "end_usd" the
                   cumulative net at or under which the pilot ends (a negative number). A pass
                   adds "ended": {...} to a pilot it ends and never touches that pilot again.

A PASS, for every pilot not ended:
  - its net = the series' rewards (modelled) plus its trading (marked to market at the last
    trade) on every archived ET day from "from" on -- the dashboard's day archive, the rows the
    review's net is made of;
  - net at or under end_usd -> the series comes out of extra_allow_series.json (the enrolment
    the pilot rides; the bot reloads it by mtime, no restart), the pilot is marked ended with
    its net, and the pass exits 3 so the launcher emails Jack;
  - otherwise it reports the net against the end and waits.
Ending stops new quoting. It does not sell what the series holds.

A pilot whose days are not all in the archive (a day missing between "from" and the newest
archived day, or a day file that will not read) is not ended on a part of its net: the pass
says which days and exits 1, so the launcher alerts. A pilots or allow file that will not read
changes nothing (exit 1). IMM_PILOT_ENDS=0 turns the ending off: the pass still reads and
reports.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import imm_review as rv  # noqa: E402

PILOTS_NAME = "pilot_ends.json"
ALLOW_NAME = "extra_allow_series.json"
EXIT_ENDED = 3


class Unreadable(Exception):
    """A pilots or allow file that is there but will not read, or is not in its shape."""


def status_dir() -> str:
    if not rv.STATUS_DIR:
        rv.configure()
    return rv.STATUS_DIR


def pilots_path() -> str:
    return os.environ.get("IMM_PILOT_ENDS_FILE") or os.path.join(status_dir(), PILOTS_NAME)


def allow_path() -> str:
    return os.environ.get("IMM_EXTRA_ALLOW_FILE") or os.path.join(status_dir(), ALLOW_NAME)


def ending_off() -> Optional[str]:
    v = os.environ.get("IMM_PILOT_ENDS")
    if v is not None and v.strip().lower() in ("0", "off", "false", "no"):
        return "IMM_PILOT_ENDS=0"
    return None


def _load(path: str) -> dict:
    """The JSON object at `path`; {} with no file; Unreadable otherwise."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise Unreadable(f"{path} will not read ({e})") from e
    if not isinstance(d, dict):
        raise Unreadable(f"{path} is not a JSON object")
    return d


def _save(path: str, d: dict, **dump_kw) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, **dump_kw)
    try:
        from replace_retry import replace_retry      # the bot may be reading it (Windows)
    except ImportError:                              # pragma: no cover
        replace_retry = os.replace
    replace_retry(tmp, path)


def _f(x) -> float:
    try:
        v = float(x)
        return v if math.isfinite(v) else 0.0
    except (TypeError, ValueError):
        return 0.0


def load_pilots() -> dict:
    """The whole pilots file (other keys kept), every live pilot in its shape -- or Unreadable."""
    d = _load(pilots_path())
    pilots = d.get("pilots")
    if pilots is None:
        d["pilots"] = pilots = {}
    if not isinstance(pilots, dict):
        raise Unreadable(f"{pilots_path()}: \"pilots\" is not an object")
    for s, e in pilots.items():
        if not isinstance(e, dict):
            raise Unreadable(f"{pilots_path()}: {s} is not an object")
        if e.get("ended"):
            continue
        try:
            date.fromisoformat(str(e.get("from")))
        except ValueError as ex:
            raise Unreadable(f"{pilots_path()}: {s}'s \"from\" is not a YYYY-MM-DD day") from ex
        try:
            end = float(e.get("end_usd"))
        except (TypeError, ValueError) as ex:
            raise Unreadable(f"{pilots_path()}: {s}'s \"end_usd\" is not a number") from ex
        if not math.isfinite(end) or end >= 0:
            raise Unreadable(f"{pilots_path()}: {s}'s \"end_usd\" must be a negative number")
    return d


def series_net(series: str, frm: str) -> dict:
    """The series' rewards, trading and net over every archived ET day from `frm` on, and the
    days it could not count ("gaps": missing or unreadable day files)."""
    days = [d for d in rv.archive_days() if d >= frm]
    rew = pnl = 0.0
    markets = set()
    gaps: List[str] = []
    counted: List[str] = []
    if days:
        want, d0 = [], date.fromisoformat(max(frm, days[0]))
        while d0.isoformat() <= days[-1]:
            want.append(d0.isoformat())
            d0 += timedelta(days=1)
        if frm < days[0]:                      # the archive starts after the pilot did
            gaps.append(f"{frm}..{(date.fromisoformat(days[0]) - timedelta(days=1)).isoformat()}")
        have = set(days)
        gaps += [d for d in want if d not in have]
        for d in days:
            blob = rv.load_archive(d)
            if blob is None:
                gaps.append(f"{d} (will not read)")
                continue
            counted.append(d)
            for t, v in rv.market_rows(blob):
                if rv.series_of(t) == series:
                    rew += _f(v.get("rew"))
                    pnl += _f(v.get("pnl"))
                    markets.add(t)
    return {"rew": round(rew, 2), "pnl": round(pnl, 2), "net": round(rew + pnl, 2),
            "days": len(counted), "first": counted[0] if counted else None,
            "last": counted[-1] if counted else None, "markets": len(markets), "gaps": gaps}


def _usd(x: float) -> str:
    return f"{'-' if x < 0 else '+'}${abs(x):,.2f}"


def remove_from_allow(series: str, dry: bool) -> bool:
    """Take `series` out of the allow file; True if it was there. Its other names, their order
    and any other key stay as they were."""
    path = allow_path()
    d = _load(path)
    cur = d.get("series")
    if cur is None:
        return False
    if not isinstance(cur, list):
        raise Unreadable(f"{path}: \"series\" is not a list")
    keep = [s for s in cur if str(s).strip() != series]
    if len(keep) == len(cur):
        return False
    if not dry:
        d["series"] = keep
        _save(path, d, indent=1)
    return True


def run(dry: bool = False, now: Optional[datetime] = None) -> Tuple[List[str], List[str], bool]:
    """One pass -> (its lines, the series it ended, whether a pilot could not be judged)."""
    now = now or datetime.now(timezone.utc)
    off = ending_off()
    dry = dry or bool(off)
    d = load_pilots()
    pilots = d["pilots"]
    live = sorted(s for s, e in pilots.items() if not e.get("ended"))
    if not live:
        return ["no pilot with an end is running (pilot_ends.json)"], [], False
    lines: List[str] = []
    ended: List[str] = []
    blocked = False
    for s in live:
        e = pilots[s]
        end = float(e["end_usd"])
        n = series_net(s, str(e["from"]))
        what = (f"{s}: net {_usd(n['net'])} over {n['days']} day(s) from {e['from']} "
                f"(rewards {_usd(n['rew'])} modelled, trading {_usd(n['pnl'])} marked; "
                f"{n['markets']} market(s)), end at {_usd(end)}")
        if n["gaps"]:
            blocked = True
            lines.append(f"{what}: NOT JUDGED -- the archive is missing {', '.join(n['gaps'][:6])}"
                         + (f" (+{len(n['gaps']) - 6})" if len(n['gaps']) > 6 else ""))
            continue
        if n["net"] > end:
            lines.append(f"{what}: running ({_usd(n['net'] - end)} above the end)")
            continue
        was_in = remove_from_allow(s, dry)
        word = "WOULD END" if dry else "ENDED"
        lines.append(f"{what}: {word} -- "
                     + ("out of extra_allow_series.json, the bot stops quoting it at its next "
                        "reload; what it holds is not sold" if was_in else
                        "it was not in extra_allow_series.json any more")
                     + (f" [{off}: nothing changed]" if off else ""))
        if dry:
            continue
        e["ended"] = {"at": now.isoformat(timespec="seconds"), "net": n["net"], "rew": n["rew"],
                      "pnl": n["pnl"], "days": n["days"], "last_day": n["last"],
                      "removed": was_in}
        ended.append(s)
    if ended:
        _save(pilots_path(), d, indent=1, sort_keys=True)
    return lines, ended, blocked


def cmd_show() -> int:
    d = load_pilots()
    if not d["pilots"]:
        print("no pilot in pilot_ends.json")
        return 0
    for s, e in sorted(d["pilots"].items()):
        if e.get("ended"):
            x = e["ended"]
            print(f"{s}: ENDED {x.get('at')} at net {_usd(_f(x.get('net')))} over {x.get('days')} day(s)")
            continue
        n = series_net(s, str(e["from"]))
        print(f"{s}: net {_usd(n['net'])} over {n['days']} day(s) from {e['from']}, end at "
              f"{_usd(float(e['end_usd']))}" + (f"; archive gaps {n['gaps']}" if n["gaps"] else ""))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", nargs="?", default="run", choices=("run", "show"))
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args(argv)
    if not rv.STATUS_DIR:
        rv.configure()
    try:
        if a.cmd == "show":
            return cmd_show()
        lines, ended, blocked = run(dry=a.dry)
    except Unreadable as e:
        print(f"! {e} -- nothing ended, nothing saved; fix the file")
        return 1
    for ln in lines:
        print(("DRY " if a.dry else "") + ln)
    if ended:
        return EXIT_ENDED
    return 1 if blocked else 0


if __name__ == "__main__":
    sys.exit(main())
