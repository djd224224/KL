#!/usr/bin/env python3
r"""imm_live_tests.py -- the "Live A/B tests" block of the 7am portfolio
email (Jack 2026-11-05: "in the daily portfolio email, add section on live
A/B and results right after the risk controls. make it clear and succinct
and visually easy to digest").

One card per randomized test running on the IMM book, results through
yesterday:

  tape trigger A/B   IMM_TAPE_TRIGGER=ab: a coin flip pauses half the windows
                     a 100+ lot opens. imm_tape_ab_report.build scores it by
                     UTC day, as tape_replay_long\PREREGISTRATION_LIVE_AB.md
                     counts (its own email: "KL imm tape-ab", 08:10 ET).
  base size split    x1.5 on the "test" half of the series.
                     imm_size_test_report.score, by ET day, each half against
                     its own 14 days before (family watch pass 7 emails it).
  QUOTE trials       one row per trial (Jack 2026-12-28: "Give each QUOTE
                     trial one row"; a card each before, IMM_TRIAL_TABLE=0
                     brings them back) (P2, 2026-12-03): a new family the
                     family watch called QUOTE, quoted at x1 on its own loss
                     budget, read at day 14 (imm_quote_trials.card).
  toxic-fill A/Bs    ENDED 2027-01-01 (Jack: "End the toxic fill pause AB and
                     Book-move halving AB test and turn both on 100%"): no card
                     from that day on. As it ran:
                     IMM_TOX_PAUSE / IMM_TOX_HALVE=ab (Jack 2026-12-15: "Yes,
                     build it"): a coin flip pauses the hit side for an hour
                     after a fill (3 families), and halves a side whose book
                     moved. imm_tox_ab_report.build scores both by UTC day, as
                     PREREGISTRATION_TOX_AB.md counts; one card each.

Each card: the status (RUNNING to the test's last day, then the verdict its
own rule set in advance), the day of the test, the result in $/day with its
range drawn across $0, yesterday, the stop line and what comes next. The
result is coloured only when its range clears $0. A card shows from the
test's first scored day until SHOW_AFTER_END_DAYS after its last.

Read-only: no Kalshi call, nothing written but the toxic-fill scorer's
day cache (tox_ab_day_cache.json, imm_tox_ab_report). send_imm_digest builds it in its
--section-out child, which imports the bot already (the size test's halves
need it), and hands it over as ab_text / ab_html; send_portfolio_digest puts
it right under the risk block.
"""
import json
import os
from datetime import date, datetime, timedelta, timezone

import imm_quote_trials
import imm_tape_ab_report as tape_ab
import imm_tox_ab_report as tox_ab
from imm_risk_controls import AMBER, GREEN, RED, _bar_html, _esc

SHOW_AFTER_END_DAYS = 3          # a finished test's verdict shows this many mornings
TAPE_SINCE = date(2026, 11, 2)   # the tape A/B was built that day: nothing before it
TAPE_QUIET_DAYS = 7              # no tape window in this many days: the A/B is off
NEAR_STOP = 0.5                  # this far to its stop line, a test is flagged
TRIAL_TABLE = os.environ.get("IMM_TRIAL_TABLE", "1") != "0"   # 0: a card per QUOTE trial
TOX_QUIET_DAYS = 7               # no toxic-fill unit in this many days: that A/B is off

INK, MUTED, TRACK = "#222", "#888", "#e3e3e3"
PILL = {"RUNNING": ("#1f5f8b", "#e8f1f8"),
        "GO": (GREEN, "#eafaf1"), "KEEP": (GREEN, "#eafaf1"),
        "WATCH": (AMBER, "#fef5e7"), "INCONCLUSIVE": (AMBER, "#fef5e7"),
        "STOP": (RED, "#fdecea"), "STOPPED": (RED, "#fdecea"), "NO-GO": (RED, "#fdecea"),
        "PAUSED": (AMBER, "#fef5e7"), "OFF": ("#555", "#eee")}
BAD = ("STOP", "STOPPED", "NO-GO")
IDLE = ("PAUSED", "OFF")         # a QUOTE trial not quoting now (imm_quote_trials.card)

TAPE_NEXT = {
    "RUNNING": "Keep running. GO needs day {of} ({ends}), the 4 h range above $0 "
               "and 5 min not negative.",
    "STOP": "The paused windows are past the stop line. Back to dry "
            "(IMM_TAPE_TRIGGER=dry, restart_imm.ps1 -Task) is your call.",
    "GO": "Pausing pays. Pausing every window (IMM_TAPE_AB_FRAC=1) is your call.",
    "NO-GO": "Pausing doesn't pay. Back to dry (IMM_TAPE_TRIGGER=dry) is your call.",
    "INCONCLUSIVE": "No clear answer at day {of}: run on, or stop. Your call.",
}
TOX_NEXT = {
    "RUNNING": "Keep running. The read is day {of} ({ends}): GO needs the 4 h range above $0 "
               "and 30 min not negative; no early GO.",
    "STOP": "A stop line is crossed. Switching it off ({off} in run-logs, no restart) is your call.",
    "GO": "{verb} pays. {verb} every {unit} (IMM_TOX_{T}=on) is your call.",
    "NO-GO": "{verb} doesn't pay. Off ({off}) is your call.",
    "INCONCLUSIVE": "No clear answer at day {of}: run on{longer}, or switch it off. Your call.",
}
TOX_WORDS = {
    "pause": {"verb": "Pausing", "unit": "fill", "units": ("paused", "controls"),
              "what": "Pulls the side we were filled on from 1 to 61 min after the fill (AI & tech, "
                      "Politics & approval, Weather & quakes), on a coin-flip half of the fills",
              "note": "if every fill paused (4 h marks, net of the reward given up)"},
    "halve": {"verb": "Halving", "unit": "move", "units": ("halved", "controls"),
              "what": "Rests half our size on a side whose book moved (over 5 min: more than 0.5c "
                      "toward our quote or 2c+ away) until 5 min after the move, on a coin-flip "
                      "half of the moves",
              "note": "if every move halved (4 h marks, net of the reward given up)"},
}
SIZE_NEXT = {
    "RUNNING": "Final read after {ends}: KEEP if net is over 1 SE above $0, STOP if "
               "over 1 SE below, else WATCH. It reads {read} today.",
    "STOPPED": "The stop rule ended it: every series is back at x1.",
    "KEEP": "x{mult:g} paid. The test half went back to x1 when the test ended; "
            "sizing the book up is your call.",
    "WATCH": "No clear answer in {of} days; the test half is back at x1. Re-run or "
             "leave it: your call.",
    "STOP": "x{mult:g} cost money; the test half is back at x1. Nothing to do.",
}


def usd(x) -> str:
    """Whole dollars, signed: +$34, -$4, $0."""
    if x is None:
        return "n/a"
    r = int(round(x))
    return "$0" if r == 0 else ("-" if r < 0 else "+") + f"${abs(r):,}"


def _md(d) -> str:
    return f"{d:%a} {d.month}/{d.day}"


def read_of(lo, hi, arm: str):
    """(words, colour) for a result's range: clear of $0 either way, or not."""
    if lo is not None and lo > 0:
        return f"{arm} ahead", GREEN
    if hi is not None and hi < 0:
        return f"{arm} behind", RED
    return "can't tell yet", MUTED


def _error_card(name: str, e: Exception) -> dict:
    return {"name": name, "error": f"{type(e).__name__}: {e}"}


# ---- the tests ------------------------------------------------------------

def _tape_shows(wins, until) -> bool:
    """tape_card's rules on the windows alone: one in the last TAPE_QUIET_DAYS,
    and no more days since the first than the A/B's MIN_DAYS plus
    SHOW_AFTER_END_DAYS (build's n_days counts the first day through until)."""
    if not wins:
        return False
    if not any(tape_ab._day(w["at"]) > until - timedelta(days=TAPE_QUIET_DAYS) for w in wins):
        return False
    first = tape_ab._day(min(w["at"] for w in wins))
    return (until - first).days + 1 <= tape_ab.MIN_DAYS + SHOW_AFTER_END_DAYS


def tape_card(status_dir: str, now_utc: datetime, ctx=None):
    """The tape trigger A/B's card, scored through yesterday (UTC), or None
    when the A/B has no window in TAPE_QUIET_DAYS or ended over
    SHOW_AFTER_END_DAYS ago. `ctx` (tests): imm_tape_ab_report.build's."""
    until = now_utc.date() - timedelta(days=1)
    if ctx is None:
        # The card's own two rules first, from the tape's windows alone (its
        # trips, seconds to read): scoring them reads every fill and order
        # placement since the A/B began (6.56 million rows by 11/28) and
        # bootstraps them, and a test with no recent window, or past its days
        # plus SHOW_AFTER_END_DAYS, shows nothing. It ran every morning anyway,
        # 10+ minutes for no card, and the portfolio email's IMM section timed
        # out at 900 s every day from 11/24 (review R-261124-14).
        wins = tape_ab.windows_of(tape_ab.load_tape(status_dir, TAPE_SINCE, until)["trip"])
        if not _tape_shows(wins, until):
            return None
        ctx = tape_ab.build(status_dir, TAPE_SINCE, until)
    wins = ctx.get("wins") or []
    if not wins or not ctx.get("daily"):
        return None
    if not any(tape_ab._day(w["at"]) > until - timedelta(days=TAPE_QUIET_DAYS) for w in wins):
        return None
    of = tape_ab.MIN_DAYS
    if ctx["n_days"] > of + SHOW_AFTER_END_DAYS:
        return None
    ends = ctx["first"] + timedelta(days=of - 1)
    p, c = len(ctx["p"]), len(ctx["c"])
    eff, ci, short = ctx["eff"], ctx["ci"], ctx["short"]
    est = eff["4h"] if eff else None
    lo, hi = (ci["4h"] if ci and eff else (None, None))
    try:                          # the bot's own knobs, where the bot is importable
        import incentive_mm as imm
        hold, min_ct = imm.TAPE_HOLD_SECS, imm.TAPE_AB_MIN_CT
    except Exception:
        hold, min_ct = 60.0, 100.0
    y = ctx["daily"][-1]
    if y["pause"] == 0 and y["control"] == 0:
        y_val, y_sub = "none", "no windows"
    elif y["impact_4h"] is None:
        y_val, y_sub = "n/a", f"{y['pause']} paused / {y['control']} controls"
    else:
        y_val, y_sub = usd(y["impact_4h"]), f"{y['pause']} paused / {y['control']} controls"
    status = ctx["verdict"]
    return {
        "name": "Tape trigger A/B", "status": status, "day": ctx["n_days"], "of": of,
        "ends": ends,
        "what": (f"Pulls our quotes in an event for {hold:.0f} s after a {min_ct:.0f}+ lot "
                 f"sweeps it, on a coin-flip half of the windows ({p:,} paused, "
                 f"{c:,} controls so far)."),
        "est": est, "lo": lo, "hi": hi, "arm": "pausing",
        "est_note": "if every window paused (4 h marks, net of the reward given up)",
        "range_note": "90%",
        "facts": [
            {"label": "Yesterday", "value": y_val, "sub": y_sub},
            {"label": "So far", "value": usd(short), "sub": f"stop at -${tape_ab.STOP_USD:,.0f}",
             "bar": None if short is None else max(0.0, -short) / tape_ab.STOP_USD},
            {"label": "5 min check", "value": usd(eff["5m"]) + "/day" if eff else "n/a",
             "sub": "GO needs $0 or more"},
        ],
        "stop_frac": None if short is None else max(0.0, -short) / tape_ab.STOP_USD,
        "next": TAPE_NEXT[status].format(of=of, ends=_md(ends)),
    }


def tox_card(s: dict):
    """One toxic-fill A/B's card from its imm_tox_ab_report.score, or None
    before its first unit or with none in TOX_QUIET_DAYS (switched off). It
    shows past its read day while it still runs: the A/B runs until Jack's call."""
    if s.get("first") is None or not s.get("daily"):
        return None
    if not any(r["T"] + r["C"] for r in s["daily"][-TOX_QUIET_DAYS:]):
        return None
    t, w = s["test"], TOX_WORDS[s["test"]]
    of = s["min_days"]
    ends = s["first"] + timedelta(days=of - 1)
    eff, ci, short, ratio = s["eff"], s["ci"], s["short"], s["ratio"]
    nT, nC = s["T"]["n"], s["C"]["n"]
    y = s["daily"][-1]
    if y["T"] == 0 and y["C"] == 0:
        y_val, y_sub = "none", f"no {w['unit']}s"
    else:
        y_val = "n/a" if y["impact_4h"] is None else usd(y["impact_4h"])
        y_sub = f"{y['T']} {w['units'][0]} / {y['C']} {w['units'][1]}"
    off = f"tox_{t}_off.txt"
    longer = f" (to day {s['max_days']} at most)" if s["max_days"] > of else ""
    stop_frac = None if short is None else max(0.0, -short) / tox_ab.STOP_USD
    return {
        "name": s["label"], "status": s["verdict"], "day": s["n_days"], "of": of, "ends": ends,
        "what": f"{w['what']} ({nT:,} {w['units'][0]}, {nC:,} {w['units'][1]} so far).",
        "est": eff["4h"] if eff else None,
        "lo": ci["4h"][0] if ci and eff else None, "hi": ci["4h"][1] if ci and eff else None,
        "arm": w["verb"].lower(), "est_note": w["note"], "range_note": "90%",
        "facts": [
            {"label": "Yesterday", "value": y_val, "sub": y_sub},
            {"label": "So far", "value": usd(short), "sub": f"stop at -${tox_ab.STOP_USD:,.0f}",
             "bar": stop_frac},
            {"label": "30 min check", "value": usd(eff["30m"]) + "/day" if eff else "n/a",
             "sub": "GO needs $0 or more"},
            {"label": "Reward given up", "value": "n/a" if ratio is None else f"x{ratio:.2f} of model",
             "sub": f"stop above x{tox_ab.REWARD_X:g}"},
        ],
        "stop_frac": stop_frac,
        "next": TOX_NEXT[s["verdict"]].format(of=of, ends=_md(ends), off=off, verb=w["verb"],
                                              unit=w["unit"], T=t.upper(), longer=longer),
    }


def tox_cards(status_dir: str, now_utc: datetime, sc=None) -> list:
    """The toxic-fill A/Bs' cards, scored through yesterday (UTC); none once
    that is the day both ended (tox_ab.ENDED). A cheap
    check first (the tox_ab file names alone): with no file in TOX_QUIET_DAYS
    nothing is scored. Scored days are cached once final (imm_tox_ab_report),
    so a morning reads only the newest day's logs. `sc` (tests): build's."""
    until = now_utc.date() - timedelta(days=1)
    if until >= tox_ab.ENDED:
        return []
    if sc is None:
        if not tox_ab.shows(status_dir, until, TOX_QUIET_DAYS):
            return []
        sc = tox_ab.build(status_dir, tox_ab.START, until)
    return [c for c in (tox_card(sc[t]) for t in tox_ab.TESTS) if c]


def load_dashboard(status_dir: str) -> dict:
    """The IMM dashboard's data object (its `const D = {...}`)."""
    with open(os.path.join(status_dir, "dashboard", "imm_dashboard.html"),
              encoding="utf-8") as f:
        html = f.read()
    i = html.index("const D = ") + len("const D = ")
    return json.JSONDecoder().raw_decode(html, i)[0]


def size_card(status_dir: str, now_utc: datetime, D=None):
    """The base size split test's card, or None outside its window (from its
    first complete ET day to SHOW_AFTER_END_DAYS after its end). `D` is the
    IMM dashboard's data object, read from status_dir when not given."""
    import imm_size_test_report as st
    imm = st.imm
    start, end = imm.size_test_window()
    now = now_utc.timestamp()
    if start is None or now < start + 86400 or now >= end + SHOW_AFTER_END_DAYS * 86400:
        return None
    if D is None:
        D = load_dashboard(status_dir)
    sc = st.score(D, now_utc.astimezone(imm.ET).date())
    if sc is None:
        return None
    n, of = len(sc["test_days"]), sc["n_days"]
    stopped = os.path.exists(os.path.join(status_dir, imm.SIZE_TEST_STOP_FILE))
    read = st.verdict(sc)
    status = "STOPPED" if stopped else ("RUNNING" if n < of else read)
    net, rew, pnl = sc["net"], sc["rew"], sc["pnl"]
    ends = imm.SIZE_TEST_FROM + timedelta(days=of - 1)
    last = datetime.strptime(sc["test_days"][-1], "%Y-%m-%d").date()
    yday = now_utc.astimezone(imm.ET).date() - timedelta(days=1)
    stop_avg, mult = sc["stop_avg"], imm.SIZE_TEST_MULT
    return {
        "name": f"Base size x{mult:g} split test", "status": status, "day": n, "of": of,
        "ends": ends,
        "what": (f"x{mult:g} base size on a random half of the series "
                 f"({sc['test']['series']}) vs the other half ({sc['control']['series']}), "
                 f"each against its own {len(sc['base_days'])} days before."),
        "est": net["mean"], "lo": net["mean"] - net["se"], "hi": net["mean"] + net["se"],
        "arm": f"x{mult:g}",
        "est_note": "net: the test half minus the control half",
        "range_note": "+/- 1 SE",
        "facts": [
            {"label": "Yesterday" if last == yday else f"Last day ({last.month}/{last.day})",
             "value": usd(net["daily"][-1]), "sub": "net"},
            {"label": "Last 3 days", "value": usd(stop_avg) + "/day" if stop_avg is not None
             else "n/a", "sub": f"stop below -${st.STOP_USD:,.0f}/day",
             "bar": None if stop_avg is None else max(0.0, -stop_avg) / st.STOP_USD},
            {"label": "Rewards / fills", "value": f"{usd(rew['mean'])} / {usd(pnl['mean'])}",
             "sub": "a day, test minus control"},
        ],
        "stop_frac": None if stop_avg is None else max(0.0, -stop_avg) / st.STOP_USD,
        "next": SIZE_NEXT[status].format(ends=_md(ends), read=read, mult=mult, of=of),
    }


def collect(status_dir: str, now_utc: datetime, D=None) -> list:
    """The cards of the tests running now, tape A/B first, the QUOTE trials
    last. A test that fails to score gets a one-line error card; nothing here
    raises. The trials and the size test are scored first so their dashboard
    read (one, shared) is let go before the tape scorer reads the
    dashboard's mark-outs."""
    try:
        trials, D = imm_quote_trials.cards(status_dir, now_utc, D, load_dashboard)
    except Exception as e:
        trials = [_error_card("QUOTE trials", e)]
    try:
        size = size_card(status_dir, now_utc, D)
    except Exception as e:
        size = _error_card("Base size split test", e)
    D = None
    try:
        tape = tape_card(status_dir, now_utc)
    except Exception as e:
        tape = _error_card("Tape trigger A/B", e)
    try:
        tox = tox_cards(status_dir, now_utc)
    except Exception as e:
        tox = [_error_card("Toxic-fill A/Bs", e)]
    return [c for c in (tape, size) if c] + tox + trials


# ---- rendering ------------------------------------------------------------

def summary(cards: list):
    """(words, colour) for the header: how many run, and the worst flag."""
    ok = [c for c in cards if not c.get("error")]
    bad = [f"{c['name']} {c['status']}" for c in ok if c["status"] in BAD]
    idle = [f"{c['name']} {c['status']}" for c in ok if c["status"] in IDLE]
    near = [c["name"] for c in ok if c["status"] not in BAD
            and (c.get("stop_frac") or 0) >= NEAR_STOP]
    running, n = sum(1 for c in ok if c["status"] == "RUNNING"), len(cards)
    head = f"{n} running" if running == n else f"{n} test" + ("" if n == 1 else "s")
    if bad:
        return f"{head}; {', '.join(bad)}", RED
    if idle:
        return f"{head}; not quoting: {', '.join(idle)}", AMBER
    if near:
        return f"{head}; near the stop line: {', '.join(near)}", AMBER
    return f"{head}, none near its stop line", MUTED


def split_trials(cards: list):
    """(the cards, the QUOTE trials that go one to a row)."""
    trials = [c for c in cards if c.get("trial")] if TRIAL_TABLE else []
    return [c for c in cards if c not in trials], trials


def trial_note(trials: list) -> str:
    """What every running trial does next, said once under the table."""
    of = trials[0]["of"]
    return (f"New families quoted at x1, net $ (rewards + P&L, carried positions marked). Each stops "
            f"by itself at its stop, counted from its start; the read is day {of}, its end date.")


def trial_rows(trials: list) -> list:
    """The QUOTE trials table's cells, a dict of strings per trial; `next` only
    for a trial that is not simply running."""
    out = []
    for c in trials:
        t = c["trial"]
        out.append({
            "series": t["series"], "title": t["title"], "status": c["status"],
            "day": f"{c['day']} of {c['of']}", "ends": f"{c['ends'].month}/{c['ends'].day}",
            "yday": usd(t["yday"]), "tot": usd(t["tot"]),
            "split": f"{usd(t['rew'])} / {usd(t['pnl'])}",
            "est": usd(c["est"]) if c["est"] is not None else "",
            "range": (f"{usd(c['lo'])} to {usd(c['hi'])}" if c["est"] is not None else "one day"),
            "stop": usd(-t["budget"]), "near": (c.get("stop_frac") or 0) >= NEAR_STOP,
            "next": "" if c["status"] == "RUNNING" else c["next"]})
    return out


def trial_notes(trials: list) -> list:
    """[(STATUS, "KXA, KXB", what comes next)] of the trials not simply running,
    a note that several share said once."""
    got = {}
    for r in trial_rows(trials):
        if r["next"]:
            got.setdefault((r["status"], r["next"]), []).append(r["series"])
    return [(st, ", ".join(ss), nxt) for (st, nxt), ss in got.items()]


def trials_text(trials: list) -> list:
    if not trials:
        return []
    fmt = "    {:26s} {:>8s} {:>6s} {:>7s} {:>8s} {:>15s} {:>7s} {:>15s} {:>7s}"
    L = [f"* QUOTE trials ({len(trials)}): {trial_note(trials)}",
         fmt.format("SERIES", "DAY", "ENDS", "YDAY", "TO DATE", "REWARDS / P&L", "A DAY",
                    "RANGE (1 SE)", "STOP")]
    for r in trial_rows(trials):
        L.append(fmt.format(r["series"][:26], r["day"], r["ends"], r["yday"], r["tot"], r["split"],
                            r["est"], r["range"], r["stop"])
                 + ("" if r["status"] == "RUNNING" else "  " + r["status"])
                 + ("  near its stop" if r["near"] and r["status"] == "RUNNING" else ""))
    return L + [f"    {st} {ss}: {nxt}" for st, ss, nxt in trial_notes(trials)]


def trials_html(trials: list) -> str:
    """One table, a row per trial: attributes over repeated inline styles, as
    the email runs near Gmail's clip."""
    if not trials:
        return ""
    grey = f'style="font-size:11px;color:{MUTED}"'

    def num(s, extra=""):
        col = GREEN if s.startswith("+") else RED if s.startswith("-") else "#555"
        return f'<td align="right"><span style="color:{col}">{_esc(s)}</span>{extra}</td>'

    h = [f'<div style="margin:10px 0 2px"><b style="font-size:14px">QUOTE trials</b> '
         f'<span {grey}>{_esc(trial_note(trials))}</span></div>'
         f'<table border="1" bordercolor="#dddddd" cellpadding="4" cellspacing="0" '
         f'style="border-collapse:collapse;font-size:12px"><tr bgcolor="#f0f0f0">'
         f'<th align="left">Series</th><th align="right">Day</th><th align="right">Ends</th>'
         f'<th align="right">Yday</th><th align="right">To date (rewards / P&amp;L)</th>'
         f'<th align="right">A day (+/- 1 SE)</th><th align="right">Stop</th></tr>']
    for r in trial_rows(trials):
        pill = "" if r["status"] == "RUNNING" else " " + _pill(r["status"])
        title = f' <span {grey}>{_esc(r["title"])}</span>' if r["title"] else ""
        stop = f'<b style="color:{RED}">{_esc(r["stop"])}, near</b>' if r["near"] else _esc(r["stop"])
        h.append(f'<tr><td>{_esc(r["series"])}{pill}{title}</td><td align="right">{r["day"]}</td>'
                 f'<td align="right">{r["ends"]}</td>{num(r["yday"])}'
                 + num(r["tot"], f' <span {grey}>{_esc(r["split"])}</span>')
                 + num(r["est"], f' <span {grey}>{_esc(r["range"])}</span>')
                 + f'<td align="right">{stop}</td></tr>')
    return "".join(h) + "</table>" + "".join(
        f'<div style="font-size:12px;margin:3px 0">{_pill(st)} {_esc(ss)}: {_esc(nxt)}</div>'
        for st, ss, nxt in trial_notes(trials))


def text_lines(cards: list) -> list:
    """The plain-text block (ASCII: the task console is cp1252)."""
    if not cards:
        return []
    words, _col = summary(cards)
    L = [f"LIVE A/B TESTS -- results through yesterday; {words}"]
    cards, trials = split_trials(cards)
    for c in cards:
        if c.get("error"):
            L.append(f"* {c['name']}: not available ({c['error']})")
            continue
        L.append(f"* {c['name']}: {c['status']}, day {c['day']} of {c['of']} "
                 f"(ends {_md(c['ends'])})")
        L.append(f"    {c['what']}")
        if c["est"] is not None:
            rd, _ = read_of(c["lo"], c["hi"], c["arm"])
            L.append(f"    Result: {usd(c['est'])}/day {c['est_note']}; range "
                     f"{usd(c['lo'])} to {usd(c['hi'])} ({c['range_note']}): {rd}")
        L.append("    " + " | ".join(f"{f['label']} {f['value']} ({f['sub']})"
                                     for f in c["facts"]))
        L.append(f"    Next: {c['next']}")
    return L + trials_text(trials)


def _pill(status: str) -> str:
    col, bg = PILL.get(status, ("#555", "#eee"))
    return (f'<span style="display:inline-block;padding:1px 8px;border-radius:9px;'
            f'background:{bg};color:{col};font-size:11px;font-weight:700;'
            f'letter-spacing:.05em">{_esc(status)}</span>')


def _cells(runs, h: int) -> str:
    """A one-row bar from [(width px, colour)]."""
    cell = f"height:{h}px;line-height:{h}px;font-size:0;padding:0;"
    return ('<table cellpadding="0" cellspacing="0" style="border-collapse:collapse;'
            'display:inline-table;vertical-align:middle"><tr>'
            + "".join(f'<td style="{cell}width:{w}px;background:{col}"></td>'
                      for w, col in runs if w > 0) + "</tr></table>")


def _progress_html(day: int, of: int, width: int = 60) -> str:
    w = int(round(min(1.0, day / float(of or 1)) * width))
    return _cells([(w, "#5b8db8"), (width - w, TRACK)], 6)


def range_runs(lo: float, est: float, hi: float, width: int = 140) -> list:
    """[(px, colour)] of a range bar on a scale centred on $0: the range in a
    green tint right of $0 and a red tint left of it, a 1px tick at $0 and a
    3px mark at the estimate, the rest grey."""
    m = max(abs(lo), abs(hi), abs(est), 1.0) * 1.1

    def px(x):
        return int(round((x + m) / (2.0 * m) * (width - 1)))

    a, b, z, e = px(lo), px(hi), px(0.0), px(est)
    mark = GREEN if lo > 0 else RED if hi < 0 else "#444"

    def colour(x):
        if e - 1 <= x <= e + 1:
            return mark
        if x == z:
            return "#666"
        if a <= x <= b:
            return "#b7e1c6" if x > z else "#f3c1bb"
        return "#eeeeee"

    runs = []
    for x in range(width):
        col = colour(x)
        if runs and runs[-1][1] == col:
            runs[-1][0] += 1
        else:
            runs.append([1, col])
    return [tuple(r) for r in runs]


def _card_html(c: dict) -> str:
    small = f"font-size:11px;color:{MUTED}"
    if c.get("error"):
        return (f'<div style="{small};margin:4px 0"><b>{_esc(c["name"])}</b>: not available '
                f'({_esc(c["error"])})</div>')
    h = [f'<div style="border:1px solid #e6e6e6;border-radius:6px;padding:8px 12px;'
         f'margin:6px 0;font-size:13px;line-height:1.45">']
    h.append(f'<div><b style="font-size:14px">{_esc(c["name"])}</b> &nbsp;{_pill(c["status"])}'
             f' &nbsp;<span style="{small}">day <b style="color:#555">{c["day"]}</b> of '
             f'{c["of"]}&nbsp; </span>{_progress_html(c["day"], c["of"])}'
             f'<span style="{small}">&nbsp; ends {_esc(_md(c["ends"]))}</span></div>')
    h.append(f'<div style="{small};margin:1px 0 6px">{_esc(c["what"])}</div>')
    # inline blocks, not table cells: on a phone they stack instead of
    # running off the screen
    box = "display:inline-block;vertical-align:top;margin:0 22px 4px 0"
    if c["est"] is not None:
        rd, rcol = read_of(c["lo"], c["hi"], c["arm"])
        big = INK if rcol == MUTED else rcol
        h.append(f'<div style="{box};max-width:330px"><span style="font-size:20px;'
                 f'font-weight:700;color:{big}">{usd(c["est"])}</span><span style="'
                 f'font-size:12px;color:#666">/day</span><div style="{small}">'
                 f'{_esc(c["est_note"])}</div></div>')
        h.append(f'<div style="{box};margin-top:6px;white-space:nowrap">'
                 f'<span style="{small}">{usd(c["lo"])}&nbsp;</span>'
                 + _cells(range_runs(c["lo"], c["est"], c["hi"]), 10)
                 + f'<span style="{small}">&nbsp;{usd(c["hi"])}</span>'
                 f'<div style="{small}">{_esc(c["range_note"])} range: '
                 f'<b style="color:{rcol}">{_esc(rd)}</b></div></div>')
    h.append('<div style="margin-top:3px">' + "".join(
        f'<div style="{box}"><div style="font-size:10px;color:{MUTED};font-weight:700;'
        f'letter-spacing:.05em">{_esc(f["label"].upper())}</div>'
        + (_bar_html(f["bar"]) if f.get("bar") else "")      # only once losing
        + f'<b>{_esc(f["value"])}</b> <span style="{small}">{_esc(f["sub"])}</span></div>'
        for f in c["facts"]) + "</div>")
    h.append(f'<div style="margin-top:5px"><b>Next:</b> {_esc(c["next"])}</div>')
    h.append("</div>")
    return "".join(h)


def html(cards: list) -> str:
    """The email block; "" when no test is running."""
    if not cards:
        return ""
    words, col = summary(cards)
    cards, trials = split_trials(cards)
    return ('<div style="font-size:15px;font-weight:600;margin:16px 0 4px">Live A/B tests '
            f'<span style="color:#888;font-weight:400;font-size:12px">results through '
            f'yesterday &middot; </span><span style="color:{col};font-weight:'
            f'{"600" if col != MUTED else "400"};font-size:12px">{_esc(words)}</span></div>'
            + "".join(_card_html(c) for c in cards) + trials_html(trials))


def main(argv=None) -> int:
    """Print the block and write its HTML (a look by hand; sends nothing)."""
    import argparse
    import sys
    ap = argparse.ArgumentParser(description="the Live A/B tests block, read-only")
    ap.add_argument("--dir", default=tape_ab.DEFAULT_DIR if hasattr(tape_ab, "DEFAULT_DIR")
                    else r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm")
    ap.add_argument("--html-out", help="also write the block's HTML here")
    a = ap.parse_args(argv)
    cards = collect(a.dir, datetime.now(timezone.utc))
    sys.stdout.write("\n".join(text_lines(cards) or ["(no live A/B test running)"]) + "\n")
    if a.html_out:
        with open(a.html_out, "w", encoding="utf-8") as f:
            f.write(html(cards))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
