#!/usr/bin/env python3
"""LOW-RISK MODE for the IMM (Jack 2026-12-18: "Build a low-risk mode on IMM, that
lowers my overall risk for when I'm away from internet for multiple days").

    python imm_low_risk.py on        # turn it on (the running bot picks it up next cycle)
    python imm_low_risk.py status    # is it on, where it stands
    python imm_low_risk.py off       # back to normal

The switch is a file, run-logs/incentive-mm/low_risk_mode.json: there = on, gone =
off. No restart either way. It stays on until it is turned off, so a late return
changes nothing. A switch file that cannot be read counts as ON at the defaults.

While it is on the bot:
  1. rests SIZE (half) of the size it would rest wherever an order adds to a
     position. Orders that close a position keep their size. 1c / 99c pads keep
     theirs too: they hold a side at the size Kalshi needs to pay it.
  2. adds at most EVENT_USD ($150) to any one event from the moment it was turned
     on: the cash its fills put in, less the cash its closes took back. One side of
     one market never rests more than what is left of that. An event with nothing
     left quotes only the side that closes.
  3. adds nothing on a series it had never traded or quoted before it was turned on.
  4. takes nothing (the rain directional take stands down).
  5. cancels everything and STAYS stopped, past the daily roll, once the bot is
     down NET_STOP ($4,000) since the mode was turned on -- trading P&L plus
     estimated rewards -- for STOP_MINUTES (30) in a row. The daily halts reset at
     5am CT, so on their own they allow a new loss every day nobody is there. Only
     turning the mode off clears it.

It does not sell what the bot already holds, and it covers the IMM alone.

THE NUMBERS (replay of the bot's own fills at 3-hour marks, 52 overlapping 7-day
windows from 10/20 to 12/17, about 8 separate weeks; the replay's trading P&L is
-$48,772 against the digest's -$48,785 over the same 54 days): trading over 7 days
averaged -$6,040 as the bot ran and -$2,887 here; its worst window -$10,317 and
-$6,516. A close stop made the worst windows worse (it stops in the dip and gives up
the rewards after it), so the stop sits where no 3-, 7- or 10-day window reached it
at these settings. The replay does not count rule 3, nor that smaller orders draw
fewer fills, so it errs on the high side of the loss. Rewards are MODELLED at about
60% of normal on the size tests' 0.55 elasticity, 40% if share falls with size.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
SWITCH_FILE = "low_risk_mode.json"
STATUS_FILE = "status_incentive_mm.json"

SIZE = 0.5
EVENT_USD = 150.0
NET_STOP = 4000.0
STOP_MINUTES = 30.0
# the stop counts at most this much of the bot's own reward estimate a day: an
# estimate gone wrong cannot hide a loss (the 60 days to 12/17 averaged ~$1,500)
REWARD_CREDIT_PER_DAY = 1500.0
STOP_MIN_READS = 3


@dataclass(frozen=True)
class Settings:
    since: str                       # the session: a new `since` starts afresh
    size: float = SIZE
    event_usd: float = EVENT_USD
    net_stop: float = NET_STOP
    new_series: bool = False         # True: a series new since the start may add too
    note: str = ""                   # why a value or the whole file was not used


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _epoch(s: str) -> Optional[float]:
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def _num(v, lo: float, hi: float) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(float(v)) and lo <= float(v) <= hi else None


def read_switch(path: str) -> Optional[Settings]:
    """The switch as it stands: None = off (no file). A file that is there always
    means on: whatever in it cannot be used falls back to its default, named in
    `note`."""
    try:
        mtime = os.path.getmtime(path)
    except FileNotFoundError:
        return None
    except OSError as e:
        return Settings(since="unreadable", note=f"the switch file cannot be read ({e}): defaults")
    try:
        with open(path, encoding="utf-8-sig") as f:
            js = json.load(f)
        if not isinstance(js, dict):
            raise ValueError("not an object")
    except (OSError, ValueError) as e:
        return Settings(since=_iso(mtime), note=f"the switch file cannot be read ({e}): defaults")
    bad = []
    out = {}
    for key, lo, hi, dflt in (("size", 0.0, 1.0, SIZE), ("event_usd", 0.0, 1e6, EVENT_USD),
                              ("net_stop", 100.0, 1e6, NET_STOP)):
        if key not in js:
            out[key] = dflt
            continue
        v = _num(js[key], lo, hi)
        if v is None:
            bad.append(f"{key} {js[key]!r} -> {dflt:g}")
        out[key] = dflt if v is None else v
    since = js.get("since")
    if not isinstance(since, str) or _epoch(since) is None:
        since = _iso(mtime)
    return Settings(since=since, new_series=js.get("new_series") is True,
                    note=("not used: " + ", ".join(bad)) if bad else "", **out)


# ---------------------------------------------------------------------------
# the session: what the bot keeps while the mode is on (in imm_state.json)
# ---------------------------------------------------------------------------

def new_session(st: Settings, now_ts: float, known_series: Optional[Iterable[str]]) -> dict:
    """known_series None: the bot has not picked its markets yet, so nothing is new
    until it says what it knows."""
    return {"since": st.since, "at": now_ts,
            "known": None if known_series is None else sorted(set(known_series)),
            "added": {}, "base": None, "pnl": 0.0, "rew": 0.0, "rew_seen": None,
            "low_since": 0.0, "low_reads": 0, "tripped": 0.0, "trip_net": 0.0,
            "halt": 0.0}                 # the halted_until the stop itself set


def load_session(js) -> dict:
    """The saved session, {} when there is none or it cannot be used."""
    try:
        s = new_session(Settings(since=str(js["since"])), float(js["at"]),
                        None if js["known"] is None else [str(x) for x in js["known"]])
        s["added"] = {str(k): float(v) for k, v in (js.get("added") or {}).items()}
        s["base"] = None if js.get("base") is None else float(js["base"])
        s["rew_seen"] = None if js.get("rew_seen") is None else float(js["rew_seen"])
        for k in ("pnl", "rew", "low_since", "tripped", "trip_net", "halt"):
            s[k] = float(js.get(k) or 0.0)
        s["low_reads"] = int(js.get("low_reads") or 0)
        return s
    except (KeyError, TypeError, ValueError):
        return {}


def note_fill(added: Dict[str, float], event: str, book_side: str, count: float,
              px_cents: float, pos_before: float) -> float:
    """Book a fill on its event's budget: the contracts that add to the position
    use what they cost, those that close it give back what they sold for (never
    below 0). Returns the event's dollars used."""
    s = 1.0 if book_side == "bid" else -1.0
    close = min(count, max(0.0, -s * pos_before))
    pays = (px_cents if s > 0 else 100.0 - px_cents) / 100.0
    used = added.get(event, 0.0) + (count - close) * pays
    used = max(0.0, used - close * (1.0 - pays))
    if used > 0.005:
        added[event] = used
    else:
        added.pop(event, None)
    return used


def _px(q) -> float:
    return q.price_exact if q.price_exact is not None else float(q.price_cents)


def cut_quotes(quotes: list, size: float, left_of: Callable[[str], float],
               pos_of: Callable[[str], float]) -> Tuple[list, int]:
    """(`quotes` at low-risk size, how many were cut or dropped). On each side of
    each market, the contracts that close the position are free (best price first);
    the rest go to `size` of themselves (pads keep theirs), then that side's adding
    dollars are held to left_of(ticker), what its event may still add. A cut quote
    carries keep_max, so the diff never keeps a bigger order resting."""
    sides: Dict[Tuple[str, str], List[int]] = {}
    for i, q in enumerate(quotes):
        sides.setdefault((q.ticker, q.book_side), []).append(i)
    out: List[Optional[object]] = list(quotes)
    cut = 0
    for (t, side), idx in sides.items():
        held = float(pos_of(t) or 0.0)
        free = int(math.floor(max(0.0, -held if side == "bid" else held) + 1e-9))
        left = max(0.0, float(left_of(t)))
        idx.sort(key=lambda i: -_px(quotes[i]) if side == "bid" else _px(quotes[i]))
        closes, adds, unit = {}, {}, {}
        for i in idx:
            q = quotes[i]
            closes[i] = min(int(q.count), free)
            free -= closes[i]
            n = int(q.count) - closes[i]
            adds[i] = n if q.is_pad or n <= 0 or size <= 0 else max(1, int(math.floor(n * size + 1e-9)))
            if size <= 0:
                adds[i] = 0
            unit[i] = (_px(q) if side == "bid" else 100.0 - _px(q)) / 100.0
        pads = sum(adds[i] * unit[i] for i in idx if quotes[i].is_pad)
        rungs = sum(adds[i] * unit[i] for i in idx if not quotes[i].is_pad)
        if pads + rungs > left + 1e-9:
            # the rungs give way first; pads alone past the budget go altogether
            keep = (left - pads) / rungs if rungs > 1e-9 and pads < left else 0.0
            for i in idx:
                if not quotes[i].is_pad:
                    adds[i] = int(math.floor(adds[i] * keep + 1e-9))
                elif keep <= 0.0:
                    adds[i] = 0
        for i in idx:
            new = closes[i] + adds[i]
            if new < int(quotes[i].count):
                cut += 1
                out[i] = replace(quotes[i], count=new, keep_max=float(new)) if new >= 1 else None
    return [q for q in out if q is not None], cut


def add_reward(s: dict, est_today: float) -> None:
    """Carry the day's estimated rewards into the session: what it grew by since
    the last look (a smaller figure is a new day's)."""
    est = max(0.0, float(est_today or 0.0))
    seen = s.get("rew_seen")
    if seen is not None:
        s["rew"] += est - seen if est >= seen else est
    s["rew_seen"] = est


def net_since(s: dict, now_ts: float) -> Tuple[float, float]:
    """(net since the mode was turned on, the rewards it counts)."""
    days = max(0.0, now_ts - s["at"]) / 86400.0
    rew = min(s["rew"], REWARD_CREDIT_PER_DAY * days)
    return s["pnl"] + rew, rew


def judge_stop(s: dict, total_pnl: Optional[float], est_today: float, now_ts: float,
               net_stop: float, closed: bool) -> bool:
    """One full cycle's look at the stop; True when it trips now. `total_pnl` is the
    bot's lifetime P&L (realized + marks), None while its marks cannot be trusted.
    The first good one is the session's zero. While Kalshi is closed nothing is
    judged: the marks of a closed book dip and come back (12/17: $1,729)."""
    add_reward(s, est_today)
    if s["tripped"]:
        return False
    if total_pnl is None or closed:
        s["low_since"], s["low_reads"] = 0.0, 0
        return False
    if s["base"] is None:
        s["base"] = total_pnl
    s["pnl"] = total_pnl - s["base"]
    net, _rew = net_since(s, now_ts)
    if net > -net_stop:
        s["low_since"], s["low_reads"] = 0.0, 0
        return False
    s["low_reads"] += 1
    if not s["low_since"]:
        s["low_since"] = now_ts
    if s["low_reads"] < STOP_MIN_READS or now_ts - s["low_since"] < STOP_MINUTES * 60.0:
        return False
    s["tripped"], s["trip_net"] = now_ts, net
    return True


def at_budget(s: dict, event_usd: float) -> int:
    return sum(1 for v in s["added"].values() if v >= event_usd - 1.0)


def status_block(st: Optional[Settings], s: dict, now_ts: float) -> dict:
    """The status file's `low_risk` block."""
    if st is None or not s:
        return {"on": False}
    net, rew = net_since(s, now_ts)
    return {"on": True, "since": st.since, "size": st.size, "event_usd": st.event_usd,
            "net_stop": st.net_stop, "new_series": st.new_series, "note": st.note,
            "trading": round(s["pnl"], 2), "rewards": round(rew, 2), "net": round(net, 2),
            "events_added": len(s["added"]), "events_at_budget": at_budget(s, st.event_usd),
            "tripped_at": _iso(s["tripped"]) if s["tripped"] else None}


def describe(st: Settings) -> str:
    return (f"adding orders at {st.size:.0%} size, ${st.event_usd:,.0f} an event since it was "
            f"turned on, " + ("" if st.new_series else "nothing added on new series, ")
            + f"stop for good at -${st.net_stop:,.0f} net" + (f" [{st.note}]" if st.note else ""))


def line(st: Settings, s: dict, now_ts: float) -> str:
    """The cycle log's low-risk line."""
    net, rew = net_since(s, now_ts)
    return (f"low-risk mode: since {st.since} net ${net:+,.0f} of -${st.net_stop:,.0f} stop "
            f"(trading ${s['pnl']:+,.0f} + est rewards ${rew:,.0f}), {at_budget(s, st.event_usd)} "
            f"event(s) at their ${st.event_usd:,.0f}")


# ---------------------------------------------------------------------------
# the command
# ---------------------------------------------------------------------------

def _status(dir_: str) -> dict:
    try:
        with open(os.path.join(dir_, STATUS_FILE), encoding="utf-8") as f:
            js = json.load(f)
        return js if isinstance(js, dict) else {}
    except (OSError, ValueError):
        return {}


def show(dir_: str, now_ts: Optional[float] = None) -> str:
    now_ts = time.time() if now_ts is None else now_ts
    st = read_switch(os.path.join(dir_, SWITCH_FILE))
    js = _status(dir_)
    up = _epoch(js.get("updated_at") or "")
    age = None if up is None else (now_ts - up) / 60.0
    b = js.get("low_risk") if isinstance(js.get("low_risk"), dict) else {}
    out = ["LOW-RISK MODE is " + (f"ON since {st.since}: {describe(st)}" if st else "OFF")]
    if age is None:
        out.append("The bot's status file cannot be read: is it running?")
    elif age > 15:
        out.append(f"The bot last reported {age:.0f} minutes ago: is it running?")
    elif st is None:
        out.append("The bot still has it on; it turns off at its next cycle." if b.get("on")
                   else "The bot runs as normal.")
    elif not b.get("on") or b.get("since") != st.since:
        out.append("The bot has not picked it up yet; it does at its next cycle.")
    else:
        out.append(f"The bot has it on: net ${b['net']:+,.0f} since (trading ${b['trading']:+,.0f} + "
                   f"est rewards ${b['rewards']:,.0f}), {b['events_at_budget']} event(s) at their limit.")
        if b.get("tripped_at"):
            out.append(f"STOPPED at {b['tripped_at']}: nothing is quoted until you turn the mode off.")
    return "\n".join(out)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="The IMM's low-risk mode: on, off, status.")
    ap.add_argument("do", choices=("on", "off", "status"))
    ap.add_argument("--size", type=float, default=None, help=f"share of normal size (default {SIZE:g})")
    ap.add_argument("--event-usd", type=float, default=None,
                    help=f"dollars an event may add (default {EVENT_USD:g})")
    ap.add_argument("--net-stop", type=float, default=None,
                    help=f"net loss that stops the bot for good (default {NET_STOP:g})")
    ap.add_argument("--new-series", action="store_true", help="let series new since the start add too")
    ap.add_argument("--wait", type=float, default=0.0, help="minutes to wait for the bot to confirm")
    ap.add_argument("--dir", default=os.path.join(HERE, "run-logs", "incentive-mm"))
    a = ap.parse_args(argv)
    path = os.path.join(a.dir, SWITCH_FILE)
    if a.do == "on":
        for v, lo, hi, what in ((a.size, 0.0, 1.0, "--size"), (a.event_usd, 0.0, 1e6, "--event-usd"),
                                (a.net_stop, 100.0, 1e6, "--net-stop")):
            if v is not None and _num(v, lo, hi) is None:
                print(f"{what} must be between {lo:g} and {hi:g}")
                return 2
        cur = read_switch(path)          # on already: the session goes on
        js = {"since": cur.since if cur and _epoch(cur.since) else _iso(time.time()),
              "size": a.size if a.size is not None else cur.size if cur else SIZE,
              "event_usd": a.event_usd if a.event_usd is not None else cur.event_usd if cur else EVENT_USD,
              "net_stop": a.net_stop if a.net_stop is not None else cur.net_stop if cur else NET_STOP,
              "new_series": bool(a.new_series or (cur is not None and cur.new_series))}
        os.makedirs(a.dir, exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(js, f)
        os.replace(path + ".tmp", path)
    elif a.do == "off":
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
    end = time.time() + 60.0 * max(0.0, a.wait)
    while a.do != "status" and time.time() < end:
        b = _status(a.dir).get("low_risk") or {}
        st = read_switch(path)
        if (st is None and not b.get("on")) or (st is not None and b.get("since") == st.since):
            break
        time.sleep(5)
    print(show(a.dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
