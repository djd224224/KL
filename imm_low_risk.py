#!/usr/bin/env python3
"""LOW-RISK MODE for the IMM (Jack 2026-12-18: "Build a low-risk mode on IMM, that
lowers my overall risk for when I'm away from internet for multiple days"; the same
day: "keep the daily reset", "Don't half size. I want lower tolerance risk limits, but
dont want to decrease overall quoting"; 2026-12-22, before three days away: "set alarm 2
to 3k, and just sit the bot out for 1 hr on both alarms").

    python imm_low_risk.py on        # turn it on (the running bot picks it up next cycle)
    python imm_low_risk.py status    # is it on, where it stands
    python imm_low_risk.py off       # back to normal

The switch is a file, run-logs/incentive-mm/low_risk_mode.json: there = on, gone =
off. No restart either way. It stays on until it is turned off, so a late return
changes nothing. A switch file that cannot be read counts as ON at the defaults.

Orders rest at their full size. While it is on the bot:
  1. cancels everything and SITS OUT for OUT_MINUTES (60) once today's trading P&L plus
     estimated rewards is at -NET_STOP ($3,000) for STOP_MINUTES (30) in a row. After
     the hour it quotes again and the stop measures a fresh $3,000 from the net it
     comes back at (never from above 0). The usual daily halt is -$8,000 of trading
     P&L until the 5am CT roll, and it stays behind this one. --out-minutes 0 = out
     until the roll, as it was built on 12/18.
  1b. the ACCOUNT-VALUE guard (the bot's own $2,000 drop on the whole account) sits
     out the same OUT_MINUTES instead of halting until the roll, then takes a fresh
     anchor. Only while this mode is on: off, that guard halts until the roll.
  2. quotes only the closing side of an event that has added EVENT_USD ($150) since the
     roll: the cash its fills put in, less the cash its closes took back. No order is
     made smaller for it, so one fill can carry an event past the line.
  3. takes nothing (the rain directional take stands down).
  4. with --no-new-series, adds nothing on a series it had never traded or quoted
     before it was turned on. Off by default: series with no reward credit yet earned
     35% of the credits of the next 7 days (10/20 to 12/06), so it costs quoting.

The event limits and the stop's line start again at every roll. It does not sell what the bot already holds, and
it covers the IMM alone.

THE NUMBERS are in INCENTIVE_MM_HANDOFF.md (2026-12-18). With full-size orders and a daily
reset it trims the loss, it does not halve it: most of a bad day is the held book re-marked,
which a stop on new orders cannot touch.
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
from typing import Callable, Dict, Iterable, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
SWITCH_FILE = "low_risk_mode.json"
STATUS_FILE = "status_incentive_mm.json"

EVENT_USD = 150.0
NET_STOP = 3000.0                # Jack 2026-12-22: "set alarm 2 to 3k" (2,000 as built)
STOP_MINUTES = 30.0
# a stop, and the account-value guard while the mode is on, sit out this long and
# then start afresh (Jack 2026-12-22: "just sit the bot out for 1 hr on both
# alarms"); 0 = out until the 5am CT roll
OUT_MINUTES = 60.0
# the stop counts at most this much of the bot's own reward estimate a day: an
# estimate gone wrong cannot hide a loss (the 60 days to 12/17 averaged ~$1,500)
REWARD_CREDIT_PER_DAY = 1500.0
STOP_MIN_READS = 3


@dataclass(frozen=True)
class Settings:
    since: str                       # the session: a new `since` starts afresh
    event_usd: float = EVENT_USD
    net_stop: float = NET_STOP
    new_series: bool = True          # False: a series new since the start adds nothing
    out_minutes: float = OUT_MINUTES  # a stop's sit-out; 0 = until the roll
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
    for key, lo, hi, dflt in (("event_usd", 0.0, 1e6, EVENT_USD), ("net_stop", 100.0, 1e6, NET_STOP),
                              ("out_minutes", 0.0, 1440.0, OUT_MINUTES)):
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
    return Settings(since=since, new_series=js.get("new_series") is not False,
                    note=("not used: " + ", ".join(bad)) if bad else "", **out)


# ---------------------------------------------------------------------------
# the session: what the bot keeps while the mode is on (in imm_state.json)
# ---------------------------------------------------------------------------

def new_session(st: Settings, now_ts: float, known_series: Optional[Iterable[str]],
                day: str = "") -> dict:
    """known_series None: the bot has not picked its markets yet, so nothing is new
    until it says what it knows. `day`: the 5am-CT roll day the counts are for."""
    return {"since": st.since, "at": now_ts,
            "known": None if known_series is None else sorted(set(known_series)),
            "day": day, "added": {}, "pnl": 0.0, "rew": 0.0,
            "low_since": 0.0, "low_reads": 0, "tripped": 0.0, "trip_net": 0.0,
            "halt": 0.0,                 # the halted_until the stop itself set
            # a sit-out behind it: `ref` is the net the stop measures from (0 until
            # the first), `rebase` says the next trusted read sets it, `outs` counts
            # today's
            "ref": 0.0, "rebase": 0, "outs": 0}


def load_session(js) -> dict:
    """The saved session, {} when there is none or it cannot be used."""
    try:
        s = new_session(Settings(since=str(js["since"])), float(js["at"]),
                        None if js["known"] is None else [str(x) for x in js["known"]],
                        str(js.get("day") or ""))
        s["added"] = {str(k): float(v) for k, v in (js.get("added") or {}).items()}
        for k in ("pnl", "rew", "low_since", "tripped", "trip_net", "halt"):
            s[k] = float(js.get(k) or 0.0)
        s["ref"] = min(0.0, float(js.get("ref") or 0.0))
        for k in ("low_reads", "rebase", "outs"):
            s[k] = int(js.get(k) or 0)
        return s
    except (KeyError, TypeError, ValueError):
        return {}


def roll(s: dict, day: str) -> bool:
    """The 5am-CT roll: the event limits and the stop start again. True on a new day."""
    if s["day"] == day:
        return False
    s.update(day=day, added={}, pnl=0.0, rew=0.0, low_since=0.0, low_reads=0,
             tripped=0.0, trip_net=0.0, halt=0.0, ref=0.0, rebase=0, outs=0)
    return True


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


def at_limit(s: dict, event: str, event_usd: float) -> bool:
    return s["added"].get(event, 0.0) >= event_usd - 1.0


def cut_quotes(quotes: list, only_close: Callable[[str], bool],
               pos_of: Callable[[str], float]) -> Tuple[list, int]:
    """(`quotes` with nothing but closing contracts on the tickers only_close() names,
    best price first, how many orders were cut or dropped). Every other order is left
    as it is. A cut quote carries keep_max, so the diff never keeps a bigger one."""
    held = {t for t in {q.ticker for q in quotes} if only_close(t)}
    if not held:
        return quotes, 0
    out = {i: q for i, q in enumerate(quotes) if q.ticker not in held}
    free: Dict[Tuple[str, str], int] = {}
    cut = 0
    for i in sorted((i for i, q in enumerate(quotes) if q.ticker in held),
                    key=lambda i: -_px(quotes[i]) if quotes[i].book_side == "bid" else _px(quotes[i])):
        q = quotes[i]
        k = (q.ticker, q.book_side)
        if k not in free:
            p = float(pos_of(q.ticker) or 0.0)
            free[k] = int(math.floor(max(0.0, -p if q.book_side == "bid" else p) + 1e-9))
        n = min(int(q.count), free[k])
        free[k] -= n
        if n == int(q.count):
            out[i] = q
            continue
        cut += 1
        if n >= 1:
            out[i] = replace(q, count=n, keep_max=float(n))
    return [out[i] for i in sorted(out)], cut


def out_until(st: Optional[Settings], now_ts: float, roll_ts: float) -> float:
    """When a stop that trips now ends: OUT_MINUTES on, never past the roll; the roll
    itself with the mode off or out_minutes 0."""
    if st is None or st.out_minutes <= 0:
        return roll_ts
    return min(roll_ts, now_ts + 60.0 * st.out_minutes)


def judge_stop(s: dict, pnl_today: Optional[float], rew_today: float, now_ts: float,
               net_stop: float, closed: bool, rebase: bool = False) -> bool:
    """One full cycle's look at today's stop; True when it trips now. `pnl_today` is the
    bot's P&L since the roll (realized + marks), None while its marks cannot be trusted.
    While Kalshi is closed nothing is judged: the marks of a closed book dip and come
    back (12/17: $1,729). A cycle that gets here is quoting, so a stop still on the
    session has ended (its sit-out ran out, or it was lifted by hand): it is judged
    afresh. `rebase` (a sit-out, out_minutes > 0): afresh also means from the net the
    bot comes back at -- the first trusted read with Kalshi open sets `ref` (never
    above 0), and the stop trips `net_stop` under it. Without it the line stays at
    -net_stop of the day, as built on 12/18."""
    if s["tripped"] and rebase:
        s["rebase"] = 1
    s["tripped"] = s["halt"] = 0.0
    if pnl_today is not None:
        s["pnl"] = float(pnl_today)
        s["rew"] = min(max(0.0, float(rew_today or 0.0)), REWARD_CREDIT_PER_DAY)
    net = s["pnl"] + s["rew"]
    if s["rebase"] and pnl_today is not None and not closed:
        s["ref"], s["rebase"] = min(0.0, net), 0
        s["low_since"], s["low_reads"] = 0.0, 0
    if pnl_today is None or closed or s["rebase"] or net > s["ref"] - net_stop:
        s["low_since"], s["low_reads"] = 0.0, 0
        return False
    s["low_reads"] += 1
    if not s["low_since"]:
        s["low_since"] = now_ts
    if s["low_reads"] < STOP_MIN_READS or now_ts - s["low_since"] < STOP_MINUTES * 60.0:
        return False
    s["tripped"], s["trip_net"] = now_ts, net
    s["outs"] += 1
    return True


def status_block(st: Optional[Settings], s: dict) -> dict:
    """The status file's `low_risk` block."""
    if st is None or not s:
        return {"on": False}
    return {"on": True, "since": st.since, "event_usd": st.event_usd, "net_stop": st.net_stop,
            "new_series": st.new_series, "note": st.note, "trading": round(s["pnl"], 2),
            "rewards": round(s["rew"], 2), "net": round(s["pnl"] + s["rew"], 2),
            "events_at_limit": sum(at_limit(s, e, st.event_usd) for e in s["added"]),
            "tripped_at": _iso(s["tripped"]) if s["tripped"] else None,
            # the sit-out: when it ends, the net the stop trips at now, today's count
            "out_until": _iso(s["halt"]) if s["tripped"] and s["halt"] else None,
            "out_minutes": st.out_minutes, "line": round(s["ref"] - st.net_stop, 2),
            "sit_outs": s["outs"]}


def describe(st: Settings) -> str:
    out = (f"for {st.out_minutes:g} minutes (then a fresh ${st.net_stop:,.0f} from where it comes "
           f"back; the account-value guard sits out the same {st.out_minutes:g} minutes)"
           if st.out_minutes > 0 else "until the 5am CT roll")
    return (f"full size; everything cancelled {out} at -${st.net_stop:,.0f} net today "
            f"(trading + est rewards) for {STOP_MINUTES:g} minutes; an event that has added "
            f"${st.event_usd:,.0f} since the roll only closes until the next one"
            + ("" if st.new_series else "; nothing added on new series")
            + (f" [{st.note}]" if st.note else ""))


def line(st: Settings, s: dict) -> str:
    """The cycle log's low-risk line."""
    b = status_block(st, s)
    return (f"low-risk mode: net today ${b['net']:+,.0f} of {_usd(b['line'])} (trading "
            f"${b['trading']:+,.0f} + est rewards ${b['rewards']:,.0f}), {b['events_at_limit']} "
            f"event(s) at ${st.event_usd:,.0f} added"
            + (f", {b['sit_outs']} sit-out(s) today" if b["sit_outs"] else ""))


def _usd(v: float) -> str:
    return f"-${-v:,.0f}" if v < 0 else f"${v:,.0f}"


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
    elif b.get("tripped_at") and b.get("out_until") and (b.get("out_minutes") or 0) > 0:
        out.append(f"SITTING OUT since {b['tripped_at']} (net ${b['net']:+,.0f}) until {b['out_until']}: "
                   f"it quotes again by itself then, and the stop measures a fresh "
                   f"${b['net_stop']:,.0f} from the net it comes back at.")
    elif b.get("tripped_at"):
        out.append(f"STOPPED for today at {b['tripped_at']} (net ${b['net']:+,.0f}): it quotes again by "
                   f"itself after 5am CT.")
    else:
        ln = b.get("line", -b["net_stop"])
        out.append(f"The bot has it on: net today ${b['net']:+,.0f} of {_usd(ln)} (trading "
                   f"${b['trading']:+,.0f} + est rewards ${b['rewards']:,.0f}), {b['events_at_limit']} "
                   f"event(s) at their limit"
                   + (f", {b['sit_outs']} sit-out(s) today." if b.get("sit_outs") else "."))
        if b["net"] <= ln:
            out.append(f"That is past the limit: if it stays there {STOP_MINUTES:g} minutes the bot "
                       + (f"sits out {st.out_minutes:g} minutes." if st.out_minutes > 0
                          else "stops until 5am CT."))
    return "\n".join(out)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="The IMM's low-risk mode: on, off, status.")
    ap.add_argument("do", choices=("on", "off", "status"))
    ap.add_argument("--event-usd", type=float, default=None,
                    help=f"dollars an event may add a day (default {EVENT_USD:g})")
    ap.add_argument("--net-stop", type=float, default=None,
                    help=f"net loss today that stops the bot (default {NET_STOP:g})")
    ap.add_argument("--out-minutes", type=float, default=None,
                    help=f"minutes a stop, or the account-value guard, sits the bot out; 0 = until "
                         f"5am CT (default {OUT_MINUTES:g})")
    ap.add_argument("--no-new-series", action="store_true", help="add nothing on a series new since it was turned on")
    ap.add_argument("--wait", type=float, default=0.0, help="minutes to wait for the bot to confirm")
    ap.add_argument("--dir", default=os.path.join(HERE, "run-logs", "incentive-mm"))
    a = ap.parse_args(argv)
    path = os.path.join(a.dir, SWITCH_FILE)
    if a.do == "on":
        for v, lo, hi, what in ((a.event_usd, 0.0, 1e6, "--event-usd"), (a.net_stop, 100.0, 1e6, "--net-stop"),
                                (a.out_minutes, 0.0, 1440.0, "--out-minutes")):
            if v is not None and _num(v, lo, hi) is None:
                print(f"{what} must be between {lo:g} and {hi:g}")
                return 2
        cur = read_switch(path)          # on already: the session goes on
        js = {"since": cur.since if cur and _epoch(cur.since) else _iso(time.time()),
              "event_usd": a.event_usd if a.event_usd is not None else cur.event_usd if cur else EVENT_USD,
              "net_stop": a.net_stop if a.net_stop is not None else cur.net_stop if cur else NET_STOP,
              "out_minutes": (a.out_minutes if a.out_minutes is not None
                              else cur.out_minutes if cur else OUT_MINUTES),
              "new_series": not a.no_new_series and (cur is None or cur.new_series)}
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
