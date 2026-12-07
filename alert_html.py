#!/usr/bin/env python3
"""Inline-styled HTML pieces for the IMM's alert emails (Jack 2026-12-07:
"format this email better", of the info-risk gate's Monday list and the
market-wave WAVE? / RELIGHT emails -- each was one plain-text wall).

Gmail keeps inline styles only, so every piece carries its own; the palette
and type are the newer IMM emails' (imm_saturday_tracker, send_join_wait_
report). A caller builds the cells' HTML itself (esc() what it did not
write) and hands page() the parts in order:

    page(headline("7 events held for your call", tone="amber"),
         tiles([("Held", "7", "amber"), ("Denied", "23", "muted")]),
         h("Held for your call", 7), table(head, rows, right={2, 3}),
         note("Checked 05:08Z ..."))

No network, no files: strings in, a string out.
"""
from __future__ import annotations

import html as _html
from typing import Iterable, Optional, Sequence

INK, MUTED, LINE, GOOD, BAD, AMBER, BAND, BLUE = ("#1f2328", "#59636e", "#d1d9e0", "#1a7f37", "#cf222e",
                                                  "#9a6700", "#f6f8fa", "#0969da")
TONE = {"ink": INK, "muted": MUTED, "good": GOOD, "bad": BAD, "amber": AMBER, "blue": BLUE}
FONT = "-apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
MONO = "Consolas, Menlo, monospace"

S_PAGE = f"font-family:{FONT};color:{INK};font-size:14px;line-height:1.45;max-width:780px"
S_H = f"margin:18px 0 6px 0;font-size:15px;color:{INK}"
S_P = "margin:0 0 10px 0;font-size:13px"
S_NOTE = f"margin:0 0 8px 0;color:{MUTED};font-size:12px"
S_TD = f"padding:5px 8px;border-top:1px solid {LINE};font-size:13px;vertical-align:top"
S_TH = (f"padding:5px 8px;border-bottom:2px solid {LINE};font-size:12px;color:{MUTED};font-weight:600;"
        f"text-align:left;white-space:nowrap")
S_SMALL = f"color:{MUTED};font-size:11px"


def esc(s) -> str:
    """Text as HTML (quotes too: it may land in an attribute)."""
    return _html.escape("" if s is None else str(s), quote=True)


def color(tone: str) -> str:
    return TONE.get(tone, tone or INK)


def page(*parts: str) -> str:
    """The whole email body: the parts in order, in one styled div."""
    return f'<div style="{S_PAGE}">' + "".join(p for p in parts if p) + "</div>"


def headline(text_html: str, tone: str = "ink", sub_html: str = "") -> str:
    """The one-line takeaway, a coloured bar at its left; `sub_html` a
    muted line under it."""
    return (f'<div style="margin:0 0 12px 0;padding:10px 12px;border-left:4px solid {color(tone)};'
            f'background:{BAND}"><div style="font-size:17px;font-weight:600">{text_html}</div>'
            + (f'<div style="margin-top:3px;{S_SMALL};font-size:12px">{sub_html}</div>' if sub_html else "")
            + "</div>")


def tiles(items: Iterable[Sequence]) -> str:
    """A row of count tiles: (label, value[, tone[, small]]) each."""
    cells = []
    for it in items:
        label, value = it[0], it[1]
        tone = it[2] if len(it) > 2 else "ink"
        small = it[3] if len(it) > 3 else ""
        cells.append(f'<td style="padding:8px 14px 8px 0;vertical-align:top">'
                     f'<div style="{S_SMALL};text-transform:uppercase;letter-spacing:.04em">{esc(label)}</div>'
                     f'<div style="font-size:20px;font-weight:600;color:{color(tone)}">{esc(value)}</div>'
                     + (f'<div style="{S_SMALL}">{esc(small)}</div>' if small else "") + "</td>")
    if not cells:
        return ""
    return ('<table role="presentation" style="border-collapse:collapse;margin:0 0 6px 0"><tr>'
            + "".join(cells) + "</tr></table>")


def h(text: str, count: Optional[int] = None, tone: str = "ink") -> str:
    """A section heading, its count in a muted pill."""
    pill_ = (f' <span style="font-size:12px;font-weight:600;color:{MUTED};background:{BAND};'
             f'border:1px solid {LINE};border-radius:10px;padding:0 7px">{count:,}</span>'
             if count is not None else "")
    return f'<h3 style="{S_H};color:{color(tone)}">{esc(text)}{pill_}</h3>'


def p(text_html: str) -> str:
    return f'<p style="{S_P}">{text_html}</p>'


def note(text_html: str) -> str:
    """Small muted text: how it was judged, what to do, the fine print."""
    return f'<p style="{S_NOTE}">{text_html}</p>'


def small(text_html: str) -> str:
    """A muted second line inside a cell."""
    return f'<div style="{S_SMALL}">{text_html}</div>'


def pill(text: str, tone: str = "muted") -> str:
    """A small coloured label (NEW, CHECK, ...)."""
    c = color(tone)
    return (f'<span style="font-size:10px;font-weight:700;color:{c};border:1px solid {c};border-radius:3px;'
            f'padding:0 4px;letter-spacing:.03em;white-space:nowrap">{esc(text)}</span>')


def code(text: str) -> str:
    return f'<code style="font-family:{MONO};font-size:12px;background:{BAND};padding:1px 4px">{esc(text)}</code>'


def money(v: float, per_day: bool = True) -> str:
    return f"${v:,.0f}" + ("/day" if per_day else "")


def table(head: Sequence[str], rows: Iterable[Sequence[str]], right: Iterable[int] = (),
          widths: Optional[dict] = None, nowrap: Iterable[int] = ()) -> str:
    """A table: `head` as text (escaped here), `rows` as cell HTML (the
    caller escapes); columns in `right` right-aligned, `widths` {i: css},
    columns in `nowrap` kept on one line (dates, money)."""
    right, widths, nowrap = set(right), widths or {}, set(nowrap)

    def style(i, base):
        s = base + (";text-align:right" if i in right else "") + (";white-space:nowrap" if i in nowrap else "")
        return s + (f";width:{widths[i]}" if i in widths else "")
    out = ['<table style="border-collapse:collapse;margin:2px 0 12px 0;width:100%">', "<tr>"]
    out += [f'<th style="{style(i, S_TH)}">{esc(c)}</th>' for i, c in enumerate(head)]
    out.append("</tr>")
    n = 0
    for r in rows:
        bg = f";background:{BAND}" if n % 2 else ""
        out.append("<tr>" + "".join(f'<td style="{style(i, S_TD)}{bg}">{c}</td>' for i, c in enumerate(r))
                   + "</tr>")
        n += 1
    out.append("</table>")
    return "".join(out) if n else ""


def chips(items: Iterable[str], sep: str = " · ") -> str:
    """Series (cell HTML each) run together in one wrapped line."""
    return sep.join(items)
