#!/usr/bin/env python3
r"""imm_defense_score.py -- P5's weekly defense score (Jack 2026-12-06: "build p5 and
7"; P5: "Once a week, each defense would be scored by comparing live results with a
replay run without it. A defense that costs more than it saves would be narrowed or
switched to logging only. (The lone-reference guard lost money for a week before you
caught it.)").

THE SCORES are the defenses' own daily reports, which already replay each day without
the defense -- the fills it blocked or let through, marked to market, against the
reward it gave up:
  toxic      the toxic side halt: send_imm_toxic_halts.py, toxic_halts_profit.json
             halts_net (+ = the halts paid)
  join_wait  the join wait: send_join_wait_report.py, join_wait_report.json net
  lone_ref   the lone-reference guard: send_lone_ref_monitor.py, lone_ref_monitor.json
             net -- on dry by Jack's own call (10/22), so scored and shown, never acted on
Since P5 the first two also keep each day's net by risk class (imm_defense.defense_class),
so a defense can be narrowed to the classes where it costs.

THE RULE, for an edge defense that is on: over the last WINDOW_DAYS (14) ET days with a
score (at least MIN_DAYS = 7),
    net < -BAR_USD ($50), and
    the last 7 days' net < 0 (it still costs now), and
    the net without its single worst day < -BAR_USD (a steady loser, not one bad day).
Then it goes to logging only for ACTION_DAYS (28): the whole defense when the book-wide
test fires, else each risk class whose own test fires. The bot keeps computing and
logging it, so its report goes on scoring what it would have done.
REPLAY (the reports' stored days, decided every Sunday 10/18-12/06, book-wide): the test
fires only on the lone-ref guard -- 10/25 (-$172 over 14 d, -$53 without its worst day),
three days after Jack put it on dry by hand on 10/22, then 11/15 on its dry-mode score
(-$106, -$57 without its worst day; 11/08 just misses at -$42), so it would have stayed
off. It never fires on the toxic halt (-$149 over
54 days: small rent most days) or the join wait. The third clause is what keeps the join
wait on: its 11/03 election night (-$135) plus small rent would have switched it off on
11/15 under a plain "-$50 in 14 days" test, and it then saved +$142 in the week of 11/30.

WHAT IT NEVER DOES: turn a defense on, loosen a tail defense (loss halts, caps, the sweep
/ group / wave breakers -- imm_defense.TAIL), touch a mode Jack set (a defense that is
off or dry in the bot's config is shown, not acted on), or act on its own once a run is
past an action's expiry without the test firing again: an action expires after 28 days
unless the week's test still fires (renewed), and the defense is back on.

OUTPUT (the bot's status folder): defense_score.json (this run's read and the 7am
digest's one line: imm_risk_controls "Defense score (weekly)"), defense_overrides.json
(the live actions; incentive_mm reads it from IMM_P5_FROM, imm_defense.load_overrides),
defense_score_log.jsonl (one row a run), and one email when an action starts.

    python imm_defense_score.py [--day YYYY-MM-DD] [--apply] [--no-email]

Without --apply it only reports (the read is still written). The weekly task ("KL imm
defense-score", Sundays 09:30 ET, after the three reports' morning runs) runs --apply.
KILL: defense_score_off.txt in the status folder (report only), or IMM_DEFENSE_OVERRIDES=0
in the bot's launcher (the bot ignores the file).
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Optional
from zoneinfo import ZoneInfo

import imm_defense

HERE = os.path.dirname(os.path.abspath(__file__))
ET = ZoneInfo("America/New_York")
WINDOW_DAYS = 14
RECENT_DAYS = 7
MIN_DAYS = 7
BAR_USD = 50.0
ACTION_DAYS = 28
SCORE_FILE = "defense_score.json"
LOG_FILE = "defense_score_log.jsonl"
OFF_FILE = "defense_score_off.txt"

LABELS = {"toxic": "toxic side halt", "join_wait": "join wait", "lone_ref": "lone-ref guard"}


def status_dir() -> str:
    """The bot's status folder: IMM_STATUS_DIR (a test sandbox sets it), else the box's."""
    return os.environ.get("IMM_STATUS_DIR") or os.path.join(HERE, "run-logs", "incentive-mm")


def _load(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _class_net(v) -> Optional[float]:
    if isinstance(v, dict):
        v = v.get("net")
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def load_days(sd: str) -> Dict[str, Dict[str, dict]]:
    """{defense: {ET day: {"net": float, "n": trips, "mode": str, "by_class": {cls: net}}}}
    from the three reports' stores; a day a report marked unread (ok false) is left out."""
    out = {"toxic": {}, "join_wait": {}, "lone_ref": {}}
    tox = (_load(os.path.join(sd, "toxic_halts_profit.json")) or {}).get("days") or {}
    for d, v in tox.items():
        if isinstance(v, dict) and v.get("ok") is not False and v.get("halts_net") is not None:
            out["toxic"][d] = {"net": float(v["halts_net"]), "n": int(v.get("n_halts") or 0),
                               "mode": "on", "by_class": v.get("by_class")}
    for key, name, n_key in (("join_wait", "join_wait_report.json", "waits"),
                             ("lone_ref", "lone_ref_monitor.json", "holds")):
        for d, v in (_load(os.path.join(sd, name)) or {}).items():
            if isinstance(v, dict) and v.get("net") is not None and len(d) == 10:
                out[key][d] = {"net": float(v["net"]), "n": int(v.get(n_key) or 0),
                               "mode": str(v.get("mode") or "on"), "by_class": v.get("by_class")}
    for key in out:
        for v in out[key].values():
            bc = v.get("by_class")
            v["by_class"] = ({c: x for c, x in ((c, _class_net(x)) for c, x in bc.items())
                              if x is not None} if isinstance(bc, dict) else None)
    return out


def score(days: Dict[str, float], end: date) -> dict:
    """The rule's numbers for one daily net series ({ET day: net}) ending `end`."""
    lo = (end - timedelta(days=WINDOW_DAYS - 1)).isoformat()
    lo7 = (end - timedelta(days=RECENT_DAYS - 1)).isoformat()
    hi = end.isoformat()
    w = {d: x for d, x in days.items() if lo <= d <= hi}
    net = sum(w.values())
    net7 = sum(x for d, x in w.items() if d >= lo7)
    worst = min(w.values()) if w else 0.0
    ex_worst = net - worst if w else 0.0
    fire = (len(w) >= MIN_DAYS and net < -BAR_USD and net7 < 0 and ex_worst < -BAR_USD)
    return {"days": len(w), "net": round(net, 2), "net7": round(net7, 2),
            "worst": round(worst, 2), "ex_worst": round(ex_worst, 2), "fire": bool(fire)}


def configured_modes(sd: str) -> Dict[str, str]:
    """The bot's own mode for each defense, from its newest config_history row (the
    config it started with). A defense not read there counts as the report's last mode."""
    out = {}
    files = sorted(glob.glob(os.path.join(sd, "config_history_*.jsonl")))
    for p in reversed(files):
        try:
            with open(p, encoding="utf-8") as f:
                rows = [ln for ln in f if ln.strip()]
            cfg = (json.loads(rows[-1]) or {}).get("config") or {}
        except (OSError, ValueError, IndexError):
            continue
        def knob(name):                       # config_history keys read "code:<NAME>"
            return cfg.get("code:" + name, cfg.get(name))
        v = knob("TOXIC_HALT")
        if v is not None:
            out["toxic"] = "on" if str(v) in ("True", "1", "on", "true") else "off"
        for d, name in (("join_wait", "JOIN_WAIT_MODE"), ("lone_ref", "LONE_REF_GUARD_MODE")):
            v = knob(name)
            if v is not None:
                out[d] = str(v).strip().lower()
        break
    return out


def run(day: date, sd: str, apply: bool, now: datetime) -> dict:
    """Score every defense to `day`; with `apply` write the actions. Returns the read."""
    data = load_days(sd)
    modes = configured_modes(sd)
    live = imm_defense.load_overrides(sd, now.timestamp())
    until = (now + timedelta(days=ACTION_DAYS)).isoformat(timespec="seconds")
    since = now.isoformat(timespec="seconds")
    scores, started, renewed = {}, [], []
    new_defs: Dict[str, dict] = {}
    for d, rows in data.items():
        last_mode = rows[max(rows)]["mode"] if rows else "on"
        mode = modes.get(d, last_mode)
        s = score({k: v["net"] for k, v in rows.items()}, day)
        cls_rows: Dict[str, Dict[str, float]] = {}
        for k, v in rows.items():
            if v.get("by_class") is not None:
                for c, x in v["by_class"].items():
                    cls_rows.setdefault(c, {})[k] = x
        with_cls = {k for k, v in rows.items() if v.get("by_class") is not None}
        cls_scores = {}
        for c in sorted(cls_rows):
            # a day with a class read but no trips in that class scored 0 there
            series = {k: cls_rows[c].get(k, 0.0) for k in with_cls}
            cls_scores[c] = score(series, day)
        s["classes"] = cls_scores
        s["mode"] = mode
        s["acts"] = d in imm_defense.SCORED_EDGE and mode == "on"
        scores[d] = s
        if not s["acts"]:
            continue
        spec = {"all": None, "classes": {}}
        old = live.get(d) or {"all": None, "classes": {}}

        def act(scope: str, sc: dict, prev: Optional[dict]) -> dict:
            why = (f"{WINDOW_DAYS} d net ${sc['net']:+,.0f}, last {RECENT_DAYS} d ${sc['net7']:+,.0f}, "
                   f"${sc['ex_worst']:+,.0f} without its worst day")
            a = {"mode": "dry", "since": (prev or {}).get("since") or since, "until": until,
                 "why": why, "scored_to": day.isoformat()}
            (renewed if prev else started).append({"defense": d, "scope": scope, "why": why,
                                                   "until": until})
            return a

        if s["fire"]:
            spec["all"] = act("all", s, old.get("all"))
        else:
            if old.get("all"):
                spec["all"] = old["all"]                   # runs to its expiry
            for c, sc in cls_scores.items():
                if sc["fire"]:
                    spec["classes"][c] = act(c, sc, (old.get("classes") or {}).get(c))
        for c, a in (old.get("classes") or {}).items():
            spec["classes"].setdefault(c, a)               # runs to its expiry
        if spec["all"] or spec["classes"]:
            new_defs[d] = spec
    active = [{"defense": d, "scope": "all" if sp["all"] else c,
               "until": (sp["all"] or sp["classes"][c])["until"]}
              for d, sp in new_defs.items() for c in ([None] if sp["all"] else sorted(sp["classes"]))]
    off = os.path.exists(os.path.join(sd, OFF_FILE))
    applied = bool(apply and not off)
    read = {"at": now.isoformat(timespec="seconds"), "day": day.isoformat(), "applied": applied,
            "off_file": off, "scores": scores, "started": started if applied else [],
            "renewed": renewed if applied else [], "would_start": [] if applied else started,
            "active": active if applied else [
                {"defense": d, "scope": "all" if v.get("all") else c}
                for d, v in live.items() for c in ([None] if v.get("all") else sorted(v["classes"]))]}
    read["line"] = digest_line(read)
    if applied:
        _write(os.path.join(sd, imm_defense.OVERRIDES_FILE),
               {"version": 1, "at": read["at"], "scored_to": day.isoformat(), "defenses": new_defs})
    _write(os.path.join(sd, SCORE_FILE), read)
    try:
        with open(os.path.join(sd, LOG_FILE), "a", encoding="utf-8") as f:
            f.write(json.dumps({k: read[k] for k in ("at", "day", "applied", "line", "started",
                                                     "renewed", "active")}) + "\n")
    except OSError:
        pass
    return read


def _write(path: str, obj) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def _usd(v: float) -> str:
    return f"{'-' if v < 0 else '+'}${abs(v):,.0f}"


def digest_line(read: dict) -> str:
    """One line: each defense's 14-day net and mode, then what changed."""
    parts = []
    for d in ("toxic", "join_wait", "lone_ref"):
        s = read["scores"].get(d)
        if not s:
            continue
        tag = "" if s["mode"] == "on" else f" ({s['mode']}, your call)" if d == "lone_ref" else f" ({s['mode']})"
        parts.append(f"{LABELS[d]} {_usd(s['net'])}{tag}")
    head = f"{WINDOW_DAYS} d to {read['day'][5:]}: " + ", ".join(parts)
    acts = read["started"] or read["would_start"]
    if acts:
        verb = "to logging only" if read["started"] else "WOULD go to logging only (not applied)"
        head += "; " + "; ".join(f"{LABELS[a['defense']]}{'' if a['scope'] == 'all' else ' (' + a['scope'] + ')'} "
                                 f"{verb}: {a['why']}" for a in acts)
    elif read["active"]:
        head += "; logging only: " + ", ".join(
            f"{LABELS[a['defense']]}{'' if a['scope'] == 'all' else ' (' + a['scope'] + ')'}"
            for a in read["active"])
    else:
        head += "; nothing switched"
    return head


def email(read: dict) -> int:
    """One email when an action starts (renewals and quiet weeks only show in the digest)."""
    if not read["started"]:
        return 0
    a = read["started"][0]
    subj = (f"IMM defense score: {LABELS[a['defense']]}"
            f"{'' if a['scope'] == 'all' else ' (' + a['scope'] + ')'} to logging only until "
            f"{a['until'][:10]}" + (f" (+{len(read['started']) - 1} more)" if len(read["started"]) > 1 else ""))
    body = [read["line"], ""]
    for a in read["started"]:
        body.append(f"- {LABELS[a['defense']]} ({a['scope']}): {a['why']}; logging only until {a['until'][:10]}")
    body += ["", "The bot keeps computing and logging it, so its daily report goes on scoring what it "
             "would have done. Back on: delete defense_overrides.json in run-logs\\incentive-mm (or set "
             "IMM_DEFENSE_OVERRIDES=0 in the launcher). Stop the weekly score acting: "
             "run-logs\\incentive-mm\\defense_score_off.txt. (P5, imm_defense_score.py)"]
    env = dict(os.environ, ALERT_EMAIL_TO=os.environ.get("ALERT_EMAIL_FROM", ""))
    p = subprocess.run([sys.executable, os.path.join(HERE, "send_alert_email.py"), subj, "\n".join(body)],
                       capture_output=True, text=True, env=env)
    print(f"email: {(p.stdout or p.stderr).strip()} (exit {p.returncode})")
    return p.returncode


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--day", help="the last ET day scored (default: yesterday ET)")
    ap.add_argument("--apply", action="store_true", help="write defense_overrides.json")
    ap.add_argument("--no-email", action="store_true")
    a = ap.parse_args(argv)
    now = datetime.now(timezone.utc)
    day = (date.fromisoformat(a.day) if a.day
           else now.astimezone(ET).date() - timedelta(days=1))
    read = run(day, status_dir(), a.apply, now)
    print(read["line"])
    for d, s in read["scores"].items():
        print(f"  {LABELS[d]} [{s['mode']}]: {s['days']} d net {_usd(s['net'])}, 7 d {_usd(s['net7'])}, "
              f"without worst {_usd(s['ex_worst'])}{'  FIRES' if s['fire'] else ''}")
        for c, cs in s["classes"].items():
            if cs["fire"] or abs(cs["net"]) >= BAR_USD:
                print(f"      {c}: {cs['days']} d net {_usd(cs['net'])}, without worst "
                      f"{_usd(cs['ex_worst'])}{'  FIRES' if cs['fire'] else ''}")
    if read["applied"] and not a.no_email:
        email(read)
    return 0


if __name__ == "__main__":
    sys.exit(main())
