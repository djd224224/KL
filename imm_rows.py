#!/usr/bin/env python3
"""Dated rows the live IMM bot hot-reloads (Jack 2026-10-07: "how to ensure new
events get quoted when they should fall under existing quote families ... dont
want to manually catch this going fwd" -> "yes build all 5").

Two files beside the bot's state, re-read every universe refresh (no deploy):
  election_dates_extra.json -- election-day rows (incentive_mm.ELECTION_DATES_EXTRA)
  awards_dates_extra.json   -- award nomination/announcement rows (AWARDS_DATES_EXTRA)
each {"rows": [{"glob", "date", "zone", "sources", "by", "at", "note"}]}.

Writers: hand fixes and imm_family_watch.py's research run (this CLI), and
the watch's US-general rule (add_row). Every row needs TWO different
sources -- Jack on election dates: "dont trust that, verify yourself". A row the
code table already covers is refused (the code row wins at lookup; fix it there)
-- except an award row whose days all come AFTER the code row's last reveal:
it extends that row (incentive_mm.awards_reveals, 2026-11-18).

REVEAL SEQUENCES (Jack 2026-11-18: "also fix the root errors, so this doesnt
happen again"): an award row may carry its edition's reveals in order, the
first narrowing then the ceremony, 'D1+D2'. The bot stands the market down
around each reveal and quotes between them; past the last it stays out and
logs a gap the family watch researches:
  python imm_rows.py award add KXGRAMMY-BAMA69 2026-11-16+2027-02-07 --source ... --source ...

  python imm_rows.py election add KXSTATELEG-LAHOUSE27 2027-10-23 --zone America/Chicago \\
      --source "https://www.sos.la.gov/..." --source "https://ballotpedia.org/..." --by hand
  python imm_rows.py award add KXCRITICSCHOICENOM-SONG27 2026-11-16 --source ... --source ...
  python imm_rows.py election list
  python imm_rows.py award remove KXCRITICSCHOICENOM-SONG27
  python imm_rows.py election lookup KXSTATELEG-TXSENA26   # read-only Kalshi wording

TERM END (Jack 2026-10-28: "date it to term end as a rule"): a vote nobody has
called yet takes --term-end -- the day by which it must happen (the sitting
term's end, a default date in law, the contract's deadline or Kalshi's own
date, the earliest). The row gets a "checked" stamp; the bot quotes to it for
incentive_mm.ELECTION_TERM_END_RECHECK_DAYS from that stamp, the family
watch's research re-checks it weekly, adding the same row again re-stamps it,
and a voting-day add replaces it once the vote is called:
  python imm_rows.py election add KXJAPANHOUSE-30FEB07 2030-02-07 --zone Asia/Tokyo \\
      --term-end --source ... --source ...

NOT A VOTE (Jack 2026-11-10: "even if its not a vote, it can still be safe
ascertain if it's safe or not to quote"): a market no vote decides (a candidacy
announcement, an appointment no vote decides) that research judged safe to
quote for now takes --term-end --not-vote. The row is marked "not_vote" and the
family watch re-checks it every few days, removing it once its news is near.
The mark sticks to the glob's later rows, which stay term-end rows (remove the
row first to date it any other way):
  python imm_rows.py election add KXPRESDEBATEFIRSTD-28 2027-05-01 --term-end --not-vote \\
      --source ... --source ...

ONE PERSON DECIDES (Jack 2026-12-02: "yes pull it out, and fix root issue"): a
market one person decides -- whether they run, drop out, seek a term, resign,
endorse -- is never a not-a-vote row: insiders know first. The add is REFUSED
(and an existing row of it removed); `election sweep` finds the rows already on
file (--apply removes them):
  python imm_rows.py election sweep [--apply]

LISTED AFTER THE VOTE (Jack 2026-12-15: "yes fix it", of "add a check that
rejects any row dated before its market was listed"): an election row whose day
comes before the day its market was listed is REFUSED. A market Kalshi lists
after a vote is about a later one (KXISRAELPOSTELECTIONPM-26OCT27, listed 12/14,
is about the first Knesset election AFTER 10/27/2026; research dated it 12/10).
"""

import argparse
import fnmatch
import json
import os
import re
import sys
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import incentive_mm as imm

KINDS = ("election", "award")

# ONE PERSON DECIDES (Jack 2026-12-02: "yes pull it out, and fix root issue", of
# KXRINERDROPOUT-27 -- "Will Teddy Riner drop out of the French presidential
# race?" -- after "why am i quoting KXRINERDROPOUT-27? i thought this is the
# type of market i dont quote"). Jack's rule since 10/19-10/25: a market someone
# decides or announces is known first by insiders, so DON'T QUOTE
# (imm_family_watch's one-off and custom insider test). Kalshi files candidacy
# markets under Elections, and the Elections path never asked it: research
# judged "Riner drops out" quiet on 11/30 under the not-a-vote test
# (2026-11-10), dated it to Jan 1, and the bot quoted it at elections x3 from
# 23:02Z 12/01. At 03:58Z 12/02 a buyer took the Feb strike from 28c to 64c in
# an hour; the bot sold 90 Jan @ 22c and 90 Feb @ 28c (-$22 at last trade, about
# -$43 at the 13Z mids) against ~$11 of modelled reward.
# A not-a-vote row (--term-end --not-vote) is now REFUSED when its event's
# Kalshi title says one person decides it (ONE_PERSON_RE: runs, announces, seeks
# a term, drops out, withdraws, quits, suspends a campaign, concedes, resigns,
# retires, steps down, endorses), and the same add removes a row already on
# file (research's re-check of it); the watch removes one at its re-check
# without asking research, and `election sweep --apply` clears the file. A
# failed title read refuses too: the market stays dark (fail closed). A VOTE's
# row is never asked: who wins a vote is not one person's call.
# The 12/02 rows it took out, 11/11-12/02 (rewards MODELLED, fills marked
# 12/02): Christie announces a run +$23, the first Republican to announce +$17,
# Khan seeks a 4th term +$6, Riner drops out -$11, Macron endorses -$32 (blocked
# as an endorsement anyway), groups' first endorsement +$12 = +$15 in all. The
# debate, recount, referendum and coalition rows (+$86) stay.
# IMM_NONVOTE_ONE_PERSON=0 turns it off.
NONVOTE_ONE_PERSON = os.environ.get("IMM_NONVOTE_ONE_PERSON", "1") == "1"
ONE_PERSON_RE = re.compile(
    r"\b(announc\w*|run(?:s|ning)?\s+(?:for|again)|"
    r"(?:presidential|senate|mayoral|re-?election|governor\w*)\s+(?:run|bid)|"
    r"seek\w*|enter\w*\s+the\s+race|drop(?:s|ped|ping)?\s+out|withdraw\w*|quit\w*|"
    r"suspend\w*\s+(?:\w+\s+)?campaign\w*|conced\w*|resign\w*|retir\w*|"
    r"step(?:s|ped|ping)?\s+down|leav(?:e|es|ing)\s+(?:office|the\s+race|the\s+party)|"
    r"endors\w*)\b", re.I)


def one_person_word(*texts: str) -> Optional[str]:
    """The first ONE_PERSON_RE phrase in `texts` (a Kalshi title), else None."""
    for t in texts:
        m = ONE_PERSON_RE.search(str(t or ""))
        if m:
            return m.group(0)
    return None


def kalshi_title(glob: str) -> str:
    """The Kalshi title a row's market reads by -- its event's title and
    sub_title, or for a glob with wildcards its series' title. One read;
    raises when Kalshi cannot be read."""
    c = imm._fair_reader_client()
    if any(ch in glob for ch in "*?["):
        s = (c.get_series(imm.series_of(glob)) or {}).get("series") or {}
        return str(s.get("title") or "")
    e = (c.get_event(glob) or {}).get("event") or {}
    return " | ".join(str(e.get(k) or "") for k in ("title", "sub_title"))


def one_person_why(glob: str, title: Optional[str] = None) -> Tuple[str, bool]:
    """(why, decided): why a not-a-vote row for `glob` may not stand ('' when
    it may), and whether that is because one person decides it (ONE PERSON
    DECIDES) rather than a failed read. `title`: its Kalshi title when already
    read (else one read; a failed read refuses, fail closed)."""
    if not NONVOTE_ONE_PERSON:
        return "", False
    if title is None:
        try:
            title = kalshi_title(glob)
        except Exception as e:                       # noqa: BLE001 - fail closed
            return (f"{glob}'s Kalshi title could not be read ({e!r:.120}), and a "
                    f"not-a-vote row needs it (ONE PERSON DECIDES): try again later",
                    False)
    w = one_person_word(title)
    if not w:
        return "", False
    return (f"one person decides {glob} (\"{w}\" in {title.strip(' |')[:120]!r}): insiders "
            f"know first, so it is never quoted as a not-a-vote market (ONE PERSON "
            f"DECIDES, Jack 2026-12-02) -- write nothing; status judgment", True)


# LISTED AFTER THE VOTE (Jack 2026-12-15: "yes fix it", of "add a check that
# rejects any row dated before its market was listed"). Family-watch research
# dated KXISRAELPOSTELECTIONPM-26OCT27 to 2026-12-10, the day Eisenkot was sworn
# in (that settled KXISRAELPM-26OCT27). But the series was listed 12/14 18:56Z,
# and its terms are about the FIRST Knesset election AFTER 10/27/2026. With its
# cutoff at 12/09 22:00Z, its 10 markets ($18.46/day pool each) sat dark. Kalshi
# lists no market for a vote already held, so a row dated before the day its
# market was listed has read the wrong vote. The day is the event's first
# market's created_time, in the row's zone, else ET. The add is REFUSED.
# Election rows only: an award row's reveal sequence carries a day before its
# market on purpose. If the listing can't be read, the row goes through (fail
# open), because a row dated in the past can only stand a market down, never
# let it quote. On 12/16 this was the only such row among the cutoff-held
# markets. IMM_ROWS_LISTED_CHECK=0 turns it off.
LISTED_CHECK = os.environ.get("IMM_ROWS_LISTED_CHECK", "1") == "1"


def _created(m: dict) -> Optional[datetime]:
    """A Kalshi market's listing time: created_time, else open_time."""
    for k in ("created_time", "open_time"):
        v = imm.parse_iso_utc(str(m.get(k) or "")) if m.get(k) else None
        if v is not None:
            return v
    return None


def kalshi_listed(glob: str) -> Optional[datetime]:
    """When a row's market was listed: the earliest listing time of the
    markets its glob names (an event's, or for a glob with wildcards its
    series' open markets whose event the glob matches). None when it names
    none. Raises when Kalshi cannot be read."""
    c = imm._fair_reader_client()
    if any(ch in glob for ch in "*?["):
        ms = (c.get_markets(series_ticker=imm.series_of(glob), status="open",
                            limit=1000) or {}).get("markets") or []
        ms = [m for m in ms
              if fnmatch.fnmatchcase(str(m.get("event_ticker") or ""), glob)]
    else:
        ms = (c.get_markets(event_ticker=glob, limit=1000) or {}).get("markets") or []
    ts = [t for t in map(_created, ms) if t is not None]
    return min(ts) if ts else None


def listed_why(kind: str, glob: str, day: str, zone: str = "") -> str:
    """'' when an election row's day is not before the day its market was
    listed, else why the row is refused (LISTED AFTER THE VOTE). '' too for an
    award row, with the check off, or when the listing can't be read or found."""
    if kind != "election" or not LISTED_CHECK:
        return ""
    try:
        listed = kalshi_listed(glob)
    except Exception:                                # noqa: BLE001 - fail open
        return ""
    if listed is None:
        return ""
    lday = listed.astimezone(ZoneInfo(zone) if zone else imm.ET).date()
    if datetime.strptime(day, "%Y-%m-%d").date() >= lday:
        return ""
    return (f"{glob}'s market was listed {lday} ({listed:%Y-%m-%d %H:%MZ}), after {day}: "
            f"Kalshi lists no market for a vote already held, so its terms are about a "
            f"LATER vote (read `lookup`) -- date that one, or --term-end if it is not "
            f"called yet (LISTED AFTER THE VOTE, Jack 2026-12-15)")


def rows_path(kind: str) -> str:
    return imm.election_dates_extra_path() if kind == "election" else imm.awards_dates_extra_path()


def load_rows(kind: str) -> list:
    try:
        with open(rows_path(kind), encoding="utf-8") as f:
            return [r for r in ((json.load(f) or {}).get("rows") or []) if isinstance(r, dict)]
    except (OSError, ValueError):
        return []


def save_rows(kind: str, rows: list) -> None:
    path = rows_path(kind)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"rows": sorted(rows, key=lambda r: r.get("glob", ""))}, f, indent=1)
    os.replace(tmp, path)


def _code_table(kind: str) -> List[str]:
    return [r[0] for r in (imm.ELECTION_DATES if kind == "election" else imm.AWARDS_EVENT_DATES)]


def validate(kind: str, glob: str, day: str, zone: str, sources: List[str],
             term_end: bool = False, not_vote: bool = False) -> str:
    """'' when the row is acceptable, else why not."""
    if kind not in KINDS:
        return f"kind must be one of {KINDS}"
    if term_end and kind != "election":
        return "--term-end is for election rows only"
    if not_vote and kind != "election":
        return "--not-vote is for election rows only"
    if not_vote and not term_end:
        return "--not-vote needs --term-end (its re-checks are what keep it safe)"
    if not imm.ROWS_GLOB_RE.fullmatch(glob or ""):
        return (f"bad event glob {glob!r} (a series name of 3+ letters/digits, "
                f"then letters/digits/-/*?[])")
    # an award row may be a reveal sequence, 'D1+D2' (earliest first)
    try:
        for d in (str(day).split("+") if kind == "award" else [day]):
            datetime.strptime(d, "%Y-%m-%d")
    except (TypeError, ValueError):
        return (f"bad date {day!r} (YYYY-MM-DD"
                + ("[+YYYY-MM-DD...]" if kind == "award" else "") + ")")
    if zone and kind != "election":
        return "--zone is for election rows only"
    if len({s.strip() for s in sources if s and s.strip()}) < 2:
        return "two different sources are required"
    spec = f"{glob}={day}" + (f"@{zone}" if zone else "")
    try:
        parsed = (imm._parse_election_dates if kind == "election"
                  else imm._parse_awards_dates)(spec)
    except ValueError as e:
        return str(e)
    shadow = [g for g in _code_table(kind) if fnmatch.fnmatchcase(glob, g)]
    if shadow:
        if kind == "award":
            # the next reveal(s) of a code row whose reveals have run out
            last = max(w for g, w in imm.AWARDS_EVENT_DATES if g == shadow[0])
            if min(w for _g, w in parsed) > last:
                return ""
            return (f"the code table already dates {glob} (row {shadow[0]}, last "
                    f"reveal {last.astimezone(imm.ET):%Y-%m-%d}); an extras row may "
                    f"only add LATER reveals -- fix earlier ones there")
        return f"the code table already dates {glob} (row {shadow[0]}); fix it there"
    return ""


def add_row(kind: str, glob: str, day: str, sources: List[str], zone: str = "",
            by: str = "", note: str = "", replace: bool = False,
            term_end: bool = False, not_vote: bool = False) -> Tuple[bool, str]:
    """Validate and write one row. (ok, message). The same term-end row again
    re-stamps its "checked"; a voting-day row replaces a term-end one (the
    vote was called) without `replace`. A not-a-vote row's mark sticks: its
    glob's later rows keep it and must stay term-end rows."""
    rows = load_rows(kind)
    old = [r for r in rows if r.get("glob") == glob]
    if old and old[0].get("not_vote"):
        if not term_end:
            return False, (f"{glob} has a not-a-vote row: it stays a --term-end row "
                           f"(re-checked); remove it first to date it otherwise")
        not_vote = True
    why = validate(kind, glob, day, zone, sources, term_end, not_vote)
    if why:
        return False, why
    # LISTED AFTER THE VOTE (2026-12-15): a day before its market was listed
    why = listed_why(kind, glob, day, zone)
    if why:
        return False, why
    if not_vote:
        # ONE PERSON DECIDES (2026-12-02): refused, and a row on file goes too
        # (only when the title says so: a failed read leaves it to lapse)
        why, decided = one_person_why(glob)
        if why:
            if old and decided:
                save_rows(kind, [r for r in rows if r.get("glob") != glob])
                why = f"removed the row on file -- {why}"
            return False, why
    restamp = False
    if old and not replace:
        was_term = bool(old[0].get("term_end"))
        if old[0].get("date") == day and (old[0].get("zone") or "") == (zone or "") \
                and was_term == term_end:
            if not term_end:
                return True, f"{glob} already = {day} (unchanged)"
            restamp = True
        elif not (was_term and not term_end):
            return False, (f"{glob} already has a row ({old[0].get('date')}"
                           + (", term end" if was_term else "")
                           + "); pass replace to change it")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    row = {"glob": glob, "date": day, "sources": [s.strip() for s in sources if s.strip()],
           "by": by or "hand", "at": (old[0].get("at") or now) if restamp else now}
    if zone:
        row["zone"] = zone
    if note:
        row["note"] = note
    if term_end:
        row["term_end"] = True
        row["checked"] = now
    if not_vote:
        row["not_vote"] = True
    save_rows(kind, [r for r in rows if r.get("glob") != glob] + [row])
    return True, (f"{kind} row {glob} = {day}" + (f" @{zone}" if zone else "")
                  + ((" (term end" + (", not a vote" if not_vote else "")
                      + (", re-checked)" if restamp else ")"))
                     if term_end else ""))


def remove_row(kind: str, glob: str) -> Tuple[bool, str]:
    rows = load_rows(kind)
    keep = [r for r in rows if r.get("glob") != glob]
    if len(keep) == len(rows):
        return False, f"no {kind} row {glob}"
    save_rows(kind, keep)
    return True, f"removed {kind} row {glob}"


def sweep_one_person(apply: bool = False,
                     titles: Optional[Dict[str, str]] = None) -> List[Tuple[str, str]]:
    """ONE PERSON DECIDES: the not-a-vote rows on file whose Kalshi title says
    one person decides them, [(glob, why)]; `apply` removes them. A row whose
    title cannot be read is left (it is listed with why, not removed).
    `titles`: {glob: title} already read (tests)."""
    out = []
    for r in load_rows("election"):
        if not r.get("not_vote"):
            continue
        g = str(r.get("glob") or "")
        why, decided = one_person_why(g, (titles or {}).get(g))
        if not why:
            continue
        if decided and apply:
            ok, msg = remove_row("election", g)
            why = (msg if ok else f"remove failed: {msg}") + " -- " + why
        out.append((g, why if decided else "LEFT (title unread) -- " + why))
    return out


def lookup(event: str) -> str:
    """Read-only: what Kalshi says about an event -- its title, sub_title and
    the first markets' own terms and dates -- for the research run."""
    c = imm._fair_reader_client()
    try:
        e = (c.get_event(event) or {}).get("event") or {}
    except Exception as ex:
        return f"event {event}: read failed ({ex})"
    try:
        ms = (c.get_markets(event_ticker=event) or {}).get("markets") or []
    except Exception:
        ms = []
    out = [f"event {event}: {e.get('title')} | sub_title: {e.get('sub_title')} | "
           f"category {e.get('category')}"]
    w = one_person_word(e.get("title"), e.get("sub_title")) if NONVOTE_ONE_PERSON else None
    if w:
        # ONE PERSON DECIDES (2026-12-02): research sees it before it judges
        out.append(f"  ONE PERSON DECIDES (\"{w}\"): never a not-a-vote row (insiders know "
                   f"first; --not-vote is REFUSED) -- unless a vote decides it, write "
                   f"nothing, status judgment")
    # Kalshi's dates for the OPEN markets, read as the bot reads them (2026-11-11:
    # research dated KXCHRISTIERUN-28's not-a-vote row Apr 1 from the three
    # markets shown below, with a Jan 1 strike open; a term-end row dated later
    # than a market's own date stands that market down, so 3 of 9 sat dark)
    live = [m for m in ms if str(m.get("status") or "").lower() in ("active", "open")]
    days = sorted({d for m in live for d in imm._kalshi_vote_days(event, m, imm.ET)})
    if days:
        out.append(f"  Kalshi dates of its {len(live)} open market(s), ET, earliest first: "
                   + ", ".join(map(str, days[:12])) + (" ..." if len(days) > 12 else ""))
    # LISTED AFTER THE VOTE (2026-12-15): research sees the listing before it dates
    listed = [t for t in map(_created, ms) if t is not None]
    if listed:
        out.append(f"  listed {min(listed):%Y-%m-%d %H:%MZ}: a vote held before that day is "
                   f"not this market's (an add dated earlier is REFUSED)")
    for m in sorted(ms, key=lambda m: (m not in live, m.get("close_time") or ""))[:3]:
        out.append(f"  {m.get('ticker')} ({m.get('yes_sub_title') or ''}): "
                   f"{(m.get('rules_primary') or '').strip()[:500]} | expected_expiration "
                   f"{m.get('expected_expiration_time')} | occurrence "
                   f"{m.get('occurrence_datetime')} | close {m.get('close_time')}")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("kind", choices=KINDS)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("glob")
    a.add_argument("date")
    a.add_argument("--zone", default="")
    a.add_argument("--source", action="append", default=[])
    a.add_argument("--by", default="hand")
    a.add_argument("--note", default="")
    a.add_argument("--replace", action="store_true")
    a.add_argument("--term-end", action="store_true",
                   help="election only: a vote not yet called, dated to its term end "
                        "(re-adding the same row re-stamps its check)")
    a.add_argument("--not-vote", action="store_true",
                   help="election only, with --term-end: a market no vote decides, judged "
                        "safe to quote while its news is quiet (re-checked every few days)")
    r = sub.add_parser("remove")
    r.add_argument("glob")
    sw = sub.add_parser("sweep", help="election: the not-a-vote rows one person decides "
                                      "(ONE PERSON DECIDES); --apply removes them")
    sw.add_argument("--apply", action="store_true")
    sub.add_parser("list")
    lk = sub.add_parser("lookup", help="read-only: Kalshi's own wording and dates")
    lk.add_argument("event")
    args = ap.parse_args(argv)
    if args.cmd == "lookup":
        print(lookup(args.event))
        return 0
    if args.cmd == "sweep":
        if args.kind != "election":
            print("REFUSED: sweep is for election rows")
            return 1
        hits = sweep_one_person(apply=args.apply)
        for g, why in hits:
            print(f"{g}: {why}")
        print(f"{len(hits)} not-a-vote row(s) one person decides"
              + ("" if args.apply else " (dry: --apply removes them)"))
        return 0
    if args.cmd == "list":
        for row in load_rows(args.kind):
            print(f"{row.get('glob')} = {row.get('date')}"
                  + (f" @{row['zone']}" if row.get("zone") else "")
                  + (f" (term end{', not a vote' if row.get('not_vote') else ''}, "
                     f"checked {row.get('checked')})" if row.get("term_end") else "")
                  + f"  [{row.get('by')}, {row.get('at')}]  " + " | ".join(row.get("sources") or []))
        return 0
    if args.cmd == "remove":
        ok, msg = remove_row(args.kind, args.glob)
    else:
        ok, msg = add_row(args.kind, args.glob, args.date, args.source, zone=args.zone,
                          by=args.by, note=args.note, replace=args.replace,
                          term_end=args.term_end, not_vote=args.not_vote)
    print(("OK: " if ok else "REFUSED: ") + msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
