#!/usr/bin/env python3
"""payout_floor.py -- which payout minimum a program period is under: Kalshi's $1.00 a market
per period, or the $0.01 a market per Reward Day that its 2026-12-15 program amendment brings in.

Jack 2026-12-10: "kalshi confirmed that the $1 min threshold will go away and be $0.01", and for
a new market's entry bar after it "Yes, flat $0.20"; 2026-12-26: "Yes to all", to "Prepare the
$0.01 payout switch now, to go live only on Kalshi's notice".

THE FILING takes effect "upon exchange notice", on or after 2026-12-31. From then a Time Period
is 1 to 31 whole Reward Days (24 hours each, from the period's start). Each Reward Day is scored
and paid by itself, at $0.01 or more, rounded down to the cent, within a day of its end.

DORMANT UNTIL A DATE IS SET. With no payout_floor_switch.json in the IMM's status folder, or one
without a date, every reader has the $1.00 rule exactly as before. Once Kalshi's notice is out:

  python payout_floor.py status
  python payout_floor.py set --at 2027-01-05T05:00Z --note "notice of 1/02"
  python payout_floor.py set --at ... --running       periods already running are covered too
  python payout_floor.py set --at ... --no-new-bar    the $0.01 minimum, new markets still at $1.10
  python payout_floor.py set --at ... --no-wave-rules   the wave tools keep their $ a period rules
  python payout_floor.py set --at ... --no-cheap-rules  the cheap-side books and trials keep theirs
  python payout_floor.py off                          the $1.00 rule everywhere again

The bot re-reads the file at every universe refresh: no restart, either way.

WHAT IT DECIDES
  is_new(start)        a period is under $0.01 when it starts at or after the date. One already
                       running at the date keeps $1.00 unless --running (the filing does not
                       say). An unknown start keeps $1.00.
  entry_rate(event)    D1: a market the bot does not hold yet needs $0.20 a day of modelled reward
                       instead of $1.10 projected over the period. For the first 14 days a fixed
                       half of the events (a hash) keeps $1.10, so the bar is measured against it.
  pay_units(periods)   what the minimum applies to: a whole period under $1.00, each Reward Day
                       under $0.01.
  wave_rate(start)     the wave tools (Jack 2026-12-30: "Yes", to the wave and cheap-book rules on
                       a per-day rate): in a period under $0.01 nothing steps a market's size up
                       to reach a dollar, and a market is listed, and paused, on $0.10 a day of
                       modelled reward, not $1.10 / $0.75 over the period. None: their $ rules stand.
  cheap_rate(start)    the cheap-side books and the foot traffic and longshot trials, the same
                       way: no top-up toward $1.20, and a rung lists and stays on $0.20 a day.
The plan: run-logs/incentive-mm/daily_review/moat/payout_floor_switch.md (private)."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

STATUS_DIR = os.environ.get("IMM_STATUS_DIR", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "run-logs", "incentive-mm"))
FILE = "payout_floor_switch.json"
OLD_FLOOR = 1.00
NEW_FLOOR = 0.01
NEW_BAR_PER_DAY = 0.20                  # D1 (Jack 2026-12-10)
SPLIT_DAYS = 14.0                       # D1's random half, days from the date
WAVE_RATE_PER_DAY = 0.10                # the wave books' break-even (measured 12/10, again 12/30)
CHEAP_RATE_PER_DAY = 0.20               # the cheap-side books: D1's own rate
EARLIEST = datetime(2026, 12, 31, tzinfo=timezone.utc)      # the filing: no date before this


@dataclass(frozen=True)
class Switch:
    effective: datetime
    running: bool = False
    bar: Optional[float] = NEW_BAR_PER_DAY        # None: a new market keeps the $1.10 bar
    split_days: float = SPLIT_DAYS                # 0: every event on the new bar at once
    note: str = ""
    wave: Optional[float] = WAVE_RATE_PER_DAY     # None: the wave tools keep their $ rules
    cheap: Optional[float] = CHEAP_RATE_PER_DAY   # None: the cheap books and trials keep theirs


_sw: Optional[Switch] = None            # None = today's rule. Only load() sets it
_seen: tuple = ()                       # (path, mtime, size) of the last read
error = ""                              # why the last read was refused ("" = none)


def _when(v) -> Optional[datetime]:
    """A UTC datetime from an ISO string, epoch seconds or a datetime; None if it is none."""
    if isinstance(v, bool) or v is None or v == "":
        return None
    try:
        if isinstance(v, (int, float)):
            return datetime.fromtimestamp(float(v), timezone.utc)
        d = v if isinstance(v, datetime) else datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError):
        return None
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


def parse(data) -> Optional[Switch]:
    """The switch in the file's data; None without a date. ValueError when it cannot be read."""
    if not isinstance(data, dict):
        raise ValueError("not an object")
    if not data.get("effective_at"):
        return None
    eff = _when(data["effective_at"])
    if eff is None:
        raise ValueError(f"effective_at {data['effective_at']!r} is not a time")
    if eff < EARLIEST:
        raise ValueError(f"effective_at {eff.isoformat()} is before {EARLIEST:%Y-%m-%d}, the filing's earliest")
    bar, split = data.get("new_bar_per_day", NEW_BAR_PER_DAY), data.get("split_days", SPLIT_DAYS)
    wave = data.get("wave_rate_per_day", WAVE_RATE_PER_DAY)
    cheap = data.get("cheap_rate_per_day", CHEAP_RATE_PER_DAY)
    for name, v in (("new_bar_per_day", bar), ("split_days", split), ("wave_rate_per_day", wave),
                    ("cheap_rate_per_day", cheap)):
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))
                              or not math.isfinite(v) or v < 0):
            raise ValueError(f"{name} {v!r} is not a number of 0 or more")
    return Switch(eff, data.get("running_periods") is True, None if bar is None else float(bar),
                  float(split or 0.0), str(data.get("note") or ""),
                  None if wave is None else float(wave), None if cheap is None else float(cheap))


def load(status_dir: Optional[str] = None) -> bool:
    """Read the file if it changed; True when the switch did. No file = the $1.00 rule. A file
    that cannot be read keeps what was in force (`error` says why)."""
    global _sw, _seen, error
    path = os.path.join(status_dir or STATUS_DIR, FILE)
    try:
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        key = (path, None, None)
    except OSError as e:
        error = f"{type(e).__name__}: {e}"
        return False
    if key == _seen:
        return False
    new = None
    if key[1] is not None:
        try:
            with open(path, encoding="utf-8") as fh:
                new = parse(json.load(fh))
        except (OSError, ValueError) as e:
            error, _seen = f"{type(e).__name__}: {e}", key
            return False
    old, _sw, _seen, error = _sw, new, key, ""
    return new != old


def current() -> Optional[Switch]:
    return _sw


def is_new(start, at=None) -> bool:
    """True: the period that began at `start` is under the $0.01 rule at `at` (default now)."""
    sw = _sw
    if sw is None:
        return False
    s = _when(start)
    if s is None or (_when(at) or datetime.now(timezone.utc)) < sw.effective:
        return False
    return sw.running or s >= sw.effective


def floor_of(start, old: float = OLD_FLOOR, at=None) -> float:
    """The least a period that began at `start` must reach to be paid."""
    return NEW_FLOOR if is_new(start, at) else old


def split_half(event: str) -> bool:
    """D1's fixed half: True = the $0.20/day bar from the first day."""
    return hashlib.sha256(("payout-bar:" + (event or "")).encode()).digest()[0] % 2 == 1


def entry_rate(event: str, start, at=None) -> Optional[float]:
    """$ a day a market the bot does not hold yet must be modelled to earn, in a period under the
    $0.01 rule. None: the bot's own projected bar stands ($1.10)."""
    sw = _sw
    if sw is None or sw.bar is None or not is_new(start, at):
        return None
    now = _when(at) or datetime.now(timezone.utc)
    if now < sw.effective + timedelta(days=sw.split_days) and not split_half(event):
        return None
    return sw.bar


def wave_rate(start, at=None) -> Optional[float]:
    """$ a day of modelled reward a wave market needs to be listed, and to stay on, in a period
    under the $0.01 rule; its size steps toward a dollar stop there too. None: the wave tools'
    own $ a period rules stand (no date set, an earlier period, or --no-wave-rules)."""
    sw = _sw
    return sw.wave if sw is not None and is_new(start, at) else None


def cheap_rate(start, at=None) -> Optional[float]:
    """The same for a cheap-side book or a trial rung. None: their $ a period rules stand."""
    sw = _sw
    return sw.cheap if sw is not None and is_new(start, at) else None


def pay_units(periods, old: float = OLD_FLOOR) -> List[Tuple[int, float, float, float, bool]]:
    """[(period index, start, end, minimum, daily)] in epoch seconds: what Kalshi holds its
    minimum against. A period under the $1.00 rule is one unit; under $0.01 each Reward Day is."""
    out = []
    for i, (a, b) in enumerate(periods):
        if not is_new(a, b):
            out.append((i, a, b, old, False))
            continue
        n = max(1, int(math.ceil((b - a) / 86400.0 - 1e-9)))
        out += [(i, a + k * 86400.0, min(b, a + (k + 1) * 86400.0), NEW_FLOOR, True) for k in range(n)]
    return out


def paid(amount: float, floor: float, daily: bool) -> float:
    """What Kalshi pays on one unit's modelled `amount`: nothing under its minimum; a Reward Day
    is rounded down to the cent."""
    if daily:
        amount = math.floor(amount * 100.0 + 1e-6) / 100.0
    return amount if amount >= floor else 0.0


def describe(sw: Optional[Switch] = None) -> str:
    sw = sw or _sw
    if sw is None:
        return "payout minimum: $1.00 a market per period (no date set for $0.01)"
    half = (f" (a fixed half of the events keeps $1.10 to "
            f"{sw.effective + timedelta(days=sw.split_days):%Y-%m-%d %H:%MZ})" if sw.split_days > 0 else "")
    bar = "a new market keeps the $1.10 bar" if sw.bar is None else f"a new market needs ${sw.bar:.2f} a day{half}"
    wave = ("the wave tools keep their $ rules" if sw.wave is None
            else f"waves list and pause on ${sw.wave:.2f} a day, no size steps to a dollar")
    cheap = ("the cheap books and trials keep theirs" if sw.cheap is None
             else f"cheap books and trials on ${sw.cheap:.2f} a day, no top-up")
    return (f"payout minimum: $0.01 a market per Reward Day "
            f"{'in every period from' if sw.running else 'for periods that start from'} "
            f"{sw.effective:%Y-%m-%d %H:%MZ}; {bar}; {wave}; {cheap}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Kalshi's payout minimum: the $0.01 switch")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("off")
    p = sub.add_parser("set")
    p.add_argument("--at", required=True, help="the effective time in Kalshi's notice, with its zone")
    p.add_argument("--running", action="store_true", help="periods already running then are covered")
    p.add_argument("--bar", type=float, default=NEW_BAR_PER_DAY, help="$ a day for a new market")
    p.add_argument("--no-new-bar", action="store_true", help="a new market keeps the $1.10 bar")
    p.add_argument("--split-days", type=float, default=SPLIT_DAYS, help="days of the random half; 0 = none")
    p.add_argument("--wave-rate", type=float, default=WAVE_RATE_PER_DAY, help="$ a day for a wave market")
    p.add_argument("--no-wave-rules", action="store_true", help="the wave tools keep their $ a period rules")
    p.add_argument("--cheap-rate", type=float, default=CHEAP_RATE_PER_DAY,
                   help="$ a day for a cheap-side book or a trial rung")
    p.add_argument("--no-cheap-rules", action="store_true", help="the cheap books and trials keep theirs")
    p.add_argument("--note", default="", help="the notice it rests on")
    a = ap.parse_args(argv)
    path = os.path.join(STATUS_DIR, FILE)
    if a.cmd == "off" and os.path.exists(path):
        os.remove(path)
    elif a.cmd == "set":
        data = {"effective_at": a.at, "running_periods": a.running, "split_days": a.split_days,
                "new_bar_per_day": None if a.no_new_bar else a.bar, "note": a.note,
                "wave_rate_per_day": None if a.no_wave_rules else a.wave_rate,
                "cheap_rate_per_day": None if a.no_cheap_rules else a.cheap_rate,
                "set_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        try:
            if datetime.fromisoformat(a.at.strip().replace("Z", "+00:00")).tzinfo is None:
                raise ValueError(f"--at {a.at}: give its zone too, e.g. 2027-01-05T00:00-05:00")
            parse(data)
        except ValueError as e:
            print(f"! {e}")
            return 1
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
        os.replace(tmp, path)
    load(STATUS_DIR)
    print(f"! {FILE}: {error}" if error else describe())
    return 1 if error else 0


if __name__ == "__main__":
    sys.exit(main())
