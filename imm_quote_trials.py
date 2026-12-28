#!/usr/bin/env python3
r"""imm_quote_trials.py -- QUOTE TRIALS (P2 of the hand-intervention study,
Jack 2026-12-03: "a QUOTE or QUOTE WITH CARE call that passes P1 is enrolled
at x1. It gets its own loss budget and a 14-day readout in the morning
email").

Who does what:
  imm_family_watch.trial_pass  enrolls each paying series no rule admits whose
                               family-watch call is QUOTE or QUOTE WITH CARE
                               (the mention branch aside), the info-risk gate
                               (P1) not holding it, and runs the budget stop
  incentive_mm QUOTE TRIALS    quotes each "on" series: the open-scan
                               graduates' guard set at x1, 3 markets an event,
                               no hour / Saturday / size-test multiplier
  this module                  the file, the score, the stop, the card
  imm_live_tests.collect       puts the card in the 7am email

THE SCORE: the IMM dashboard's per-market days (rewards + mark-to-market P&L,
carried positions included: the same net the dashboard shows) of the
series' markets, from the ET day the trial began.

THE BUDGET: a trial whose net since its start reaches -budget (LOSS_USD,
IMM_QUOTE_TRIAL_LOSS_USD, $100 by default) is stopped and never re-enrolled
by itself. $100 is a modelled choice: replaying the 31 QUOTE calls that were
quoted (at their actual sizes, 2026-12-04), a $25 budget would have stopped 5
of them, 2 of which recovered (about -$67 against no budget), $50 would have
stopped 2 (about -$75), and $100 none.

THE READ: day 14 (READ_DAYS). Net at or above $0: KEEP; below: WATCH. Either
way the trial keeps quoting at x1 -- only the budget stops one by itself (the
study: a losing week does not predict the next). The card shows from the
first full day to SHOW_AFTER_DAYS mornings past day 14 or past a stop.

File (STATUS_DIR/quote_trials.json, read by incentive_mm.load_quote_trials):
  {"series": {S: {"call", "why", "title", "category", "since" (UTC iso),
                  "budget", "sources" (the settlement sources the bot's
                  trial screens read), "state": "on" | "paused" | "stopped",
                  "stopped_at", "stopped_why", "paused_why"}},
   "budget_checked_at": UTC iso of the watch's last budget check}
An "on" trial with no check on file for UNCHECKED_MAX_H (or since its start,
when later) is not quoted: the bot reads that off this file by itself.
Kill switch: IMM_QUOTE_TRIALS=0 (the bot quotes none, the watch enrolls none), or
quote_trials_off.txt in STATUS_DIR (every process at once, no restart).
"""
import json
import math
import os
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
FILE = "quote_trials.json"
ENABLED = os.environ.get("IMM_QUOTE_TRIALS", "1") == "1"
OFF_NAME = "quote_trials_off.txt"   # = incentive_mm.QUOTE_TRIALS_OFF_NAME (its OFF FILES)
LOSS_USD = float(os.environ.get("IMM_QUOTE_TRIAL_LOSS_USD", "100"))
READ_DAYS = 14
SHOW_AFTER_DAYS = 3
UNCHECKED_MAX_H = 24.0              # = incentive_mm.QUOTE_TRIAL_UNCHECKED_MAX_H


def load_dashboard(status_dir: str) -> Optional[dict]:
    """The IMM dashboard's data object (its `const D = {...}`), None when it
    cannot be read."""
    try:
        with open(os.path.join(status_dir, "dashboard", "imm_dashboard.html"),
                  encoding="utf-8") as f:
            html = f.read()
        i = html.index("const D = ") + len("const D = ")
        return json.JSONDecoder().raw_decode(html, i)[0]
    except (OSError, ValueError):
        return None


def _quoted_row(row, i_rew: Optional[int], i_rest: Optional[int]) -> bool:
    for i in (i_rew, i_rest):
        if i is not None and isinstance(row, list) and i < len(row):
            try:
                if float(row[i] or 0) > 0:
                    return True
            except (TypeError, ValueError):
                pass
    return False


def quoted_series(D: Optional[dict]) -> Dict[str, str]:
    """{series: the last ET day the dashboard shows the bot quoting one of its
    markets -- resting, or earning rewards -- or "" when only the day archive
    before its 30 days has it}: D["days"] (the 30 days) and D["inc"] (every
    archived market older than them, since inception). A series the bot
    quoted and no rule admits now was taken out by a decision -- Jack's
    (KXEIACRUDEW, cut from the graduates' list 2026-11-19: "dont quote,
    realtime pickoff risk?") or a rule's (the open scan's end, 10/03) --
    which neither a QUOTE trial nor a shape join undoes (P2, 2026-12-04)."""
    out: Dict[str, str] = {}
    if not D:
        return out
    inc = D.get("inc") or {}
    f = list(inc.get("f") or [])
    i_rew = f.index("rew") if "rew" in f else None
    i_rest = f.index("rest") if "rest" in f else None
    for t, row in (inc.get("m") or {}).items():
        if _quoted_row(row, i_rew, i_rest):
            out.setdefault(str(t).split("-")[0], "")
    f = list(D.get("day_fields") or [])
    i_rew = f.index("rew") if "rew" in f else None
    i_rest = f.index("rest") if "rest" in f else None
    days = D.get("days") or {}
    for day in sorted(days):
        for t, row in ((days[day] or {}).get("m") or {}).items():
            if _quoted_row(row, i_rew, i_rest):
                out[str(t).split("-")[0]] = day
    return out


def quoted_why(last: str) -> str:
    """The call's words for a series quoted before (quoted_series)."""
    return ("the bot quoted it before (" + (f"to {last}" if last else
                                            "before the dashboard's 30 days")
            + ") and no rule admits it now: a decision took it out, which this does "
              "not undo")


def path(status_dir: str) -> str:
    return os.path.join(status_dir, FILE)


def load_checked(status_dir: str) -> Optional[Dict[str, dict]]:
    """The trials on file: {} with no file, None when the file is there but
    will not read or is not in its shape. A caller about to save changes
    nothing on None: a save writes only its own entries, over every trial's
    record (landing review 2026-12-04)."""
    try:
        with open(path(status_dir), encoding="utf-8") as f:
            data = json.load(f) or {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("series") or {}, dict):
        return None
    return {str(k): v for k, v in (data.get("series") or {}).items() if isinstance(v, dict)}


def load(status_dir: str) -> Dict[str, dict]:
    """The trials on file, {} when there are none or the file will not read."""
    return load_checked(status_dir) or {}


def since_ts(e: dict) -> float:
    """A trial's start (epoch), 0 when it does not parse."""
    try:
        return datetime.fromisoformat(str(e.get("since") or "")).timestamp()
    except ValueError:
        return 0.0


def _epoch(iso) -> float:
    """An ISO time on the file (no zone reads as UTC) as epoch seconds, 0.0
    when it does not parse (= incentive_mm._trial_epoch)."""
    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return 0.0


def checked_at(status_dir: str) -> float:
    """The last budget check on file (epoch), 0.0 when none reads."""
    try:
        with open(path(status_dir), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return 0.0
    return _epoch(data.get("budget_checked_at")) if isinstance(data, dict) else 0.0


def unchecked(e: dict, checked: float, now_ts: float) -> bool:
    """The bot's rule (incentive_mm._quote_trials_unchecked): an "on" trial
    with no budget check on file for UNCHECKED_MAX_H, its start counting as
    one; a time ahead of now counts as none."""
    def _past(ts: float) -> float:
        return ts if ts <= now_ts + 300.0 else 0.0
    return e.get("state") == "on" and now_ts - max(_past(checked), _past(_epoch(e.get("since")))) \
        > UNCHECKED_MAX_H * 3600.0


def save(status_dir: str, trials: Dict[str, dict], checked: Optional[float] = None) -> None:
    """Write the trials, with `checked` (epoch) as the last budget check when
    given: the bot quotes no trial without one for UNCHECKED_MAX_H."""
    p = path(status_dir)
    tmp = f"{p}.{os.getpid()}.tmp"           # this process's own (as imm_shape_join's)
    out: dict = {"series": dict(sorted(trials.items()))}
    if checked:
        out["budget_checked_at"] = datetime.fromtimestamp(checked, timezone.utc).isoformat(
            timespec="seconds")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    try:
        from replace_retry import replace_retry      # the bot may be reading it (Windows)
    except ImportError:                              # pragma: no cover
        replace_retry = os.replace
    replace_retry(tmp, p)


def _ts(iso) -> Optional[datetime]:
    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def et_day(iso) -> Optional[date]:
    t = _ts(iso)
    return t.astimezone(ET).date() if t else None


def in_read(e: dict, now_utc: datetime) -> bool:
    """An "on" (or "paused") trial inside its READ_DAYS-day read (its ET start
    day is day 1; no start reads as inside): what the family watch's
    TRIAL_MAX_ON counts. Past its read a trial keeps quoting under its budget,
    and its slot goes to the next. A paused trial keeps its slot: it resumes
    by itself (r3 2026-12-05: resumed, they passed the cap)."""
    if e.get("state") not in ("on", "paused"):
        return False
    start = et_day(e.get("since"))
    return start is None or (now_utc.astimezone(ET).date() - start).days < READ_DAYS


def score(D: dict, series: str, since_iso: str, until: date) -> dict:
    """The trial's ET days from its start through `until`: [(day, net, rew,
    pnl)] with net = rewards + P&L (mark-to-market, carried positions
    included), and their totals, mean and standard error of the daily net.
    A day with no market of the series on the dashboard counts $0."""
    start = et_day(since_iso)
    ix = {f: i for i, f in enumerate(D["day_fields"])}
    pre = series + "-"
    rows = []
    d = start
    while start is not None and d <= until:
        m = ((D.get("days") or {}).get(d.isoformat()) or {}).get("m") or {}
        rew = pnl = 0.0
        for t, v in m.items():
            if t.startswith(pre):
                rew += float(v[ix["rew"]] or 0.0)
                pnl += float(v[ix["pnl"]] or 0.0)
        rows.append((d, rew + pnl, rew, pnl))
        d += timedelta(days=1)
    n = len(rows)
    tot = sum(r[1] for r in rows)
    mean = tot / n if n else None
    se = (math.sqrt(sum((r[1] - mean) ** 2 for r in rows) / (n - 1)) / math.sqrt(n)
          if n >= 2 else None)
    return {"days": rows, "n": n, "total": tot, "mean": mean, "se": se,
            "rew": sum(r[2] for r in rows), "pnl": sum(r[3] for r in rows)}


def trial_total(D: dict, series: str, e: dict, today) -> Tuple[float, int]:
    """(the trial's net since its start, days counted): each day the dashboard
    holds, else the trial's own ledger. Every complete day the dashboard shows
    is kept in e["ledger"], so a loss never ages out of the dashboard's 30
    days -- the budget is from the start (landing review 2026-12-04). Changes
    `e` in place: the caller saves."""
    sc = score(D, series, e.get("since"), today)
    held = set((D.get("days") or {}).keys())
    led = e.get("ledger") if isinstance(e.get("ledger"), dict) else {}
    tot = 0.0
    for d, net, _rew, _pnl in sc["days"]:
        k = d.isoformat()
        if k in held:
            if d < today:
                led[k] = round(float(net), 2)
            tot += float(net)
        else:
            try:
                tot += float(led.get(k) or 0.0)
            except (TypeError, ValueError):
                pass
    e["ledger"] = led
    return tot, sc["n"]


def budget_of(e: dict) -> float:
    """A trial's loss budget ($): its own "budget" when it is a positive
    number, else LOSS_USD (r3 2026-12-05: a hand-edited budget that is no
    number raised, so no budget was checked and none could pause)."""
    try:
        b = float(e.get("budget") or LOSS_USD)
    except (TypeError, ValueError):
        return LOSS_USD
    return b if math.isfinite(b) and b > 0 else LOSS_USD


def budget_stops(D: dict, trials: Dict[str, dict], now_utc: datetime) -> List[str]:
    """Stop each "on" trial whose net since its start (today's partial day
    included) is at or below -its budget; the series stopped. Changes
    `trials` in place: the caller saves."""
    today = now_utc.astimezone(ET).date()
    out = []
    for s, e in trials.items():
        if e.get("state") != "on":
            continue
        budget = budget_of(e)
        tot, n = trial_total(D, s, e, today)
        if n and tot <= -budget:
            e["state"] = "stopped"
            e["stopped_at"] = now_utc.isoformat(timespec="seconds")
            e["stopped_why"] = (f"lost ${-tot:,.2f} since {e.get('since', '')[:10]} "
                                f"(budget ${budget:,.0f})")
            out.append(s)
    return out


def _usd(x) -> str:
    if x is None:
        return "n/a"
    r = int(round(x))
    return "$0" if r == 0 else ("-" if r < 0 else "+") + f"${abs(r):,}"


def _md(d) -> str:
    return f"{d:%a} {d.month}/{d.day}"


NEXT = {
    "RUNNING": "Quoting at x1 on the graduates' guard set. It stops by itself at -${budget:,.0f} "
               "from its start; the 14-day read is {ends}.",
    "KEEP": "Paid over its 14 days; it keeps quoting at x1. Moving it into a family at "
            "that family's size is your call.",
    "WATCH": "Lost money over its 14 days, within its budget; it keeps quoting at x1 until "
             "the budget stops it (a losing stretch did not predict the next in the 12/03 "
             "study). Pulling it is your call.",
    "STOPPED": "Stopped {stopped}: {why}. Never re-enrolled by itself; putting it back "
               "(\"state\": \"on\" in quote_trials.json) is your call.",
    "PAUSED": "Not quoting: {paused}. It resumes by itself once the family watch checks "
              "its budget on a fresh dashboard.",
    "OFF": "Not quoting: the trials are off ({off}). Its budget and read stand; it quotes "
           "again when they are back on.",
}


def trials_off(status_dir: str) -> Optional[str]:
    """Why the bot quotes no trial now, else None: OFF_NAME in `status_dir`, or
    IMM_QUOTE_TRIALS other than "1" here or in the bot's launcher."""
    if os.path.exists(os.path.join(status_dir, OFF_NAME)):
        return f"{OFF_NAME} is in {status_dir}"
    if not ENABLED:
        return "IMM_QUOTE_TRIALS=0 here"
    try:
        import imm_launcher_env
        v = imm_launcher_env.launcher_env().get("IMM_QUOTE_TRIALS")
    except Exception:            # noqa: BLE001 -- no launcher to read: this env decides
        v = None
    if v is not None and str(v) != "1":
        return "IMM_QUOTE_TRIALS=0 in the bot's launcher"
    return None


def card(series: str, e: dict, D: dict, now_utc: datetime,
         off: Optional[str] = None, checked: Optional[float] = None) -> Optional[dict]:
    """The trial's card for the morning email, scored through yesterday (ET),
    or None outside its window: before its first full day, or over
    SHOW_AFTER_DAYS mornings past day READ_DAYS or past its stop."""
    yday = now_utc.astimezone(ET).date() - timedelta(days=1)
    start = et_day(e.get("since"))
    if start is None or yday < start:
        return None
    day = (yday - start).days + 1
    stopped = e.get("state") == "stopped"
    if stopped:
        sd = et_day(e.get("stopped_at"))
        if sd is None or (yday - sd).days >= SHOW_AFTER_DAYS:
            return None
    elif day > READ_DAYS + SHOW_AFTER_DAYS:
        return None
    sc = score(D, series, e["since"], yday)
    budget = budget_of(e)
    tot = sc["total"]
    if stopped:
        status = "STOPPED"
    elif off:                            # (r3 2026-12-05: it read RUNNING, "Quoting at x1")
        status = "OFF"
    elif e.get("state") == "paused":
        status = "PAUSED"
    elif checked is not None and unchecked(e, checked, now_utc.timestamp()):
        # the bot has it out (r4 2026-12-05)
        status = "PAUSED"
        e = dict(e, paused_why=f"no budget check on file for {UNCHECKED_MAX_H:g}h")
    elif day < READ_DAYS:
        status = "RUNNING"
    else:
        status = "KEEP" if tot >= 0 else "WATCH"
    ends = start + timedelta(days=READ_DAYS - 1)
    mean, se = sc["mean"], sc["se"]
    last = sc["days"][-1] if sc["days"] else None
    used = max(0.0, -tot) / budget if budget else None
    return {
        "name": f"QUOTE trial: {series}", "status": status,
        # the email's one row per trial (imm_live_tests.trial_rows)
        "trial": {"series": series, "title": e.get("title") or "", "budget": budget,
                  "yday": last[1] if last else None, "tot": tot, "rew": sc["rew"],
                  "pnl": sc["pnl"]},
        "day": min(day, READ_DAYS) if status != "STOPPED" else day, "of": READ_DAYS,
        "ends": ends,
        "what": (f"{e.get('title') or series}: the family watch called it "
                 f"{e.get('call', 'QUOTE')} ({e.get('why', '')}); quoted at x1 from "
                 f"{_md(start)}."),
        # one day is no range: the result shows from the second day
        "est": None if se is None else mean, "lo": None if se is None else mean - se,
        "hi": None if se is None else mean + se, "arm": "quoting",
        "est_note": "net a day (rewards + P&L, carried positions marked)",
        "range_note": "+/- 1 SE",
        "facts": [
            {"label": "Yesterday", "value": _usd(last[1]) if last else "n/a", "sub": "net"},
            {"label": "Since start", "value": _usd(tot), "sub": f"stop at -${budget:,.0f}",
             "bar": used},
            {"label": "Rewards / fills", "value": f"{_usd(sc['rew'])} / {_usd(sc['pnl'])}",
             "sub": f"over {sc['n']} day" + ("" if sc["n"] == 1 else "s")},
        ],
        "stop_frac": used,
        "next": NEXT[status].format(budget=budget, ends=_md(ends),
                                    stopped=(e.get("stopped_at") or "")[:10],
                                    why=e.get("stopped_why") or "its budget",
                                    paused=e.get("paused_why") or "its budget unchecked",
                                    off=off or ""),
    }


def cards(status_dir: str, now_utc: datetime, D=None, load_dashboard=None) -> Tuple[list, object]:
    """(the trial cards to show, the dashboard object -- loaded here only
    when a trial shows and none was given)."""
    trials = load_checked(status_dir)
    if trials is None:
        # (r3 2026-12-05: the cards dropped out of the email without a word)
        raise ValueError(f"{path(status_dir)} will not read: no budget is checked and no "
                         f"trial starts or stops until it is fixed; the bot keeps its last "
                         f"good trials up to a day")
    if not trials:
        return [], D
    yday = now_utc.astimezone(ET).date() - timedelta(days=1)
    live = []
    for s, e in sorted(trials.items()):
        start = et_day(e.get("since"))
        if start is None or yday < start:
            continue
        live.append((s, e))
    if not live:
        return [], D
    if D is None:
        D = load_dashboard(status_dir)
    off = trials_off(status_dir)
    chk = checked_at(status_dir)
    out = [c for c in (card(s, e, D, now_utc, off, chk) for s, e in live) if c]
    rank = {"STOPPED": 0, "PAUSED": 1, "OFF": 1, "WATCH": 2, "RUNNING": 3, "KEEP": 4}
    out.sort(key=lambda c: (rank.get(c["status"], 9), c["name"]))
    return out, D
