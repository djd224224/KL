#!/usr/bin/env python3
"""IMM family watch: every 30 minutes (Windows task "KL imm family-watch").

Jack 2026-10-07: "how to ensure new events get quoted when they should fall
under existing quote families e.g. elections, award ceremonies, rain, etc. dont
want to manually catch this going fwd" -> "yes build all 5. $5/day is the right
threshold". Three passes, each fail-safe on its own:

1. ENROLL -- the overrides task's new-series pass
   (imm_earnings_overrides.enroll_new_series: Kalshi's Elections category,
   mention families, the FT/APP consumer families, Carbon Arc sources, the
   NFL auto families, and since 2026-10-12 the award shows by Kalshi tag --
   a new awards member stands down until pass 3 dates its event). It ran
   at 6:45am / 12:45pm / 4:45pm ET only, so an evening batch waited half a day
   (KXSTATELEG, 28 state chambers, lit 22:31Z 10/07).
2. DATE -- an election-family event with no row that is a US race of the 2026
   general election (us_general_vote_ok: Kalshi's Elections category, a US tag,
   rules naming 2026 with vote language and no rally / debate / court / primary
   / runoff / special-election words, expiring Nov 3 2026 - Dec 2027) gets its
   Nov 3 row in election_dates_extra.json: the statute fixes the day (2 U.S.C.
   7 and each state's general-election law). Anything else stays in config
   gaps for pass 3.
3. RESEARCH (2026-10-08, Jack: "yes switch" -- in place of a 2-hourly
   routine) -- what only research can fix (an election event with no
   verified voting day, an awards event with no hand row, a broadcast mention
   event the WH / RNC / TVmaze resolvers cannot place) goes to one headless
   Claude Code run on first sight, retried on a backoff; see research_pass.
   A run that dies on the Claude Code login is emailed at once (LOGIN FAILURES).
   With a `claude setup-token` token in RESEARCH_TOKEN_FILE the runs use that
   one-year login instead of the interactive one (RESEARCH TOKEN).
4. ALERT -- one email per run for what has stayed dark >= GAP_ALERT_AFTER_MIN
   (30 min) and is worth >= GAP_ALERT_MIN_DPD ($5/day of estimated reward: the
   bot's own estimator on the live books since 2026-10-09, see REAL ESTIMATES;
   pool $/day x GAP_CAPTURE where no book was read): the live
   bot's config gaps (re-sent daily while open), and series that newly appear
   paying but not allowed -- a new family, which is Jack's call (sent once).
5. MODEL COVERAGE (2026-10-09, Jack: "when new markets are added onto an event
   that is modeled separately like cities in rain, they should automatically
   be modeled generally....ensure i get alerted if this is not the case") --
   imm_model_coverage checks every paying market of a per-entity-modeled
   family (daily rain cities, Carbon Arc entities, monthly rain / snow
   stations, Pokemon items, NFL players, Treasury shapes, Vercel labs, data
   center states, the YouTube pilot's artists, non-NFL sports ladders) against
   its model and emails what is not modeled: on first sight, then daily while
   open (a by-design exclusion once). A failing pass is emailed too (daily).
6. RELEASE CALENDAR (2026-10-22, Jack: "Yes email. Also check daily for new
   calendar times for any unresolved ones, and check calendars when adding
   new events to this auto-quoting family") -- imm_release_calendar reads the
   agencies' schedule pages once a day for every report the release pause
   uses whose dates run short, adds the dates it finds, and emails a report
   left with no upcoming date (first sight, then weekly). A series pass 1
   enrolls into the state statistics family is checked against its rules at
   once. A failing pass is emailed too (daily).
7. SIZE TEST (2026-10-22, Jack: "Split test") -- imm_size_test_report scores
   incentive_mm's 1.5x base size split test once an ET day (from 06:00 ET,
   10/27-11/09): its stop rule writes the bot's stop file, and the day-7 and
   final emails carry the verdict set in advance. A failing pass is emailed
   too (daily).
8. CARBON ARC SETTLED-STRIKE DRY RUN (2026-11-01, Jack: "Yes, both") --
   ca_settled_dry logs, for every Carbon Arc strike our read already settles,
   what the settled-strike mode would rest and the bot's reward estimate for
   it; nothing is placed. `python ca_settled_dry.py --report` scores it. A
   failing pass is emailed too (daily).

UPCOMING PROGRAMS (2026-11-18, Jack: "also fix the root errors" and then
"Yes, build them"): Kalshi's not-yet-started programs (status=upcoming) are
read once a run. Pass 3 researches their undated election / award events
and their marathons' starts before they begin (UPCOMING PROGRAMS); pass 4
alerts on upcoming series a config verdict would hold dark and on new
not-allowed families before their programs start (UPCOMING ALERTS); pass 5
checks their markets' model coverage. imm_earnings_overrides' broadcast
mention discovery reads them too. IMM_UPCOMING=0: active programs only.

Imports imm_quote_gaps first: it mirrors the launcher's env (blocklist, allow
lists, pilots) before incentive_mm is imported, so "allowed" means what the live
bot means.

  python imm_family_watch.py            # the scheduled run
  python imm_family_watch.py --dry      # report only: no writes, no email
  python imm_family_watch.py --check-login   # test the research login, nothing else
"""

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import claude_login  # the stored login when the token is rejected (R-261227-01)
import imm_quote_gaps  # noqa: F401  (launcher env, then incentive_mm)
import incentive_mm as imm
import imm_earnings_overrides as ieo
import imm_info_risk  # the info-risk gate (2026-12-03)
import imm_quote_trials as qtr  # QUOTE trials (P2, 2026-12-03)
import imm_feed_audit as ifa
import imm_rows
import imm_upcoming  # fetch_upcoming_raw: the UPCOMING PROGRAMS research targets
import politics_news  # POLITICS: NEWS-DRIVEN OUT, the tape half (2026-11-28)
import imm_dashboard as dash  # family_of: the dashboard's families (stdlib-only)
# The passes' own modules load HERE, with incentive_mm, not inside their pass
# (2026-12-27): the passes start about a minute into the run, and on 12/26 a
# landing in that minute gave the old incentive_mm the new imm_model_coverage,
# whose check then failed on a name only the new incentive_mm has
import imm_model_coverage as mcov
import imm_release_calendar as irc
import imm_size_test_report as istr
import ca_settled_dry as csd
from incentive_mm import log

GAP_ALERT_MIN_DPD = float(os.environ.get("IMM_GAP_ALERT_MIN_DPD", "5"))
GAP_ALERT_AFTER_MIN = float(os.environ.get("IMM_GAP_ALERT_AFTER_MIN", "30"))
GAP_REALERT_HOURS = float(os.environ.get("IMM_GAP_REALERT_HOURS", "24"))
# median est_frac of the quoted rows of 10/07's cycle log (p25 0.010, p75 0.042)
GAP_CAPTURE = float(os.environ.get("IMM_GAP_CAPTURE", "0.022"))
STATE_FILE = os.path.join(imm.STATUS_DIR, "family_watch_state.json")
# how long an alert / research record outlives its item's absence from the
# bot's gaps file (2026-10-10: a bot restart empties the file for a refresh
# or two; the 02:09Z run then dropped every record, and 02:20Z re-researched
# two judgment calls and would have re-alerted them as new)
STATE_GRACE_HOURS = float(os.environ.get("IMM_WATCH_STATE_GRACE_H", "6"))
# THE WRITERS' OWN READ (Jack 2026-11-26: "this should autoquote, fix root
# issue", on KXSNOWNYE's alert). Two weather fair writers enroll a series on
# its contract, each listing Kalshi's weather category once an hour: the
# weekend writer (rain_wknd_fair: AUTO DAY SERIES, SNOW DAYS) reads a RAIN or
# SNOW series no family claims, the snow-day writer (snow_days_fair:
# AUTO-ENROLL) a SNOW one. A series created between their passes reads "not
# allowlisted" here until one has read it, and a weather series is sent on
# first sight (GAP_ALERT_AFTER_MIN): KXSNOWNYE was first seen 16:20Z 11/26,
# passed by the snow-day writer 16:27Z (not its contract), sent 16:51Z as "a
# weather series no family takes", and joined the weekend family 16:58Z.
# Such an item is now held (hold_for_writers) while a writer that reads the
# series has not passed on it: no verdict yet, or it joined and the bot has
# not reloaded (held WRITER_HOLD_MAX_MIN from first sight, two passes and
# slack; one a writer never reads -- its skip leaves it to another of the
# bot's snow families, or the writer is down -- is then sent, saying so), or
# a fresh "no open market" (read again at every pass; nothing quotes a market
# before it opens). Once every writer that reads it has passed, it is sent at
# once, with their reasons.
WRITER_HOLD_MAX_MIN = float(os.environ.get("IMM_WATCH_WRITER_HOLD_MAX_MIN", "150"))
WRITER_FRESH_SECS = 3 * 3600         # a "no open market" verdict newer than this is live
WRITER_NO_OPEN_MARKET = "no open market"   # both writers' verdict, read again every pass

US_ELECTION_TAGS = frozenset({"US Elections", "Other US Elections"})
# a weather series by name (gap_items: sent on first sight, whatever its
# estimate, 2026-10-31); KX...HIGH / LOW alone name too many other things
WEATHER_NAME_RE = re.compile(r"RAIN|TEMP|SNOW|HURR|STORM|TORNADO|HAIL|FROST|FREEZE|"
                             r"PRECIP|WEATHER|HEAT|LOWT|HIGHT")
US_GENERAL_2026 = "2026-11-03"
_US_EXP_LO = datetime(2026, 11, 3, tzinfo=timezone.utc)
# through 2027 (Jack 2026-10-23: "Also trust markets expiring through 2027
# going forward"): the KXGENERALMOV margin-of-victory races expire
# 2027-11-03, so all 15 waited on research. A later day only stops the bot
# earlier than the market's own expiry, the safe direction
_US_EXP_HI = datetime(2027, 12, 31, 23, 59, tzinfo=timezone.utc)
_VOTE_RE = re.compile(r"\b(win|wins|won|winner|elected|elections?|seats?|majority|"
                      r"control|votes?)\b", re.I)
_NOT_VOTE_RE = re.compile(r"\b(rally|rallies|debates?|attends?|endorse\w*|courts?|"
                          r"invalidat\w*|announce\w*|primary|primaries|runoffs?|"
                          r"special election|recall|nominat\w*|resign\w*|impeach\w*|"
                          r"indict\w*|appoint\w*)\b", re.I)
# what a named vote decides (the 10/09 rule: "who will be minister after the
# election" takes the vote's day) -- for the watch's quote calls
_POST_VOTE_RE = re.compile(r"\b(mandate|coalition|form (?:a|the) government|"
                           r"after the election)\b", re.I)
# ONE-OFFS BY HOW THE ANSWER ARRIVES (Jack 2026-10-22: "One-off news is ok if
# it's not easy to be adversely selected against"). Decided or announced by
# someone -- a pick, a release, a filing, a meeting, a pause -- is known first
# by insiders; a slow public process -- a bill through a legislature, a
# repeal, a ruling on a public docket -- moves in the open. Insider words win.
_ONE_OFF_INSIDER_RE = re.compile(
    r"\b(announc\w*|appoint\w*|nominat\w*|named?|picks?|hires?|hired|fired?|resign\w*|"
    r"retire\w*|step(?:s|ping)? down|releas\w*|launch\w*|unveil\w*|debut\w*|"
    r"headlin\w*|features?|perform\w*|lineup|next team|trade[ds]? to|acquir\w*|"
    r"merge[rds]?|IPO|sues?|sued|suing|lawsuits?|indict\w*|charged|depos\w*|"
    r"pause[ds]?|meet\w*|summit|visit\w*|talks|deal|agree\w*|ceasefire|declar\w*|"
    r"emergenc\w*|who will be|next)\b", re.I)
_ONE_OFF_PUBLIC_RE = re.compile(
    r"\b(repeal\w*|bills?|(?-i:Acts?)|legislat\w*|congress\w*|senate|laws?|statutes?|"
    r"ratif\w*|supreme court|ruling|regulat\w*|bans?)\b", re.I)


def us_general_vote_ok(series: dict, market: dict) -> Tuple[bool, str]:
    """(True, why) when the market is a US race decided by the Nov 3 2026
    general election, else (False, the first test it fails). Reads the
    market's own terms (rules_primary + title), not the boilerplate."""
    series = series or {}
    if series.get("category") != "Elections":
        return False, "not Kalshi's Elections category"
    tags = set(series.get("tags") or [])
    if "International elections" in tags or not tags & US_ELECTION_TAGS:
        return False, "not tagged as a US election"
    text = f"{market.get('rules_primary') or ''} {market.get('title') or ''}"
    # the year: the terms name 2026, or the event segment ends in 26
    # (KXBEXARCOUNTYJUDGE-26, KXSTATELEG-TXSENA26) -- 28 of the 59 verified
    # Nov 3 events say only "wins the ... election"
    seg = str(market.get("event_ticker") or "").partition("-")[2]
    if not re.search(r"\b2026\b", text) and not re.fullmatch(r"[A-Z0-9]*?26", seg):
        return False, "neither its terms nor its ticker name 2026"
    m = _NOT_VOTE_RE.search(text)
    if m:
        return False, f"not a general-election result ({m.group(0)!r})"
    if not _VOTE_RE.search(text):
        return False, "no vote language in its terms"
    exp = imm.parse_iso_utc(market.get("expected_expiration_time")
                            or market.get("close_time") or "")
    if exp is None or not (_US_EXP_LO <= exp <= _US_EXP_HI):
        return False, "expiry outside Nov 3 2026 - Dec 2027"
    return True, "US race of the Nov 3 2026 general election"


# Events are keyed with event_key, not a bare rsplit: a one-market event's
# market ticker IS its event ticker (KXTUREKOUTPERFORMRCP-26NOV03, the 10/08
# 02:02Z RCP-outperform batch), and the rsplit made it the SERIES -- so the
# dating pass found no markets and skipped it unlogged, and research and the
# alert both read a $0 pool while nine of them paid ~$56/market/day. And a
# strike can carry a dash (2026-10-09: KXSENGOPLEADRUN-26-27JAN01-JTHU is
# event KXSENGOPLEADRUN-26, which imm.event_ticker_of reads as
# ...-26-27JAN01; 187 of 6,238 paying markets have 3+ dashes): those are read
# from the market data once (load_event_map) and cached in the watch state.
_EVENT_OF: Dict[str, str] = {}


def event_key(t: str) -> str:
    """The event of a paying market ticker: the market data's event_ticker
    when load_event_map read it, else imm.event_ticker_of."""
    return _EVENT_OF.get(t) or imm.event_ticker_of(t)


def load_event_map(client, progs: Dict[str, dict], state: dict) -> int:
    """Fill _EVENT_OF for the paying markets whose ticker is ambiguous (3+
    dashes), from state["event_of"] and a bulk market read for the new ones.
    Returns how many were read now."""
    cached = state.get("event_of") or {}
    ambiguous = [t for t in progs if t.count("-") >= 3]
    need = [t for t in ambiguous if t not in cached]
    got = imm_quote_gaps.bulk_market_details(client, need) if need else {}
    for t in need:
        ev = (got.get(t) or {}).get("event_ticker")
        if ev:
            cached[t] = ev
    state["event_of"] = {t: cached[t] for t in ambiguous if t in cached}
    _EVENT_OF.clear()
    _EVENT_OF.update(state["event_of"])
    return len(need)


def _by_event(progs: Dict[str, dict]) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = defaultdict(list)
    for t in progs:
        out[event_key(t)].append(t)
    return out


def event_pools(progs: Dict[str, dict]) -> Dict[str, float]:
    pools: Dict[str, float] = defaultdict(float)
    for t, p in progs.items():
        pools[event_key(t)] += ifa._dollars_per_day(p)
    return pools


def date_us_general(client, progs: Dict[str, dict], dry: bool) -> List[Tuple[str, bool, str]]:
    """Give every undated election-family event that passes us_general_vote_ok
    its Nov 3 2026 row. [(event, added, message)] for the log."""
    imm.load_election_extra_series()
    imm.load_election_dates_extra()
    cache: Dict[str, dict] = {}
    out = []
    for ev, tickers in sorted(_by_event(progs).items()):
        series = imm.series_of(tickers[0])
        if not imm.election_series(series) or imm.election_cutoff_utc(ev) is not None:
            continue
        if series not in cache:
            cache[series] = ieo.series_meta(client, series)
        try:
            mk = (client.get("/markets", params={"event_ticker": ev}) or {}).get("markets") or []
        except Exception as e:
            out.append((ev, False, f"market read failed: {e}"))
            continue
        if not mk:
            out.append((ev, False, "no markets listed for the event"))
            continue
        ok, why = us_general_vote_ok(cache[series], mk[0])
        if not ok:
            out.append((ev, False, why))
            continue
        if dry:
            out.append((ev, False, f"would date {US_GENERAL_2026} ({why})"))
            continue
        sources = [
            "Tue 2026-11-03, the 2026 US general election (2 U.S.C. 7 for "
            "Congress; each state's general-election statute for its offices)",
            f"Kalshi: series {series} category Elections, tags "
            f"{sorted(cache[series].get('tags') or [])}; terms name 2026; "
            f"expected expiration {mk[0].get('expected_expiration_time')}"]
        added, msg = imm_rows.add_row("election", ev, US_GENERAL_2026, sources,
                                      by="family-watch:us-general-2026", note=why)
        out.append((ev, added, msg))
    return out


# THE HAND FIX FOR A CONFIG GAP, by the kind the bot's message names (Jack
# 2026-11-17: "Yes, fix both", after KXART-PHI17NOV26's item told him to add an
# election / award row to an auction lot). Only the election and awards
# tables take an imm_rows.py row; an auction lot or a race takes an
# event_start_overrides row; every other kind reads its date from the ticker
# or the rules, and no row brings it back (a hand row only ever tightens).
_GAP_FIXES = (
    ("verified election day",
     "by hand: python imm_rows.py election add {ev} YYYY-MM-DD --source A --source B"),
    ("hand-table row",
     "by hand: python imm_rows.py award add {ev} YYYY-MM-DD --source A --source B"),
    ("pre-event stand-down",
     "by hand: python imm_rows.py award add {ev} YYYY-MM-DD --source A --source B"),
    ("auction-day cutoff",
     "by hand: python imm_earnings_overrides.py --set {ev} \"YYYY-MM-DDT00:00:00-05:00\" "
     "(00:00 ET on the sale day, from the auction house's own sale page; -04:00 in "
     "daylight time)"),
    ("no race start",
     "by hand: python imm_earnings_overrides.py --set {ev} \"YYYY-MM-DDTHH:MM:00-05:00\" "
     "(the division's start; -04:00 in daylight time)"),
)
GAP_FIX_OTHER = ("no row brings this kind back: the bot reads its date from the "
                 "ticker or the rules (a code fix, or leave it dark)")


def gap_fix(ev: str, msg: str) -> str:
    """The hand fix for event `ev`'s config gap, read off the bot's message."""
    for needle, fix in _GAP_FIXES:
        if needle in (msg or ""):
            return fix.format(ev=ev)
    return GAP_FIX_OTHER


def not_allowed_markets(series: str, progs: Dict[str, dict]) -> List[str]:
    """One paying market the bot does not admit from each event of `series`:
    what a new family's item is about (enrolled_since reads them again)."""
    out: Dict[str, str] = {}
    for t in sorted(progs):
        if (imm.series_of(t) == series and event_key(t) not in out
                and not imm.IncentiveMarketMaker._allowed(t)):
            out[event_key(t)] = t
    return list(out.values())


def gap_items(progs: Dict[str, dict], gaps: dict, not_allowed: Dict[str, float],
              baseline: set, starts: Dict[str, dict] = None) -> Dict[str, dict]:
    """What is dark for want of admission or a row, keyed for the alert state:
    gap:<event> for the live bot's config gaps, start:<event> for a broadcast
    mention event with no start time (`starts`, from research_targets),
    new:<series> for a paying not-allowed series outside the baseline (a new
    family)."""
    pools = event_pools(progs)
    items: Dict[str, dict] = {}
    for key, t in sorted((starts or {}).items()):
        if key.startswith("start:"):
            items[key] = {"est": round(pools.get(t["event"], 0.0) * GAP_CAPTURE, 2),
                          "what": f"{t['event']}: {t['msg']}",
                          "fix": "python imm_earnings_overrides.py --set EVENT "
                                 "\"YYYY-MM-DDTHH:MM:00-04:00\""}
    for ev, g in sorted((gaps or {}).items()):
        items[f"gap:{ev}"] = {
            "est": round(pools.get(ev, 0.0) * GAP_CAPTURE, 2),
            "what": f"{ev}: {g.get('msg') or 'config gap'}",
            "fix": gap_fix(ev, g.get("msg"))}
    for s, dpd in sorted(not_allowed.items()):
        if s in baseline:
            continue
        items[f"new:{s}"] = {
            "est": round(dpd * GAP_CAPTURE, 2),
            "what": f"{s}: newly paying (${dpd:,.0f}/day pool) and not on the allowlist",
            "fix": "your call: enroll the family, or leave it out",
            "markets": not_allowed_markets(s, progs)}
        if WEATHER_NAME_RE.search(s):
            # Jack 2026-10-31: "make sure new markets with 'RAIN', 'TEMP',
            # etc are always considered for auto-quoting as part of these
            # families". A rain / snow series of the weekend / election-day
            # contract joins by itself within the hour (the weekend writer's
            # AUTO DAY SERIES), and is held until a writer has read it
            # (hold_for_writers: THE WRITERS' OWN READ); any other weather
            # series no family takes is sent on first sight, whatever its
            # estimate.
            items[f"new:{s}"].update(
                always=True,
                fix="a weather series no family takes: your call (enroll it into "
                    "a weather family, or leave it out)")
    return items


def due_alerts(state_items: Dict[str, dict], items: Dict[str, dict], now_ts: float,
               after_min: float = None, min_dpd: float = None,
               realert_hours: float = None) -> Tuple[List[Tuple[str, dict, float]], Dict[str, dict]]:
    """(the items to email now [(key, item, minutes dark)], the new state).
    An item is tracked from first sight; it is due once it has been dark
    after_min and is worth min_dpd, then again every realert_hours while it
    stays open -- except new:<series>, which is sent once. An item no
    longer present keeps its record for STATE_GRACE_HOURS (a bot restart
    empties config_gaps.json until its first refresh re-meets the gaps:
    2026-10-10 02:09Z), so one that comes back is not new; then it drops
    out (fixed, or gone)."""
    after_min = GAP_ALERT_AFTER_MIN if after_min is None else after_min
    min_dpd = GAP_ALERT_MIN_DPD if min_dpd is None else min_dpd
    realert_hours = GAP_REALERT_HOURS if realert_hours is None else realert_hours
    due, fresh = [], {}
    for key, it in items.items():
        prev = state_items.get(key) or {}
        first = float(prev.get("first") or now_ts)
        alerted = prev.get("alerted")
        rec = {"first": first, "alerted": alerted, "est": it["est"], "seen": now_ts}
        dark_min = (now_ts - first) / 60.0
        if not it.get("hold") and (it["est"] >= min_dpd or it.get("always")) \
                and dark_min >= after_min and (
                alerted is None or (not key.startswith("new:")
                                    and now_ts - float(alerted) >= realert_hours * 3600)):
            due.append((key, it, dark_min))
            rec["alerted"] = now_ts
        fresh[key] = rec
    for key, rec in state_items.items():
        if key not in fresh and now_ts - float(rec.get("seen") or rec.get("first") or 0) \
                < STATE_GRACE_HOURS * 3600:
            fresh[key] = rec
    return due, fresh


def hold_researched(items: Dict[str, dict], targets: Dict[str, dict], state: dict,
                    now_ts: float) -> None:
    """Mark the researchable items research has not given up on as `hold`
    (tracked, not alerted) and add research's last word to each (`fix`, and
    its status as `research`). Research has given up on a judgment call, a
    market it judged unsafe (not a vote, its news near: 2026-11-10), two
    unresolved tries, or the attempt cap; and anything dark ALERT_STALE_HOURS
    is alerted regardless."""
    rstate = state.get("research") or {}
    seen = state.get("items") or {}
    # a lapsed term-end row's stand-down gap is researched as its re-check
    recheck = {f"gap:{t['event']}": k for k, t in targets.items() if t.get("kind") == "recheck"}
    for key, it in items.items():
        rkey = key if key in targets else recheck.get(key)
        if rkey is None:
            continue
        r = rstate.get(rkey) or {}
        n = int(r.get("attempts") or 0)
        gave_up = _research_gave_up(r)
        first = float((seen.get(key) or {}).get("first") or now_ts)
        it["hold"] = not gave_up and (now_ts - first) < ALERT_STALE_HOURS * 3600
        if r.get("status"):
            it["research"] = r["status"]
            it["fix"] = f"research ({n} tr{'y' if n == 1 else 'ies'}): {r['status']} -- {r.get('note', '')}"


def _contract_writers() -> List[tuple]:
    """(name, fair file, joined key, rejected key, reads(series)) for each fair
    writer that enrolls a weather series on its contract (THE WRITERS' OWN
    READ), reads() being its discovery's name filter; one whose module won't
    import is left out."""
    out: List[tuple] = []
    try:
        import rain_wknd_fair as rw
        out.append(("the weekend writer", imm.RAIN_WKND_FILE, "day_series", "day_rejected",
                    lambda s: bool(rw.AUTO_DAY_ENABLE
                                   and ("RAIN" in s or (rw.SNOW_DAY_ENABLE and "SNOW" in s))
                                   and s not in (rw.SERIES, "KXRAIN") + tuple(rw.DAY_SERIES))))
    except Exception as e:
        log(f"[WATCH] ! weekend writer unread ({e!r:.80}); its series are not held")
    try:
        import snow_days_fair as sd
        out.append(("the snow-day writer", imm.SNOW_DAYS_FILE, "series", "rejected",
                    lambda s: bool(sd.AUTO_ENABLE and "SNOW" in s and s not in sd.SERIES
                                   and not sd._OTHER_SNOW_RE.fullmatch(s))))
    except Exception as e:
        log(f"[WATCH] ! snow-day writer unread ({e!r:.80}); its series are not held")
    return out


def writer_verdicts(series: str, now_ts: float,
                    writers: Optional[List[tuple]] = None) -> List[Tuple[str, str, str]]:
    """[(writer, verdict, why)] from each contract writer that reads `series`
    (THE WRITERS' OWN READ): "joined", "passed" (with its why), "unopened" (a
    fresh no-open-market verdict), or "unread" (none yet, or a stale
    no-open-market one). [] when no such writer reads it."""
    out: List[Tuple[str, str, str]] = []
    for name, path, jkey, rkey, reads in (_contract_writers() if writers is None
                                          else writers):
        if not reads(series):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f) or {}
        except (OSError, ValueError):
            data = {}
        rej = (data.get(rkey) or {}).get(series)
        why = str(rej.get("why") or "") if isinstance(rej, dict) else ""
        if series in (data.get(jkey) or {}):
            out.append((name, "joined", ""))
        elif why == WRITER_NO_OPEN_MARKET:
            fresh = now_ts - float(rej.get("at") or 0.0) < WRITER_FRESH_SECS
            out.append((name, "unopened" if fresh else "unread", ""))
        elif why:
            out.append((name, "passed", why))
        else:
            out.append((name, "unread", ""))
    return out


def hold_for_writers(items: Dict[str, dict], state: dict, now_ts: float,
                     writers: Optional[List[tuple]] = None) -> List[str]:
    """Hold each new:<series> item a contract writer has yet to pass on (THE
    WRITERS' OWN READ); one sent gets the writers' word as its fix. Returns
    a log line for each item held."""
    seen = state.get("items") or {}
    ws = _contract_writers() if writers is None else writers
    notes: List[str] = []
    for key, it in items.items():
        if not key.startswith("new:"):
            continue
        vs = writer_verdicts(key[len("new:"):], now_ts, ws)
        if not vs:
            continue
        first = float((seen.get(key) or {}).get("first") or now_ts)
        dark_min = (now_ts - first) / 60.0
        unopened = [n for n, v, _ in vs if v == "unopened"]
        reading = [n for n, v, _ in vs if v in ("unread", "joined")]
        if unopened or (reading and dark_min < WRITER_HOLD_MAX_MIN):
            it["hold"] = True
            said = ([f"{n}: no open market yet" for n in unopened]
                    + [f"{n}: {v} ({dark_min:.0f} min)" for n, v, _ in vs if n in reading])
            notes.append(f"held {key}: {'; '.join(said)}")
            continue
        said = []
        for n, v, why in vs:
            if v == "passed":
                said.append(f"{n} passed on it ({why})")
            elif v == "joined":
                said.append(f"{n} took it, but the bot still reads it not allowlisted")
            else:
                said.append(f"{n} has not read it in {dark_min:.0f} min")
        it["fix"] = ("a weather series no family takes: " + "; ".join(said)
                     + ". Your call (enroll it into a weather family, or leave it out)"
                     ).encode("ascii", "replace").decode("ascii")   # the console is cp1252
    return notes


def _fmt_end(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%b %d %H:%MZ")
    except (TypeError, ValueError):
        return "?"


def describe(client, due: List[Tuple[str, dict, float]]) -> None:
    """Give each alerted item a plain description, `title` (Jack 2026-10-11:
    "make sure the description of the event is listed, otherwise i dont know
    what 'KXTSAD' is"): new:<series> -> the series' title, category and
    cadence from Kalshi's /series record ("Daily TSA passenger screenings
    (Economics, daily)"); gap:/start:<event> -> the event's title and
    subtitle from /events. A failed read just leaves the item without one."""
    for key, it, _dark in due:
        if it.get("title"):
            continue
        kind, _, tick = key.partition(":")
        try:
            if kind in ("new", "upcoming"):          # upcoming:<series> too
                s = ieo.series_meta(client, tick)
                it["category"] = str(s.get("category") or "")
                it["frequency"] = str(s.get("frequency") or "")
                desc = str(s.get("title") or "").strip()
                extra = ", ".join(str(x) for x in (s.get("category"), s.get("frequency")) if x)
                if desc and extra:
                    desc += f" ({extra})"
            else:
                ev = (client.get(f"/events/{tick}") or {}).get("event") or {}
                title = str(ev.get("title") or "").strip()
                sub = str(ev.get("sub_title") or "").strip()
                desc = title + (f" -- {sub}" if sub and sub not in title else "")
        except Exception as e:
            log(f"[WATCH] ! no description for {key}: {e!r}")
            continue
        if desc:
            it["title"] = desc


# QUOTED OR NOT (Jack 2026-10-17: '"Dark" email should be clear on if the
# event isn't quoted vs if it's missing an end date'). A start: item is a
# mention event with no start time, and the bot still quotes those (to the
# market's close, behind the live gates): "dark 30.0h" read as unquoted while
# KXTRUMPMENTIONB-26OCT19 rested on every market. Each line now leads with
# what the bot is doing -- QUOTED on N of M markets / NOT QUOTED -- read off
# the IMM dashboard's data object (rebuilt every 10 min), then what is missing.
def load_dashboard(path: Optional[str] = None) -> Optional[dict]:
    """The IMM dashboard's data object (rebuilt every 10 min), None when it
    cannot be read."""
    path = path or os.path.join(imm.STATUS_DIR, "dashboard", "imm_dashboard.html")
    try:
        with open(path, encoding="utf-8") as f:
            html = f.read()
        i = html.index("const D = ") + len("const D = ")
        D, _ = json.JSONDecoder().raw_decode(html, i)
        return D
    except (OSError, ValueError) as e:
        log(f"[WATCH] ! no dashboard ({e!r})")
        return None


def load_quote_state(path: Optional[str] = None) -> Dict[str, dict]:
    """"ev:<event>" / "ser:<series>" -> {"q": markets with a side quoted, "n":
    markets, "dec": Counter of the bot's decisions on the unquoted ones,
    "cutoff": the earliest cutoff (epoch) among the quoted ones}, from the
    IMM dashboard's data object. {} when it cannot be read."""
    return quote_state_of(load_dashboard(path))


def quote_state_of(D: Optional[dict]) -> Dict[str, dict]:
    """load_quote_state's map from an already-read data object."""
    if not D:
        return {}
    out: Dict[str, dict] = {}
    for _t, m in (D.get("markets") or {}).items():
        quoted = ((m.get("cur") or {}).get("q") or 0) > 0
        for key in ("ev:" + str(m.get("ev") or ""), "ser:" + str(m.get("ser") or "")):
            st = out.setdefault(key, {"q": 0, "n": 0, "dec": Counter(), "cutoff": None})
            st["n"] += 1
            if quoted:
                st["q"] += 1
                c = m.get("cutoff")
                if c and (st["cutoff"] is None or c < st["cutoff"]):
                    st["cutoff"] = c
            elif m.get("dec"):
                st["dec"][m["dec"]] += 1
    return out


def missing_of(key: str, it: dict) -> str:
    """What the item lacks, in words."""
    kind = key.partition(":")[0]
    if kind == "start":
        return "its start time"
    if kind == "new":
        return "a place on the allowlist (a new family: your call)"
    if kind == "upcoming":
        return f"a fix before its programs start ({it.get('why') or 'a config verdict'})"
    g = gap_kind(it.get("what") or "")
    return {"election": "its election day", "award": "its date row"}.get(g, "a config fix")


def quote_label(key: str, qs: Optional[Dict[str, dict]]) -> Tuple[str, Optional[dict]]:
    """("QUOTED on N of M markets" / "NOT QUOTED (...)" / "QUOTE STATE
    UNKNOWN", the state) for an item, from load_quote_state. An upcoming:
    item has no quotes to read yet: "UPCOMING"."""
    kind, _, tick = key.partition(":")
    if kind == "upcoming":
        return "UPCOMING", None
    if not qs:
        return "QUOTE STATE UNKNOWN", None
    st = qs.get(("ser:" if kind == "new" else "ev:") + tick)
    if st is None:
        return "NOT QUOTED (not in the bot's book)", None
    if st["q"]:
        return f"QUOTED on {st['q']} of {st['n']} markets", st
    why = st["dec"].most_common(1)[0][0] if st["dec"] else ""
    return (f"NOT QUOTED (0 of {st['n']} markets" + (f"; bot: {why}" if why else "") + ")",
            st)


def _fmt_et(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts), timezone.utc).astimezone(
            imm.ET).strftime("%b %d %I:%M %p ET")
    except (TypeError, ValueError, OverflowError):
        return "?"


# QUOTE OR NOT (Jack 2026-10-19: "In IMM watch emails, recommend if I should
# quote the market or not based on my strategies"). Every item gets a call
# and its reason -- the first rule that applies:
#   1. OWNED ELSEWHERE: a series another of Jack's bots trades on this
#      account (the bot's blocklist, or its scan's exclusions): DON'T QUOTE;
#      crossing that bot trips same-account self-trade prevention. The 10/19
#      12:20 ET burst of 48 newly paying KXHIGH / KXLOWT temperature dailies
#      is this (high_temp_trading.py / low_temp_trading.py).
#   2. TOO SMALL: a new family worth under CALL_SKIP_TOTAL over the rest of
#      its program -- SKIP.
#   3. THE ITEM'S OWN RULE: a mention event quoted without a start time ->
#      KEEP QUOTING (add the start); an election / award gap -> QUOTE ONCE
#      DATED (verified date rows only); research judged a market no vote
#      decides unsafe, its news near (2026-11-10) -> DON'T QUOTE (a quiet
#      one is quoted on a re-checked row instead); a new mention family ->
#      QUOTE WITH CARE (the mention live gates); a new election family ->
#      QUOTE ONCE DATED; a ONE-OFF (Kalshi frequency one_off): a vote, or
#      what a named vote decides -> QUOTE ONCE DATED; otherwise by how the
#      answer arrives (10/22) -- someone decides or announces it -> DON'T
#      QUOTE; a slow public process -> QUOTE WITH CARE; else YOUR CALL.
#   4. THE TRACK RECORD of the dashboard family it would join over its last
#      CALL_DAYS full days -- the portfolio email's What-to-do numbers:
#      its own quoting loses -> NOT YET; the quoting pays but positions it
#      held lost -> QUOTE WITH CARE; both pay -> QUOTE; nothing like it
#      trades yet -> YOUR CALL. Each call also weighs the last
#      CALL_LONG_DAYS (Jack 2026-10-25: "going forward consider the last 30
#      days as well when making calls", the email's rule): a losing week in
#      a month whose quoting pays, its rewards still at the month's pace, is
#      QUOTE WITH CARE, not NOT YET (a month paid by rewards since faded is
#      no defence); a paying week in a losing month is QUOTE WITH CARE, not
#      QUOTE.
# A call is advice: nothing here enrolls or blocks anything.
CALL_DAYS = 7
CALL_LONG_DAYS = 30
CALL_MONTH_REW_SHARE = 0.5      # the week's reward pace >= this share of the month's
CALL_SKIP_TOTAL = 10.0          # $ left in a new family's program: under this, SKIP
OWNER_PREFIXES = (
    ("KXHIGH", "high_temp_trading.py (cloud) trades the KXHIGH dailies on this account"),
    ("KXLOWT", "low_temp_trading.py trades the KXLOWT dailies on this account"),
    ("KXMLBMENTION", "mlb_trading.py (cloud) trades these on this account"),
    ("KXNBAMENTION", "nbamention_v4_4.py (cloud) trades these on this account"),
    ("KXNCAABMENTION", "ncaab_order_script_v42.py (cloud) trades these on this account"),
)
CALL_ORDER = ("QUOTE", "QUOTE WITH CARE", "QUOTE ONCE DATED", "QUOTE ONCE MODELED",
              "KEEP QUOTING", "FIX, THEN QUOTE", "YOUR CALL", "NOT YET", "SKIP",
              "DON'T QUOTE")


def family_track(D: Optional[dict], today: Optional[str] = None) -> Dict[str, dict]:
    """dashboard family -> {"rew", "own", "carried", "quoting", "net"} over its
    last CALL_DAYS full ET days: rewards as modelled; own = the day's own
    fills, carried = the positions it already held, re-marked or settled
    (the dashboard's cr / cs) -- and the same over the last CALL_LONG_DAYS
    as "rew30", "own30", "carried30", "quoting30", "net30" ("days30" of
    them). Only the families with a row in the CALL_DAYS. {} without a
    dashboard."""
    if not D:
        return {}
    today = today or datetime.now(timezone.utc).astimezone(imm.ET).date().isoformat()
    try:
        ix = {f: i for i, f in enumerate(D["day_fields"])}
        mk = D.get("markets") or {}
        days = sorted(x for x in (D.get("days") or {}) if x < today)
        week, month = set(days[-CALL_DAYS:]), days[-CALL_LONG_DAYS:]
        out: Dict[str, dict] = {}
        for d in month:
            for t, v in ((D["days"].get(d) or {}).get("m") or {}).items():
                fam = (mk.get(t) or {}).get("fam") or "Other"
                o = out.setdefault(fam, {"rew": 0.0, "own": 0.0, "carried": 0.0,
                                         "rew30": 0.0, "own30": 0.0, "carried30": 0.0,
                                         "seen": False})
                car = float(v[ix["cr"]] or 0.0) + float(v[ix["cs"]] or 0.0)
                rew = float(v[ix["rew"]] or 0.0)
                own = float(v[ix["pnl"]] or 0.0) - car
                o["rew30"] += rew
                o["own30"] += own
                o["carried30"] += car
                if d in week:
                    o["rew"] += rew
                    o["own"] += own
                    o["carried"] += car
                    o["seen"] = True
        for o in out.values():
            o["quoting"] = o["rew"] + o["own"]
            o["net"] = o["quoting"] + o["carried"]
            o["quoting30"] = o["rew30"] + o["own30"]
            o["net30"] = o["quoting30"] + o["carried30"]
            o["days30"] = len(month)
        return {f: o for f, o in out.items() if o.pop("seen")}
    except (KeyError, TypeError, ValueError, IndexError) as e:
        log(f"[WATCH] ! no family track record ({e!r})")
        return {}


def owner_of(series: str) -> Tuple[str, bool]:
    """(why the series is out of the IMM on purpose, whether another of
    Jack's bots trades it) -- ("", False) when nothing keeps it out: the
    bot's blocklist and its scan's exclusions, with the owner when known."""
    s = series or ""
    # the IMM's own low-temperature family (2026-10-23) quotes the KXLOWT
    # dailies while low_temp_trading.py stays paused, and its high-temperature
    # family the KXHIGH dailies' next day alongside high_temp_trading.py
    if getattr(imm, "lowt_series", None) and imm.lowt_series(s):
        return "", False
    if getattr(imm, "hight_series", None):
        imm.load_hight_fair()           # its membership is the fair file's series
        if imm.hight_series(s):
            return "", False
    # the monthly rain family claims every KXRAIN<CITY>M by name since
    # 2026-10-26 (Jack: "Enroll and prevent this issue in the future", after
    # six new cities were called "kept out on purpose" off the scan's KXRAIN
    # exclusion): a city still dark is a station or model gap, not an owner
    if getattr(imm, "rain_monthly_series", None) and imm.rain_monthly_series(s):
        return "", False
    # ... and so does the daily family every KXRAIND<CITY> (2026-10-30)
    if getattr(imm, "rain_daily_city_series", None) and imm.rain_daily_city_series(s):
        return "", False
    # ... and the weekend family every rain-day series (2026-10-31)
    if getattr(imm, "rain_day_series", None):
        imm.load_rain_wknd()            # its auto members are the fair file's
        if imm.rain_day_series(s):
            return "", False
    # a Politics member out as news-driven (POLITICS: NEWS-DRIVEN OUT,
    # 2026-11-28: Jack "remove easily adversely selectable markets /
    # news-driven from autoquoting in politics") is out on purpose
    if getattr(imm, "politics_news_out", None):
        imm.load_politics_news_out()
        ev = imm.politics_news_out(s)
        if ev and ev.get("until"):
            # an election headcount vote PAUSED on a news move (2026-11-30,
            # Jack: "build 3 hour pause"): back on its own at "until"
            return (f"paused as news-driven until {ev['until']} "
                    f"({ev.get('why') or ev.get('source')})", False)
        if ev:
            return (f"out of the Politics family as news-driven "
                    f"({ev.get('why') or ev.get('source')})", False)
    named = next((why for p, why in OWNER_PREFIXES if s.startswith(p)), "")
    # exact-series cuts ("KXLOLTEEMO-") too, via series_blocklisted (2026-11-01);
    # and the bot's own block on its family probe "<series>-X" (2026-12-04):
    # the name patterns (.*CPI.*, the headcount words), the event patterns,
    # the company-KPI and Carbon Arc cuts -- KXCPI was called QUOTE here while
    # its pattern kept it out (the QUOTE trials' dry run)
    blocked = getattr(imm, "series_blocklisted", None)
    probe = getattr(getattr(imm, "IncentiveMarketMaker", None), "_blocked", None)
    if (blocked(s) if blocked else
            any(s.startswith(p) for p in getattr(imm, "SERIES_BLOCKLIST_PREFIXES", ()))) \
            or (probe is not None and probe(f"{s}-X")):
        return named or "blocklisted in incentive_mm.py", bool(named)
    if any(s.startswith(p) for p in getattr(imm, "SCAN_EXCLUDE_PREFIXES", ())):
        return named or "the bot's scan leaves these out on purpose", bool(named)
    return "", False


def family_name(series: str, category: str = "") -> str:
    """The dashboard family the series would land in ('' = none known)."""
    try:
        fam = dash.family_of(series, category)[0] or ""
    except Exception:
        return ""
    return "" if fam == "Other" else fam


def _usd(v: float) -> str:
    return ("-$" if v < 0 else "+$") + f"{abs(v):,.0f}"


def _record(fam: str, r: dict) -> str:
    return (f"{fam}: {_usd(r['net'])} over the last {CALL_DAYS} days after rewards, "
            f"its quoting {_usd(r['quoting'])}" + _month(r))


def _month(r: dict) -> str:
    """"; 30 days +$X, its quoting +$Y" when the record has its month."""
    if r.get("quoting30") is None:
        return ""
    return (f"; {r.get('days30', CALL_LONG_DAYS)} days {_usd(r['net30'])}, its quoting "
            f"{_usd(r['quoting30'])}")


def month_says(r: dict) -> str:
    """What the last CALL_LONG_DAYS say about a losing week (the record's
    7-day quoting < 0): "pays" -- the month's quoting pays and the week's
    rewards still run at CALL_MONTH_REW_SHARE of its pace or more; "faded"
    -- it pays, but on rewards that have since fallen off; "agrees" -- it
    loses too, or there is no month on record."""
    q30 = r.get("quoting30")
    if q30 is None or q30 <= 0:
        return "agrees"
    pace7 = r["rew"] / CALL_DAYS
    pace30 = r.get("rew30", 0.0) / max(1, r.get("days30") or CALL_LONG_DAYS)
    return "pays" if pace7 >= CALL_MONTH_REW_SHARE * pace30 else "faded"


def custom_insider_word(title: str) -> Optional[str]:
    """The first _ONE_OFF_INSIDER_RE word in a custom series' title, or None.
    describe()'s " (Sports, custom)" tail is dropped first. Skipped there: the
    words that also name stat or title-only markets ("Highest Scoring
    Performance", "Blades of Fire") and a closing "next" ("win this
    tournament next?") -- 3 of the 419 custom titles the test hit on 10/25."""
    t = re.sub(r"\s*\([^()]*\)\s*$", "", title)
    for m in _ONE_OFF_INSIDER_RE.finditer(t):
        w = m.group(0).lower()
        if w.startswith("perform") or w in ("feature", "features", "fire"):
            continue
        if w == "next" and not t[m.end():].strip(" ?!.").strip():
            continue
        return m.group(0)
    return None


def info_risk_hold(series: str) -> Optional[dict]:
    """The info-risk gate's verdict holding `series` out of automatic
    admission (incentive_mm.info_risk_held), or None: open, kept by Jack, or
    listed by his hand (the gate never overrides a hand list)."""
    if imm.info_risk_hand_listed(series):
        return None
    return imm.info_risk_held(series)


def _listed_by_hand(tick: str) -> bool:
    """An event (or market) Jack listed by hand: a named event, or a market of
    it on a wave list. _allowed admits those before it asks the info-risk
    gate, so the gate does not take their alerts (2026-12-03)."""
    if imm.named_event_of(tick) is not None:
        return True
    pre = tick + "-"
    return any((k == tick or k.startswith(pre)) and imm.pvd_entry(k) is not None
               for k in list(imm.PVD_MARKETS))


def drop_info_risk_held(items: Dict[str, dict]) -> List[str]:
    """THE INFO-RISK GATE (incentive_mm, 2026-12-03): take every alert item of a
    series the gate holds out of `items` -- a held series pages nobody, it waits
    on Jack's Monday list (imm_info_risk.weekly_body); the keys taken. An event
    Jack listed by hand keeps its items: the bot quotes it whatever the gate says."""
    out = []
    for key in list(items):
        kind, _, tick = key.partition(":")
        series = tick if kind in ("new", "upcoming") else imm.series_of(tick)
        if kind not in ("new", "upcoming") and _listed_by_hand(tick):
            continue
        if info_risk_hold(series) is not None:
            items.pop(key)
            out.append(key)
    return out


# THE CRYPTO BOTS' OWN MARKETS (Jack 2027-01-02: "fix the IMM watch email too", after
# "IMM watch: 2 not quoted ~$21/day (KXBTCMINY, KXBTCMAXY) | DON'T QUOTE 2" on two
# ladders the yearly Bitcoin bot had 13 of 16 paying strikes quoted on). The IMM
# blocklists the crypto fleets' series (imm.CRYPTO_FLEET_SERIES) so as not to cross
# them, and the watch asked the IMM alone. Now a new paying series of theirs is read
# against the status file each crypto bot writes every cycle: every paying event is
# one a live bot is on (or its programs are still to start and a live bot runs the
# series: it rolls onto the next ladder by itself) = no item. A bot that is down, or
# not on the event, keeps the item, which says so. A series no crypto bot runs is as
# before. IMM_WATCH_CRYPTO_FLEET=0 = the IMM alone again.
CRYPTO_FLEET_CHECK = os.environ.get("IMM_WATCH_CRYPTO_FLEET", "1") == "1"
CRYPTO_FLEET_DIRS = ("crypto-touch", "crypto-annual", "crypto-updown")
CRYPTO_FLEET_STALE_MIN = 20.0      # an idle bot writes its status every 5-10 min


def _crypto_status(path: str) -> Optional[dict]:
    """One crypto bot's status file; None when it cannot be read (three tries: the
    bot replaces it every cycle)."""
    for i in range(3):
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else None
        except (OSError, ValueError):
            if i < 2:
                time.sleep(0.05)
    return None


def crypto_fleet_bots(now_ts: float, root: Optional[str] = None) -> List[dict]:
    """[{"bot", "series": set, "events": set, "live": bool, "age_min", "idle"}] of every
    crypto bot with a status file (`root`: the run-logs folder)."""
    root = root or os.path.dirname(os.path.abspath(imm.STATUS_DIR))
    out = []
    for d in CRYPTO_FLEET_DIRS:
        for path in sorted(glob.glob(os.path.join(root, d, "status_*.json"))):
            st = _crypto_status(path)
            if not st:
                continue
            events = {e.get("ticker") for e in st.get("events") or [] if isinstance(e, dict)}
            events = {e for e in events | {st.get("event")} if e}
            ser = st.get("series") or []
            series = {ser} if isinstance(ser, str) else set(ser)
            try:
                at = datetime.fromisoformat(str(st.get("updated_at")).replace("Z", "+00:00"))
                age = (now_ts - at.timestamp()) / 60.0
            except ValueError:
                age = float("inf")
            out.append({"bot": f"{d.split('-', 1)[1]} {st.get('market')}",
                        "series": series | {imm.series_of(e) for e in events}, "events": events,
                        "live": st.get("mode") == "LIVE" and age <= CRYPTO_FLEET_STALE_MIN,
                        "age_min": age, "idle": str(st.get("idle_reason") or "")})
    return out


def drop_crypto_fleet(items: Dict[str, dict], now_ts: float,
                      bots: Optional[List[dict]] = None) -> List[str]:
    """Take every new:<series> item a live crypto bot quotes out of `items`; the keys
    taken. One whose bot is down or not on the event stays, with `fleet_off` = why."""
    fleet = getattr(imm, "CRYPTO_FLEET_SERIES", frozenset())
    keys = [k for k in items if k.startswith("new:") and k[len("new:"):] in fleet]
    if not CRYPTO_FLEET_CHECK or not keys:
        return []
    bots = crypto_fleet_bots(now_ts) if bots is None else bots
    out = []
    for key in keys:
        it, series = items[key], key[len("new:"):]
        mine = [b for b in bots if series in b["series"]]
        if not mine:
            continue                            # no crypto bot runs it: as before
        live = [b for b in mine if b["live"]]
        on = set().union(*(b["events"] for b in live)) if live else set()
        paying = {event_key(t) for t in it.get("markets") or []}
        to_start = float(it.get("upcoming_start") or 0) > now_ts
        if live and (to_start or (paying and paying <= on)):
            items.pop(key)
            out.append(key)
        elif live:
            it["fleet_off"] = (f"the crypto {live[0]['bot']} bot runs this series but is not on "
                               f"{', '.join(sorted(paying - on)) or 'its paying event'}"
                               + (f" ({live[0]['idle']})" if live[0]["idle"] else ""))
        else:
            b = min(mine, key=lambda x: x["age_min"])
            it["fleet_off"] = (f"the crypto {b['bot']} bot quotes this series, and it is not running "
                               f"(last status {b['age_min']:,.0f} min ago)")
        if "fleet_off" in it:
            it["fix"] = "check that crypto bot; the IMM stays out of its markets"
    return out


# A YOUR CALL ITEM ENROLLED BEFORE MONDAY LEAVES THE LIST (Jack 2026-12-28, of
# "YOUR CALL 20": "why does mpox, tv cases, mx data centers not quote? I
# thought those shapes were enrolled"; "Build and land"). An item is parked
# when its family is first seen and stayed until the Monday list went, so the
# 12/28 list still asked about KXMPOXCOUNT, KXTBCOUNT, KXCYCLOCOUNT (named
# events since 12/22) and KXMXDATACENTERS (12/26). Read by EVENT: a named
# event enrolls that event alone, so a series stays listed while any event it
# was parked for is not enrolled.
def enrolled_since(series: str, entry: dict) -> bool:
    """Does the bot now take the parked YOUR CALL item `entry`: a registry wave
    lists the series, or every market it was parked for (entry["markets"]) is
    admitted, or is in an event Jack listed by hand -- which stays enrolled
    while a news move stands it down. A blocked one is not enrolled."""
    markets = entry.get("markets") or [f"{series}-X"]
    bot = imm.IncentiveMarketMaker
    if any(bot._blocked(t) for t in markets):
        return False
    return series in wave_listed_series() or all(
        _listed_by_hand(event_key(t)) or bot._allowed(t) for t in markets)


def open_calls(yc: Dict[str, dict]) -> Tuple[Dict[str, dict], List[str]]:
    """(the parked YOUR CALL items still Jack's to make, the series enrolled
    since). One that can't be checked stays on the list. One the info-risk gate
    holds since it was parked leaves it too (Jack 2026-12-28, KXSNAPELECTIONGRC:
    parked at 16:21Z, blocked that day): the same email lists what the gate
    holds, with how to keep one."""
    keep, enrolled = {}, []
    for s_, e in yc.items():
        if info_risk_hold(s_) is not None:
            log(f"[WATCH] YOUR CALL: {s_} is held by the info-risk gate since first seen, "
                f"left off the YOUR CALL list")
            continue
        try:
            done = enrolled_since(s_, e)
        except Exception as ex:                                 # noqa: BLE001
            log(f"[WATCH] ! {s_}: enrolled or not is unread ({ex!r}); kept as YOUR CALL")
            done = False
        if done:
            enrolled.append(s_)
        else:
            keep[s_] = e
    return keep, sorted(enrolled)


def info_risk_weekly(progs: Dict[str, dict], state: dict, dry: bool,
                     now_ts: Optional[float] = None) -> Optional[str]:
    """THE INFO-RISK GATE'S MONDAY LIST (2026-12-03): from 07:00 ET each Monday,
    once, one email of the series the gate holds -- new this week first, then
    the ones still paying -- with what their programs pay a day and how to keep
    one. The subject when it went (or would have, dry), else None."""
    if not imm_info_risk.weekly_due(state.get("info_risk_weekly_at"), now_ts):
        return None
    per_day = imm_info_risk.pools_per_day(progs)
    yc, enrolled = open_calls(state.get("your_calls") or {})
    if enrolled:
        log(f"[WATCH] YOUR CALL: {len(enrolled)} enrolled since first seen, left off the "
            f"Monday list: {', '.join(enrolled)}")
    html = None
    if imm.info_risk_gate_on():
        verdicts, keeps = imm_info_risk.load_verdicts(), imm_info_risk.load_keeps()
        subject, body = imm_info_risk.weekly_body(verdicts, keeps, per_day, now_ts)
        # the email's HTML part (Jack 2026-12-07: "format this email better");
        # a page that fails to build never holds the list back: text only
        try:
            html = imm_info_risk.weekly_html(verdicts, keeps, per_day, now_ts,
                                             extra_html=your_calls_html(yc, per_day) if yc else "")
        except Exception as e:                                  # noqa: BLE001
            log(f"[WATCH] ! info-risk Monday list HTML not built ({e!r}); sending the text")
            html = None
    else:
        # THE GATE IS OFF (IMM_INFO_RISK_GATE=0 here, or the switch file): nothing
        # is held, so the list says that, not "held" (landing review P1-5, 12/05)
        subject = "IMM info-risk gate: OFF, nothing held"
        body = (f"{subject}\n\nThe info-risk gate is off (IMM_INFO_RISK_GATE=0, or "
                f"{imm.INFO_RISK_OFF_NAME} in {imm.STATUS_DIR}): no series is held out of "
                f"automatic quoting. Delete the file to turn the gate back on.")
    # THE WEEK'S YOUR CALL ITEMS (P2, 2026-12-03: "What stays yours: YOUR CALL
    # items come to you as one weekly list"): parked by park_new_calls, less
    # the ones enrolled since (open_calls)
    if yc:
        subject += f"; YOUR CALL {len(yc)}"
        body += "\n\n" + your_calls_text(yc, per_day)
    log("[WATCH] info-risk Monday list:\n" + body)
    if not dry:
        if imm.Alerter("IMM-INFORISK", live=True).send_message(body, subject, html=html) is False:
            # no recipient took it: not stamped, so the next run sends it
            log("[WATCH] ! info-risk Monday list did not send; the next run tries again")
            return None
        state["info_risk_weekly_at"] = datetime.fromtimestamp(
            time.time() if now_ts is None else now_ts, timezone.utc).isoformat()
        state["your_calls"] = {}
    return subject


def your_calls_text(yc: Dict[str, dict], per_day: Dict[str, float]) -> str:
    """The Monday list's YOUR CALL section: each new family the watch would
    not call for you this week, biggest pool first."""
    lines = [f"YOUR CALL ({len(yc)}): new paying families the watch could not call for you "
             f"this week (they come here once a week instead of one email each). Tell "
             f"Claude \"enroll KXFOO\" or \"leave KXFOO out\".", ""]
    for s_ in sorted(yc, key=lambda x: (-per_day.get(x, 0.0), x)):
        e = yc[s_]
        pd = per_day.get(s_, 0.0)
        lines.append(f"- {s_}: {e.get('title') or ''} -- {e.get('why') or ''}"
                     + (f"; programs pay ${pd:,.0f}/day" if pd > 0
                        else "; no program running now"))
    return "\n".join(lines)


def your_calls_html(yc: Dict[str, dict], per_day: Dict[str, float]) -> str:
    """your_calls_text as a table, for the Monday list's HTML part."""
    import alert_html as ah
    rows = []
    for s_ in sorted(yc, key=lambda x: (-per_day.get(x, 0.0), x)):
        e, pd = yc[s_], per_day.get(s_, 0.0)
        rows.append([f"<b>{ah.money(pd)}</b>" if pd > 0 else ah.small("none now"), f"<b>{ah.esc(s_)}</b>",
                     ah.esc(e.get("title") or ""), ah.esc(e.get("why") or "")])
    return (ah.h("Your call: new paying families", len(yc), tone="blue")
            + ah.note(f"The watch could not call these for you this week (they come here once a week instead of "
                      f"one email each). Tell Claude {ah.code('enroll KXFOO')} or {ah.code('leave KXFOO out')}.")
            + ah.table(["Pools", "Series", "Market", "Why it is yours"], rows, right={0}, widths={0: "70px"}))


def quote_call(key: str, it: dict, track: Dict[str, dict]) -> Tuple[str, str]:
    """(call, why) for one alert item, from CALL_ORDER's calls; see above."""
    kind, _, tick = key.partition(":")
    series = tick if kind == "new" else imm.series_of(tick)
    if it.get("fleet_off"):                 # a crypto bot's own series, with no bot on it
        return ("FIX, THEN QUOTE", it["fleet_off"])
    owner, other_bot = owner_of(series)
    if owner:
        return ("DON'T QUOTE", f"{owner} -- quoting it would cross that bot (same-account "
                               f"self-trade prevention cancels its orders); these programs "
                               f"are that bot's to earn" if other_bot
                else f"{owner}: kept out on purpose")
    # THE INFO-RISK GATE (2026-12-03): one person or office decides it, when it
    # chooses -- held out of every automatic path; Jack's weekly list carries it
    held = info_risk_hold(series)
    if held is not None and (kind in ("new", "upcoming") or not _listed_by_hand(tick)):
        return ("DON'T QUOTE", f"the info-risk gate holds it ({held.get('kind')}: "
                               f"\"{held.get('word')}\"): one person or office decides it, "
                               f"when it chooses, so whoever decides knows first. It is on "
                               f"the Monday list; \"keep {series}\" quotes it anyway")
    total = it.get("est_total")
    if kind == "new" and total is not None and total < CALL_SKIP_TOTAL:
        return ("SKIP", f"worth ~${total:,.0f} over the rest of its program")
    cat = str(it.get("category") or "")
    fam = family_name(series, cat)
    rec = track.get(fam) if fam else None
    rec_txt = f" ({_record(fam, rec)})" if rec else ""
    if kind == "start" and series == imm.POWERSLAP_SERIES:
        return ("KEEP QUOTING", "a Power Slap match: quoted to midnight ET of match day "
                "until its card start is on file, then to 10 min before it" + rec_txt)
    if kind == "start":
        return ("KEEP QUOTING", "a mention event, quoted behind the live gates" + rec_txt)
    if kind == "upcoming":
        if it.get("researched"):
            return ("QUOTE ONCE DATED", "research could not date it before its programs "
                                        "start; quote it once a verified row is on file"
                    + rec_txt)
        return ("FIX, THEN QUOTE", "a rule would hold it dark from its programs' start"
                + rec_txt)
    if kind == "gap":
        if it.get("research") == "judgment" and ONE_PERSON_NOTE in str(it.get("fix") or ""):
            return ("DON'T QUOTE", "one person decides it (who runs, drops out, resigns, "
                                   "endorses...): insiders know first, so it is not quoted "
                                   "(ONE PERSON DECIDES, 2026-12-02)")
        if it.get("research") == "unsafe":
            return ("DON'T QUOTE", f"not a vote, and research judged it unsafe to quote for "
                                   f"now: its deciding news may come within "
                                   f"{NONVOTE_HORIZON_DAYS} days (research looks again "
                                   f"every {NONVOTE_UNSAFE_RETRY_H / 24:g} days)")
        g = gap_kind(it.get("what") or "")
        if g in ("election", "award"):
            return ("QUOTE ONCE DATED", f"{'elections' if g == 'election' else 'awards'} "
                                        f"quote only with a verified date row" + rec_txt)
        if g == "marathon":
            return ("QUOTE ONCE DATED", "a marathon event: quoted to 10 min before its "
                                        "field's start once research puts it on file" + rec_txt)
        return ("FIX, THEN QUOTE", "a config gap holds it dark" + rec_txt)
    if cat == "Mentions" or "MENTION" in series:
        return ("QUOTE WITH CARE", "a mention: quote it under the mention live gates, with "
                                   "its start time on file" + rec_txt)
    if cat == "Elections":
        # ONE PERSON DECIDES (Jack 2026-12-02, after KXRINERDROPOUT -- "Will Teddy
        # Riner drop out?" -- quoted as an election): the insider test the
        # one-offs below get, for a title that names no vote
        title = str(it.get("title") or "")
        w = imm_rows.one_person_word(title) if imm_rows.NONVOTE_ONE_PERSON else None
        if w and not _VOTE_RE.search(title):
            return ("DON'T QUOTE", f"filed under Elections, but one person decides it "
                                   f"(\"{w}\"): insiders know first (ONE PERSON DECIDES)")
        return ("QUOTE ONCE DATED", "an election: quote it once its election day is on "
                                    "file (verified date rows only)" + rec_txt)
    # THE POLITICS FAMILY (Jack 2026-11-06: "auto-enroll the ones that are
    # quotable / without pickoff risk into Politics family"): a Politics series
    # still not allowed is one the family's rule left out
    # (imm_earnings_overrides.politics_auto_why_not reads its rules; the
    # review line in the log says why). The title shows the common reasons.
    if cat == "Politics" and imm.POLITICS_AUTO and kind == "new":
        m = ieo._POLITICS_INSIDER_RE.search(str(it.get("title") or ""))
        if m:
            return ("DON'T QUOTE", f"the Politics family's rule left it out: decided by one "
                                   f"call, or known first by insiders (\"{m.group(0)}\")")
        return ("YOUR CALL", "the Politics family's rule left it out (no public legislative "
                             "process in its terms, a \"who\" strike, a live source or a "
                             "near close: the watch log's review line says which)")
    # ONE-OFFS (Jack 2026-10-22: "One-off news is ok if it's not easy to be
    # adversely selected against", refining 10/19's "Don't suggest quoting
    # one-off news events"). A vote, or what a named vote decides (10/09: who
    # is minister after it), is quoted once its day is on file. Otherwise the
    # call follows how the answer arrives (_ONE_OFF_INSIDER_RE / _PUBLIC_RE),
    # read off the title, so it is a first pass: the family record never makes
    # a one-off a QUOTE (the 10/19 calls had put FRANCEEMERGENCY and
    # TRUMPXIPUTIN on Politics & approval's record, which earns on scheduled,
    # recurring markets).
    if str(it.get("frequency") or "") == "one_off":
        title = str(it.get("title") or "")
        if (_VOTE_RE.search(title) or _POST_VOTE_RE.search(title)) \
                and not _NOT_VOTE_RE.search(title):
            return ("QUOTE ONCE DATED", "a one-off vote, or what a named vote decides: "
                                        "quote it once the vote's day is on file (your "
                                        "elections rule)")
        m = _ONE_OFF_INSIDER_RE.search(title)
        if m:
            return ("DON'T QUOTE", f"a one-off someone decides or announces "
                                   f"(\"{m.group(0)}\"): insiders know first")
        m = _ONE_OFF_PUBLIC_RE.search(title)
        if m:
            return ("QUOTE WITH CARE", f"a one-off that moves through a slow public "
                                       f"process (\"{m.group(0)}\"): hard to be picked "
                                       f"off; quote small")
        return ("YOUR CALL", "a one-off: quote it only if the answer can't reach "
                             "informed traders first")
    # CUSTOM series get the insider test too (Jack 2026-10-25: "Yes fix", after
    # KXNFLNEXTTEAM -- "Player Next Team (Sports, custom)", trades and signings
    # -- was called QUOTE on Sports & awards' record). Kalshi's "custom" label
    # also covers most recurring sports and stat markets, so only the insider
    # words apply here: without one the family record decides, as before.
    if str(it.get("frequency") or "") == "custom":
        w = custom_insider_word(str(it.get("title") or ""))
        if w:
            return ("DON'T QUOTE", f"someone decides or announces it (\"{w}\"): insiders "
                                   f"know first")
    if not rec:
        return ("YOUR CALL", "no track record: nothing like it trades yet"
                + (f" in {fam}" if fam else ""))
    week = (f"{fam}'s own quoting lost {_usd(rec['quoting'])[1:]} over the last "
            f"{CALL_DAYS} days (rewards {_usd(rec['rew'])} vs its fills {_usd(rec['own'])})")
    days30 = rec.get("days30", CALL_LONG_DAYS)
    if rec["quoting"] < 0:
        m = month_says(rec)
        if m == "pays":
            return ("QUOTE WITH CARE", f"{week}, but made {_usd(rec['quoting30'])} over "
                                       f"{days30} with its rewards at their pace: a bad week "
                                       f"in a paying month -- quote small")
        if m == "faded":
            return ("NOT YET", f"{week}; its {days30} days paid {_usd(rec['quoting30'])}, but "
                               f"on rewards since faded to {_usd(rec['rew'] / CALL_DAYS)}/day "
                               f"from {_usd(rec['rew30'] / max(1, days30))}/day")
        return ("NOT YET", week + (f" and {_usd(rec['quoting30'])[1:]} over {days30}"
                                   if rec.get("quoting30") is not None else ""))
    if rec["net"] < 0:
        return ("QUOTE WITH CARE", f"{fam}'s quoting pays ({_usd(rec['quoting'])}) but the "
                                   f"positions it held lost ({_usd(rec['carried'])}): quote "
                                   f"small and watch the inventory" + _month(rec))
    if rec.get("quoting30") is not None and rec["quoting30"] < 0:
        return ("QUOTE WITH CARE", f"{fam}'s quoting made {_usd(rec['quoting'])} over the "
                                   f"last {CALL_DAYS} days but lost "
                                   f"{_usd(rec['quoting30'])[1:]} over {days30}: a good week "
                                   f"in a losing month -- quote small")
    return ("QUOTE", f"it would join {_record(fam, rec)}")


def model_gap_call(g: dict, track: Dict[str, dict]) -> Tuple[str, str]:
    """(call, why) for a model-coverage gap: FAIL-CLOSED sits dark until the
    model has it; FAIL-OPEN is quoted now without the model's protection --
    unless the gap is idle (imm_model_coverage: a stale Carbon Arc file once
    every market is past its stop, Jack 2026-11-01), which wants the fix
    before new markets join. An ended feed (imm_model_coverage.CA_FEED_ENDED)
    is Jack's own call (2026-12-07: "Keep as is")."""
    if g.get("ended"):
        return ("KEEP AS IS", "Jack 2026-12-07 kept the family quoting without "
                              "Carbon Arc reads; nothing to do")
    if g.get("idle"):
        return ("FIX, THEN QUOTE", "nothing is quoted on it now; make the fix before "
                                   "new markets join, or they quote without the "
                                   "model's protection")
    mk = g.get("markets") or []
    fam = family_name(imm.series_of(mk[0])) if mk else ""
    rec = track.get(fam) if fam else None
    rec_txt = f" ({_record(fam, rec)})" if rec else ""
    if str(g.get("fail") or "").lower() == "closed":
        # a losing week the month makes up (month_says) does not hold it back
        if rec and rec["quoting"] < 0 and month_says(rec) != "pays":
            return ("NOT YET", f"it sits dark until modeled, and {fam}'s own quoting lost "
                               f"{_usd(rec['quoting'])[1:]} over the last {CALL_DAYS} days"
                               + _month(rec))
        return ("QUOTE ONCE MODELED", "it sits dark until the model has it: make the fix"
                + rec_txt)
    return ("QUOTE WITH CARE", "the bot quotes it now without the model's protection: "
                               "make the fix, or block it until then" + rec_txt)


# QUOTE TRIALS (P2 of the hand-intervention study, Jack 2026-12-03: "a QUOTE
# or QUOTE WITH CARE call that passes P1 is enrolled at x1. It gets its own
# loss budget and a 14-day readout in the morning email"; imm_quote_trials
# keeps the file, the score, the stop and the card). Every paying series no
# rule admits -- the alerted backlog too, not only a new one -- gets the call
# the alert would give it (quote_call, once a TRIAL_RECALL_H per series): a
# QUOTE, or a QUOTE WITH CARE outside the mention branch (mentions keep their
# own live gates), that the bot never quoted (imm_quote_trials.quoted_series:
# one it quoted and no rule admits now was taken out by a decision, which a
# trial does not undo), with the info-risk gate not holding it on a current
# read (trial_verdict), is enrolled --
# when the bot would quote it: its admission (trial_admits) and, on at least
# one paying market, the trial's realtime screens (imm.quote_trial_screen: a
# stand-down guard, no live feed over its resolution or on a categorical;
# trial_screen). At most
# TRIAL_MAX_ON trials are inside their 14-day read at once, so a burst of new
# families is trialled a few at a time, each on its own budget; a trial past
# its read keeps quoting and frees its slot. With no slot free nothing is
# called, and the biggest pools are asked first when one frees. The budget is
# checked every TRIAL_BUDGET_EVERY_H off the dashboard. A stopped trial is
# never re-enrolled by itself. IMM_QUOTE_TRIALS=0 (here or in the bot's
# launcher), or quote_trials_off.txt in STATUS_DIR: none.
TRIAL_RECALL_H = 24.0
TRIAL_BUDGET_EVERY_H = float(os.environ.get("IMM_QUOTE_TRIAL_BUDGET_EVERY_H", "2"))
TRIAL_MAX_ON = int(os.environ.get("IMM_QUOTE_TRIAL_MAX_ON", "10"))
# the budget reads only a dashboard built in the last TRIAL_DASH_MAX_AGE_H; a
# trial whose budget no run has checked for TRIAL_BUDGET_STALE_H pauses (out of
# the book, positions ride) until a check runs again (landing review 2026-12-04)
TRIAL_DASH_MAX_AGE_H = float(os.environ.get("IMM_QUOTE_TRIAL_DASH_MAX_AGE_H", "3"))
TRIAL_BUDGET_STALE_H = float(os.environ.get("IMM_QUOTE_TRIAL_BUDGET_STALE_H", "24"))
TRIAL_META_DAYS = 7.0
TRIAL_CALLS = ("QUOTE", "QUOTE WITH CARE")


def trial_item(client, series: str, verdicts: Dict[str, dict], state: dict,
               now_ts: float) -> dict:
    """{"title", "category", "frequency"} for the call: the info-risk
    verdict's title and shape when it has them, else Kalshi's /series record
    (cached TRIAL_META_DAYS in the watch state); {} when unread."""
    v = verdicts.get(series) or {}
    sh = v.get("shape") or {}
    if v.get("title") and sh:
        return {"title": str(v["title"]), "category": str(sh.get("category") or ""),
                "frequency": str(sh.get("frequency") or "")}
    cache = state.setdefault("trial_meta", {})
    c = cache.get(series)
    if c and now_ts - float(c.get("at") or 0) < TRIAL_META_DAYS * 86400:
        return {k: str(c.get(k) or "") for k in ("title", "category", "frequency")}
    se = ieo.series_meta(client, series)
    if not se:
        return {}
    c = {"title": str(se.get("title") or ""), "category": str(se.get("category") or ""),
         "frequency": str(se.get("frequency") or ""),
         "sources": imm.series_source_blobs(se), "at": now_ts}
    cache[series] = c
    return {k: c[k] for k in ("title", "category", "frequency")}


def trial_verdict(client, series: str, verdicts: Dict[str, dict], dry: bool,
                  now_ts: float) -> Optional[dict]:
    """The series' info-risk verdict as P1 reads it now: the one on file when
    it is current (imm_info_risk.due: read within the week, under today's
    rules), else read for this series with the sweep's own read (saved unless
    dry) and the gate set to it in this process. None when it cannot be read:
    the call waits for the next run. (12/04: the trials' dry run would have
    trialled three series P1 now holds, on verdicts read under the rules
    before.)"""
    v = verdicts.get(series)
    if imm_info_risk.due(v, now_ts):
        try:
            fresh, _held, _opened = imm_info_risk.run_sweep(client, series=[series], dry=dry,
                                                            log=log)
        except Exception as e:                       # noqa: BLE001
            log(f"[WATCH] ! info-risk read failed for {series} ({e!r})")
            return None
        v = fresh.get(series)
        if imm_info_risk.due(v, now_ts):
            return None
        verdicts[series] = v
        if v.get("verdict") == imm_info_risk.HOLD:
            imm.INFO_RISK_HELD[series] = v
        else:
            imm.INFO_RISK_HELD.pop(series, None)
    return v


def trial_sources(client, series: str, state: dict, now_ts: float) -> Optional[List[str]]:
    """The series' settlement sources as the open scan reads them
    (imm.series_source_blobs of Kalshi's /series record), cached
    TRIAL_META_DAYS with the call's meta in the watch state; None when
    unread."""
    cache = state.setdefault("trial_meta", {})
    c = cache.get(series) or {}
    if isinstance(c.get("sources"), list) and \
            now_ts - float(c.get("at") or 0) < TRIAL_META_DAYS * 86400:
        return list(c["sources"])
    se = ieo.series_meta(client, series)
    if not se:
        return None
    cache[series] = {"title": str(se.get("title") or ""),
                     "category": str(se.get("category") or ""),
                     "frequency": str(se.get("frequency") or ""),
                     "sources": imm.series_source_blobs(se), "at": now_ts}
    return list(cache[series]["sources"])


def trial_screen(client, series: str, entry: dict, programs: Dict[str, dict], bot,
                 now: datetime) -> Tuple[int, Counter]:
    """(how many of the series' open paying markets the bot's trial screens
    leave quotable, the reasons for the rest): each market built as the
    refresh builds it (imm_quote_gaps.build_meta, cutoff resolution
    included) and read by the bot's own imm.quote_trial_screen with `entry`.
    `programs`: the bot's fetch_programs()."""
    ms = (client.get("/markets", params={"series_ticker": series, "status": "open",
                                         "limit": 1000}) or {}).get("markets") or []
    ok, why = 0, Counter()
    with as_trial(series, entry):
        for m in ms:
            t = str(m.get("ticker") or "")
            info = programs.get(t)
            if info is None:
                continue                     # not paying
            try:
                r = imm.quote_trial_screen(imm_quote_gaps.build_meta(bot, t, info, m, now),
                                           entry)
            except Exception as e:           # noqa: BLE001
                r = f"unread ({type(e).__name__})"
            if r:
                why[r] += 1
            else:
                ok += 1
    return ok, why


@contextmanager
def as_trial(series: str, entry: Optional[dict] = None):
    """`series` a QUOTE trial member (with `entry`) while the block runs, as
    the bot will hold it once the file names it; then put back as it was,
    the guard set the bot's reads may have given it included."""
    had, old = series in imm.QUOTE_TRIAL_SERIES, imm.QUOTE_TRIAL_SERIES.get(series)
    had_ov, old_ov = series in imm.SERIES_OVERRIDES, imm.SERIES_OVERRIDES.get(series)
    was_unchecked = series in imm.QUOTE_TRIAL_UNCHECKED
    imm.QUOTE_TRIAL_SERIES[series] = dict(entry or {"state": "on"})
    imm.QUOTE_TRIAL_UNCHECKED.discard(series)          # a new trial: checked at its start
    try:
        yield
    finally:
        if was_unchecked:
            imm.QUOTE_TRIAL_UNCHECKED.add(series)
        if had:
            imm.QUOTE_TRIAL_SERIES[series] = old
        else:
            imm.QUOTE_TRIAL_SERIES.pop(series, None)
        if had_ov:
            imm.SERIES_OVERRIDES[series] = old_ov
        else:
            imm.SERIES_OVERRIDES.pop(series, None)


def trial_admits(series: str, sample: str) -> bool:
    """Would the bot quote `series` as a QUOTE trial: `sample`, one of its
    paying markets, admitted with the series a member -- whatever comes
    before the admission rows (the blocklist and its patterns, a named
    event's stand-down, a headcount pause, the info-risk gate) still says
    no. Read in place, then put back."""
    if not sample:
        return False
    with as_trial(series):
        return bool(imm.IncentiveMarketMaker._allowed(sample))


def _trial_dash_stale(D, now_ts: float) -> Optional[str]:
    """Why the dashboard can't check a trial budget (none, or over
    TRIAL_DASH_MAX_AGE_H old), else None."""
    if not isinstance(D, dict):
        return "no dashboard"
    try:
        age_h = (now_ts - float(D.get("generated") or 0)) / 3600.0
    except (TypeError, ValueError):
        return "the dashboard has no time it was made"
    return f"the dashboard is {age_h:,.1f}h old" if age_h > TRIAL_DASH_MAX_AGE_H else None


def trial_pass(client, not_allowed: Dict[str, float], state: dict, dry: bool,
               dash_get, now_ts: Optional[float] = None,
               progs: Optional[Dict[str, dict]] = None,
               make_bot=None, budget_only: bool = False) -> Tuple[set, List[str]]:
    """THE QUOTE TRIALS' pass (see above): (the series on trial now, notes for
    the log). `dash_get()` returns the dashboard's data object (or None);
    `progs` the active programs (market ticker -> program row); `make_bot(c)`
    an offline bot (default: a new one), for the trial screens. The biggest
    pools are asked first. `budget_only`: the budgets and the pause, no call
    (a run whose audit failed)."""
    # off: IMM_QUOTE_TRIALS=0 here or in the bot's launcher, or the OFF FILE
    if qtr.trials_off(imm.STATUS_DIR) is not None or not imm.quote_trials_on():
        return set(), []
    now_ts = time.time() if now_ts is None else now_ts
    now = datetime.fromtimestamp(now_ts, timezone.utc)
    trials = qtr.load_checked(imm.STATUS_DIR)
    if trials is None:
        # there but unreadable: change nothing -- a save would write this run's
        # entries over every trial's record; the bot keeps its last good members
        # (landing review 2026-12-04)
        return set(), [f"! QUOTE trials: {qtr.path(imm.STATUS_DIR)} will not read -- no "
                       f"budget checked, no trial started or saved; fix the file"]
    notes: List[str] = []
    changed = False
    # the last check: this state's, or the file's when later (a lost state)
    last_check = max(float(state.get("trial_budget_at") or 0),
                     qtr.checked_at(imm.STATUS_DIR))
    checked_now: Optional[float] = None
    if any(e.get("state") in ("on", "paused") for e in trials.values()) and \
            now_ts - last_check >= TRIAL_BUDGET_EVERY_H * 3600:
        D = dash_get()
        stale = _trial_dash_stale(D, now_ts)
        if stale:
            notes.append(f"! QUOTE trials: {stale}, the budgets are not checked this run")
        else:
            try:
                for s_, e in trials.items():
                    if e.get("state") == "paused":
                        e["state"] = "on"        # checked again: back on its budget
                        e.pop("paused_why", None)
                        notes.append(f"QUOTE trial resumed {s_}: its budget is checked again")
                for s_ in qtr.budget_stops(D, trials, now):
                    notes.append(f"QUOTE trial stopped {s_}: {trials[s_]['stopped_why']}")
                changed = True                   # the ledgers, and any stop
                checked_now = now_ts             # into state once saved (below)
            except Exception as e_:              # noqa: BLE001
                # not checked: the pause below still runs on the last check
                # (r3 2026-12-05: a raise here skipped it, and the trials
                # quoted unchecked with no end)
                notes.append(f"! QUOTE trials: the budget check failed ({e_!r}); not checked "
                             f"this run")
    # UNCHECKED, NOT QUOTED (landing review 2026-12-04): no budget check for
    # TRIAL_BUDGET_STALE_H (no fresh dashboard, failed runs) pauses a trial
    # (the bot holds it out by itself on the same rule: QUOTE_TRIAL_UNCHECKED_MAX_H)
    ref_check = last_check if checked_now is None else checked_now
    for s_, e in trials.items():
        if e.get("state") != "on":
            continue
        ref = max(ref_check, qtr.since_ts(e))
        if now_ts - ref > TRIAL_BUDGET_STALE_H * 3600:
            e["state"] = "paused"
            e["paused_why"] = (f"its budget unchecked for {TRIAL_BUDGET_STALE_H:g}h "
                               f"(no fresh dashboard)")
            notes.append(f"! QUOTE trial paused {s_}: {e['paused_why']}")
            changed = True
    calls = state.setdefault("trial_calls", {})
    due = [] if budget_only else [
        s_ for s_ in sorted(not_allowed, key=lambda x: (-float(not_allowed[x] or 0), x))
        if s_ not in trials
        and now_ts - float((calls.get(s_) or {}).get("at") or 0) >= TRIAL_RECALL_H * 3600]
    running = sum(1 for e in trials.values() if qtr.in_read(e, now))
    room = TRIAL_MAX_ON - running
    if due and room <= 0:
        notes.append(f"QUOTE trials: {running} inside their {qtr.READ_DAYS}-day read (max "
                     f"{TRIAL_MAX_ON}); {len(due)} series wait to be called")
        due = []
    track: Dict[str, dict] = {}
    verdicts: Dict[str, dict] = {}
    quoted: Dict[str, str] = {}
    if due:
        D = dash_get()
        stale = _trial_dash_stale(D, now_ts)
        if stale:
            # no new trial while no budget can be checked (r3 2026-12-05: new
            # calls went ahead on a stale dashboard)
            notes.append(f"! QUOTE trials: {stale}, no calls this run")
            due = []
        else:
            track = family_track(D)
            quoted = qtr.quoted_series(D)
            verdicts = imm_info_risk.load_verdicts()
    paying: Dict[str, List[str]] = {}
    for t in sorted(progs or {}):
        paying.setdefault(imm.series_of(t), []).append(t)
    box: Dict[str, object] = {}

    def screen_bot():
        if "bot" not in box:
            box["bot"] = make_bot(client) if make_bot else imm.IncentiveMarketMaker(
                client, live=False)
            box["programs"] = box["bot"].fetch_programs() or {}
        return box["bot"], box["programs"]
    for s_ in due:
        if room <= 0:
            notes.append(f"QUOTE trials: {TRIAL_MAX_ON} inside their read; the rest wait")
            break
        it = trial_item(client, s_, verdicts, state, now_ts)
        if not it:
            continue                         # unread: asked again next run
        if it["category"] == "Mentions" or "MENTION" in s_:
            call, why = "MENTION", "a mention: its own live gates, never a trial"
        elif info_risk_hold(s_) is not None:
            call, why = "DON'T QUOTE", "the info-risk gate holds it"
        else:
            call, why = quote_call(f"new:{s_}", dict(it), track)
            if call in TRIAL_CALLS and s_ in quoted:
                call, why = "OUT", qtr.quoted_why(quoted[s_])
                notes.append(f"QUOTE trial not started {s_}: {why}")
            elif call in TRIAL_CALLS:
                # a trial passes P1 on its CURRENT read: read now when the one
                # on file is not (trial_verdict)
                if trial_verdict(client, s_, verdicts, dry, now_ts) is None:
                    continue                 # P1 could not read it: asked again next run
                if info_risk_hold(s_) is not None:
                    call, why = "DON'T QUOTE", "the info-risk gate holds it (read now)"
        if call in TRIAL_CALLS and not trial_admits(s_, (paying.get(s_) or [""])[0]):
            call, why = "OUT", "the bot would not quote it as a trial (a block or a pause)"
        if call in TRIAL_CALLS:
            # on another family's guard set a trial would take that family's
            # size and skip the trial's screens (landing review 2026-12-04)
            _gc = imm.trial_guard_conflict(s_)
            if _gc:
                call, why = "OUT", (f"another guard set would take it ({_gc}): that "
                                    f"family's size, none of the trial's screens")
                notes.append(f"QUOTE trial not started {s_}: {why}")
        entry = {}
        if call in TRIAL_CALLS:
            src = trial_sources(client, s_, state, now_ts)
            if src is None:
                continue                     # unread: asked again next run
            entry = {"call": call, "why": why, "title": it["title"],
                     "category": it["category"], "since": now.isoformat(timespec="seconds"),
                     "budget": qtr.LOSS_USD, "sources": src, "state": "on"}
            try:
                bot, programs = screen_bot()
                n_ok, whys = trial_screen(client, s_, entry, programs, bot, now)
            except Exception as e:           # noqa: BLE001
                notes.append(f"! QUOTE trial screen failed for {s_} ({e!r}); asked again "
                             f"next run")
                continue
            if not n_ok:
                call, why = "OUT", ("none of its paying markets passes the trial's realtime "
                                    "screens (" + (", ".join(f"{n} {r}" for r, n in
                                                             whys.most_common())
                                                   or "no open paying market") + ")")
                notes.append(f"QUOTE trial not started {s_}: {why}")
        calls[s_] = {"call": call, "at": now_ts}
        if call not in TRIAL_CALLS:
            continue
        trials[s_] = entry
        room -= 1
        changed = True
        notes.append(f"QUOTE trial on {s_} ({it['title']}) [{call}: {why}]")
    if not budget_only:                      # (no audit: no list to prune against)
        for s_ in [x for x in calls if x not in not_allowed and x not in trials]:
            calls.pop(s_, None)              # a rule admits it now, or it stopped paying
        meta_cache = state.get("trial_meta") or {}
        for s_ in [x for x in meta_cache if x not in not_allowed]:
            meta_cache.pop(s_, None)
    if changed and not dry:
        # the check goes on file with the trials (the bot reads it there), and
        # into state only once saved: a check that never reached the file
        # checked nothing the bot can see (r4 2026-12-05)
        qtr.save(imm.STATUS_DIR, trials, checked=checked_now or last_check or None)
        if checked_now is not None:
            state["trial_budget_at"] = checked_now
        imm.load_quote_trials()
    return {x for x, e in trials.items() if e.get("state") == "on"}, notes


def park_new_calls(due: List[Tuple[str, dict, float]], on_trial: set,
                   track: Dict[str, dict], state: dict, calls_ok: bool = True,
                   now_ts: Optional[float] = None) -> Tuple[List[Tuple[str, dict, float]],
                                                            List[str]]:
    """What leaves the alert email (P2, 2026-12-03): a new family on a QUOTE
    trial (its card is in the 7am email), and one whose call is YOUR CALL
    ("YOUR CALL items come to you as one weekly list": state["your_calls"],
    sent with the Monday list) -- except a weather series, sent on first
    sight whatever its call (Jack 2026-10-31). Without the family records
    (calls_ok False: no dashboard) nothing is parked as YOUR CALL: that call
    would only mean "no record read". (the items to email, notes)."""
    keep, notes = [], []
    yc = state.setdefault("your_calls", {})
    at = datetime.fromtimestamp(time.time() if now_ts is None else now_ts,
                                timezone.utc).isoformat(timespec="seconds")
    for key, it, dark in due:
        if not key.startswith("new:"):
            keep.append((key, it, dark))
            continue
        s_ = key[4:]
        if s_ in on_trial:
            notes.append(f"{s_}: on a QUOTE trial, not emailed (its card is in the 7am email)")
            continue
        call, why = quote_call(key, it, track)
        if calls_ok and call == "YOUR CALL" and not it.get("always"):
            yc[s_] = {"title": it.get("title") or "", "why": why, "est": it.get("est"),
                      "at": at, "markets": it.get("markets") or []}
            notes.append(f"{s_}: YOUR CALL, left to the Monday list ({why})")
            continue
        keep.append((key, it, dark))
    return keep, notes


def _now_line(key: str, label: str, st: Optional[dict], dark_s: float,
              it: Optional[dict] = None) -> str:
    """The item's "Now:" line: what the bot is doing, in plain words, then
    what it needs (Jack 2026-10-22: "clean up the dark emails to make it more
    clear and succinct" -- one line, not a separate Needs line)."""
    hours = f"{dark_s / 60:.0f}h" if dark_s >= 90 else f"{dark_s:.0f} min"
    need = "; needs " + _needs_line(key, it) if it is not None else ""
    if it is not None and it.get("upcoming_start"):
        # an upcoming program: nothing is quoted yet (UPCOMING ALERTS)
        verb = "would start dark" if key.startswith("upcoming:") else "not allowed"
        return f"programs start {_fmt_et(it['upcoming_start'])}, {verb}" + need
    if label.startswith("QUOTED") and st is not None:
        txt = f"quoted on {st['q']} of {st['n']} markets"
        if st.get("cutoff"):
            txt += f" until {_fmt_et(st['cutoff'])}"
        return txt + (" (live gates)" if key.startswith("start:") else "") + need
    if label.startswith("QUOTE STATE"):
        return "unknown (the dashboard did not load)" + need
    if st is None:
        return f"not quoted for {hours}" + need
    why = st["dec"].most_common(1)[0][0].replace("_", " ") if st["dec"] else ""
    return (f"not quoted for {hours}, 0 of {st['n']} markets"
            + (f" (bot: {why})" if why else "") + need)


def _needs_line(key: str, it: dict) -> str:
    """What the item is missing, with the gap's own reason."""
    need = missing_of(key, it).replace(" (a new family: your call)", " (a new family)")
    msg = str(it.get("what") or "").partition(": ")[2]
    if key.startswith("gap:") and msg and msg not in need:
        need += f" ({msg})"
    if key.startswith("start:"):
        need += " (then it stops 10 min before the event)"
    return need


def _worth_line(it: dict) -> str:
    """The item's "Worth:" line: $/day, and what is left of its program."""
    evs = it.get("est_events") or []
    worth = f"~${it['est']:,.2f}/day"
    if evs and it.get("est_total") is not None:
        left = max(e[3] for e in evs)
        worth += (f"; ~${it['est_total']:,.2f} over the {left:.1f} days left "
                  f"(ends {_fmt_end(max(e[5] for e in evs))})")
    if not it.get("est_src") or str(it.get("est_src")).startswith("pool proxy"):
        worth += " (rough: no book read)"
    return worth


def alert_body(due: List[Tuple[str, dict, float]],
               qs: Optional[Dict[str, dict]] = None,
               track: Optional[Dict[str, dict]] = None) -> Tuple[str, str]:
    """(subject, body). With `track` (family_track's map; {} = none read)
    every item also gets a quote-or-not call and the subject a tally.

    Easier to read (Jack 2026-10-22: "Improve IMM watch email so it's way
    easier to read", and remove the two legend paragraphs): each item is its
    ticker and what it is, then one short labeled line each for the call, what
    the bot is doing now, what it needs, what it is worth and the fix."""
    labels = {key: quote_label(key, qs) for key, _, _ in due}
    calls = ({key: quote_call(key, it, track) for key, it, _ in due}
             if track is not None else {})
    quoted = [it for key, it, _ in due if labels[key][0].startswith("QUOTED")]
    unknown = [it for key, it, _ in due if labels[key][0].startswith("QUOTE STATE")]
    dark = [it for key, it, _ in due if labels[key][0].startswith("NOT QUOTED")]
    upcoming = [it for key, it, _ in due if labels[key][0] == "UPCOMING"]
    parts = []
    if upcoming:
        parts.append(f"{len(upcoming)} would start dark "
                     f"~${sum(i['est'] for i in upcoming):,.0f}/day")
    if dark:
        parts.append(f"{len(dark)} not quoted ~${sum(i['est'] for i in dark):,.0f}/day")
    if quoted:
        parts.append(f"{len(quoted)} missing a start or date "
                     f"~${sum(i['est'] for i in quoted):,.0f}/day")
    if unknown:
        parts.append(f"{len(unknown)} state unknown "
                     f"~${sum(i['est'] for i in unknown):,.0f}/day")
    # the calls to act on first (QUOTE ... DON'T QUOTE), the biggest first within one
    rank = {c: i for i, c in enumerate(CALL_ORDER)}
    order = sorted(due, key=lambda d: (rank.get((calls.get(d[0]) or ("",))[0], 0), -d[1]["est"]))
    # the subject names the series, in the body's order (Jack 2026-12-09: "go
    # through my email alerts and find any that arent formatted clearly and fix
    # it" -- 17 "IMM watch: 1 not quoted ~$6/day | DON'T QUOTE 1" in 3 days, each
    # unnamed until opened)
    ticks = [key.partition(":")[2] for key, _, _ in order]
    subject = ("IMM watch: " + ", ".join(parts)
               + f" ({', '.join(ticks[:3])}"
               + (f" +{len(ticks) - 3} more" if len(ticks) > 3 else "") + ")")
    if calls:
        n = Counter(c for c, _ in calls.values())
        subject += " | " + ", ".join(f"{c} {n[c]}" for c in CALL_ORDER if n[c])
    lines = []
    for key, it, dark_s in order:
        tick = key.partition(":")[2]
        label, st = labels[key]
        lines.append(tick + (f": {it['title']}" if it.get("title") else ""))
        if key in calls:
            lines.append(f"  Call:   {calls[key][0]}: {calls[key][1]}")
        lines.append(f"  Now:    {_now_line(key, label, st, dark_s, it)}")
        lines.append(f"  Worth:  {_worth_line(it)}")
        evs = it.get("est_events") or []
        if len(evs) > 1:
            per = "; ".join(f"{e[0]} ~${e[1]:,.2f}/day (~${e[2]:,.2f} left)"
                            for e in evs[:4])
            lines.append(f"  Events: {per}" + (f"; +{len(evs) - 4} more" if len(evs) > 4 else ""))
        lines.append(f"  Fix:    {_fix_line(it['fix'], (calls.get(key) or ('',))[0])}")
        lines.append("")
    return subject, "\n".join(lines).rstrip() + "\n"


def _fix_line(fix: str, call: str) -> str:
    """The item's fix, unless the watch's own call is DON'T QUOTE and the fix
    asks for one: then nothing is needed (2026-12-09: KXALANIPOS, blocklisted
    on purpose, read "Call: DON'T QUOTE ... kept out on purpose" over "Fix:
    your call: enroll the family, or leave it out", on 12/05 and again 12/09)."""
    if call != "DON'T QUOTE" or not fix.startswith("your call"):
        return fix
    if fix == "your call":
        return "none needed (the call is DON'T QUOTE)"
    if not fix.startswith("your call: "):
        return fix
    rest = fix[len("your call: "):]
    rest = rest[:-len(", or leave it out")] if rest.endswith(", or leave it out") else rest
    return f"none needed (the call is DON'T QUOTE); to quote it anyway: {rest}"

# REAL ESTIMATES (Jack 2026-10-09, of the dark email's "$41/day" for five
# Israeli minister events -- 102 markets paying $40 each per 2-day program,
# which the bot projected at <= ~$0.53/day a market: "in the dark email, try
# to apply what the actual rewards would be not just a 2% proxy"). Each
# paying item the alert pass sees gets the bot's own estimate: an offline,
# log-only IncentiveMarketMaker (the imm_quote_gaps path) builds each market's
# meta, clears the cutoff (the "if fixed" view: a gap's cutoff is the
# fail-closed sentinel) and runs _estimate_candidate_yield on the live book;
# the item's est is the sum of floor_dollars_per_day -- the forward $/day the
# bot projects over its size schedule (hour / quiet / Saturday multipliers),
# its admission figure -- with NO $1 floor ("dont need to apply the $1 per
# market floor"). Cached per item for EST_CACHE_HOURS, at most EST_MAX_BOOKS
# book reads a run (highest pool first); an unread market keeps the proxy and
# the label says how many. Research still ranks on the pool proxy (it runs
# before any book is read).
EST_MAX_BOOKS = int(os.environ.get("IMM_WATCH_EST_MAX_BOOKS", "200"))
EST_CACHE_HOURS = float(os.environ.get("IMM_WATCH_EST_CACHE_H", "2"))


def _estimator(client):
    """An offline bot for the estimator: never live, alerts log only."""
    bot = imm.IncentiveMarketMaker(client, live=False)
    bot.alerter.enabled = False
    return bot


def _item_markets(key: str, progs: Dict[str, dict]) -> List[str]:
    """The paying market tickers behind an alert item."""
    kind, _, name = key.partition(":")
    if kind == "new":
        return sorted(t for t in progs if imm.series_of(t) == name)
    return sorted(t for t in progs if event_key(t) == name)


def _program_days(p: dict, now: datetime) -> Tuple[float, float, str]:
    """(days left, program length in days, end ISO) of a raw program."""
    start = imm.parse_iso_utc(p.get("start_date", ""))
    end = imm.parse_iso_utc(p.get("end_date", ""))
    if end is None:
        return 1.0, 1.0, ""
    left = max((end - now).total_seconds() / 86400.0, 0.0)
    length = max((end - start).total_seconds() / 86400.0, left) if start else left
    return left, length, end.isoformat()


def real_estimates(client, items: Dict[str, dict], progs: Dict[str, dict],
                   state: dict, now_ts: float, max_books: int = None,
                   make_bot=None) -> List[str]:
    """Replace the pool-proxy est of each paying, un-held item with the bot's
    own estimate (see REAL ESTIMATES), and add what it is worth over the rest
    of its program, per event (Jack 2026-10-09: "it should also show $ per
    event (for the whole duration)"): each market's $/day times the days it
    can still accrue -- the bot's own _quotable_days, to the program end or
    the market's close -- the same total its $1-floor test reads. Sets
    est, est_src, est_total and est_events ([event, $/day, $ total, days
    left, program days, end ISO], largest total first). Mutates items;
    caches in state["est_cache"]; returns log lines."""
    max_books = EST_MAX_BOOKS if max_books is None else max_books
    make_bot = make_bot or _estimator
    cache = {k: v for k, v in (state.get("est_cache") or {}).items() if k in items}
    notes: List[str] = []
    bot = programs = None
    details: Dict[str, dict] = {}
    books = 0
    now = datetime.fromtimestamp(now_ts, timezone.utc)
    for key, it in sorted(items.items(), key=lambda kv: -kv[1]["est"]):
        markets = _item_markets(key, progs)
        if it.get("hold") or not markets:
            continue
        c = cache.get(key)
        if c and now_ts - float(c.get("at") or 0) < EST_CACHE_HOURS * 3600 \
                and int(c.get("n") or 0) == len(markets) and "total" in c:
            it.update(est=c["est"], est_src=c["src"], est_total=c["total"],
                      est_events=c["events"])
            continue
        if bot is None:
            bot = make_bot(client)
            programs = bot.fetch_programs() or {}
        rate, best, read, proxied = 0.0, 0.0, 0, 0
        evs: Dict[str, dict] = {}
        for t in sorted(markets, key=lambda t: -ifa._dollars_per_day(progs[t])):
            left, length, end = _program_days(progs[t], now)
            v = ifa._dollars_per_day(progs[t]) * GAP_CAPTURE     # the fallback
            days, ok = left, False
            info = programs.get(t)
            ev = event_key(t)
            if info is not None and books < max_books:
                if ev not in details:
                    try:
                        ms = (client.get("/markets", params={"event_ticker": ev,
                                                             "limit": 1000})
                              or {}).get("markets") or []
                    except Exception:
                        ms = []
                    details[ev] = {m.get("ticker"): m for m in ms}
                m = details[ev].get(t)
                if m is not None:
                    books += 1
                    try:
                        meta = imm_quote_gaps.build_meta(bot, t, info, m, now)
                        meta.cutoff = None            # the "if fixed" view
                        ok = bot._estimate_candidate_yield(meta, [])
                    except Exception as e:
                        notes.append(f"estimate {t} failed: {e!r}")
                        ok = False
                    if ok:
                        v = float(meta.floor_dollars_per_day or 0.0)
                        days = imm._quotable_days(meta, now)
            if ok:
                read, best = read + 1, max(best, v)
            else:
                proxied += 1
            rate += v
            e = evs.setdefault(ev, {"rate": 0.0, "total": 0.0, "left": 0.0,
                                    "length": 0.0, "end": ""})
            e["rate"] += v
            e["total"] += v * days
            e["left"] = max(e["left"], days)
            e["length"] = max(e["length"], length)
            e["end"] = max(e["end"], end)
        src = (f"bot estimate, {read} market{'s' if read != 1 else ''}"
               + (f", best ${best:,.2f}/day" if read > 1 else "")
               + (f"; {proxied} at pool proxy" if proxied else ""))
        if not read:
            src = "pool proxy"
        it["est"], it["est_src"] = round(rate, 2), src
        it["est_total"] = round(sum(e["total"] for e in evs.values()), 2)
        it["est_events"] = sorted(
            ([ev, round(e["rate"], 2), round(e["total"], 2), round(e["left"], 2),
              round(e["length"], 2), e["end"]] for ev, e in evs.items()),
            key=lambda r: -r[2])
        cache[key] = {"at": now_ts, "n": len(markets), "est": it["est"], "src": src,
                      "total": it["est_total"], "events": it["est_events"]}
        notes.append(f"est {key}: ${it['est']:,.2f}/day, ${it['est_total']:,.2f} "
                     f"over the rest of its program ({src})")
    state["est_cache"] = cache
    return notes


# RESEARCH ON ARRIVAL (Jack 2026-10-07: "instead of separate gap-fixer
# routine, why not just research when a new series enrolls?" -> "yes switch").
# Each run collects what only research can fix -- an election-family event
# with no verified voting day, an awards event with no hand row, a broadcast
# mention event none of the automatic resolvers (WH schedule, RNC events,
# TVmaze) can place -- and hands the due ones to ONE headless Claude Code run
# (`claude -p --restricted`) with a fixed tool allowlist: imm_rows.py (add /
# lookup), imm_earnings_overrides.py --set, web search and fetch. Anything
# else is denied, not prompted (the imm-gap-fixer routine's first run sat on
# its first command's prompt), so a run cannot stall or touch the bot.
# A target is researched on first sight, then again RESEARCH_BACKOFF_H after
# each unresolved attempt (answers are often not published yet: a rally page,
# the WH schedule a day ahead), at most RESEARCH_MAX_ATTEMPTS times; a
# judgment call (a new family, no such market) is not retried, and a market
# no vote decides whose news is near ("unsafe", below) is asked again every
# NONVOTE_UNSAFE_RETRY_H.
RESEARCH_ENABLE = os.environ.get("IMM_WATCH_RESEARCH", "1") == "1"
RESEARCH_MAX_TARGETS = int(os.environ.get("IMM_WATCH_RESEARCH_MAX", "8"))
RESEARCH_TIMEOUT_SECS = int(os.environ.get("IMM_WATCH_RESEARCH_TIMEOUT", "720"))
RESEARCH_BUDGET_USD = float(os.environ.get("IMM_WATCH_RESEARCH_BUDGET_USD", "3"))
RESEARCH_BACKOFF_H = (2.0, 4.0, 8.0)        # after attempt 1, 2, 3+
# a run that returned no result for a target (no RESULT_JSON entry, and no
# row landed) is a failed run, not "not published yet": retry sooner
RESEARCH_ERROR_RETRY_H = float(os.environ.get("IMM_WATCH_RESEARCH_ERROR_RETRY_H", "0.5"))
RESEARCH_MAX_ATTEMPTS = int(os.environ.get("IMM_WATCH_RESEARCH_ATTEMPTS", "6"))
# TERM-END RE-CHECKS (Jack 2026-10-28: "date it to term end as a rule"). A
# term-end row -- a vote not yet called, quoted to its term end
# (imm.election_term_end) -- stands imm.ELECTION_TERM_END_RECHECK_DAYS from
# its check. From TERM_END_REFRESH_DAYS it is a research target of its own
# ("recheck:<event>:<checked day>", fresh tries each cycle), so a row whose
# vote is still not called is re-stamped before it lapses, and a called
# vote's day replaces it. Its event's stand-down gap, once it lapses, is
# not a second target.
TERM_END_REFRESH_DAYS = float(os.environ.get("IMM_WATCH_TERM_END_REFRESH_DAYS", "5"))
# NOT A VOTE (Jack 2026-11-10, of KXPRESRUNFIRSTR / D-28 -- "When will the
# first listed Republican / Democrat announce a 2028 presidential run?", filed
# "not a vote" and left dark: "even if its not a vote, it can still be safe
# ascertain if it's safe or not to quote"). A market no vote decides (a
# candidacy announcement, an appointment no vote decides) is no longer out for
# that alone: research judges whether its deciding news may come within
# NONVOTE_HORIZON_DAYS. Quiet: a term-end row marked not_vote (imm_rows.py
# --term-end --not-vote), re-checked from NONVOTE_REFRESH_DAYS -- still quiet
# re-stamps it, near removes it (the bot stands down at once; research looks
# again). Near from the start: status "unsafe", no row, asked again every
# NONVOTE_UNSAFE_RETRY_H. The bot lets a term-end row stand only
# imm.ELECTION_TERM_END_RECHECK_DAYS (7) from its check, so missed looks stand
# it down.
NONVOTE_HORIZON_DAYS = int(os.environ.get("IMM_WATCH_NONVOTE_HORIZON_DAYS", "14"))
NONVOTE_REFRESH_DAYS = float(os.environ.get("IMM_WATCH_NONVOTE_REFRESH_DAYS", "3"))
NONVOTE_UNSAFE_RETRY_H = float(os.environ.get("IMM_WATCH_NONVOTE_UNSAFE_RETRY_H", "72"))
# the rules research verdicts are made under: an election target's judgment
# call or give-up from before them is asked again under these, once
RESEARCH_RULES = "2026-11-10"
# alert on a researchable item only once research gave up on it (a judgment
# call, or unresolved twice) -- or when it has simply been dark this long
ALERT_STALE_HOURS = float(os.environ.get("IMM_GAP_ALERT_STALE_HOURS", "6"))
KL_DIR = os.path.dirname(os.path.abspath(__file__))
CLAUDE_FALLBACK = os.path.join(
    os.path.expanduser("~"), "AppData", "Local", "Microsoft", "WinGet", "Packages",
    "Anthropic.ClaudeCode_Microsoft.Winget.Source_8wekyb3d8bbwe", "claude.exe")
RESEARCH_TOOLS = ("Bash", "WebSearch", "WebFetch")
RESEARCH_ALLOWED = ("Bash(python imm_rows.py:*)",
                    "Bash(python imm_earnings_overrides.py --set:*)",
                    "WebSearch", "WebFetch")
# LOGIN FAILURES (Jack 2026-10-12: "send an email right away when research
# fails on a login error, instead of waiting until items give up"). From 17:50Z
# that day every run ended "Failed to authenticate: OAuth session expired and
# could not be refreshed". apply_results filed each target "error" and spent a
# try, and hold_researched kept the items quiet until research gave up (6 tries
# 30 min apart) or they had been dark ALERT_STALE_HOURS -- longer than the 5.5h
# KXWORLDNEWSMENTION-26OCT12 program it left without a start. Now a run that
# dies on the login emails at once, again every RESEARCH_LOGIN_REALERT_H while
# it lasts, and costs no target a try (none was researched).
RESEARCH_LOGIN_RE = re.compile(r"failed to authenticate|oauth (?:session|token)|"
                               r"not logged in|run /login|invalid api key|"
                               r"authentication_error", re.I)
RESEARCH_LOGIN_REALERT_H = float(os.environ.get("IMM_WATCH_LOGIN_REALERT_H", "6"))
# RESEARCH TOKEN (Jack 2026-10-12: "do it for me" -- a login the interactive
# one cannot take down). `claude setup-token` signs in once and prints a
# one-year OAuth token. Saved in RESEARCH_TOKEN_FILE (Jack's profile, outside
# the repo), it reaches the research runs ONLY, as CLAUDE_CODE_OAUTH_TOKEN in
# the subprocess env, where it outranks the stored /login credentials that
# expired on 10/12. A user-wide variable would put every Claude session on it.
# ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN outrank it and bill the API per
# token, so a run with the token drops them. No file, or no token in it = the
# stored login, as before. The token itself is never logged.
RESEARCH_TOKEN_FILE = os.environ.get(
    "IMM_WATCH_CLAUDE_TOKEN_FILE",
    os.path.join(os.path.expanduser("~"), ".claude", "imm-research-token.txt"))
_TOKEN_RE = re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}")
# the token lasts a year from when it was made, which the file's mtime stands
# in for: remind from day RESEARCH_TOKEN_RENEW_DAYS, weekly, until replaced
RESEARCH_TOKEN_RENEW_DAYS = float(os.environ.get("IMM_WATCH_TOKEN_RENEW_DAYS", "350"))
RESEARCH_TOKEN_REMIND_DAYS = 7.0


def gap_kind(msg: str) -> str:
    """'election' / 'award' for the config gaps a researched row fixes,
    'marathon' for a race with no start on file, 'date' for a cutoff that is
    an unverified ticker date (FALLBACK CUTOFFS, 2026-12-04: a start on file
    dates it), else '' (a ticker shape, a release guard -- code, not
    research)."""
    m = msg or ""
    if imm.FALLBACK_GAP_MARK in m:
        return "date"
    if "election day" in m:
        return "election"
    # "past its last reveal": every reveal on file has passed (2026-11-18)
    if "hand-table row" in m or "no usable date" in m or "last reveal" in m:
        return "award"
    if "no race start on file" in m:
        return "marathon"
    return ""


def live_gaps(gaps: dict) -> dict:
    """The bot's config gaps minus the ones nothing should act on: an election
    / award gap a row written since the bot's last config_gaps.json write
    already covers (the dating pass, research, a hand fix -- the bot drops it
    at its next refresh, 2026-10-09), and a series carved out of the election
    family (2026-10-08, Jack on KXPUBLICTALARICO: "should not be quoted"; it
    is never dated). A marathon gap a start written since covers is dropped
    the same way (2026-10-30). Both research and the alert read this."""
    imm.load_election_dates_extra()
    imm.load_awards_dates_extra()
    imm.load_file_event_overrides()
    out = {}
    for ev, g in (gaps or {}).items():
        kind = gap_kind(g.get("msg") or "")
        if kind == "election" and imm.election_cutoff_utc(ev) is not None:
            continue
        if kind == "election" and \
                (g.get("series") or imm.series_of(ev)) in imm.ELECTION_EXCLUDE:
            continue
        # a current reveal on file fixes it; none, or all past, does not
        if kind == "award" and not imm.awards_needs_row(ev):
            continue
        if kind in ("marathon", "date") and ev in imm.EVENT_START_OVERRIDES:
            continue
        out[ev] = g
    return out


# UPCOMING PROGRAMS (Jack 2026-11-18: "also fix the root errors, so this
# doesnt happen again", after KXSPAINABROAD-26NOV29-1 and three more Spanish
# election series -- 24 markets, programs from 17:01Z -- were found the
# morning before their programs began with no verified voting day). Research
# took its targets from the bot's config gaps alone, and the bot logs a gap
# only for a market it evaluates, i.e. once its program is ACTIVE: a new
# election or award event started dark and stayed dark until research
# caught up. Kalshi lists programs hours to days ahead (status=upcoming,
# imm_upcoming), so each run also targets the upcoming events the bot would
# stand down for want of a date -- an election-family event with no voting
# day, an award-family event with no row or past its last reveal as of its
# program's start -- under the same key the bot's gap would take
# ("gap:<event>"), priced by the upcoming pool so research_due ranks them.
def upcoming_dating_gaps(rows: list) -> Dict[str, dict]:
    """{event: {kind, series, msg}} for the events of upcoming program rows
    that would start dark for want of a date row -- or, since 2026-11-18
    ("Yes, build them"), a marathon event for want of its race start (the
    bot's "no race start on file" stand-down, researched as kind marathon)."""
    imm.load_election_extra_series()
    imm.load_election_dates_extra()
    imm.load_awards_dates_extra()
    imm.load_file_event_overrides()
    first: Dict[str, Tuple[str, datetime]] = {}
    for p in rows or []:
        ev = str(p.get("event_ticker") or "")
        start = imm.parse_iso_utc(p.get("start_date", "") or "")
        if not ev or start is None:
            continue
        series = str(p.get("series_ticker") or "") or imm.series_of(ev)
        if ev not in first or start < first[ev][1]:
            first[ev] = (series, start)
    out: Dict[str, dict] = {}
    for ev, (series, start) in sorted(first.items()):
        when = f"{start:%Y-%m-%d %H:%M}Z"
        if imm.election_series(series):
            if imm.election_cutoff_utc(ev) is None and imm.election_term_end_row(ev) is None:
                out[ev] = {"kind": "election", "series": series,
                           "msg": f"{ev} has no verified election day in ELECTION_DATES "
                                  f"-- its program starts {when}, so it would start dark"}
            continue
        if imm.marathon_series(series):
            if ev not in imm.EVENT_START_OVERRIDES:
                out[ev] = {"kind": "marathon", "series": series,
                           "msg": f"{ev} has no race start on file -- its program starts "
                                  f"{when}, so it would start dark"}
            continue
        imm.ensure_family_override(series)
        ov = imm.series_override(series)
        if ov is None or ov.pre_event_days is None or not ov.pre_event_dates_only:
            continue
        if imm.awards_reveals(ev):
            # past its last reveal as of the start; a nominations series
            # too once that reveal's settling days are over (2026-11-27: the
            # Critics Choice crafts' passed Nov 16 placeholder had hidden them)
            last = imm.awards_next_reveal_missing(ev, series, None, start.timestamp())
            if last is None:
                continue
            msg = (f"{ev} is past its last reveal on file "
                   f"({last.astimezone(imm.ET):%Y-%m-%d}) at its program's start {when}")
        else:
            msg = f"no hand-table row for {ev} -- its program starts {when}"
        out[ev] = {"kind": "award", "series": series, "msg": msg + ", so it would start dark"}
    return out


def upcoming_pools(rows: list) -> Dict[str, float]:
    """event -> $/day of its upcoming programs."""
    pools: Dict[str, float] = defaultdict(float)
    for p in rows or []:
        ev = str(p.get("event_ticker") or "")
        if ev:
            pools[ev] += ifa._dollars_per_day(p)
    return pools


def fetch_upcoming(client) -> list:
    """Kalshi's upcoming program rows (imm_upcoming.fetch_upcoming_raw), read
    once a run for every pass that uses them; [] without a client, with
    IMM_UPCOMING=0, or on a failed read (logged; the next run retries)."""
    if client is None or not getattr(imm, "UPCOMING_ENABLE", False):
        return []
    try:
        return imm_upcoming.fetch_upcoming_raw(client)
    except Exception as e:                           # noqa: BLE001 - next run retries
        log(f"[WATCH] ! upcoming programs read failed: {e!r}")
        return []


# UPCOMING ALERTS (Jack 2026-11-18: "any other checks/watches that i currently
# do, that should be applied to upcoming programs?" -> "Yes, build them"). The
# dark alert (pass 4) saw only ACTIVE programs, so a batch that a rule kept
# dark was found once it had started: on 11/18 the 18 Grammy winner events
# ($10,755 a period) and KXNBA30PTSTREAK were set to start on cutoffs at or
# before their programs' start, and only a hand check caught them. Each run
# now reads the upcoming programs through imm_upcoming.assess -- the bot's
# own admission and screens as of each program's start, no book reads
# (max_books=0) -- and adds two kinds of item to the same alert:
#   upcoming:<series>  markets that would start dark on a config verdict
#                      (UPCOMING_DARK_WHYS) within UPCOMING_ALERT_HORIZON_H,
#                      worth the alert's GAP_ALERT_MIN_DPD at the pool proxy;
#                      held while research is still working on every one of
#                      its events (the election / award / marathon targets)
#   new:<series>       a not-allowlisted family (pass 4's "your call" item,
#                      the same key, so it is sent once and joins the
#                      baseline either way) BEFORE its programs start; a
#                      series a registry wave lists at its start (the FX /
#                      metals and crypto ladders) is not one
# Both go through due_alerts / describe / alert_body with the live items.
UPCOMING_ALERT_HORIZON_H = float(os.environ.get("IMM_UPCOMING_ALERT_HORIZON_H", "72"))
UPCOMING_DARK_WHYS = {
    "cutoff at or before the start":
        "the bot's cutoff for these is at or before the program start: a missing date "
        "row (research works on those) or a rule that reads the wrong date (a code fix)",
    "no event date (config gap)":
        "no event date the bot can read: a date row or a code fix",
}
WAVES_FILE = os.path.join(KL_DIR, "run-logs", "pvd-scan", "waves.json")


def wave_listed_series(path: Optional[str] = None) -> set:
    """The series an enabled registry wave lists (pvd_waves.py's waves.json):
    the wave lists their markets itself when their programs start."""
    try:
        with open(path or WAVES_FILE, encoding="utf-8") as f:
            data = json.load(f) or {}
    except (OSError, ValueError):
        return set()
    waves = data.get("waves", data) if isinstance(data, dict) else data
    rows = waves.values() if isinstance(waves, dict) else (waves or [])
    return {str(s) for w in rows if isinstance(w, dict) and w.get("enabled", True)
            for s in (w.get("series") or [])}


def _research_gave_up(r: dict) -> bool:
    """Research's verdict on a target is final (hold_researched's test)."""
    n = int(r.get("attempts") or 0)
    return (r.get("status") in ("judgment", "unsafe")
            or (r.get("status") == "unresolved" and n >= 2)
            or n >= RESEARCH_MAX_ATTEMPTS)


# UPCOMING DATE RESEARCH (P6, Jack 2026-12-04: "build P2, 4, 6" -- "a cutoff at
# or before its program start triggers research instead of an email"). An
# upcoming market that would start dark on a cutoff no rule or verified date
# explains -- a ticker date, Kalshi's occurrence or expiration
# (imm_upcoming.RESEARCH_SOURCES) -- puts its event on this queue; the next
# run's research pass dates it (kind "date": a start on file), and its alert
# item is held while research works on every event, sent only once research
# has given up. An entry lapses DATE_RESEARCH_KEEP_H after the pass last saw
# the event dark (dated since, its program started, or gone).
DATE_RESEARCH_KEEP_H = float(os.environ.get("IMM_WATCH_DATE_RESEARCH_KEEP_H", "6"))
# OFF by default (landing review 2026-12-04): research's answer is a START on
# file, and a start wins over every rule trade_cutoff_source puts on a ticker
# date -- the event-day hour (the Treasuries' 07:30, the approval reads) and an
# election's midnight -- and the earnings task's release cutoff (its phases
# skip an event already on file): research could move a deliberate cutoff
# later. Off, the stand-downs and the would-start-dark markets alert as
# before. IMM_WATCH_DATE_RESEARCH=1 turns it on.
DATE_RESEARCH = os.environ.get("IMM_WATCH_DATE_RESEARCH", "0") == "1"


def date_research_events(state: dict, now_ts: float) -> Dict[str, dict]:
    """The queued upcoming events for date research, lapsed ones dropped."""
    q = state.get("date_research") or {}
    keep = {ev: g for ev, g in q.items()
            if now_ts - float(g.get("seen") or 0.0) < DATE_RESEARCH_KEEP_H * 3600}
    state["date_research"] = keep
    return keep


def upcoming_alert_items(client, upcoming: list, progs: Dict[str, dict],
                         targets: Dict[str, dict], state: dict, baseline: set,
                         now: datetime, make_bot=None,
                         waves: Optional[set] = None) -> Dict[str, dict]:
    """{key: alert item} for UPCOMING ALERTS (see above): upcoming:<series>
    and new:<series>."""
    if not upcoming:
        return {}
    bot = (make_bot or _estimator)(client)
    up = imm_upcoming.assess(client, bot, upcoming, set(progs), now, max_books=0)
    horizon = now + timedelta(hours=UPCOMING_ALERT_HORIZON_H)
    waves = wave_listed_series() if waves is None else waves
    rstate = state.get("research") or {}
    dark: Dict[str, dict] = {}
    new: Dict[str, dict] = {}
    for t, r in (up.get("markets") or {}).items():
        start = r["info"]["start"]
        if start > horizon or r.get("kind") != "no":
            continue
        s = r["series"]
        if (DATE_RESEARCH and r.get("why") == "cutoff at or before the start"
                and r.get("cutoff_src") in imm_upcoming.RESEARCH_SOURCES):
            # UPCOMING DATE RESEARCH: researched before it alerts
            queued = (state.setdefault("date_research", {})
                      .setdefault(r["event"], {"series": s, "src": r["cutoff_src"],
                                               "msg": f"{r['event']} would start dark: its "
                                                      f"cutoff ({r['cutoff_src']}) is at or "
                                                      f"before its program's start "
                                                      f"{start:%Y-%m-%d %H:%M}Z"}))
            queued["seen"] = now.timestamp()
        if r.get("why") in UPCOMING_DARK_WHYS:
            d = dark.setdefault(s, {"events": set(), "n": 0, "dpd": 0.0, "start": start,
                                    "whys": Counter()})
            d["events"].add(r["event"])
            d["n"] += 1
            d["dpd"] += float(r["info"]["dollars_per_day"])
            d["start"] = min(d["start"], start)
            d["whys"][r["why"]] += 1
        elif r.get("why") == "not allowlisted" and s not in baseline and s not in waves:
            n = new.setdefault(s, {"dpd": 0.0, "start": start, "events": {}})
            n["dpd"] += float(r["info"]["dollars_per_day"])
            n["start"] = min(n["start"], start)
            n["events"].setdefault(r["event"], t)
    items: Dict[str, dict] = {}
    for s, d in sorted(dark.items()):
        why = d["whys"].most_common(1)[0][0]
        evs = sorted(d["events"])
        # each event's research targets: a date row (gap:) or a start time
        # (start:, the Power Slap cards and broadcast mentions)
        # (an event queued for date research this run has no target yet:
        # its research is still to come, so it counts as working)
        queued = state.get("date_research") or {}
        per_ev = [[k for k in (f"gap:{ev}", f"start:{ev}") if k in targets]
                  or ([f"gap:{ev}"] if ev in queued and ev not in imm.EVENT_START_OVERRIDES
                      else []) for ev in evs]
        researched = [k for ks in per_ev for k in ks]
        working = [ks for ks in per_ev
                   if any(not _research_gave_up(rstate.get(k) or {}) for k in ks)]
        items[f"upcoming:{s}"] = {
            "est": round(d["dpd"] * GAP_CAPTURE, 2),
            "what": (f"{s}: {d['n']} market{'s' if d['n'] != 1 else ''} in {len(evs)} "
                     f"event{'s' if len(evs) != 1 else ''} would start dark ({why})"),
            "fix": UPCOMING_DARK_WHYS[why] + (f"; e.g. {', '.join(evs[:3])}"
                                              + (f" +{len(evs) - 3} more" if len(evs) > 3 else "")),
            "why": why, "events": evs, "upcoming_start": d["start"].timestamp(),
            "researched": bool(researched),
            # research is still working on every event: wait for it
            "hold": bool(evs) and len(working) == len(evs)}
    for s, n in sorted(new.items()):
        it = {"est": round(n["dpd"] * GAP_CAPTURE, 2),
              "what": (f"{s}: paying from {_fmt_et(n['start'].timestamp())} "
                       f"(${n['dpd']:,.0f}/day pool) and not on the allowlist"),
              "fix": "your call: enroll the family before its programs start, or leave it out",
              "upcoming_start": n["start"].timestamp(),
              "markets": [t for _ev, t in sorted(n["events"].items())]}
        if WEATHER_NAME_RE.search(s):
            it.update(always=True,
                      fix="a weather series no family takes: your call (enroll it into "
                          "a weather family, or leave it out)")
        items[f"new:{s}"] = it
    return items


def research_targets(client, gaps: dict, now: datetime, dry: bool,
                     upcoming: Optional[list] = None,
                     date_events: Optional[Dict[str, dict]] = None) -> Dict[str, dict]:
    """{key: {kind, event, series, msg}} for what only research can fix.
    Broadcast mention events the automatic resolvers CAN place are written
    here and now (as the overrides task's Phase 4 would), not researched.
    `upcoming`: Kalshi's upcoming program rows, whose undated election / award
    events are targets before their programs start (UPCOMING PROGRAMS)."""
    targets: Dict[str, dict] = {}
    imm.load_file_event_overrides()       # a --set since import is not a target
    for ev, g in sorted(live_gaps(gaps).items()):   # nor a fixed / excluded gap
        kind = gap_kind(g.get("msg") or "")
        if kind == "election" and imm.election_term_end_row(ev) is not None:
            continue                     # its term-end re-check (below) covers it
        if kind == "date" and not DATE_RESEARCH:
            continue                     # a fallback's stand-down alerts instead (above)
        if kind:
            targets[f"gap:{ev}"] = {"kind": kind, "event": ev,
                                    "series": g.get("series") or imm.series_of(ev),
                                    "msg": g.get("msg") or ""}
    for ev, g in upcoming_dating_gaps(upcoming or []).items():
        targets.setdefault(f"gap:{ev}", dict(g, event=ev, upcoming=True))
    # UPCOMING DATE RESEARCH (P6, 2026-12-04): an upcoming event the pass
    # before found starting dark on a ticker date, Kalshi's occurrence or
    # expiration (upcoming_alert_items) is researched before it alerts
    for ev, g in sorted((date_events or {}).items() if DATE_RESEARCH else ()):
        if ev not in imm.EVENT_START_OVERRIDES:
            targets.setdefault(f"gap:{ev}", {"kind": "date", "event": ev,
                                             "series": g.get("series") or imm.series_of(ev),
                                             "msg": g.get("msg") or "", "upcoming": True})
    # the term-end rows due a re-check (live_gaps has just re-read the rows);
    # a not-a-vote row's sooner, for its news coming near (2026-11-10), and
    # from a day before its own day, to move it on to its event's next
    # market's date (one row stops every strike of a ladder)
    stored = {r.get("glob"): r for r in imm_rows.load_rows("election")}
    for glob_s, when, day, _zone, checked in tuple(imm.ELECTION_TERM_ENDS):
        row = stored.get(glob_s) or {}
        not_vote = bool(row.get("not_vote"))
        refresh = NONVOTE_REFRESH_DAYS if not_vote else TERM_END_REFRESH_DAYS
        if now.timestamp() - checked < refresh * 86400 and not (
                not_vote and now >= when - timedelta(days=1)):
            continue
        stamp = datetime.fromtimestamp(checked, timezone.utc).strftime("%Y-%m-%d")
        zone = row.get("zone") or ""
        t = {"kind": "recheck", "event": glob_s, "series": imm.series_of(glob_s),
             "checked": checked, "day": str(day),
             "zone_arg": f" --zone {zone}" if zone else "",
             "msg": (f"quoting to its term end {day} -- no vote was called when "
                     f"last checked ({stamp}); out once "
                     f"{imm.ELECTION_TERM_END_RECHECK_DAYS:g} days pass unchecked")}
        if not_vote:
            # ONE PERSON DECIDES (Jack 2026-12-02, after KXRINERDROPOUT-27: "fix
            # root issue"): a not-a-vote row one person decides goes at its
            # re-check, by rule, without a research run (imm_rows.one_person_why;
            # a failed title read leaves it to research and the lapse)
            why, decided = imm_rows.one_person_why(glob_s)
            if decided:
                if not dry:
                    ok, msg = imm_rows.remove_row("election", glob_s)
                    log(f"[WATCH] ONE PERSON DECIDES {glob_s}: "
                        f"{msg if ok else 'remove failed: ' + msg} -- {why}")
                continue
            t["not_vote"] = True
            t["msg"] = (f"quoting to {day} -- not a vote; its news was quiet when last "
                        f"checked ({stamp}); out once "
                        f"{imm.ELECTION_TERM_END_RECHECK_DAYS:g} days pass unchecked")
        targets[f"recheck:{glob_s}:{stamp}"] = t
    resolved = []
    for ev, series in ieo.discover_broadcast_mention_events(client, now):
        if ev in imm.EVENT_START_OVERRIDES:
            continue
        iso, src, detail, title = ieo.auto_broadcast_start(client, ev, series)
        if iso:
            resolved.append((ev, iso, src, detail))
            log(f"[WATCH] start {ev} = {iso} [{src}] {detail[:70]}")
            continue
        targets[f"start:{ev}"] = {"kind": "start", "event": ev, "series": series,
                                  "msg": f"no start time ({title})"}
    if resolved and not dry:
        data = ieo.load_file()
        for ev, iso, _src, _det in resolved:
            data[ev] = iso
        ieo.write_file(data)
        ieo.record_meta(ieo.provenance_batch([], [], [], resolved), data)
    # POWER SLAP (Jack 2026-10-23: "Powerslap bot should stop before match
    # start, not at midnight et"): every open match with no start on file
    # is researched for its card's start; until one is written the bot
    # stops at midnight ET of match day
    try:
        for ev in powerslap_events_needing_start(client):
            targets[f"start:{ev}"] = {
                "kind": "powerslap", "event": ev, "series": imm.POWERSLAP_SERIES,
                "msg": "no card start time (the bot stops at midnight ET of match "
                       "day until one is on file)"}
    except Exception as e:                           # noqa: BLE001 - logged, next run retries
        log(f"[WATCH] ! Power Slap event read failed: {e!r}")
    return targets


def powerslap_events_needing_start(client) -> List[str]:
    """Open Power Slap match events with no start on EVENT_START_OVERRIDES."""
    resp = client.get("/events", params={"series_ticker": imm.POWERSLAP_SERIES,
                                         "status": "open", "limit": 200}) or {}
    return sorted(e["event_ticker"] for e in resp.get("events") or []
                  if e.get("event_ticker") and e["event_ticker"] not in imm.EVENT_START_OVERRIDES)


def research_due(rstate: Dict[str, dict], targets: Dict[str, dict], now_ts: float,
                 est: Dict[str, float] = None) -> List[str]:
    """The target keys to research now: never tried, or the backoff after the
    last unresolved try has run out; not judgment calls, not past
    RESEARCH_MAX_ATTEMPTS -- but a market judged unsafe (not a vote, its news
    near) is looked at again every NONVOTE_UNSAFE_RETRY_H, however many
    looks it took; and paying -- with `est`, a target with no active
    program ($0) waits until one lights (the bot lists unpaid election
    events as gaps too: the 02:20Z 10/08 KX*OUTPERFORMRCP batch). Highest
    estimated value first, at most RESEARCH_MAX_TARGETS."""
    due = []
    for key in targets:
        if est is not None and est.get(key, 0.0) <= 0:
            continue
        r = rstate.get(key) or {}
        n = int(r.get("attempts") or 0)
        status = r.get("status")
        if status == "judgment" or (n >= RESEARCH_MAX_ATTEMPTS and status != "unsafe"):
            continue
        if n:
            wait = (RESEARCH_ERROR_RETRY_H if status == "error" else
                    NONVOTE_UNSAFE_RETRY_H if status == "unsafe" else
                    RESEARCH_BACKOFF_H[min(n - 1, len(RESEARCH_BACKOFF_H) - 1)]) * 3600
            if now_ts - float(r.get("last") or 0) < wait:
                continue
        due.append(key)
    due.sort(key=lambda k: -(est or {}).get(k, 0.0))
    return due[:RESEARCH_MAX_TARGETS]


_HOW = {
    "election": ("the VOTING DAY -- or, for a market no vote decides, whether it is SAFE "
                 "TO QUOTE now",
                 "python imm_rows.py election add {ev} YYYY-MM-DD "
                 "[--zone IANA/Zone] --source \"...\" --source \"...\" --by family-watch-research "
                 "--note \"what the vote is\"   (--zone only for a jurisdiction EAST of US "
                 "Eastern time, e.g. Asia/Jerusalem, Europe/Madrid; add --term-end for a "
                 "vote not yet called, --term-end --not-vote for a market no vote decides "
                 "that is safe to quote -- see the rules)"),
    # a not-a-vote row's re-check (2026-11-10): is its news near now?
    "nvrecheck": (f"whether the news that decides it is NEAR now (within "
                  f"{NONVOTE_HORIZON_DAYS} days -- the not-a-vote test in the rules); it is "
                  f"not a vote and quotes only while that news is quiet",
                  "near: python imm_rows.py election remove {ev}   |   still quiet: python "
                  "imm_rows.py election add {ev} {day}{zone} --term-end --not-vote --source "
                  "\"...\" --source \"...\" --by family-watch-research --note \"not a vote: "
                  "quiet as of <today>: <what you found>\"   (the day must be the first of the "
                  "lookup's Kalshi dates more than a day away: when {day} is not, that date "
                  "instead, plus --replace)"),
    # a term-end row's re-check (2026-10-28): has its vote been called since?
    "recheck": ("whether its vote has been CALLED or SCHEDULED since the last check "
                "(a dissolution, a writ, an announced date)",
                "called: python imm_rows.py election add {ev} YYYY-MM-DD [--zone IANA/Zone] "
                "--source \"...\" --source \"...\" --by family-watch-research --note \"the "
                "vote\"   |   not called yet: python imm_rows.py election add {ev} "
                "{day}{zone} --term-end --source \"...\" --source \"...\" --by "
                "family-watch-research --note \"no vote called as of <today>\""),
    # 2026-11-18 (REVEAL SEQUENCES): not just the FIRST narrowing -- a row
    # dated to a reveal that has already happened stands the market down for
    # good, the way the passed Nov 16 Grammy nominations would have kept the
    # 69th's winner markets dark
    "award": ("the edition's NEXT narrowing of the field that has NOT happened "
              "yet: the nominations, shortlist or finalists announcement -- or, "
              "once those are past (check whether a date on file really "
              "happened), the ceremony or winner announcement itself. Give every "
              "reveal still to come, earliest first, joined by '+' (the "
              "nominations and then the ceremony: 2026-12-07+2027-01-10). If the "
              "event already has its own row (its reveals are past), add --replace. "
              "A NOMINATIONS market ('on the list of nominees'; NOM in its series) "
              "is decided by the nominations announcement: give only the "
              "shortlist and nominations days still to come, never the ceremony, "
              "and if its nominations are already out write nothing (status "
              "judgment: decided)",
              "python imm_rows.py award add {ev} YYYY-MM-DD[+YYYY-MM-DD] "
              "--source \"...\" --source \"...\" --by family-watch-research"),
    "start": ("when the SPEAKER the market is about starts speaking -- for a rally or "
              "speech the scheduled remarks time ('7:00 PM: Remarks Begin'), NOT doors "
              "or program start; for a show, its air time (if sources give the speaker "
              "only a window or disagree by under an hour, the EARLIEST credible time -- "
              "the bot stands down at the start, so late is the costly error)",
              "python imm_earnings_overrides.py --set {ev} \"YYYY-MM-DDTHH:MM:00-04:00\"   "
              "(-04:00 through Oct 31 2026, -05:00 from Nov 1 2026)"),
    # Power Slap (2026-10-23): one card, several match events -- each gets the
    # card's start, the earliest moment any of its matches can begin
    "powerslap": ("when the Power Slap CARD this match is on STARTS -- the event's / "
                  "broadcast's scheduled start in ET (Power Slap's own event page, "
                  "powerslap.com, the broadcaster's listing, reputable press), NOT this "
                  "match's own slot; every match of the card gets the same start (if "
                  "sources give a window or disagree by under an hour, the EARLIEST "
                  "credible time -- the bot stops 10 minutes before it, so late is the "
                  "costly error)",
                  "python imm_earnings_overrides.py --set {ev} \"YYYY-MM-DDTHH:MM:00-04:00\"   "
                  "(-04:00 through Oct 31 2026, -05:00 from Nov 1 2026)"),
    # a cutoff that is an unverified ticker date (FALLBACK CUTOFFS, P6,
    # 2026-12-04) or an upcoming one at or before its program's start (UPCOMING
    # DATE RESEARCH): when its outcome becomes known
    "date": ("the EARLIEST moment this market's OUTCOME can be known: the start of the "
             "scheduled event that decides it (a vote, a data release, an earnings "
             "call, a ruling, a ceremony, a game, a deadline) in that place's own time; for a count or "
             "total built up over a window, 00:00 ET of the window's LAST day. Kalshi's "
             "ticker date may be a listing date, the start of a window or a deadline -- "
             "check the market's rules and title. If sources give a window or disagree "
             "by under an hour, the EARLIEST credible time (the bot stops 10 minutes "
             "before it, so late is the costly error). If nothing scheduled decides it "
             "and it can be known at any moment (an announcement whenever someone "
             "chooses), write nothing (status judgment: unscheduled)",
             "python imm_earnings_overrides.py --set {ev} \"YYYY-MM-DDTHH:MM:00-05:00\"   "
             "(the time with its UTC offset: ET is -05:00 until Mar 14 2027 and -04:00 "
             "from then; an event abroad may use its own offset)"),
    # a marathon event (2026-10-30, Jack: "marathon shaped family should
    # auto-quote"): the gun of the field its markets are about
    "marathon": ("when the RACE this event's markets are about STARTS for their field -- "
                 "the professional/elite start of that division (the women's for a "
                 "women's or female event, the men's for a men's, male or open "
                 "event) in the organizer's official race-day schedule or media "
                 "guide, the broadcaster's listing, or reputable press; NOT the "
                 "wheelchair or mass-wave starts (if sources give a window or "
                 "disagree by under an hour, the EARLIEST credible time -- the bot "
                 "stops 10 minutes before it, so late is the costly error)",
                 "python imm_earnings_overrides.py --set {ev} \"YYYY-MM-DDTHH:MM:00-04:00\"   "
                 "(the start with its UTC offset: ET is -04:00 through Oct 31 2026 and "
                 "-05:00 from Nov 1 2026; a race abroad may use its own offset)"),
}


def research_prompt(items: List[Tuple[str, dict, str]]) -> str:
    """The headless run's instructions for [(key, target, Kalshi context)]."""
    lines = [
        "You fill missing dates and start times for Jack's Kalshi incentive "
        "market-maker bot. For each target below, research the correct value "
        "and write it with the exact command shown, or classify it.",
        "",
        "Rules:",
        "- TWO independent sources you actually fetched (official authority -- "
        "election commission, secretary of state, government, the award body, the "
        "White House schedule at https://media-cdn.factba.se/rss/json/trump/"
        "calendar-full.json, events.gop.com -- or reputable press / Wikipedia / "
        "Ballotpedia). Put the URLs in --source. If sources disagree or you have "
        "fewer than two, do not write: status unresolved.",
        # 2026-10-09 (Jack, of five Israeli minister markets research had
        # filed as judgment: "why are these not able to quote?"): the row is
        # the day the bot must be out by, so a market decided by WHAT A VOTE
        # DECIDES (who becomes a minister after the 10/27 Knesset election)
        # takes that vote's day too; "appointment" alone had read as no vote
        "- Election targets: the row is the day of the scheduled VOTE the "
        "market hinges on -- the bot stops quoting from that day. Write it "
        "when the market is decided by a vote (an election, referendum, "
        "chamber control, vote share) OR by what a named upcoming vote "
        "decides: who becomes prime minister or a minister, or forms the "
        "government, after that election -- its day is the information "
        "event. A rally, debate, court case, retirement, resignation, or an "
        "appointment or announcement (who runs, who is first to) that no vote "
        "decides is NOT a vote: judge it by the not-a-vote test below.",
        # 2026-11-04 (Jack, of KXBRFINMIN / KXBRDEFMIN-26OCT25, dark on rows
        # research wrote on 11/04 dated to the past 10/25 Brazil runoff:
        # "should be autoquoting due to elections family")
        "- If that vote has ALREADY been held (its day is before today), the "
        "market now hinges on the new government taking office: write the "
        "day it is sworn in -- the inauguration or investiture date set in "
        "law or officially announced (e.g. Brazil's president, and with him "
        "the cabinet, on Jan 5 2027) -- never the past voting day, which "
        "would leave the market dark for good. No such date known yet: the "
        "contract's own deadline, with --term-end.",
        # 2026-10-28 (Jack, of KXJAPANHOUSE-30FEB07 -- "Next Japanese general
        # election winner?", dark because no vote was called: "date it to
        # term end as a rule")
        "- An election target whose vote is NOT called or scheduled yet (a "
        "'next general election', 'next leader' or snap-election market with "
        "no date set) takes its TERM END instead: the day by which the vote "
        "must happen under the rules in force -- the sitting term's end (a "
        "parliament's term counted from its last election), a default date "
        "set in law, the contract's own deadline ('before Jan 1, 2028'), or "
        "Kalshi's own date for the event (the ticker date / occurrence in the "
        "lookup), whichever is EARLIEST. Write it with the election command "
        "plus --term-end; the sources show the term rule or deadline and that "
        "no vote has been called. The bot quotes to that day and re-checks "
        "weekly.",
        # 2026-11-10 (Jack, of KXPRESRUNFIRSTR / D-28, filed "not a vote" and
        # left dark: "even if its not a vote, it can still be safe ascertain
        # if it's safe or not to quote")
        f"- NOT A VOTE: decide whether it is SAFE TO QUOTE now. The risk is "
        f"being picked off: whoever makes the news (the person, their staff, "
        f"the reporters they brief) knows first, and the bot quotes until it "
        f"stands down. Search today's news. It is UNSAFE when the deciding "
        f"news may come within the next {NONVOTE_HORIZON_DAYS} days: a "
        f"reported plan, date or event to announce or decide in that time; "
        f"reporting that it is imminent or due 'in the coming days/weeks'; a "
        f"filing, exploratory committee or launch already in motion; a "
        f"deadline or vote it must come before within that time; a field "
        f"being settled right now (rivals announcing, some of the event's "
        f"markets already closed or settled early); or the market moving "
        f"sharply on it in the last few days. For a market on who does it, "
        f"or who does it first, ANY person listed counts. UNSAFE: write "
        f"nothing; status \"unsafe\", the note says what makes it near, with "
        f"sources. SAFE (none of that): write the election command plus "
        f"--term-end --not-vote on the EARLIEST of the day the deciding news "
        f"is due if one is set and the first of the lookup's \"Kalshi dates\" "
        f"(its open markets' own dates) more than a day away -- a row dated "
        f"after an open market's own date stands that market down; the "
        f"sources are Kalshi's terms for that day and recent news that shows "
        f"nothing is near; the note is \"not a vote: <what decides it>; quiet "
        f"as of <today>: <what you found>\". The bot quotes to that day while "
        f"research re-checks it every {NONVOTE_REFRESH_DAYS:g} days.",
        # 2026-12-02 (Jack, after KXRINERDROPOUT-27 -- "Will Teddy Riner drop
        # out?" -- judged quiet and quoted: "fix root issue")
        "- ONE PERSON DECIDES: a market no vote decides that one person "
        "decides -- whether they run, announce, seek a term, drop out, "
        "withdraw, resign, retire, step down or endorse -- is NEVER safe: "
        "insiders know first, however quiet the news. Write nothing; status "
        "\"judgment\". (The lookup flags such a title, and imm_rows.py "
        "REFUSES its --not-vote row.)",
        "- A recheck target already quotes to its term end: look for news "
        "that its vote has since been called or scheduled. Called: write the "
        "voting day (no --term-end). Not called yet: write the same term-end "
        "row again with the command shown (it re-stamps the check). Two "
        "sources either way.",
        "- A recheck (not a vote) target quotes to its row's day only while "
        "its news is quiet: apply the not-a-vote test to today's news. Near: "
        "remove its row with the command shown (the bot stops quoting at "
        "once; research looks at it again later), status \"unsafe\". Still "
        "quiet: write the same row again with the command shown (it re-stamps "
        "the check; two sources, as for the first row) -- but if its day is "
        "not the first of the lookup's Kalshi dates more than a day away (an "
        "earlier market it missed, or its own day a day off or past while "
        "later markets are open), write that date instead, plus --replace.",
        "- The only commands you may run are the ones shown, plus "
        "`python imm_rows.py election lookup EVENT` (read-only: Kalshi's own "
        "wording). If a command prints REFUSED, do not work around it.",
        "",
        "Targets:",
    ]
    for i, (key, t, ctx) in enumerate(items, 1):
        what, cmd = _HOW["nvrecheck" if t.get("not_vote") else t["kind"]]
        label = f"{t['kind']} (not a vote)" if t.get("not_vote") else t["kind"]
        lines += [f"{i}. KEY {key} -- {label}: find {what}.",
                  f"   bot says: {t['msg']}",
                  f"   Kalshi: {ctx}",
                  f"   write with: {cmd.format(ev=t['event'], day=t.get('day', ''), zone=t.get('zone_arg', ''))}"]
    lines += [
        "",
        "Finish with ONE line, nothing after it:",
        "RESULT_JSON: {\"<KEY>\": {\"status\": \"written\"|\"unsafe\"|\"judgment\"|"
        "\"unresolved\", \"note\": \"value + sources, or why\"}, ...}",
        "covering every KEY above.",
    ]
    return "\n".join(lines)


def parse_research(text: str) -> Dict[str, dict]:
    """{key: {status, note}} from the run's RESULT_JSON line ({} if absent)."""
    for line in reversed((text or "").splitlines()):
        line = line.strip().strip("`")
        if line.startswith("RESULT_JSON:"):
            try:
                out = json.loads(line[len("RESULT_JSON:"):].strip())
            except ValueError:
                return {}
            return {k: v for k, v in out.items() if isinstance(v, dict)}
    return {}


def _result_key(key: str) -> str:
    """A RESULT_JSON key for matching: no case, no surrounding spaces or
    backticks, no leading "KEY " (the prompt's own label)."""
    key = (key or "").strip().strip("`").strip()
    if key.upper().startswith("KEY "):
        key = key[4:].strip()
    return key.upper()


def match_results(res: Dict[str, dict], due: List[str],
                  targets: Dict[str, dict]) -> Tuple[Dict[str, dict], List[str]]:
    """({due key: its result}, the RESULT_JSON keys no target took).

    The run is told to key each result by its KEY ("gap:KXPRESRUNFIRSTR-28"),
    but it often keys by the bare event instead ({"KXPRESRUNFIRSTR-28": ...},
    probed 2026-11-10). Every verdict then went unread from 11/09 17:53Z:
    rows it wrote still counted through the row check, but each judgment call
    (the four KX*LEADRUN-26, KXPRESRUNFIRSTR/D-28) was filed "error -- no
    result line" and retried every 30 min until its 6 tries ran out.
    A result matches its KEY first; else the KEY less its "kind:" prefix or
    the target's event, as long as no other due target shares that name."""
    norm: Dict[str, Tuple[str, dict]] = {}
    for rk, v in (res or {}).items():
        norm.setdefault(_result_key(rk), (rk, v))
    fallback: Dict[str, set] = {}
    for k in due:
        t = targets.get(k) or {}
        names = {_result_key(k.split(":", 1)[1])} if ":" in k else set()
        if t.get("event"):
            names.add(_result_key(str(t["event"])))
        fallback[k] = names - {"", _result_key(k)}
    shared = Counter(n for names in fallback.values() for n in names)
    out: Dict[str, dict] = {}
    used = set()
    for k in due:
        for name in [_result_key(k)] + sorted(n for n in fallback[k] if shared[n] == 1):
            hit = norm.get(name)
            if hit is not None and hit[0] not in used:
                out[k] = hit[1]
                used.add(hit[0])
                break
    return out, [rk for rk in (res or {}) if rk not in used]


def research_token() -> str:
    """The research token in RESEARCH_TOKEN_FILE, or '' (no file, unreadable,
    or no token in it). The first sk-ant-... run counts, so a paste of
    setup-token's whole output works as well as the bare token."""
    try:
        with open(RESEARCH_TOKEN_FILE, encoding="utf-8-sig") as f:
            raw = f.read()
    except (OSError, ValueError):
        return ""
    m = _TOKEN_RE.search(raw)
    if m:
        return m.group(0)
    raw = raw.strip()
    return raw if raw and not any(c.isspace() for c in raw) else ""


def research_auth() -> str:
    """Which login the research runs use, for the log and the emails."""
    if research_token():
        return "token file"
    if os.path.exists(RESEARCH_TOKEN_FILE):
        return "stored login (no token in the token file)"
    return "stored login"


def research_env() -> Dict[str, str]:
    """The research subprocess's env: the token when the file holds one."""
    env = dict(os.environ)
    token = research_token()
    if token:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = token
        env.pop("ANTHROPIC_API_KEY", None)
        env.pop("ANTHROPIC_AUTH_TOKEN", None)
    return env


RESEARCH_FELL_BACK = False      # the last run_research went through on the stored login


def run_research(prompt: str) -> Tuple[str, float, str]:
    """(result text, cost USD, error) from one headless Claude Code run. A run
    the token file's token fails to log in goes once more on the stored login
    (claude_login.run, R-261227-01); RESEARCH_FELL_BACK says the last one did."""
    global RESEARCH_FELL_BACK
    RESEARCH_FELL_BACK = False
    exe = shutil.which("claude") or CLAUDE_FALLBACK
    # --restricted: no user hooks / settings, only the tools --tools names;
    # --strict-mcp-config: no MCP servers. Probed 10/08: a python write and a
    # non-allowlisted python command are denied (read-only git still runs)
    cmd = [exe, "-p", prompt, "--output-format", "json", "--no-session-persistence",
           "--max-budget-usd", f"{RESEARCH_BUDGET_USD:g}", "--restricted",
           "--strict-mcp-config",
           "--tools", *RESEARCH_TOOLS, "--allowedTools", *RESEARCH_ALLOWED]
    try:
        p, fell = claude_login.run(cmd, research_env(), cwd=KL_DIR, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace",
                                   timeout=RESEARCH_TIMEOUT_SECS)
    except (OSError, subprocess.TimeoutExpired) as e:
        return "", 0.0, f"{type(e).__name__}: {e}"
    RESEARCH_FELL_BACK = bool(fell)
    both = "the token file's token was rejected and the stored login failed too; " if fell else ""
    try:
        js = json.loads(p.stdout or "{}")
    except ValueError:
        return p.stdout or "", 0.0, f"{both}exit {p.returncode}: non-JSON output"
    return (js.get("result") or ""), float(js.get("total_cost_usd") or 0.0), (
        "" if p.returncode == 0 else f"{both}exit {p.returncode}: {(p.stderr or '')[:200]}")


def research_login_failure(text: str, err: str) -> str:
    """The login error a FAILED research run died on, else ''. A clean exit
    is never a login failure, whatever its text says."""
    if not err:
        return ""
    for line in reversed(f"{text}\n{err}".splitlines()):
        if RESEARCH_LOGIN_RE.search(line):
            return line.strip()[:200]
    return ""


def alert_login_failure(state: dict, why: str, due: List[str], est: Dict[str, float],
                        now_ts: float) -> bool:
    """Email a research login failure: on the first failed run, then every
    RESEARCH_LOGIN_REALERT_H while it lasts (state["research_login"]; a send
    that fails is retried next run). True when an email went out."""
    rec = state.setdefault("research_login", {"first": now_ts})
    last = rec.get("alerted")
    if last is not None and now_ts - float(last) < RESEARCH_LOGIN_REALERT_H * 3600:
        return False
    since = datetime.fromtimestamp(float(rec["first"]), timezone.utc)
    lines = [f"The family watch's research run cannot log in to Claude Code "
             f"(failing since {since:%Y-%m-%d %H:%M}Z):",
             f"  {why}",
             "",
             f"Nothing gets researched until the login works. Waiting ({len(due)}):"]
    lines += [f"  - {k}  (~${est.get(k, 0.0):.2f}/day, pool proxy)" for k in due]
    if research_token():
        fix = ("Fix: the research token in " + RESEARCH_TOKEN_FILE + " was rejected "
               "(expired or revoked). In a terminal run `claude setup-token`, sign "
               "in, and paste the new token over the file's contents.")
        if RESEARCH_FELL_BACK:
            fix += (" The stored login was tried next and failed too: run `claude`, "
                    "then /login, to bring that back as well.")
    else:
        fix = ("Fix: open a terminal, run `claude`, and sign in again with /login. "
               "Sturdier: run `claude setup-token` and paste its one-year token into "
               + RESEARCH_TOKEN_FILE + " -- the research runs then use that instead.")
    lines += ["", fix,
              "The watch runs the WinGet claude.exe as this Windows user; its next run "
              "(every 30 min) retries on its own. Test any time: python "
              "imm_family_watch.py --check-login",
              f"This repeats every {RESEARCH_LOGIN_REALERT_H:g}h while the login "
              f"keeps failing. Log: run-logs\\incentive-mm\\family-watch.log"]
    if not imm.Alerter("IMM-WATCH", live=True).send_message(
            "\n".join(lines), "IMM-WATCH research DOWN: Claude Code login failed"):
        return False
    rec["alerted"] = now_ts
    return True


def token_renewal_due(state: dict, now_ts: float) -> Optional[float]:
    """The token file's age in days when a renewal reminder is due, else None."""
    if not research_token():
        return None
    try:
        age = (now_ts - os.path.getmtime(RESEARCH_TOKEN_FILE)) / 86400
    except OSError:
        return None
    last = state.get("token_reminded")
    if age < RESEARCH_TOKEN_RENEW_DAYS or (
            last is not None and now_ts - float(last) < RESEARCH_TOKEN_REMIND_DAYS * 86400):
        return None
    return age


def remind_token_renewal(state: dict, now_ts: float, dry: bool) -> bool:
    """Email the renewal reminder when due. True when an email went out."""
    age = token_renewal_due(state, now_ts)
    if age is None:
        return False
    body = (f"The family watch's research token ({RESEARCH_TOKEN_FILE}) was saved "
            f"{age:.0f} days ago, and `claude setup-token` tokens last a year. Renew it "
            f"before it lapses: in a terminal run `claude setup-token`, sign in, and "
            f"paste the new token over the file's contents. Then test it: python "
            f"imm_family_watch.py --check-login\n"
            f"This repeats weekly until the file is replaced.")
    log("[WATCH] research token renewal due:\n" + body)
    if dry or not imm.Alerter("IMM-WATCH", live=True).send_message(
            body, "IMM-WATCH renew the research token"):
        return False
    state["token_reminded"] = now_ts
    return True


def check_login() -> int:
    """--check-login: one tiny run on the research login, so a new token can
    be tested without waiting for a target. Prints OK or the error; 0 = OK."""
    auth = research_auth()
    text, cost, err = run_research("Reply with the single word OK. Use no tools.")
    if err or "OK" not in (text or ""):
        why = research_login_failure(text, err) or err or (text or "")[-200:]
        print(f"research login FAILED via {auth}: {why}")
        return 1
    if RESEARCH_FELL_BACK:
        # the token is what this check is for: a working fallback is not a pass
        print(f"research login: the token file's token was REJECTED; the stored login works, "
              f"so runs fall back to it (${cost:.2f}). Replace the token.")
        return 1
    print(f"research login OK via {auth} (${cost:.2f})")
    return 0


def prune_research(rstate: Dict[str, dict], targets: Dict[str, dict],
                   now_ts: float) -> Dict[str, dict]:
    """The research records to keep: every current target's (stamped seen
    now), and an absent one's for STATE_GRACE_HOURS after it was last seen --
    a judgment call must not be re-researched because a bot restart hid its
    gap for a run."""
    out = {}
    for k, v in rstate.items():
        if k in targets:
            out[k] = dict(v, seen=now_ts)
        elif now_ts - float(v.get("seen") or v.get("last") or 0) < STATE_GRACE_HOURS * 3600:
            out[k] = v
    return out


def requeue_old_rules(rstate: Dict[str, dict], targets: Dict[str, dict]) -> List[str]:
    """An election target research gave up on under rules before
    RESEARCH_RULES -- a judgment call (2026-11-10: "not a vote", which the
    not-a-vote test now judges for safety instead), or the attempt cap (its
    verdicts unread until 201ffda) -- gets fresh tries under these, once:
    the new record carries the stamp. Returns a note per target."""
    notes = []
    for k, r in list(rstate.items()):
        if (targets.get(k) or {}).get("kind") != "election" or r.get("rules") == RESEARCH_RULES:
            continue
        n = int(r.get("attempts") or 0)
        if r.get("status") != "judgment" and n < RESEARCH_MAX_ATTEMPTS:
            continue
        notes.append(f"{k}: asked again under the {RESEARCH_RULES} rules (was "
                     f"{r.get('status')} after {n} tr{'y' if n == 1 else 'ies'}: "
                     f"{str(r.get('note') or '')[:90]})")
        rstate[k] = {"attempts": 0, "rules": RESEARCH_RULES,
                     "seen": r.get("seen") or r.get("last")}
    return notes


def target_fixed(t: dict) -> bool:
    """Whether a research target's row / start time is now in place."""
    ev = t["event"]
    if t["kind"] == "election":
        return imm.election_cutoff_utc(ev) is not None
    if t["kind"] == "recheck":
        # re-stamped since the target was made, or a voting day replaced it
        row = imm.election_term_end_row(ev)
        if row is None:
            return imm.election_cutoff_utc(ev) is not None
        return row[4] > float(t.get("checked") or 0.0)
    if t["kind"] == "award":
        return not imm.awards_needs_row(ev)
    if t["kind"] in ("start", "powerslap", "marathon", "date"):
        return ev in imm.EVENT_START_OVERRIDES
    return False


def apply_results(rstate: Dict[str, dict], due: List[str], targets: Dict[str, dict],
                  res: Dict[str, dict], err: str, now_ts: float) -> List[str]:
    """Record one research run for each due target. A target the RESULT_JSON
    line does not cover is checked against the rows themselves (2026-10-10
    02:24Z: the run wrote KXALBERTAREFS and KXCZECHSENATE but printed no
    result line, and all 8 were filed "unresolved -- no result"): a row in
    place is "written"; otherwise the run failed for it -- "error", retried
    after RESEARCH_ERROR_RETRY_H. Results are matched by match_results (a
    bare-event key counts, 2026-11-10); a key no target took is noted."""
    imm.load_election_dates_extra()
    imm.load_awards_dates_extra()
    imm.load_file_event_overrides()
    matched, unmatched = match_results(res, due, targets)
    notes = []
    for k in due:
        r = rstate.setdefault(k, {})
        r["attempts"] = int(r.get("attempts") or 0) + 1
        r["last"] = r["seen"] = now_ts
        r["rules"] = RESEARCH_RULES
        got = matched.get(k) or {}
        status = str(got.get("status") or "").strip().lower().replace("judgement", "judgment")
        note = str(got.get("note") or "")
        if status == "unsafe" and targets[k]["kind"] not in ("election", "recheck"):
            status = "judgment"           # the not-a-vote test is for election markets
        if status not in ("written", "unsafe", "judgment", "unresolved"):
            if target_fixed(targets[k]):
                status, note = "written", "row in place after the run (no result line)"
            else:
                status, note = "error", (err or "no result line for this target")
        r["status"], r["note"] = status, note[:300]
        notes.append(f"{k}: {status} -- {r['note']}")
    if unmatched:
        notes.append(f"research: RESULT_JSON keys that matched no target: "
                     f"{', '.join(map(str, unmatched[:8]))}")
    return notes


ONE_PERSON_NOTE = "ONE PERSON DECIDES"


def one_person_judged(rstate: Dict[str, dict], due: List[str], targets: Dict[str, dict],
                      now_ts: float) -> List[str]:
    """ONE PERSON DECIDES (Jack 2026-12-02, after KXRINERDROPOUT-27): a due
    election target whose Kalshi title says one person decides it (runs, drops
    out, seeks a term, resigns, endorses: imm_rows.ONE_PERSON_RE) and names no
    vote (_VOTE_RE) is a judgment call by rule -- taken out of `due` with no
    research run, and never asked again; the watch calls it DON'T QUOTE. A
    title that cannot be read is left to research. Returns a note per target."""
    notes = []
    if not imm_rows.NONVOTE_ONE_PERSON:
        return notes
    for k in list(due):
        t = targets[k]
        if t.get("kind") != "election":
            continue
        try:
            title = imm_rows.kalshi_title(t["event"])
        except Exception:                            # noqa: BLE001 - research reads it
            continue
        w = imm_rows.one_person_word(title)
        if not w or _VOTE_RE.search(title):
            continue
        due.remove(k)
        r = rstate.setdefault(k, {})
        r.update(attempts=int(r.get("attempts") or 0) + 1, last=now_ts, seen=now_ts,
                 rules=RESEARCH_RULES, status="judgment",
                 note=(f"{ONE_PERSON_NOTE} (\"{w}\" in {title.strip(' |')[:100]!r}): "
                       f"insiders know first -- not quoted (Jack 2026-12-02)"))
        notes.append(f"{k}: judgment -- {r['note']}")
    return notes


def research_pass(client, gaps: dict, state: dict, dry: bool,
                  upcoming: Optional[list] = None) -> Tuple[Dict[str, dict], List[str]]:
    """Collect targets, research the due ones, update state["research"].
    Returns (targets, summary lines). `upcoming`: the run's upcoming program
    rows (read here when not given)."""
    now_ts = time.time()
    if upcoming is None:
        upcoming = fetch_upcoming(client)
    targets = research_targets(client, gaps, datetime.now(timezone.utc), dry,
                               upcoming=upcoming,
                               date_events=date_research_events(state, now_ts))
    rstate = prune_research(state.get("research") or {}, targets, now_ts)
    notes = requeue_old_rules(rstate, targets)
    pools = event_pools(ifa.fetch_active_programs(client)) if targets else {}
    for ev, v in upcoming_pools(upcoming).items():   # an upcoming target pays soon
        pools[ev] = pools.get(ev, 0.0) + v
    est = {k: pools.get(t["event"], 0.0) * GAP_CAPTURE for k, t in targets.items()}
    due = research_due(rstate, targets, now_ts, est)
    if due and RESEARCH_ENABLE and not dry:
        notes += one_person_judged(rstate, due, targets, now_ts)
    if due and RESEARCH_ENABLE and not dry:
        items = [(k, targets[k], imm_rows.lookup(targets[k]["event"]).replace("\n", " / ")[:900])
                 for k in due]
        auth = research_auth()
        text, cost, err = run_research(research_prompt(items))
        res = parse_research(text)
        if RESEARCH_FELL_BACK:
            notes.append("research: " + claude_login.FELL_BACK)
        login = "" if res else research_login_failure(text, err)
        if login:
            # nothing was researched: no target spends a try, all stay due
            notes.append(f"research: LOGIN FAILED via {auth} ({login}); "
                         f"{len(due)} target(s) wait")
            if alert_login_failure(state, login, due, est, now_ts):
                notes.append("research: login failure emailed")
        else:
            state.pop("research_login", None)
            if not res:
                notes.append(f"research: no RESULT_JSON line; ends {(text or err)[-240:]!r}")
            notes += apply_results(rstate, due, targets, res, err, now_ts)
            notes.append(f"research: {len(due)} target(s), ${cost:.2f}"
                         + (f", {err}" if err else "") + f" [{auth}]")
    elif due:
        notes.append(f"research due ({'dry' if dry else 'disabled'}): {', '.join(due)}")
    state["research"] = rstate
    return targets, notes


MODEL_PASS_ERR_HOURS = 24.0


def model_coverage_pass(progs: Dict[str, dict], state: dict, dry: bool,
                        summary: List[str], upcoming: Optional[list] = None) -> None:
    """Pass 5 (Jack 2026-10-09): every paying market in a per-entity-modeled
    family must be modeled (imm_model_coverage). A gap is emailed on first
    sight and re-sent daily while open; the pass's own failure is emailed
    too (at most daily), so a broken check can never go quiet. Since
    2026-11-18 ("Yes, build them") the markets of UPCOMING programs are
    checked too, so a new city / entity / strike is modeled before its
    program starts instead of sitting dark (fail-closed) after it."""
    now_ts = time.time()
    try:
        markets = dict(progs)
        for p in upcoming or []:
            t = str(p.get("market_ticker") or "")
            if t and t not in markets:
                markets[t] = p
        gaps = mcov.find_gaps(markets, now_ts)
        first = "model_gaps" not in state
        due_m, state["model_gaps"] = mcov.due(state.get("model_gaps") or {}, gaps,
                                              now_ts, baseline_once=first)
        if due_m:
            track = family_track(load_dashboard())
            subject, text = mcov.body(due_m, call=lambda g: model_gap_call(g, track))
            log("[WATCH] model coverage alert:\n" + text)
            if not dry:
                imm.Alerter("IMM-WATCH", live=True).send_message(text, subject)
        summary.append(f"model gaps {len(gaps)}, alerted {len(due_m)}")
    except Exception as e:                           # noqa: BLE001 - emailed below
        log(f"[WATCH] ! model coverage pass failed: {e!r}")
        last = state.get("model_pass_err_sent") or 0
        if not dry and now_ts - float(last) >= MODEL_PASS_ERR_HOURS * 3600:
            imm.Alerter("IMM-WATCH", live=True).send_message(
                f"The IMM family watch's model coverage pass failed: {e!r}\n"
                f"Until it is fixed, new markets that are not modeled are NOT "
                f"being reported. Log: run-logs\\incentive-mm\\family-watch.log",
                "IMM-WATCH model coverage pass FAILED")
            state["model_pass_err_sent"] = now_ts


def release_calendar_pass(client, new_series: List[Tuple[str, str]], state: dict,
                          dry: bool, summary: List[str]) -> None:
    """Pass 6 (Jack 2026-10-22): keep the release pause's calendar current
    (imm_release_calendar.run) and email a report left with no upcoming date;
    the pass's own failure is emailed too (at most daily)."""
    now_ts = time.time()
    try:
        line, mail = irc.run(client, new_series, state.setdefault("release_cal", {}), dry)
        if mail:
            subject, text = mail
            log("[WATCH] release calendar alert:\n" + text)
            if not dry:
                imm.Alerter("IMM-WATCH", live=True).send_message(text, subject)
        summary.append(line)
    except Exception as e:                           # noqa: BLE001 - emailed below
        log(f"[WATCH] ! release calendar pass failed: {e!r}")
        last = state.get("release_cal_err_sent") or 0
        if not dry and now_ts - float(last) >= MODEL_PASS_ERR_HOURS * 3600:
            imm.Alerter("IMM-WATCH", live=True).send_message(
                f"The IMM family watch's release calendar pass failed: {e!r}\n"
                f"Until it is fixed, release dates are not being looked up and a "
                f"report with no upcoming date is NOT being reported. Log: "
                f"run-logs\\incentive-mm\\family-watch.log",
                "IMM-WATCH release calendar pass FAILED")
            state["release_cal_err_sent"] = now_ts


def size_test_pass(state: dict, dry: bool, summary: List[str]) -> None:
    """Pass 7 (Jack 2026-10-22: "Split test"): score the base size split
    test once an ET day (imm_size_test_report.run) -- its stop rule and its
    day-7 / final emails; the pass's own failure is emailed too (at most
    daily)."""
    now = datetime.now(timezone.utc)
    st = state.setdefault("size_test", {})
    if not istr.due(st, now):
        return
    try:
        line, mail = istr.run(load_dashboard(), st, dry, now)
        if mail:
            subject, text = mail
            log("[WATCH] size test:\n" + text)
            if not dry:
                imm.Alerter("IMM-WATCH", live=True).send_message(text, subject)
        if line:
            summary.append(line)
    except Exception as e:                           # noqa: BLE001 - emailed below
        log(f"[WATCH] ! size test pass failed: {e!r}")
        last = state.get("size_test_err_sent") or 0
        if not dry and now.timestamp() - float(last) >= MODEL_PASS_ERR_HOURS * 3600:
            imm.Alerter("IMM-WATCH", live=True).send_message(
                f"The IMM family watch's size test pass failed: {e!r}\n"
                f"Until it is fixed the 1.5x split test is NOT scored and its stop rule "
                f"is NOT enforced (stop it by hand: create run-logs\\incentive-mm\\"
                f"{imm.SIZE_TEST_STOP_FILE}). Log: run-logs\\incentive-mm\\family-watch.log",
                "IMM-WATCH size test pass FAILED")
            state["size_test_err_sent"] = now.timestamp()


def ca_settled_pass(progs: dict, state: dict, dry: bool, summary: List[str]) -> None:
    """Pass 8 (Jack 2026-11-01: "Yes, both"): the Carbon Arc settled-strike
    DRY RUN (ca_settled_dry.run_pass) -- logs what the mode would rest and
    its estimated reward; places nothing. The pass's own failure is emailed
    (at most daily)."""
    now = datetime.now(timezone.utc)
    try:
        res = csd.run_pass(progs, now=now, dry=dry)
        summary.append(csd.summary_line(res))
    except Exception as e:                           # noqa: BLE001 - emailed below
        log(f"[WATCH] ! ca settled pass failed: {e!r}")
        last = state.get("ca_settled_err_sent") or 0
        if not dry and now.timestamp() - float(last) >= MODEL_PASS_ERR_HOURS * 3600:
            imm.Alerter("IMM-WATCH", live=True).send_message(
                f"The IMM family watch's Carbon Arc settled-strike dry run failed: {e!r}\n"
                f"Nothing trades on it; until it is fixed the dry run logs nothing. "
                f"Log: run-logs\\incentive-mm\\family-watch.log",
                "IMM-WATCH Carbon Arc dry run pass FAILED")
            state["ca_settled_err_sent"] = now.timestamp()


def _load_state() -> dict:
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1, sort_keys=True)
    os.replace(tmp, STATE_FILE)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry", action="store_true", help="report only: no writes, no email")
    ap.add_argument("--no-enroll", action="store_true")
    ap.add_argument("--no-date", action="store_true")
    ap.add_argument("--no-research", action="store_true")
    ap.add_argument("--no-alert", action="store_true")
    ap.add_argument("--no-model", action="store_true", help="skip pass 5 (model coverage)")
    ap.add_argument("--no-calendar", action="store_true", help="skip pass 6 (release calendar)")
    ap.add_argument("--no-size-test", action="store_true", help="skip pass 7 (size split test)")
    ap.add_argument("--no-ca-settled", action="store_true",
                    help="skip pass 8 (Carbon Arc settled-strike dry run)")
    ap.add_argument("--check-login", action="store_true",
                    help="test the research login with one tiny run, then exit")
    args = ap.parse_args(argv)
    if args.check_login:
        return check_login()
    t0 = time.time()
    client = ieo.build_client()
    summary = []
    new_state_series: List[Tuple[str, str]] = []   # for pass 6's calendar check
    # the dashboard, read once a run and only when wanted
    dash_box: Dict[str, object] = {}

    def dash_get():
        if "D" not in dash_box:
            dash_box["D"] = load_dashboard()
        return dash_box["D"]
    if not args.no_enroll:
        try:
            enrolled, review = ieo.enroll_new_series(client, dry=args.dry, dash_get=dash_get)
            for s, why, sample in enrolled:
                log(f"[WATCH] enrolled {s} [{why}] e.g. {sample}")
            new_state_series = [(s, sample) for s, why, sample in enrolled
                                if why == ieo.GRADUATE_AUTO_WHY["econstate"]]
            summary.append(f"enrolled {len(enrolled)}")
        except Exception as e:
            log(f"[WATCH] ! enroll pass failed: {e!r}")
        # POLITICS: NEWS-DRIVEN OUT (2026-11-28): the members' tapes and fills
        try:
            pn_out = politics_news.review(client, dry=args.dry)
            if pn_out:
                for s_, e_ in sorted(pn_out.items()):
                    # a 3h PAUSE since 2026-11-30 (an "until"), else out for good
                    word = f"paused to {e_['until']}" if e_.get("until") else "out"
                    log(f"[WATCH] politics news-driven {word}: {s_} -- {e_.get('why')}")
                summary.append(f"politics out/paused {len(pn_out)}")
        except Exception as e:
            log(f"[WATCH] ! politics news review failed: {e!r}")
        # NAMED EVENTS STAND DOWN 24H ON NEWS (2026-12-02): Ebola, H5N1
        try:
            ne_out = politics_news.review_named_events(client, dry=args.dry)
            for ev_, e_ in sorted(ne_out.items()):
                log(f"[WATCH] named event news stand-down to {e_['until']}: {ev_} "
                    f"-- {e_.get('why')}")
            if ne_out:
                summary.append(f"named events stood down {len(ne_out)}")
        except Exception as e:
            log(f"[WATCH] ! named event news review failed: {e!r}")
    progs = ifa.fetch_active_programs(client)
    # the upcoming programs, read once for research, the alert and model
    # coverage (UPCOMING ALERTS, 2026-11-18)
    upcoming = fetch_upcoming(client)
    state = _load_state()
    try:
        n = load_event_map(client, progs, state)
        if n:
            log(f"[WATCH] event map: read {n} ambiguous market ticker(s)")
    except Exception as e:
        log(f"[WATCH] ! event map read failed ({e!r}); rsplit keys kept")
    if not args.no_date:
        try:
            dated = date_us_general(client, progs, args.dry)
            for ev, added, msg in dated:
                log(f"[WATCH] {'dated' if added else 'undated'} {ev}: {msg}")
            summary.append(f"dated {sum(1 for _, a, _ in dated if a)}")
        except Exception as e:
            log(f"[WATCH] ! dating pass failed: {e!r}")
    try:
        with open(imm.CONFIG_GAPS_FILE, encoding="utf-8") as f:
            gaps = (json.load(f) or {}).get("gaps") or {}
    except (OSError, ValueError):
        gaps = {}
    gaps = live_gaps(gaps)
    targets: Dict[str, dict] = {}
    if not args.no_research:
        try:
            targets, notes = research_pass(client, gaps, state, args.dry, upcoming=upcoming)
            for n in notes:
                log(f"[WATCH] {n}")
            summary.append(f"research targets {len(targets)}")
        except Exception as e:
            log(f"[WATCH] ! research pass failed: {e!r}")
        try:
            if remind_token_renewal(state, time.time(), args.dry):
                summary.append("token renewal reminded")
        except Exception as e:
            log(f"[WATCH] ! token renewal check failed: {e!r}")
    if not args.no_alert:
        trial_ran = False
        try:
            audit = ifa.run_audit(client, progs)
            if "baseline_not_allowed" not in state:      # first run: today's
                state["baseline_not_allowed"] = sorted(audit["not_allowed"])
                state["baseline_at"] = datetime.now(timezone.utc).isoformat()
            baseline = set(state["baseline_not_allowed"])
            # one offline bot for the trial screens, the upcoming verdicts and
            # the estimates
            bots: Dict[str, object] = {}

            def make_bot(c):
                if "bot" not in bots:
                    bots["bot"] = _estimator(c)
                return bots["bot"]
            on_trial: set = set()
            try:
                trial_ran = True
                on_trial, tnotes = trial_pass(client, audit["not_allowed"], state, args.dry,
                                              dash_get, progs=progs, make_bot=make_bot)
                for n in tnotes:
                    log(f"[WATCH] {n}")
                if on_trial:
                    summary.append(f"QUOTE trials on {len(on_trial)}")
            except Exception as e:
                log(f"[WATCH] ! QUOTE trial pass failed: {e!r}")
            items = gap_items(progs, gaps, audit["not_allowed"], baseline, targets)
            hold_researched(items, targets, state, time.time())
            n_up = 0
            try:
                up_items = upcoming_alert_items(client, upcoming, progs, targets, state,
                                                baseline, datetime.now(timezone.utc),
                                                make_bot=make_bot)
                for k, it in up_items.items():
                    if k not in items:                   # a live item wins
                        items[k] = it
                        n_up += 1
            except Exception as e:
                log(f"[WATCH] ! upcoming alert items failed ({e!r}); live items only")
            # THE INFO-RISK GATE (2026-12-03): a held series pages nobody
            dropped = drop_info_risk_held(items)
            if dropped:
                log(f"[WATCH] info-risk gate: {len(dropped)} held item(s) left to the Monday "
                    f"list: {', '.join(sorted(dropped)[:15])}"
                    + (f" (+{len(dropped) - 15})" if len(dropped) > 15 else ""))
            try:
                fleet = drop_crypto_fleet(items, time.time())
                if fleet:
                    log(f"[WATCH] crypto bots quote {len(fleet)} new paying series, left out: "
                        f"{', '.join(sorted(fleet))}")
            except Exception as e:
                log(f"[WATCH] ! crypto bot check failed ({e!r}); their series kept")
            try:
                for n in hold_for_writers(items, state, time.time()):
                    log(f"[WATCH] {n}")
            except Exception as e:
                log(f"[WATCH] ! writer hold failed ({e!r}); weather items unheld")
            try:
                for n in real_estimates(client, items, progs, state, time.time(),
                                        make_bot=make_bot):
                    log(f"[WATCH] {n}")
            except Exception as e:
                log(f"[WATCH] ! real estimates failed ({e!r}); pool proxy kept")
            due, state["items"] = due_alerts(state.get("items") or {}, items, time.time())
            if due:
                describe(client, due)
                D = dash_get()
                track = family_track(D)
                new_due = {k[4:] for k, _, _ in due if k.startswith("new:")}
                due, parked = park_new_calls(due, on_trial, track, state,
                                             calls_ok=D is not None)
                for n in parked:
                    log(f"[WATCH] {n}")
                if due:
                    subject, body = alert_body(due, quote_state_of(D), track)
                    log("[WATCH] alert:\n" + body)
                    if not args.dry:
                        imm.Alerter("IMM-WATCH", live=True).send_message(body, subject)
                if not args.dry:
                    # a new family is sent (or parked) once, then joins the baseline
                    state["baseline_not_allowed"] = sorted(baseline | new_due)
            dash_box.clear()
            summary.append(f"tracking {len(items)} ({n_up} upcoming), alerted {len(due)}")
        except Exception as e:
            log(f"[WATCH] ! alert pass failed: {e!r}")
        if not trial_ran:
            # the budgets are checked, and an unchecked trial paused, when the
            # audit failed too: no call, only the budget (r4 2026-12-05: the
            # trial pass ran only after the audit read)
            try:
                _on, tnotes = trial_pass(client, {}, state, args.dry, dash_get, progs=progs,
                                         budget_only=True)
                for n in tnotes:
                    log(f"[WATCH] {n}")
            except Exception as e:
                log(f"[WATCH] ! QUOTE trial budget pass failed: {e!r}")
        try:
            sent = info_risk_weekly(progs, state, args.dry)
            if sent:
                summary.append("info-risk Monday list" + (" (dry)" if args.dry else " sent"))
        except Exception as e:
            log(f"[WATCH] ! info-risk Monday list failed: {e!r}")
    if not args.no_model:
        model_coverage_pass(progs, state, args.dry, summary, upcoming=upcoming)
    if not args.no_calendar:
        release_calendar_pass(client, new_state_series, state, args.dry, summary)
    if not args.no_size_test:
        size_test_pass(state, args.dry, summary)
    if not args.no_ca_settled:
        ca_settled_pass(progs, state, args.dry, summary)
    if not args.dry:
        _save_state(state)
    log(f"[WATCH] {', '.join(summary)} ({time.time() - t0:.0f}s"
        f"{', dry' if args.dry else ''})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
