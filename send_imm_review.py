#!/usr/bin/env python3
r"""send_imm_review.py -- email the IMM daily review (Jack 2026-11-25: "... and
suggests fixes to me in a morning email"; "make the email way clearer and easier
to read"; then "make the email comprehensive, but just make it easy to read and
legible").

    python send_imm_review.py --day D                  # build + send; once a day (marker)
    python send_imm_review.py --day D --dry            # write email.html only, send nothing
    python send_imm_review.py --day D --test           # send with [TEST] in the subject, no marker
    python send_imm_review.py --day D --fallback --reason "why"
                                                       # numbers-only email: the analysis did not run

THE EMAIL carries the whole review, laid out to be read on a phone:
  1. the day's net in one big number, rewards / trading / the 7-day average, and
     the verdict;
  1b. WAITING ON YOU: one list of everything that needs Jack, sorted by deadline,
     then dollars; the subject counts the same rows (2026-12-28);
  2. TODAY'S DECISIONS: up to three cards (headline, the full reasoning from
     review.md's "Decisions for you", worth, the exact text that approves it);
  3. THE FULL REVIEW: every other section of the model's review.md, each in its own
     card, rendered for reading -- short paragraphs, real tables, bullets, gains in
     green and losses in red, ledger ids as small tags (nothing is cut). Its opening
     paragraph heads "What happened";
  4. EVERYTHING FOUND TODAY: one row per finding, so nothing is missed;
  5. THE NUMBERS from evidence.json (day / 7d / 30d, best and worst families, the
     rewards Kalshi paid against modelled, the edge watch) and the green / amber /
     red health checks.
The numbers in 1 and 5 come from evidence.json, never from the model. The
evidence pack rides along as an attachment for deep dives.

THE BUDGET (2026-12-07; the review's emails of 12/05 and 12/06 were 112-113 KB of
HTML, past where Gmail clips a message). The body may be at most EMAIL_BUDGET
bytes of UTF-8 HTML; a page over it folds parts in a fixed order (FOLD ORDER,
below) until it fits, and every folded part rides along whole in a second
attachment, IMM-review-full-<D>.html (the page before any fold). A line under
the verdict names what was folded. Never folded: the header and verdict, the
flags, the decision cards and every "do R-..." line, the cheap-side series for
an OK, and the "Waiting on you" list.

Reads run-logs/incentive-mm/daily_review/<D>/: evidence.json, evidence.md,
findings.json, review.md, ids.json, ingested.json, and the ledger. Writes
<D>/email.html and, once sent, <D>/sent.marker.

Mail goes through the ALERT_EMAIL_* account send_alert_email.py uses, to
IMM_REVIEW_TO, else ALERT_EMAIL_TO, else the sender; each is read from the
environment first, then from HKCU\Environment.
"""
from __future__ import annotations

import argparse
import html as _html
import json
import os
import re
import smtplib
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import imm_next7  # noqa: E402
import imm_rewards_paid  # noqa: E402
import imm_review as rv  # noqa: E402
import md_report_email as mdr  # noqa: E402

try:
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.stderr.reconfigure(errors="backslashreplace")
except Exception:
    pass

SEND_TRIES = 4
SEND_WAIT = 90
MAX_DECISIONS = 3
WAITLIST = os.environ.get("IMM_REVIEW_WAITLIST", "1") != "0"   # 0 = no list: each block names its own waiting items
PAID = os.environ.get("IMM_REVIEW_PAID", "1") != "0"           # 0 = no "Rewards paid against modelled"
ONCE = os.environ.get("IMM_REVIEW_ONCE", "1") != "0"           # 0 = the repeats are back (EVERYTHING ONCE, below)

# palette and type (inline styles: Gmail keeps those)
FONT = "-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
MONO = "Consolas,Menlo,monospace"
INK, MUTED, LINE, PAGE, CARD, ZEBRA = "#1f2328", "#5f6368", "#e3e6ea", "#f4f5f7", "#ffffff", "#f8f9fa"
GREEN, RED, AMBER, BLUE = "#137333", "#c5221f", "#b06000", "#1a56db"
SEV_STYLE = {"P0": ("#fce8e6", RED), "P1": ("#fce8e6", RED),
             "P2": ("#fef3e0", AMBER), "P3": ("#eef0f2", MUTED)}
DOT = {"green": GREEN, "amber": AMBER, "red": RED, "gray": "#9aa0a6"}
S_P = "margin:0 0 10px;line-height:1.55"
S_LIST = "margin:0 0 10px;padding-left:20px;line-height:1.5"
S_LI = "margin:0 0 6px"
S_H3 = "margin:14px 0 6px;font-size:15px;font-weight:700"
S_CODE = (f"font-family:{MONO};font-size:13px;background:#f1f3f4;border-radius:4px;"
          f"padding:0 4px;white-space:nowrap")
S_TH = f"padding:6px 8px;border-bottom:2px solid {LINE};font-size:12px;color:{MUTED};font-weight:600"
S_TD = f"padding:6px 8px;border-top:1px solid {LINE};font-size:14px;vertical-align:top"


def setting(name: str) -> str:
    v = os.environ.get(name, "")
    if v:
        return v
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, name)[0] or "")
    except Exception:
        return ""


def day_dir(day: date) -> str:
    return os.path.join(rv.REVIEW_DIR, day.isoformat())


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def esc(s) -> str:
    return _html.escape(str(s if s is not None else ""), quote=True)


def substitute_ids(md: str, ids: dict) -> str:
    """[[fp:<fingerprint>]] -> the ledger id (or nothing when it was never ingested)."""
    def rep(m):
        fp = rv._slug(m.group(1))
        return ids.get(fp) or ids.get(m.group(1)) or ""
    return re.sub(r"\[\[fp:([^\]]+)\]\]", rep, md)


def _dow(day: date) -> str:
    return day.strftime("%a ") + f"{day.month}/{day.day}"


def money(x, signed: bool = True) -> str:
    """$ rounded to whole dollars: +$415, -$461, $875."""
    v = rv._f(x)
    s = "${:,.0f}".format(abs(v))
    return (("-" if v < 0 else "+") + s) if signed else s


def _short(text, n: int) -> str:
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    t = re.sub(r"\[\[fp:[^\]]+\]\]", "", t)
    if len(t) <= n:
        return t
    cut = t[:n].rsplit(" ", 1)[0].rstrip(",;:-")
    return cut + "..."


def _first_sentence(text, n: int) -> str:
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    m = re.match(r"(.+?[.!?])(\s|$)", t)
    return _short(m.group(1) if m else t, n)


def email_fields(f: dict) -> dict:
    """The four short phrases a decision card shows. The skill writes them in the
    finding's "email" block; older findings fall back to shortened fields."""
    e = f.get("email") if isinstance(f.get("email"), dict) else {}
    imp = f.get("impact") if isinstance(f.get("impact"), dict) else {}
    plan = f.get("plan") if isinstance(f.get("plan"), dict) else {}
    value = e.get("value") or ""
    if not value and imp.get("usd_day") not in (None, "", 0, 0.0):
        value = f"~{money(imp.get('usd_day'), False)}/day ({imp.get('basis') or 'modelled'})"
    return {"headline": _short(e.get("headline") or f.get("title"), 90),
            "why": _short(e.get("why") or _first_sentence(f.get("summary"), 230), 240),
            "fix": _short(e.get("fix") or _first_sentence(plan.get("change"), 170), 180),
            "value": _short(value, 60)}


# ---------------------------------------------------------------------------
# Markdown -> legible, inline-styled HTML
# ---------------------------------------------------------------------------

_RID = re.compile(r"\bR-\d{6}-\d{2}\b")
_MONEY = re.compile(r"(?<![\w$~])([+-])\$([\d,]+(?:\.\d+)?)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITAL = re.compile(r"(?<![*\w])\*(?![\s*])(.+?)(?<![\s*])\*(?![*\w])")
_LIST = re.compile(r"^(\s*)([-*+]|\d{1,3}[.)])\s+(.*)$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_RULE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")


def id_chip(rid: str) -> str:
    return (f'<span style="font-size:12px;color:{MUTED};background:#eef0f2;border-radius:8px;'
            f'padding:0 6px;white-space:nowrap">{rid}</span>')


def inline(text: str) -> str:
    """One line's inline Markdown: `code`, **bold** (which may wrap code),
    *italics*, signed dollars coloured, ledger ids as tags. Everything else
    escaped. Code spans are set aside first so nothing inside them is styled."""
    codes: List[str] = []

    def stash(m):
        codes.append(m.group(1))
        return f"\x00{len(codes) - 1}\x00"
    s = esc(re.sub(r"`([^`]+)`", stash, text))
    s = _BOLD.sub(r"<b>\1</b>", s)
    s = _ITAL.sub(r"<i>\1</i>", s)
    s = _MONEY.sub(lambda m: f'<span style="color:{GREEN if m.group(1) == "+" else RED};'
                             f'white-space:nowrap">{m.group(1)}${m.group(2)}</span>', s)
    s = _RID.sub(lambda m: id_chip(m.group(0)), s)
    return re.sub(r"\x00(\d+)\x00",
                  lambda m: f'<code style="{S_CODE}">{esc(codes[int(m.group(1))])}</code>', s)


def _cells(line: str) -> List[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", s)]


def _table_html(head: List[str], aligns: List[str], rows: List[List[str]]) -> str:
    def al(i):
        return aligns[i] if i < len(aligns) else "left"
    h = "".join(f'<th style="{S_TH};text-align:{al(i)}">{inline(c)}</th>' for i, c in enumerate(head))
    body = []
    for n, r in enumerate(rows):
        bg = f"background:{ZEBRA};" if n % 2 else ""
        body.append("<tr>" + "".join(f'<td style="{S_TD};{bg}text-align:{al(i)}">{inline(c)}</td>'
                                     for i, c in enumerate(r)) + "</tr>")
    return (f'<div style="overflow-x:auto;margin:0 0 12px"><table style="width:100%;border-collapse:collapse">'
            f'<tr>{h}</tr>{"".join(body)}</table></div>')


def _indent(line: str) -> int:
    return len(line.replace("\t", "    ")) - len(line.replace("\t", "    ").lstrip(" "))


def _dedent(lines: List[str]) -> List[str]:
    ind = min((_indent(l) for l in lines if l.strip()), default=0)
    return [l.replace("\t", "    ")[ind:] if l.strip() else "" for l in lines]


def _parse_list(lines: List[str], i: int) -> Tuple[str, int]:
    """A list starting at lines[i] -> (html, index after it). Each item owns the
    lines indented under it -- nested lists, tables, paragraphs -- rendered by
    md_html, so a table inside an item stays inside it. A numbered list keeps
    its numbers (start=)."""
    m = _LIST.match(lines[i])
    base = _indent(lines[i])
    ordered = m.group(2)[0].isdigit()
    start = int(re.match(r"\d+", m.group(2)).group(0)) if ordered else 1
    items: List[list] = []
    j = i
    while j < len(lines):
        l = lines[j]
        lm = _LIST.match(l)
        if lm and _indent(l) == base:
            if lm.group(2)[0].isdigit() != ordered:
                break                                   # bullets after numbers (or back): a new list
            items.append([lm.group(3), []])
            j += 1
            continue
        if not l.strip():
            k = j + 1
            while k < len(lines) and not lines[k].strip():
                k += 1
            if k < len(lines):
                nm = _LIST.match(lines[k])
                if _indent(lines[k]) > base or (nm and _indent(lines[k]) == base
                                                and nm.group(2)[0].isdigit() == ordered):
                    items[-1][1].append("")
                    j += 1
                    continue
            break
        if _indent(l) > base and items:
            items[-1][1].append(l)
            j += 1
            continue
        break
    tag = "ol" if ordered else "ul"
    attr = f' start="{start}"' if ordered and start != 1 else ""
    out = [f'<{tag}{attr} style="{S_LIST}">']
    for first, sub in items:
        body = md_html("\n".join(_dedent(sub))) if any(x.strip() for x in sub) else ""
        out.append(f'<li style="{S_LI}">{inline(first)}{body}</li>')
    out.append(f"</{tag}>")
    return "".join(out), j


def md_html(md: str) -> str:
    """Markdown (headings, paragraphs, bullet and numbered lists with nesting,
    pipe tables, fenced code, rules) -> HTML with inline styles."""
    lines = md.replace("\r\n", "\n").split("\n")
    html, para, i = [], [], 0

    def flush():
        if para:
            html.append(f'<p style="{S_P}">{inline(" ".join(l.strip() for l in para))}</p>')
            para.clear()

    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if not s:
            flush()
            i += 1
            continue
        if s.startswith("```"):
            flush()
            j, code = i + 1, []
            while j < len(lines) and not lines[j].strip().startswith("```"):
                code.append(lines[j])
                j += 1
            html.append(f'<pre style="font-family:{MONO};font-size:12px;background:#f6f8fa;padding:8px;'
                        f'border-radius:6px;white-space:pre-wrap;margin:0 0 10px">{esc(chr(10).join(code))}</pre>')
            i = j + 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*?)\s*#*$", s)
        if m:
            flush()
            html.append(f'<div style="{S_H3}">{inline(m.group(2))}</div>')
            i += 1
            continue
        if s.startswith("|") and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]):
            flush()
            head = _cells(s)
            aligns = []
            for c in _cells(lines[i + 1]):
                aligns.append("right" if c.endswith(":") and not c.startswith(":")
                              else "center" if c.startswith(":") and c.endswith(":") else "left")
            rows, j = [], i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                rows.append(_cells(lines[j]))
                j += 1
            html.append(_table_html(head, aligns, rows))
            i = j
            continue
        if _RULE.match(s):
            flush()
            html.append(f'<div style="border-top:1px solid {LINE};margin:12px 0"></div>')
            i += 1
            continue
        if _LIST.match(line):
            flush()
            block, i = _parse_list(lines, i)
            html.append(block)
            continue
        para.append(line)
        i += 1
    flush()
    return "".join(html)


def split_review(md: str) -> Tuple[str, str, List[Tuple[str, str]]]:
    """(title, intro, [(section heading, body)]) of a review.md."""
    title, intro, sections, cur = "", [], [], None
    for line in md.replace("\r\n", "\n").split("\n"):
        if line.startswith("# ") and not title and cur is None and not any(x.strip() for x in intro):
            title = line[2:].strip()
            continue
        if line.startswith("## "):
            cur = [line[3:].strip(), []]
            sections.append(cur)
            continue
        (cur[1] if cur is not None else intro).append(line)
    return title, "\n".join(intro).strip(), [(h, "\n".join(b).strip()) for h, b in sections]


# ---------------------------------------------------------------------------
# EVERYTHING ONCE (Jack 2026-12-28, "Build all": "cut repeats and label profit").
# Before it the verdict printed three times (a hidden preview line, the line under
# the big number, the opening paragraph) and every decision twice (its card, then
# "Decisions in detail"); the toxic-fill A/Bs' results came in this email and in
# the 7:05 portfolio digest; and "Profit to date" named neither its day nor its
# source. Now the opening paragraph heads "What happened", a decision's reasoning
# sits in its card, the A/B rows point to the digest and the profit line says what
# it is. An item no card took stays under "Decisions in detail".
# IMM_REVIEW_ONCE=0 = the old page.
# ---------------------------------------------------------------------------
DECISIONS_HEAD = "decisions for you"
OPENING_HEAD = "what happened"
DIGEST_TESTS = ("tox-pause", "tox-halve")      # the digest's Live A/B tests block prints their results
_ITEM = re.compile(r"^\d{1,3}[.)]\s+(.*)$")
_APPROVE = re.compile(r'\s*Text "do R-\d{6}-\d{2}" to approve\.')     # the card has its own approve line


def _item_end(lines: List[str], at: int) -> int:
    """Where the numbered item at lines[at] ends: at the next one, or at a paragraph
    of the section's own after a blank line."""
    for j in range(at + 1, len(lines)):
        l = lines[j]
        if _ITEM.match(l) or (l.strip() and not _indent(l) and not lines[j - 1].strip()
                              and not _LIST.match(l) and not l.startswith("|")):
            return j
    return len(lines)


def _item_detail(lines: List[str]) -> str:
    """One item's reasoning for its card: without the bold headline and the closing
    'Text "do R-..." to approve.', which the card prints itself."""
    head = _ITEM.match(lines[0]).group(1).strip()
    lead = re.sub(r"^\*\*.+?\*\*[.:]?\s*", "", head) if head.startswith("**") else _RID.sub("", head)
    body = "\n".join(([lead.strip(), ""] if lead.strip() else []) + _dedent(lines[1:]))
    return _APPROVE.sub("", body).strip()


def split_decisions(body: str, cards: List[dict]) -> Tuple[Dict[str, str], str]:
    """({ledger id: that card's reasoning}, what no card took) of the "Decisions for
    you" section, matched on the ledger id in an item's first line."""
    lines = body.split("\n")
    want = {r["id"] for r in cards if r["id"]}
    took, left, i = {}, [], 0
    while i < len(lines):
        if not _ITEM.match(lines[i]):
            left.append(lines[i])
            i += 1
            continue
        end = _item_end(lines, i)
        rid = next(iter(_RID.findall(lines[i])), "")
        detail = _item_detail(lines[i:end]) if rid in want and rid not in took else ""
        if detail:
            took[rid] = detail
        else:
            left += lines[i:end]
        i = end
    return took, "\n".join(left).strip()


def once_layout(sections: List[Tuple[str, str]], cards: List[dict]) -> Tuple[Dict[str, str], list, str]:
    """(each card's reasoning, the sections without it, the section the opening heads)."""
    took: Dict[str, str] = {}
    out, opening = [], ""
    for h, b in sections:
        if _section_key(h) == DECISIONS_HEAD and not took:
            took, b = split_decisions(b, cards)
        if not opening and _section_key(h).startswith(OPENING_HEAD) and b.strip():
            opening = h
        out.append((h, b))
    return took, out, opening


def card_parts(ctx: dict, r: dict) -> Tuple[str, str, str]:
    """(why, reasoning, fix) as a decision card prints them: the short why and fix
    stand in for a part the reasoning lacks, and for all of it once the budget
    folded it."""
    detail = "" if ctx.get("fold_decisions") else r.get("detail") or ""
    return ("" if "**What is wrong" in detail else r["why"], detail,
            "" if "**The fix" in detail else r["fix"])


def with_opening(ctx: dict, head: str, body: str) -> str:
    """A section's body, under the write-up's opening paragraph where it goes."""
    return f"{ctx['intro']}\n\n{body}" if ctx.get("intro") and head == ctx.get("opening_in") else body


def review_text(ctx: dict) -> str:
    """review.md for the text part: whole, less what the cards above already print."""
    if not ctx.get("once"):
        return ctx["review"]
    out = [ctx["intro"]] if ctx["intro"] and not ctx.get("opening_in") else []
    rest = iter(ctx["sections"])
    for h, b in split_review(ctx["review"])[2]:
        if not _is_ns_section(h):
            h, b = next(rest)
            b = with_opening(ctx, h, b)
        if b.strip():
            out.append(f"## {section_title(ctx, h)}\n\n{b}")
    return "\n\n".join(out)


# ---------------------------------------------------------------------------
# context
# ---------------------------------------------------------------------------

def load_ctx(day: date) -> dict:
    dd = day_dir(day)
    ev = rv._load_json(os.path.join(dd, "evidence.json"), {}) or {"day": day.isoformat()}
    findings = rv._load_json(os.path.join(dd, "findings.json"), {}) or {}
    ids = rv._load_json(os.path.join(dd, "ids.json"), {}) or {}
    ing = rv._load_json(os.path.join(dd, "ingested.json"), {}) or {}
    created = set(ing.get("created") or [])
    try:
        ledger = rv.ledger_state()
    except Exception:
        ledger = {}
    rows = []
    # findings, then the day's answers to "what else should this review be
    # doing to compound?" (findings.json "compound", Jack 2026-11-26): those get
    # their own block under the decision cards, never one of the 3 cards
    raws = [(f, False) for f in findings.get("findings") or [] if isinstance(f, dict)]
    raws += [(rv._clean_compound(c), True) for c in findings.get("compound") or [] if isinstance(c, dict)]
    # the day's farming ideas (findings.json "ideas", Jack 2026-11-27; "farming" since 2026-12-10): their
    # own block too, under the decision cards
    raws += [(rv._clean_idea(c), False) for c in findings.get("ideas") or [] if isinstance(c, dict)]
    # the day's steps toward the north star (findings.json "northstar", Jack
    # 2026-12-06): their own block at the top, under the flags
    raws += [(rv._clean_northstar(c), False) for c in findings.get("northstar") or [] if isinstance(c, dict)]
    # each plan against the code (imm_review.plan_checks, 11/30): a check the
    # run left unanswered shows on its card, so a plan that would not work as
    # written never reaches Jack looking ready to approve
    checks: Dict[str, List[str]] = defaultdict(list)
    try:
        for c in rv.plan_checks(findings):
            checks[c["fingerprint"]].append(c["msg"])
    except Exception as e:      # noqa: BLE001 -- never fail the email over it
        print(f"plan checks failed: {type(e).__name__}: {e}")
    for f, comp in raws:
        fp = rv._slug(f.get("fingerprint") or "")
        iid = ids.get(fp) or (f.get("ledger_id") if f.get("ledger_id") in ledger else None) or ""
        sev = str(f.get("severity") or "P3").upper()
        it = ledger.get(iid) or {}
        rows.append({"id": iid, "fp": fp, "sev": sev if sev in SEV_STYLE else "P3",
                     "decision": bool(f.get("decision_needed")), "new": iid in created or not iid,
                     "seen": len(it.get("seen_days") or []), "status": it.get("status") or "",
                     "usd": abs(rv._f((f.get("impact") or {}).get("usd_day")))
                     if isinstance(f.get("impact"), dict) else 0.0,
                     "compound": comp, "idea": bool(f.get("idea")),
                     "northstar": bool(f.get("northstar")), "workstream": str(f.get("workstream") or ""),
                     "self_apply": f.get("self_apply") if comp else None,
                     "applied": _short(f.get("applied") or "", 160) if comp else "",
                     "checks": checks.get(fp, []),
                     **email_fields(f)})
    order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    rows.sort(key=lambda r: (order[r["sev"]], -r["usd"]))
    waitlist = None                 # None = the list is off or failed: the layout before 2026-12-28
    if WAITLIST:
        try:
            waitlist = wait_rows(day, ledger, rows, findings, ev)
        except Exception as e:      # noqa: BLE001 -- never fail the email over it
            print(f"waiting list failed, the old lines stand in: {type(e).__name__}: {e}")
    listed = waitlist is not None
    goal = None                     # the gap to the milestone in dollars, read again now the day's steps are filed
    if rv.goal_on():
        try:
            goal = {**rv.goal_gap(day, ev.get("northstar") or {}, ledger), "today": rv.goal_today(findings, ids)}
        except Exception as e:      # noqa: BLE001 -- never fail the email over it
            print(f"the gap in dollars failed: {type(e).__name__}: {e}")
    decisions = [r for r in rows if r["decision"] and not r["compound"] and not r["idea"]
                 and not r["northstar"] and r["status"] not in rv.TERMINAL
                 and not (listed and answered(day, ledger.get(r["id"])))][:MAX_DECISIONS]
    compound = [r for r in rows if r["compound"]]
    ideas = [r for r in rows if r["idea"]]
    northstar = [r for r in rows if r["northstar"]]
    today_ids = {r["id"] for r in rows}
    waiting = []
    for iid, it in sorted(ledger.items()):
        if it.get("compound") or it.get("kind") in ("idea", "northstar"):
            continue          # the compound, ideas and north-star blocks list their own backlogs
        if it.get("status") == "proposed" and iid not in today_ids and (it.get("first_seen") or "") < day.isoformat():
            age = (day - date.fromisoformat(it["first_seen"])).days if it.get("first_seen") else 0
            head = (it.get("email") or {}).get("headline") if isinstance(it.get("email"), dict) else None
            waiting.append({"id": iid, "headline": _short(head or it.get("title"), 80), "age": age})
    # [[fp:...]] for an item from an earlier day resolves through the ledger, not
    # only today's ids.json (the 11/26 test run's lesson: those tags rendered empty)
    fp_ids = {it.get("fingerprint"): iid for iid, it in sorted(ledger.items()) if it.get("fingerprint")}
    review_md = substitute_ids(_read(os.path.join(dd, "review.md")), {**fp_ids, **ids}).strip()
    title, intro, sections = split_review(review_md)
    # review.md's "## The north star" reads inside the north-star block at the top, not with the rest
    ns_section = "\n\n".join(b for h, b in sections if _is_ns_section(h) and b.strip())
    sections = [(h, b) for h, b in sections if not _is_ns_section(h)]
    once, opening_in = False, ""
    if ONCE:
        try:
            took, sections, opening_in = once_layout(sections, decisions)
            for r in decisions:
                r["detail"] = took.get(r["id"], "")
            once = True
        except Exception as e:      # noqa: BLE001 -- never fail the email over it
            print(f"the once-only layout failed, the old one stands in: {type(e).__name__}: {e}")
    backlog = [{"id": iid, "headline": _short(((it.get("email") or {}).get("headline") if isinstance(
                    it.get("email"), dict) else None) or it.get("title"), 80),
                "age": (day - date.fromisoformat(it["first_seen"])).days if it.get("first_seen") else 0}
               for iid, it in sorted(ledger.items())
               if it.get("compound") and it.get("status") == "proposed" and iid not in today_ids]
    idea_backlog = [{"id": iid, "headline": _short(((it.get("email") or {}).get("headline") if isinstance(
                        it.get("email"), dict) else None) or it.get("title"), 80),
                     "age": (day - date.fromisoformat(it["first_seen"])).days if it.get("first_seen") else 0}
                    for iid, it in sorted(ledger.items())
                    if it.get("kind") == "idea" and it.get("status") == "proposed" and iid not in today_ids]
    ns_backlog = [{"id": iid, "headline": _short(((it.get("email") or {}).get("headline") if isinstance(
                      it.get("email"), dict) else None) or it.get("title"), 80),
                   "age": (day - date.fromisoformat(it["first_seen"])).days if it.get("first_seen") else 0}
                  for iid, it in sorted(ledger.items())
                  if it.get("kind") == "northstar" and iid not in today_ids
                  and it.get("status") in (("approved",) if listed else ("proposed", "approved"))]
    if listed:                      # each of them is a row of the list
        waiting, backlog, idea_backlog = [], [], []
    return {"day": day, "ev": ev, "findings": findings, "rows": rows, "decisions": decisions,
            "northstar": northstar, "northstar_backlog": ns_backlog[:8], "ns_section": ns_section, "goal": goal,
            "compound": compound, "compound_backlog": backlog[:6], "change_rows": change_rows(day, ev),
            # every idea, today's and the ones still waiting: no cap since 2026-11-30 (Jack:
            # "yes the review email should allow unlimited ideas")
            "ideas": ideas, "idea_backlog": idea_backlog,
            "waiting": waiting[:8], "waitlist": waitlist, "review": review_md, "title": title, "intro": intro,
            "sections": sections, "once": once, "opening_in": opening_in,
            "open": sum(1 for it in ledger.values() if it.get("status") not in rv.TERMINAL),
            "verdict": _short(findings.get("verdict") or findings.get("headline") or title or "", 300)}


# ---------------------------------------------------------------------------
# WAITING ON YOU (Jack 2026-12-28: "one 'waiting on you' list at the top. Sort by
# deadline, then dollars, and match the subject count"). Before it, what waited on
# Jack sat in six places: the cards, three "Earlier ... still waiting" lines, the
# cheap-side block and a block near the bottom; the subject counted only the cards.
# A row is an item the ledger holds as proposed, a finding of today that needs a
# decision, a cheap-side series, or a to-do only Jack can do (findings.json
# "waiting"). A deadline is one the review wrote (decide_by) or a cheap-side
# program's end; a recheck day is not a deadline. IMM_REVIEW_WAITLIST=0 = off.
# ---------------------------------------------------------------------------

_SEV_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}


def answered(day: date, it: Optional[dict]) -> bool:
    """True once an item needs nothing more from Jack: decided, or shipped after
    the review's day (an item raised again after it shipped still asks)."""
    st = (it or {}).get("status")
    return (st in rv.TERMINAL or st == "approved" or st == "shipped"
            and (rv._ts_of((it.get("ship") or {}).get("at")) or float("inf")) >= rv.et_bounds(day)[1])


def wait_rows(day: date, ledger: dict, rows: List[dict], findings: dict, ev: dict) -> List[dict]:
    """Every row of the list, in its order: {headline, how, value, usd, by, why,
    since, new, sev, n}."""
    iso, out = day.isoformat(), []

    def add(headline, how, usd=0.0, value="", by=None, why="", since=None, new=False, sev="P3", n=1):
        out.append({"headline": headline, "how": how, "usd": abs(rv._f(usd)), "value": value, "by": by,
                    "why": why or "", "since": since, "new": bool(new), "sev": sev, "n": n})

    def worth(value, imp) -> str:
        usd = abs(rv._f((imp or {}).get("usd_day")))
        return value if "$" in value or not usd else f"~{money(usd, False)}/day ({imp.get('basis') or 'modelled'})"

    today = {r["id"]: r for r in rows if r["id"]}
    for iid, it in sorted(ledger.items()):
        r = today.get(iid)
        asks = r and r["decision"] and not answered(day, it)
        if not asks and (it.get("status") != "proposed" or (it.get("first_seen") or "") > iso):
            continue
        imp = it.get("impact") if isinstance(it.get("impact"), dict) else {}
        f = r or email_fields(it)
        sev = str(it.get("severity") or "P3").upper()
        add(f["headline"], f"do {iid}", imp.get("usd_day"), worth(f["value"], imp), rv._iso_day(it.get("decide_by")),
            it.get("decide_why"), it.get("first_seen"), it.get("first_seen") == iso,
            sev if sev in _SEV_ORDER else "P3")
    for r in rows:
        if r["decision"] and not r["id"]:                   # ingest did not file it: no id to text
            add(r["headline"], "not in the ledger yet: ask for it by name", r["usd"], r["value"], since=iso,
                new=True, sev=r["sev"])
    ca = (ev or {}).get("cheap") or {}
    waiting = ca.get("waiting") or []
    for new, cs in ((True, ca.get("new") or []), (False, waiting)):
        for c in cs:
            usd = rv._f(c.get("usd_day"))
            by = rv._iso_day(c.get("program_end"))
            add(_short(f'Cheap-side books: {c.get("title") or c.get("series")}', 90),
                f'approve {c.get("series")} for the cheap-side books', usd, f"${usd:.2f}/day (modelled)",
                by if by and by >= iso else None, "its program ends", c.get("first_seen"), new)
    more = int(rv._f(ca.get("n_waiting"))) - len(waiting)
    if more > 0:
        add(f"{more} more cheap-side series", "see run-logs/cheap-scan/discover.json", n=more)
    for w in rv.waiting_todos(findings, day):
        add(w["todo"], w["how"], by=w["decide_by"], why=w["decide_why"])
    out.sort(key=lambda r: (r["by"] is None, r["by"] or "", -r["usd"], _SEV_ORDER[r["sev"]], str(r["since"] or iso)))
    return out


def wait_counts(wl: List[dict]) -> Tuple[int, int, int]:
    """(rows, new today, with a deadline): the subject and the list say the same."""
    return (sum(r["n"] for r in wl), sum(r["n"] for r in wl if r["new"]), sum(r["n"] for r in wl if r["by"]))


def _wait_parts(ctx: dict, r: dict) -> Tuple[str, str, str]:
    """(the deadline, its colour, how long it has waited) of a row. The email is
    read the morning after its day."""
    day: date = ctx["day"]
    due, col = "", INK
    if r["by"]:
        d, read = date.fromisoformat(r["by"]), day + timedelta(days=1)
        due = ("was due " if d < read else "today, " if d == read else "by ") + _dow(d)
        col = RED if d <= read else AMBER if d <= read + timedelta(days=3) else INK
    age = (day - date.fromisoformat(str(r["since"])[:10])).days if rv._iso_day(r["since"]) else 0
    return due, col, "new" if r["new"] else f'{age} day{"s" if age != 1 else ""}' if age > 0 else ""


def wait_line(wl: List[dict]) -> str:
    n, new, dated = wait_counts(wl)
    if not n:
        return "Nothing is waiting on you."
    return (f"{new} new. " if new else "None new. ") + (
        f"{dated} with a deadline, soonest first; then the most dollars a day." if dated
        else "None has a deadline on file; the most dollars a day first.")


def render_waitlist(ctx: dict) -> str:
    wl = ctx.get("waitlist")
    if wl is None:
        return ""
    P = [_h2("Waiting on you", wait_counts(wl)[0]),
         f'<div style="margin:0 0 8px;font-size:13px;color:{MUTED}">{esc(wait_line(wl))}</div>']
    t = []
    for i, r in enumerate(wl):
        due, col, age = _wait_parts(ctx, r)
        sep = f";border-top:1px solid {LINE}" if i else ""
        sev = " " + _sev(r["sev"]) if r["sev"] in ("P0", "P1") else ""
        t.append(f'<div style="padding:6px 0{sep}">'
                 + (f'<b style="color:{col}">{esc(due)}</b>' + (f' ({esc(r["why"])})' if r["why"] else "") + ": "
                    if due else "")
                 + f'{esc(r["headline"])}{sev}<div style="font-size:13px;color:{MUTED}">'
                 + " &middot; ".join(x for x in (
                     f'<b style="color:{BLUE}">{esc(r["how"])}</b>' if r["how"] else "",
                     esc(r["value"]), f'<b style="color:{GREEN}">new</b>' if age == "new" else age) if x)
                 + '</div></div>')
    if t:
        P.append(_card("".join(t), BLUE))
    return "".join(P)


def waitlist_text(ctx: dict) -> List[str]:
    wl = ctx.get("waitlist")
    if wl is None:
        return []
    L = ["", f"WAITING ON YOU ({wait_counts(wl)[0]})", wait_line(wl)]
    for r in wl:
        due, _col, age = _wait_parts(ctx, r)
        L.append("- " + (due + (f" ({r['why']})" if r["why"] else "") + ": " if due else "") + r["headline"])
        L.append("   " + "; ".join(x for x in (f'"{r["how"]}"' if r["how"] else "", r["value"], age) if x))
    return L


def cards_title(ctx: dict) -> str:
    """The decision cards' heading: the list above them has the count that waits."""
    return "Today's decisions" if ctx.get("waitlist") is not None else "Needs your OK"


def section_title(ctx: dict, head: str) -> str:
    """A review.md section's heading as the email shows it."""
    if ctx.get("waitlist") is not None and "waiting" in _section_key(head):
        return "Notes on what is waiting"
    return SECTION_RENAME.get(_section_key(head), head)


def _change_title(subject: str, n: int = 90) -> str:
    """A commit subject for a phone: the topic prefix without its "imm"
    ("imm fair lead: ..." -> "Fair lead: ..."; "imm: ..." -> "..."), no
    trailing "(Jack 2026-11-26: ...)" or "(review R-...)" quote."""
    s = str(subject or "")
    s = re.sub(r"^env (IMM_\w+):", r"Setting \1:", s)
    s = re.sub(r"^(?:imm|pvd) +(?=[A-Z])", "", s)          # "imm Trump mentions: ..." -> "Trump mentions: ..."
    m = re.match(r"^([a-z][a-z0-9_ .+/-]{0,40}): (.*)$", s, re.S)   # lower-case topic prefixes only
    if m:
        topic = re.sub(r"^(?:imm|incentive_mm|pvd)\b[ _]?", "", m.group(1)).strip()
        if topic and not re.search(r"[_.]", topic):
            topic = topic[:1].upper() + topic[1:]
        s = f"{topic}: {m.group(2)}" if topic else m.group(2)
    s = re.sub(r"\s*\((?:Jack \d{4}-\d{2}-\d{2}|review R-\d{6}-\d{2})[^)]*\)?\s*$", "", s)
    if not re.match(r"^[a-z0-9]+_[a-z0-9_]*:", s):        # a module name keeps its case
        s = s[:1].upper() + s[1:]
    return _short(s, n)


def change_rows(day: date, ev: dict) -> List[dict]:
    """Today's 7-day readouts (evidence section 12) with the review's verdict,
    for the email's "Changes measured" block."""
    rg = ev.get("registry") or {}
    try:
        st = rv.registry_state()
    except Exception:
        st = {}
    iso = day.isoformat()
    out = []
    for r in rg.get("readouts") or []:
        if r.get("same_money_as"):
            continue          # the same money as another readout: shown once, under that one
        keys = r.get("keys") or []
        verdict = note = ""
        for k in keys:
            for v in reversed((st.get(k) or {}).get("verdicts") or []):
                if v.get("day") == iso:
                    verdict, note = v.get("verdict") or "", v.get("note") or ""
                    break
            if verdict:
                break
        subj = (r.get("subjects") or [""])[0]
        out.append({"keys": keys, "title": _change_title(subj), "more": max(0, len(keys) - 1),
                    "split": r.get("split"), "scope": r.get("scope"), "call": r.get("call") or "",
                    "metric": r.get("metric") or "net", "before": (r.get("before") or {}).get("net"),
                    "after": (r.get("after") or {}).get("net"), "delta": r.get("delta") or {},
                    "t": (r.get("t") or {}).get("net"), "p": r.get("p"), "q": r.get("q"),
                    "mde": r.get("mde"), "supply": r.get("supply_ratio"),
                    "verdict": verdict, "note": _short(note, 220), "ids": r.get("ids") or []})
    return out


# ---------------------------------------------------------------------------
# the collector's flags (evidence section 0)
# ---------------------------------------------------------------------------
# Jack 2026-11-29: "these should be flagged, fix the root issue of why they
# werent flagged" -- the 11/28 email left out a test that deleted the live wave
# list and 37 files of uncommitted live code, though the pack held both. The
# flags are found by rule; this card shows every one, whatever findings.json
# says, and marks each the review did not raise.

def flag_rows(ctx: dict) -> List[dict]:
    """Each flag with the id the review filed it under today, else the open
    ledger item that already holds it, else none (not raised)."""
    flags = ((ctx["ev"].get("flags") or {}).get("flags")) or []
    today = {r.get("fp"): r for r in ctx.get("rows") or [] if r.get("fp")}
    try:
        ledger = rv.ledger_state()
    except Exception:              # noqa: BLE001 -- the card still lists the flags
        ledger = {}
    held = {rv._slug(it.get("fingerprint") or ""): iid for iid, it in sorted(ledger.items())
            if it.get("status") not in rv.TERMINAL}
    out = []
    for f in flags:
        fp = rv._slug(f.get("fingerprint") or "")
        r = today.get(fp)
        sev = str(f.get("severity") or "P3").upper()
        out.append({"fp": fp, "title": f.get("title") or "", "sev": sev if sev in SEV_STYLE else "P3",
                    "kind": f.get("kind") or "", "id": (r or {}).get("id") or "", "today": r is not None,
                    "held": "" if r is not None else held.get(fp, "")})
    return out


def render_flags(ctx: dict, fallback: bool = False) -> str:
    rows = _not_losses(flag_rows(ctx))
    if not rows:
        return ""
    missed = [r for r in rows if not r["today"]]
    lines = []
    for r in rows:
        if r["today"]:
            st = id_chip(r["id"]) if r["id"] else f'<span style="color:{MUTED}">raised</span>'
        elif fallback:
            st = f'<span style="color:{MUTED}">(the analysis did not run)</span>'
        elif r["held"]:
            st = (f'{id_chip(r["held"])} <b style="color:{AMBER}">open, not re-raised today</b>')
        else:
            st = f'<b style="color:{RED}">NOT RAISED by the review</b>'
        lines.append(f'<div style="padding:4px 0">{_sev(r["sev"])} {esc(r["title"])} {st}</div>')
    hot = any(r["sev"] in ("P0", "P1") for r in missed)
    head = (f'<div style="font-size:13px;color:{MUTED};margin-bottom:4px">Found by rule in the evidence, '
            f'whatever the analysis chose: switch flips, the HALT file, the wave list collapsing, test rows in the '
            f'live sinks, incidents a session recorded, uncommitted code the box runs.</div>')
    tail = ""
    if missed and not fallback:
        tail = (f'<div style="margin-top:6px;font-size:13px;color:{RED if hot else AMBER}">'
                f'{len(missed)} of {len(rows)} not raised today: each is a miss of the review itself.</div>')
    a = RED if (hot and not fallback) else AMBER
    return _h2("Flagged by rule", len(rows)) + _card(head + "".join(lines) + tail, a)


def flag_text(ctx: dict, fallback: bool = False) -> List[str]:
    rows = _not_losses(flag_rows(ctx))
    if not rows:
        return []
    L = ["", f"FLAGGED BY RULE ({len(rows)})"]
    for r in rows:
        st = (r["id"] or "raised") if r["today"] else ("analysis did not run" if fallback else
                                                        (f"{r['held']} open, not re-raised" if r["held"]
                                                         else "NOT RAISED by the review"))
        L.append(f"- [{r['sev']}] {r['title']} ({st})")
    return L


# ---------------------------------------------------------------------------
# losses investigated (evidence section 3d; Jack 2026-12-29)
# ---------------------------------------------------------------------------
# Jack 2026-12-29: "each large loss or consistent pattern of losses should be
# picked up and investigated on daily review email, with a proposed suggestion
# if needed. exactly like what you did here". The collector finds them by rule
# (section 3d: a market's day marked against us at the outside book and at the
# last trade, a round trip that lost, a series where they repeat) and flags each; this block shows
# every one with what the review found and what it suggests, and marks the
# ones it did not investigate. IMM_REVIEW_EMAIL_LOSSES=0 puts them back in the
# flags block as plain lines.

LOSSES_ON = os.environ.get("IMM_REVIEW_EMAIL_LOSSES", "1") != "0"


def _is_loss(r: dict) -> bool:
    return LOSSES_ON and r.get("kind") == "loss" and str(r.get("fp") or "").startswith("loss")


def _not_losses(rows: List[dict]) -> List[dict]:
    return [r for r in rows if not _is_loss(r)]


def loss_rows(ctx: dict) -> List[dict]:
    """Each loss flag with the finding filed under it today: what happened
    (the finding's email "why") and the suggestion (its "fix" and "value")."""
    today = {r.get("fp"): r for r in ctx.get("rows") or [] if r.get("fp")}
    out = []
    for r in flag_rows(ctx):
        if not _is_loss(r):
            continue
        f = today.get(r["fp"]) or {}
        out.append({**r, "why": f.get("why") or "", "fix": f.get("fix") or "", "value": f.get("value") or ""})
    return out


def _loss_state(r: dict, fallback: bool) -> Tuple[str, str]:
    """(plain words, colour name) for a loss the review did not file today."""
    if fallback:
        return "the analysis did not run", "muted"
    if r["held"]:
        return f"{r['held']} open, not re-raised today", "amber"
    return "NOT INVESTIGATED by the review", "red"


def render_losses(ctx: dict, fallback: bool = False) -> str:
    rows = loss_rows(ctx)
    if not rows:
        return ""
    lines = []
    for r in rows:
        head = f'{_sev(r["sev"])} <b>{esc(r["title"])}</b>'
        if r["today"]:
            head += " " + (id_chip(r["id"]) if r["id"] else "")
            body = (f'<div style="margin:2px 0 0 4px"><span style="color:{MUTED}">What happened:</span> '
                    f'{inline(r["why"]) if r["why"] else "(the finding gives no summary)"}</div>'
                    f'<div style="margin:2px 0 0 4px"><span style="color:{MUTED}">Suggestion:</span> '
                    + (inline(r["fix"]) if r["fix"] else "no change proposed")
                    + (f' <span style="color:{MUTED}">({esc(r["value"])})</span>' if r["value"] else "") + '</div>')
        else:
            words, col = _loss_state(r, fallback)
            colour = {"muted": MUTED, "amber": AMBER, "red": RED}[col]
            body = f'<div style="margin:2px 0 0 4px"><b style="color:{colour}">{esc(words)}</b></div>'
        lines.append(f'<div style="padding:6px 0;border-top:1px solid {LINE}">{head}{body}</div>')
    missed = [r for r in rows if not r["today"] and not r["held"]]
    head = (f'<div style="font-size:13px;color:{MUTED};margin-bottom:4px">Found by rule on trading alone, market by '
            f'market, rewards not netted: a market whose day is marked against us on the kinder of two marks (the '
            f'outside book, and the last trade when somebody else made it), a round trip that lost, or a series where '
            f'they repeat. Each one is investigated; the suggestion waits for your yes.</div>')
    tail = ""
    if missed and not fallback:
        tail = (f'<div style="margin-top:6px;font-size:13px;color:{RED}">{len(missed)} of {len(rows)} not '
                f'investigated today: each is a miss of the review itself.</div>')
    return _h2("Losses investigated", len(rows)) + _card(head + "".join(lines) + tail,
                                                         RED if (missed and not fallback) else AMBER)


def loss_text(ctx: dict, fallback: bool = False) -> List[str]:
    rows = loss_rows(ctx)
    if not rows:
        return []
    L = ["", f"LOSSES INVESTIGATED ({len(rows)})"]
    for r in rows:
        if r["today"]:
            L.append(f"- [{r['sev']}] {r['title']} ({r['id'] or 'raised'})")
            L.append(f"  What happened: {r['why'] or '(the finding gives no summary)'}")
            L.append(f"  Suggestion: {r['fix'] or 'no change proposed'}" + (f" ({r['value']})" if r["value"] else ""))
        else:
            L.append(f"- [{r['sev']}] {r['title']} ({_loss_state(r, fallback)[0]})")
    return L


# ---------------------------------------------------------------------------
# the north star (evidence section 0b; Jack 2026-12-06)
# ---------------------------------------------------------------------------
# Jack 2026-12-06: "the daily review should be the place that you holistically
# review the gap between now and the ideal and suggest improvements". The
# block sits at the top, under the flags. The code fills its numbers from the
# collector, so they show even on a day the analysis did not run. The review
# writes the gap (review.md "## The north star") and the day's steps
# (findings.json "northstar", ledger kind northstar), each one a text to approve.

NS_HEAD = "the north star"
GOAL_LOOKED_SHOWN = 4         # bigger opportunities looked at, in the north-star block
NS_WORKSTREAMS_SHOWN = 8


def _is_ns_section(head: str) -> bool:
    return str(head or "").strip().lower().startswith(NS_HEAD)


def _ns_bar(frac) -> str:
    pct = 0.0 if frac is None else max(0.0, min(1.0, rv._f(frac))) * 100
    return (f'<div style="background:#e8eaed;border-radius:4px;height:8px;margin:8px 0 4px">'
            f'<div style="background:{GREEN};border-radius:4px;height:8px;width:{pct:.0f}%"></div></div>')


def _ns_title(ns: dict) -> str:
    """The block's heading: the working milestone first, 100x the direction
    (Jack 2026-12-06: "100x is aspirational ... can start with trying to 2x as a
    first milestone")."""
    msm = rv._f(ns.get("milestone_multiple"), rv.NORTHSTAR_MILESTONE)
    return f"The north star: {msm:g}x the firm's profit first, 100x in time"


def _ns_pool_line(ps: Optional[dict]) -> str:
    """Our share of Kalshi's whole reward pool (evidence 0b, R-261206-16; Jack 2026-12-07: "Measure our
    share of Kalshi's reward pool every day"): the 2x milestone rests on it, so the card says it every
    day, MEASURED both sides. "" when the collector did not read it (IMM_REVIEW_POOL_SHARE=0)."""
    if not ps:
        return ""
    if ps.get("error"):
        return f"Our share of Kalshi's reward pool: not read ({_short(ps['error'], 100)})."
    now, pr = ps.get("now") or {}, ps.get("prior") or {}
    if now.get("share") is None:
        return "Our share of Kalshi's reward pool: no share (the pool paid nothing in the window)."
    span = rv._ns_span(ps.get("days") or rv.POOL_SHARE_DAYS)
    late = int(rv._f(ps.get("credits_age_days")))
    return (f"Our share of Kalshi's reward pool [M]: {rv._f(now['share']) * 100:.2f}% over the {span} to "
            f"{now.get('to')} (pool {money(now.get('pool_usd'), False)}/day, our credits "
            f"{money(now.get('credited_usd'), False)}/day)"
            + (f"; {rv._f(pr['share']) * 100:.2f}% the {span} before" if pr.get("share") is not None else "")
            # the age is stated, never asked about (Jack 2026-12-18: "dont bring up rewards
            # statement paste and repo visibility anymore")
            + (f"; the credits on file end {ps.get('credits_through')}, {late} days back"
               if late > 3 else "") + ".")


def _ns_asof(firm: dict) -> str:
    """Which morning's figure the profit is, and whose: the review runs before the
    day's digest, so it is the morning before's."""
    try:
        when = f"at 7am {_dow(date.fromisoformat(str(firm.get('as_of'))))}, "
    except ValueError:
        when = ""
    return f" ({when}the portfolio digest's Total profit)"


def _ns_lines(ns: dict) -> dict:
    """The block's sentences, shared by the page and the plain text."""
    f = ns.get("firm") or {}
    rates = f.get("rates") or {}
    win = int(rv._f(ns.get("window_days"), rv.NORTHSTAR_WINDOW))
    rw, r7 = rates.get(f"{win}d") or {}, rates.get("7d") or {}
    base = ns.get("baseline") or {}
    msm = rv._f(ns.get("milestone_multiple"), rv.NORTHSTAR_MILESTONE)
    mi = ns.get("milestone") or {}
    out = {}
    if rw:
        mult = ns.get("multiple")
        out["mult"] = "n/a" if mult is None else f"{rv._f(mult):.2f}x"
        out["rate"] = (f"{money(rw.get('usd_day'))}/day over {rv._ns_span(win)}"
                       + (f"; the milestone is {money(mi.get('usd_day'), False)}/day" if mi.get("usd_day") else "")
                       + (f", {msm:g}x the baseline {money(base.get('usd_day'), False)}/day of {base.get('day')}"
                          if base.get("usd_day") is not None else ""))
        mlp = mi.get("log_progress")
        lp = ns.get("log_progress")
        prog = []
        if mi.get("reached"):
            prog.append(f"{msm:g}x reached: the next milestone is Jack's call")
        elif mlp is not None:
            prog.append(f"{max(0.0, min(1.0, rv._f(mlp))) * 100:.0f}% of the way to {msm:g}x on a log scale")
        if ns.get("target_usd_day"):
            prog.append(f"{rv._f(ns.get('target_multiple')):.0f}x, the aspirational north star, is "
                        f"{money(ns.get('target_usd_day'), False)}/day"
                        + (f" ({max(0.0, rv._f(lp)) * 100:.0f}% of the way)" if lp is not None else ""))
        out["progress"] = "; ".join(prog)
        out["bar"] = 1.0 if mi.get("reached") else mlp
    risk = f.get("risk_window") or {}
    bits = []
    if f.get("profit") is not None:
        bits.append(f"Account profit to date {money(f.get('profit'))}{_ns_asof(f)}" if ONCE else
                    f"Profit to date {money(f.get('profit'))}")
    if r7:
        bits.append(f"last week {money(r7.get('usd_day'))}/day")
    if risk.get("n"):
        bits.append(f"{rv._ns_span(risk.get('days') or win)}: worst day {money(risk.get('worst'))}, max drawdown "
                    f"{money(risk.get('max_dd'))}, {risk.get('green')} of {risk.get('n')} days green")
    if f.get("account_value") is not None:
        bits.append(f"account {money(f.get('account_value'), False)}")
    out["risk"] = "; ".join(bits) + ("." if bits else "")
    pace = ns.get("pace") or {}
    nd = pace.get("needs") or {}
    span = rv._ns_span(pace.get("days") or rv.NORTHSTAR_PACE_DAYS)
    if pace.get("growth") is not None or nd:
        p = ("" if pace.get("growth") is None else
             f"The last {span} ran {rv._f(pace['growth']):.2f}x the {span} before them")
        hz = [str(mo) for mo in rv.NORTHSTAR_MILESTONE_MONTHS if str(mo) in nd]
        need = (f"{msm:g}x in " + " / ".join(hz) + " months needs "
                + " / ".join(f"{rv._f(nd[k]):.2f}x" for k in hz) + f" every {span}") if hz else ""
        out["pace"] = "; ".join(x for x in (p, need) if x) + "."
    out["pool"] = _ns_pool_line(ns.get("pool"))
    sy = ns.get("system") or {}
    if sy:
        fl = sy.get("flags") or {}
        sb = []
        hot = sum(int(rv._f(fl.get(k))) for k in ("P0", "P1"))
        if hot:
            sb.append(f"{hot} P0/P1 flag{'s' if hot != 1 else ''}")
        if sy.get("failed_sections"):
            sb.append(f"{len(sy['failed_sections'])} review section{'s' if len(sy['failed_sections']) != 1 else ''} failed")
        if sy.get("tasks_failing"):
            sb.append(f"{len(sy['tasks_failing'])} scheduled task{'s' if len(sy['tasks_failing']) != 1 else ''} failing")
        if rv._f(sy.get("unpushed")) > 0:
            sb.append(f"{int(rv._f(sy['unpushed']))} commits not pushed")
        out["system"] = ("The system today: " + ", ".join(sb) + ".") if sb else "The system today: nothing failing."
    ws = []
    for w in ((ns.get("plan") or {}).get("workstreams") or [])[:NS_WORKSTREAMS_SHOWN]:
        nx = w.get("next") or {}
        ws.append({"name": str(w.get("name") or w.get("id") or ""), "done": w.get("done"), "total": w.get("total"),
                   "next": (f"{nx.get('id')} {nx.get('title')}" if nx else "all done"),
                   "due": nx.get("due") or "", "status": nx.get("status") or "",
                   "overdue": [str(x) for x in w.get("overdue") or []], "blocked": [str(x) for x in w.get("blocked") or []]})
    out["workstreams"] = ws
    st = ns.get("steps") or {}
    if st.get("stalled"):
        n = st.get("days_since") if st.get("days_since") is not None else st.get("plan_age_days")
        out["stall"] = f"No step forward for {n} days."
    elif st.get("last_forward"):
        out["moved"] = (f"Last step forward {st['last_forward']} ({st.get('days_since')} days before the review day); "
                        f"{len(st.get('moved_7d') or [])} in 7 days.")
    return out


def goal_lines(ctx: dict, fallback: bool = False) -> List[Tuple[str, str]]:
    """The gap to the milestone in dollars, what the open proposals would close, the day's profit
    step and where the review looked for more (Jack 2026-12-28), as (style, sentence) for the page
    and the plain text: head, plain, muted or warn. [] without a gap to close."""
    g = ctx.get("goal") or {}
    if not rv._f(g.get("gap")):
        return []
    msm, L = rv._f(g.get("multiple"), rv.NORTHSTAR_MILESTONE), []
    L.append(("head", f"{money(g['gap'], False)} a day short of {msm:g}x"))
    if g["n"]:
        built = f" ({g['approved']} approved, not built yet)" if g.get("approved") else ""
        L.append(("plain", f"The {g['n']} open proposal{'s' if g['n'] != 1 else ''} with a dollar figure{built} would add "
                           f"{money(g['usd_day'], False)} a day if all were built and earned their forecasts: "
                           f"{rv._f(g['share']) * 100:.0f}% of the gap."
                  + (f" {money(g['left'], False)} a day has no proposal yet." if g["left"] >= 0.5 else "")))
    else:
        L.append(("plain", "No open proposal has a dollar figure that counts toward it."))
    rec, e = g.get("record") or {}, g.get("ending") or {}
    if rec and g["n"]:
        L.append(("muted", f"The {rec['n']} past proposals measured so far earned {rec['ratio'] * 100:.0f}% of their "
                           f"forecasts. At that rate, expect about {money(g['expected'], False)} a day."))
    if e:
        d = date.fromisoformat(e["last"])
        L.append(("muted", f"Left out: {e['n']} worth {money(e['usd_day'], False)} a day, because that money ends by "
                           f"{d.month}/{d.day}."))
    if fallback:
        return L
    t = g.get("today") or {}
    st = t.get("step")
    if st:
        L.append(("plain", f"Today's profit step: {_short(st['title'], 90)} (~{money(st['usd_day'], False)}/day, "
                           f"{st['basis']})" + (f". Text do {st['id']}" if st["id"] else "") + "."))
    elif t.get("why_none"):
        L.append(("warn", f"No profit step today: {_short(t['why_none'], 300)}"))
    else:
        L.append(("warn", "The review offered no profit step today and did not say why."))
    looked = t.get("looked") or []
    for x in looked[:GOAL_LOOKED_SHOWN]:
        u = f" (~{money(x['usd_day'], False)}/day)" if x.get("usd_day") else ""
        call = {"offer": "offered today", "watch": "watching", "drop": "dropped"}.get(x["call"], x["call"] or "no call")
        L.append(("muted", f"Looked at {x['what']}{u}, {call}: {_short(x['why'], 200)}"))
    if not looked:
        L.append(("warn", "The review did not say where it looked for a bigger opportunity."))
    return L


def render_northstar(ctx: dict, fallback: bool = False) -> str:
    ns = (ctx.get("ev") or {}).get("northstar")
    if not ns:
        return ""
    steps = ctx.get("northstar") or []
    P = [_h2(_ns_title(ns))]
    if ns.get("error"):
        P.append(_card(f'<span style="color:{AMBER}">The north-star numbers failed to build '
                       f'({esc(_short(ns["error"], 160))}).</span>', AMBER))
        return "".join(P)
    s = _ns_lines(ns)
    inner = []
    if s.get("mult"):
        inner.append(f'<div><span style="font-size:26px;font-weight:700">{esc(s["mult"])}</span>'
                     f'<span style="color:{MUTED}"> of the baseline</span></div>')
        inner.append(f'<div style="font-size:14px">{inline(s["rate"])}</div>')
        inner.append(_ns_bar(s.get("bar")))
        if s.get("progress"):
            inner.append(f'<div style="font-size:12px;color:{MUTED};margin-bottom:6px">{esc(s["progress"])}</div>')
    else:
        inner.append(f'<div style="color:{AMBER}">No firm profit run-rate: the portfolio digest\'s history did not '
                     f'read ({esc(_short(ns.get("csv"), 120))}).</div>')
    goal = goal_lines(ctx, fallback)
    if goal:
        look = {"head": "font-size:16px;font-weight:700", "plain": "font-size:14px;margin-top:2px",
                "muted": f"font-size:13px;color:{MUTED};margin-top:2px",
                "warn": f"font-size:14px;color:{AMBER};margin-top:2px"}
        inner.append(f'<div style="margin:8px 0;padding:6px 0;border-top:1px solid {LINE};border-bottom:1px solid {LINE}">'
                     + "".join(f'<div style="{look[k]}">{esc(t)}</div>' for k, t in goal) + '</div>')
    for k in ("risk", "pace", "pool", "system"):
        if s.get(k):
            inner.append(f'<div style="font-size:13px;color:{MUTED};margin-top:4px">{esc(s[k])}</div>')
    if s.get("workstreams"):
        rows = []
        for w in s["workstreams"]:
            late = (f' <b style="color:{RED}">overdue: {esc(", ".join(w["overdue"]))}</b>' if w["overdue"] else "")
            blk = (f' <b style="color:{AMBER}">blocked: {esc(", ".join(w["blocked"]))}</b>' if w["blocked"] else "")
            due = f' (due {esc(w["due"])})' if w["due"] else ""
            rows.append(f'<div style="padding:3px 0;font-size:14px"><b>{esc(w["name"])}</b> '
                        f'<span style="color:{MUTED}">{w["done"]}/{w["total"]}</span> &middot; next: '
                        f'{esc(_short(w["next"], 90))}{due}{late}{blk}</div>')
        inner.append(f'<div style="margin-top:10px;border-top:1px solid {LINE};padding-top:6px">' + "".join(rows) + '</div>')
    elif not fallback:
        inner.append(f'<div style="margin-top:8px;color:{AMBER}">No plan yet: the gap map '
                     f'(daily_review/moat/northstar.json) is missing.</div>')
    if s.get("stall"):
        inner.append(f'<div style="margin-top:8px;font-weight:700;color:{RED}">{esc(s["stall"])}</div>')
    elif s.get("moved"):
        inner.append(f'<div style="margin-top:8px;font-size:13px;color:{MUTED}">{esc(s["moved"])}</div>')
    fold = bool(ctx.get("fold_northstar"))      # THE BUDGET: the gap review's first sentence, the steps' asks
    if ctx.get("ns_section") and fold:
        inner.append(f'<div style="margin-top:10px">{inline(_teaser(ctx["ns_section"], 240))} '
                     f'<span style="font-size:12px;color:{MUTED}">(the rest: the attached full review)</span></div>')
    elif ctx.get("ns_section"):
        inner.append(f'<div style="margin-top:10px">{md_html(ctx["ns_section"])}</div>')
    elif not fallback:
        inner.append(f'<div style="margin-top:8px;font-size:13px;color:{AMBER}">The review wrote no gap review '
                     'today.</div>')
    P.append(_card("".join(inner), RED if s.get("stall") else GREEN))
    for r in steps:
        idt = r["id"] or "(not filed)"
        ws = f' <span style="font-size:12px;color:{MUTED}">{esc(r["workstream"])}</span>' if r.get("workstream") else ""
        card = [f'<div style="font-size:15px;font-weight:700;margin-bottom:6px">{esc(r["headline"])}{ws}</div>']
        if r["why"] and not fold:
            card.append(f'<div style="margin-bottom:6px">{inline(r["why"])}</div>')
        if r["fix"] and not fold:
            card.append(f'<div style="margin-bottom:6px"><b>Step:</b> {inline(r["fix"])}</div>')
        if r["value"] and not fold:
            card.append(f'<div style="margin-bottom:8px"><b>Moves:</b> {esc(r["value"])}</div>')
        card.append(plan_check_html(r))
        if r["status"] in rv.TERMINAL:
            card.append(f'<div style="font-size:13px;color:{MUTED}">{esc(r["status"])} {id_chip(r["id"]) if r["id"] else ""}</div>')
        else:
            card.append(f'<div style="font-size:14px;color:{BLUE}">Do it: text '
                        f'<b style="white-space:nowrap">do {esc(idt)}</b></div>'
                        f'<div style="font-size:12px;color:{MUTED}">or text '
                        f'<span style="white-space:nowrap">no {esc(idt)}</span> to drop it</div>')
        P.append(_card("".join(card), BLUE))
    if not steps and not fallback:
        P.append(_card(f'<span style="color:{AMBER}">The review set no step toward the north star today.</span>', AMBER))
    if ctx.get("northstar_backlog"):
        lab = "Approved, not built yet" if ctx.get("waitlist") is not None else "Earlier steps still waiting"
        P.append(f'<div style="margin:0 0 8px;font-size:13px;color:{MUTED}">{lab}: '
                 + "; ".join(f'{esc(b["headline"])} ({esc(b["id"])}, {b["age"]}d)' for b in ctx["northstar_backlog"])
                 + '</div>')
    return "".join(P)


def northstar_text(ctx: dict, fallback: bool = False) -> List[str]:
    ns = (ctx.get("ev") or {}).get("northstar")
    if not ns:
        return []
    L = ["", _ns_title(ns).upper()]
    if ns.get("error"):
        return L + ["The north-star numbers failed to build."]
    s = _ns_lines(ns)
    if s.get("mult"):
        L.append(f"{s['mult']} of the baseline: {s['rate']}" + (f" ({s['progress']})" if s.get("progress") else "") + ".")
    else:
        L.append("No firm profit run-rate: the portfolio digest's history did not read.")
    L += [t + "." if k == "head" else t for k, t in goal_lines(ctx, fallback)]
    for k in ("risk", "pace", "pool", "system"):
        if s.get(k):
            L.append(s[k])
    for w in s.get("workstreams") or []:
        L.append(f"- {w['name']} {w['done']}/{w['total']}: next {w['next']}" + (f" (due {w['due']})" if w["due"] else "")
                 + (f" OVERDUE {', '.join(w['overdue'])}" if w["overdue"] else "")
                 + (f" BLOCKED {', '.join(w['blocked'])}" if w["blocked"] else ""))
    if s.get("stall"):
        L.append(s["stall"].upper())
    elif s.get("moved"):
        L.append(s["moved"])
    steps = ctx.get("northstar") or []
    if steps or not fallback:
        L.append(f"Steps today ({len(steps)}):" if steps else "The review set no step toward the north star today.")
    for r in steps:
        L.append(f"- {r['headline']}" + (f" [{r['workstream']}]" if r.get("workstream") else ""))
        for k, lab in (("why", ""), ("fix", "Step: "), ("value", "Moves: ")):
            if r[k]:
                L.append(f"   {lab}{r[k]}")
        if r["status"] not in rv.TERMINAL:
            L.append(f"   Do it: text \"do {r['id']}\"")
    return L


# ---------------------------------------------------------------------------
# every strategy, then every family, then the hours (evidence section 1b)
# ---------------------------------------------------------------------------
# Jack 2026-11-29: "does the review email summarize perf of overnight quotes,
# cheap sides, etc? it should ideally capture the entire IMM bot". A card the
# code fills from the collector's partition, like the flags card, so no
# strategy depends on the analysis choosing to write about it; its rows sum to
# the day's net, and the card says whether they do. Kept small (short inline
# styles, no zebra): Gmail clips a message past ~100 KB, the 11/27 email was
# 92 KB without it, and the budget's first fold drops the card's family and hour
# tables (ctx "books_compact"; THE BUDGET, below).
BOOK_FAMILY_SHOW = 6          # families in the card; the rest fold into one row
# Gmail clips a message whose HTML passes ~102 KB: the decoded HTML source, by community testing
# (no Google spec; the base64 transfer encoding does not count against it). The budget keeps a margin.
GMAIL_CLIP = 102_000          # bytes of UTF-8 HTML past which Gmail clips the message
EMAIL_BUDGET = 95_000         # THE BUDGET: build() folds parts until the page is at most this
_BK_TABLE = '<table style="width:100%;border-collapse:collapse;font-size:13px">'
_BK_TD = f"padding:3px 5px;border-top:1px solid {LINE}"
_BK_SUB = f"font-size:11px;color:{MUTED}"


def _bk_num(x, bold: bool = False) -> str:
    """A signed whole-dollar amount, green or red, in as few bytes as the card can."""
    v = rv._f(x)
    txt = esc(money(x))
    if bold:
        txt = f"<b>{txt}</b>"
    return txt if abs(v) < 0.5 else f'<span style="color:{GREEN if v > 0 else RED}">{txt}</span>'


def _bk_cells(label_html: str, *nums: str) -> str:
    return (f'<tr><td style="{_BK_TD}">{label_html}</td>'
            + "".join(f'<td style="{_BK_TD}" align="right">{n}</td>' for n in nums) + "</tr>")


def _bk_md(iso: Optional[str]) -> str:
    """'2026-11-27' -> '11/27'."""
    try:
        d = date.fromisoformat(str(iso))
        return f"{d.month}/{d.day}"
    except ValueError:
        return str(iso or "")


def book_rows(ev: dict) -> Tuple[List[dict], List[dict], List[dict]]:
    """(strategies with markets yesterday or live, those between periods or
    stopped that held or traded in the last 7 days, the quiet ones)."""
    bk = ev.get("books") or {}
    rows = bk.get("strategies") or []
    now = [r for r in rows if (r.get("day") or {}).get("markets") or r.get("status") == "live"]
    resting = [r for r in rows if r not in now]
    return now, resting, bk.get("quiet") or []


def nights_split_line(r: dict) -> str:
    """The nights row's day in parts, in one short line (Jack 2026-12-08: "Yes,
    build it"): the row is the ET day at midnight marks, so the card says what
    the night's own 07:15 email read, how far its fills moved after, the
    earlier nights' positions, and any member past the night bar on these
    marks. '' when the row has no split."""
    sp = r.get("split") or {}
    if not sp:
        return ""
    if sp.get("error"):
        return f"the day split did not build ({sp['error']})"
    em = sp.get("email")
    bits = ["the ET day at midnight marks, not the night"]
    if em:
        bits.append(f"the night's 07:15 email {money(em.get('net'))}")
        bits.append(f"its fills after {money(sp.get('moved_after'))}")
    else:
        bits.append(f"the window's fills {money(sp.get('night_fills'))}")
    if abs(rv._f(sp.get("day_fills"))) >= 0.5:
        bits.append(f"fills outside the window {money(sp.get('day_fills'))}")
    bits.append(f"earlier nights {money(sp.get('carry'))}")
    pb = sp.get("past_bar") or []
    if pb:
        bits.append(f"past the {money(sp.get('bar'))} night bar: "
                    + ", ".join(f"{m['series']} {money(m['night_net'])}" for m in pb))
    return "; ".join(bits)


def _bk_head(*cols: str) -> str:
    return (f'<tr style="{_BK_SUB}">' + "".join(f'<td style="padding:2px 5px"{"" if i == 0 else " align=right"}>'
                                                 f'{esc(c)}</td>' for i, c in enumerate(cols)) + "</tr>")


def render_books(ctx: dict) -> str:
    ev = ctx["ev"]
    bk = ev.get("books")
    if not bk:
        return ""
    if bk.get("error"):
        return _h2("Every strategy") + _card(f'<span style="color:{RED}">The strategy table did not build: '
                                             f'{esc(bk["error"])}</span>', RED)
    compact = bool(ctx.get("books_compact"))
    dow = _dow(ctx["day"])
    tie = bk.get("tie") or {}
    now, resting, quiet = book_rows(ev)
    t = [f'<div style="{_BK_SUB};margin-bottom:4px">Yesterday split the way the bot runs: each market under the '
         f'first strategy that claims it, the rest by family. Rewards modelled, trading at the last trade.</div>',
         _BK_TABLE, _bk_head("Strategy", dow, "7 days", "Since launch")]
    for r in now:
        d, w, s = r.get("day") or {}, r.get("d7") or {}, r.get("since") or {}
        st = r.get("status") or "?"
        sub = f'{int(d.get("markets") or 0)} mkts'
        if d.get("markets"):
            sub += f' &middot; rew {esc(money(d.get("rew")))} &middot; trd {esc(money(d.get("pnl")))}'
        if r.get("since_from"):
            sub += f' &middot; since {esc(_bk_md(r["since_from"]))}'
        ns = nights_split_line(r)
        label = (f'<b>{esc(r["label"])}</b>' + ("" if st == "live" else f' <span style="{_BK_SUB}">({esc(st)})</span>')
                 + f'<div style="{_BK_SUB}">{sub}</div>'
                 + (f'<div style="{_BK_SUB}">{esc(ns)}</div>' if ns else ""))
        t.append(_bk_cells(label, _bk_num(d.get("net"), True), _bk_num(w.get("net")),
                           _bk_num(s.get("net")) if r.get("since_from") else "n/a"))
    t.append("</table>")
    if resting:
        t.append(f'<div style="margin-top:6px;font-size:12px"><b>Nothing yesterday</b> (between periods or '
                 f'stopped): ' + "; ".join(
                     f'{esc(r["label"])} {esc(money((r.get("since") or {}).get("net")))} since '
                     f'{esc(_bk_md(r.get("since_from")))}' for r in resting) + '</div>')
    if quiet:
        t.append(f'<div style="{_BK_SUB};margin-top:2px">Not running: '
                 + ", ".join(f'{esc(r["label"])} ({esc(r.get("status") or "?")})' for r in quiet) + '</div>')
    fams = bk.get("families") or []
    td = bk.get("time_of_day") or {}
    if compact:
        t.append(f'<div style="{_BK_SUB};margin-top:8px">The families and the hours of the day are in the '
                 f'attached evidence pack (section 1b): with them this email would pass Gmail\'s size clip.</div>')
    else:
        if fams:
            t.append(f'<div style="margin:12px 0 2px;font-size:13px;font-weight:700">Everything else, by family</div>'
                     + _BK_TABLE + _bk_head("Family", dow, "7 days", "30 days"))
            for f in fams[:BOOK_FAMILY_SHOW]:
                t.append(_bk_cells(esc(f["family"]), _bk_num((f.get("day") or {}).get("net"), True),
                                   _bk_num((f.get("d7") or {}).get("net")), _bk_num((f.get("d30") or {}).get("net"))))
            rest = fams[BOOK_FAMILY_SHOW:]
            if rest:
                t.append(_bk_cells(f'<span style="color:{MUTED}">{len(rest)} more families</span>',
                                   *[_bk_num(sum(rv._f((f.get(k) or {}).get("net")) for f in rest))
                                     for k in ("day", "d7", "d30")]))
            t.append("</table>")
        if td.get("blocks"):
            t.append(f'<div style="margin:12px 0 2px;font-size:13px;font-weight:700">By time of day, the whole bot'
                     f'</div>' + _BK_TABLE + _bk_head("ET hours", "Rewards", "Trading", "Net"))
            for b in td["blocks"]:
                size = f' <span style="{_BK_SUB}">x{rv._f(b.get("size")):.1f}</span>' if b.get("size") else ""
                t.append(_bk_cells(esc(b["block"]) + size, _bk_num(b.get("rew")), _bk_num(b.get("trading")),
                                   _bk_num(b.get("net"), True)))
            for lab, x in (("Positions carried in", td.get("carry")),
                           ("Not placed by hour (fees, closed-out marks)", td.get("unplaced"))):
                if lab.startswith("Not") and abs(rv._f(x)) < 1:
                    continue
                t.append(_bk_cells(esc(lab), "", _bk_num(x), _bk_num(x, True)))
            t.append("</table>")
            t.append(f'<div style="{_BK_SUB}">x = the size multiple in force. Trading by hour is the day\'s own '
                     f'fills, each marked to its market\'s mark at the day\'s end.'
                     + ("" if td.get("have_hours") else " No hourly file for the day: rewards by hour read 0.")
                     + '</div>')
    ok = bool(tie.get("ok"))
    t.append(f'<div style="margin-top:8px;font-size:13px;color:{GREEN if ok else RED}">'
             + (f'All of it: {esc(money(tie.get("net")))}, the day\'s net to the cent.' if ok else
                f'<b>These rows sum to {esc(money(tie.get("net")))}, not the day\'s {esc(money(tie.get("day_net")))}'
                f'</b>: a bug in the table (flagged).') + '</div>')
    return _h2("Every strategy", len(now)) + _card("".join(t), LINE if ok else RED)


def books_text(ctx: dict) -> List[str]:
    bk = ctx["ev"].get("books") or {}
    if not bk:
        return []
    if bk.get("error"):
        return ["", f"EVERY STRATEGY: the table did not build ({bk['error']})"]
    now, resting, quiet = book_rows(ctx["ev"])
    L = ["", "EVERY STRATEGY (yesterday / 7 days / since launch)"]
    for r in now:
        d, w, s = r.get("day") or {}, r.get("d7") or {}, r.get("since") or {}
        L.append(f"- {r['label']}" + ("" if r.get("status") == "live" else f" ({r.get('status')})")
                 + f": {money(d.get('net'))} / {money(w.get('net'))} / "
                 + (f"{money(s.get('net'))} since {_bk_md(r['since_from'])}" if r.get("since_from") else "n/a")
                 + f" ({int(d.get('markets') or 0)} markets; rewards {money(d.get('rew'))}, "
                   f"trading {money(d.get('pnl'))})")
        ns = nights_split_line(r)
        if ns:
            L.append(f"  {ns}")
    if resting:
        L.append("  Nothing yesterday (between periods or stopped): " + "; ".join(
            f"{r['label']} {money((r.get('since') or {}).get('net'))} since {_bk_md(r.get('since_from'))}"
            for r in resting))
    if quiet:
        L.append("  Not running: " + ", ".join(f"{r['label']} ({r.get('status')})" for r in quiet))
    fams = bk.get("families") or []
    if fams:
        L.append("BY FAMILY (yesterday / 7 days / 30 days)")
        for f in fams[:BOOK_FAMILY_SHOW]:
            L.append(f"- {f['family']}: {money((f.get('day') or {}).get('net'))} / "
                     f"{money((f.get('d7') or {}).get('net'))} / {money((f.get('d30') or {}).get('net'))}")
        if len(fams) > BOOK_FAMILY_SHOW:
            L.append(f"- {len(fams) - BOOK_FAMILY_SHOW} more families: "
                     f"{money(sum(rv._f((f.get('day') or {}).get('net')) for f in fams[BOOK_FAMILY_SHOW:]))}")
    td = bk.get("time_of_day") or {}
    if td.get("blocks"):
        L.append("BY TIME OF DAY: " + ", ".join(
            f"{b['block']} {money(b.get('net'))}" + (f" (x{rv._f(b.get('size')):.1f})" if b.get("size") else "")
            for b in td["blocks"])
            + f"; positions carried in {money(td.get('carry'))}"
            + (f"; not placed by hour {money(td.get('unplaced'))}" if abs(rv._f(td.get("unplaced"))) >= 1 else ""))
    tie = bk.get("tie") or {}
    L.append(f"All of it: {money(tie.get('net'))}"
             + (", the day's net." if tie.get("ok") else f", NOT the day's {money(tie.get('day_net'))} (flagged)."))
    return L


# ---------------------------------------------------------------------------
# health checks and the edge line
# ---------------------------------------------------------------------------

def health_checks(ev: dict) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    cv = ev.get("coverage") or {}
    sy = ev.get("system") or {}
    if cv.get("cycles") is not None:
        dark = rv._f(cv.get("dark_minutes"))
        out.append(("Bot up all day" if dark <= 0 else f"Bot dark {dark:.0f} min",
                    "green" if dark <= 0 else ("amber" if dark < 30 else "red")))
    lg = sy.get("log") or {}
    if lg:
        sev = lg.get("by_severity") or {}
        crashes = int(rv._f(sev.get("TB"))) + int(rv._f(sev.get("!!")))
        # NEW lines, an id's variants counted once (R-261203-06); an older pack has no groups
        new = int(rv._f(lg.get("new_groups_n"))) if "new_groups_n" in lg else len(lg.get("new") or [])
        out.append(("No crashes" if not crashes else f"{crashes} crash line(s)", "green" if not crashes else "red"))
        out.append(("No new errors" if not new else f"{new} new error type(s)", "green" if not new else "amber"))
    tk = sy.get("tasks") or {}
    if tk and not tk.get("error"):
        fails = tk.get("failing") or []
        imm = [t for t in fails if re.search(r"imm|incentive|portfolio|sync|dashboard", t.get("task") or "", re.I)]
        if not fails:
            out.append(("All jobs OK", "green"))
        elif imm:
            out.append((f"{len(imm)} IMM job(s) failing", "red"))
        else:
            out.append((f"{len(fails)} other job(s) failing", "gray"))
    # Jack's way in from his phone (R-261126-04): it sat in "1 other job(s)
    # failing" (gray) for 17 days while the claude login was dead
    rc = sy.get("remote_control") or {}
    if rc.get("present") and rc.get("login") == "dead":
        h = rc.get("hours")
        out.append(((f"Phone access down {rv._f(h) / 24:.1f}d (claude login)" if h is not None
                     else "Phone access down (claude login)"), "red" if rc.get("p1") else "amber"))
    elif rc.get("present") and rc.get("login") == "ok":
        out.append(("Phone access OK", "green"))
    fl = ((ev.get("flags") or {}).get("flags")) or []
    inc = [f for f in fl if f.get("kind") == "incident"]
    if ev.get("flags") is not None and not (ev.get("flags") or {}).get("error"):
        out.append(("No incidents flagged" if not inc else f"{len(inc)} incident(s) flagged",
                    "green" if not inc else ("red" if any(f.get("severity") in ("P0", "P1") for f in inc)
                                             else "amber")))
    uc = (sy.get("git") or {}).get("uncommitted_code") or {}
    if uc.get("n"):
        nb = len(uc.get("bot") or [])
        out.append((f"{uc['n']} code file(s) uncommitted" + (f", {nb} in the bot" if nb else ""),
                    "red" if nb and rv._f(uc.get("bot_oldest_h")) >= rv.UNCOMMITTED_BOT_P1_H else "amber"))
    sn = sy.get("sync") or {}
    g = sy.get("git") or {}
    if sn or g:
        streak = int(rv._f(sn.get("failure_streak")))
        unp = len(g.get("unpushed") or [])
        if streak == 0 and unp == 0:
            out.append(("Repo in sync", "green"))
        else:
            out.append((f"Repo sync failing x{streak}" if streak else f"{unp} unpushed commit(s)",
                        "red" if streak > 2 else "amber"))
    m = sy.get("machine") or {}
    if m.get("days_to_full") is not None:
        d = rv._f(m["days_to_full"])
        out.append((f"Disk: {d:.0f} days left", "green" if d > 60 else ("amber" if d > 21 else "red")))
    dh = (ev.get("data") or {}).get("alerts") or []
    if ev.get("data"):
        out.append(("Data feeds normal" if not dh else f"{len(dh)} data feed(s) off", "green" if not dh else "amber"))
    cr = (ev.get("scorecard") or {}).get("credits") or {}
    if cr.get("age_days") is not None:
        a = int(rv._f(cr["age_days"]))
        out.append((f"Paid rewards {a}d old", "green" if a <= 2 else ("amber" if a <= 4 else "red")))
    w = ((ev.get("self") or {}).get("watches")) or {}
    if w.get("active"):
        nf = len(w.get("firing") or []) + len(w.get("errors") or [])
        hot = any((x.get("severity") or "") in ("P0", "P1") for x in w.get("firing") or [])
        out.append((f"Review checks: {nf} of {w['active']} firing" if nf else f"Review checks: all {w['active']} OK",
                    "green" if not nf else ("red" if hot else "amber")))
    rg = ev.get("registry") or {}
    if rg.get("n_readouts"):
        worse = sum(n for c, n in (rg.get("readout_calls") or {}).items() if c.endswith("worse"))
        tot = int(rv._f(rg["n_readouts"])) - int(rv._f(rg.get("n_merged")))
        out.append((f"Changes at {rv.REGISTRY_DAYS} days: {worse} of {tot} worse" if worse
                    else f"Changes at {rv.REGISTRY_DAYS} days: none of {tot} worse",
                    "amber" if worse else "green"))
    nsl = int(rv._f((rg.get("since_live") or {}).get("flagged")))
    if nsl:
        out.append((f"{nsl} new change(s) losing since live", "amber"))
    mo = ev.get("models") or {}
    if mo and not mo.get("error"):   # every fair model against the market (imm_fair_scorecard.py)
        h = mo.get("health") or {}
        c = mo.get("counts") or {}
        if h.get("state") in ("stale", "never run"):
            out.append((f"Model log {h['state']}", "red" if h["state"] == "stale" else "amber"))
        elif c.get("loses to the market"):
            out.append((f"Models: {c['loses to the market']} lose to the market", "amber"))
        elif c.get("beats the market"):
            out.append((f"Models: {c['beats the market']} beat the market", "green"))
        else:
            out.append(("Model scorecard accumulating", "gray"))
    al = ev.get("allocation") or {}
    if al and not al.get("error"):   # where the next dollar of size goes (imm_allocation.py)
        ps, hs = al.get("proposals") or [], al.get("holdouts") or []
        noisy = [h for h in hs if (h.get("check") or {}).get("verdict") == "blind"]     # R-261230-09
        hn = (f"{len(hs)} add holdout{'s' if len(hs) != 1 else ''}"     # R-261205-10
              + (f", {len(noisy) if len(hs) > 1 else ''}{' ' if len(hs) > 1 else ''}too noisy to read" if noisy else ""))
        if ps:
            out.append((f"Allocation: {len(ps)} move{'s' if len(ps) != 1 else ''}, "
                        f"+${sum(rv._f(p.get('p50')) for p in ps):,.0f}/day modelled"
                        + (f"; {hn}" if hs else ""), "green"))
        elif hs:
            ex = al.get("experiment")
            out.append((f"Allocation: no plain move; {hn} ({hs[0]['family']} first, the whole step "
                        f"+${rv._f(hs[0].get('p50')):,.0f}/day modelled)"
                        + (f"; {ex['family']} add experiment" if ex else ""), "gray"))
        elif al.get("experiment"):
            out.append((f"Allocation: no move clears the bar; {al['experiment']['family']} add experiment",
                        "gray"))
        else:
            out.append(("Allocation: no move clears the bar", "gray"))
    ru = ev.get("rules") or {}
    if ru and not ru.get("error"):   # what the rules did on their own (P4, 2026-12-04): reported, not asked
        po = ru.get("pace_offs") or {}
        n = int(rv._f(po.get("n")))
        if n:
            nw = len(po.get("waves") or [])
            out.append((f"Wave pace-offs: {n} market{'s' if n != 1 else ''} on {nw} wave{'s' if nw != 1 else ''}",
                        "gray"))
        mv = (ru.get("size_steps") or {}).get("moves") or []
        if len(mv) == 1:
            m = mv[0]
            out.append((f"Size step: {m.get('key')} x{rv._f(m.get('from')):g} -> x{rv._f(m.get('to')):g}", "gray"))
        elif mv:
            dirs: dict = {}
            for m in mv:
                dirs[m.get("dir") or "?"] = dirs.get(m.get("dir") or "?", 0) + 1
            out.append((f"Size steps: {len(mv)} ("
                        + ", ".join(f"{k} {v}" for k, v in sorted(dirs.items())) + ")", "gray"))
    bk = ((ev.get("moat") or {}).get("backup")) or {}
    if bk.get("state"):           # the moat's BigQuery copy (R-261124-20)
        s = bk["state"]
        out.append(({"ok": "Moat backed up", "stale": f"Moat backup {rv._f(bk.get('age_h')):.0f}h old",
                     "FAILED": "Moat backup FAILED", "off": "Moat backup off",
                     "never run": "Moat backup not run yet"}.get(s, f"Moat backup {s}"),
                    {"ok": "green", "stale": "amber", "FAILED": "red", "off": "amber"}.get(s, "gray")))
    b = ((ev.get("self") or {}).get("budget")) or {}
    if rv._f(b.get("collect_pct")) >= 0.6:
        out.append((f"Review data gathering at {rv._f(b['collect_pct']) * 100:.0f}% of its limit",
                    "red" if rv._f(b["collect_pct"]) >= 0.85 else "amber"))
    return out


def edge_line(ev: dict, n: int = 3) -> str:
    """Where competition moved the edge (evidence moat.edge): 'Elections rewards
    per $1k resting -35% (eroding); KXRT +40% (strengthening)'."""
    out = []
    for e in ((ev.get("moat") or {}).get("edge") or [])[:n]:
        lead = rv._f(e.get("lead"))
        what = "pool share" if e.get("share_ratio") is not None else "rewards per $1k resting"
        out.append(f"{e['family']} {what} {(lead - 1) * 100:+.0f}% ({e['verdict']})")
    return "; ".join(out)


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

def _num(x, signed=True, size=None, bold=False) -> str:
    v = rv._f(x)
    col = INK if not signed else (GREEN if v > 0 else RED if v < 0 else INK)
    st = f"color:{col};" + (f"font-size:{size}px;" if size else "") + ("font-weight:700;" if bold else "")
    return f'<span style="{st}">{esc(money(x, signed))}</span>'


def _chip(text: str, colour: str) -> str:
    return (f'<span style="display:inline-block;margin:0 6px 6px 0;padding:3px 9px;border-radius:12px;'
            f'border:1px solid {LINE};background:{CARD};font-size:13px;color:{INK};white-space:nowrap">'
            f'<span style="color:{DOT.get(colour, MUTED)};font-size:14px">&#9679;</span> {esc(text)}</span>')


def _sev(sev: str) -> str:
    bg, fg = SEV_STYLE.get(sev, SEV_STYLE["P3"])
    return (f'<span style="display:inline-block;padding:1px 7px;border-radius:9px;background:{bg};color:{fg};'
            f'font-size:11px;font-weight:700;vertical-align:2px">{esc(sev)}</span>')


def _h2(text: str, count: Optional[int] = None) -> str:
    c = f' <span style="color:{MUTED};font-weight:400">({count})</span>' if count is not None else ""
    return (f'<div style="margin:26px 0 8px;font-size:13px;font-weight:700;letter-spacing:.06em;'
            f'text-transform:uppercase;color:{MUTED}">{esc(text)}{c}</div>')


def _card(inner: str, accent: str = LINE) -> str:
    return (f'<div style="background:{CARD};border:1px solid {LINE};border-left:4px solid {accent};'
            f'border-radius:10px;padding:14px 16px;margin:0 0 10px">{inner}</div>')


SECTION_RENAME = {"decisions for you": "Decisions in detail"}
_STAND_ORDER = {"needs your OK": 0, "open": 1, "shipped": 2, "fixed": 2, "closed": 3}


def _standing(r: dict) -> Tuple[str, str]:
    """(label, colour) for where a finding stands in the ledger now."""
    st = r.get("status") or ""
    if st in ("closed", "fixed-elsewhere", "wontfix", "reverted", "rejected"):
        return "closed", MUTED
    if st == "verified":
        return "fixed", GREEN
    if st == "shipped":
        return "shipped", GREEN
    if st in ("proposed", "approved") or (r.get("decision") and st not in rv.TERMINAL and st != "open"):
        return "needs your OK", BLUE
    if r.get("decision") and not st:
        return "needs your OK", BLUE
    return "open", AMBER


def self_line(ev: dict) -> str:
    """One line of the review's own score (evidence section 11)."""
    se = ev.get("self") or {}
    st = (se.get("record") or {}).get("stats") or {}
    if not st:
        return ""
    parts = [f"{st.get('items')} findings so far", f"{st.get('approved')} approved",
             f"{st.get('verified')} verified"]
    if st.get("false_positives"):
        parts.append(f"{st['false_positives']} false positive{'s' if st['false_positives'] != 1 else ''}")
    runs = se.get("runs") or []
    if runs and runs[0].get("minutes"):
        cost = f", ${rv._f(runs[0]['cost_usd']):.2f}" if runs[0].get("cost_usd") is not None else ""
        parts.append(f"last run {rv._f(runs[0]['minutes']):.0f} min{cost}")
    b = se.get("budget") or {}
    if rv._f(b.get("collect_pct")) >= 0.5:
        parts.append(f"data gathering at {rv._f(b['collect_pct']) * 100:.0f}% of its time limit")
    return "; ".join(parts) + "."


def render_compound(ctx: dict) -> str:
    """The block under the decision cards: what the review will do to get
    better, asked and answered every day (Jack 2026-11-26)."""
    comp = ctx.get("compound") or []
    ev = ctx.get("ev") or {}
    w = ((ev.get("self") or {}).get("watches")) or {}
    added = ((rv._load_json(os.path.join(day_dir(ctx["day"]), "ingested.json"), {}) or {}).get("watches") or {}).get("added") or []
    P = [_h2("Making the review better", len(comp))]
    line = self_line(ev)
    if line:
        P.append(f'<div style="margin:0 0 8px;font-size:13px;color:{MUTED}">{esc(line)}</div>')
    if not comp:
        P.append(_card(f'<span style="color:{AMBER}">The review did not answer its daily question today '
                       '(what else it should be doing to compound and improve itself).</span>', AMBER))
    fold = bool(ctx.get("fold_compound"))       # THE BUDGET: headlines and asks only
    for r in comp:
        inner = [f'<div style="font-size:15px;font-weight:700;margin-bottom:6px">{esc(r["headline"])}</div>']
        if r["why"] and not fold:
            inner.append(f'<div style="margin-bottom:6px">{inline(r["why"])}</div>')
        if r["fix"] and not fold:
            inner.append(f'<div style="margin-bottom:6px"><b>Change:</b> {inline(r["fix"])}</div>')
        if r["value"] and not fold:
            inner.append(f'<div style="margin-bottom:8px"><b>Worth:</b> {esc(r["value"])}</div>')
        if r.get("self_apply") and not r["decision"]:
            did = r.get("applied") or {"watch": "added a read-only check", "lesson": "filed a lesson",
                                         "playbook": "added a playbook rule"}.get(r["self_apply"], "")
            ids_ = f' ({", ".join(added)})' if r["self_apply"] == "watch" and added else ""
            inner.append(f'<div style="font-size:14px;color:{GREEN}">Done by the review itself: {esc(did)}{esc(ids_)}'
                         f'{" " + id_chip(r["id"]) if r["id"] else ""}</div>')
        else:
            idt = r["id"] or "(not filed)"
            inner.append(f'<div style="font-size:14px;color:{BLUE}">Build it: text '
                         f'<b style="white-space:nowrap">do {esc(idt)}</b></div>')
        P.append(_card("".join(inner), GREEN if (r.get("self_apply") and not r["decision"]) else BLUE))
    if w.get("firing") or w.get("errors"):
        rows = [f'<div style="padding:3px 0">{_sev(x.get("severity") or "P2")} {esc(x.get("title"))} '
                f'<span style="color:{MUTED};font-size:13px">({esc(x["id"])}: '
                f'{esc(x.get("error") or ("value " + str(x.get("value"))))})</span></div>'
                for x in (w.get("firing") or []) + (w.get("errors") or [])]
        P.append(_card(f'<div style="font-weight:700;margin-bottom:4px">The review\'s own checks firing</div>'
                       + "".join(rows), AMBER))
    if ctx.get("compound_backlog"):
        P.append(f'<div style="margin:0 0 8px;font-size:13px;color:{MUTED}">Earlier ideas still waiting: '
                 + "; ".join(f'{esc(b["headline"])} ({esc(b["id"])}, {b["age"]}d)' for b in ctx["compound_backlog"])
                 + '</div>')
    return "".join(P)


def ideas_line(ev: dict) -> str:
    """What the ideas engine looked at today (evidence section 15), one line."""
    idx = (ev or {}).get("ideas") or {}
    if idx.get("error"):
        return "The ideas scan failed today: " + _short(str(idx["error"]), 120)
    if not idx:
        return ""
    rd = idx.get("reads") or {}
    line = (f"{idx.get('series_scored') or 0} paying series the bot skips scored on the public tape "
            f"({len(rd.get('refreshed') or [])} refreshed today), {idx.get('blocks_tested') or 0} quote windows "
            f"tested, {len(idx.get('ideas') or [])} clear the bar, {len(idx.get('vetoed') or [])} vetoed.")
    # the second generator: the hours of the groups the bot already quotes
    qw = idx.get("quoted") or {}
    if qw.get("error"):
        line += " The quoted-windows scan failed: " + _short(str(qw["error"]), 100)
    elif qw.get("window"):
        w = qw["window"]
        n = qw.get("counts") or {}
        line += (f" On the groups it quotes: {qw.get('tested') or 0} hour blocks tested over {w.get('with_hours')} "
                 f"days, {n.get('stand_down', len(qw.get('stand_down') or []))} to stand down, "
                 f"{n.get('lean_in', len(qw.get('lean_in') or []))} to lean in, "
                 f"{n.get('losers', len(qw.get('losers') or []))} large losers within the noise.")
    return line


PASSES_SHOWN = 15


def unoffered_passes(ctx: dict) -> str:
    """The blocks that cleared the scan's bar and that no idea above names, biggest first: the
    review offered none of them, and the reader sees which (Jack 2026-12-21: "Why no new cheap
    books or night pilot suggestions": 12 cleared the bar, the review explained one, and the
    email gave only the count). '' when every pass is offered."""
    idx = (ctx.get("ev") or {}).get("ideas") or {}
    named = json.dumps((ctx.get("findings") or {}).get("ideas") or [])
    left = [x for x in idx.get("ideas") or [] if isinstance(x, dict) and x.get("series")
            and not re.search(rf"\b{re.escape(str(x['series']))}\b", named)]
    if not left:
        return ""
    left.sort(key=lambda x: -(x.get("net_total") or 0.0))
    bits = [f"{x['series']} {x.get('block')} ET +${rv._f(x.get('net')):,.2f} a window x {x.get('windows_left')}"
            + (" (has a stop)" if x.get("stopped") else "") for x in left[:PASSES_SHOWN]]
    more = f"; and {len(left) - PASSES_SHOWN} more" if len(left) > PASSES_SHOWN else ""
    return (f"Cleared the bar, not offered above ({len(left)}; the scan's own modelled net, and measured night "
            "pilots have read about a fifth of it): " + "; ".join(bits) + more
            + ". The reasons, where the review gave one, are in the attached full review.")


PLAN_CHECKS_SHOWN = 2


def plan_check_html(r: dict) -> str:
    """The card's unanswered plan checks, in amber: what the plan would get
    wrong against the code as written (imm_review.plan_checks)."""
    msgs = r.get("checks") or []
    if not msgs:
        return ""
    out = [f'<div style="margin-bottom:6px;color:{AMBER}"><b>Plan check:</b> {inline(_short(m, 240))}</div>'
           for m in msgs[:PLAN_CHECKS_SHOWN]]
    if len(msgs) > PLAN_CHECKS_SHOWN:
        out.append(f'<div style="margin-bottom:6px;font-size:12px;color:{MUTED}">and {len(msgs) - PLAN_CHECKS_SHOWN} '
                   f'more (plan_checks.json)</div>')
    return "".join(out)


def render_ideas(ctx: dict) -> str:
    """The block under the decision cards: farming ideas from the data, like
    the MLB nights pilot (Jack 2026-11-27; named for the farm since 2026-12-10:
    "my strategy is to profitably farm incentive rewards ... but propose farming
    ideas"). Each needs a yes: it is a pilot."""
    ideas = ctx.get("ideas") or []
    P = [_h2("Farming ideas", len(ideas))]
    line = ideas_line(ctx.get("ev") or {})
    if line:
        P.append(f'<div style="margin:0 0 8px;font-size:13px;color:{MUTED}">{esc(line)}</div>')
    if not ideas:
        P.append(_card(f'<span style="color:{MUTED}">No farming idea worth a pilot today.</span>', LINE))
    skipped = unoffered_passes(ctx)
    if skipped:
        P.append(f'<div style="margin:0 0 8px;font-size:13px;color:{AMBER}">{esc(skipped)}</div>')
    fold = bool(ctx.get("fold_ideas"))          # THE BUDGET: headlines, plan checks and asks only
    for r in ideas:
        idt = r["id"] or "(not filed)"
        inner = [f'<div style="font-size:15px;font-weight:700;margin-bottom:6px">{esc(r["headline"])}</div>']
        if r["why"] and not fold:
            inner.append(f'<div style="margin-bottom:6px">{inline(r["why"])}</div>')
        if r["fix"] and not fold:
            inner.append(f'<div style="margin-bottom:6px"><b>The pilot:</b> {inline(r["fix"])}</div>')
        if r["value"] and not fold:
            inner.append(f'<div style="margin-bottom:8px"><b>Worth:</b> {esc(r["value"])}</div>')
        inner.append(plan_check_html(r))
        inner.append(f'<div style="font-size:14px;color:{BLUE}">Run the pilot: text '
                     f'<b style="white-space:nowrap">do {esc(idt)}</b></div>'
                     f'<div style="font-size:12px;color:{MUTED}">or text '
                     f'<span style="white-space:nowrap">no {esc(idt)}</span> to drop it</div>')
        P.append(_card("".join(inner), BLUE))
    if ctx.get("idea_backlog"):
        P.append(f'<div style="margin:0 0 8px;font-size:13px;color:{MUTED}">Earlier ideas still waiting: '
                 + "; ".join(f'{esc(b["headline"])} ({esc(b["id"])}, {b["age"]}d)' for b in ctx["idea_backlog"])
                 + '</div>')
    return "".join(P)


def tests_view(ctx: dict) -> Tuple[List[dict], dict, Optional[str]]:
    """The running tests (evidence section 1c) beside the review's call on each
    (findings.json "tests"), and the new test it offers ("tests_next": the idea's
    ledger id, or why none): (rows, next, the next idea's id or None)."""
    te = (ctx.get("ev") or {}).get("tests") or {}
    f = ctx.get("findings") or {}
    calls = {str(c.get("key")): c for c in f.get("tests") or [] if isinstance(c, dict) and c.get("key")}
    nxt = f.get("tests_next") if isinstance(f.get("tests_next"), dict) else {}
    ids = {r["fp"]: r["id"] for r in ctx.get("ideas") or [] if r.get("fp")}
    rows = []
    for r in te.get("tests") or []:
        si = r.get("since") or {}
        rec = (f"{money(si.get('net'))} over {si.get('days', 0)} days since {str(r.get('since_from') or '')[5:]} "
               f"(rewards {money(si.get('rew'))} modelled, trading {money(si.get('pnl'))} measured)"
               if r.get("since_from") else "no record yet")
        if r.get("per_day_7") is not None:
            rec += f"; last 7 days {money(r['per_day_7'])}/day" + (
                f" against {money(r['per_day_before'])}/day before" if r.get("per_day_before") is not None else "")
        if r.get("record"):           # a live A/B's own score (imm_tox_ab_report.review_rows)
            rec = str(r["record"])
        if ONCE and r["key"] in DIGEST_TESTS:
            rec = "results: the 7:05 portfolio digest, Live A/B tests"
        c = calls.get(r["key"])
        idea = rv._slug(str((c or {}).get("idea") or ""))
        rows.append({"label": r["label"], "status": r.get("status") or "?",
                     "ends": rv._until_words(r["until"]) if r.get("until") else "no end date",
                     "record": rec, "call": str((c or {}).get("call") or "").upper(),
                     "why": str((c or {}).get("why") or ""), "suggestion": str((c or {}).get("suggestion") or ""),
                     "idea_id": ids.get(idea) or (idea or None), "missing": c is None})
    nid = ids.get(rv._slug(str(nxt.get("idea") or ""))) or (nxt.get("idea") or None)
    return rows, nxt, nid


def render_tests(ctx: dict) -> str:
    """Every running test with the review's call on it, then the new test it
    offers (evidence section 1c; Jack 2026-12-14: "is the bot coming up with new
    ideas to test? and suggestions on improving the existing test? it should").
    A running test with no call reads NO CALL in red, as a flag not raised does."""
    rows, nxt, nid = tests_view(ctx)
    if not rows and not nxt:
        return ""
    P = [_h2("Running tests", len(rows))]
    for r in rows:
        inner = [f'<div style="font-size:15px;font-weight:700;margin-bottom:4px">{esc(r["label"])} '
                 f'<span style="font-weight:400;color:{MUTED}">({esc(r["status"])}; ends {esc(r["ends"])})</span>'
                 f'</div><div style="margin-bottom:6px;font-size:13px">{esc(r["record"])}</div>']
        if r["missing"]:
            inner.append(f'<b style="color:{RED}">NO CALL by the review</b>')
        else:
            inner.append(f'<div><b>{esc(r["call"])}:</b> {inline(r["why"])}</div>')
            if r["suggestion"]:
                inner.append(f'<div style="margin-top:4px"><b>Suggestion:</b> {inline(r["suggestion"])}</div>')
            if r["idea_id"]:
                inner.append(f'<div style="font-size:14px;color:{BLUE};margin-top:6px">Its plan: idea '
                             f'<b style="white-space:nowrap">{esc(r["idea_id"])}</b> under Farming ideas</div>')
        P.append(_card("".join(inner), RED if r["missing"] else BLUE))
    if nid:
        P.append(f'<div style="margin:0 0 8px;font-size:13px">New test offered today: idea <b>{esc(nid)}</b> '
                 'under Farming ideas.</div>')
    elif nxt.get("why_none"):
        P.append(f'<div style="margin:0 0 8px;font-size:13px;color:{MUTED}">No new test today: '
                 f'{inline(str(nxt["why_none"]))}</div>')
    else:
        P.append(f'<div style="margin:0 0 8px;font-size:13px;color:{RED}"><b>The review offered no new test and '
                 'did not say why.</b></div>')
    return "".join(P)


def tests_text(ctx: dict) -> List[str]:
    rows, nxt, nid = tests_view(ctx)
    if not rows and not nxt:
        return []
    L = ["", f"RUNNING TESTS ({len(rows)})"]
    for r in rows:
        L.append(f"- {r['label']} ({r['status']}; ends {r['ends']}): {r['record']}")
        L.append("   NO CALL by the review" if r["missing"] else f"   {r['call']}: {r['why']}"
                 + (f" Suggestion: {r['suggestion']}" if r["suggestion"] else "")
                 + (f" (idea {r['idea_id']})" if r["idea_id"] else ""))
    L.append(f"New test offered today: idea {nid}" if nid else
             f"No new test today: {nxt['why_none']}" if nxt.get("why_none") else
             "The review offered no new test and did not say why.")
    return L


def _cheap_day(iso) -> str:
    """'Nov 7, 2028' from an ISO time; '?' when it does not parse."""
    try:
        d = date.fromisoformat(str(iso)[:10])
    except ValueError:
        return "?"
    return f"{d:%b} {d.day}, {d.year}"


def _cheap_hz(c: dict) -> str:
    lo, hi = _cheap_day(c.get("horizon_min")), _cheap_day(c.get("horizon_max"))
    return lo + (f" to {hi}" if hi != lo else "")


CHEAP_HOW = ("Could it settle tomorrow: a proof, an announcement, a signing, a transfer? Then it is not truly "
             "far (your 11/08 call on KXPNP, P vs NP before 2028). A headless Claude makes that call first "
             "(scheduled and slow pass; sudden and soon are left out); Kalshi's dates and its early-close flag "
             "cannot.")


def _cheap_at(ts) -> str:
    """'Sun Dec 6 08:30' (ET) from a timestamp; '?' without one."""
    if ts is None:
        return "?"
    d = datetime.fromtimestamp(rv._f(ts), rv.ET)
    return f"{d:%a %b} {d.day} {d:%H:%M}"


def cheap_counts(ev: dict) -> Tuple[int, int, int]:
    """(new, waiting, new left out) in evidence section 6d; zeros when it is not there."""
    ca = (ev or {}).get("cheap") or {}
    return len(ca.get("new") or []), int(rv._f(ca.get("n_waiting"))), len(ca.get("out_new") or [])


def render_next7(ctx: dict) -> str:
    """The next 7 days (evidence section 1d, imm_next7.py; Jack 2026-12-28): what
    settles in the bot's book with the dollars at risk, the programs that end, the
    dated tests and re-checks. Mechanical, from evidence.json. Nothing when the
    section was not collected."""
    n7 = (ctx.get("ev") or {}).get("next7")
    if n7 is None:
        return ""
    head = _h2("The next 7 days")
    if n7.get("error"):
        return head + _card(f'<span style="color:{AMBER}">Not built ({esc(n7["error"])}).</span>', AMBER)
    return head + _card(imm_next7.html(n7, brief=bool(ctx.get("fold_next7")), muted=MUTED, line=LINE, zebra=ZEBRA))


def next7_text(ctx: dict) -> List[str]:
    n7 = (ctx.get("ev") or {}).get("next7")
    if n7 is None:
        return []
    return ["", "THE NEXT 7 DAYS"] + ([f"Not built ({n7['error']})."] if n7.get("error") else imm_next7.text(n7))


def _paid(ctx: dict) -> Optional[Tuple[Optional[dict], str]]:
    """(the calibration's `recent` block, the day this email goes out), or None when
    switched off or the evidence has no calibration at all."""
    cal = ((ctx.get("ev") or {}).get("scorecard") or {}).get("calibration")
    return (cal.get("recent"), (ctx["day"] + timedelta(days=1)).isoformat()) if PAID and cal else None


def render_paid(ctx: dict) -> str:
    """Rewards paid against modelled, by finished program period (evidence section 1,
    imm_rewards_paid.py; Jack 2026-12-28)."""
    p = _paid(ctx)
    return "" if p is None else (_h2("Rewards paid against modelled")
                                 + _card(imm_rewards_paid.html(*p, brief=bool(ctx.get("fold_paid")), muted=MUTED,
                                                               line=LINE)))


def paid_text(ctx: dict) -> List[str]:
    p = _paid(ctx)
    return [] if p is None else ["", "REWARDS PAID AGAINST MODELLED"] + imm_rewards_paid.text(*p)


def render_cheap(ctx: dict) -> str:
    """The cheap-side books' far-dated series for Jack's OK (evidence section
    6d; Jack 2026-12-06: "bring 'cheap book suggestions for you to approve'
    into the daily review email so its centralized"), as the cheap-side email
    showed them until 12/06. Mechanical, from evidence.json: never one of the
    3 decision cards. Nothing when the section was not collected."""
    ca = (ctx.get("ev") or {}).get("cheap")
    if ca is None:
        return ""
    new, waiting, out_new = ca.get("new") or [], ca.get("waiting") or [], ca.get("out_new") or []
    P = [_h2("Cheap-side books: series for your OK", len(new))]
    if ca.get("error"):
        P.append(_card(f'<span style="color:{AMBER}">The daily check could not be read ({esc(ca["error"])}).</span>',
                       AMBER))
        return "".join(P)
    if ca.get("missing"):
        P.append(_card(f'<span style="color:{AMBER}">The daily check has not run: run-logs/cheap-scan/discover.json '
                       f'is missing (task KL cheap-report, 08:30 ET).</span>', AMBER))
        return "".join(P)
    head = (f'{len(new)} new, {int(rv._f(ca.get("n_waiting")))} waiting'
            + (" (in the list at the top)" if waiting and ctx.get("waitlist") is not None else "")
            + (f', {len(out_new)} left out as able to settle soon' if out_new else "")
            + f' &middot; checked {esc(_cheap_at(ca.get("at")))} ET, {int(rv._f(ca.get("books"))):,} '
              f'far books outside the list\'s {int(rv._f(ca.get("watching")))} series'
            + (f' &middot; <b style="color:{RED}">STALE, {rv._f(ca.get("age_h")):.0f}h old</b>' if ca.get("stale") else "")
            + (f' &middot; {len(ca["decided"])} approved or rejected since' if ca.get("decided") else ""))
    P.append(f'<div style="margin:0 0 8px;font-size:13px;color:{MUTED}">{head}</div>')
    if not (new or waiting or out_new):
        seen = ca.get("out_seen") or []
        P.append(_card(f'<span style="color:{MUTED}">None waiting: no other series has a far-dated market where a '
                       f'1-2c rung projects ${rv._f(ca.get("bar"), 1.1):.2f} by its program end at '
                       f'${rv._f(ca.get("max_usd"), 100):,.0f} a market'
                       + (f' and the timing check passes ({len(seen)} left out in an earlier email: '
                          f'{esc(", ".join(seen))})' if seen else "") + '.</span>', LINE))
        return "".join(P)
    for c in new:
        s = esc(c.get("series"))
        inner = [f'<div style="font-size:15px;font-weight:700;margin-bottom:2px"><span style="color:{GREEN}">NEW</span> '
                 f'{s}</div>',
                 f'<div style="font-size:13px;color:{MUTED};margin-bottom:6px">{esc(c.get("title"))}'
                 + (f' [{esc(c["category"])}]' if c.get("category") else "") + '</div>',
                 f'<div style="margin-bottom:4px">{c.get("n_list")} market{"s" if c.get("n_list") != 1 else ""} pay '
                 f'<b>${rv._f(c.get("usd_day")):.2f} a day</b> (modelled), ${rv._f(c.get("proj")):.2f} by the program '
                 f'end {esc(_cheap_day(c.get("program_end")))}; ${rv._f(c.get("risk")):,.0f} if every rung fills</div>',
                 f'<div style="margin-bottom:4px">Kalshi dates it {esc(_cheap_hz(c))}'
                 + "".join(f"; {esc(x)}" for x in (
                     f'{c["yours"]} more with your orders there' if c.get("yours") else "",
                     f'{c["bot_more"]} more the bot already earns on' if c.get("bot_more") else "") if x) + '</div>']
        if c.get("timing"):
            inner.append(f'<div style="margin-bottom:4px"><b>Timing check:</b> {esc(str(c["timing"]).upper())} '
                         f'&middot; {esc(c.get("timing_why") or "-")}</div>')
        else:
            inner.append(f'<div style="margin-bottom:4px;color:{AMBER}"><b>Timing check: NOT CHECKED</b> '
                         f'({esc(c.get("timing_err") or "no call")}): judge it yourself</div>')
        if c.get("early"):
            inner.append(f'<div style="font-size:13px;color:{MUTED};margin-bottom:4px">Kalshi on an early close: '
                         f'"{esc(c["early"])}"</div>')
        for m in c.get("top") or []:
            inner.append(f'<div style="font-size:13px;color:{MUTED}">{esc(m.get("ticker"))} ({esc(m.get("sub"))}): '
                         f'{esc(str(m.get("side") or "").upper())} bid {esc(m.get("px"))}c x {int(rv._f(m.get("size"))):,}, '
                         f'{rv._f(m.get("share")) * 100:.0f}% of its side, ${rv._f(m.get("usd_day")):.2f} a day</div>')
        inner.append(f'<div style="font-size:14px;color:{BLUE};margin-top:8px">Approve: tell Claude '
                     f'<b style="white-space:nowrap">approve {s} for the cheap-side books</b></div>'
                     f'<div style="font-size:12px;color:{MUTED}">or <span style="white-space:nowrap">reject {s}</span> '
                     f'to stop seeing it</div>')
        P.append(_card("".join(inner), BLUE))
    if waiting and ctx.get("waitlist") is None:             # else each is a row of the list at the top
        more = int(rv._f(ca.get("n_waiting"))) - len(waiting)
        P.append(_card(f'<div style="font-size:13px;font-weight:600;margin-bottom:4px">Still waiting on you</div>'
                       + "".join(f'<div style="padding:2px 0">{esc(c.get("series"))} <span style="color:{MUTED};'
                                 f'font-size:13px">{esc(_short(c.get("title"), 60))}: {c.get("n_list")} pay '
                                 f'${rv._f(c.get("usd_day")):.2f} a day; since {esc(_cheap_day(c.get("first_seen")))}'
                                 f'</span></div>' for c in waiting)
                       + (f'<div style="font-size:12px;color:{MUTED}">and {more} more '
                          f'(run-logs/cheap-scan/discover.json)</div>' if more > 0 else "")))
    if out_new:
        P.append(f'<div style="margin:0 0 8px;font-size:13px;color:{MUTED}">Left out by the timing check (it can '
                 f'settle before 6 months; say "approve &lt;series&gt;" to overrule): ' + "; ".join(
                     f'{esc(c.get("series"))}, {esc(_short(c.get("title"), 60))} ({esc(c.get("timing"))}: '
                     f'{esc(c.get("timing_why") or "-")}; ${rv._f(c.get("usd_day")):.2f} a day)' for c in out_new)
                 + '.</div>')
    P.append(f'<div style="margin:0 0 8px;font-size:12px;color:{MUTED}">{esc(CHEAP_HOW)}</div>')
    return "".join(P)


def cheap_text(ctx: dict) -> List[str]:
    """render_cheap as plain text."""
    ca = (ctx.get("ev") or {}).get("cheap")
    if ca is None:
        return []
    new, waiting, out_new = ca.get("new") or [], ca.get("waiting") or [], ca.get("out_new") or []
    L = ["", f"CHEAP-SIDE BOOKS: SERIES FOR YOUR OK ({len(new)} new, {int(rv._f(ca.get('n_waiting')))} waiting)"]
    if ca.get("error"):
        return L + [f"The daily check could not be read ({ca['error']})."]
    if ca.get("missing"):
        return L + ["The daily check has not run: run-logs/cheap-scan/discover.json is missing."]
    if ca.get("stale"):
        L.append(f"STALE: the check is {rv._f(ca.get('age_h')):.0f}h old.")
    if not (new or waiting or out_new):
        L.append("None waiting.")
    for c in new:
        L.append(f"- NEW {c.get('series')} -- {c.get('title')}: {c.get('n_list')} pay ${rv._f(c.get('usd_day')):.2f}/day "
                 f"(modelled), ${rv._f(c.get('risk')):,.0f} if every rung fills; Kalshi dates it {_cheap_hz(c)}; timing "
                 + (f"{str(c['timing']).upper()} ({c.get('timing_why') or '-'})" if c.get("timing")
                    else f"NOT CHECKED ({c.get('timing_err') or 'no call'})"))
        L.append(f"   Approve: tell Claude \"approve {c.get('series')} for the cheap-side books\"")
    for c in waiting:
        L.append(f"- waiting since {_cheap_day(c.get('first_seen'))}: {c.get('series')} -- "
                 f"{_short(c.get('title'), 60)}: ${rv._f(c.get('usd_day')):.2f}/day")
    for c in out_new:
        L.append(f"- left out ({c.get('timing')}: {c.get('timing_why') or '-'}): {c.get('series')}; "
                 f"say \"approve {c.get('series')}\" to overrule")
    return L


CHANGE_SHOW = 8
CHANGE_SHOW_WORSE = 5        # on a day with more readouts than fit: 5 that look worse, then 3 better
_CALL_COLOUR = {"better": GREEN, "new, better": GREEN, "worse": RED, "new, worse": RED}
_VERDICT_COLOUR = {"worked": GREEN, "hurt": RED, "no-effect": MUTED, "inconclusive": AMBER, "extend": AMBER}


def _change_side(r: dict) -> str:
    """worse / better / other, by the review's verdict when there is one."""
    if r.get("verdict") in ("hurt", "worked"):
        return "worse" if r["verdict"] == "hurt" else "better"
    c = r.get("call") or ""
    return "worse" if c.endswith("worse") else ("better" if c.endswith("better") else "other")


def pick_changes(rows: List[dict], n: int = CHANGE_SHOW) -> List[dict]:
    """The rows the email shows: all of them when they fit; else up to 5 that
    look worse and then the better ones, in the evidence's order, topped up with
    the rest. The first back-fill (199 readouts) otherwise showed 8 worse rows."""
    if len(rows) <= n:
        return list(rows)
    worse = [r for r in rows if _change_side(r) == "worse"][:CHANGE_SHOW_WORSE]
    better = [r for r in rows if _change_side(r) == "better"][:n - len(worse)]
    pick = worse + better
    pick += [r for r in rows if not any(r is p for p in pick)][:n - len(pick)]
    return [r for r in rows if any(r is p for p in pick)]


CHANGE_SHOW_FOLDED = 3      # THE BUDGET: the readouts that look worse, no more than this


def changes_shown(ctx: dict) -> List[dict]:
    """The readouts the card shows: pick_changes, or once the budget folds the card
    (ctx "fold_changes") only the ones that look worse, at most CHANGE_SHOW_FOLDED."""
    rows = ctx.get("change_rows") or []
    if ctx.get("fold_changes"):
        return [r for r in rows if _change_side(r) == "worse"][:CHANGE_SHOW_FOLDED]
    return pick_changes(rows)


def _short_day(iso: str) -> str:
    try:
        return _dow(date.fromisoformat(iso))
    except (TypeError, ValueError):
        return str(iso or "")


def render_changes(ctx: dict) -> str:
    """Every IMM change read out 7 days after it went live (evidence section 12,
    Jack 2026-11-26): the biggest moves first, each with the review's verdict."""
    ev = ctx.get("ev") or {}
    rg = ev.get("registry") or {}
    if not rg or rg.get("error"):
        return ""
    rows = ctx.get("change_rows") or []
    n = int(rv._f(rg.get("n_readouts"))) - int(rv._f(rg.get("n_merged")))
    P = [_h2(f"Changes measured at {rv.REGISTRY_DAYS} days", n)]
    sy = rg.get("sync") or {}
    nd = rg.get("next_due") or []
    line = (f"Every change to the bot is measured {rv.REGISTRY_DAYS} days after it went live: the "
            f"{rv.REGISTRY_DAYS} days after against the {rv.REGISTRY_DAYS} before, on the markets it names "
            "(before/after, not proof). Better or worse means it beat chance after allowing for how many "
            "changes were tested together. ")
    if sy.get("first"):
        line += (f"First readout: every change since {sy.get('since')} measured at once ({n} distinct "
                 "readouts); the biggest moves are below. ")
    line += (f"{int(rv._f(rg.get('n_went_live')))} went live yesterday; {int(rv._f(rg.get('in_window')))} are "
             f"inside their {rv.REGISTRY_DAYS} days"
             + (f"; next readouts {_short_day(nd[0][0])} ({nd[0][1]})" if nd else "") + ".")
    P.append(f'<div style="margin:0 0 8px;font-size:13px;color:{MUTED}">{esc(line)}</div>')
    if rows:
        inner = []
        shown = changes_shown(ctx)
        for i, r in enumerate(shown):
            top = "" if i == 0 else f"border-top:1px solid {LINE};padding-top:10px;"
            d = r["delta"] or {}
            more = f' <span style="color:{MUTED};font-size:12px">(+{r["more"]} more)</span>' if r["more"] else ""
            t = "" if r.get("p") is None else (", p < 0.001" if rv._f(r["p"]) < 0.001
                                               else f", p {rv._f(r['p']):.3f}".rstrip("0").rstrip("."))
            sup = r.get("supply")
            sup_t = "" if sup is None or 0.8 <= rv._f(sup) <= 1.25 else f" &middot; program pool x{rv._f(sup):.1f}"
            call_col = _CALL_COLOUR.get(r["call"], MUTED)
            verdict = ""
            if r["verdict"]:
                verdict = (f'<div style="margin-top:4px;font-size:14px"><b style="color:'
                           f'{_VERDICT_COLOUR.get(r["verdict"], INK)}">Review: {esc(r["verdict"])}</b>'
                           f'{" &mdash; " + inline(r["note"]) if r["note"] else ""}</div>')
            metric = "" if r["metric"] == "net" else (f' <span style="font-size:12px;color:{MUTED}">'
                                                       f'(judged on {esc(r["metric"])})</span>')
            if r["call"].endswith("no clear change") and r.get("mde") is not None:
                metric += (f' <span style="font-size:12px;color:{MUTED};font-weight:400">(this test only sees '
                           f'moves over {esc(money(r["mde"], False))}/day)</span>')
            inner.append(
                f'<div style="{top}margin-bottom:10px">'
                f'<div style="font-weight:700">{esc(r["title"])}{more}</div>'
                f'<div style="font-size:13px;color:{MUTED}">Live {esc(_short_day(r["split"]))} &middot; '
                f'{esc(_short(r["scope"], 70))}{"".join(" " + id_chip(x) for x in r["ids"][:2])}</div>'
                f'<div style="font-size:14px">Net {_num(r["before"])} &rarr; {_num(r["after"])} a day '
                f'({_num(d.get("net"))}{esc(t)}) &middot; rewards {_num(d.get("rew"))} &middot; trading '
                f'{_num(d.get("pnl"))}{sup_t}</div>'
                f'<div style="font-size:13px;font-weight:600;color:{call_col}">{esc(r["call"])}{metric}</div>'
                f'{verdict}</div>')
        if ctx.get("fold_changes") and n > len(shown):
            inner.append(f'<div style="font-size:12px;color:{MUTED}">and {n - len(shown)} more: the attached '
                         'full review and the evidence pack (section 12)</div>')
        elif n > CHANGE_SHOW:
            inner.append(f'<div style="font-size:12px;color:{MUTED}">and {n - CHANGE_SHOW} more in the '
                         'evidence pack (section 12)</div>')
        P.append(_card("".join(inner)))
    warns = rg.get("warnings") or []
    if warns:
        P.append(_card(f'<div style="font-weight:700;margin-bottom:4px;color:{AMBER}">Down hard already '
                       f'(before day {rv.REGISTRY_DAYS})</div>'
                       + "".join(f'<div style="padding:3px 0">{esc(_change_title(w.get("subject"), 90))}: '
                                 f'{esc(w.get("metric"))} {_num(w.get("before"))} &rarr; {_num(w.get("after"))} '
                                 f'a day over {int(rv._f(w.get("after_days")))} days</div>' for w in warns[:5]),
                       AMBER))
    P.append(render_since_live(rg.get("since_live") or {}))
    return "".join(P)


def render_since_live(sl: dict) -> str:
    """The changes live in the last few days that are losing or picked off from
    their first day (evidence section 12 'Since it went live', R-261126-07): the
    7-day readouts and the 2-day early warnings never look at the live day."""
    flagged = [r for r in (sl.get("rows") or []) if r.get("flags")]
    if not flagged:
        return ""
    lines = []
    for r in flagged[:5]:
        subjects = r.get("subjects") or [", ".join(r.get("keys") or [])]
        title = esc(_change_title(subjects[0], 90))
        more = len(r.get("keys") or []) - 1
        if more > 0:
            title += f" (+{more} more)"
        chips = "".join(" " + id_chip(x) for x in (r.get("ids") or [])[:2])
        first = " on its first day" if int(rv._f(r.get("days"))) == 1 else ""
        detail = (f"Net {_num(r.get('net'))} since {esc(r.get('live'))} ET{first} "
                  f"(usual {_num(r.get('usual_day'))} a day)")
        if r.get("mt_c") is not None:
            detail += f" &middot; fills marked {esc('%+.1fc' % rv._f(r['mt_c']))} a contract to date"
        big = r.get("largest") or {}
        if big:   # cost, mark, unrealized, at risk: never a bare "@ mark" (R-261128-05)
            detail += f" &middot; biggest position {esc(rv._pos_str(big))}"
        flags = esc(", ".join(r.get("flags") or []))
        lines.append(f'<div style="padding:4px 0"><b>{title}</b>{chips}'
                     f'<div style="font-size:14px">{detail} &middot; <b style="color:{AMBER}">{flags}</b>'
                     f'</div></div>')
    return _card(f'<div style="font-weight:700;margin-bottom:4px;color:{AMBER}">Losing since it went live '
                 f'(changes from the last {rv.SINCE_LIVE_DAYS} days)</div>' + "".join(lines), AMBER)


# ---------------------------------------------------------------------------
# THE BUDGET (module doc): the page fits under Gmail's clip, and nothing it
# folds is lost
# ---------------------------------------------------------------------------
# The 12/05 and 12/06 emails were 112-113 KB of HTML; Gmail hides a message's
# tail past ~102 KB behind "[Message clipped]". The only guard was one fold
# (the strategy card's tables) tried at 100,000 characters. Now every page is
# measured in UTF-8 bytes against EMAIL_BUDGET and folds, in this order, until
# it fits -- the parts a phone read needs least first, each folded part whole in
# the attached full review:
#   1. the strategy card's family and hour tables (also in the evidence pack, 1b),
#      then the next 7 days' settlements, to one row a day (1d), then the rewards
#      paid against modelled, to their totals (1)
#   2. the green health checks, as one chip
#   3. the found-today rows already shipped, fixed or closed
#   4. the edge-watch table, as one line
#   5. the 7-day readouts, to the ones that look worse (at most 3)
#   6. the review's sections, one at a time, as their first sentence:
#      FOLD_SECTIONS_FIRST, then any other by size, then FOLD_SECTIONS_LAST
#   7. the why / change / worth lines of the review-improvement items, then of
#      the farming ideas, then of the north-star steps (with the gap review cut
#      to its first sentence) -- every headline and "do R-..." line stays
#   8. last, "Decisions for you", then the reasoning in the decision cards: each
#      card keeps its headline, its short why and fix, and its "do R-..." line
# A fallback page (no analysis) first folds the evidence pack's sections from
# the end: the pack is attached whole anyway. Never folded: the header and
# verdict, the "Waiting on you" list, the flags, the decision cards and the
# cheap-side series for an OK. A page still over the budget after
# every fold says so in red at the top.
FOLD_SECTIONS_FIRST = ("the moat", "data and logging", "how the review gets better", "did past changes work",
                       "farming ideas", "trading ideas", "this week", "missed markets", "bugs and system health")
# "trading ideas": the review.md heading before 2026-12-10, so an older day still folds the same
FOLD_SECTIONS_LAST = ("what happened",)
FOLD_SECTIONS_NEVER = ("waiting",)             # a heading holding this never folds
FOLD_SECTIONS_DECISIONS = ("decision",)        # ...and these only at the very end
FOUND_KEPT = ("needs your OK", "open")         # the found-today rows the fold keeps


def page_bytes(page: str) -> int:
    """What Gmail's clip counts: bytes of the HTML as sent (UTF-8), not characters."""
    return len(page.encode("utf-8"))


def _teaser(md: str, n: int = 160) -> str:
    """A folded section's first sentence: its first line of prose (not a table,
    a heading, a fence or a rule), list markers off."""
    for line in str(md or "").replace("\r\n", "\n").split("\n"):
        s = line.strip()
        if not s or s.startswith(("|", "#", "```")) or _RULE.match(s):
            continue
        m = _LIST.match(s)
        return _first_sentence(m.group(3) if m else s, n)
    return ""


def evidence_sections(ctx: dict) -> List[Tuple[str, str]]:
    """The fallback page's evidence pack, (heading, rendered block) per section,
    rendered once per build (the budget re-renders the page)."""
    if ctx.get("_ev_secs") is None:
        _t, _i, secs = split_review(_read(os.path.join(day_dir(ctx["day"]), "evidence.md")))
        ctx["_ev_secs"] = [(h, _h2(h) + _card(md_html(b))) for h, b in secs]
    return ctx["_ev_secs"]


def render_fold_note(ctx: dict) -> str:
    """The line under the verdict that names what the budget folded, and the
    red one when the page is still over it."""
    labels = ctx.get("fold_labels") or {}
    out = ""
    if labels:
        full = any(k != "evidence" for k in labels)
        out += (f'<div style="margin:10px 0 0;font-size:13px;color:{MUTED}">Shortened to stay under Gmail\'s '
                f'size clip: {esc("; ".join(labels.values()))}.'
                + (" Everything is in the attached full review." if full else "") + '</div>')
    if ctx.get("over_budget"):
        out += (f'<div style="margin:6px 0 0;font-size:13px;font-weight:700;color:{RED}">Still past the email\'s '
                f'size budget after every fold: if Gmail cuts it off, the attached full review has all of it.</div>')
    return out


def _section_key(head: str) -> str:
    return str(head or "").strip().lower()


def _fold_section_order(ctx: dict) -> List[str]:
    """The review sections the budget may fold, in its order (FOLD ORDER 6 and 8)."""
    secs = [(h, b) for h, b in ctx.get("sections") or [] if b.strip()
            and not any(w in _section_key(h) for w in FOLD_SECTIONS_NEVER)]
    dec = [h for h, _b in secs if any(w in _section_key(h) for w in FOLD_SECTIONS_DECISIONS)]
    secs = [(h, b) for h, b in secs if h not in dec]
    first = [h for p in FOLD_SECTIONS_FIRST for h, _b in secs if _section_key(h).startswith(p)]
    last = [h for p in FOLD_SECTIONS_LAST for h, _b in secs if _section_key(h).startswith(p)]
    rest = sorted((x for x in secs if x[0] not in first + last), key=lambda x: -len(x[1]))
    order = []
    for h in first + [h for h, _b in rest] + last + dec:
        if h not in order:
            order.append(h)
    return order


def _fold(ctx: dict, key: str, label: str) -> bool:
    ctx.setdefault("fold_labels", {})[key] = label
    return True


def _fold_books(ctx: dict) -> bool:
    bk = (ctx.get("ev") or {}).get("books") or {}
    if ctx.get("books_compact") or bk.get("error") or not (
            bk.get("families") or (bk.get("time_of_day") or {}).get("blocks")):
        return False
    ctx["books_compact"] = True
    return _fold(ctx, "books", "the strategy card's family and hour tables")


def _fold_next7(ctx: dict) -> bool:
    days = (((ctx.get("ev") or {}).get("next7") or {}).get("settle") or {}).get("days")
    if ctx.get("fold_next7") or not days:
        return False
    ctx["fold_next7"] = True
    return _fold(ctx, "next7", "the next 7 days' settlements, to one row a day")


def _fold_paid(ctx: dict) -> bool:
    p = _paid(ctx)
    if ctx.get("fold_paid") or p is None or not (p[0] or {}).get("ratio"):
        return False
    ctx["fold_paid"] = True
    return _fold(ctx, "paid", "rewards paid against modelled, to the totals")


def _fold_health(ctx: dict) -> bool:
    greens = sum(1 for _t, c in health_checks(ctx.get("ev") or {}) if c == "green")
    if ctx.get("fold_health") or greens < 2:
        return False
    ctx["fold_health"] = True
    return _fold(ctx, "health", f"the {greens} green health checks")


def _fold_found(ctx: dict) -> bool:
    n = sum(1 for r in ctx.get("rows") or [] if _standing(r)[0] not in FOUND_KEPT)
    if ctx.get("fold_found") or not n:
        return False
    ctx["fold_found"] = True
    return _fold(ctx, "found", f"{n} finding{'s' if n != 1 else ''} already shipped, fixed or closed")


def _fold_edge(ctx: dict) -> bool:
    ev = ctx.get("ev") or {}
    if (ctx.get("fold_edge") or not (ev.get("moat") or {}).get("edge")
            or not (ev.get("scorecard") or {}).get("day_totals")):       # the table shows only beside the numbers
        return False
    ctx["fold_edge"] = True
    return _fold(ctx, "edge", "the edge-watch table")


def _fold_changes(ctx: dict) -> bool:
    if ctx.get("fold_changes"):
        return False
    before = len(changes_shown(ctx))
    ctx["fold_changes"] = True
    n = before - len(changes_shown(ctx))
    if n <= 0:
        ctx["fold_changes"] = False
        return False
    return _fold(ctx, "changes", f"{n} of the {rv.REGISTRY_DAYS}-day change readouts")


def _fold_section(ctx: dict, head: str) -> bool:
    fs = ctx.setdefault("fold_sections", [])
    if head in fs:
        return False
    fs.append(head)
    names = [section_title(ctx, h) for h in fs]
    return _fold(ctx, "sections", f"{len(fs)} of the review's sections ({', '.join(names)})")


def _fold_detail(ctx: dict, key: str, what: str) -> bool:
    rows = ctx.get(key) or []
    if ctx.get(f"fold_{key}") or not any(r.get("why") or r.get("fix") or r.get("value") for r in rows):
        return False
    ctx[f"fold_{key}"] = True
    return _fold(ctx, key, what)


def _fold_decisions(ctx: dict) -> bool:
    if ctx.get("fold_decisions") or not any(r.get("detail") for r in ctx.get("decisions") or []):
        return False
    ctx["fold_decisions"] = True
    return _fold(ctx, "decisions", "the decision cards' reasoning, to a short why and fix")


def _fold_northstar(ctx: dict) -> bool:
    steps = ctx.get("northstar") or []
    if ctx.get("fold_northstar") or not (ctx.get("ns_section") or any(
            r.get("why") or r.get("fix") or r.get("value") for r in steps)):
        return False
    ctx["fold_northstar"] = True
    return _fold(ctx, "northstar", "the north-star gap review past its first sentence and its steps' detail")


def _fold_evidence(ctx: dict) -> bool:
    n, secs = int(ctx.get("fold_evidence") or 0), evidence_sections(ctx)
    if n >= len(secs):
        return False
    ctx["fold_evidence"] = n + 1
    return _fold(ctx, "evidence", f"the evidence pack's last {n + 1} section{'s' if n else ''} (attached)")


def fold_steps(ctx: dict, fallback: bool):
    """THE BUDGET's folds, in order; each changes ctx and says whether it did."""
    if fallback:              # the numbers-only page: the pack's dump, then the cards it shares
        for _ in range(len(evidence_sections(ctx))):
            yield _fold_evidence
        yield _fold_books
        yield _fold_next7
        yield _fold_paid
        yield _fold_health
        yield _fold_edge
        yield _fold_changes
        yield _fold_northstar
        return
    yield _fold_books
    yield _fold_next7
    yield _fold_paid
    yield _fold_health
    yield _fold_found
    yield _fold_edge
    yield _fold_changes
    order = _fold_section_order(ctx)
    dec = [h for h in order if any(w in _section_key(h) for w in FOLD_SECTIONS_DECISIONS)]
    for h in order:
        if h not in dec:
            yield lambda c, h=h: _fold_section(c, h)
    yield lambda c: _fold_detail(c, "compound", "the review-improvement items' why, change and worth lines")
    yield lambda c: _fold_detail(c, "ideas", "the farming ideas' why, pilot and worth lines")
    yield _fold_northstar
    for h in dec:
        yield lambda c, h=h: _fold_section(c, h)
    yield _fold_decisions


def fit_page(ctx: dict, why: str = "", budget: int = EMAIL_BUDGET) -> Tuple[str, str]:
    """(the page to send, the page before any fold). Folds in THE BUDGET's order
    until the page is at most `budget` bytes; the fold line under the verdict is
    part of what it measures."""
    full = render_html(ctx, why)
    page = full
    for step in fold_steps(ctx, bool(why)):
        if page_bytes(page) <= budget:
            break
        if step(ctx):
            page = render_html(ctx, why)
    ctx["over_budget"] = page_bytes(page) > budget
    if ctx["over_budget"]:
        page = render_html(ctx, why)
    return page, full


def full_attachment(day: date, page: str) -> Tuple[str, str]:
    """The page before any fold, as a file a phone or browser opens on its own."""
    return (f"IMM-review-full-{day.isoformat()}.html",
            '<!DOCTYPE html><html><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>IMM daily review {day.isoformat()} (full)</title></head><body style="margin:0">'
            f'{page}</body></html>')


def render_html(ctx: dict, fallback_reason: str = "") -> str:
    day: date = ctx["day"]
    ev = ctx["ev"]
    sc = ev.get("scorecard") or {}
    d = sc.get("day_totals") or {}
    w7, w30 = sc.get("7d") or {}, sc.get("30d") or {}
    P = []
    a = P.append
    if not ctx.get("once"):                   # else the inbox preview reads the day, its net and the verdict
        pre = ctx["verdict"] or (f"Net {money(d.get('net'))} on {_dow(day)}" if d else "")
        a(f'<div style="display:none;max-height:0;overflow:hidden;opacity:0">{esc(pre)}</div>')
    a(f'<div style="background:{PAGE};padding:16px 0;font-family:{FONT};color:{INK};font-size:15px;line-height:1.5">')
    a('<div style="max-width:680px;margin:0 auto;padding:0 12px">')
    # 1. header
    a(f'<div style="font-size:13px;color:{MUTED}">IMM daily review &middot; '
      f'{esc(day.strftime("%A, %B %d").replace(" 0", " "))}</div>')
    if d:
        a(f'<div style="margin:6px 0 2px">{_num(d.get("net"), size=34, bold=True)}'
          f'<span style="font-size:16px;color:{MUTED}"> net</span></div>')
        a(f'<div style="font-size:14px;color:{MUTED}">Rewards {_num(d.get("rew"))} &middot; Trading {_num(d.get("pnl"))}'
          f' &middot; 7-day avg {_num(w7.get("mean"))}/day</div>')
        if sc.get("mid_gap") is not None:     # Jack 2027-01-01: "Do 2"; the last trade stays the basis
            a(f'<div style="font-size:13px;color:{MUTED}">At the middle of the book instead of the last trade: '
              f'trading {_num(rv._f(d.get("pnl")) + sc["mid_gap"])} &middot; net {_num(rv._f(d.get("net")) + sc["mid_gap"])}</div>')
    if fallback_reason:
        a(_card(f'<b style="color:{RED}">The analysis did not run</b> ({esc(fallback_reason)}). Below are the '
                'numbers and the evidence pack exactly as the collector built them; nothing was judged.', RED))
        a(render_fold_note(ctx))              # THE BUDGET: what this page left to the attachments
        a(render_waitlist(ctx))               # deterministic: the ledger's and the cheap-side series
        a(render_flags(ctx, fallback=True))   # deterministic: found by rule
        a(render_losses(ctx, fallback=True))  # deterministic: the loss cases, uninvestigated
        a(render_northstar(ctx, fallback=True))   # deterministic: the firm against its milestone (section 0b)
        a(render_cheap(ctx))          # deterministic: the cheap-side series for your OK (section 6d)
        a(render_next7(ctx))          # deterministic: what settles, ends and comes due (section 1d)
        a(render_books(ctx))          # deterministic: the collector's partition of the day
        a(render_changes(ctx))        # deterministic: the readouts stand without the analysis
    else:
        if ctx["verdict"]:
            a(f'<div style="margin:12px 0 0;font-size:17px;font-weight:600;line-height:1.4">{inline(ctx["verdict"])}</div>')
        if ctx["intro"] and not ctx.get("opening_in"):
            a(f'<div style="margin:10px 0 0">{md_html(ctx["intro"])}</div>')
        a(render_fold_note(ctx))              # THE BUDGET: what this page left to the attachments
        # 1a. everything that needs Jack, in one list (Jack 2026-12-28)
        a(render_waitlist(ctx))
        # 1b. what the collector flagged by rule, raised or not (Jack 2026-11-29)
        a(render_flags(ctx))
        # 1b'. each large loss and each pattern of losses, with what the review found and suggests
        # (Jack 2026-12-29)
        a(render_losses(ctx))
        # 1c. the north star: the firm against its milestone, the gap and the day's steps (Jack 2026-12-06:
        # "the daily review should be the place that you holistically review the gap")
        a(render_northstar(ctx))
        # 2. decisions
        dec = ctx["decisions"]
        a(_h2(cards_title(ctx), len(dec)))
        if not dec:
            a(f'<div style="color:{MUTED}">Nothing today.</div>')
        for i, r in enumerate(dec, 1):
            idt = r["id"] or "(not filed)"
            inner = [f'<div style="font-size:16px;font-weight:700;margin-bottom:6px">{i}. {esc(r["headline"])} {_sev(r["sev"])}</div>']
            why, detail, fix = card_parts(ctx, r)
            if why:
                inner.append(f'<div style="margin-bottom:6px">{inline(why)}</div>')
            if detail:
                inner.append(f'<div style="margin-bottom:6px">{md_html(detail)}</div>')
            if fix:
                inner.append(f'<div style="margin-bottom:6px"><b>Fix:</b> {inline(fix)}</div>')
            if r["value"]:
                inner.append(f'<div style="margin-bottom:8px"><b>Worth:</b> {esc(r["value"])}</div>')
            inner.append(plan_check_html(r))
            more = ("" if detail else " &middot; details below" if not ctx.get("once") else
                    " &middot; the reasoning: the attached full review" if r.get("detail") else "")
            inner.append(f'<div style="font-size:14px;color:{BLUE}">Approve: text '
                         f'<b style="white-space:nowrap">do {esc(idt)}</b></div>'
                         f'<div style="font-size:12px;color:{MUTED}">or text '
                         f'<span style="white-space:nowrap">no {esc(idt)}</span> to drop it{more}</div>')
            a(_card("".join(inner), SEV_STYLE[r["sev"]][1]))
        # 2. the cheap-side books' far-dated series for your OK (evidence section 6d; Jack
        # 2026-12-06: "bring 'cheap book suggestions for you to approve' into the daily review
        # email so its centralized"): their own block, never one of the 3 cards
        a(render_cheap(ctx))
        # 2. the next 7 days: settlements, program ends, dated tests (evidence section 1d; Jack
        # 2026-12-28)
        a(render_next7(ctx))
        # 2. every strategy, then every family, then the hours (evidence section 1b; Jack
        # 2026-11-29: "it should ideally capture the entire IMM bot")
        a(render_books(ctx))
        # 2a. every running test and the review's call on it, then the new test it offers
        # (evidence section 1c; Jack 2026-12-14: "suggestions on improving the existing test")
        a(render_tests(ctx))
        # 2a. farming ideas from the data (evidence section 15, the skill's step 5b)
        a(render_ideas(ctx))
        # 2b. every bot change, read out at 7 days (evidence section 12)
        a(render_changes(ctx))
        # 2c. the review's answer to its own daily question
        a(render_compound(ctx))
        # 3. the full review, section by section; the ones the budget folded, by their first
        # sentence in one card after the rest (THE BUDGET)
        folded_secs = []
        for head, body in ctx["sections"]:
            if not body.strip():
                continue
            if head in (ctx.get("fold_sections") or ()):
                folded_secs.append((head, body))
                continue
            a(_h2(section_title(ctx, head)))
            a(_card(md_html(with_opening(ctx, head, body))))
        if folded_secs:
            a(_h2("In the attached full review", len(folded_secs)))
            a(_card("".join(f'<div style="padding:3px 0"><b>{esc(section_title(ctx, h))}</b>'
                            + (f': {inline(_teaser(b))}' if _teaser(b) else "") + '</div>'
                            for h, b in folded_secs)))
        if ctx["waiting"] and not any("waiting" in h.lower() for h, _ in ctx["sections"]):
            a(_h2("Still waiting on you", len(ctx["waiting"])))
            a(_card("".join(f'<div style="padding:4px 0">{id_chip(w["id"])} {esc(w["headline"])} '
                            f'<span style="color:{MUTED};font-size:13px">({w["age"]}d; text do {esc(w["id"])})</span></div>'
                            for w in ctx["waiting"])))
        # 4. every finding, with where it stands now
        if ctx["rows"]:
            a(_h2("Everything found today", len(ctx["rows"])))
            t = [f'<table style="width:100%;border-collapse:collapse">'
                 f'<tr><th style="{S_TH};text-align:left">Finding</th><th style="{S_TH};text-align:right">Status</th></tr>']
            found = [r for r in ctx["rows"] if not ctx.get("fold_found") or _standing(r)[0] in FOUND_KEPT]
            for n, r in enumerate(sorted(found, key=lambda r: (_STAND_ORDER[_standing(r)[0]],
                                                              {"P0": 0, "P1": 1, "P2": 2}.get(r["sev"], 3)))):
                bg = f"background:{ZEBRA};" if n % 2 else ""
                label, col = _standing(r)
                age = "new today" if r["new"] else f'seen {r["seen"]} days'
                t.append(f'<tr><td style="{S_TD};{bg}">{_sev(r["sev"])} {esc(r["headline"])}'
                         f'<div style="font-size:12px;color:{MUTED}">{age}</div></td>'
                         f'<td style="{S_TD};{bg}text-align:right;white-space:nowrap">'
                         f'<div style="font-size:12px;font-weight:600;color:{col}">{label}</div>'
                         f'{id_chip(r["id"]) if r["id"] else ""}</td></tr>')
            t.append("</table>")
            if len(found) < len(ctx["rows"]):
                t.append(f'<div style="margin-top:6px;font-size:12px;color:{MUTED}">and {len(ctx["rows"]) - len(found)} '
                         f'shipped, fixed or closed: the attached full review</div>')
            a(_card("".join(t)))
    # 5. numbers
    if d:
        a(_h2("The numbers"))
        rows = [("Net", d.get("net"), w7.get("mean"), w30.get("mean")),
                ("Rewards (modelled)", d.get("rew"), w7.get("rew_mean"), w30.get("rew_mean")),
                ("Trading (marked to last trade)", d.get("pnl"), w7.get("pnl_mean"), w30.get("pnl_mean"))]
        t = [f'<table style="width:100%;border-collapse:collapse"><tr><th style="{S_TH};text-align:left"></th>'
             f'<th style="{S_TH};text-align:right">{esc(_dow(day))}</th>'
             f'<th style="{S_TH};text-align:right">7-day avg</th><th style="{S_TH};text-align:right">30-day avg</th></tr>']
        for lab, x, y, z in rows:
            t.append(f'<tr><td style="{S_TD}">{esc(lab)}</td><td style="{S_TD};text-align:right">{_num(x)}</td>'
                     f'<td style="{S_TD};text-align:right">{_num(y)}</td><td style="{S_TD};text-align:right">{_num(z)}</td></tr>')
        t.append(f'<tr><td style="{S_TD}">Fills / contracts</td><td style="{S_TD};text-align:right">'
                 f'{int(rv._f(d.get("fills")))} / {rv._f(d.get("cts")):,.0f}</td><td style="{S_TD}"></td>'
                 f'<td style="{S_TD}"></td></tr></table>')
        extra = []
        if w30.get("n"):
            tax = f', trading gave back {rv._f(w30.get("tax")) * 100:.0f}% of rewards' if w30.get("tax") is not None else ""
            extra.append(f'<div style="margin-top:10px;color:{MUTED};font-size:13px">30 days: worst day '
                         f'{esc(money(w30.get("worst")))}, max drawdown {esc(money(w30.get("max_dd")))}, '
                         f'{w30.get("green")} of {w30.get("n")} days green{tax}.</div>')
        fams = (ev.get("attribution") or {}).get("families") or []
        if fams:
            ranked = sorted((f for f in fams if abs(rv._f(f["day"]["net"])) >= 1), key=lambda f: -rv._f(f["day"]["net"]))
            best = [f'{f["family"]} {money(f["day"]["net"])}' for f in ranked[:3] if rv._f(f["day"]["net"]) > 0]
            worst = [f'{f["family"]} {money(f["day"]["net"])}' for f in ranked[::-1][:3] if rv._f(f["day"]["net"]) < 0]
            if best:
                extra.append(f'<div style="margin-top:8px"><b style="color:{GREEN}">Best:</b> {inline(", ".join(best))}</div>')
            if worst:
                extra.append(f'<div><b style="color:{RED}">Worst:</b> {inline(", ".join(worst))}</div>')
        a(_card("".join(t) + "".join(extra)))
        a(render_paid(ctx))           # deterministic: Kalshi's credits beside the model (section 1)
        edge = (ev.get("moat") or {}).get("edge") or []
        if edge and ctx.get("fold_edge"):     # THE BUDGET: the table as one line
            a(_h2("Edge watch (last 7 days vs the 21 before)"))
            a(f'<div style="font-size:14px">{esc(edge_line(ev, n=6))}</div>')
        elif edge:
            a(_h2("Edge watch (last 7 days vs the 21 before)"))
            et = [f'<table style="width:100%;border-collapse:collapse"><tr>'
                  f'<th style="{S_TH};text-align:left">Family</th><th style="{S_TH};text-align:right">Rewards per $1k resting</th>'
                  f'<th style="{S_TH};text-align:right">Change</th></tr>']
            for n, e in enumerate(edge[:6]):
                bg = f"background:{ZEBRA};" if n % 2 else ""
                lead = rv._f(e.get("lead"))
                col = GREEN if e["verdict"] == "strengthening" else RED
                r_, b_ = e.get("recent") or {}, e.get("base") or {}
                et.append(f'<tr><td style="{S_TD};{bg}">{esc(e["family"])}<div style="font-size:12px;color:{col}">'
                          f'{esc(e["verdict"])}</div></td>'
                          f'<td style="{S_TD};{bg}text-align:right">${rv._f(r_.get("rew_per_1k")):,.2f} vs '
                          f'${rv._f(b_.get("rew_per_1k")):,.2f}</td>'
                          f'<td style="{S_TD};{bg}text-align:right;color:{col};font-weight:600">{(lead - 1) * 100:+.0f}%</td></tr>')
            et.append("</table>")
            a(_card("".join(et)))
    else:
        a(render_paid(ctx))
    checks = health_checks(ev)
    if checks:
        a(_h2("Health checks"))
        if ctx.get("fold_health"):            # THE BUDGET: the green ones as one chip
            greens = sum(1 for _t, c in checks if c == "green")
            checks = [(t, c) for t, c in checks if c != "green"] + [(f"{greens} more OK", "green")]
        a('<div>' + "".join(_chip(t, c) for t, c in checks) + '</div>')
    if fallback_reason:
        secs = evidence_sections(ctx)
        keep = len(secs) - int(ctx.get("fold_evidence") or 0)
        for _head, block in secs[:keep]:
            a(block)
        if keep < len(secs):
            a(_card(f'<span style="color:{MUTED}">{len(secs) - keep} more evidence section'
                    f'{"s" if len(secs) - keep != 1 else ""} ({esc(", ".join(h for h, _b in secs[keep:]))}): '
                    f'the attached evidence pack.</span>'))
    foot = [f'{ctx["open"]} open item(s) in the ledger.'] if ctx.get("open") else []
    foot.append("The evidence pack is attached.")
    foot.append("Approve by text (do R-...) or in any Claude session (/imm-daily-review apply R-...).")
    foot.append("Rewards are the bot's model until Kalshi pays them (1-2 days later); trading is marked to the last trade.")
    a(f'<div style="margin:22px 0 8px;font-size:12px;color:{MUTED}">{esc(" ".join(foot))}</div>')
    a('</div></div>')
    return "\n".join(P)


# ---------------------------------------------------------------------------
# plain text (previews, old clients)
# ---------------------------------------------------------------------------

def render_text(ctx: dict, fallback_reason: str = "") -> str:
    day: date = ctx["day"]
    sc = (ctx["ev"].get("scorecard") or {})
    d = sc.get("day_totals") or {}
    w7 = sc.get("7d") or {}
    L = [f"IMM daily review - {_dow(day)}"]
    if d:
        L.append(f"Net {money(d.get('net'))} (rewards {money(d.get('rew'))}, trading {money(d.get('pnl'))}); "
                 f"7-day avg {money(w7.get('mean'))}/day.")
        if sc.get("mid_gap") is not None:
            L.append(f"At the middle of the book instead of the last trade: trading "
                     f"{money(rv._f(d.get('pnl')) + sc['mid_gap'])}, net {money(rv._f(d.get('net')) + sc['mid_gap'])}.")
    if fallback_reason:
        L.append(f"The analysis did not run ({fallback_reason}). Numbers only; evidence attached.")
        L += waitlist_text(ctx)
        L += flag_text(ctx, fallback=True)
        L += loss_text(ctx, fallback=True)
        L += northstar_text(ctx, fallback=True)
        L += cheap_text(ctx)
        L += next7_text(ctx)
        L += books_text(ctx)
    else:
        if ctx["verdict"]:
            L.append(ctx["verdict"])
        L += waitlist_text(ctx)
        L += flag_text(ctx)
        L += loss_text(ctx)
        L += northstar_text(ctx)
        L += ["", f"{cards_title(ctx).upper()} ({len(ctx['decisions'])})"]
        for i, r in enumerate(ctx["decisions"], 1):
            L.append(f"{i}. {r['headline']} [{r['sev']}]")
            why, detail, fix = card_parts({}, r)          # the text part is never folded
            L += [f"   {why}"] if why else []
            L += [f"   {x}" if x.strip() else "" for x in detail.split("\n")] if detail else []
            L += [f"   Fix: {fix}"] if fix else []
            L += [f"   Worth: {r['value']}"] if r["value"] else []
            L.append(f"   Approve: text \"do {r['id']}\"")
        if not ctx["decisions"]:
            L.append("Nothing today.")
        L += cheap_text(ctx)
        L += next7_text(ctx)
        L += books_text(ctx)
        crs = ctx.get("change_rows") or []
        if crs:
            L += ["", f"CHANGES MEASURED AT {rv.REGISTRY_DAYS} DAYS ({len(crs)})"]
            for r in pick_changes(crs):
                d = r["delta"] or {}
                L.append(f"- {r['title']} (live {_short_day(r['split'])}): net {money(r['before'])} -> "
                         f"{money(r['after'])}/day ({money(d.get('net'))}) [{r['call']}]"
                         + (f" review: {r['verdict']}" + (f" - {r['note']}" if r["note"] else "") if r["verdict"] else ""))
        L += tests_text(ctx)
        ideas = ctx.get("ideas") or []
        L += ["", f"FARMING IDEAS ({len(ideas)})"]
        if ideas_line(ctx["ev"]):
            L.append(ideas_line(ctx["ev"]))
        for r in ideas:
            L.append(f"- {r['headline']}")
            for k, lab in (("why", ""), ("fix", "The pilot: "), ("value", "Worth: ")):
                if r[k]:
                    L.append(f"   {lab}{r[k]}")
            L.append(f"   Run the pilot: text \"do {r['id']}\"")
        if not ideas:
            L.append("No farming idea worth a pilot today.")
        comp = ctx.get("compound") or []
        L += ["", f"MAKING THE REVIEW BETTER ({len(comp)})"]
        if self_line(ctx["ev"]):
            L.append(self_line(ctx["ev"]))
        for r in comp:
            L.append(f"- {r['headline']}")
            for k, lab in (("why", ""), ("fix", "Change: "), ("value", "Worth: ")):
                if r[k]:
                    L.append(f"   {lab}{r[k]}")
            L.append("   Done by the review itself" if r.get("self_apply") and not r["decision"]
                     else f"   Build it: text \"do {r['id']}\"")
        if not comp:
            L.append("The review did not answer its daily question today.")
        if ctx["review"]:
            L += ["", review_text(ctx)]
    L += paid_text(ctx)
    edge = edge_line(ctx["ev"])
    if edge:
        L += ["", "EDGE WATCH: " + edge]
    checks = health_checks(ctx["ev"])
    if checks:
        L += ["", "HEALTH: " + "; ".join(t for t, _ in checks)]
    return "\n".join(L)


# ---------------------------------------------------------------------------
# build + send
# ---------------------------------------------------------------------------

def _missed_flags(ctx: dict) -> str:
    missed = [r for r in flag_rows(ctx) if not r["today"] and not r["held"]]
    return f" | {len(missed)} flag{'s' if len(missed) != 1 else ''} not raised" if missed else ""


def subject_for(ctx: dict, fallback_reason: str = "") -> str:
    day: date = ctx["day"]
    d = ((ctx["ev"].get("scorecard") or {}).get("day_totals") or {})
    net = f"{money(d.get('net'))} net" if d else "no numbers"
    nc = cheap_counts(ctx["ev"])[0]
    cheap = f" | {nc} cheap-side series to approve" if nc else ""
    wl = ctx.get("waitlist")
    if wl is not None:                        # the list's own count, the cheap-side series in it
        n, new, _dated = wait_counts(wl)
        waits = (f"{n} waiting on you" + (f", {new} new" if new else "")) if n else "nothing waiting on you"
        cheap = f" | {waits}"
    if fallback_reason:
        return f"IMM review {_dow(day)}: {net} | numbers only, analysis did not run" + cheap
    if wl is not None:
        s = f"IMM review {_dow(day)}: {net} | {waits}" + _missed_flags(ctx)
        # the first row that is new or has a deadline: never the same old headline every morning
        top = next((r["headline"] for r in wl if r["new"] or r["by"]), "")
        return s + (f" | {top}" if top and len(s) + len(top) + 3 <= 110 else "")
    n = len(ctx["decisions"])
    s = f"IMM review {_dow(day)}: {net} | " + (f"{n} need{'s' if n == 1 else ''} your OK" if n else "nothing needs you")
    s += cheap + _missed_flags(ctx)
    if ctx["decisions"]:
        top = ctx["decisions"][0]["headline"]
        if len(s) + len(top) + 3 <= 110:
            s += " | " + top
    return s


def evidence_attachment(day: date) -> Tuple[str, str]:
    md = _read(os.path.join(day_dir(day), "evidence.md"))
    return f"IMM-evidence-{day.isoformat()}.html", mdr.page(f"IMM evidence pack {day.isoformat()}", [mdr.render(md)])


BUILT: Dict[str, object] = {}     # the last build's fit (bytes, full_bytes, folded, over), for main()'s log


def build(day: date, fallback: bool = False, reason: str = "") -> Tuple[str, str, str, List[Tuple[str, str]]]:
    dd = day_dir(day)
    os.makedirs(dd, exist_ok=True)
    ctx = load_ctx(day)
    has_review = bool(ctx["review"]) and bool(ctx["findings"])
    why = ""
    if fallback or not has_review:
        why = reason or ("no review was written" if not has_review else "fallback requested")
    page, full = fit_page(ctx, why)     # THE BUDGET: under Gmail's clip, nothing folded lost
    text = render_text(ctx, why)
    subject = subject_for(ctx, why)
    with open(os.path.join(dd, "email.html"), "w", encoding="utf-8") as fh:
        fh.write(page)
    attach = [evidence_attachment(day)]
    if any(k != "evidence" for k in ctx.get("fold_labels") or {}):
        attach.append(full_attachment(day, full))
    ctx_fit = {"bytes": page_bytes(page), "full_bytes": page_bytes(full),
               "folded": list((ctx.get("fold_labels") or {}).values()), "over": bool(ctx.get("over_budget"))}
    BUILT.clear()
    BUILT.update(ctx_fit)
    return subject, page, text, attach


def send(subject: str, html: str, text: str, attachments: Optional[List[Tuple[str, str]]] = None) -> bool:
    frm, pw = setting("ALERT_EMAIL_FROM"), setting("ALERT_EMAIL_PASSWORD")
    to = setting("IMM_REVIEW_TO") or setting("ALERT_EMAIL_TO") or frm
    if not frm or not pw:
        print("send: ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD not configured")
        return False
    body = MIMEMultipart("alternative")
    body.attach(MIMEText(text, "plain", "utf-8"))
    body.attach(MIMEText(html, "html", "utf-8"))
    msg = MIMEMultipart("mixed")
    msg.attach(body)
    for name, content in attachments or []:
        part = MIMEText(content, "html", "utf-8")
        part.add_header("Content-Disposition", "attachment", filename=name)
        msg.attach(part)
    msg["Subject"] = subject
    msg["From"] = frm
    msg["To"] = to
    rcpt = [r.strip() for r in to.split(",") if r.strip()]
    for i in range(SEND_TRIES):
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
                s.login(frm, pw)
                s.sendmail(frm, rcpt, msg.as_string())
            print(f"send: ok ({len(rcpt)} recipient(s))")
            return True
        except Exception as e:
            print(f"send: try {i + 1} failed: {type(e).__name__}: {e}")
            if i + 1 < SEND_TRIES:
                time.sleep(SEND_WAIT)
    print("send: FAILED")
    return False


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="Email the IMM daily review.")
    ap.add_argument("--day")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--fallback", action="store_true")
    ap.add_argument("--reason", default="")
    a = ap.parse_args(argv)
    day = date.fromisoformat(a.day) if a.day else rv.prior_et_day()
    dd = day_dir(day)
    os.makedirs(dd, exist_ok=True)
    marker = os.path.join(dd, "sent.marker")
    if os.path.exists(marker) and not (a.force or a.dry or a.test):
        print(f"already sent for {day} ({marker}); --force to resend")
        return 0
    subject, page, text, attach = build(day, fallback=a.fallback, reason=a.reason)
    if a.test:
        subject = "[TEST] " + subject
    print("subject: " + subject)
    print(f"html: {os.path.join(dd, 'email.html')} ({page_bytes(page):,} bytes); attachments: "
          + ", ".join(f"{n} ({len(c.encode('utf-8')):,} bytes)" for n, c in attach))
    if BUILT.get("folded"):
        print(f"budget: {BUILT['full_bytes']:,} -> {BUILT['bytes']:,} bytes (budget {EMAIL_BUDGET:,}); folded: "
              + "; ".join(str(x) for x in BUILT["folded"]))
    if page_bytes(page) > GMAIL_CLIP:
        print(f"warning: {page_bytes(page):,} bytes of HTML after every fold -- past Gmail's ~{GMAIL_CLIP:,}-byte "
              "clip; the full review is attached")
    elif BUILT.get("over"):
        print(f"warning: {page_bytes(page):,} bytes after every fold -- over the {EMAIL_BUDGET:,}-byte budget, "
              f"under Gmail's ~{GMAIL_CLIP:,}-byte clip")
    if a.dry:
        return 0
    if not send(subject, page, text, attach):
        return 1
    if not a.test:
        with open(marker, "w", encoding="utf-8") as fh:
            fh.write(datetime.now().isoformat() + " " + subject + "\n")
        # the cheap-side series this email showed NEW are NEW no more (evidence section 6d)
        try:
            ca = (rv._load_json(os.path.join(dd, "evidence.json"), {}) or {}).get("cheap") or {}
            print(rv.mark_cheap_emailed(ca.get("mark") or [], datetime.now(rv.ET).date().isoformat()))
        except Exception as e:      # noqa: BLE001 -- the email went; the next one shows them again
            print(f"! cheap-side series not marked emailed: {type(e).__name__}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
