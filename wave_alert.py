#!/usr/bin/env python3
"""The market-wave alerts, in ONE layout (Jack 2026-11-08: "make sure my texts /
email alerts on market waves are clear: X # of events greenlit or denied,
reasoning, 10 names"). The overnight check (scheduled task
market-wave-overnight-check) used to write each text / push / email by hand;
it now runs this, so every alert reads the same:

  line 1   what happened + the counts: "WAVE w1108-x LIVE: 14 events greenlit, 23 denied"
  line 2   why (greenlit: the rule they met; denied: the reasons, by count)
  1..10    10 event names, greenlit first (+), then denied (x)

    # a new wave (wave_detect.py's --json): outcome live / not-live / needs-you / error
    python wave_alert.py wave --detect run-logs/pvd-scan/wave_detect_last.json \
        --outcome live --wave w1108-x [--listed 95 --est-day 66] [--report PATH] [--send]
    python wave_alert.py wave --detect ... --outcome not-live --why-not "shard-0 cash $3.2k < $5k" --send
    # a relight (relight_watch.py's --json)
    python wave_alert.py relight --relight run-logs/pvd-scan/relight_watch_last.json [--send]
    # pick-offs on wave markets (pvd_waves.py pickoffs --json): texts at $25+ new,
    # a series trip or a stand-down; email whenever something new was flagged. The
    # same alert carries ROUND TRIPS: a market whose positions opened and closed again
    # inside 24 h netting $25+ lost (texts too)
    python wave_alert.py pickoff --pickoffs run-logs/pvd-scan/pickoffs_last.json [--send]
    # an UPCOMING wave (wave_detect.py --upcoming --json, the relight task's pass 11):
    # advance notice before its programs start; texts when a wave would be greenlit or a
    # NEW shape is held for you, emails a window that only needs your call and a registry
    # wave's relight (texted when its preflight now FAILs)
    python wave_alert.py upcoming --upcoming run-logs/pvd-scan/wave_upcoming_last.json [--send]

    # bait signs (bait_watch.py --json): since P5 (12/06) --send keeps them for the 7am IMM
    # digest's one line instead of an email each (BAIT_ALERTS_EMAIL=1: email as before)
    python wave_alert.py bait --bait run-logs/pvd-scan/bait_watch_last.json [--send]

Without --send it prints TEXT, PUSH, SUBJECT and BODY. With --send it texts
(sms_alert.py, capped; only for a live / not-live wave, a NEW shape held for your
call -- Jack 2026-11-14: "for upcoming new shapes, notify me and it's my call so dont
default to turning it on" -- or a relight of 100+ markets or a 1,000+ program jump),
emails your inbox, the sending Gmail (send_alert_email.py), and prints the PUSH line for the
task's PushNotification. Read-only otherwise (Kalshi reads: a relight's names, and the NOT LISTED
count of the relight, WAVE and DARK alerts: one /markets read per event they count).
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
LIST = os.path.join(HERE, "run-logs", "incentive-mm", "post_vote_dead_books.json")
ALERT_TO = os.environ.get("ALERT_EMAIL_FROM", "")   # the inbox is the sending Gmail; no address in the code
N_NAMES = 10
NAME_CHARS = 60          # one name in the text
TEXT_CHARS = 900         # sms_alert.py --long (T-Mobile delivers a long one as MMS)
DENIED = ("FEW", "CHECK", "SOON")
# NOT A WAVE (Jack 2026-12-08, of a "WAVE? Your call" email whose "Denied because: 13 under 5 events
# in their series" listed KXPERFORMROLE007 (3), KXHORMUZMAX (1), ...: "why is 'under 5 events'
# grounds for denial?", then "yes fix both"). A series with under 5 events is not a wave: the wave
# check auto-lists only waves (Jack 2026-11-08: "market WAVES autoquoting overnight should only enroll
# WAVES, meaning 5+ more events in the same family"), and nothing about the series was judged bad;
# the bot's own selection decides it. So FEW is its own group, not "denied", in the wave and
# upcoming emails.
NOT_A_WAVE_LINE = ("the wave check only auto-lists a series with 5+ events (your 11/08 rule); the bot's own "
                   "selection decides these, and you can name one to list it")
NOT_A_WAVE_TEXT = "under 5 events in their series (the bot's own selection decides these)"   # the text's line


def split_few(denied: list) -> tuple:
    """(denied, not a wave): the FEW series out of the denied."""
    return [r for r in denied if r["verdict"] != "FEW"], [r for r in denied if r["verdict"] == "FEW"]


def names_legend(green, held, rest_x, rest_few) -> str:
    return ", ".join(x for x, on in (("+ greenlit", green), ("? held", held), ("x denied", rest_x),
                                     ("- not a wave", rest_few)) if on)
LADDER_WHY = "live-price ladder"     # wave_detect.py's why for the after-economic-events ladders
TUNE_NOTE = "Reply in a Claude session to tune: the tune menu is at the end of the report."
NEW_SHAPE_NOTE = ("A new shape is your call: say \"run <SERIES>\" in a Claude session to list it (it then lists "
                  "like any wave), or nothing and it stays off.")


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


_FOLD = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
         "…": "...", " ": " "}


def ascii_text(s: str) -> str:
    """Plain ASCII for the carrier gateway (curly quotes, dashes, accents folded)."""
    import unicodedata
    s = "".join(_FOLD.get(ch, ch) for ch in (s or ""))
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")


def short(s: str, n: int = NAME_CHARS) -> str:
    s = " ".join(ascii_text(s).split())
    return s if len(s) <= n else s[: n - 3].rstrip() + "..."


def _iso(s):
    """A '2026-11-12T20:08:53Z' stamp as an aware UTC datetime, else None."""
    try:
        return datetime.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def to_et(t: datetime) -> datetime:
    """`t` on the US Eastern clock (DST-aware)."""
    try:
        from zoneinfo import ZoneInfo
        return t.astimezone(ZoneInfo("America/New_York"))
    except Exception:  # noqa: BLE001 -- no tz database: EST/EDT by the US rule
        y = t.year
        start = datetime(y, 3, 8, 7, tzinfo=timezone.utc)      # 2nd Sunday of March, 2 AM EST
        start += timedelta(days=(6 - start.weekday()) % 7)
        end = datetime(y, 11, 1, 6, tzinfo=timezone.utc)       # 1st Sunday of November, 2 AM EDT
        end += timedelta(days=(6 - end.weekday()) % 7)
        return t + timedelta(hours=-4 if start <= t < end else -5)


def et_clock(t: datetime, ampm: bool = True) -> str:
    """'3:08 PM' in US Eastern (DST-aware), or '3:08' with ampm=False."""
    s = to_et(t).strftime("%I:%M %p").lstrip("0")
    return s if ampm else s[:-3]


def et_when(t: datetime, now: datetime) -> str:
    """'Sun 12:00 AM ET (in 5 h)': a start time on Jack's clock, and how far off it is."""
    mins = max(0.0, (t - now).total_seconds() / 60)
    ahead = (f"in {mins:.0f} min" if mins < 90 else f"in {mins / 60:.0f} h" if mins < 48 * 60
             else f"in {mins / 1440:.0f} days")
    return f"{to_et(t).strftime('%a')} {et_clock(t)} ET ({ahead})"


def event_titles(events, cap: int = 2 * N_NAMES) -> dict:
    """Kalshi's own event titles for the names shown (one read each, at most
    `cap`); a miss keeps the detector's market title."""
    out = {}
    try:
        sys.path.insert(0, HERE)
        from kalshi_reads import kalshi_get
    except Exception:  # noqa: BLE001
        return out
    for e in list(dict.fromkeys(events))[:cap]:
        try:
            ev = (kalshi_get(f"/events/{e}") or {}).get("event") or {}
        except Exception:  # noqa: BLE001
            continue
        t = (ev.get("title") or "").strip()
        sub = (ev.get("sub_title") or "").strip()
        if t:   # a short subtitle is a date ("Before May 1, 2027"); a long one repeats the title
            keep = sub and len(sub) <= 22 and "(" not in t and sub.lower() not in t.lower()
            out[e] = t + (f" ({sub})" if keep else "")
    return out


def plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 or word.endswith('s') else 's'}"


def text_name(s: str) -> str:
    """A name for the text: no leading "Will ", ASCII, cut at NAME_CHARS."""
    s = " ".join(ascii_text(s).split())
    if s.startswith("Will "):
        s = s[5:6].upper() + s[6:]
    if len(s) > NAME_CHARS and s.endswith(")") and " (" in s:
        s = s[: s.rindex(" (")]                 # the date suffix goes first; the email keeps it
    return short(s)


def deny_reason(r: dict) -> str:
    """One short reason per denied (or held) series, as the detector decided it."""
    v = r["verdict"]
    if v == "FEW":
        return "not a wave: under 5 events in its series"
    if v == "SOON":
        return "settles within a day"
    if v == "NEW":
        return f"new shape ({r.get('category') or 'no category read'}): no wave has run one"
    why = [w for w in r.get("why") or [] if w]
    for w in why:
        if w.startswith("category "):
            return w[len("category "):]          # "Sports", "Crypto", ...
    if any("mention" in w for w in why):
        return "mention series"
    if any("blocklisted" in w for w in why):
        return "blocklisted"
    if any(LADDER_WHY in w for w in why):
        return "live-price ladders with no wave (type B: a fair first)"
    for w in why:
        if w.startswith("settles on a live feed"):
            return w.split(":", 1)[0]            # "settles on a live feed (charts.youtube.com)"
    return "; ".join(why) or "needs your call"


def wave_do_text(outcome: str, d: dict) -> bool:
    """A wave alert texts when a wave listed or failed to; a NEW shape held for Jack texts too
    (Jack 2026-11-14: "for upcoming new shapes, notify me and it's my call"); any other
    needs-you stays email only."""
    return outcome in ("live", "not-live") or (outcome == "needs-you" and bool(d.get("new_shape_over_bar")))


def held_new(rows, new_ask) -> list:
    """The NEW shapes among a check's new series: held for Jack (never denied), whatever else
    the check found."""
    return [r for r in rows if r["verdict"] == "NEW" and r["series"] in new_ask]


def names_of(rows, mark: str):
    out = []
    for r in rows:
        for e in r.get("event_list") or []:
            out.append({"mark": mark, "name": e.get("name") or e["event"], "event": e["event"],
                        "series": r["series"], "pool_day": e.get("pool_day") or 0.0})
    return sorted(out, key=lambda x: -x["pool_day"])


def wave_msg(d: dict, outcome: str, wave: str, why_not: str, listed, est_day, fetch_titles: bool = True,
             want_html: bool = False):
    """(text, push, subject, body) of a wave alert; with want_html, the email's
    HTML part follows (_wave_html)."""
    rows = d.get("series") or []
    new_q = set(d.get("new_fit_series") or []) | set(d.get("new_near_series") or [])
    new_ask = set(d.get("new_check_series") or [])
    if outcome == "needs-you":
        green = []
        held = [r for r in rows if r["series"] in new_ask]
    else:
        green = [r for r in rows if r["series"] in new_q]
        held = held_new(rows, new_ask) if outcome in ("live", "not-live") else []   # new shapes beside a wave
    shape = d.get("new_shape_over_bar") and outcome == "needs-you"
    denied, few = split_few([r for r in rows if r["verdict"] in DENIED and r not in held])
    already = [r for r in rows if r["verdict"] in ("LISTED", "QUOTED", "MEMBER")]
    g_ev = sum(r["events"] for r in green)
    g_mk = sum(r["markets"] for r in green)
    g_pool = sum(r["pool_day"] for r in green)
    h_ev = sum(r["events"] for r in held)
    d_ev = sum(r["events"] for r in denied)
    f_ev = sum(r["events"] for r in few)
    nw = f", {f_ev:,} not a wave" if few else ""
    name = wave or "(unnamed)"
    # NOT LISTED: the greenlit (or held) events' open markets off the list, said only when every
    # event was read (fetch_titles=False reads nothing)
    cnt = {}
    if fetch_titles and outcome != "error":
        want = list(dict.fromkeys(e for r in green + held for e in (_row_events(r) or [])))
        on = _on_list() if want else None
        if on is not None:
            cnt = event_market_counts(want, on)
    g_c, h_c = _group_counts(green, cnt), _group_counts(held, cnt)
    gc = f", {g_c[1]:,} of their mkts not listed" if g_c else ""
    hc = f", {h_c[1]:,} of their mkts not listed" if h_c else ""

    # line 1
    if outcome == "live":
        head = f"WAVE {name} LIVE: {plural(g_ev, 'event')} greenlit{gc}, {d_ev:,} denied{nw}"
    elif outcome == "not-live":
        head = f"WAVE {name} NOT LIVE: {plural(g_ev, 'event')} passed but not quoted{gc}, {d_ev:,} denied{nw}"
    elif outcome == "needs-you" and shape:
        hm, hp = sum(r["markets"] for r in held), sum(r["pool_day"] for r in held)
        head = (f"WAVE? Your call, new shape: {plural(h_ev, 'event')} held for you ({hm:,} mkts, ${hp:,.0f}/day "
                f"pools){hc}, 0 greenlit, {d_ev:,} denied{nw}")
    elif outcome == "needs-you":
        head = f"WAVE? Your call: {plural(h_ev, 'event')} held for you{hc}, 0 greenlit, {d_ev:,} denied{nw}"
    else:
        head = f"WAVE check ERROR: {why_not or 'see the email'}"
    size = (f"{listed:,} mkts listed" if listed is not None else f"{g_mk:,} mkts") \
        + (f", ~${est_day:,.0f}/day est" if est_day is not None else f", ${g_pool:,.0f}/day pools")

    # line 2: the reasons
    gw = []
    fit = [r for r in green if r["verdict"] == "FIT"]
    near = [r for r in green if r["verdict"] == "NEAR"]
    if fit:
        gw.append(f"{sum(r['events'] for r in fit)} have 5+ events in one series, settle 14d+ out, a shape "
                  f"you've run ({'/'.join(sorted({r.get('category') or '?' for r in fit}))})")
    if near:
        gw.append(f"{sum(r['events'] for r in near)} settle in 1-14d (base size, no multipliers)")
    by = collections.Counter()
    for r in denied:
        by[deny_reason(r)] += r["events"]
    dw = [f"{n} {why}" for why, n in by.most_common()]
    hb = collections.Counter()
    for r in held:
        hb[deny_reason(r)] += r["events"]
    hw = [f"{n} {why}" for why, n in hb.most_common()]
    why_lines = []
    if outcome == "not-live" and why_not:
        why_lines.append(f"Not live because: {why_not}")
    if gw:
        why_lines.append(("Passed because: " if outcome == "not-live" else "Greenlit because: ") + "; ".join(gw))
    if hw:
        why_lines.append("Held for you because: " + "; ".join(hw))
    if dw:
        why_lines.append("Denied because: " + "; ".join(dw))
    if few:
        why_lines.append(f"Not a wave: {f_ev:,} {NOT_A_WAVE_TEXT}")
    if not why_lines:
        why_lines.append("Why: nothing new cleared the bar")

    # the 10 names: greenlit first, then held, then denied, then not a wave
    first = (names_of(green, "+") + names_of(held, "?")) if green else names_of(held, "?")
    rest_x, rest_few = names_of(denied, "x"), names_of(few, "-")
    rest = rest_x + rest_few
    names = (first + rest)[:N_NAMES]
    shown = names + (rest[:N_NAMES] if len(first) >= N_NAMES else [])
    titles = event_titles([n["event"] for n in shown]) if fetch_titles else {}
    for n in first + rest:
        n["name"] = titles.get(n["event"]) or n["name"]

    text_lines = [head + (f" ({size})" if green else "")] + why_lines
    text_lines += [f"{n['mark']}{i}. {text_name(n['name'])}" for i, n in enumerate(names, 1)]
    text = "\n".join(text_lines)
    if len(text) > TEXT_CHARS:
        text = text[: TEXT_CHARS - 3] + "..."
    push = short(head + (f" ({size})" if green else ""), 150)

    # email
    b = [head, f"{size}" if green else ""] + why_lines + [""]
    b.append(f"Checked {d.get('at')} for programs since {d.get('since')}: "
             f"{plural(d.get('programs') or 0, 'new program')}, {plural(len(rows), 'series')}.")
    b.append("")
    label = {"live": "GREENLIT (quoting now)", "not-live": "PASSED, NOT LIVE", "needs-you": "HELD FOR YOUR CALL"}
    for grp, lab in ((green, label.get(outcome, "GREENLIT")), (held if green else [], "HELD FOR YOUR CALL"),
                     ([] if green else held, label.get(outcome, "HELD FOR YOUR CALL"))):
        if not grp:
            continue
        gcn = _group_counts(grp, cnt)
        b.append(f"{lab}: {plural(sum(r['events'] for r in grp), 'event')} "
                 f"in {plural(len(grp), 'series')}, {sum(r['markets'] for r in grp):,} markets, "
                 f"${sum(r['pool_day'] for r in grp):,.0f}/day of pools"
                 + (f"; on Kalshi now {gcn[0]:,} open: {gcn[0] - gcn[1]:,} listed, {gcn[1]:,} not listed"
                    if gcn else ""))
        if grp is green and outcome == "not-live" and why_not:
            b.append(f"  Why not live: {why_not}")
        for r in sorted(grp, key=lambda r: -r["pool_day"]):
            rule = ("5+ events, settles 14d+ out, a shape you've run" if r["verdict"] == "FIT" else
                    "settles in 1-14d: base size, no multipliers" if r["verdict"] == "NEAR" else deny_reason(r))
            rc = _group_counts([r], cnt)
            b.append(f"  {r['series']} ({r['verdict']}): {plural(r['events'], 'event')}, {r['markets']} mkts"
                     + (f" ({rc[1]:,} of {rc[0]:,} open not listed)" if rc else "")
                     + f", ${r['pool_day']:,.0f}/day, settles {(r.get('median_settle') or '?')[:10]} -- {rule}"
                     + (f" -- {short(r.get('title') or '', 60)}" if r.get("title") else ""))
            if r["verdict"] == "NEW":
                b += [f"      {ascii_text(x)}" for x in (r.get("why") or [])]
        if any(r["verdict"] == "NEW" for r in grp):
            b.append(f"  {NEW_SHAPE_NOTE}")
        b.append("")
    if denied:
        b.append(f"DENIED: {plural(d_ev, 'event')} in {plural(len(denied), 'series')}")
        for why, n in by.most_common():
            ss = sorted((r for r in denied if deny_reason(r) == why), key=lambda r: -r["pool_day"])
            b.append(f"  {n} {why}: " + ", ".join(f"{r['series']} ({r['events']})" for r in ss[:12])
                     + (f", +{len(ss) - 12} more" if len(ss) > 12 else ""))
        b.append("")
    if few:
        b.append(f"NOT A WAVE (under 5 events in their series): {plural(f_ev, 'event')} in "
                 f"{plural(len(few), 'series')}, ${sum(r['pool_day'] for r in few):,.0f}/day of pools")
        b.append(f"  {NOT_A_WAVE_LINE[:1].upper() + NOT_A_WAVE_LINE[1:]}.")
        b.append("  " + ", ".join(f"{r['series']} ({r['events']}, ${r['pool_day']:,.0f}/day)"
                                  for r in sorted(few, key=lambda r: -r["pool_day"])[:15])
                 + (f", +{len(few) - 15} more" if len(few) > 15 else ""))
        b.append("")
    if already:
        b.append("ALREADY HANDLED (not counted): " + ", ".join(
            f"{r['series']} {r['verdict'].lower()}" for r in already[:15])
            + (f", +{len(already) - 15} more" if len(already) > 15 else ""))
        b.append("")
    b.append(f"{N_NAMES} NAMES ({names_legend(green, held, rest_x, rest_few)}, richest pools first)")
    for i, n in enumerate(names, 1):
        c_ = cnt.get(n["event"])
        b.append(f"  {n['mark']}{i}. {ascii_text(n['name'])}  [{n['event']}, ${n['pool_day']:,.0f}/day"
                 + (f", {c_[0] - c_[1]:,} listed, {c_[1]:,} not listed ({c_[0]:,} open)" if c_ else "") + "]")
    if rest and len(first) >= N_NAMES:
        b.append("  Denied and not a wave, top names:")
        for n in rest[:N_NAMES]:
            b.append(f"    x {ascii_text(n['name'])}  [{n['event']}, {n['series']}]")
    subject = "market-wave: " + push
    body = "\n".join(x for x in b if x is not None)
    if not want_html:
        return text, push, subject, body
    page = _wave_html(d, outcome, name, why_not, listed, est_day, green, held, denied, already, by,
                      first + rest, shape, few, cnt=cnt)
    return text, push, subject, body, page


# THE WAVE EMAIL AS A PAGE (Jack 2026-12-07: "format this email better", of "market-wave:
# WAVE? Your call: 7 events held for you, 0 greenlit, 23 denied" -- the held reason repeated
# six times in one run-on line, each row repeating it again, and the 10 names repeating the
# rows). The HTML part: the outcome and its counts, one table per group (greenlit, held for
# you), the denied by reason, then the fine print; the text part above stays as it was.
_INFO_RISK_WHY = re.compile(r'^info-risk gate: (.+?) \("(.*?)"\)(?::\s*(.*))?$')


def why_cell(reason: str) -> str:
    """A held / denied reason for a table cell: the info-risk gate's long
    sentence as its class and the words that put it there."""
    import alert_html as ah
    m = _INFO_RISK_WHY.match(reason or "")
    if m:
        k = m.group(1).strip()
        k = k[2:] if k.startswith("a ") else k[3:] if k.startswith("an ") else k
        return (f"Info-risk: {ah.esc(k[:1].upper() + k[1:])}"
                + ah.small("&ldquo;" + ah.esc(m.group(2)) + "&rdquo;"))
    return ah.esc(reason[:1].upper() + reason[1:]) if reason else ""


def _wave_html(d, outcome, name, why_not, listed, est_day, green, held, denied, already, by, names, shape,
               few=(), cnt=None) -> str:
    import alert_html as ah
    cnt = cnt or {}
    g_c, h_c = _group_counts(green, cnt), _group_counts(held, cnt)
    g_ev, g_mk, g_pool = (sum(r[k] for r in green) for k in ("events", "markets", "pool_day"))
    h_ev, h_mk, h_pool = (sum(r[k] for r in held) for k in ("events", "markets", "pool_day"))
    d_ev = sum(r["events"] for r in denied)
    if outcome == "live":
        head, tone = f"Wave {name} is live: {plural(g_ev, 'event')} greenlit", "good"
    elif outcome == "not-live":
        head, tone = f"Wave {name} is NOT live: {plural(g_ev, 'event')} passed but are not quoting", "bad"
    elif outcome == "needs-you":
        head, tone = (f"Your call{', a new shape' if shape else ''}: {plural(h_ev, 'event')} held for you", "amber")
    else:
        head, tone = f"Wave check error: {why_not or 'see below'}", "bad"
    sub = []
    if outcome == "not-live" and why_not:
        sub.append(f"not live because: {why_not}")
    at, since = _iso(d.get("at")), _iso(d.get("since"))
    if at:
        sub.append(f"checked {et_clock(to_et(at))} ET"
                   + (f" for programs since {et_clock(to_et(since))} ET" if since else "")
                   + f": {plural(d.get('programs') or 0, 'new program')}")
    parts = [ah.headline(ah.esc(head), tone=tone, sub_html=ah.esc(" · ".join(sub)))]
    t = [("Greenlit", f"{g_ev:,}", "good" if g_ev else "muted",
          (f"{listed:,} mkts listed" if listed is not None else f"{g_mk:,} mkts")
          + (f", ~${est_day:,.0f}/day est" if est_day is not None else f", {ah.money(g_pool)} pools")
          + (f", {g_c[1]:,} not listed" if g_c else "") if g_ev else ""),
         ("Held for you", f"{h_ev:,}", "amber" if h_ev else "muted",
          f"{h_mk:,} mkts, {ah.money(h_pool)} pools" + (f", {h_c[1]:,} not listed" if h_c else "") if h_ev else ""),
         ("Denied", f"{d_ev:,}", "muted", plural(len(denied), "series") if denied else "")]
    if few:
        t.append(("Not a wave", f"{sum(r['events'] for r in few):,}", "muted",
                  f"{plural(len(few), 'series')} under 5 events"))
    parts.append(ah.tiles(t))
    ev_of = collections.defaultdict(list)
    for n in names:
        ev_of[n["series"]].append(n)

    def group(rows, title, tone_):
        out = []
        nl = any(_group_counts([r], cnt) for r in rows)     # a Not listed column ("?" = unread)
        for r in sorted(rows, key=lambda r: -r["pool_day"]):
            evs = ev_of.get(r["series"]) or []
            ev = (ah.esc(evs[0]["name"]) + (ah.small(f"+{len(evs) - 1} more events") if len(evs) > 1 else "")
                  if evs else ah.esc(r.get("title") or ""))
            rule = ("5+ events, settles 14d+ out, a shape you've run" if r["verdict"] == "FIT" else
                    "settles in 1-14d: base size, no multipliers" if r["verdict"] == "NEAR" else deny_reason(r))
            cell = why_cell(rule)
            if r["verdict"] == "NEW":
                cell += "".join(ah.small(ah.esc(ascii_text(x))) for x in (r.get("why") or []))
            rc = _group_counts([r], cnt)
            out.append([f"<b>{ah.money(r['pool_day'])}</b>",
                        f"<b>{ah.esc(r['series'])}</b>" + ah.small(ah.esc(short(r.get("title") or "", 60))),
                        ev, f"{r['markets']:,}"]
                       + ([f"{rc[1]:,} of {rc[0]:,}" if rc else "?"] if nl else [])
                       + [ah.esc((r.get("median_settle") or "?")[:10]), cell])
        cols = ["Pools", "Series", "Event", "Mkts"] + (["Not listed"] if nl else []) + ["Settles", "Why"]
        return [ah.h(title, sum(r["events"] for r in rows), tone=tone_),
                ah.table(cols, out, right={0, 3, 4} if nl else {0, 3},
                         widths={0: "70px"}, nowrap={0, 5} if nl else {0, 4})]
    if green:
        parts += group(green, {"live": "Greenlit, quoting now", "not-live": "Passed, not live"}.get(
            outcome, "Greenlit"), "good" if outcome == "live" else "bad")
    if held:
        parts += group(held, "Held for your call", "amber")
        if any(r["verdict"] == "NEW" for r in held):
            parts.append(ah.note(ah.esc(NEW_SHAPE_NOTE)))
        if any(_INFO_RISK_WHY.match(deny_reason(r)) for r in held):
            parts.append(ah.note("Info-risk: one person or office decides it, when it chooses, so whoever decides "
                                 "knows first. To quote one anyway, tell Claude " + ah.code("keep KXFOO") + "."))
    if denied:
        rows = []
        for why, n in by.most_common():
            ss = sorted((r for r in denied if deny_reason(r) == why), key=lambda r: -r["pool_day"])
            rows.append([why_cell(why), f"{n:,}", ah.chips(f"{ah.esc(r['series'])} ({r['events']})" for r in ss)])
        parts += [ah.h("Denied", d_ev), ah.table(["Why", "Events", "Series (events)"], rows, right={1},
                                                  widths={0: "190px"})]
    if few:
        parts += [ah.h("Not a wave: under 5 events in their series", sum(r["events"] for r in few)),
                  ah.note(ah.esc(NOT_A_WAVE_LINE[:1].upper() + NOT_A_WAVE_LINE[1:] + ".")),
                  ah.p(ah.chips(f"{ah.esc(r['series'])} ({r['events']}, {ah.money(r['pool_day'])})"
                                for r in sorted(few, key=lambda r: -r["pool_day"])))]
    if already:
        parts.append(ah.note("<b>Already handled</b> (not counted): " + ah.chips(
            f"{ah.esc(r['series'])} {r['verdict'].lower()}" for r in already)))
    parts.append(ah.note(ah.esc(f"Checked {d.get('at')} for programs since {d.get('since')}: "
                                f"{plural(d.get('programs') or 0, 'new program')}, "
                                f"{plural(len(d.get('series') or []), 'series')}.")))
    parts.append(ah.note(ah.esc(TUNE_NOTE)))
    return ah.page(*parts)


def relight_names(r: dict):
    """Events the relight tasks listed in the window (the list's "added" stamps),
    grouped by Kalshi's event ticker, richest first, with Kalshi's event titles."""
    since = (r.get("since") or "").replace(" ", "T")[:16]
    until = (r.get("until") or "").replace(" ", "T")[:16]
    try:
        mk = load(LIST).get("markets") or {}
    except (OSError, ValueError):
        return []
    tick = []
    for t, e in mk.items():
        a = str(e.get("added") or "")
        # "scan 2026-11-07T03:36Z (new; ...)" is the pass's START minute, and its log lines come
        # minutes later (11/18: stamped 05:00, logged 05:07), so the window's first minute counts
        if a.startswith("scan ") and since <= a[5:21] <= until:
            tick.append(t)
    recs = {}
    try:
        sys.path.insert(0, HERE)
        from kalshi_reads import kalshi_get
        for k in range(0, len(tick), 100):
            for m in (kalshi_get("/markets", {"tickers": ",".join(tick[k:k + 100])}) or {}).get("markets") or []:
                recs[m.get("ticker")] = m
    except Exception:  # noqa: BLE001  (names fall back to tickers)
        pass
    ev = collections.OrderedDict()
    for t in tick:
        m = recs.get(t) or {}
        e = m.get("event_ticker") or t.rsplit("-", 1)[0]
        g = ev.setdefault(e, {"event": e, "name": (m.get("title") or "").strip() or e, "markets": 0,
                              "late": 0, "since": None, "stop": None})
        g["markets"] += 1
        # MID-PERIOD (Jack 2026-12-08: "why do i get a new relight email if they've been lit for a
        # while already?"): listed an hour or more after its program period started = a market left
        # off at the period's start that cleared the bar on a later pass, not a new period
        en = mk.get(t) or {}
        ps, at = _iso(en.get("period_start")), _iso(str(en.get("added") or "")[5:21] + ":00")
        if ps and at and at - ps >= timedelta(minutes=MID_PERIOD_MIN):
            g["late"] += 1
            g["since"] = min(g["since"] or ps, ps)
            st_ = _iso(en.get("stop"))
            if st_:
                g["stop"] = max(g["stop"] or st_, st_)
    out = sorted(ev.values(), key=lambda g: -g["markets"])
    titles = event_titles([g["event"] for g in out[:N_NAMES]])
    counts = event_market_counts([g["event"] for g in out], mk)
    for g in out:
        g["name"] = titles.get(g["event"]) or g["name"]
        g["open"], g["not_listed"] = counts.get(g["event"]) or (None, None)
    return out


# NOT LISTED (Jack 2026-12-09, of "RELIGHT: 14 events (294 mkts) listed (~$3,438/day), 0 mkts denied":
# "in these emails, also show number of markets not listed in event, not just number listed"). Each
# listed event's markets Kalshi lists as open, and how many of them are not on the list: the denied,
# the held and the off on purpose the email names, and any the scan never judged (no reward program on
# them, or outside the wave's screens). The head and the email say it only when every event was read.
N_EVENT_COUNTS = 200     # events counted (one Kalshi read each); past it, the total is not said


def _already(e: dict) -> int:
    """An event's open markets on the list before this relight (listed in an earlier pass)."""
    if e.get("open") is None or e.get("not_listed") is None:
        return 0
    return max(0, e["open"] - e["not_listed"] - (e.get("markets") or 0))


def event_market_counts(events, on_list) -> dict:
    """{event: (open markets, of them not on the list)}; an event whose read fails or comes back
    empty is left out (unknown, never 0)."""
    out = {}
    try:
        sys.path.insert(0, HERE)
        from kalshi_reads import kalshi_get
    except Exception:  # noqa: BLE001
        return out
    for e in list(events)[:N_EVENT_COUNTS]:
        try:
            ms = (kalshi_get("/markets", {"event_ticker": e, "limit": 1000}) or {}).get("markets") or []
        except Exception:  # noqa: BLE001
            continue
        op = [m.get("ticker") for m in ms if m.get("status") in ("active", "open")]
        if op:
            out[e] = (len(op), sum(1 for t in op if t not in on_list))
    return out


# ...and in the WAVE and DARK alerts (Jack 2026-12-09, after the relight's: "do the same for the
# DARK and WAVE alert emails"): a wave's greenlit (or held) events, a DARK alert's events
def _on_list():
    """The wave list's markets, or None when it can't be read (then no count is said)."""
    try:
        return load(LIST).get("markets") or {}
    except (OSError, ValueError, AttributeError):
        return None


def ticker_events(tickers) -> dict:
    """{ticker: Kalshi's event ticker}: one /markets read per 100 tickers; a miss keeps the
    ticker less its last part (a wrong guess reads back empty: unknown, never 0)."""
    tickers = list(dict.fromkeys(tickers))
    out = {t: t.rsplit("-", 1)[0] for t in tickers}
    try:
        sys.path.insert(0, HERE)
        from kalshi_reads import kalshi_get
    except Exception:  # noqa: BLE001
        return out
    for k in range(0, len(tickers), 100):
        try:
            ms = (kalshi_get("/markets", {"tickers": ",".join(tickers[k:k + 100])}) or {}).get("markets") or []
        except Exception:  # noqa: BLE001
            continue
        for m in ms:
            if m.get("ticker") in out and m.get("event_ticker"):
                out[m["ticker"]] = m["event_ticker"]
    return out


def _row_events(r: dict):
    """Every event a detector row counts, or None when its file names fewer (an older file kept
    only the 25 richest)."""
    evs = r.get("event_tickers") or [e["event"] for e in r.get("event_list") or []]
    return evs if evs and len(evs) == r.get("events") else None


def _group_counts(rows, cnt: dict):
    """(open, not listed) over every event of these rows; None unless every event was read."""
    evs = []
    for r in rows:
        e = _row_events(r)
        if e is None:
            return None
        evs += e
    if not evs or any(e not in cnt for e in evs):
        return None
    return sum(cnt[e][0] for e in evs), sum(cnt[e][1] for e in evs)


def deny_reason_text(reason: str, n: int, bar: float, cap=None, bank_max=None) -> str:
    """One relight denial reason in words (Jack 2026-11-18, "reword the alert", after asking
    "why denied" of "211 mkts denied ... Denied because: 211 under bar")."""
    if reason == "under bar":
        at = (f"even sized up to {cap:g}x the wave's bank size ({bank_max:,} a side, cheap tiers on top)"
              if cap and bank_max else "at the most the wave would list them at")
        return (f"{n:,} under the ${bar:.2f} bar: their share of the pool {at} projects under ${bar:.2f} "
                f"in the hours left in their period (Kalshi pays nothing under $1 a market per period)")
    if reason == "no book":
        return f"{n:,} with no book to judge (an empty side, or no book read)"
    if reason == "no quotable side":
        return f"{n:,} with no quotable side (both sides outside the wave's price band)"
    if reason == "off on purpose":
        return f"{n:,} off on purpose (the wave's own caps rest nothing on them; not counted as denied)"
    return f"{n:,} {reason}"


# LEFT OUT, BY NAME (Jack 2026-12-08, of "RELIGHT: 1 event (2 mkts) listed (~$1/day), 43 mkts denied":
# "which 43 denied? says 42 under the bar...is that based on previous resting size? whats needed to
# get it over the bar?", then "yes fix both"). Each registry wave's scan writes the markets it left
# out (pvd_scan.py LEFT_OUT), relight_watch.py attaches them, and the alert names them: the most the
# wave would list each at (not what it rested before), what that projects in the hours LEFT in its
# period, the orders ahead of it, and what would clear the bar. A market every side of which the
# wave's own caps hold at 0 (KXJEFFRIESFIRST) is "off on purpose", not counted as denied.
MID_PERIOD_MIN = 60      # listed this long after its period started = listed mid-period
N_DENIED_TEXT = 5        # denied names in the text
N_DENIED_BODY = 200      # ...and in the email (a crypto / FX relight can leave thousands out)


def left_out_of(r: dict) -> tuple:
    """(skips by reason, the named left-out markets) of each list's latest pass in the window:
    from the wave's left-out file where relight_watch found one, else the log line's counts."""
    last_pass = {}
    for p in r.get("passes") or []:
        if p.get("skipped") is not None:
            last_pass[p["where"]] = p
    lo = r.get("left_out") or {}
    skipped, recs = collections.Counter(), []
    for w, p in last_pass.items():
        doc = lo.get(w)
        if isinstance(doc, dict):
            skipped.update({str(k): int(v) for k, v in (doc.get("skipped") or {}).items()})
            recs += [dict(x, wave=_wave_of(w)) for x in doc.get("markets") or [] if isinstance(x, dict)]
        else:
            skipped.update(p["skipped"])
    return skipped, recs


def _span(vals, fmt) -> str:
    a, b = fmt(min(vals)), fmt(max(vals))
    return a if a == b else f"{a}-{b}"


def _usd0(v) -> str:
    return f"${v:,.0f}"


def _usd2(v) -> str:
    return f"${v:,.2f}"


def _ctr(v) -> str:
    return f"{v / 1000:,.0f}k" if v >= 10000 else f"{v:,.0f}"


def _hrs(h) -> str:
    return f"{h:.0f} h" if h >= 2 else f"{h * 60:.0f} min"


def _et_day(t) -> str:
    """'Thu 12/11 12:00 AM ET' for an aware UTC time."""
    return f"{to_et(t).strftime('%a %m/%d')} {et_clock(t)} ET"


def under_bar_named(recs: list, bar: float) -> str:
    """The named under-bar markets in one sentence (after "N under the $1.10 bar: ")."""
    tr = [x for x in recs if x.get("tried")]
    if not tr:
        return deny_reason_text("under bar", len(recs), bar).split(": ", 1)[1]
    ends = [t for t in sorted({_iso(x["end"]) for x in tr if x.get("end")} - {None})]
    end_s = (_et_day(ends[0]) if len(ends) == 1 else f"{_et_day(ends[0])} to {_et_day(ends[-1])}") if ends else ""
    s = (f"at the most the wave would list each at now ({_span([x['tried']['usd'] for x in tr], _usd0)} of orders "
         f"at the touch, its size-ups and $ ceiling included; not what it rested before) they project "
         f"{_span([x['tried']['proj'] for x in tr], _usd2)} in the "
         f"{_span([x['hrs'] for x in tr if x.get('hrs') is not None] or [0], _hrs)} left in their period"
         + (f" ({'it ends' if len(ends) == 1 else 'they end'} {end_s})" if end_s else "")
         + ". Left off the list, they banked nothing this period, so the bar has to come from the hours left "
           "(Kalshi pays nothing under $1 a market per period)")
    cl = [x["clears"] for x in tr if (x.get("clears") or {}).get("x")]
    if cl:
        s += (f". Clearing it would take {_span([c['usd'] for c in cl], _usd0)} of orders each "
              f"({_span([c['bid'] + c['ask'] for c in cl], _ctr)} contracts), "
              f"{_usd0(sum(c['usd'] for c in cl))} in all" + (f" for the {len(cl)} that can" if len(cl) < len(tr) else ""))
    never = [x for x in tr if x.get("clears") and not x["clears"].get("x")]
    if never:
        s += f"; {len(never)} can't clear it at any size"
    return s


def left_line(x: dict) -> str:
    """One left-out market for the email."""
    t, why = x.get("t"), x.get("why")
    if why == "no book":
        b = x.get("book")
        return f"{t}  no book to judge: " + ("no book read" if b in (None, "", "no read") else f"an empty side (book {b})")
    if why == "no quotable side":
        return f"{t}  book {x.get('book')}: no side inside the wave's price band"
    if why == "off on purpose":
        return f"{t}  book {x.get('book')}: off on purpose (the wave's caps rest nothing on it)"
    tr, c = x.get("tried") or {}, x.get("clears") or {}
    sides = [sd for sd in ("bid", "ask") if (tr.get(sd) or 0) > 0]
    quotes = "both sides" if len(sides) == 2 else f"{sides[0]} only" if sides else "sized 0"
    ahead = sum((x.get("ahead") or {}).get(sd) or 0 for sd in sides)
    s = (f"{t}  book {x.get('book')}, {quotes}, {_ctr(ahead)} ahead: {_usd2(tr.get('proj') or 0)} at "
         f"{_usd0(tr.get('usd') or 0)} ({_ctr((tr.get('bid') or 0) + (tr.get('ask') or 0))}) "
         f"in {_hrs(x.get('hrs') or 0)}")
    if c.get("x"):
        s += f"; clears at {_usd0(c['usd'])} ({_ctr(c['bid'] + c['ask'])})"
    elif c:
        s += f"; no size clears it (tops out at {_usd2(c.get('proj') or 0)})"
    return s


def left_short(x: dict) -> str:
    """A denied market for the text: '28AR-WMOO $0.71 at $1,500, clears $2,340'."""
    tr, c = x.get("tried") or {}, x.get("clears") or {}
    if x.get("why") != "under bar":
        return f"{x.get('t')}: {x.get('why')}"
    return (f"{x.get('t')}: {_usd2(tr.get('proj') or 0)} at {_usd0(tr.get('usd') or 0)}"
            + (f", clears {_usd0(c['usd'])}" if c.get("x") else ", no size clears" if c else ""))


# HELD, BY NAME (Jack 2026-12-09, of "RELIGHT: 50 events (242 mkts) listed (~$293/day), 13 mkts denied,
# 2 held over budget": "why 15 not quoting", then "yes fix both"): the email named the denied, not the
# held. Each registry wave's left-out file now carries the markets its pass held over budget (best ROI
# first: the next to list when room frees) and the smallest raise of its budget that lists them all.
# And a pass that only held markets, an hour or more into their period, is not headed RELIGHT
# (06:46Z 12/09: "RELIGHT: 4 mkts held over budget, none listed" was a mid-period pass).
N_HELD_TEXT = 3          # held names in the text
N_HELD_BODY = 200        # ...and in the email


def held_out_of(r: dict) -> tuple:
    """(the markets held over budget in each list's latest pass, best ROI first; {wave: that pass's
    budget numbers}): from the left-out files relight_watch found, for lists still holding some."""
    held = {w: n for w, n in (r.get("held") or {}).items() if n}
    recs, budgets = [], {}
    for w, doc in (r.get("left_out") or {}).items():
        if not (held.get(w) and isinstance(doc, dict)):
            continue
        hs = [dict(x, wave=_wave_of(w), at=doc.get("at")) for x in doc.get("held") or [] if isinstance(x, dict)]
        if hs:
            recs += hs
            if isinstance(doc.get("budget"), dict):
                budgets[_wave_of(w)] = doc["budget"]
    recs.sort(key=lambda x: -((x.get("usd_day") or 0) / x["usd"] if x.get("usd") else 0.0))
    return recs, budgets


def held_mid_period(recs: list):
    """True: every held market's period started MID_PERIOD_MIN+ before its pass (not a new period);
    False: some period just started; None: no named held market to tell by."""
    if not recs:
        return None
    for x in recs:
        st, at = _iso(x.get("start")), _iso(x.get("at"))
        if not (st and at) or at - st < timedelta(minutes=MID_PERIOD_MIN):
            return False
    return True


def _quotes(bid, ask) -> str:
    return "both sides" if bid and ask else "bid only" if bid else "ask only" if ask else "sized 0"


def held_line(x: dict) -> str:
    """One held-over-budget market for the email."""
    b, a = x.get("bid") or 0, x.get("ask") or 0
    return (f"{x.get('t')}  book {x.get('book')}, {_quotes(b, a)}: {_usd2(x.get('usd_day') or 0)}/day, "
            f"{_usd2(x.get('proj') or 0)} in {_hrs(x.get('hrs') or 0)}, at {_usd0(x.get('usd') or 0)} "
            f"({_ctr(b + a)})")


def held_short(x: dict) -> str:
    """A held market for the text: '28MS-TMAS: $1.06/day at $12,375'."""
    return f"{x.get('t')}: {_usd2(x.get('usd_day') or 0)}/day at {_usd0(x.get('usd') or 0)}"


def held_more(budgets: dict, recs: list) -> str:
    """'w1111-elec2028 +$29,194 ($29,194 at risk if every side fills, ~$2.65/day)', per wave."""
    out = []
    for w, b in sorted(budgets.items()):
        mine = [x for x in recs if x.get("wave") == w]
        out.append(f"{w} +{_usd0(b.get('more') or 0)} (they put {_usd0(b.get('held_usd') or 0)} at risk if every "
                   f"side fills, ~{_usd2(sum(x.get('usd_day') or 0 for x in mine))}/day)")
    return "; ".join(out)


def relight_msg(r: dict, want_html: bool = False):
    """(text, push, subject, body, big) of a relight alert; with want_html, the
    email's HTML part follows (_relight_html)."""
    n_mk, usd = r.get("listed") or 0, r.get("usd_day") or 0
    p0, p1, jump = r.get("programs_before"), r.get("programs_now"), r.get("programs_jump") or 0
    evs = relight_names(r)
    # each list's latest pass only: the same wave's 15-min passes skip the same markets again
    last_pass = {}
    for p in r.get("passes") or []:
        if p.get("skipped") is not None:
            last_pass[p["where"]] = p
    skipped, left = left_out_of(r)
    off_n = skipped.pop("off on purpose", 0)
    d_mk = sum(skipped.values())
    named_ub = [x for x in left if x.get("why") == "under bar"]
    late_n = sum(e.get("late") or 0 for e in evs)
    # the bar the scan judged against, and the size-up it judged with (relight_watch reads
    # both): a wave with the size-up judged its "under bar" ones at up to its cap
    ps_ = r.get("passes") or []
    bar = next((p["bar"] for p in reversed(ps_) if p.get("bar")), 1.10)
    n_sized = sum(p.get("sized") or 0 for p in ps_)
    up = max((p for p in ps_ if p.get("sized_cap")), key=lambda p: p["sized_cap"], default={})
    ub_up = sum(p["skipped"].get("under bar") or 0 for p in last_pass.values() if p.get("sized_cap"))
    named = sum(e["markets"] for e in evs)
    g = (f"{plural(len(evs), 'event')} ({n_mk:,} mkts)" if evs and named == n_mk
         else plural(n_mk, "market"))
    # NOT LISTED: the listed events' open markets off the list, said only when every event was read
    off_ev = (sum(e["not_listed"] for e in evs)
              if evs and all(e.get("not_listed") is not None for e in evs) else None)
    off_clause = f", {off_ev:,} of their mkts not listed" if off_ev is not None else ""
    # "listed", not "greenlit" (Jack 2026-11-11: the 11/11 relight texts said "247
    # markets greenlit" for markets the old-wave lock kept dark): a listing is
    # checked on Kalshi 20 min later (pvd_waves.py darkcheck), and a DARK alert follows
    # a NEW wave the 24/7 wave check listed in the window (relight_watch.py "new_waves"):
    # its programs are the jump, and its markets are listed by the check, not by the
    # relight tasks (2026-11-11 16:22Z: "programs 5513 -> 6316 (+803), 0 listed" was
    # w1111-statenom, 654 mkts listed at 16:08Z)
    # HELD OVER BUDGET (Jack 2026-12-02: "Yes, both", after "why didnt i get email for relight of the upcoming US elections markets?"; the 11/25 05:07Z alert read "162 mkts listed, 0 mkts
    # denied" while 94 relit primaries sat out over the scan budget): each wave's latest count
    held = {w: n for w, n in (r.get("held") or {}).items() if n}
    held_n = sum(held.values())
    budget = next((p["budget"] for p in reversed(ps_) if p.get("budget")), None)
    nw = r.get("new_waves") or []
    nw_mk, nw_usd = sum(w.get("markets") or 0 for w in nw), sum(w.get("usd_day") or 0 for w in nw)
    nw_names = ", ".join(w["name"] for w in nw)
    mid = bool(n_mk) and late_n >= n_mk          # every listed market came mid-period
    held_recs, held_bud = held_out_of(r)
    held_mid = held_mid_period(held_recs)
    if mid:
        head = (f"MID-PERIOD LISTING: {g} cleared the bar (~${usd:,.0f}/day){off_clause}, {d_mk:,} mkts still denied"
                + (f", {held_n:,} held over budget" if held_n else ""))
    elif n_mk:
        # the $/day is the LISTED markets' (it read as the denied ones' after "denied")
        head = (f"RELIGHT: {g} listed (~${usd:,.0f}/day){off_clause}, {d_mk:,} mkts denied"
                + (f", {held_n:,} held over budget" if held_n else ""))
    elif held_n and not nw:
        # a pass that only held markets: a relight only if their period just started
        if held_mid is None:      # no named held market to tell the period by
            head = f"HELD: {held_n:,} mkts over budget, none listed: the scan budget is used up"
        else:
            head = (f"{'MID-PERIOD' if held_mid else 'RELIGHT'}: {held_n:,} mkts held over budget, none listed: "
                    f"the scan budget is used up")
    elif nw:
        head = (f"RELIGHT: programs {p0} -> {p1} (+{jump:,}) = new wave {nw_names}, "
                f"{nw_mk:,} mkts listed (~${nw_usd:,.0f}/day)")
    else:
        head = (f"RELIGHT: programs {p0} -> {p1} (+{jump:,}), none listed by the relight tasks: "
                f"the wave check judges new series next (a WAVE alert follows if they fit)")
    tot = collections.Counter()
    where = collections.Counter()      # the wave (or pass) that listed them, its markets
    for p in r.get("passes") or []:
        tot.update({"new": p["new"], "relit": p["relit"], "extended": p["extended"],
                    "unsplit": p.get("unsplit") or 0})
        w = str(p.get("where") or "").split(" / ", 1)[-1]
        where[w[5:].replace(" main", "") if w.startswith("wave ") else w] += p["taken"]
    whys = [f"Listed because: their share of the pool projects over the ${bar:.2f} bar by the period end "
            f"(new {tot['new']}, relit {tot['relit']}, extended {tot['extended']}"
            + (f", split unknown {tot['unsplit']}" if tot["unsplit"] else "") + ")"
            + (f"; {n_sized:,} of them only sized up, to at most {up['sized_cap']:g}x the wave's bank size"
               if n_sized and up else ""),
            "By wave: " + ", ".join(f"{w} {n:,}" for w, n in where.most_common()),
            "Quoting checked on Kalshi 20 min after listing: a DARK alert follows if they rest nothing"
            ] if n_mk else []
    if n_mk and off_ev:
        whys.append(f"Not listed: {off_ev:,} of these events' open mkts are not on the list -- any denied or held "
                    f"below, and any the scan never judged (no reward program on them, or outside the wave's "
                    f"screens)")
    if late_n:
        ls = [e for e in evs if e.get("late")]
        since = min(e["since"] for e in ls if e.get("since"))
        stops = [e["stop"] for e in ls if e.get("stop")]
        whys.append(("Not a new period" if mid else f"{late_n:,} of them listed mid-period")
                    + f": their programs have run since {_et_day(since)}"
                    + (f" (to {_et_day(max(stops))})" if stops else "")
                    + ". A market left off the list is judged again every 15 min; "
                    + ("these" if mid else "those") + " cleared the bar on this pass")
    held_late = ""
    if held_n and not n_mk and not nw and held_mid:
        held_late = (f"Not a new period: their programs have run since "
                     f"{_et_day(min(_iso(x['start']) for x in held_recs))} (to "
                     f"{_et_day(max(_iso(x['end']) for x in held_recs))}). A market left off the list is judged "
                     f"again every 15 min; these cleared the bar on this pass, but the budget has no room")
        whys.append(held_late)
    den_text = ""      # the text's denied line: the named sentence is the email's (900 chars)
    if d_mk:
        parts, parts_t = [], []
        for k, v in skipped.most_common():
            if k == "under bar" and named_ub and len(named_ub) == v:
                parts.append(f"{v:,} under the ${bar:.2f} bar: " + under_bar_named(named_ub, bar))
                parts_t.append(deny_reason_text(k, v, bar))
            elif k == "under bar" and ub_up:
                if v - ub_up:
                    parts.append(deny_reason_text(k, v - ub_up, bar))
                    parts_t.append(parts[-1])
                parts.append(deny_reason_text(k, ub_up, bar, up.get("sized_cap"), up.get("bank_max")))
                parts_t.append(parts[-1])
            elif v:
                parts.append(deny_reason_text(k, v, bar))
                parts_t.append(parts[-1])
        whys.append("Denied because: " + "; ".join(parts))
        den_text = "Denied because: " + "; ".join(parts_t)
    offs = [x for x in left if x.get("why") == "off on purpose"]
    if off_n:
        whys.append(f"Not counted: {off_n:,} off on purpose (the wave's own caps rest nothing on them)"
                    + (": " + ", ".join(x["t"] for x in offs[:5]) if offs else ""))
    if held_n:
        whys.append(f"Held because: over the scan budget{f' (${budget:,.0f})' if budget else ''} -- the scan takes the "
                    f"best ROI first and stops at it; the rest wait for room (an ending period frees it, or raise "
                    f"it: pvd_waves.py set NAME budget N). Held by wave: "
                    + ", ".join(f"{(w.split(' / ', 1)[-1][5:].replace(' main', '') if w.split(' / ', 1)[-1].startswith('wave ') else w)} {n:,}"
                                for w, n in sorted(held.items(), key=lambda kv: -kv[1]))
                    + (f". To list them all: {held_more(held_bud, held_recs)}" if held_bud else ""))
    auto = [w for w in nw if str(w.get("note") or "").startswith("auto")]   # the check's own adds
    for w in nw:
        by = ("by the 24/7 wave check, its own WAVE alert sent" if w in auto
              else "by hand (/market-wave)")
        whys.append(f"New wave {w['name']} (added {str(w.get('added') or '')[11:16]}Z {by}): "
                    f"{w.get('markets') or 0:,} mkts on the list, {plural(len(w.get('series') or []), 'series')}")
    if nw and not n_mk:
        whys.append("Quoting checked on Kalshi 20 min after listing: a DARK alert follows if they rest nothing")
    if jump:
        whys.append(f"Programs {p0} -> {p1} (+{jump:,})")
    why = "\n".join(whys)
    # the text's held line, short too: the wave, its count and the raise that lists them (the names follow)
    held_text = ("Held because: over the scan budget" + (f" (${budget:,.0f})" if budget else "") + ": "
                 + ", ".join(f"{_wave_of(w)} {n:,}" + (f" (+{_usd0(held_bud[_wave_of(w)].get('more') or 0)} lists "
                                                       f"them all)" if _wave_of(w) in held_bud else "")
                             for w, n in sorted(held.items(), key=lambda kv: -kv[1]))) if held_n else ""
    lines = ([head] + [den_text if den_text and w.startswith("Denied because: ")
                       else held_text if held_text and w.startswith("Held because: ") else w for w in whys]
             + [f"+{i}. {text_name(e['name'])}" for i, e in enumerate(evs[:N_NAMES], 1)])
    if evs and named < n_mk:
        lines.append(f"(+{n_mk - named} mkts no longer on the list)")
    if held_recs:          # before the denied: the text is cut at 900 chars, and these clear the bar
        lines.append("Held over budget, best ROI first:")
        lines += [f"h{i}. {held_short(x)}" for i, x in enumerate(held_recs[:N_HELD_TEXT], 1)]
        if len(held_recs) > N_HELD_TEXT:
            lines.append(f"(+{len(held_recs) - N_HELD_TEXT} more in the email)")
    denied_named = [x for x in left if x.get("why") != "off on purpose"]
    if denied_named:
        lines.append("Denied, closest to the bar:")
        lines += [f"x{i}. {left_short(x)}" for i, x in enumerate(denied_named[:N_DENIED_TEXT], 1)]
        if len(denied_named) > N_DENIED_TEXT:
            lines.append(f"(+{len(denied_named) - N_DENIED_TEXT} more in the email)")
    text = "\n".join(lines)
    if len(text) > TEXT_CHARS:
        text = text[: TEXT_CHARS - 3] + "..."
    body = [head, why, "", f"{N_NAMES} NAMES (+ listed)"]
    body += [f"  +{i}. {ascii_text(e['name'])}  [{e['event']}, {plural(e['markets'], 'mkt')}"
             + (f" listed, {e['not_listed']:,} not listed"
                + (f", {_already(e):,} already on the list" if _already(e) else "")
                + f" ({e['open']:,} open)]"
                if e.get("not_listed") is not None else "]")
             for i, e in enumerate(evs[:N_NAMES], 1)]
    if len(evs) > N_NAMES:
        body.append(f"  +{len(evs) - N_NAMES} more events")
    if denied_named:
        body += ["", f"DENIED, BY NAME ({len(denied_named):,}; judged again every pass, closest to the bar first)"]
        body += [f"  x {left_line(x)}" for x in denied_named[:N_DENIED_BODY]]
        if len(denied_named) > N_DENIED_BODY:
            body.append(f"  +{len(denied_named) - N_DENIED_BODY:,} more, further from the bar")
    if offs:
        body += ["", "NOT COUNTED, off on purpose (the wave's caps rest nothing on them):"]
        body += [f"  - {left_line(x)}" for x in offs]
    if held_recs:
        body += ["", f"HELD OVER BUDGET, BY NAME ({len(held_recs):,}; cleared the bar, best ROI first: the next to "
                     f"list when room frees)"]
        body += [f"  h {held_line(x)}" for x in held_recs[:N_HELD_BODY]]
        if len(held_recs) > N_HELD_BODY:
            body.append(f"  +{len(held_recs) - N_HELD_BODY:,} more, lower ROI")
    body += ["", "Passes:"] + [f"  {p['ts']} {p['where']}: {p['taken']} listed (relit {p['relit']}, new {p['new']}, "
                               f"extended {p['extended']}"
                               + (f", split unknown {p['unsplit']}" if p.get("unsplit") else "")
                               + f"), ~${p['usd_day']:,.0f}/day"
                               + (f"; skipped {p['skipped']}" if p.get("skipped") else "")
                               for p in r.get("passes") or []]
    # a jump that is a new wave the check added was texted by its own WAVE alert
    big = n_mk >= 100 or held_n >= 100 or (jump >= 1000 and not auto)
    out = (text, short(head, 150), "market-wave relight: " + short(head, 150), "\n".join(body), big)
    if not want_html:
        return out
    page = _relight_html(r, dict(n_mk=n_mk, usd=usd, evs=evs, named=named, skipped=skipped, d_mk=d_mk, bar=bar,
                                 ub_up=ub_up, up=up, n_sized=n_sized, held=held, held_n=held_n, budget=budget,
                                 off_ev=off_ev,
                                 nw=nw, auto=auto, jump=jump, p0=p0, p1=p1, tot=tot, where=where,
                                 left=left, named_ub=named_ub, offs=offs, off_n=off_n, mid=mid, late_n=late_n,
                                 late_line=next((w for w in whys if w.startswith(("Not a new period",
                                                                                  f"{late_n:,} of them listed"))), "")
                                 if late_n else held_late, held_recs=held_recs, held_bud=held_bud,
                                 held_mid=held_mid))
    return out + (page,)


def _wave_of(where: str) -> str:
    """'waves task / wave w1111-elec2028 main' -> 'w1111-elec2028' (a pass's list, short)."""
    w = str(where or "").split(" / ", 1)[-1]
    return w[5:].replace(" main", "") if w.startswith("wave ") else w


# THE RELIGHT EMAIL AS A PAGE (Jack 2026-12-07: "format this email better", of "market-wave
# relight: RELIGHT: 14 events (14 mkts) listed (~$4/day), 45 mkts denied" -- the reasons as
# run-on sentences and each pass's skips as a Python dict). The HTML part: what was listed and
# its $/day, the events, the denied by reason, the held over budget, then the passes.
def _relight_html(r: dict, x: dict) -> str:
    import alert_html as ah
    n_mk, evs, bar = x["n_mk"], x["evs"], x["bar"]
    if n_mk and x.get("mid"):
        head = (f"Listed mid-period: {plural(n_mk, 'market')}" + (f" in {plural(len(evs), 'event')}" if evs else "")
                + f", ~${x['usd']:,.0f}/day")
        tone = "ink"
    elif n_mk:
        head = (f"Relit {plural(n_mk, 'market')}" + (f" in {plural(len(evs), 'event')}" if evs else "")
                + f", ~${x['usd']:,.0f}/day")
        tone = "good"
    elif x["held_n"] and not x["nw"]:
        head, tone = (("Mid-period: " if x.get("held_mid") else "")
                      + f"{x['held_n']:,} markets held over the scan budget, none listed"), "amber"
    elif x["nw"]:
        head, tone = ("New wave " + ", ".join(w["name"] for w in x["nw"]) + " listed by the wave check", "blue")
    else:
        head, tone = f"Programs {x['p0']} -> {x['p1']} (+{x['jump']:,}), none listed by the relight tasks", "ink"
    waves = [w for w, n in x["where"].most_common() if n]
    sub = ([x["late_line"].split(". ", 1)[0][:1].lower() + x["late_line"].split(". ", 1)[0][1:]]
           if x.get("late_line") else []) \
        + ([f"{x['off_ev']:,} of their mkts not listed"] if n_mk and x.get("off_ev") is not None else [])         + [f"{x['d_mk']:,} denied"] + ([f"{x['off_n']:,} off on purpose"] if x.get("off_n") else []) \
        + ([f"{x['held_n']:,} held over budget"] if x["held_n"] else []) \
        + ([f"by wave: " + ", ".join(f"{w} {x['where'][w]:,}" for w in waves)] if n_mk and waves else []) \
        + ([f"programs {x['p0']} -> {x['p1']} (+{x['jump']:,})"] if x["jump"] else [])
    tot = x["tot"]
    parts = [ah.headline(ah.esc(head), tone=tone, sub_html=ah.esc(" · ".join(sub))),
             ah.tiles([("Listed", f"{n_mk:,}", "good" if n_mk else "muted",
                        (f"{plural(len(evs), 'event')}, ~${x['usd']:,.0f}/day" if n_mk else "")),
                       ("Relit / new / extended", f"{tot['relit']} / {tot['new']} / {tot['extended']}", "ink"),
                       ("Denied", f"{x['d_mk']:,}", "muted"),
                       ("Held over budget", f"{x['held_n']:,}", "amber" if x["held_n"] else "muted")])]
    if evs and any(e.get("not_listed") is not None for e in evs):
        # NOT LISTED: each event's open markets off the list ("?" = its read failed)
        pre = any(_already(e) for e in evs[:30])        # some listed before this relight
        rows = [[ah.esc(e["name"]), ah.esc(e["event"]), f"{e['markets']:,}",
                 f"{e['not_listed']:,}" if e.get("not_listed") is not None else "?"]
                + ([f"{_already(e):,}"] if pre else [])
                + [f"{e['open']:,}" if e.get("open") is not None else "?"] for e in evs[:30]]
        cols = ["Event", "Kalshi event", "Listed", "Not listed"] + (["Already on"] if pre else []) + ["Open"]
        parts += [ah.h("Listed", len(evs)), ah.table(cols, rows, right=set(range(2, len(cols))))]
    elif evs:
        rows = [[ah.esc(e["name"]), ah.esc(e["event"]), f"{e['markets']:,}"] for e in evs[:30]]
        parts += [ah.h("Listed", len(evs)), ah.table(["Event", "Kalshi event", "Mkts"], rows, right={2})]
    if evs:
        if len(evs) > 30:
            parts.append(ah.note(f"+{len(evs) - 30} more events"))
        if x["named"] < n_mk:
            parts.append(ah.note(f"+{n_mk - x['named']} listed markets no longer on the list"))
    if n_mk:
        parts.append(ah.note(
            ah.esc(f"Listed because their share of the pool projects over the ${bar:.2f} bar by the period end")
            + (ah.esc(f"; {x['n_sized']:,} of them only sized up, to at most {x['up']['sized_cap']:g}x the wave's "
                      f"bank size") if x["n_sized"] and x["up"] else "")
            + ". Quoting is checked on Kalshi 20 min after listing: a DARK alert follows if they rest nothing."))
    if x["d_mk"]:
        rows = []

        def meaning(expl: str) -> str:
            # deny_reason_text's sentence after its count: the part after ": ", else its brackets
            if ": " in expl:
                return expl.split(": ", 1)[1]
            return expl[expl.index("(") + 1:].rstrip(")") if "(" in expl else ""
        for k, v in x["skipped"].most_common():
            if not v:
                continue
            label = {"under bar": f"Under the ${bar:.2f} bar", "no book": "No book to judge",
                     "no quotable side": "No quotable side"}.get(k, k[:1].upper() + k[1:])
            if k == "under bar" and x.get("named_ub") and len(x["named_ub"]) == v:
                rows.append([f"<b>{ah.esc(label)}</b>", f"{v:,}", ah.esc(under_bar_named(x["named_ub"], bar))])
                continue
            if k == "under bar" and x["ub_up"]:
                if v - x["ub_up"]:
                    rows.append([f"<b>{ah.esc(label)}</b>", f"{v - x['ub_up']:,}",
                                 ah.esc(meaning(deny_reason_text(k, v - x["ub_up"], bar)))])
                rows.append([f"<b>{ah.esc(label)}</b>" + ah.small("even sized up"), f"{x['ub_up']:,}",
                             ah.esc(meaning(deny_reason_text(k, x["ub_up"], bar, x["up"].get("sized_cap"),
                                                             x["up"].get("bank_max"))))])
                continue
            rows.append([f"<b>{ah.esc(label)}</b>", f"{v:,}", ah.esc(meaning(deny_reason_text(k, v, bar)))])
        for r_ in rows:                                    # the sentence starts the cell
            r_[2] = r_[2][:1].upper() + r_[2][1:]
        parts += [ah.h("Denied", x["d_mk"]), ah.table(["Why", "Mkts", "What it means"], rows, right={1},
                                                       widths={0: "160px"})]
        dn = [y for y in x.get("left") or [] if y.get("why") != "off on purpose"]
        if dn:
            rows = []
            for y in dn[:60]:
                tr, c = y.get("tried") or {}, y.get("clears") or {}
                sides = [sd for sd in ("bid", "ask") if (tr.get(sd) or 0) > 0]
                if y.get("why") != "under bar":
                    rows.append([f"<b>{ah.esc(y.get('t'))}</b>", ah.esc(y.get("book") or ""), "", "",
                                 ah.esc(y.get("why") or ""), "", ""])
                    continue
                rows.append([
                    f"<b>{ah.esc(y.get('t'))}</b>", ah.esc(y.get("book") or ""),
                    ("both" if len(sides) == 2 else sides[0] if sides else "none")
                    + ah.small(f"{_ctr(sum((y.get('ahead') or {}).get(sd) or 0 for sd in sides))} ahead"),
                    f"{_usd0(tr.get('usd') or 0)}" + ah.small(f"{_ctr((tr.get('bid') or 0) + (tr.get('ask') or 0))} ctr"),
                    f"<b>{_usd2(tr.get('proj') or 0)}</b>" + ah.small(f"in {_hrs(y.get('hrs') or 0)}"),
                    (f"{_usd0(c['usd'])}" + ah.small(f"{_ctr(c['bid'] + c['ask'])} ctr") if c.get("x")
                     else "no size" if c else ""),
                    ah.esc(y.get("wave") or "")])
            parts += [ah.h("Denied, by market", len(dn)),
                      ah.note(ah.esc("Each judged at the most the wave would list it at now (its size-ups and $ "
                                     "ceiling included, not what it rested before), over the hours left in its "
                                     "period. Closest to the bar first; judged again every pass.")),
                      ah.table(["Market", "Book", "Quotes", "Most it lists at", "Projects", "Clears at", "Wave"],
                               rows, right={3, 4, 5})]
            if len(dn) > 60:
                parts.append(ah.note(f"+{len(dn) - 60} more in the text part of this email"))
    if x.get("offs"):
        parts.append(ah.note("<b>Not counted, off on purpose</b> (the wave's own caps rest nothing on them): "
                             + ah.chips(ah.esc(y["t"]) for y in x["offs"])))
    if x["held_n"]:
        rows = [[ah.esc(_wave_of(w)), f"{n:,}"] for w, n in sorted(x["held"].items(), key=lambda kv: -kv[1])]
        parts += [ah.h("Held over the scan budget", x["held_n"], tone="amber"),
                  ah.note(ah.esc("Over the scan budget" + (f" (${x['budget']:,.0f})" if x["budget"] else "")
                                 + ": the scan takes the best ROI first and stops at it; the rest wait for room "
                                   "(an ending period frees it, or raise it: ")
                          + ah.code("pvd_waves.py set NAME budget N") + ")."),
                  ah.table(["Wave", "Mkts"], rows, right={1})]
        hr = x.get("held_recs") or []
        if x.get("held_bud"):
            parts.append(ah.note(ah.esc("To list them all: " + held_more(x["held_bud"], hr) + ".")))
        if hr:
            rows = [[f"<b>{ah.esc(y.get('t'))}</b>", ah.esc(y.get("book") or ""),
                     _quotes(y.get("bid") or 0, y.get("ask") or 0)
                     + ah.small(f"{_ctr((y.get('bid') or 0) + (y.get('ask') or 0))} ctr"),
                     _usd0(y.get("usd") or 0), f"<b>{_usd2(y.get('usd_day') or 0)}</b>",
                     _usd2(y.get("proj") or 0) + ah.small(f"in {_hrs(y.get('hrs') or 0)}"), ah.esc(y.get("wave") or "")]
                    for y in hr[:60]]
            parts += [ah.h("Held, by market", len(hr), tone="amber"),
                      ah.note(ah.esc("Each cleared the bar at the size shown; best ROI first, the next to list "
                                     "when room frees.")),
                      ah.table(["Market", "Book", "Quotes", "At risk", "$/day", "Projects", "Wave"], rows,
                               right={3, 4, 5})]
            if len(hr) > 60:
                parts.append(ah.note(f"+{len(hr) - 60} more in the text part of this email"))
    if x["nw"]:
        rows = [[f"<b>{ah.esc(w['name'])}</b>", ah.esc(str(w.get("added") or "")[11:16] + "Z"),
                 "by the 24/7 wave check (its own WAVE alert sent)" if w in x["auto"] else "by hand (/market-wave)",
                 f"{w.get('markets') or 0:,}", f"{len(w.get('series') or [])}"] for w in x["nw"]]
        parts += [ah.h("New waves", len(x["nw"]), tone="blue"),
                  ah.table(["Wave", "Added", "By", "Mkts", "Series"], rows, right={3, 4})]
    ps = r.get("passes") or []
    if ps:
        rows = []
        for p_ in ps:
            sk = p_.get("skipped") or {}
            rows.append([ah.esc(str(p_.get("ts") or "")[5:16].replace("T", " ") + "Z"), ah.esc(_wave_of(p_["where"])),
                         f"{p_['taken']:,}", f"{p_['relit']} / {p_['new']} / {p_['extended']}"
                         + (f" / ? {p_['unsplit']}" if p_.get("unsplit") else ""),
                         f"~${p_['usd_day']:,.0f}",
                         ah.esc(", ".join(f"{k} {v:,}" for k, v in sk.items() if v) or "none")])
        parts += [ah.h("Passes", len(ps)),
                  ah.table(["When (UTC)", "List", "Listed", "Relit / new / ext", "$/day", "Skipped"], rows,
                           right={2, 4})]
    return ah.page(*parts)


# text a pick-off alert at $25+ new, a series trip or a stand-down (Jack 2026-11-20: "lower
# pick-off watch alert size to $25", was $100 -- the flag bar is $25 too, so every NEW flagged
# pick-off now texts; a manual `pickoffs --min-usd` under $25 still emails only)
PICKOFF_TEXT_USD = 25.0


def pickoff_msg(r: dict):
    """A pick-off alert from `pvd_waves.py pickoffs --json` (Jack 2026-11-08: "the
    pickoffs yesterday were unacceptable"). Line 1: how many new, $, stood down."""
    new, flagged = r.get("new") or [], r.get("flagged") or []
    acted, trips = r.get("acted") or [], r.get("series_trips") or []
    new_usd = sum(float(g.get("adverse_usd") or 0) for g in new)
    # ROUND TRIPS (Jack 2026-11-20: "Yes, add it"): a wave market whose positions opened and
    # closed again inside 24 h net -$25 or worse -- the losing leg is the closing fill, which
    # the pick-off mark never sees (AZ Kelly, ~$79 in four trips, never flagged)
    rt = r.get("roundtrips") or {}
    rt_new, rt_flagged = rt.get("new") or [], rt.get("flagged") or []
    rt_new_usd = -sum(float(g.get("net_usd") or 0) for g in rt_new)
    rt_head = (f"ROUND TRIPS: {plural(len(rt_new), 'wave mkt')} -${rt_new_usd:,.0f} new "
               f"({len(rt_flagged)} flagged, -${float(rt.get('flagged_usd') or 0):,.0f} in {rt.get('hours', 24):g}h)")
    pick = bool(new or acted)
    head = (f"PICK-OFF: {plural(len(new), 'wave mkt')} -${new_usd:,.0f} new "
            f"({len(flagged)} flagged, -${float(r.get('flagged_usd') or 0):,.0f} in {r.get('hours', 0):g}h)"
            + (f"; {len(acted)} stood down at base" if acted else "")) if pick or not rt_new else rt_head
    p = r.get("params") or {}
    whys = ([f"Why: adding fills now {p.get('min_c', 5):g}c+ and ${p.get('min_usd', 25):g}+ against us, "
             f"marked to the book with our orders out"] if pick or not rt_new else [])
    if rt_new:
        whys.append((rt_head + "; why" if pick else "Why") + f": positions opened AND closed again inside "
                    f"{rt.get('hours', 24):g}h netting ${rt.get('min_usd', 25):g}+ lost (closes matched to the newest "
                    f"open, our fill prices). Alert only: turning a market off is your word")
    if trips:
        # a trip pins its flagged markets only; the series keeps quoting (Jack 2026-12-11:
        # "keep the 3 per-strike pins. that should be the general rule")
        whys.append("Series trip: " + ", ".join(f"{t['series']} ({len(t['markets'])} mkts)" for t in trips)
                    + " -- its flagged markets pinned at base, the rest of the series keeps quoting "
                      "(a whole-series stand-down is your word)")
    leg = [g for g in flagged if not g.get("registry")]
    if leg:
        whys.append(f"{plural(len(leg), 'flagged mkt')} on legacy waves: a hand stand-down (your word)")

    # WHEN IT FILLED (Jack 2026-11-12: "Why are these emails coming? are they delayed?"
    # -> "Yes" to the fill's time in the text): a fill alerts the first time its mark is
    # past the bar, which can be hours after the fill (the 3:08 PM KXSENATENOM sweep
    # fills alerted at 5:31 and 7:02 PM as the books kept falling), so each line says
    # when it filled and how long before this check.
    at = _iso(r.get("at")) or datetime.now(timezone.utc)

    def when(g):
        t0, t1 = _iso(g.get("first")), _iso(g.get("last"))
        if t1 is None:
            return ""
        t0 = t0 or t1
        same = et_clock(t0)[-2:] == et_clock(t1)[-2:]     # a round trip's span can cross AM / PM
        span = (et_clock(t0) if t1 - t0 < timedelta(minutes=1)
                else f"{et_clock(t0, ampm=not same)}-{et_clock(t1)}")
        mins = max(0, int((at - t1).total_seconds() // 60))
        ago = f"{mins} min" if mins < 60 else f"{mins // 60}h {mins % 60:02d}m"
        return f" filled {span} ET ({'last ' if t1 - t0 >= timedelta(minutes=1) else ''}{ago} ago)"

    def one(g):
        verb = "bought" if g["side"] == "bid" else "sold"
        return (f"{g['ticker']} {verb} {g['contracts']:,.0f} @{g['vwap_c']:g}{when(g)}, mark {g['mark_c']:.1f} "
                f"(-${g['adverse_usd']:,.0f})")
    def leg(x):
        verb = ("bought {n} @{o:g}, sold @{c:g}" if x["dir"] == "long" else "sold {n} @{o:g}, bought back @{c:g}")
        return verb.format(n=f"{x['contracts']:,.0f}", o=x["open_c"], c=x["close_c"]) + f" (-${-x['usd']:,.0f})"

    def rt_one(g):
        trips_ = plural(int(g.get("legs") or 0), "closed leg")
        return (f"{g['ticker']} net -${-float(g['net_usd']):,.0f} in {trips_}{when(g)}; worst "
                + "; ".join(leg(x) for x in (g.get("worst") or [])[:2] if float(x.get("usd") or 0) < 0))
    rows = sorted(new or (flagged if not rt_new else []), key=lambda g: float(g.get("adverse_usd") or 0), reverse=True)
    lines = [head] + whys + [f"x{i}. {one(g)}" for i, g in enumerate(rows[:N_NAMES], 1)]
    rt_rows = sorted(rt_new, key=lambda g: float(g.get("net_usd") or 0))
    lines += [f"r{i}. {rt_one(g)}" for i, g in enumerate(rt_rows[:N_NAMES], 1)]
    lines += [f"DOWN {x.get('ticker') or 'series ' + x.get('series', '')} at {x['pin']} a side ({x['wave']})"
              for x in acted[:5]]
    text = "\n".join(lines)
    if len(text) > TEXT_CHARS:
        text = text[: TEXT_CHARS - 3] + "..."
    body = [head] + whys + ["", "FLAGGED (marked to the book, our orders out):"]
    body += [f"  {'NEW ' if g in new else '    '}{one(g)}  [{g['wave']}{'' if g.get('registry') else ', legacy'}, "
             f"held {g.get('pos_now', 0):+,.0f}, last fill {str(g.get('last'))[:16]}Z]" for g in flagged]
    if not flagged:
        body += ["  (none)"]
    if rt_flagged:
        body += ["", f"ROUND TRIPS (opened and closed inside {rt.get('hours', 24):g}h, net ${rt.get('min_usd', 25):g}+ lost):"]
        for g in sorted(rt_flagged, key=lambda g: float(g.get("net_usd") or 0)):
            body += [f"  {'NEW ' if g in rt_new else '    '}{rt_one(g)}  [{g['wave']}"
                     f"{'' if g.get('registry') else ', legacy'}, held {g.get('pos_now', 0):+,.0f}]"]
        body += ["  Turn one off (your word): say \"turn off <TICKER>\" in a Claude session (a pin at 0: "
                 "nothing new rests, a held position still closes)."]
    body += ["", "Stood down: " + (", ".join(f"{x.get('ticker') or x.get('series')} at {x['pin']}" for x in acted)
                                   or "nothing (legacy waves need your word; registry waves only with --act)")]
    body += ["", "Undo a stand-down: python pvd_waves.py setarg <WAVE> pin <TICKER>:<N> --unset ... or ask a Claude session."]
    do_text = (new_usd >= PICKOFF_TEXT_USD or bool(trips) or bool(acted)
               or (bool(rt_new) and rt_new_usd >= PICKOFF_TEXT_USD))
    return text, short(head, 150), "market-wave pick-off: " + short(head, 150), "\n".join(body), do_text


def dark_msg(r: dict, fetch: bool = False):
    """A DARK alert from `pvd_waves.py darkcheck --json` (Jack 2026-11-11: "ELI5 why
    market-wave didnt autoquote last night, and what needs to be fixed so that never
    happens again"): listed wave markets that rest nothing on Kalshi, why, and what
    --act did about it. Sent whenever darkcheck says alert: a new market under the
    old-wave lock, or a wave-wide episode's first check (and again only when as many
    more go dark)."""
    new = r.get("new") or []
    kinds = collections.Counter(x.get("kind") for x in new)
    # (since Jack's "stop false alarming", 11/11: only darkness seen at two checks in a
    # row alerts -- under the old-wave lock after the auto-fix, or wave-wide)
    tail = f"({r.get('two_sided', 0):,} of {r.get('checked', 0):,} checked are two-sided)"
    # NOT LISTED: their events' open markets off the list, said only when every event was read
    # (fetch: the alert task's; the tests read nothing)
    ev_of, evs, cnt = {}, [], {}
    if fetch and new:
        ev_of = ticker_events([x["ticker"] for x in new])
        evs = list(dict.fromkeys(ev_of.get(x["ticker"]) for x in new))
        on = _on_list()
        if on is not None:
            cnt = event_market_counts(evs, on)
    # (a lock alert inside a wave-wide episode already emailed reads as a lock alert)
    ep = r.get("episode") or {}
    wave_wide = bool(r.get("wave_wide")) and ep.get("email", True)
    known = bool(evs) and all(e in cnt for e in evs)
    in_ev = f" in {plural(len(evs), 'event')}" if known else ""
    nl = (f", {plural(sum(cnt[e][1] for e in evs), 'other mkt')} in those events not listed"
          if known else "")
    head = (f"DARK, WAVE-WIDE: {plural(len(new), 'listed mkt')}{in_ev} rest nothing on Kalshi at two checks "
            f"in a row {tail}{nl}" if wave_wide else
            f"DARK: {plural(len(new), 'listed mkt')}{in_ev} still rest nothing under the old-wave lock "
            f"after the auto-fix {tail}{nl}")
    reasons = collections.Counter(x.get("reason") for x in new)
    whys = ["Why: " + "; ".join(f"{n} {short(k, 70)}" for k, n in reasons.most_common(3))]
    if wave_wide and ep.get("again"):
        whys.append(f"On top of the markets already emailed since {ep.get('since')}")
    if wave_wide and r.get("after_hold"):
        # (12/08: a breaker hold or Kalshi's pause is never WAVE-WIDE by itself; these
        # were under one at the last check and are still dark after it ended)
        whys.append(f"{r['after_hold']} were under a breaker hold or Kalshi's pause at the last check "
                    f"and are still dark after it ended")
    acted = r.get("acted") or []
    if acted:
        whys.append("Did: " + "; ".join(
            f"{x['action']} {x['wave']} ({', '.join(x['series'][:3])}{'...' if len(x['series']) > 3 else ''}, "
            f"{x['markets']} mkts)" + (f" -- {x['why']}" if x.get("why") else "") for x in acted))
    elif kinds.get("lock"):
        whys.append("Did: nothing (darkcheck ran without --act): needs you")
    if kinds.get("unexplained"):
        whys.append(f"{kinds['unexplained']} dark with no reason on record: see the email")
    if kinds.get("bot"):
        whys.append(f"{kinds['bot']} dark for the bot's own reasons (guards, cutoffs, payout floor)")
    n_lim = sum(1 for x in r.get("dark_rows") or [] if x.get("kind") == "limit")
    if n_lim:
        whys.append(f"Not counted: {n_lim} listed bid-only where our own bid limit is under the book's best bid")
    lines = [head] + whys + [f"x{i}. {x['ticker']}" for i, x in enumerate(new[:N_NAMES], 1)]
    if len(new) > N_NAMES:
        lines.append(f"(+{len(new) - N_NAMES} more)")
    text = "\n".join(lines)
    if len(text) > TEXT_CHARS:
        text = text[: TEXT_CHARS - 3] + "..."
    body = [head] + whys + ["",
                            f"Listed {r.get('listed', 0):,}; checked {r.get('checked', 0):,} (20+ min into their "
                            f"listing); two-sided {r.get('two_sided', 0):,}, one-sided {r.get('one_sided', 0):,}, "
                            f"dark {r.get('dark', 0):,}."]
    if known:
        dk = collections.Counter(ev_of.get(x["ticker"]) for x in new)
        body += ["", f"THEIR EVENTS ({len(evs):,}; open on Kalshi, on the list, dark, not listed):"]
        for e in sorted(evs, key=lambda e: (-cnt[e][1], e))[:40]:
            o, f_ = cnt[e]
            body.append(f"  {e}: {o:,} open, {o - f_:,} listed ({dk[e]:,} dark), {f_:,} not listed")
        if len(evs) > 40:
            body.append(f"  +{len(evs) - 40} more events")
    body += ["", "ALL DARK, by reason:"]
    by = collections.defaultdict(list)
    for x in r.get("dark_rows") or []:
        by[x.get("reason")].append(x)
    for why, rows in sorted(by.items(), key=lambda kv: -len(kv[1])):
        body.append(f"  {len(rows)}  {why}")
        body += [f"      {'NEW ' if x in new else '    '}{x['ticker']}  [{x.get('wave') or '?'}, held "
                 f"{float(x.get('pos') or 0):+,.0f}, listed {x.get('listed_at')}]" for x in rows[:40]]
        if len(rows) > 40:
            body.append(f"      +{len(rows) - 40} more")
    one = collections.Counter(x.get("series") for x in r.get("one_rows") or [])
    if one:
        body += ["", "One-sided by series (guards: lone-ref, twin check, side caps): "
                 + ", ".join(f"{s} {n}" for s, n in one.most_common(10))]
    body += ["", "Fix by hand: python pvd_waves.py darkcheck --act (re-tunes or adopts the old-wave-lock "
                 "series); the other reasons: the IMM triage (imm-quoting-triage)."]
    # the subject keeps the whole head (the not-listed clause runs it past 150)
    return text, short(head, 150), "market-wave dark: " + short(head, 250), "\n".join(body), bool(r.get("alert"))


ALERTS_LOG = os.path.join(HERE, "run-logs", "pvd-scan", "alerts_sent.jsonl")

# BAIT NOTICES GO TO THE DIGEST (P5; Jack 2026-12-06: "build p5 and 7", P5: "Bait-watch
# emails would shrink to one line in the daily digest, unless a loss limit trips"). With
# --send a bait notice is no longer emailed or texted: each new sign is kept in
# BAIT_DIGEST and the 7am IMM digest (send_imm_digest.py, its risk-controls block,
# imm_risk_controls "Bait watch") gives the day one line. The loss limit is the pick-off
# watch's (the wave task's pass 8, run just before the bait watch's pass 10): $25+ of
# wave-market losses in 24 h still texts and emails at once. Why: 192 of the 336 wave
# alerts 11/08-12/06 were bait notices, 176 of them flash only, 1 texted; most only said
# a defense had acted. BAIT_ALERTS_EMAIL=1 sends them as before.
BAIT_DIGEST = os.path.join(HERE, "run-logs", "pvd-scan", "bait_digest.jsonl")
BAIT_DIGEST_KEEP_DAYS = 30


def bait_email_on() -> bool:
    return os.environ.get("BAIT_ALERTS_EMAIL", "").strip() == "1"


def record_bait_digest(r: dict, path: str = "", now: datetime = None) -> int:
    """Keep the run's new bait signs (bait_watch.py --json "new") for the digest's one
    line, one row each with the time kept ("at"); rows older than BAIT_DIGEST_KEEP_DAYS
    go. Returns the rows added."""
    path = path or BAIT_DIGEST
    now = now or datetime.now(timezone.utc)
    at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    cut = (now - timedelta(days=BAIT_DIGEST_KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    new = [dict({k: v for k, v in it.items() if k != "key"}, at=at) for it in (r.get("new") or [])]
    keep = []
    try:
        with open(path, encoding="utf-8") as fh:
            for ln in fh:
                try:
                    row = json.loads(ln)
                except ValueError:
                    continue
                if str(row.get("at", "")) >= cut:
                    keep.append(row)
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for row in keep + new:
            fh.write(json.dumps(row) + "\n")
    os.replace(tmp, path)
    return len(new)


def bait_line(it: dict) -> str:
    """One bait-watch item in plain words (bait_watch.py)."""
    t, side, k = it["ticker"], it.get("side", ""), it["kind"]
    when = f"{str(it.get('ts', ''))[11:16]}Z"
    if k == "bait stop":
        return (f"BAIT STOP {t} {side} @{it['px']:g}c {when}: a taker of exactly our {it['n']:,.0f} took the whole "
                f"rung on a thin top our quote had jumped to" + (" (dry: logged only)" if it.get("dry")
                                                                  else "; that side out till midnight ET"))
    if k == "toxic halt":
        return (f"TOXIC {t} {side} {when}: picked off {it['times']}x in 24h (filled {it['px']:g}c, "
                f"{it['mark']:g}c {it['after_min']} min later); side paused 30 min")
    if k.startswith("swept"):
        return (f"{k.upper()} {it['event']} {when}: {t} {side} @{it['px']:g}c taken ({it['n']:,.0f} ct), "
                f"trip {it['trip']} in 30 min; {it['pulled']} orders pulled {it['hold_min']} min")
    if k == "flash":
        return (f"FLASH {t} {side}: a better price shown and pulled {it['times']}x since {it['first'][11:16]}Z; "
                f"the join wait kept us out each time")
    return f"{k} {t} {side} {when}"


def bait_msg(r: dict):
    """A bait-watch alert from `bait_watch.py --json` (Jack 2026-11-11: "Be extremely careful for
    baiters, notify me when something suspicious occurs", "Just cover market wave"). Texts on
    hard evidence only."""
    new = r.get("new") or []
    order = {"bait stop": 0, "swept 3x": 1, "toxic halt": 2, "swept 2x": 3, "flash": 4}
    new = sorted(new, key=lambda i: (i["level"] != "text", order.get(i["kind"], 9), i.get("ts", "")))
    kinds = collections.Counter(i["kind"] for i in new)
    head = (f"BAIT WATCH: {plural(len(new), 'suspicious sign')} on wave mkts - "
            + ", ".join(f"{v} {k}" for k, v in sorted(kinds.items(), key=lambda kv: order.get(kv[0], 9))))
    loud = [i for i in new if i["level"] == "text"]
    whys = ["Why: " + ("hard evidence of baiting -- the bot already pulled or stood down that side"
                       if loud else "the bot's bait defenses acted on these; check the fills if one keeps coming")]
    lines = [head] + whys + [f"!{n}. {bait_line(i)}" for n, i in enumerate(new[:N_NAMES], 1)]
    text = "\n".join(lines)
    if len(text) > TEXT_CHARS:
        text = text[: TEXT_CHARS - 3] + "..."
    body = [head] + whys + ["", "NEW:"] + [f"  [{i['level']}] {bait_line(i)}  ({i.get('wave')})" for i in new]
    body += ["", "Text = bait stop or swept 3x. Email only = toxic halt, swept 2x, flash (3+ in 60 min). "
             "Fills that went against us on wave markets come in the PICK-OFF alerts (pass 8).",
             "Checked every 15 min on market-wave markets only (bait_watch.py, relight task pass 10)."]
    return text, short(head, 150), "market-wave bait: " + short(head, 150), "\n".join(body), bool(loud)


def upcoming_reason(r: dict) -> str:
    """deny_reason, with the live-price ladders (type B) named as such."""
    if any(LADDER_WHY in w for w in r.get("why") or []):
        return "live-price ladders (type B: a fair first)"
    return deny_reason(r)


def _upcoming_window(w: dict, now: datetime, fetch_titles: bool) -> dict:
    """One noticed start window: its line 1, reasons, preflight line, names and email block."""
    rows = w.get("series") or []
    st = _iso(w.get("start"))
    when = et_when(st, now) if st else str(w.get("start"))
    green_s = set(w.get("new_fit_series") or []) | set(w.get("new_near_series") or [])
    ask_s = set(w.get("new_check_series") or [])
    if w.get("notice") == "greenlit":
        green, held = [r for r in rows if r["series"] in green_s], held_new(rows, ask_s)   # new shapes beside it
    else:
        green, held = [], [r for r in rows if r["series"] in ask_s]
    shape = w.get("notice") == "needs-you" and bool(w.get("new_shape_over_bar"))
    denied, few = split_few([r for r in rows if r["verdict"] in DENIED and r not in held])
    before = [r for r in rows if r.get("alerted_before") and r["verdict"] in ("FIT", "NEAR", "NEW")]
    already = [r for r in rows if r["verdict"] in ("LISTED", "QUOTED", "MEMBER")]
    g_ev, g_mk = sum(r["events"] for r in green), sum(r["markets"] for r in green)
    g_pool = sum(r["pool_day"] for r in green)
    h_ev, d_ev = sum(r["events"] for r in held), sum(r["events"] for r in denied)
    f_ev = sum(r["events"] for r in few)
    nw = f", {f_ev:,} not a wave" if few else ""
    if green:
        head = f"UPCOMING WAVE {when}: {plural(g_ev, 'event')} would be greenlit, {d_ev:,} denied{nw}"
        size = f"{g_mk:,} mkts, ${g_pool:,.0f}/day pools"
        short_head = f"{when}: {plural(g_ev, 'event')} would be greenlit"
    elif shape:
        head = (f"UPCOMING, YOUR CALL (new shape) {when}: {plural(h_ev, 'event')} would be held for you, "
                f"0 greenlit, {d_ev:,} denied{nw}")
        size = f"{sum(r['markets'] for r in held):,} mkts, ${sum(r['pool_day'] for r in held):,.0f}/day pools"
        short_head = f"{when}: {plural(h_ev, 'event')} new shape, held for you"
    else:
        head = (f"UPCOMING, YOUR CALL {when}: {plural(h_ev, 'event')} would be held for you, 0 greenlit, "
                f"{d_ev:,} denied{nw}")
        size = ""
        short_head = f"{when}: {plural(h_ev, 'event')} held for you"

    whys = []
    fit = [r for r in green if r["verdict"] == "FIT"]
    near = [r for r in green if r["verdict"] == "NEAR"]
    gw = []
    if fit:
        gw.append(f"{sum(r['events'] for r in fit)} have 5+ events in one series, settle 14d+ out, a shape "
                  f"you've run ({'/'.join(sorted({r.get('category') or '?' for r in fit}))})")
    if near:
        gw.append(f"{sum(r['events'] for r in near)} settle in 1-14d (base size, no multipliers)")
    if gw:
        whys.append("Greenlit because: " + "; ".join(gw))
    hb = collections.Counter()
    for r in held:
        hb[upcoming_reason(r)] += r["events"]
    if hb:
        whys.append("Held for you because: " + "; ".join(f"{n} {why}" for why, n in hb.most_common()))
    by = collections.Counter()
    for r in denied:
        by[upcoming_reason(r)] += r["events"]
    if by:
        whys.append("Denied because: " + "; ".join(f"{n} {why}" for why, n in by.most_common()))
    if few:
        whys.append(f"Not a wave: {f_ev:,} {NOT_A_WAVE_TEXT}")

    pf = w.get("preflight")
    if not green and shape:
        if pf and pf.get("fail"):
            pre = f" Preflight now, if you say yes: FAIL {short(pf['fail'][0], 80)}."
        elif pf and not pf.get("error"):
            pre = (" Preflight now, if you say yes: PASS"
                   + (f" ({plural(len(pf.get('warn') or []), 'warning')})" if pf.get("warn") else "") + ".")
        else:
            pre = ""
        status = ("Auto mode won't list a shape no wave has run: your call. Say \"run <SERIES>\" in a Claude "
                  "session before the start to list it." + pre)
    elif not green:
        status = "Auto mode won't list these: your call."
    elif pf and pf.get("error"):
        status = (f"Preflight now: could not run ({short(pf['error'], 80)}). At the start auto mode lists it "
                  f"if preflight passes then.")
    elif pf and pf.get("fail"):
        status = f"Preflight now: FAIL {short(pf['fail'][0], 90)} -- fix it before the start, or nothing lists."
    elif pf:
        status = ("Preflight now: PASS" + (f" ({plural(len(pf.get('warn') or []), 'warning')})" if pf.get("warn")
                                           else "") + ". At the start auto mode lists it on the default preset.")
    else:
        status = "At the start auto mode lists it on the default preset if preflight passes then."

    first = (names_of(green, "+") + names_of(held, "?")) if green else names_of(held, "?")
    rest_x, rest_few = names_of(denied, "x"), names_of(few, "-")
    rest = rest_x + rest_few
    names = (first + rest)[:N_NAMES]
    # the page names each series' richest event too, past the 10 names (one read each, at most 40)
    tops = [r["event_list"][0]["event"] for r in green + held + denied + few if r.get("event_list")]
    titles = event_titles([n["event"] for n in names] + tops, cap=4 * N_NAMES) if fetch_titles else {}
    for n in first + rest:
        n["name"] = titles.get(n["event"]) or n["name"]

    b = [head, size] + whys + [status, ""]
    b.append(f"Programs start {w.get('start')}" + (f" to {w.get('last_start')}" if w.get("last_start") != w.get("start")
                                                     else "") + f": {plural(w.get('programs') or 0, 'market')} "
             f"in {plural(len(rows), 'series')} in this window.")
    if pf:
        mode = "pvd_waves.py preflight" + (" --auto" if green else ", as if you said yes")
        b.append("")
        if pf.get("error"):
            b.append(f"PREFLIGHT NOW ({mode}, {pf.get('at')}): could not run -- {pf['error']}")
        else:
            b.append(f"PREFLIGHT NOW ({mode}, {pf.get('at')}): "
                     f"{'FAIL' if pf.get('fail') else 'PASS'}, {pf.get('pass', 0)} pass, "
                     f"{len(pf.get('fail') or [])} fail, {len(pf.get('warn') or [])} warn")
            b += [f"  FAIL {ascii_text(x)}" for x in pf.get("fail") or []]
            b += [f"  WARN {ascii_text(x)}" for x in pf.get("warn") or []]
    for grp, lab in ((green, "WOULD BE GREENLIT"), (held, "WOULD BE HELD FOR YOUR CALL")):
        if not grp:
            continue
        b += ["", f"{lab}: {plural(sum(r['events'] for r in grp), 'event')} in {plural(len(grp), 'series')}, "
                  f"{sum(r['markets'] for r in grp):,} markets, ${sum(r['pool_day'] for r in grp):,.0f}/day of pools"]
        for r in sorted(grp, key=lambda r: -r["pool_day"]):
            rule = ("5+ events, settles 14d+ out, a shape you've run" if r["verdict"] == "FIT" else
                    "settles in 1-14d: base size, no multipliers" if r["verdict"] == "NEAR" else upcoming_reason(r))
            b.append(f"  {r['series']} ({r['verdict']}): {plural(r['events'], 'event')}, {r['markets']} mkts, "
                     f"${r['pool_day']:,.0f}/day, settles {(r.get('median_settle') or '?')[:10]} -- {rule}"
                     + (f" -- {short(r.get('title') or '', 60)}" if r.get("title") else ""))
            if r["verdict"] == "NEW":
                b += [f"      {ascii_text(x)}" for x in (r.get("why") or [])]
        if any(r["verdict"] == "NEW" for r in grp):
            b.append(f"  {NEW_SHAPE_NOTE}")
    if denied:
        b += ["", f"DENIED: {plural(d_ev, 'event')} in {plural(len(denied), 'series')}"]
        for why, n in by.most_common():
            ss = sorted((r for r in denied if upcoming_reason(r) == why), key=lambda r: -r["pool_day"])
            b.append(f"  {n} {why}: " + ", ".join(f"{r['series']} ({r['events']})" for r in ss[:12])
                     + (f", +{len(ss) - 12} more" if len(ss) > 12 else ""))
    if few:
        b += ["", f"NOT A WAVE (under 5 events in their series): {plural(f_ev, 'event')} in "
                  f"{plural(len(few), 'series')}, ${sum(r['pool_day'] for r in few):,.0f}/day of pools",
              f"  {NOT_A_WAVE_LINE[:1].upper() + NOT_A_WAVE_LINE[1:]}.",
              "  " + ", ".join(f"{r['series']} ({r['events']}, ${r['pool_day']:,.0f}/day)"
                               for r in sorted(few, key=lambda r: -r["pool_day"])[:15])
              + (f", +{len(few) - 15} more" if len(few) > 15 else "")]
    if before:
        b += ["", "ALERTED BEFORE (the start won't re-trigger them): " + ", ".join(
            f"{r['series']} {r['verdict']} ({str(r['alerted_before'])[:10]})" for r in before)]
    if already:
        b += ["", "ALREADY HANDLED (not counted): " + ", ".join(
            f"{r['series']} {r['verdict'].lower()}" for r in already[:15])
            + (f", +{len(already) - 15} more" if len(already) > 15 else "")]
    b += ["", f"{N_NAMES} NAMES ({names_legend(green, held, rest_x, rest_few)}, richest pools first)"]
    b += [f"  {n['mark']}{i}. {ascii_text(n['name'])}  [{n['event']}, ${n['pool_day']:,.0f}/day]"
          for i, n in enumerate(names, 1)]
    return {"head": head, "size": size, "short": short_head, "whys": whys, "status": status,
            "names": names, "body": [x for x in b if x is not None], "green": bool(green),
            "loud": bool(green) or shape, "rank": 0 if green else 1 if shape else 3,
            # the page's parts (_upcoming_html)
            "kind": "window", "w": w, "when": when, "shape": shape, "pf": pf, "titles": titles,
            "groups": {"green": green, "held": held, "denied": denied, "few": few, "already": already,
                       "before": before}}


def _upcoming_relight(w: dict, now: datetime, kind: str = "relight") -> dict:
    """A noticed RELIGHT in a start window: registry waves whose new period pass 7 lists at the
    start, on each wave's current args. Nothing is needed from Jack unless its preflight now
    FAILs (then it texts). kind "renewal" (Jack 2026-12-02: "Yes, both", after "why didnt i get email for relight of the upcoming US elections markets?"): the same for a registry wave's
    markets ON the list now whose next program starts then -- pass 7 re-lists them."""
    renewal = kind == "renewal"
    rl = w.get(kind) or {}
    waves = rl.get("waves") or {}
    st = _iso(w.get("start"))
    when = et_when(st, now) if st else str(w.get("start"))
    ev = sum(x["events"] for x in waves.values())
    mk = sum(x["markets"] for x in waves.values())
    pool = sum(x["pool_day"] for x in waves.values())
    names = ", ".join(waves)
    fx = [n for n, x in waves.items() if x.get("window") == "fx-shut"]
    pfs = rl.get("preflight") or {}
    fails = [(n, p["fail"][0]) for n, p in pfs.items() if p.get("fail")]
    errs = [(n, p["error"]) for n, p in pfs.items() if p.get("error")]
    if renewal:
        head = f"UPCOMING RENEWAL {when}: {names} renews {plural(ev, 'event')}"
        why = ("Why: these markets are on the wave now and their next program starts then; pass 7 re-lists each "
               "for the new period at the start on the wave's current args -- each at its own multiple, the ones "
               "you turned off staying off -- judged against the payout bar (the relight alert says what listed "
               "and what was denied or held)")
    else:
        head = f"UPCOMING RELIGHT {when}: {names} relist {plural(ev, 'event')}"
        why = ("Why: a new period of an active registry wave; pass 7 lists it at the start on the wave's current "
               "args (its size-ups too)")
    why += (f"; {', '.join(fx)} only in the FX close (Fri 5 PM - Sun 5 PM ET), with the fair" if fx else "")
    size = f"{mk:,} mkts, ${pool:,.0f}/day pools"
    if fails:
        status = f"Preflight now: FAIL {fails[0][0]}: {short(fails[0][1], 80)} -- fix it before the start."
    elif errs:
        status = f"Preflight now: could not run on {errs[0][0]} ({short(errs[0][1], 60)}). Nothing needed otherwise."
    elif pfs:
        nw = sum(len(p.get("warn") or []) for p in pfs.values())
        status = "Preflight now: PASS" + (f" ({plural(nw, 'warning')})" if nw else "") + ". Nothing needed from you."
    else:
        status = "Nothing needed from you: it relists on its own."
    b = [head, size, why, status, ""]
    if renewal:
        b.insert(4, "On the list now: " + ", ".join(f"{n} {x.get('listed', 0):,}" for n, x in waves.items()))
    for n, x in waves.items():
        b.append(f"  {n}: {x['markets']:,} markets, {plural(x['events'], 'event')}, ${x['pool_day']:,.0f}/day"
                 + (" -- FX close only" if x.get("window") == "fx-shut" else "") + ": " + ", ".join(x["series"]))
        p = pfs.get(n)
        if p:
            if p.get("error"):
                b.append(f"    PREFLIGHT NOW (pvd_waves.py preflight {n}): could not run -- {p['error']}")
            else:
                b.append(f"    PREFLIGHT NOW (pvd_waves.py preflight {n}, {p.get('at')}): "
                         f"{'FAIL' if p.get('fail') else 'PASS'}, {p.get('pass', 0)} pass, "
                         f"{len(p.get('fail') or [])} fail, {len(p.get('warn') or [])} warn")
                b += [f"      FAIL {ascii_text(f_)}" for f_ in p.get("fail") or []]
                b += [f"      WARN {ascii_text(f_)}" for f_ in p.get("warn") or []]
    return {"head": head, "size": size,
            "short": f"{when}: {names} {'renews' if renewal else 'relights'} {mk:,} mkts", "whys": [why],
            "status": status, "names": [], "body": b, "green": False, "loud": bool(fails),
            "rank": 2 if fails else 4,
            # the page's parts (_upcoming_html)
            "kind": kind, "when": when, "waves": waves, "pfs": pfs, "fails": fails, "errs": errs,
            "ev": ev, "mk": mk, "pool": pool, "why": why}


def upcoming_msg(u: dict, fetch_titles: bool = True, want_html: bool = False):
    """An ADVANCE NOTICE from `wave_detect.py --upcoming --json` (Jack 2026-11-14: "market-wave
    skill should also scan upcoming rewards markets and callout if a wave would be greenlit so i
    have advanced notice"): a wave the 24/7 check would list when its programs start, in the
    wave alerts' layout (counts, reasons, 10 names), with preflight run now. Texts for a wave
    that would be greenlit and for a NEW shape held for you (Jack 2026-11-14: "for upcoming new
    shapes, notify me and it's my call"); any other window that needs your call (CHECK / SOON
    over the bar) is email only, as the live check's is; a registry wave's RELIGHT is email
    only unless its preflight now FAILs."""
    now = _iso(u.get("at")) or datetime.now(timezone.utc)
    parts = []
    for w in u.get("windows") or []:
        if w.get("notice"):
            parts.append((str(w.get("start")), _upcoming_window, w))
        if (w.get("relight") or {}).get("notice"):
            parts.append((str(w.get("start")), None, w))
        if (w.get("renewal") or {}).get("notice"):
            parts.append((str(w.get("start")), "renewal", w))
    if not parts:
        head = "UPCOMING: no new wave would be greenlit or held for you"
        return (head, head, "market-wave upcoming: " + head, head, False) + ((None,) if want_html else ())
    built = []
    for start, fn, w in parts:
        p = fn(w, now, False) if callable(fn) else _upcoming_relight(w, now, fn or "relight")
        p["start"], p["w"], p["fn"] = start, w, fn
        built.append(p)
    built.sort(key=lambda p: (p["rank"], p["start"]))
    if fetch_titles and callable(built[0]["fn"]):
        built[0] = dict(_upcoming_window(built[0]["w"], now, True), start=built[0]["start"])
    lead = built[0]
    lines = [lead["head"] + (f" ({lead['size']})" if lead["size"] else "")] + lead["whys"] + [lead["status"]]
    if len(built) > 1:
        lines.append("Also: " + "; ".join(p["short"] for p in built[1:4])
                     + (f"; +{len(built) - 4} more" if len(built) > 4 else ""))
    text = "\n".join(lines)
    for i, n in enumerate(lead["names"], 1):      # whole names, as many as fit (the email has all 10)
        ln = f"{n['mark']}{i}. {text_name(n['name'])}"
        if len(text) + 1 + len(ln) > TEXT_CHARS:
            break
        text += "\n" + ln
    if len(text) > TEXT_CHARS:
        text = text[: TEXT_CHARS - 3] + "..."
    push = short(lines[0], 150)
    body = []
    for p in built:
        body += p["body"] + ["", "-" * 60, ""]
    body += [f"Advance notice: wave_detect.py --upcoming ({u.get('at')}, the relight task's pass 11, every "
             f"15 min) judged Kalshi's upcoming programs ({u.get('markets', 0):,} markets starting within "
             f"{u.get('horizon_hours', 72):g} h) the way the 24/7 check will judge them at the start: the same "
             f"verdicts, 5+ events and the wave bar per start window ({u.get('window_min', 30)} min). Known "
             f"shapes (auto mode lists them): {', '.join(u.get('known_shapes') or []) or 'Elections, Politics'}, "
             f"plus the after-economic-events waves' own relights. Nothing was listed. Each series is noticed "
             f"once per start; the 24/7 check sends its own WAVE alert when it lists, the relight alert when "
             f"pass 7 relists.",
             "Your call on any of it: answer in a Claude session before the start."]
    out = (text, push, "market-wave upcoming: " + push, "\n".join(body), any(p["loud"] for p in built))
    return out + (_upcoming_html(u, built),) if want_html else out


# THE UPCOMING NOTICE AS A PAGE (Jack 2026-12-10, of "market-wave upcoming: UPCOMING, YOUR CALL Sat
# 12:00 AM ET (in 26 h): 5 events would be held for you, 0 greenlit, 1 denied, 4 not a wave": "this
# email format still too hard to read. and why is '-7. When will Bitcoin fall below $25k?
# [KXBTCPRICE-25000, $158/day]' denied? crypto prices should be allowed"). The WAVE? and RELIGHT
# emails got pages on 12/07 (b4c2d2c); this one stayed a plain-text wall whose 10 names ran every
# group together behind one-letter marks, so a "-" (not a wave) read as denied. The page: each
# start window's takeaway and what Jack has to do, the counts, then one table per group -- the
# NOT A WAVE table saying what the bot does with each series now (KXBTCPRICE: its crypto family
# quotes 4 of 11) -- then a relight / renewal's waves; the text part stays as it was.
UPCOMING_FINE = ("wave_detect.py --upcoming (the waves task's pass 11, every 15 min) judges Kalshi's upcoming "
                 "programs the way the 24/7 check will at the start: the same verdicts, 5+ events in a series and "
                 "the wave bar (40 mkts or $1,000/day) per start window. Nothing has been listed. Each series is "
                 "noticed once per start; at the start the 24/7 check sends its own WAVE alert, pass 7 the relight "
                 "alert.")


def bot_now_cell(r: dict) -> str:
    """What the bot does with a series the wave check leaves to it, for the page."""
    import alert_html as ah
    n, q = r.get("markets") or 0, r.get("quoted") or 0
    cell = f"quotes {q} of {n} now" if q else "quotes none now"
    why = r.get("why") or []
    if any(w.startswith("info-risk gate") for w in why):
        cell += ah.small("the info-risk gate holds it: one person decides it")
    elif any(w.startswith("news-driven") for w in why):
        cell += ah.small("news-driven politics: off every wave")
    elif r.get("verdict") == "MEMBER":
        cell += ah.small("its family's rules decide which")
    return cell


def _upcoming_series_table(rows, why_fn, titles: dict, now_col: bool = False) -> str:
    import alert_html as ah
    out = []
    for r in sorted(rows, key=lambda r: -r["pool_day"]):
        el = r.get("event_list") or []
        ev = ""
        if el:
            e = el[0]
            ev = ah.esc(titles.get(e["event"]) or e.get("name") or e["event"]) + ah.small(
                ah.esc(e["event"]) + (f" +{r['events'] - 1} more" if r["events"] > 1 else ""))
        cells = [f"<b>{ah.money(r['pool_day'])}</b>", f"<b>{ah.esc(r['series'])}</b>"
                 + (ah.small(ah.esc(short(r.get("title") or "", 60))) if r.get("title") else ""),
                 ev, f"{r['events']:,}", f"{r['markets']:,}"]
        cells.append(bot_now_cell(r) if now_col else why_fn(r))
        out.append(cells)
    return ah.table(["Pools", "Series", "Event", "Events", "Mkts", "The bot now" if now_col else "Why"], out,
                    right={0, 3, 4}, widths={0: "70px"}, nowrap={0})


def _upcoming_window_html(p: dict) -> list:
    import alert_html as ah
    g = p["groups"]
    green, held, denied, few = g["green"], g["held"], g["denied"], g["few"]
    titles, when, pf = p.get("titles") or {}, p["when"], p.get("pf")
    g_ev, g_mk, g_pool = (sum(r[k] for r in green) for k in ("events", "markets", "pool_day"))
    h_ev, h_mk, h_pool = (sum(r[k] for r in held) for k in ("events", "markets", "pool_day"))
    d_ev, f_ev = sum(r["events"] for r in denied), sum(r["events"] for r in few)
    fail = (pf or {}).get("fail") or []
    if green:
        head, tone = f"{when}: a wave would list itself", "good"
        sub = f"{plural(g_ev, 'event')}, {g_mk:,} mkts, {ah.money(g_pool)} of pools"
        if fail:
            move, mtone = f"Fix this before the start, or nothing lists: preflight FAILs now ({fail[0]}).", "bad"
        else:
            move, mtone = ("Nothing. At the start auto mode lists it on the default preset if preflight passes then. "
                           "To keep it off, say so in a Claude session before the start."), "good"
    else:
        head, tone = (f"{when}: a new shape is your call" if p.get("shape")
                      else f"{when}: {plural(h_ev, 'event')} for your call"), "amber"
        sub = f"{plural(h_ev, 'event')}, {h_mk:,} mkts, {ah.money(h_pool)} of pools"
        move, mtone = ("Your call. Nothing lists by itself: to list one, name its series in a Claude session before "
                       "the start. Do nothing and it stays off."), "amber"
        if p.get("shape") and pf and not pf.get("error"):
            move += (f" Preflight now, if you say yes: FAIL ({fail[0]})." if fail else " Preflight now, if you say "
                     "yes: PASS.")
    parts = [ah.headline(ah.esc(head), tone=tone, sub_html=ah.esc(sub)),
             ah.p(f'<b style="color:{ah.color(mtone)}">Your move:</b> {ah.esc(move)}'),
             ah.tiles([("Would list", f"{g_ev:,}", "good" if g_ev else "muted"),
                       ("Your call", f"{h_ev:,}", "amber" if h_ev else "muted"),
                       ("Denied", f"{d_ev:,}", "muted"),
                       ("Not a wave", f"{f_ev:,}", "muted", "the bot decides these" if f_ev else "")])]
    if green:
        parts += [ah.h("Would list itself at the start", g_ev, tone="good"),
                  _upcoming_series_table(green, lambda r: ah.esc(
                      "5+ events, settles 14d+ out, a shape you've run" if r["verdict"] == "FIT"
                      else "settles in 1-14d: base size, no multipliers"), titles)]
    if held:
        def held_why(r):
            c = why_cell(upcoming_reason(r))
            if r["verdict"] == "NEW":
                c += "".join(ah.small(ah.esc(ascii_text(x))) for x in (r.get("why") or []))
            return c
        parts += [ah.h("Your call", h_ev, tone="amber"), _upcoming_series_table(held, held_why, titles)]
        if any(r["verdict"] == "NEW" for r in held):
            parts.append(ah.note(ah.esc(NEW_SHAPE_NOTE)))

    if denied:
        def denied_why(r):
            c = why_cell(upcoming_reason(r))
            if r.get("alerted_before"):
                c += ah.small(ah.esc(f"put to you {str(r['alerted_before'])[:10]}: stays off unless you name it"))
            return c
        parts += [ah.h("Denied: the wave check won't list these", d_ev),
                  _upcoming_series_table(denied, denied_why, titles)]
    if few:
        parts += [ah.h("Not a wave: under 5 events in their series", f_ev),
                  ah.note("Not denied: the wave check lists only a series with 5+ events (your 11/08 rule), so it "
                          "leaves these to the bot's own rules, as every day. The last column is what the bot "
                          "quotes now. To put one on a wave anyway, name it in a Claude session."),
                  _upcoming_series_table(few, None, titles, now_col=True)]
    if g["already"]:
        parts.append(ah.note("<b>Already handled</b> (the bot or a wave quotes them; not counted): " + ah.chips(
            f"{ah.esc(r['series'])} {r['verdict'].lower()}" for r in g["already"])))
    if g["before"]:
        parts.append(ah.note("<b>Put to you before</b> (the start won't re-trigger them): " + ah.chips(
            f"{ah.esc(r['series'])} ({str(r['alerted_before'])[:10]})" for r in g["before"])))
    if pf:
        mode = "pvd_waves.py preflight" + (" --auto" if green else ", as if you said yes")
        if pf.get("error"):
            parts.append(ah.note(ah.esc(f"Preflight now ({mode}): could not run -- {pf['error']}")))
        else:
            rows = ([[f'<b style="color:{ah.BAD}">FAIL</b>', ah.esc(ascii_text(x))] for x in fail]
                    + [[f'<span style="color:{ah.AMBER}">WARN</span>', ah.esc(ascii_text(x))]
                       for x in pf.get("warn") or []])
            parts.append(ah.h(f"Preflight now: {'FAIL' if fail else 'PASS'}", tone="bad" if fail else "good"))
            parts.append(ah.note(ah.esc(f"{mode}, {pf.get('at')}: {pf.get('pass', 0)} pass, {len(fail)} fail, "
                                        f"{len(pf.get('warn') or [])} warn")))
            if rows:
                parts.append(ah.table(["", "Check"], rows, widths={0: "50px"}))
    w = p.get("w") or {}
    parts.append(ah.note(ah.esc(f"Programs start {w.get('start')}"
                                + (f" to {w.get('last_start')}" if w.get("last_start") != w.get("start") else "")
                                + f": {plural(w.get('programs') or 0, 'market')} in this window.")))
    return parts


def _upcoming_relight_html(p: dict) -> list:
    import alert_html as ah
    renewal = p["kind"] == "renewal"
    names = ", ".join(p["waves"])
    head = f"{p['when']}: {names} {'renews' if renewal else 'relists'} {plural(p['ev'], 'event')} by itself"
    if p["fails"]:
        n, f_ = p["fails"][0]
        move, tone = f"Fix this before the start: preflight FAILs on {n} now ({f_}).", "bad"
    elif p["errs"]:
        move, tone = f"Nothing, but preflight could not run on {p['errs'][0][0]} now ({p['errs'][0][1]}).", "amber"
    else:
        move, tone = ("Nothing. Pass 7 re-lists them at the start on the wave's current args; the relight email "
                      "then says what listed."), "blue"
    rows = []
    for n, x in p["waves"].items():
        pf = p["pfs"].get(n) or {}
        if not pf:
            pre = ""
        elif pf.get("error"):
            pre = "could not run"
        elif pf.get("fail"):
            pre = f'<b style="color:{ah.BAD}">FAIL</b>' + ah.small(ah.esc(ascii_text(pf["fail"][0])))
        else:
            pre = "PASS" + (ah.small(plural(len(pf["warn"]), "warning")) if pf.get("warn") else "")
        rows.append([f"<b>{ah.esc(n)}</b>", ah.esc(", ".join(x["series"])), f"{x['events']:,}",
                     f"{x['markets']:,}", ah.money(x["pool_day"])]
                    + ([f"{x.get('listed', 0):,}"] if renewal else []) + [pre])
    cols = ["Wave", "Series", "Events", "Mkts", "Pools"] + (["On the list now"] if renewal else []) + ["Preflight now"]
    return [ah.headline(ah.esc(head), tone="bad" if p["fails"] else "blue",
                        sub_html=ah.esc(f"{p['mk']:,} mkts, {ah.money(p['pool'])} of pools")),
            ah.p(f'<b style="color:{ah.color(tone)}">Your move:</b> {ah.esc(move)}'),
            ah.table(cols, rows, right={2, 3, 4, 5} if renewal else {2, 3, 4}),
            ah.note(ah.esc(p["why"][len("Why: "):][:1].upper() + p["why"][len("Why: ") + 1:] + "."))]


def _upcoming_html(u: dict, built: list) -> str:
    """The upcoming notice's HTML part: each part (a start window, a relight, a renewal) in
    the order the text leads with them."""
    import alert_html as ah
    parts = []
    for i, p in enumerate(built):
        if i:
            parts.append(f'<hr style="border:0;border-top:1px solid {ah.LINE};margin:22px 0 14px 0">')
        parts += _upcoming_window_html(p) if p.get("kind") == "window" else _upcoming_relight_html(p)
    parts.append(ah.note(ah.esc(f"Checked {u.get('at')}: {u.get('markets', 0):,} markets in upcoming programs "
                                f"starting within {u.get('horizon_hours', 72):g} h. " + UPCOMING_FINE)))
    return ah.page(*parts)


def with_report(page: str, report_md: str) -> str:
    """The wave report (markdown) under the page, rendered (md_report_email)."""
    import md_report_email as mre
    return page[:-len("</div>")] + ('<hr style="border:0;border-top:1px solid #d1d9e0;margin:20px 0">'
                                    + mre.render(report_md) + "</div>")


def send(text, subject, body, do_text: bool, html: str = None) -> int:
    # the log a text reply reads for context (sms_inbox.py / phone_actions.py alerts)
    try:
        with open(ALERTS_LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                 "kind": subject.split(":", 1)[0], "texted": do_text, "text": text,
                                 "subject": subject}) + "\n")
    except OSError:
        pass
    rc = 0
    if do_text:
        p = subprocess.run([sys.executable, os.path.join(HERE, "sms_alert.py"), "--long", text],
                           capture_output=True, text=True)
        print(f"text: {(p.stdout or p.stderr).strip()} (exit {p.returncode})")
        rc = p.returncode if p.returncode not in (0, 2) else 0   # 2 = capped: fine
    env = dict(os.environ, ALERT_EMAIL_TO=ALERT_TO)
    args = [sys.executable, os.path.join(HERE, "send_alert_email.py"), subject, body]
    page = None
    if html:
        # the HTML part (Jack 2026-12-07: "format this email better"): send_alert_email.py's
        # third argument, a file; the text body stays the plain part
        import tempfile
        fd, page = tempfile.mkstemp(prefix="wave_alert_", suffix=".html")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(html)
        args.append(page)
    try:
        p = subprocess.run(args, capture_output=True, text=True, env=env)
    finally:
        if page:
            try:
                os.remove(page)
            except OSError:
                pass
    print(f"email: {(p.stdout or p.stderr).strip()} (exit {p.returncode})")
    return rc or p.returncode


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="kind", required=True)
    w = sub.add_parser("wave")
    w.add_argument("--detect", required=True)
    w.add_argument("--outcome", required=True, choices=("live", "not-live", "needs-you", "error"))
    w.add_argument("--wave", default="")
    w.add_argument("--why-not", default="", help="not-live / error: the reason, in a few words")
    w.add_argument("--listed", type=int, help="markets the scan listed")
    w.add_argument("--est-day", type=float, help="the report's estimated $/day")
    w.add_argument("--report", help="the wave report (markdown), appended to the email")
    w.add_argument("--send", action="store_true")
    w.add_argument("--no-titles", action="store_true", help="skip the event-title reads (tests)")
    w.add_argument("--html-out", help="also write the email's HTML part here (a preview)")
    rl = sub.add_parser("relight")
    rl.add_argument("--relight", required=True)
    rl.add_argument("--send", action="store_true")
    rl.add_argument("--html-out", help="also write the email's HTML part here (a preview)")
    po = sub.add_parser("pickoff", help="from pvd_waves.py pickoffs --json: texts at $25+ new (pick-offs or "
                                        "round trips), a series trip or a stand-down")
    po.add_argument("--pickoffs", required=True)
    po.add_argument("--send", action="store_true")
    dk = sub.add_parser("dark", help="from pvd_waves.py darkcheck --json: listed markets resting nothing")
    dk.add_argument("--dark", required=True)
    dk.add_argument("--send", action="store_true")
    bt = sub.add_parser("bait", help="from bait_watch.py --json: suspicious signs of baiting, every market")
    bt.add_argument("--bait", required=True)
    bt.add_argument("--send", action="store_true")
    up = sub.add_parser("upcoming", help="from wave_detect.py --upcoming --json: advance notice of a wave "
                                         "that would be greenlit at its start")
    up.add_argument("--upcoming", required=True)
    up.add_argument("--send", action="store_true")
    up.add_argument("--no-titles", action="store_true", help="skip the event-title reads (tests)")
    up.add_argument("--html-out", help="also write the email's HTML part here (a preview)")
    a = ap.parse_args()
    html = None

    if a.kind == "wave":
        try:
            d = load(a.detect)
        except (OSError, ValueError) as ex:
            d, a.outcome, a.why_not = {}, "error", a.why_not or f"no detector output ({ex})"
        try:
            text, push, subject, body, html = wave_msg(d, a.outcome, a.wave, a.why_not, a.listed, a.est_day,
                                                       fetch_titles=not a.no_titles, want_html=True)
        except Exception as ex:  # noqa: BLE001  (the page never holds the alert back: text only)
            print(f"(no HTML part: {ex!r})")
            text, push, subject, body = wave_msg(d, a.outcome, a.wave, a.why_not, a.listed, a.est_day,
                                                 fetch_titles=not a.no_titles)
        report = None
        if a.report:
            try:
                with open(a.report, encoding="utf-8") as fh:
                    report = fh.read()
                body += "\n\n----- WAVE REPORT -----\n" + report
            except OSError as ex:
                body += f"\n\n(report not readable: {ex})"
        body += "\n\n" + TUNE_NOTE
        if html and report:
            html = with_report(html, report)
        do_text = wave_do_text(a.outcome, d)
    elif a.kind == "pickoff":
        text, push, subject, body, do_text = pickoff_msg(load(a.pickoffs))
    elif a.kind == "dark":
        text, push, subject, body, do_text = dark_msg(load(a.dark), fetch=True)
    elif a.kind == "bait":
        bait_r = load(a.bait)
        text, push, subject, body, do_text = bait_msg(bait_r)
    elif a.kind == "upcoming":
        u = load(a.upcoming)
        try:
            text, push, subject, body, do_text, html = upcoming_msg(u, fetch_titles=not a.no_titles, want_html=True)
        except Exception as ex:  # noqa: BLE001  (the page never holds the alert back: text only)
            print(f"(no HTML part: {ex!r})")
            text, push, subject, body, do_text = upcoming_msg(u, fetch_titles=not a.no_titles)
    else:
        rr = load(a.relight)
        try:
            text, push, subject, body, do_text, html = relight_msg(rr, want_html=True)
        except Exception as ex:  # noqa: BLE001  (the page never holds the alert back: text only)
            print(f"(no HTML part: {ex!r})")
            text, push, subject, body, do_text = relight_msg(rr)

    print("TEXT" + ("" if do_text else " (not sent: texts are for waves / big relights only)")
          + f" [{len(text)} chars]:\n" + text)
    print("\nPUSH:\n" + push)
    print("\nSUBJECT:\n" + subject)
    print("\nBODY:\n" + body)
    if html and getattr(a, "html_out", None):
        with open(a.html_out, "w", encoding="utf-8") as fh:
            fh.write(html)
        print(f"\nHTML: {a.html_out} ({len(html):,} chars)")
    if a.send:
        if a.kind == "bait" and not bait_email_on():
            n = record_bait_digest(bait_r)
            print(f"\n--- not sent (P5): {n} new bait sign(s) kept for the 7am IMM digest's one line "
                  f"({BAIT_DIGEST}); losses alert through the pick-off watch. "
                  f"BAIT_ALERTS_EMAIL=1 emails them.")
            return 0
        print("\n--- sending ---")
        return send(text, subject, body, do_text, html=html)
    return 0


if __name__ == "__main__":
    sys.exit(main())
