#!/usr/bin/env python3
"""Rewards paid against modelled, one block for the two morning emails (Jack
2026-12-28, "Build all", of: "Both: show rewards paid against modelled. Actual
payments have arrived daily since 12/26, so compare them by finished program
period").

The figures are the `recent` block of reward_calibration.json, which
imm_reward_recon.py writes at 07:50 ET: the last 28 days of Kalshi's credits on
the events the bot quoted, beside what the bot's estimate says the program
periods they paid were worth, after the payout minimum. Nothing here reads a file
or calls Kalshi: the callers hand the block in. imm_review.py has it in the
evidence (section 1), so send_imm_review.py prints it from there;
send_portfolio_digest.py reads the file.

BY FINISHED PERIOD. Kalshi pays a period the morning after it ends, so the credits
of one morning stand beside the periods that ended the day before (`by_day`, by
credit date). Measured 2026-12-28 on the 28 days to 12/28: $49,156 paid of $48,129
modelled, 102%. Single days ran 81% to 124%, because some events pay a morning or
more early or late; any 7 days in a row ran 100% to 105%. So the days print in
dollars, and only the totals get a percentage.
"""
from __future__ import annotations

import html as _html
from datetime import date, timedelta
from typing import List, Optional, Tuple

from imm_next7 import day_label

DAYS_SHOWN = 7
GAPS_SHOWN = 3
# A series is named beside the paid / modelled total when the two are this far
# apart: $20 over the 28 days, and 5% of its estimate.
GAP_USD, GAP_FRAC = 20.0, 0.05


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _usd(v) -> str:
    return f"${_f(v):,.0f}"


def _diff(paid: float, est: float) -> str:
    """'+$61', '-$104', '$0'."""
    d = round(paid) - round(est)             # of the two figures as printed
    return f"{'-' if d < 0 else '+' if d else ''}${abs(d):,}"


def gaps(recent: dict) -> Tuple[List[tuple], List[tuple]]:
    """(series paid less than modelled, series paid more), widest first, each
    (series, paid, est)."""
    rows = [(k, _f(v.get("paid")), _f(v.get("est"))) for k, v in (recent.get("series") or {}).items()]
    far = [r for r in rows if abs(r[1] - r[2]) >= max(GAP_USD, GAP_FRAC * r[2])]
    return (sorted((r for r in far if r[1] < r[2]), key=lambda r: r[1] - r[2]),
            sorted((r for r in far if r[1] > r[2]), key=lambda r: r[2] - r[1]))


def ended(credit_day: str) -> str:
    """The day the periods paid on `credit_day` ended."""
    return (date.fromisoformat(credit_day) - timedelta(days=1)).isoformat()


def day_rows(recent: dict) -> List[tuple]:
    """[(day ended, paid, est)], newest first; [] from a file older than by_day."""
    return [(ended(d), _f(v.get("paid")), _f(v.get("est")))
            for d, v in sorted((recent.get("by_day") or {}).items(), reverse=True)]


def spread(rows: List[tuple], n: int = DAYS_SHOWN) -> Optional[Tuple[float, float]]:
    """(lowest, highest) paid / modelled over any n days in a row."""
    out = []
    for i in range(len(rows) - n + 1):
        est = sum(r[2] for r in rows[i:i + n])
        if est > 0.01:
            out.append(sum(r[1] for r in rows[i:i + n]) / est)
    return (min(out), max(out)) if len(out) > 1 else None


def problem(recent) -> str:
    """Why there is nothing to compare, or ''."""
    return "" if (recent or {}).get("ratio") else ("no paid-against-modelled figures in "
                                                   "reward_calibration.json (written 07:50 ET)")


def head(r: dict) -> str:
    return (f"Kalshi paid {_usd(r['paid'])} for the program periods that ended {day_label(ended(r['from']))} to "
            f"{day_label(ended(r['to']))}; the model had {_usd(r['est'])}: paid {r['ratio']:.0%} of modelled")


def week(rows: List[tuple]) -> Optional[tuple]:
    """(label, paid, est) of the days shown."""
    rows = rows[:DAYS_SHOWN]
    return (f"{len(rows)} days", sum(r[1] for r in rows), sum(r[2] for r in rows)) if rows else None


def _pct(paid: float, est: float) -> str:
    return f"{paid / est:.0%}" if est > 0.01 else "n/a"


def gap_lines(r: dict) -> List[str]:
    out = []
    for rows, lab in zip(gaps(r), ("less", "more")):
        if rows:
            more = f", and {len(rows) - GAPS_SHOWN} more" if len(rows) > GAPS_SHOWN else ""
            out.append(f"Paid {lab} than modelled over the {r['days']} days: "
                       + ", ".join(f"{k} {_usd(p)} against {_usd(e)}" for k, p, e in rows[:GAPS_SHOWN]) + more + ".")
    return out


def note(r: dict, today: str) -> str:
    """What the figures are, and how far they reach on `today` (ET)."""
    late = (date.fromisoformat(today) - date.fromisoformat(r["to"])).days
    out = f"Credits through {day_label(r['to'])}" + (f", {late} days back" if late > 1 else "") + "."
    sp = spread(day_rows(r))
    if sp:
        out += (f" Some events pay a morning or more early or late, so read the totals: any {DAYS_SHOWN} days in a row "
                f"came to {sp[0]:.0%} to {sp[1]:.0%}.")
    return out + (" Modelled is the bot's own estimate after Kalshi's payout minimum. Paid is the whole account's "
                  "credits on the events the bot quoted, so hand quotes there are in it.")


def text(recent, today: str) -> List[str]:
    """The block's lines, without its title."""
    why = problem(recent)
    if why:
        return [f"Not read: {why}."]
    rows = day_rows(recent)
    L = [head(recent) + "."]
    for d, p, e in rows[:DAYS_SHOWN]:
        L.append(f"  ended {day_label(d):10s} paid {_usd(p):>8s}  modelled {_usd(e):>8s}  {_diff(p, e):>8s}")
    w = week(rows)
    if w:
        L.append(f"  {w[0]:16s} paid {_usd(w[1]):>8s}  modelled {_usd(w[2]):>8s}  {_diff(w[1], w[2]):>8s}  "
                 f"({_pct(w[1], w[2])})")
    return L + ["  " + x for x in gap_lines(recent)] + ["  " + note(recent, today)]


def html(recent, today: str, brief: bool = False, muted: str = "#5f6368", line: str = "#e0e3e7") -> str:
    """The block's HTML, without its title. `brief` (the size budgets' fold): the
    totals and the note, no rows by day and no series."""
    esc = _html.escape
    why = problem(recent)
    if why:
        return f'<div style="color:{muted}">Not read: {esc(why)}.</div>'
    rows = day_rows(recent)
    w = week(rows)
    P = [f'<div style="margin-bottom:6px"><b>{esc(head(recent))}.</b></div>']
    if w and brief:
        P.append(f'<div>The last {w[0]}: {_usd(w[1])} paid of {_usd(w[2])} modelled, {_pct(w[1], w[2])}.</div>')
    elif w:
        P.append(f'<table cellpadding="4" cellspacing="0" style="width:100%;border-collapse:collapse;font-size:13px">'
                 f'<tr align="right" style="font-size:12px;color:{muted}"><td align="left">Periods that ended</td>'
                 f'<td>Paid</td><td>Modelled</td><td>Difference</td></tr>')
        for d, p, e in rows[:DAYS_SHOWN]:
            P.append(f'<tr align="right" style="border-top:1px solid {line}"><td align="left">{day_label(d)}</td>'
                     f'<td>{_usd(p)}</td><td>{_usd(e)}</td><td>{_diff(p, e)}</td></tr>')
        for lab, p, e in (w, (f"{recent['days']} days", _f(recent["paid"]), _f(recent["est"]))):
            P.append(f'<tr align="right" style="border-top:1px solid {line};font-weight:700"><td align="left">{lab}</td>'
                     f'<td>{_usd(p)}</td><td>{_usd(e)}</td><td>{_diff(p, e)} ({_pct(p, e)})</td></tr>')
        P.append('</table>')
    if not brief:
        P += [f'<div style="margin-top:6px;font-size:13px">{esc(x)}</div>' for x in gap_lines(recent)]
    P.append(f'<div style="font-size:12px;color:{muted};margin:4px 0 0">{esc(note(recent, today))}</div>')
    return "".join(P)
