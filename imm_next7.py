#!/usr/bin/env python3
"""The next 7 days, one block for the two morning emails (Jack 2026-12-28, "Build
all", of: "Both: add a 'next 7 days' block. Cover settlements with dollars at
risk, test read dates and program end dates").

imm_review.py collects it for the IMM's book (evidence section 1d) and
send_imm_review.py prints it; send_portfolio_digest.py does the settlements for
the whole account from its own 7:00 ET read and takes the program ends and the
dates from the review's evidence. Nothing here reads or writes a file or calls
Kalshi: the callers hand in positions, market records and names.

WHEN A MARKET SETTLES BY. Kalshi's /markets record has three times. The
occurrence is used while it is ahead, else the earlier of the close and the
expected expiration still ahead (decides). Measured 2026-12-28 on 1,371 markets
that settled in December, against the expected expiration: 42% settled within a
day of it, 57% more than a day before it, 1% later. So a day here is a "by", and
some of these settle sooner. The occurrence goes first for the few whose expected
expiration is a placeholder: the 2027 Senate-seats ladder is decided 1/3 and says
2/1. An instant at 00:00 ET belongs to the day before.

AT RISK is the most the positions can still lose, less what is as good as decided:
  worth now     the contracts at their price, less the ladder's floor
  the floor     what an event pays whatever happens (YES above 50 with NO above 60).
                Kalshi returns that part as collateral, and the digest reads it from
                Kalshi. Without that read ladder_floor works it out from the strikes:
                on 12/28 it matched Kalshi's figure to 2 cents on 314 of the 323 events
                held on two or more numeric strikes. On the other nine the strikes pay
                $244 whatever happens and Kalshi returns none of it. One strike on many
                subjects (a city, a player) is no ladder and gets no floor, nor does an
                event without numeric strikes: 70 of those had $14,402 returned, so
                without Kalshi's figure at risk reads high there.
  near-certain  positions priced SURE_PX or better on our side, or already
                determined, are left out: 2027's Senate seats held $10,950, all but
                $1 of it at 98c or better.
It is an upper bound, not a forecast: the strikes left cannot all lose at once.

BY CORRELATED GROUP (R-261228-08). The review's block also splits a day's at-risk
dollars by the bot's correlated-exposure groups (one month's rain, one candidate),
each by the way it loses, with the group's cap beside it, and marks a group whose
worse way is past its cap. They are not one measure: the cap limits the group's loss
on a 20c move, at risk is every contract going to nothing. So the mark says look,
not breach. Money in no group is said as that: day rain and day snow are kept out of
their month's group on purpose (Jack 2026-12-01). The caller hands in the group map
and the bot's own caps; the digest hands in none and its block is unchanged.
"""
from __future__ import annotations

import html as _html
import math
import unicodedata
from datetime import date, datetime, timedelta
from typing import Callable, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
DAYS = 7
SURE_PX = 0.95           # our side at this price or better: as good as decided
ROW_MIN_USD = 100.0      # a group under this at risk goes to its day's "+n more"
ROWS_A_DAY = 4
DATES_SHOWN = 12
GROUPS_A_DAY = 3
OVER_CAP = "AT RISK OVER ITS GROUP CAP"
NO_GROUP = ""            # a day's money in no correlated group
_INF = float("inf")
_PLAIN = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-",
                        "\u00b7": "-"})


def plain(s) -> str:
    """A title in ASCII: the digest's text part and evidence.md carry nothing else."""
    s = unicodedata.normalize("NFKD", str(s or "").translate(_PLAIN))
    return " ".join(s.encode("ascii", "ignore").decode("ascii").split())


def group_name(fam_group: Tuple[str, str]) -> str:
    """The row an event goes to, of the dashboard's (family, group): the group,
    or the family where the group is only the series."""
    fam, grp = fam_group
    return fam if grp.startswith("KX") else grp


# ---------------------------------------------------------------------------
# dates
# ---------------------------------------------------------------------------

def parse_ts(s) -> Optional[float]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def day_start(iso: str) -> float:
    return datetime.fromisoformat(iso).replace(tzinfo=ET).timestamp()


def window(first: str, days: int = DAYS) -> Tuple[str, str]:
    """(first ET day, last ET day) of the block."""
    return first, (date.fromisoformat(first) + timedelta(days=days - 1)).isoformat()


def et_day(ts: float) -> str:
    """The ET day an instant belongs to; 00:00 sharp is the day before's midnight."""
    return datetime.fromtimestamp(ts - 1, ET).date().isoformat()


def day_label(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d:%a} {d.month}/{d.day}"


def stamp(ts: Optional[float]) -> str:
    """'12/28 07:53'."""
    if ts is None:
        return "?"
    d = datetime.fromtimestamp(ts, ET)
    return f"{d.month}/{d.day} {d:%H:%M}"


# ---------------------------------------------------------------------------
# settlements
# ---------------------------------------------------------------------------

def _num(v) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def market_record(m: dict) -> dict:
    """What the block keeps of one /markets record."""
    res = str(m.get("result") or "").lower()
    return {"event": m.get("event_ticker") or "", "title": m.get("title") or "",
            "occ": parse_ts(m.get("occurrence_datetime")), "close": parse_ts(m.get("close_time")),
            "exp": parse_ts(m.get("expected_expiration_time")),
            "st": m.get("strike_type"), "lo": _num(m.get("floor_strike")), "hi": _num(m.get("cap_strike")),
            "res": res if res in ("yes", "no") else ""}


def decides(rec: dict, now: float) -> Optional[float]:
    """When the market settles by (module doc); None when every time it has is past."""
    if (rec.get("occ") or 0) > now:
        return rec["occ"]
    ahead = [rec[k] for k in ("close", "exp") if (rec.get(k) or 0) > now]
    return min(ahead) if ahead else None


def _leg(rec: dict) -> Optional[Tuple[float, float, bool, bool]]:
    """(low, high, low pays, high pays) of the outcomes that pay YES."""
    st, lo, hi = rec.get("st"), rec.get("lo"), rec.get("hi")
    if st in ("greater", "greater_or_equal") and lo is not None:
        return lo, _INF, st == "greater_or_equal", False
    if st in ("less", "less_or_equal") and hi is not None:
        return -_INF, hi, False, st == "less_or_equal"
    if st == "between" and lo is not None and hi is not None:
        return lo, hi, True, True
    return None


def ladder_floor(recs: Dict[str, dict], pos: Dict[str, float]) -> float:
    """$ the event pays whatever number it settles on: the smallest payout over
    every outcome its strikes tell apart. 0 when a market has no numeric strike, or
    when two markets share one (one strike on many subjects: not a ladder)."""
    legs = {t: _leg(recs.get(t) or {}) for t in pos}
    if len(legs) < 2 or any(v is None for v in legs.values()) or len(set(legs.values())) < len(legs):
        return 0.0
    ends = sorted({x for lo, hi, _a, _b in legs.values() for x in (lo, hi) if abs(x) != _INF})
    pts = [ends[0] - 1.0, ends[-1] + 1.0] + ends + [(a + b) / 2.0 for a, b in zip(ends, ends[1:])]

    def pays(leg, x) -> bool:
        lo, hi, a, b = leg
        return (x > lo or (a and x == lo)) and (x < hi or (b and x == hi))

    return max(0.0, min(sum(abs(q) if pays(legs[t], x) == (q > 0) else 0.0 for t, q in pos.items())
                        for x in pts))


def settlements(positions: Dict[str, dict], recs: Dict[str, dict], now: float, first: str,
                group: Callable[[str], str], title: Callable[[str, str], str],
                floors: Optional[Dict[str, float]] = None, days: int = DAYS,
                corr: Optional[Callable[[str], Iterable[Tuple[str, int]]]] = None) -> dict:
    """What settles in the window. `positions`: {ticker: {"pos": YES contracts,
    "paid": $, "px": the YES price in $, or None: worth what was paid}}. `recs`:
    {ticker: market_record}. `group(event)` names the row an event goes to and
    `title(event, market title)` names the event. `floors`: {event: $ Kalshi
    returned}, None to work it out from the strikes. Each day has its events'
    groups, largest at risk first; with `corr(ticker)` (the market's correlated
    groups, each with the sign of its YES) also "corr", its at risk by those."""
    lo, hi = window(first, days)
    out: dict = {"from": lo, "to": hi, "held": 0, "held_worth": 0.0,
                 "unread": {"markets": 0, "worth": 0.0}, "late": {"markets": 0, "worth": 0.0}}
    by_ev: Dict[str, dict] = {}
    for t, p in positions.items():
        pos = _num(p.get("pos")) or 0.0
        if not pos:
            continue
        rec, px = recs.get(t), _num(p.get("px"))
        if rec and rec.get("res"):
            px = 1.0 if rec["res"] == "yes" else 0.0
        own = None if px is None else (px if pos > 0 else 1.0 - px)
        worth = (_num(p.get("paid")) or 0.0) if own is None else abs(pos) * own
        out["held"] += 1
        out["held_worth"] += worth
        if rec is None:
            out["unread"]["markets"] += 1
            out["unread"]["worth"] += worth
            continue
        at = decides(rec, now)
        day = et_day(at) if at is not None else (lo if rec.get("res") else None)
        ev = rec.get("event") or t.rsplit("-", 1)[0]
        e = by_ev.setdefault(ev, {"pos": {}, "days": {}, "best": (-1.0, "")})
        e["pos"][t] = pos
        if day is None:                                  # every date it has is past, no result yet
            out["late"]["markets"] += 1
            out["late"]["worth"] += worth
        open_ = worth if not rec.get("res") and (own is None or own < SURE_PX) else 0.0
        x = e["days"].setdefault(day, {"n": 0, "worth": 0.0, "open": 0.0, "corr": {}})
        x["n"] += 1
        x["worth"] += worth
        x["open"] += open_
        for g, sign in (corr(t) or [(NO_GROUP, 1)]) if corr is not None and open_ else ():
            c = x["corr"].setdefault(g, {"markets": 0, "up": 0.0, "down": 0.0})
            c["markets"] += 1
            c["down" if sign * pos > 0 else "up"] += open_      # long the factor loses when it falls
        if worth > e["best"][0]:
            e["best"] = (worth, rec.get("title") or "")
    rows: Dict[Tuple[str, str], dict] = {}
    by_corr: Dict[str, Dict[str, dict]] = {}
    for ev, e in by_ev.items():
        # a floor belongs to the whole event: an event whose markets settle on
        # different days keeps none here (at risk then reads high, never low)
        fl = 0.0
        if len(e["days"]) == 1:
            fl = (floors.get(ev) or 0.0) if floors is not None else ladder_floor(recs, e["pos"])
        for day, x in e["days"].items():
            if day is None or not lo <= day <= hi:
                continue
            net = max(0.0, x["worth"] - fl)
            risk = min(net, x["open"])
            g = group(ev)
            r = rows.setdefault((day, g), {"day": day, "group": g, "events": 0, "markets": 0, "worth": 0.0,
                                           "risk": 0.0, "top": None, "_top": (-1.0, -1.0)})
            r["events"] += 1
            r["markets"] += x["n"]
            r["worth"] += net
            r["risk"] += risk
            if (risk, net) > r["_top"]:
                r["_top"], r["top"] = (risk, net), title(ev, e["best"][1])
            for g, c in x["corr"].items():
                y = by_corr.setdefault(day, {}).setdefault(g, {"group": g, "markets": 0, "risk": 0.0, "up": 0.0,
                                                               "down": 0.0})
                y["markets"] += c["markets"]
                y["risk"] += min(risk, c["up"] + c["down"])      # no more than its event can lose
                y["up"] += min(risk, c["up"])
                y["down"] += min(risk, c["down"])
    out["days"] = []
    for day in sorted({d for d, _g in rows}):
        rs = sorted((r for (d, _g), r in rows.items() if d == day), key=lambda r: (-r["risk"], -r["worth"], r["group"]))
        for r in rs:
            del r["_top"], r["day"]
            r["worth"], r["risk"] = round(r["worth"], 2), round(r["risk"], 2)
        out["days"].append({"day": day, "markets": sum(r["markets"] for r in rs),
                            "events": sum(r["events"] for r in rs),
                            "worth": round(sum(r["worth"] for r in rs), 2),
                            "risk": round(sum(r["risk"] for r in rs), 2), "rows": rs})
        if corr is not None:
            out["days"][-1]["corr"] = sorted(
                ({k: round(v, 2) if isinstance(v, float) else v for k, v in y.items()}
                 for y in by_corr.get(day, {}).values()), key=lambda y: (y["group"] == NO_GROUP, -y["risk"], y["group"]))
    out["markets"] = sum(d["markets"] for d in out["days"])
    for k in ("worth", "risk"):
        out[k] = round(sum(d[k] for d in out["days"]), 2)
    out["held_worth"] = round(out["held_worth"], 2)
    for k in ("unread", "late"):
        out[k]["worth"] = round(out[k]["worth"], 2)
    return out


def add_caps(s: dict, status: dict) -> None:
    """Each day's correlated groups get the bot's cap and the names of their two ways, out of
    its corr_groups.json; a group the file does not list has its kind's cap."""
    live, own, kinds = (status.get(k) or {} for k in ("groups", "group_caps", "kinds"))
    for d in s.get("days") or []:
        for y in d.get("corr") or []:
            g = y["group"]
            if g == NO_GROUP:
                continue
            x = live.get(g) or {}
            cap = next((c for c in (_num(x.get("cap")), _num(own.get(g)),
                                    _num((kinds.get(g.split(":", 1)[0]) or {}).get("cap"))) if c is not None), None)
            y.update(cap=cap, up_is=x.get("up_is") or "", down_is=x.get("down_is") or "",
                     over=cap is not None and max(y["up"], y["down"]) > cap)


def corr_words(d: dict) -> str:
    """'By correlated group: rain 2026-12 $1,900 if wetter, $40 if drier, cap $1,000, AT RISK
    OVER ITS GROUP CAP; in no group $2,438'; '' when none of the day's money is in a group."""
    rows = [y for y in d.get("corr") or [] if y["risk"] >= 0.5]
    in_ = [y for y in rows if y["group"] != NO_GROUP]
    if not in_:
        return ""
    in_.sort(key=lambda y: (not y.get("over"), -y["risk"]))
    show = [y for i, y in enumerate(in_) if y.get("over") or (i < GROUPS_A_DAY and y["risk"] >= ROW_MIN_USD)]
    out = []
    for y in show:
        ways = [f"{_usd(y[k])} if {y.get(k + '_is') or 'its factor ' + w}" for k, w in (("up", "rises"), ("down", "falls"))
                if y[k] >= 0.5]
        cap = y.get("cap")
        out.append(f"{y['group'].replace(':', ' ')} {', '.join(ways)}, "
                   + (f"cap {_usd(cap)}" if cap is not None else "cap not read")
                   + (f", {OVER_CAP}" if y.get("over") else ""))
    rest = [y for y in in_ if y not in show]
    if rest:
        out.append(f"{_n(len(rest), 'more group' if show else 'group')} {_usd(sum(y['risk'] for y in rest))}")
    out += [f"in no group {_usd(y['risk'])}" for y in rows if y["group"] == NO_GROUP]
    return "By correlated group: " + "; ".join(out)


def split_rows(d: dict) -> Tuple[List[dict], Optional[dict]]:
    """(a day's rows to print, the rest summed or None); a day with nothing at risk
    is its own row alone."""
    if d["risk"] < 0.5:
        return [], None
    show = [r for r in d["rows"] if r["risk"] >= ROW_MIN_USD][:ROWS_A_DAY] or d["rows"][:1]
    rest = d["rows"][len(show):]
    if not rest:
        return show, None
    return show, {"groups": len(rest), "events": sum(r["events"] for r in rest),
                  "worth": sum(r["worth"] for r in rest), "risk": sum(r["risk"] for r in rest)}


# ---------------------------------------------------------------------------
# the words, once for both emails
# ---------------------------------------------------------------------------

def _usd(v) -> str:
    return f"${_num(v) or 0.0:,.0f}"


def _n(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def _cut(s: str, n: int) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 3].rstrip(" ,;:") + "..."


def row_name(r: dict, n: int = 60) -> str:
    """'Rain spans: Rain in Austin in Dec 2026? +15 more events'."""
    more = f" +{_n(r['events'] - 1, 'more event')}" if r["events"] > 1 else ""
    top = _cut(r.get("top") or "", n)
    return f"{r['group']}: {top}{more}" if top and top != r["group"] else f"{r['group']}{more}"


def settle_head(s: dict) -> str:
    return (f"{_usd(s['risk'])} at risk on {_n(s['markets'], 'market')} that settle by {day_label(s['to'])}, "
            f"of {_usd(s['worth'])} they are worth now")


def settle_note(s: dict) -> str:
    out = (f"At risk is the most these can still lose: what they are worth now, less what a ladder pays "
           f"whatever happens and less positions at {SURE_PX * 100:.0f}c or better on our side. Days are Kalshi's "
           f"own dates; more than half of December's markets settled sooner.")
    if s["late"]["markets"]:
        out += (f" Past their date and not settled yet: {_n(s['late']['markets'], 'market')} worth "
                f"{_usd(s['late']['worth'])}.")
    if s["unread"]["markets"]:
        out += (f" No date read for {_n(s['unread']['markets'], 'market')} worth "
                f"{_usd(s['unread']['worth'])}: not in these totals.")
    if s.get("kept"):
        out += f" {_n(s['kept'], 'date')} from an earlier read (today's failed)."
    if any(corr_words(d) for d in s["days"]):
        out += (" A group's cap limits what it loses on a 20c move (a candidate's, on all of it); at risk is every "
                "contract going to nothing, so past the cap means look, not a breach."
                + (f" The caps were not read: {s['caps_error']}." if s.get("caps_error") else ""))
    return out


def program_lines(p: dict, lo: str, hi: str) -> List[str]:
    """The program ends as sentences: when Kalshi's list stops, then by day."""
    if not p:
        return []
    if p.get("error"):
        return [f"Program ends not read: {p['error']}"]
    if not p.get("listed"):
        return [f"Kalshi's program list ({stamp(p.get('at'))} ET) has no program running or ahead."]
    out, roll = [], 0.0
    if p["last_end"] <= hi:
        out.append(f"Every program on Kalshi's list ends by {day_label(p['last_end'])}; none is listed past it "
                   f"({p['listed']:,} markets, list of {stamp(p.get('at'))} ET).")
    else:
        out.append(f"Kalshi's list runs to {day_label(p['last_end'])} ({p['listed']:,} markets, list of "
                   f"{stamp(p.get('at'))} ET).")
    for d in p.get("days") or []:
        if lo <= d["day"] <= hi:
            fams = ", ".join(f"{f} {_usd(u)}" for f, u in d.get("families") or [])
            roll += _num(d.get("rolling")) or 0.0
            out.append(f"{day_label(d['day'])}: the last program of {_n(d['markets'], 'market')} that earned a "
                       f"modelled {_usd(d['usd'])} on {day_label(p['on'])}" + (f" ({fams})" if fams else ""))
    if roll >= 0.5:
        out.append(f"{_usd(roll)} of that was on rolling programs, which Kalshi lists only a period or two ahead "
                   f"and has renewed so far.")
    return out


def dates_in(rows: Iterable[dict], lo: str, hi: str) -> List[dict]:
    """The tests' and re-checks' rows inside the window, by day."""
    return sorted((r for r in rows or [] if lo <= str(r.get("day") or "") <= hi),
                  key=lambda r: (r["day"], r.get("kind") != "test", str(r.get("id") or "")))


def date_words(r: dict, n: int = 72) -> str:
    rid = f" ({r['id']})" if r.get("id") else ""
    return {"test": "Test ends: ", "rule": "Rule due a test: "}.get(r.get("kind"), "Re-check: ") \
        + _cut(r.get("what") or "", n) + rid


def _parts(n7: dict):
    """(settlements or None, its error, program sentences, date rows)."""
    lo, hi = n7["from"], n7["to"]
    s = n7.get("settle") or {}
    return (s if s.get("days") is not None else None, s.get("error"), program_lines(n7.get("programs") or {}, lo, hi),
            dates_in(n7.get("dates"), lo, hi))


def text(n7: dict) -> List[str]:
    """The block's lines, without its title."""
    s, err, progs, dates = _parts(n7)
    L = []
    if s is not None:
        L.append(settle_head(s) + ".")
        for d in s["days"]:
            L.append(f"  {day_label(d['day']):10s} {_usd(d['risk']):>8s} at risk of {_usd(d['worth'])}, "
                     f"{_n(d['markets'], 'market')}")
            show, rest = split_rows(d)
            for r in show:
                L.append(f"    {_usd(r['risk']):>8s} of {_usd(r['worth'])}  {row_name(r)}")
            if rest:
                L.append(f"    {_usd(rest['risk']):>8s} of {_usd(rest['worth'])}  "
                         f"{_n(rest['events'], 'more event')}")
            if corr_words(d):
                L.append("    " + corr_words(d))
        L.append("  " + settle_note(s))
    elif err:
        L.append(f"Settlements not read: {err}")
    if progs:
        L.append("Programs ending:")
        L += ["  " + x for x in progs]
    L.append("Tests and re-checks:")
    L += [f"  {day_label(r['day']):10s} {date_words(r)}" for r in dates[:DATES_SHOWN]] or [
        "  none dated in these days" if not n7.get("dates_error") else f"  not read: {n7['dates_error']}"]
    if len(dates) > DATES_SHOWN:
        L.append(f"  +{len(dates) - DATES_SHOWN} more")
    return L


def html(n7: dict, brief: bool = False, muted: str = "#5f6368", line: str = "#e0e3e7",
         zebra: str = "#f6f8fa") -> str:
    """The block's HTML, without its title. `brief` (the size budgets' fold): a row
    a day with its largest group, no rows under it."""
    esc = _html.escape
    s, err, progs, dates = _parts(n7)
    sub = f'style="font-size:12px;color:{muted}"'
    P = []
    if s is not None:
        P.append(f'<div style="margin-bottom:6px"><b>{esc(settle_head(s))}.</b></div>')
        if s["days"]:
            P.append(f'<table cellpadding="4" cellspacing="0" style="width:100%;border-collapse:collapse;'
                     f'font-size:13px"><tr align="right" {sub}><td align="left">Settles by</td>'
                     f'<td>At risk</td><td style="white-space:nowrap">Worth now</td></tr>')
        for d in s["days"]:
            show, rest = split_rows(d)
            big = f'<div {sub}>mostly {esc(row_name(show[0], 48))}</div>' if brief and show else ""
            P.append(f'<tr align="right" valign="top" bgcolor="{zebra}" style="border-top:1px solid {line}">'
                     f'<td align="left"><b>{esc(day_label(d["day"]))}</b> <span {sub}>'
                     f'{_n(d["markets"], "market")}</span>{big}</td><td><b>{_usd(d["risk"])}</b></td>'
                     f'<td>{_usd(d["worth"])}</td></tr>')
            by = corr_words(d) if not brief or any(y.get("over") for y in d.get("corr") or []) else ""
            by = by and (f'<tr {sub}><td align="left" colspan="3" style="padding-left:14px">'
                         + esc(by).replace(OVER_CAP, f"<b>{OVER_CAP}</b>") + '</td></tr>')
            if brief:
                P.append(by)
                continue
            for r in show:
                P.append(f'<tr align="right" valign="top"><td align="left" style="padding-left:14px">'
                         f'{esc(row_name(r))}</td><td>{_usd(r["risk"])}</td><td>{_usd(r["worth"])}</td></tr>')
            if rest:
                P.append(f'<tr align="right" {sub}><td align="left" style="padding-left:14px">'
                         f'{_n(rest["events"], "more event")}</td><td>{_usd(rest["risk"])}</td>'
                         f'<td>{_usd(rest["worth"])}</td></tr>')
            P.append(by)
        if s["days"]:
            P.append('</table>')
        P.append(f'<div style="font-size:12px;color:{muted};margin:4px 0 0">{esc(settle_note(s))}</div>')
    elif err:
        P.append(f'<div>Settlements not read: {esc(str(err))}</div>')
    if progs:
        P.append('<div style="margin-top:10px"><b>Programs ending</b></div>')
        P += [f'<div style="font-size:13px;padding:1px 0">{esc(x)}</div>' for x in progs]
    P.append('<div style="margin-top:10px"><b>Tests and re-checks</b></div>')
    for r in dates[:DATES_SHOWN]:
        P.append(f'<div style="font-size:13px;padding:1px 0"><b>{esc(day_label(r["day"]))}</b> '
                 f'{esc(date_words(r))}</div>')
    if len(dates) > DATES_SHOWN:
        P.append(f'<div {sub}>+{len(dates) - DATES_SHOWN} more</div>')
    if not dates:
        P.append(f'<div {sub}>' + (f'Not read: {esc(str(n7["dates_error"]))}' if n7.get("dates_error")
                                   else "None dated in these days.") + '</div>')
    return "".join(P)
