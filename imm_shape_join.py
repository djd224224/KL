#!/usr/bin/env python3
r"""imm_shape_join.py -- ENROLL BY SHAPE (P2 of the hand-intervention study,
Jack 2026-12-03: "a new series whose category, settlement source and strike
structure match an enrolled family joins it. It inherits the family's fair
value, dating, size, caps, release pause and correlated group").

A paying series no rule takes joins a family when its SHAPE -- Kalshi's
category, contract, settlement sources, frequency and strike types
(imm_info_risk.shape_of, stored with each info-risk verdict by the weekly
sweep) -- is exactly that of a family admitted by a LIST, and nothing about
the family is keyed to names the series lacks:

  * every admitted sibling of that shape is admitted by a list (the hand
    list, the enroller file, the finecon group, a hand prefix). A sibling a
    RULE admits means that rule saw the series and left it out: its decision
    stands;
  * every listed sibling runs on one guard set (one family, not several hand
    entries that happen to share a contract);
  * rule_gaps(): none of the sibling's name-keyed rules would treat the
    series otherwise. Every bot function keyed by a series or a ticker is read
    for the sibling and again with only the name changed (a clocked one at
    eight hours of a week), the hour size at every hour of a week, every
    public set or list of names or prefixes. That covers its fair gates,
    sizes, side leans, per-event cap, dating rules and correlated group. A
    family with such rules is one a join cannot carry: its rule is widened
    instead, by hand.

A finecon sibling's series joins the finecon group's file (its group walk and
caps); any other joins incentive_mm.SHAPE_AUTO_FILE with its sibling, whose
own guard set it takes (incentive_mm.ensure_family_override). The release
pause follows the series' own rules' sources, as for every series.

Read-only on its own: imm_earnings_overrides.enroll_new_series writes the
files.
"""
import inspect
import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

FINECON_PATH = "finecon group (FINECON_SERIES)"
LIST_PATHS = frozenset({"hand list (ALLOW_SERIES)", "enroller file (extra_allow_series.json)",
                        FINECON_PATH, "hand prefix (ALLOW_SERIES_PREFIXES)"})
NOT_READ = "its shape is not read yet (or has no contract, source or strike)"
NO_SIBLING = "no admitted series has its shape"
NO_MATCH = frozenset({NOT_READ, NO_SIBLING})      # nothing to say on a review row
# a join's own lists and the gate's state: never a rule a join could miss
_OWN = frozenset({"ALLOW_SERIES", "EXTRA_ALLOW_SERIES", "FINECON_SERIES", "SERIES_OVERRIDES",
                  "ALLOW_SERIES_PREFIXES", "SHAPE_AUTO_SERIES", "QUOTE_TRIAL_SERIES",
                  "QUOTE_TRIAL_UNCHECKED",
                  "INFO_RISK_HELD", "INFO_RISK_KEEP", "shape_auto_series", "quote_trial_series",
                  "quote_trial_rules", "shape_sibling_listed", "info_risk_held",
                  "info_risk_hand_listed",
                  # reads SHAPE_AUTO_SERIES: a joined series answers "its shape
                  # sibling", so read as a rule it refused every join (r3, 12/05)
                  "trial_guard_conflict",
                  # THE LEAD OPT-IN (8ff90b1, 2026-12-16) answers for how a series was
                  # admitted, not for a family's rule: a joined series is a new family
                  # there by design, so every join read it as a gap and was refused
                  # (Jack 2026-12-21: "land the look-alike fix"). A joined series still
                  # takes no lead until Jack opts it in (IMM_LEAD_NEW_FAMILY_OK).
                  "new_family_paths", "new_family_lead_ok"})
# a function that loads, writes, sends or notes something is never called
_EFFECT_RE = re.compile(r"^(load|refresh|save|write|ensure|mark|update|register|set|note|record|"
                        r"reload|clear|log|notify|alert|send|fetch|read|post|place|cancel|submit|"
                        r"start|stop|run|apply|persist|dump|append|add|remove|delete|drop|prune|"
                        r"reset|seed|sync|flush|emit|email|warn|touch|install|enroll|admit|assign|"
                        r"bump|incr|decr|push|pop|put|store|track|observe|learn|fit|train|init|"
                        r"create|buy|sell|halt|kill|schedule|queue|enqueue|claim|reserve|lock|"
                        r"unlock|acquire)(_|$)")
_IO_RE = re.compile(r"\brequests\.|kalshi_get|urlopen|\bopen\(|json\.dump|os\.replace|"
                    r"replace_retry|subprocess|smtplib|Alerter|\.post\(|\.delete\(|\.put\(|"
                    r"time\.sleep|^\s*global\s", re.M)
_NOW_PARAMS = ("now_utc", "now_ts", "now")


def shape_key(shape: Optional[dict]) -> Optional[tuple]:
    """The shape as one comparable key; None when it cannot match anything
    (no contract, no settlement source, no strike type read)."""
    if not shape or not shape.get("contract") or not shape.get("sources") \
            or not shape.get("strikes"):
        return None
    return (shape.get("category") or "", shape["contract"], tuple(shape["sources"]),
            shape.get("frequency") or "", tuple(shape["strikes"]))


def keyed_functions(imm) -> List[Tuple[str, str]]:
    """(name, kind) for each of the bot's module functions keyed by a series
    or a ticker: first parameter `series` / `s` (kind "series") or `ticker`
    ("ticker"), every other parameter defaulted except, at most, one clock
    (`now_utc` / `now_ts` / `now`: kind "+now"). Never one named for an effect
    (_EFFECT_RE) or whose source reads, writes or sends (_IO_RE)."""
    out = []
    for name, f in vars(imm).items():
        if not inspect.isfunction(f) or getattr(f, "__module__", None) != imm.__name__ \
                or name in _OWN or _EFFECT_RE.match(name.lstrip("_")):
            continue
        try:
            ps = [p for p in inspect.signature(f).parameters.values()
                  if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        except (TypeError, ValueError):
            continue
        req = [p.name for p in ps if p.default is p.empty]
        if not req or req[0] not in ("series", "s", "ticker"):
            continue
        ann = ps[0].annotation
        if ann is not inspect.Parameter.empty and ann not in (str, "str", Optional[str],
                                                              "Optional[str]"):
            continue                       # takes a collection of names, not one
        kind = "ticker" if req[0] == "ticker" else "series"
        if len(req) == 2 and req[1] in _NOW_PARAMS:
            kind += "+now"
        elif len(req) != 1:
            continue
        try:
            if _IO_RE.search(inspect.getsource(f)):
                continue
        except (OSError, TypeError):
            continue
        out.append((name, kind))
    return sorted(out)


def series_sets(imm) -> List[str]:
    """The bot's public sets / dicts / tuples / lists of series names or
    prefixes (methods consult them; a module function is checked itself)."""
    out = []
    for name, v in vars(imm).items():
        if name.startswith("_") or name in _OWN or not name.isupper():
            continue
        if isinstance(v, (set, frozenset, dict, tuple, list)) and v and \
                any(isinstance(x, str) and x.startswith("KX") for x in list(v)[:200]):
            out.append(name)
    return sorted(out)


def _holds(v, name: str) -> Tuple[bool, bool]:
    """(exactly in it, under one of its prefixes)."""
    keys = [k for k in (v.keys() if isinstance(v, dict) else v)
            if isinstance(k, str) and k.startswith("KX")]
    return name in keys, any(name.startswith(k) for k in keys)


def _instants(imm, now: datetime) -> List[datetime]:
    """Eight instants of the coming week a clocked rule is read at: a
    weekday's night, morning, afternoon and evening, three Saturday hours and
    a Sunday noon (ET)."""
    et = now.astimezone(imm.ET)
    mon = (et + timedelta(days=(7 - et.weekday()) % 7 or 7)).replace(
        hour=0, minute=30, second=0, microsecond=0)
    hours = (3, 9, 15, 21, 5 * 24 + 3, 5 * 24 + 12, 5 * 24 + 20, 6 * 24 + 12)
    return [(mon + timedelta(hours=h)).astimezone(timezone.utc) for h in hours]


def _week(imm, now: datetime) -> List[datetime]:
    """168 instants, one an hour, from the next Monday 00:30 ET."""
    et = now.astimezone(imm.ET)
    mon = (et + timedelta(days=(7 - et.weekday()) % 7 or 7)).replace(
        hour=0, minute=30, second=0, microsecond=0)
    return [(mon + timedelta(hours=h)).astimezone(timezone.utc) for h in range(168)]


def _call(f, arg, t: Optional[datetime], clock: str):
    if t is None:
        return f(arg)
    return f(arg, t.timestamp() if clock == "now_ts" else t)


def _norm(v, names: Dict[str, str]) -> str:
    """A result as text with each name put back to its sibling's (a result
    that only spells the name is the same result)."""
    r = repr(v)
    for a, b in names.items():
        if a:
            r = r.replace(a, b)
    return r


def swap_name(ticker: str, sibling: str, series: str) -> str:
    """The sibling's market ticker under another series' name."""
    return series + ticker[len(sibling):] if ticker.startswith(sibling) else ""


# names no rule can hold, alike but for one letter mid-name: a function whose
# answers differ among them transforms or hashes the name (the base size split
# test's arms, 50/50 by a hash: with two controls they agreed half the time,
# and a sibling and its series then differ half of that -- a false gap one
# read in four; eight agree by chance under 1% of the time)
CONTROLS = tuple(f"KXZZQ{c}SHAPE" for c in "ABCDEFGH")


def _snapshot(imm):
    """The bot module's globals, and a copy of each dict / set / list among
    them: a function that changes either is undone (_restore)."""
    g = vars(imm)
    conts = {}
    for k, v in g.items():
        if isinstance(v, dict):
            conts[k] = (v, dict(v))
        elif isinstance(v, set):
            conts[k] = (v, set(v))
        elif isinstance(v, list):
            conts[k] = (v, list(v))
    return dict(g), conts


def _restore(imm, snap) -> None:
    names, conts = snap
    g = vars(imm)
    for k in [k for k in g if k not in names]:
        del g[k]
    for k, v in names.items():
        if g.get(k) is not v:
            g[k] = v
    for _k, (obj, copy) in conts.items():
        try:
            same = len(obj) == len(copy) and obj == copy
        except Exception:                                # noqa: BLE001
            same = False
        if not same:
            if isinstance(obj, list):
                obj[:] = copy
            else:
                obj.clear()
                obj.update(copy)


def simulate_join(imm, series: str, sibling: str, kind: str) -> None:
    """`series` admitted as the join admits it (inside a snapshot): a finecon
    sibling's series in the finecon group, any other in SHAPE_AUTO_SERIES,
    then its guard set resolved by the bot's own code
    (incentive_mm.ensure_family_override: a series with a guard set of its
    own keeps it, which the guard-set check then refuses)."""
    imm.log = lambda *a, **k: None            # restored with the module
    if kind == "finecon":
        imm.FINECON_SERIES.add(series)
    else:
        imm.SHAPE_AUTO_SERIES[series] = sibling
    imm.ensure_family_override(sibling)
    imm.ensure_family_override(series)


def rule_gaps(imm, series: str, sibling: str, sibling_sample: str = "",
              now: Optional[datetime] = None, kind: str = "list") -> List[str]:
    """The sibling's rules that would treat `series` otherwise once it joined.
    The join is simulated as it would run, inside a snapshot of the bot
    module that is restored after. Then each rule is read with nothing
    changed but the name: every function keyed by a series (sibling vs
    series) or a ticker (the sibling's market vs the same market under the
    series' name), each clocked one at eight hours of a week; the guard set;
    the hour size at every hour of a week; every public set or list of names
    or prefixes. A function whose answers for the unknown control names
    differ transforms the name rather than ruling on it: skipped. One raising
    where the other answers is a gap. [] = it would be treated as its
    sibling is."""
    gaps: List[str] = []
    now = now or datetime.now(timezone.utc)
    twin = swap_name(sibling_sample, sibling, series) if sibling_sample else ""
    ctl = [swap_name(sibling_sample, sibling, c) for c in CONTROLS] if twin else []
    snap = _snapshot(imm)
    try:
        simulate_join(imm, series, sibling, kind)
        if repr(imm.SERIES_OVERRIDES.get(series)) != repr(imm.SERIES_OVERRIDES.get(sibling)):
            gaps.append("its guard set (SERIES_OVERRIDES)")
        for name, fkind in keyed_functions(imm):
            f = getattr(imm, name)
            if fkind.startswith("ticker"):
                if not twin:
                    continue
                pairs = [(sibling, sibling_sample), (series, twin)] + list(zip(CONTROLS, ctl))
            else:
                pairs = [(sibling, sibling), (series, series)] + [(c, c) for c in CONTROLS]
            clock = [p for p in inspect.signature(f).parameters][1] if fkind.endswith("+now") else ""
            for t in (_instants(imm, now) if clock else (None,)):
                out = []
                for sname, a in pairs:
                    try:
                        r = _call(f, a, t, clock)
                        out.append("=" + _norm(r, {a: "<T>", sname: "<S>", sname[2:]: "<s>"}))
                    except Exception as e:               # noqa: BLE001
                        out.append("!" + type(e).__name__)
                if len(set(out[2:])) > 1:
                    break                        # transforms the name: no rule on it
                if out[0] != out[1]:
                    gaps.append(f"{name}()")
                    break
        for name in series_sets(imm):
            try:
                if _holds(getattr(imm, name), sibling) != _holds(getattr(imm, name), series):
                    gaps.append(name)
            except TypeError:
                continue
        for t in _week(imm, now):
            if imm.hour_size_mult(sibling, t) != imm.hour_size_mult(series, t):
                gaps.append(f"hour size ({t.astimezone(imm.ET):%a %H:%M} ET)")
                break
    finally:
        _restore(imm, snap)
    return sorted(set(gaps), key=gaps.index)


def find_sibling(imm, series: str, shapes: Dict[str, dict],
                 samples: Dict[str, str]) -> Tuple[Optional[str], str, str]:
    """(sibling, kind "list" | "finecon", why) for `series`, or (None, "",
    why not). `shapes`: series -> shape (the info-risk verdicts'); `samples`:
    series -> a paying market ticker (only a paying sibling counts)."""
    key = shape_key(shapes.get(series))
    if key is None:
        return None, "", NOT_READ
    same = sorted(a for a, sh in shapes.items() if a != series and shape_key(sh) == key)
    admitted = []
    for a in same:
        t = samples.get(a)
        if t and imm.IncentiveMarketMaker._allowed(t):
            admitted.append((a, imm.IncentiveMarketMaker.admission_paths(t)))
    if not admitted:
        return None, "", NO_SIBLING
    ruled = [(a, p) for a, p in admitted if any(x not in LIST_PATHS for x in p)]
    if ruled:
        a, p = ruled[0]
        why = next(x for x in p if x not in LIST_PATHS)
        return None, "", (f"{a} has its shape and is admitted by a rule ({why}) "
                          f"that left it out")
    fin = sorted(a for a, p in admitted if FINECON_PATH in p)
    if fin and len(fin) != len(admitted):
        return None, "", ("its shape's siblings are split between the finecon group and "
                          "other lists")
    guards = {repr(imm.SERIES_OVERRIDES.get(a)) for a, _ in admitted}
    if len(guards) > 1:
        return None, "", (f"its shape's {len(admitted)} listed siblings run on "
                          f"{len(guards)} different guard sets: no one family")
    sib = admitted[0][0]
    kind = "finecon" if fin else "list"
    gaps = rule_gaps(imm, series, sib, samples.get(sib, ""), kind=kind)
    if gaps:
        return None, "", (f"{sib}'s family has rules keyed by name that it would miss: "
                          + ", ".join(gaps[:4]) + (f" (+{len(gaps) - 4})" if len(gaps) > 4
                                                   else ""))
    return sib, kind, f"the shape of {sib}'s family"


def merge_shape_file(path: str, joins: Dict[str, dict]) -> None:
    """Add {series: entry} to SHAPE_AUTO_FILE's "series", atomically. A file
    that is there but will not read (or is not in its shape) raises ValueError
    and is left as it is: read as empty, the joins on file would be written
    over (landing review 2026-12-04)."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f) or {}
    except FileNotFoundError:
        data = {}
    if not isinstance(data, dict) or not isinstance(data.get("series") or {}, dict):
        raise ValueError(f"{path} is not {{\"series\": {{...}}}}: left as it is")
    cur = dict(data.get("series") or {})
    cur.update(joins)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # this process's own temp file: the family watch's enroller and the 6:45
    # overrides task both write here, and one shared name let one move the
    # other's half-written file into place (r4 2026-12-05)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"series": dict(sorted(cur.items()))}, f, indent=1)
    from replace_retry import replace_retry
    replace_retry(tmp, path)         # the bot may be reading it (Windows)


def entry(sibling: str, shape: dict, title: str, now: Optional[datetime] = None) -> dict:
    return {"sibling": sibling, "shape": shape, "title": title,
            "since": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")}
