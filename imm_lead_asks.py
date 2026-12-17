#!/usr/bin/env python3
r"""imm_lead_asks.py -- NEW FAMILY SHAPES ASKING TO LEAD, each with a
recommendation (Jack 2026-12-17: "give me a leads email alert when a new
family shape wants to lead, with a recommendation").

Since 2026-12-16 a NEW FAMILY -- a series only an enroller's file admits --
takes no book, ladder or complement lead until Jack opts it in
(incentive_mm.new_family_lead_ok, IMM_LEAD_NEW_FAMILY_OK). The bot says so
once a series a process: "[IMM] book lead: KXS takes none -- a new family
(...) leads only once Jack opts it in". That line is the ASK: a market of the
series cleared every other standing lead check (the switches, the lists, the
24h volume, the time to its decision; or another market's book prices it) and
stopped at the opt-in rule. Whether its book would then have led is not
sampled, so an ask is "would be considered", not "would lead now".

The leads email (send_comp_lead_monitor.py) groups the askers by SHAPE --
Kalshi's category, contract, settlement sources, frequency and strike types
(imm_info_risk.shape_of, stored with each info-risk verdict; a series with no
shape read is its own unit) -- remembers which shapes it has shown
(STATE_FILE in STATUS_DIR) and says NEW the first morning a shape asks.

THE RECOMMENDATION is a screen, in this order, a series at a time:
  KEEP OFF  an info-risk hold names it (never offered a lead);
  KEEP OFF  its own leads, its shape's, or the same contract off another
            source lost LOSS_BAR_USD or more with a fill, on the leads ledger;
  WAIT      it has under MIN_AGE_DAYS quoted days on which it did not lead
            (or no hourly day is on file for it yet);
  KEEP OFF  it earns under MIN_REW_DAY a day quoting (the mean of its last
            REW_DAYS such days): a lead has little to add there;
  OPT IN    otherwise.
Days it led are left out of both (the ledger's lead days): its reward on a
lead day is the lead's too, and the bar asks what it earns WITHOUT one. On
12/16 KXNHLSEASONPPTS read $21 a day "quoting" with a lead on every one of
its 14 days.

What the screen rests on (measured 2026-12-17 on the leads ledger,
10/28-12/16; rewards while leading are MODELLED and a ceiling, fills MEASURED
at that day's values): 63 new-family series took book, ladder or complement
leads: rewards $302, 41 fills -$608, net -$306. The 12 that had quoted 3+
days and earned $1+ a day before their first lead: none lost (+$119; $108 of
it and 20 of their 21 fills are two NHL season-stat series). The other 51:
-$426, all 9 losers among them -- 5 led on the first day they were quoted, 1
on its second, 2 earned under $0.35 a day, 1 predates the hourly files. The
split held in both halves of the record (first lead to 11/20: 9 series pass,
none down; after: 3 pass, none down) and for any reward bar from $0.50 to $5
a day; the days bar changes nothing measured (the 14 series it alone holds
back made +$20 with no fill) and is there so the reward is a mean of three
days. What it does NOT show: that a lead adds money. Outside the two NHL
series the passing leads had one fill, and rewards while leading are the
whole market's in its lead hours. A record keyed by shape, contract, category
or enroller path predicted nothing walk-forward (a shape never has a lead
record before its first series leads; Entertainment's positive record came
before KXBAFTANOM's -$85). So OPT IN means "nothing on file argues against
it", and the opt-in stays Jack's call.

Pure: reads the verdict file and imm_review's moat/hourly days; the email
hands it the log lines and the ledger's series totals. No bot import.
"""
import csv
import json
import math
import os
import re
from datetime import date, datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

import imm_shape_join

ASK_MARK = "takes none -- a new family"
_ASK = re.compile(r"^(\S+ \S+)Z \[IMM\] ([^:]+): (\S+) takes none -- a new family \((.*)\) "
                  r"leads only once")
STATE_FILE = "lead_asks.json"                # in STATUS_DIR: the shapes the email has shown
VERDICTS_FILE = "info_risk_verdicts.json"    # in STATUS_DIR (incentive_mm.INFO_RISK_VERDICTS_FILE)
HOURLY_SUBDIR = os.path.join("daily_review", "moat", "hourly")   # imm_review.hourly_path
MIN_AGE_DAYS = 3          # WAIT under this many days since its first quoted day
MIN_REW_DAY = 1.0         # KEEP OFF under this many $ a day of ordinary rewards
REW_DAYS = 3              # ...the mean of its last this many quoted days
LOSS_BAR_USD = 10.0       # KEEP OFF: a lead record down this much or more, with a fill
QUOTE_DAYS = 14           # hourly days read: "quoted 14+ days" past this
CARRY_DAYS = 3            # an ask counts this many days (the bot logs it once a process)
FORGET_DAYS = 14          # a shape not seen asking this long is NEW when it asks again
OPT_IN, WAIT, KEEP_OFF = "OPT IN", "WAIT", "KEEP OFF"
REC_ORDER = {OPT_IN: 0, KEEP_OFF: 1, WAIT: 2}


def _ts(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()


def parse_asks(lines: Iterable[str], since_ts: Optional[float] = None) -> Dict[str, dict]:
    """{series: {"kinds": [...], "paths": [...], "first": ts, "last": ts}} from
    the bot's day-log lines: each series the opt-in rule stopped."""
    out: Dict[str, dict] = {}
    for line in lines:
        if ASK_MARK not in line:
            continue
        m = _ASK.match(line)
        if not m:
            continue
        ts = _ts(m.group(1))
        if since_ts is not None and ts < since_ts:
            continue
        a = out.setdefault(m.group(3), {"kinds": [], "paths": [], "first": ts, "last": ts})
        kind = m.group(2).strip()
        if kind not in a["kinds"]:
            a["kinds"].append(kind)
        for p in m.group(4).split("; "):
            p = p.strip()
            if p and p not in a["paths"]:
                a["paths"].append(p)
        a["first"], a["last"] = min(a["first"], ts), max(a["last"], ts)
    return out


def load_shapes(status_dir: str) -> Dict[str, dict]:
    """{series: its info-risk verdict row (verdict, kind, why, title, shape)};
    {} when the file cannot be read."""
    try:
        with open(os.path.join(status_dir, VERDICTS_FILE), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return {}
    s = d.get("series") if isinstance(d, dict) else None
    return {k: v for k, v in s.items() if isinstance(v, dict)} if isinstance(s, dict) else {}


def unit_key(series: str, sk: Optional[tuple]) -> str:
    """The unit an asker is shown in: its shape, else the series itself."""
    if sk is None:
        return "series:" + series
    return "shape:" + json.dumps([sk[0], sk[1], list(sk[2]), sk[3], list(sk[4])])


def kin_key(sk: Optional[tuple]) -> Optional[tuple]:
    """The shape whatever its settlement source: the same contract elsewhere."""
    return None if sk is None else (sk[0], sk[1], sk[3], sk[4])


def shape_label(sk: Optional[tuple], series: str = "") -> str:
    if sk is None:
        return f"{series} (no shape read yet)"
    return (f"{sk[0] or '?'} / {sk[1]}, {', '.join(sk[2])}, {sk[3] or '?'}, "
            f"strikes {'/'.join(sk[4])}")


def path_short(p: str) -> str:
    return p.split(" (")[0]


def quoting(status_dir: str, last_day: date, days: int = QUOTE_DAYS) -> dict:
    """What each series did quoting, from imm_review's hourly files for the
    `days` ET days to `last_day`: {"asof": the newest day on file, "from": the
    oldest, "series": {S: {"first", "last", "span" (days from its first quoted
    day to asof, inclusive), "censored" (first == from: it may be older),
    "quoted" (days with something resting), "daily" ([[day, $ of rewards]]
    of its quoted days), "pool_day" and "mkts" (its last quoted day's pool $
    and markets resting)}}}. A day with no file is skipped. clean_days()
    adds the days it did not lead and its reward on them."""
    per: Dict[str, Dict[str, List[float]]] = {}
    have = []
    for i in range(days - 1, -1, -1):
        iso = (last_day - timedelta(days=i)).isoformat()
        try:
            with open(os.path.join(status_dir, HOURLY_SUBDIR, iso + ".csv"), encoding="utf-8",
                      newline="") as fh:
                rows = list(csv.DictReader(fh))
        except OSError:
            continue
        have.append(iso)
        for r in rows:
            try:
                x = (float(r.get("rew") or 0), float(r.get("pool") or 0), float(r.get("mkt_h") or 0))
            except ValueError:
                continue
            a = per.setdefault(r.get("series") or "", {}).setdefault(iso, [0.0, 0.0, 0.0])
            a[0] += x[0]
            a[1] += x[1]
            a[2] += x[2]
    out = {"asof": have[-1] if have else None, "from": have[0] if have else None, "series": {}}
    if not have:
        return out
    asof = date.fromisoformat(have[-1])
    for s, dd in per.items():
        q = sorted(d for d, a in dd.items() if a[2] > 0)
        if not s or not q:
            continue
        out["series"][s] = dict(
            first=q[0], last=q[-1], quoted=len(q), censored=q[0] == have[0],
            span=(asof - date.fromisoformat(q[0])).days + 1,
            daily=[[d, dd[d][0]] for d in q],
            pool_day=dd[q[-1]][1], mkts=dd[q[-1]][2] / 24.0)
    return out


def clean_days(q: Optional[dict], own: Optional[dict]) -> Optional[dict]:
    """`q` (a series' quoting() facts) with "clean" (its quoted days on which
    it did not lead), "led_n" (its quoted days on which it did, by the
    ledger's lead days in `own`) and "rew_day" ($ a day, the mean of its last
    REW_DAYS clean days; None with none)."""
    if not q:
        return None
    led = set((own or {}).get("led_days") or ())
    clean = [(d, r) for d, r in q.get("daily") or () if d not in led]
    tail = clean[-REW_DAYS:]
    return dict(q, clean=len(clean), led_n=len(q.get("daily") or ()) - len(clean),
                rew_day=(sum(r for _d, r in tail) / len(tail)) if tail else None)


def _tot(members: Dict[str, dict]) -> Optional[dict]:
    if not members:
        return None
    worst = min(members.items(), key=lambda kv: kv[1]["net"])
    return dict(net=sum(v["net"] for v in members.values()), rew=sum(v["rew"] for v in members.values()),
                fills_usd=sum(v["fills_usd"] for v in members.values()),
                n=sum(v["n"] for v in members.values()), series=sorted(members), worst=worst[0],
                worst_net=worst[1]["net"])


def lead_records(series_groups: Optional[dict], shapes: Dict[str, dict]) -> Tuple[dict, dict, dict]:
    """(by series, by shape key, by kin key) off the leads ledger's series
    totals (send_comp_lead_monitor.record()["groups"]["series"]): {net, rew,
    fills_usd, n, days, last, led_days (the days it led or a lead filled)};
    the shape and kin maps hold each member's. A series that led off a model
    fair alone is another mechanism: left out."""
    by_series, by_shape, by_kin = {}, {}, {}
    for s, g in (series_groups or {}).items():
        if set(g.get("sources") or ()) == {"model"}:
            continue
        r = dict(net=float(g.get("net") or 0.0), rew=float(g.get("rew") or 0.0),
                 fills_usd=float(g.get("fills_usd") or 0.0), n=int(g.get("n") or 0),
                 days=int(g.get("days") or 0), last=g.get("last"),
                 led_days=sorted(g.get("daily") or ()))
        by_series[s] = r
        sk = imm_shape_join.shape_key((shapes.get(s) or {}).get("shape"))
        if sk is not None:
            by_shape.setdefault(sk, {})[s] = r
            by_kin.setdefault(kin_key(sk), {})[s] = r
    return by_series, by_shape, by_kin


def _money(x: float) -> str:
    return f"{'-' if x < 0 else '+'}${abs(x):,.0f}" if abs(x) >= 0.5 else "$0"


def _rec_words(r: dict) -> str:
    return (f"{_money(r['net'])} (rewards ${r['rew']:,.0f} while leading, {r['n']} fill"
            f"{'s' if r['n'] != 1 else ''} {_money(r['fills_usd'])})")


def _lost(r: Optional[dict]) -> bool:
    return bool(r and r["n"] >= 1 and r["net"] <= -LOSS_BAR_USD)


def _own_tail(own: Optional[dict]) -> str:
    """What an OPT IN's own lead record says. Its rewards while leading are
    the whole market's in its lead hours -- a ceiling -- so fills that lost
    say what share of them the lead itself must have earned to be ahead."""
    if not own or not own["n"]:
        return "; no lead fill on its record"
    if own["fills_usd"] < 0 < own["rew"]:
        need = min(100, math.ceil(-own["fills_usd"] / own["rew"] * 100.0))
        return (f"; its own leads {_money(own['net'])}: {own['n']} fill{'s' if own['n'] != 1 else ''} "
                f"{_money(own['fills_usd'])} against ${own['rew']:,.0f} of rewards while leading (a "
                f"ceiling: ahead only if the lead itself earned {need}%+ of it)")
    return f"; its own leads made {_rec_words(own)}"


def recommend(series: str, row: dict, q: Optional[dict], own: Optional[dict],
              shape_others: Optional[dict], kin_others: Optional[dict]) -> Tuple[str, str]:
    """(OPT IN / WAIT / KEEP OFF, why in a line) -- the module docstring's
    screen. `q`: its clean_days() facts. `shape_others` / `kin_others`: the
    lead record of the other series of its shape / of the same contract off
    another source (_tot)."""
    if (row or {}).get("verdict") == "hold":
        return KEEP_OFF, (f"an info-risk hold ({row.get('kind') or 'held'}): never offered a lead")
    if _lost(own):
        return KEEP_OFF, f"its own leads lost: {_rec_words(own)}"
    if _lost(shape_others):
        return KEEP_OFF, (f"its shape's leads lost: {_rec_words(shape_others)}, "
                          f"{shape_others['worst']} {_money(shape_others['worst_net'])}")
    if _lost(kin_others):
        return KEEP_OFF, (f"the same contract off another source lost: {_rec_words(kin_others)}, "
                          f"{kin_others['worst']} {_money(kin_others['worst_net'])}")
    if not q:
        return WAIT, "no quoting day on file for it yet"
    off = " on the days it did not lead" if q["led_n"] else ""
    if q["clean"] < MIN_AGE_DAYS:
        left = MIN_AGE_DAYS - q["clean"]
        n = f"{q['clean']} day{'s' if q['clean'] != 1 else ''}"
        if q["led_n"]:
            return WAIT, (f"{n} of quoting without a lead (it led on {q['led_n']} of its last "
                          f"{q['quoted']}): {left} more before a read")
        return WAIT, f"quoted {n} (since {q['first'][5:]}): {left} more before a read"
    if q["rew_day"] < MIN_REW_DAY:
        return KEEP_OFF, f"earns ${q['rew_day']:,.2f} a day quoting{off}: little for a lead to add"
    days = f"{q['span']}{'+' if q['censored'] else ''} days"
    return OPT_IN, (f"quoted {days}, earns ${q['rew_day']:,.2f} a day{off}, no losing lead on file"
                    f"{_own_tail(own)}")


def load_state(status_dir: str) -> dict:
    try:
        with open(os.path.join(status_dir, STATE_FILE), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) and isinstance(d.get("units"), dict) else {}


def save_state(status_dir: str, state: dict) -> None:
    p = os.path.join(status_dir, STATE_FILE)
    with open(p + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    os.replace(p + ".tmp", p)


def build(asks: Dict[str, dict], shapes: Dict[str, dict], quote: dict,
          series_groups: Optional[dict], state: dict, day_iso: str,
          opted: Tuple[str, ...] = ()) -> dict:
    """The email's section: {"day", "units" (new first, then changed, then
    the rest; each {"key", "label", "status" new / changed / same, "first",
    "members": [{"series", "kinds", "paths", "q", "own", "rec", "why", "was",
    "seen" (asked in today's logs)}], "shape_rec"}), "new", "changed", "same",
    "n_series", "opt_in" (every series at OPT IN), "opt_in_new" (those not at
    OPT IN in the state), "state" (what to save once the email is out),
    "asof", "first_run"}.

    `asks`: parse_asks() of the logs since the report day. A series the state
    saw asking in the last CARRY_DAYS days still counts (the bot logs an ask
    once a process: a morning with no restart has no line), unless `opted`
    (IMM_LEAD_NEW_FAMILY_OK's prefixes) now covers it."""
    day = date.fromisoformat(day_iso)
    old_units = (state or {}).get("units") or {}
    carry_from = (day - timedelta(days=CARRY_DAYS - 1)).isoformat()
    live = {s: dict(a, seen=True) for s, a in asks.items()
            if not (opted and s.startswith(tuple(opted)))}
    for u in old_units.values():
        for s, m in (u.get("series") or {}).items():
            if s not in live and str(m.get("last") or "") >= carry_from \
                    and not (opted and s.startswith(tuple(opted))):
                live[s] = {"kinds": list(m.get("kinds") or []), "paths": list(m.get("paths") or []),
                           "seen": False}
    by_series, by_shape, by_kin = lead_records(series_groups, shapes)
    qs = (quote or {}).get("series") or {}
    units: Dict[str, dict] = {}
    for s in sorted(live):
        row = shapes.get(s) or {}
        sk = imm_shape_join.shape_key(row.get("shape"))
        key = unit_key(s, sk)
        u = units.setdefault(key, dict(key=key, sk=sk, label=shape_label(sk, s), members=[],
                                       title=row.get("title") or ""))
        shape_all = by_shape.get(sk, {}) if sk is not None else {}
        others = {k: v for k, v in shape_all.items() if k != s}
        kin = {k: v for k, v in (by_kin.get(kin_key(sk), {}) if sk is not None else {}).items()
               if k != s and k not in shape_all}
        q = clean_days(qs.get(s), by_series.get(s))
        rec, why = recommend(s, row, q, by_series.get(s), _tot(others), _tot(kin))
        u["members"].append(dict(series=s, kinds=live[s]["kinds"], paths=live[s]["paths"],
                                 q=q, own=by_series.get(s), rec=rec, why=why,
                                 seen=live[s]["seen"], title=row.get("title") or ""))
        u["shape_rec"] = _tot(shape_all)
    new_state = {"v": 1, "day": day_iso, "units": {}}
    forget_from = (day - timedelta(days=FORGET_DAYS)).isoformat()
    for key, u in old_units.items():
        if str(u.get("last") or "") >= forget_from:
            new_state["units"][key] = json.loads(json.dumps(u))
    out_units = []
    for key, u in units.items():
        prev = old_units.get(key) if str((old_units.get(key) or {}).get("last") or "") >= forget_from \
            else None
        prev_series = (prev or {}).get("series") or {}
        for m in u["members"]:
            m["was"] = (prev_series.get(m["series"]) or {}).get("rec")
        u["status"] = ("new" if prev is None else
                       "changed" if any(m["was"] != m["rec"] for m in u["members"]) else "same")
        u["first"] = (prev or {}).get("first") or day_iso
        u["members"].sort(key=lambda m: (REC_ORDER[m["rec"]], m["series"]))
        recs = sorted({m["rec"] for m in u["members"]}, key=REC_ORDER.get)
        u["rec"] = recs[0] if len(recs) == 1 else "MIXED"
        st = new_state["units"].setdefault(key, {"first": u["first"], "series": {}})
        st["first"], st["last"], st["label"] = u["first"], day_iso, u["label"]
        for m in u["members"]:
            was = (st["series"].get(m["series"]) or {})
            st["series"][m["series"]] = dict(
                rec=m["rec"], kinds=m["kinds"], paths=m["paths"],
                last=day_iso if m["seen"] else was.get("last") or day_iso)
        out_units.append(u)
    rank = {"new": 0, "changed": 1, "same": 2}
    out_units.sort(key=lambda u: (rank[u["status"]], min(REC_ORDER[m["rec"]] for m in u["members"]),
                                  u["label"]))
    members = [m for u in out_units for m in u["members"]]
    return dict(day=day_iso, units=out_units,
                new=[u for u in out_units if u["status"] == "new"],
                changed=[u for u in out_units if u["status"] == "changed"],
                same=[u for u in out_units if u["status"] == "same"],
                n_series=len(members),
                opt_in=[m["series"] for m in members if m["rec"] == OPT_IN],
                opt_in_new=[m["series"] for m in members if m["rec"] == OPT_IN and m["was"] != OPT_IN],
                state=new_state, asof=(quote or {}).get("asof"), first_run=not old_units)
