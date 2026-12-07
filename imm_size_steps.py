#!/usr/bin/env python3
r"""imm_size_steps.py -- SIZE STEPS (P4; Jack 2026-12-03, "build P2, 4, 6": "You set a
ceiling per family. The bot steps toward it by x1.5 only while the change registry's 7-day
readout of the last step is positive, and steps back when it isn't").

    python imm_size_steps.py [--dry]                     # one pass (run_imm_daily_review.ps1,
                                                         #  after collect has read out the registry)
    python imm_size_steps.py show                        # every family's ceiling, step and readout
    python imm_size_steps.py rearm FAMILY                # a family held after a step back steps again

THE FILES (the bot's STATUS_DIR):
  size_ceilings.json  written by hand: {"ceilings": {"<series, or a dashboard family>":
                      {"size": M, "event": N}}}. "size" = the most the family may grow over its
                      size today (2.25 = two x1.5 steps); "event" = the bot's event-room ceiling
                      (EVENT ROOM FOLLOWS SIZE), not used here.
  size_steps.json     this script's: {"families": {key: {"mult", "since", "key", "hold",
                      "history": [...]}}}. The bot reads "mult" (size_step_mult), never above
                      the key's "size" ceiling, so lowering or deleting a ceiling acts at once.

A PASS, for every key with a "size" ceiling over 1:
  - no step yet: step up x1.5 (to the ceiling at most) -- the ceiling is the go-ahead;
  - the last step up has its 7-day readout (the registry's, which collect computes): its net
    delta (the scope's mean net $/day, 7 days after against 7 before) above 0 -> step up again
    while under the ceiling; anything else (0 or less, no data, an incomplete window) -> step
    back x1/1.5 and HOLD (no more steps until `rearm`);
  - the readout not in yet: wait (it says when it is due);
  - a ceiling now under the step: down to the ceiling at once.
A key with a step but no ceiling any more is dropped (the bot already rests it at x1).
Every move is registered in the change registry (REVIEW_DIR/changes.jsonl) as
"step:<key>@<UTC minute>", kind size_step, scope the family (or the series), live at the write,
so the review reads it out at 7 days like any change. The step itself rides the family-size wire
in the bot: rungs, caps and skew knees together.

The rule as stated reads the point estimate: 7 days against 7, before / after, not causal; most
7/7 tests cannot tell a 15% move from noise, so a step stands or falls on a coin that leans
toward the truth. The ceiling bounds what a run of lucky readouts can add, and one bad one takes
the step back for good (until rearm).

IMM_SIZE_STEPS=0 in the bot ignores the file; this script still keeps it.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import imm_review as rv  # noqa: E402

STEP = 1.5
MIN_MOVE = 1.05                # a step smaller than this to the ceiling is not taken
READOUT_HORIZON = "7"
CEILINGS_NAME = "size_ceilings.json"
STEPS_NAME = "size_steps.json"


def status_dir() -> str:
    if not rv.STATUS_DIR:
        rv.configure()
    return rv.STATUS_DIR


def ceilings_path() -> str:
    return os.environ.get("IMM_SIZE_CEILINGS_FILE") or os.path.join(status_dir(), CEILINGS_NAME)


def steps_path() -> str:
    return os.environ.get("IMM_SIZE_STEPS_FILE") or os.path.join(status_dir(), STEPS_NAME)


class Unreadable(Exception):
    """A ceilings or steps file that is there but will not read, or is not in its
    shape: the pass steps nothing and saves nothing (landing review 2026-12-04 --
    read as empty, a corrupt steps file would drop every family's step and hold
    and step them up again)."""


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


def steps_off() -> Optional[str]:
    """Why no family steps: IMM_SIZE_STEPS=0 here or in the bot's live launcher
    (its $ProbeEnv, imm_launcher_env), else None. With the bot ignoring the file
    a step would be registered that never took effect (landing review 2026-12-04)."""
    off = ("0", "off", "false", "no")
    v = os.environ.get("IMM_SIZE_STEPS")
    if v is not None and v.strip().lower() in off:
        return "IMM_SIZE_STEPS=0 here"
    try:
        import imm_launcher_env
        v = imm_launcher_env.launcher_env().get("IMM_SIZE_STEPS")
    except Exception:            # noqa: BLE001 -- no launcher to read: this env decides
        v = None
    if v is not None and str(v).strip().lower() in off:
        return "IMM_SIZE_STEPS=0 in the bot's launcher"
    return None


def load_ceilings() -> Dict[str, float]:
    """{key: size ceiling} for every key whose "size" is a number over 1."""
    out: Dict[str, float] = {}
    table = _load(ceilings_path()).get("ceilings") or {}
    if not isinstance(table, dict):
        raise Unreadable(f"{ceilings_path()}: \"ceilings\" is not an object")
    for k, e in table.items():
        if not isinstance(e, dict):
            continue
        try:
            v = float(e.get("size"))
        except (TypeError, ValueError):
            continue
        if math.isfinite(v) and v > 1.0:
            out[str(k)] = v
    return out


def load_steps() -> dict:
    """The steps file, every entry in its shape -- or Unreadable, before the
    pass registers anything (r3 2026-12-05: one malformed entry stopped the
    pass mid-loop, after the change registry had "live" rows for steps never
    saved)."""
    d = _load(steps_path())
    fams = d.get("families")
    if fams is not None and not isinstance(fams, dict):
        raise Unreadable(f"{steps_path()}: \"families\" is not an object")
    for k, e in (fams or {}).items():
        if not isinstance(e, dict):
            raise Unreadable(f"{steps_path()}: {k} is not an object")
        hist = e.get("history")
        if hist is None:
            continue
        if not isinstance(hist, list) or not all(isinstance(h, dict) for h in hist):
            raise Unreadable(f"{steps_path()}: {k}'s history is not a list of objects")
        for h in hist:
            try:
                datetime.fromisoformat(str(h["at"]))
            except (KeyError, ValueError) as ex:
                raise Unreadable(f"{steps_path()}: {k}'s history has a step with no time "
                                 f"({ex!r})") from ex
    return {"families": fams or {}}


def save_steps(d: dict) -> None:
    path = steps_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"        # each writer its own (the review, a hand rearm)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1, sort_keys=True)
    try:
        from replace_retry import replace_retry      # the bot may be reading it (Windows)
    except ImportError:                              # pragma: no cover
        replace_retry = os.replace
    replace_retry(tmp, path)


def scope_of(key: str) -> dict:
    """The registry scope of a ceiling key: a series ticker (KX..., no spaces) is a series;
    anything else a dashboard family."""
    if re.fullmatch(r"KX[A-Z0-9]+", key):
        return {"series": [key], "basis": "the size step's series"}
    return {"families": [key], "basis": "the size step's family"}


def _slug(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", key).strip("-").lower() or "family"


def _rk(key: str, now: datetime) -> str:
    return f"step:{_slug(key)}@{now.strftime('%Y-%m-%dT%H:%MZ')}"


def register(key: str, frm: float, to: float, why: str, now: datetime, dry: bool) -> str:
    """Register one move in the change registry; returns its key."""
    rk = _rk(key, now)
    if dry:
        return rk
    ts = now.timestamp()
    rv.registry_append({"op": "register", "key": rk, "kind": "size_step", "ct": int(ts),
                        "subject": f"size step {key}: x{frm:g} -> x{to:g} ({why})"[:200],
                        "files": [], "ids": [], "scope": scope_of(key),
                        "registered": rv.et_str(ts, "%Y-%m-%d")})
    rv.registry_append({"op": "live", "key": rk, "live_at": round(ts, 1),
                        "basis": "size_steps.json written; the bot reads it within seconds"})
    return rk


def readout(st: Dict[str, dict], rk: str) -> Optional[dict]:
    """The registry's 7-day readout of step `rk`, or None while it is not in."""
    it = st.get(rk) or {}
    rd = (it.get("readouts") or {}).get(READOUT_HORIZON)
    return rd if isinstance(rd, dict) else None


def positive(rd: dict) -> Tuple[bool, str]:
    """Whether a readout is positive -- its net delta above 0 over a complete window -- and
    the words for it."""
    res = rd.get("result") or {}
    dn = (res.get("delta") or {}).get("net")
    if not res.get("complete"):
        return False, f"the window was not complete ({res.get('after_days', 0)} of 7 days after)"
    if dn is None:
        return False, f"no net to read ({res.get('call') or 'no data'})"
    word = "positive" if dn > 0 else "not positive"
    return dn > 0, f"net {'+' if dn >= 0 else '-'}${abs(dn):,.2f}/day after vs before, {word} ({res.get('call')})"


def run(dry: bool = False, now: Optional[datetime] = None) -> List[str]:
    """One pass; returns its lines (what it did and what waits)."""
    now = now or datetime.now(timezone.utc)
    ceil = load_ceilings()
    steps = load_steps()
    fams = steps["families"]
    st = rv.registry_state()
    out: List[str] = []
    changed = False
    moves: List[tuple] = []           # registered once the file is saved
    for key in sorted(set(fams) - set(ceil)):
        e = fams.pop(key)
        changed = True
        out.append(f"{key}: no ceiling any more -> step x{_f(e.get('mult')):g} dropped (the bot rests it at x1)")
    for key in sorted(ceil):
        c = ceil[key]
        e = fams.get(key) or {"mult": 1.0, "history": []}
        cur = _f(e.get("mult")) or 1.0
        hist = e.setdefault("history", [])

        def move(to: float, why: str, kind: str) -> None:
            nonlocal changed, cur
            rk = _rk(key, now)
            moves.append((key, cur, to, why))
            hist.append({"at": now.isoformat(timespec="seconds"), "from": cur, "to": round(to, 4),
                         "dir": kind, "key": rk, "why": why})
            e.update(mult=round(to, 4), since=now.isoformat(timespec="seconds"), key=rk)
            fams[key] = e
            changed = True
            out.append(f"{key}: x{cur:g} -> x{to:g} ({kind}: {why}) [{rk}]")
            cur = to

        if cur > c + 1e-9:
            move(c, f"the ceiling is x{c:g} now", "down")
            continue
        if e.get("hold"):
            out.append(f"{key}: held at x{cur:g} since {e.get('hold')} (a step back); `rearm` to step again")
            continue
        last = hist[-1] if hist else None
        if last is not None and last.get("dir") == "up" and not last.get("read"):
            rd = readout(st, last.get("key") or "")
            if rd is None:
                due = (datetime.fromisoformat(last["at"]).astimezone(rv.ET).date()
                       + timedelta(days=int(READOUT_HORIZON)))
                out.append(f"{key}: x{cur:g}, the step's 7-day readout is due after {due.isoformat()} "
                           f"[{last.get('key')}]")
                continue
            ok, words = positive(rd)
            last["read"] = {"day": rd.get("day"), "positive": ok, "words": words}
            changed = True
            if not ok:
                back = max(1.0, cur / STEP)
                move(back, f"the last step's readout: {words}", "back")
                e["hold"] = now.astimezone(rv.ET).date().isoformat()
                continue
        nxt = min(cur * STEP, c)
        if nxt < cur * MIN_MOVE:
            out.append(f"{key}: at its ceiling x{c:g}")
            if changed:
                fams[key] = e
            continue
        why = ("first step: the ceiling is set" if last is None
               else f"the last step's readout: {last['read']['words']}" if last.get("read")
               else "toward the ceiling")
        move(nxt, why, "up")
    if changed and not dry:
        steps["updated"] = now.isoformat(timespec="seconds")
        save_steps(steps)
    for key, frm, to, why in moves:   # after the save: never a "live" row for a step not saved
        register(key, frm, to, why, now, dry)
    if not out:
        out.append("no family has a size ceiling (size_ceilings.json): nothing to step")
    return out


def _f(x) -> float:
    try:
        v = float(x)
        return v if math.isfinite(v) else 0.0
    except (TypeError, ValueError):
        return 0.0


def cmd_show() -> int:
    ceil = load_ceilings()
    fams = load_steps()["families"]
    st = rv.registry_state()
    keys = sorted(set(ceil) | set(fams))
    if not keys:
        print("no family has a size ceiling (size_ceilings.json) and none is stepped")
        return 0
    for k in keys:
        e = fams.get(k) or {}
        print(f"{k}: ceiling x{ceil.get(k, 0):g}, step x{_f(e.get('mult')) or 1:g}"
              + (f", HELD since {e['hold']}" if e.get("hold") else ""))
        for h in (e.get("history") or [])[-6:]:
            rd = readout(st, h.get("key") or "")
            print(f"   {h.get('at')} x{h.get('from'):g} -> x{h.get('to'):g} {h.get('dir')}: {h.get('why')}"
                  + (f" | readout {rd.get('day')}: {positive(rd)[1]}" if rd else ""))
    return 0


def cmd_rearm(key: str) -> int:
    d = load_steps()
    e = d["families"].get(key)
    if not e or not e.get("hold"):
        print(f"{key}: not held")
        return 1
    e.pop("hold", None)
    save_steps(d)
    print(f"{key}: re-armed at x{_f(e.get('mult')) or 1:g}; the next pass steps it toward its ceiling")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", nargs="?", default="run", choices=("run", "show", "rearm"))
    ap.add_argument("family", nargs="?", default="")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args(argv)
    rv.configure()
    off = steps_off()
    if a.cmd == "run" and off:
        print(f"no step taken: {off}")
        return 0
    try:
        if a.cmd == "show":
            return cmd_show()
        if a.cmd == "rearm":
            return cmd_rearm(a.family)
        for ln in run(dry=a.dry):
            print(("DRY " if a.dry else "") + ln)
    except Unreadable as e:
        print(f"! {e} -- nothing stepped, nothing saved; fix the file")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
