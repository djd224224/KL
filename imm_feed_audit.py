"""Read-only audit: every event with ACTIVE incentive programs that
incentive_mm would exclude, with the exclusion reason.

Run after any resolver/cutoff/allowlist change, or when an event "should be
quoting but isn't". Catches the whole class of miss at once instead of waiting
for one to be noticed (2026-07-19: CONNPHX team-code mismatch and postponed
NYDAL were both invisible in the bot's logs — no-program and pre-dropped
markets never reach the skips dict).

Two checks added 2026-08-22 (the KXTEMPMIAH incident, Jack "add a check into
sweeper to pickup other markets like this"):
  * UNEARNABLE — a program whose ENTIRE reward period starts after the bot's
    midnight-fallback cutoff. The bot cannot earn a cent of it at any point in
    the market's life; the generic "cutoff passed" line made this read like a
    normal late-day daily. Signature of an hourly/close-anchored series
    missing its per-series override (Kalshi relaunched hourly temp as
    Miami-only 2026-08-15; KXTEMPMIAH wasn't in IMM_TEMP_SERIES, so the
    ticker date parsed as midnight ET and every market arrived pre-dead,
    invisibly, for a week).
  * absent-family footer — enrolled close-anchored series (IMM_TEMP_SERIES /
    IMM_AQI_SERIES families) with NO active programs in the feed. Kalshi
    ended the 5-city hourly-temp programs after Aug 4 and the bot went
    silently dark on its top reward family for 16 days; nothing alerted
    because gaps tooling only ranks markets that HAVE programs.
Plus a not-allowed leaderboard (same day): top paying families the allowlist
excludes — deliberate exclusions, but listed so a NEW family is visible the
day Kalshi lights it up (2026-08-20: 11 KXAVGT weekly-average-temp stations
appeared at ~$2,600/day of pool and nothing surfaced them).

SCHEDULED FOLD (Jack 2026-08-22 "isnt there a daily sweeper? fold into
that"): imm_earnings_overrides.py (the 6:45a/12:45p/4:45p ET task) calls
delta_for_email() each run — NEW findings versus feed_audit_state.json become
ACTION lines in that task's email; a one-line current-state summary goes in
its run summary (overrides_last_runs.json). The state file holds the
CURRENT finding sets, so a fixed item drops out and a regression re-pings;
not-allowed families ping once when they first cross NEW_FAMILY_MIN_DPD.

ABSENT WAITS 72 H (2026-12-13, Jack forwarded the Sunday ACTION email "4
enrolled families left the feed"): an enrolled family pings only once it has
been out of the feed ABSENT_ALARM_H hours running (state: absent_since). The
Vercel spend + ZAI ladders (KXGOOGVSPEND, KXOSSPEND, KXZAIVREQ, KXZAIVSPEND)
have no programs from Sunday 00:00 ET to Monday or Tuesday 18:00Z every week:
gaps of 37-61 h. Each Sunday since their 11/14 launch (11/15, 11/22, 11/29,
12/06, 12/13) the 6:45 run sent that as "rewards ended", and the bot was
quoting them again 90 s after the programs came back (12/07 18:02Z). A
family whose rewards really end still pings, 72 h late against the 16 days
the Aug-4 class went unseen.

A FINDING THAT NEEDS NO ANSWER IS A NOTE, NOT AN ASK (2026-12-30, Jack: "Yes",
to "Should I fix the alert?"). That morning's ACTION email named 11 families and
none needed him: two were due back that afternoon, seven had paid us under $1 a
day, two his own rules keep out. NOTED, NOT ASKED below has the three rules and
their off switches.

Usage:  python imm_feed_audit.py           # full report to stdout
Output: one line per excluded-but-paying event; silence below the header means
        nothing is being missed.
"""
import csv
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import incentive_mm as imm

STATE_FILE = os.path.join(imm.STATUS_DIR, "feed_audit_state.json")
# A newly-seen not-allowed SERIES only pings the sweeper email when its pool
# is at least this many $/day — scraps stay in the CLI leaderboard only. 324
# series cleared $50/day on 2026-08-22, so the bar sits at $300: KXAVGT's
# $500-tier stations (~$745/day each) ping, the $200-tier (~$298) just miss —
# any one ping surfaces its whole family, and the leaderboard shows the rest.
NEW_FAMILY_MIN_DPD = float(os.environ.get("IMM_AUDIT_NEW_FAMILY_MIN_DPD", "300"))
# An enrolled family pings "LEFT the feed" only after this many hours out of
# it in a row (see the docstring): the longest weekly pause seen is 61 h
# (Sunday 05:00Z to Tuesday 18:00Z), which the 3x-a-day runs see as 54 h.
# 0 = ping on the first run that sees it gone (the old rule).
ABSENT_ALARM_H = float(os.environ.get("IMM_AUDIT_ABSENT_ALARM_H", "72"))
# An enrolled family that LEFT the feed is asked about only if Kalshi credited it
# this much a day over the last PAID_DAYS days (NOTED, NOT ASKED). 0 = ask about
# every one. A ledger whose newest credit is over PAID_STALE_D days old says nothing.
MIN_PAID_DPD = float(os.environ.get("IMM_AUDIT_MIN_PAID_DPD", "1"))
PAID_DAYS = 30
PAID_STALE_D = 3


def fetch_active_programs(client) -> dict:
    """market_ticker -> raw program row, for every ACTIVE incentive program."""
    progs = {}
    cursor = None
    while True:
        params = {"status": "active", "limit": 200}
        if cursor:
            params["cursor"] = cursor
        resp = client.get("/incentive_programs", params=params)
        for p in resp.get("incentive_programs") or []:
            progs[p.get("market_ticker", "")] = p
        cursor = resp.get("next_cursor")
        if not cursor:
            break
    return progs


def _dollars_per_day(p) -> float:
    """Mirror of incentive_mm's ranking math (period_reward is centi-cents)."""
    start = imm.parse_iso_utc(p.get("start_date", ""))
    end = imm.parse_iso_utc(p.get("end_date", ""))
    if not start or not end:
        return 0.0
    days = max((end - start).total_seconds() / 86400.0, 1.0 / 24)
    return (p.get("period_reward") or 0) / 10000.0 / days


def fetch_upcoming_programs(client) -> list:
    """The raw rows of every UPCOMING incentive program."""
    rows, cursor = [], None
    while True:
        params = {"status": "upcoming", "limit": 1000}
        if cursor:
            params["cursor"] = cursor
        resp = client.get("/incentive_programs", params=params) or {}
        rows += resp.get("incentive_programs") or []
        cursor = resp.get("next_cursor")
        if not cursor:
            return rows


def launcher_blocks() -> tuple:
    """The prefixes the launcher's IMM_BLOCKLIST adds. The overrides task runs on code
    defaults, so bot._blocked does not know them here. () when they cannot be read."""
    try:
        import imm_launcher_env
        raw = imm_launcher_env.launcher_env().get("IMM_BLOCKLIST") or ""
    except Exception as e:               # noqa: BLE001 -- the audit runs without them
        imm.log(f"! feed audit: the launcher's IMM_BLOCKLIST was not read "
                f"({type(e).__name__}: {str(e)[:120]})")
        return ()
    return tuple(p.strip() for p in raw.split(",") if p.strip())


def block_reason(t: str) -> str:
    """Which block stops `t`, in _blocked's order (imm_why.py's words too)."""
    s = imm.series_of(t)
    if t in getattr(imm, "ENS_SKIP_MARKETS", ()):
        return "an election-night session skips it"
    if imm.earnings_date_series(s):
        return "a company's earnings date: never quoted, nights included (Jack 2026-12-26)"
    if any(t.startswith(p) for p in imm.SERIES_BLOCKLIST_PREFIXES):
        p = next(p for p in imm.SERIES_BLOCKLIST_PREFIXES if t.startswith(p))
        return f"blocklisted by prefix {p}"
    if imm.series_pattern_blocked(s):
        p = next((p.pattern for p in imm.SERIES_BLOCK_PATTERNS if p.fullmatch(s)), "")
        return f"blocklisted by the series pattern {p}" if p else "blocklisted by a series pattern"
    if imm.event_pattern_blocked(t):
        return "blocklisted by an event pattern"
    if imm.far_trial_series(s) and imm.far_trial_ended():
        return f"the far-dated trial, ended ({imm.FAR_TRIAL_OFF_FILE})"
    if imm.company_kpi_series(s) and not imm.far_trial_open(t):
        return ("a company KPI series (blocked): the far-dated trial quotes an event only with a "
                "stop day ahead (IMM_FAR_TRIAL_STOPS)" if imm.far_trial_series(s)
                else "a company KPI series (blocked)")
    if imm.ca_family_blocked(s):
        return "a Carbon Arc family block"
    if s in imm.FREEZE_SERIES:
        return "frozen (FREEZE_SERIES)"
    return "blocked (an ended pilot, or a strike-suffix block)"


def rule_out(bot, t: str, launcher=()) -> str:
    """The standing rule that keeps market `t` out, in words: a block, or the info-risk
    hold. "" = no rule names it; it is only not enrolled."""
    p = next((p for p in launcher if t.startswith(p)), None)
    if p:
        return f"blocklisted by the launcher's prefix {p}"
    if bot._blocked(t):
        return block_reason(t)
    series = imm.series_of(t)
    held = imm.info_risk_held(series)
    if held is not None and not imm.info_risk_hand_listed(series):
        return ("held by the info-risk screen: "
                + str(held.get("why") or held.get("kind") or "one person or office decides it"))
    return ""


def run_audit(client=None, progs=None) -> dict:
    """Collect every check without printing. Returns:
      n_programs      int
      cap_warning     str | None      (MAX_CANDIDATE_BOOKS truncation)
      miss_lines      [str]           (per excluded-but-paying event)
      unearnable      set[str]        (series whose EVERY live event is UNEARNABLE)
      absent          [str]           (enrolled close-anchored, not blocked, no programs)
      not_allowed     {series: $/day} (every not-allowed series, unfiltered)
      ruled_out       {series: rule}  (the not-allowed ones a standing rule keeps
                                      out of every market they pay on, rule_out)
    """
    now = datetime.now(timezone.utc)
    if progs is None:
        progs = fetch_active_programs(client or imm.build_client())

    res = imm.EventStartResolver()
    bot = imm.IncentiveMarketMaker(client=None, live=False)  # _allowed only
    # Every file the bot hot-loads inside refresh_universe, which this audit
    # never calls, by the bot's own list (imm.reload_hot_files, 2026-12-03).
    # Each was once missed here and read as not-allowed or UNEARNABLE: the
    # extra-allow file (KXRAIN, 2026-08-22), the event-start overrides (Jack
    # 2026-10-27: "Yes, fix the feed audit's false UNEARNABLE on
    # KXTRUMPMENTIONB here"), the AS test's daily picks (10/27), the weekend
    # writer's rain-day series (10/31), the Vercel and crypto open families
    # (11/13). Merged by mtime, never written (no client: the crypto family
    # reads its file only).
    imm.reload_hot_files(now)
    # ...and the central-bank family (FINECON_SERIES_PREFIXES, "KXCBD"),
    # which the bot admits from the live programs feed at every refresh
    # (finecon_expand_family, in memory only). Without it every bank past
    # the hand-listed two read as not-allowed, and the family watch built on
    # this audit flagged KXCBDCOLOMBIA / KXCBDTHAILAND / KXCBDCHILE as "a new
    # family" while the bot quoted 3 markets of each (Jack 2026-10-27: "do 1
    # and 2", 1 = fix the watch's false new-family flag on central banks).
    imm.finecon_expand_family(progs)

    by_event = defaultdict(list)
    for t in progs:
        by_event[t.rsplit("-", 1)[0]].append(t)

    # The candidate cap is ANOTHER silent exclusion (sorted by pool $/day,
    # truncated, no skip count): warn when the allowed universe exceeds it.
    cap_warning = None
    n_allowed = sum(1 for t in progs if bot._allowed(t))
    if n_allowed > imm.MAX_CANDIDATE_BOOKS:
        cap_warning = (f"!! WARNING: {n_allowed} allowed program markets > "
                       f"MAX_CANDIDATE_BOOKS={imm.MAX_CANDIDATE_BOOKS} — the "
                       f"lowest-$/day {n_allowed - imm.MAX_CANDIDATE_BOOKS} "
                       f"are being silently truncated (bit the company-metric "
                       f"class 2026-07-22)")

    entries = []            # (event, n markets, series, [status])
    unearn_ev = {}          # event -> series, flagged per event
    renewed = {}            # event -> (status index, text if its series is earnable)
    earnable_series = set()
    for ev_t in sorted(by_event):
        tickers = by_event[ev_t]
        t0 = tickers[0]
        series = imm.series_of(t0)
        if not bot._allowed(t0):
            continue        # deliberate exclusion (fleet blocklists etc.)
        ov = imm.series_override(series)
        if ov and ov.cutoff_from_close_min is not None:
            continue        # close-anchored (hourly weather/AQI): close_time
                            # governs, ticker date meaningless — not auditable
                            # from the program feed alone
        status = []
        # replicate refresh_universe's ticker pre-filter
        mention_family = any(series.endswith(suf)
                             for suf in imm.ALLOW_SERIES_SUFFIXES)
        # ELECTIONS (Jack 2026-10-27: "Yes, fix the feed audit to use the
        # bot's election cutoff for election-family series"): the bot dates
        # the family from its verified ELECTION_DATES row only -- never the
        # ticker string or the resolver -- and stands it down at the start of
        # the voting day (apply_series_cutoff_adjustments). On Israel's voting
        # day Kalshi funded 98 markets from 04:45Z, after the 22:00Z cutoff
        # (00:00 Jerusalem): read as midnight ET off the ticker date, 17
        # series paged UNEARNABLE with the IMM_TEMP_SERIES advice, and the
        # vote's 28JAN01 / 26NOV03 / undated events were missing altogether.
        election = imm.election_series(series)
        pre_exempt = (series.startswith(imm._EARNINGS_PREFIX)
                      or ev_t in imm.EVENT_START_OVERRIDES
                      or series in imm.SCHEDULE_RESOLVED_SERIES
                      # 2026-08-14 listing-date fix: mention-family tickers
                      # always hydrate; trade_cutoff_utc decides from the
                      # market's expiration (not knowable from the feed here)
                      or mention_family
                      or election)
        td = imm.parse_event_date(t0)
        if not pre_exempt and td is not None and now >= td + timedelta(hours=24):
            status.append("PRE-DROPPED(24h ticker rule)")
        resolved = None if election else res.resolve(series, ev_t)
        # An undated earnings call uses the bot's own fallback (ticker date
        # minus EARNINGS_UNDATED_LEAD_DAYS, 2026-09-27), which needs no
        # expiration -- so the feed alone reproduces it exactly.
        earnings = series.startswith(imm._EARNINGS_PREFIX)
        if election:
            # no row -> None: the bot stands the event down (fail closed)
            cutoff = imm.election_cutoff_utc(ev_t)
            hand = imm.EVENT_START_OVERRIDES.get(ev_t)
            if cutoff is not None and hand is not None:
                cutoff = min(cutoff,
                             hand - timedelta(minutes=imm.OVERRIDE_BUFFER_MIN))
        elif resolved is not None:
            cutoff = resolved - timedelta(minutes=imm.EVENT_START_BUFFER_MIN)
        elif earnings:
            cutoff = imm.trade_cutoff_utc(ev_t, None, None)
        else:
            cutoff = td
        # UNEARNABLE: the program's whole period lies at/after the cutoff, so
        # the bot can never earn any of it. Scoped to the midnight-FALLBACK
        # cutoff only — a RESOLVED cutoff preceding a program period is a
        # deliberate stand-down (earnings call-time rule), not a miss — and
        # mention-family events keep their softer listing-date message below.
        pstart = imm.parse_iso_utc((progs.get(t0) or {}).get("start_date", ""))
        if election:
            # The voting-day stand-down is deliberate (Jack 2026-09-28: "quote
            # until election day"), so a program after it is never UNEARNABLE.
            if cutoff is None:
                status.append("no verified election day -- stood down (fail "
                              "closed) until a checked row is added")
            elif cutoff <= now:
                status.append(f"cutoff passed ({cutoff:%m-%d %H:%MZ} "
                              f"election day)")
        # Undated earnings events are NOT "unearnable": the overrides task
        # dates them (and its ACTION email lists the ones it cannot), and the
        # close-anchored diagnosis below would send the reader the wrong way.
        elif earnings and resolved is None:
            if cutoff is not None and cutoff <= now:
                status.append(
                    f"undated earnings call -- stood down {cutoff:%m-%d %H:%MZ} "
                    f"({imm.EARNINGS_UNDATED_LEAD_DAYS:g}d before the ticker "
                    f"date) until imm_earnings_overrides dates it")
        elif (cutoff is not None and resolved is None and not mention_family
                and pstart is not None and pstart >= cutoff):
            unearn_ev[ev_t] = series
            renewed[ev_t] = (len(status), (
                f"cutoff passed ({cutoff:%m-%d %H:%MZ} midnight-fallback; "
                f"Kalshi renewed its program {pstart:%m-%d %H:%MZ}+, after "
                f"the cutoff -- the series' live event is quoted)"))
            status.append(
                f"UNEARNABLE(program {pstart:%m-%d %H:%MZ}+ entirely after "
                f"midnight-fallback cutoff {cutoff:%m-%d %H:%MZ} — "
                f"close-anchored series missing its override? "
                f"IMM_TEMP_SERIES/IMM_AQI_SERIES class)")
        elif cutoff is not None and cutoff <= now:
            if mention_family and resolved is None:
                # a passed ticker date on a mention event may be a LISTING
                # date; the bot's real cutoff needs expected_expiration
                status.append("ticker date passed (mention window — "
                              "expiration governs, see listing-date rule)")
            else:
                status.append(f"cutoff passed ({cutoff:%m-%d %H:%MZ} "
                              f"{'resolved' if resolved else 'midnight-fallback'})")
        if ev_t not in unearn_ev and pstart is not None:
            earnable_series.add(series)
        if status:
            entries.append((ev_t, len(tickers), series, status))

    # UNEARNABLE IS A SERIES VERDICT (Jack 2026-10-11, "yes fix"): Kalshi now
    # renews a market's reward period every day for as long as it is open,
    # so a FINISHED event -- last week's strait transits or KXEOWEEK,
    # yesterday's KXTRUMPAPPROVE read -- carries a fresh period that starts
    # after its cutoff while the bot stands down on purpose. The KXTEMPMIAH
    # class is a series whose EVERY event pays only after its cutoff, so a
    # series counts as UNEARNABLE only when none of its live events has a
    # period starting before its cutoff; the rest read "cutoff passed".
    unearnable = {s_ for s_ in unearn_ev.values() if s_ not in earnable_series}
    miss_lines = []
    for ev_t, n, series, status in entries:
        if ev_t in renewed and series not in unearnable:
            i, txt = renewed[ev_t]
            status = status[:i] + [txt] + status[i + 1:]
        miss_lines.append(f"{ev_t} ({n} mkts, {series}): {'; '.join(status)}")

    # Enrolled close-anchored families (the per-city override lists) with no
    # ACTIVE programs — the 2026-08-04 class: Kalshi ends a family's programs
    # and the bot goes silently dark on it (selection is program-driven, so
    # nothing errors and nothing logs). Hourly programs exist only during
    # their hour (published ~hh:11), so one absent series can be a timing
    # artifact; a family absent across reruns has genuinely lost its rewards.
    prog_series = {imm.series_of(t) for t in progs}
    # A blocked family losing its programs is no miss (2026-10-11: the
    # OpenRouter share family, blocklisted since 10/09, kept pinging).
    launcher = launcher_blocks()
    absent = sorted(s for s, ov in imm.SERIES_OVERRIDES.items()
                    if ov.cutoff_from_close_min is not None
                    and s not in prog_series
                    and not f"{s}-99DEC31-X".startswith(launcher)
                    and not bot._blocked(f"{s}-99DEC31-X"))

    # NOT-ALLOWED families by pool $/day — deliberate exclusions, listed so a
    # NEW paying family is visible the day Kalshi lights it up.
    not_allowed = defaultdict(float)
    ruled_out, unruled = {}, set()
    for t, p in progs.items():
        if not bot._allowed(t):
            series = imm.series_of(t)
            not_allowed[series] += _dollars_per_day(p)
            why = rule_out(bot, t, launcher)
            if why:
                ruled_out.setdefault(series, why)
            else:
                unruled.add(series)         # one market no rule names: still a question

    return {"n_programs": len(progs), "cap_warning": cap_warning,
            "miss_lines": miss_lines, "unearnable": unearnable,
            "absent": absent, "not_allowed": dict(not_allowed),
            "ruled_out": {s: w for s, w in ruled_out.items() if s not in unruled}}


def render(a: dict) -> list:
    """The CLI report, one string per line."""
    out = [f"active program markets: {a['n_programs']}"]
    if a["cap_warning"]:
        out += ["", a["cap_warning"]]
    out += ["", "events with programs the bot excludes (blank = no misses):"]
    out += [f"  {l}" for l in a["miss_lines"]] or ["  (none)"]
    if a["absent"]:
        out += ["", "enrolled close-anchored series with NO active programs "
                    "right now (rerun mid-hour before alarming; persistent "
                    "absence = family's rewards ended):"]
        out += [f"  {s}" for s in a["absent"]]
    top = sorted(a["not_allowed"].items(), key=lambda kv: -kv[1])[:10]
    if top:
        out += ["", f"not-allowed series with active programs, top {len(top)} "
                    f"of {len(a['not_allowed'])} by pool $/day (deliberate "
                    f"exclusions — scan for NEW families worth enrolling):"]
        out += [f"  {s:24s} ${d:,.0f}/day" for s, d in top]
    return out


def _absent_hold(absent, st, now):
    """(since, ping, pinged) for the absent-family check. `since` maps each
    absent series to when the runs first saw it gone, `ping` lists the ones
    out ABSENT_ALARM_H hours or more and not yet pinged, and `pinged` is the
    set to save: those still absent that have pinged. A series back in the
    feed drops out of both, so its next absence starts a fresh clock.

    A state from before 2026-12-13 has no absent_since: every series in its
    absent list already pinged under the old rule, so each counts as pinged
    with its clock started at that state's timestamp."""
    prev = st.get("absent_since")
    if isinstance(prev, dict):
        prev_pinged = set(st.get("absent_pinged") or [])
    else:
        legacy = list(st.get("absent") or [])
        prev = {s: st.get("ts") for s in legacy}
        prev_pinged = set(legacy)
    since = {s: imm.parse_iso_utc(prev.get(s) or "") or now for s in absent}
    ping = [s for s in absent if s not in prev_pinged
            and (now - since[s]).total_seconds() >= ABSENT_ALARM_H * 3600]
    pinged = (prev_pinged & set(absent)) | set(ping)
    return since, ping, pinged


# A NEW PAYING FAMILY JACK ALREADY STOPPED IS NOT ASKED ABOUT (R-261223-03; Jack 2026-12-28:
# "Do 2-11"). On 12/27 the ACTION email asked whether to enroll the gas monthly KXAAAGASMAXM
# ($390/day pool): Jack turned gas and diesel off on 11/16 and the bot cuts it by hand
# (_CUT_FUEL_PREFIXES). The stop was already on record, in the bot's own source; the email did
# not read it. imm_ideas.stop_facts is that record (Jack's dated stops in git, the bot's hand
# cuts with his words): a new paying family it covers is named once in the morning line with
# its stop, and is no ask -- not in the ACTION lines, not in the subject. A lookup that fails
# asks as before. IMM_AUDIT_STOPPED_NOT_ASKED=0 asks about every one again.
STOP_LINE_CHARS = 200


def standing_stops(series) -> dict:
    """{series: its stop, in words} for those of `series` a dated stop of Jack's or a hand cut
    of the bot covers. {} when off or when the record cannot be read."""
    series = list(series or [])
    if not series or os.environ.get("IMM_AUDIT_STOPPED_NOT_ASKED", "1").strip() == "0":
        return {}
    try:
        import imm_ideas
        facts, _read = imm_ideas.stop_facts({s: "not in allowlist" for s in series})
    except Exception as e:               # noqa: BLE001 -- the audit asks as before
        imm.log(f"! feed audit: the stop record was not read ({type(e).__name__}: {str(e)[:120]}); "
                f"asking about {len(series)} new famil{'y' if len(series) == 1 else 'ies'} as before")
        return {}
    return {s: str(f["line"]) for s, f in facts.items()
            if s in series and isinstance(f, dict) and f.get("decision") and f.get("line")}


# NOTED, NOT ASKED (Jack 2026-12-30: "Yes", to "Should I fix the alert? These would move to
# the info lines instead of ACTION: families with a new pool already scheduled; families your
# rules already block; families that paid us under $1/day over the past 30 days"). Each is
# named once as a note (delta_for_email's found["quiet"], which the next ACTION email carries):
#   * an enrolled family gone from the feed whose next pool Kalshi has already listed. It is
#     not marked as pinged, so it still asks if that pool never comes.
#     IMM_AUDIT_SCHEDULED_NOT_ASKED=0 asks about it again;
#   * an enrolled family gone from the feed that paid us under MIN_PAID_DPD a day, by Kalshi's
#     own credits. One that has never paid us is only ever a note. IMM_AUDIT_MIN_PAID_DPD=0;
#   * a new paying family that a block or the info-risk screen keeps out of every market it
#     pays on, with the rule named, so a pattern that catches the wrong family shows.
#     IMM_AUDIT_RULED_NOT_ASKED=0.
# A read that fails (the upcoming list, the credits) asks as before.
def scheduled_pools(client, series, now) -> dict:
    """{series: (start, $/day)}: the next pool Kalshi has listed for each of `series`."""
    series = set(series or [])
    if (not series or client is None
            or os.environ.get("IMM_AUDIT_SCHEDULED_NOT_ASKED", "1").strip() == "0"):
        return {}
    try:
        up = imm.IncentiveMarketMaker.upcoming_by_market(fetch_upcoming_programs(client), now)
    except Exception as e:               # noqa: BLE001 -- the audit asks as before
        imm.log(f"! feed audit: the upcoming programs were not read ({type(e).__name__}: "
                f"{str(e)[:120]}); asking about {len(series)} absent "
                f"famil{'y' if len(series) == 1 else 'ies'} as before")
        return {}
    out = {}
    for t, p in up.items():
        s = imm.series_of(t)
        if s in series:
            start, dpd = out.get(s, (p["start"], 0.0))
            out[s] = (min(start, p["start"]), dpd + p["dollars_per_day"])
    return out


def paid_lately(now, path=None):
    """{series: $} Kalshi credited us over the last PAID_DAYS days (reward_credits.csv, pulled
    daily at 07:50 ET). None when it is missing, unreadable or over PAID_STALE_D days behind."""
    path = path or os.path.join(imm.STATUS_DIR, "reward_credits.csv")
    today = now.astimezone(imm.ET).date()
    since = (today - timedelta(days=PAID_DAYS)).isoformat()
    newest, out = "", defaultdict(float)
    try:
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                day = r["credit_date"]
                newest = max(newest, day)
                if day > since:
                    out[imm.series_of(r["event_ticker"])] += float(r["amount"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        imm.log(f"! feed audit: the credits were not read ({type(e).__name__}: {str(e)[:120]}); "
                f"asking as before")
        return None
    if newest < (today - timedelta(days=PAID_STALE_D)).isoformat():
        imm.log(f"! feed audit: the newest credit is {newest or 'none'}; asking as before")
        return None
    return dict(out)


def delta_for_email(state_path=STATE_FILE, client=None, progs=None,
                    save_state=True, found=None, now=None):
    """(action_lines, info_lines) for the sweeper task's email machinery:
    action = findings NEW since the saved state (needs Jack), info = one-line
    current state for the run summary. State stores the CURRENT sets,
    so fixes drop out and regressions re-ping; a --dry caller passes
    save_state=False so it doesn't consume the new-ness edge.

    `found` (a dict, 2026-12-09) gets the NEW findings themselves --
    "unearnable" and "absent" series, "families" as (series, $/day) -- for
    the email's subject: it counted the action LINES ("audit 7 new" for four
    findings) and named none. "quiet" (2026-12-30), only when there are any:
    what this run noted and did not ask about, in words (NOTED, NOT ASKED).

    An absent family is NEW only once it has been out ABSENT_ALARM_H hours
    (_absent_hold, 2026-12-13): Kalshi pauses some families every weekend."""
    now = now or datetime.now(timezone.utc)
    a = run_audit(client=client, progs=progs)
    try:
        with open(state_path, encoding="utf-8") as f:
            st = json.load(f) or {}
    except (OSError, ValueError):
        st = {}

    new_unearn = sorted(a["unearnable"] - set(st.get("unearnable", [])))
    absent_since, new_absent, absent_pinged = _absent_hold(a["absent"], st, now)
    waiting = [s for s in a["absent"] if s not in absent_pinged]
    # NOTED, NOT ASKED: a pool already listed, then a family that hardly paid
    pools = scheduled_pools(client, new_absent, now)
    absent_pinged -= set(pools)                 # it asks if the pool never comes
    new_absent = [s for s in new_absent if s not in pools]
    paid = paid_lately(now) if new_absent and MIN_PAID_DPD > 0 else None
    small = [s for s in new_absent
             if paid is not None and paid.get(s, 0.0) < MIN_PAID_DPD * PAID_DAYS]
    new_absent = [s for s in new_absent if s not in small]
    pool_starts = {s: start.isoformat() for s, (start, _d) in pools.items()}
    noted = st.get("absent_scheduled") or {}
    new_pools = sorted(s for s in pools if noted.get(s) != pool_starts[s])     # once per start
    over = {s: d for s, d in a["not_allowed"].items()
            if d >= NEW_FAMILY_MIN_DPD}
    new_fams = sorted(set(over) - set(st.get("not_allowed", [])),
                      key=lambda s: -over[s])
    stops = standing_stops(new_fams)
    stopped = [s for s in new_fams if s in stops]          # named once below, never asked
    new_fams = [s for s in new_fams if s not in stops]
    rules = ({} if os.environ.get("IMM_AUDIT_RULED_NOT_ASKED", "1").strip() == "0"
             else a.get("ruled_out") or {})
    ruled = [s for s in new_fams if s in rules]
    new_fams = [s for s in new_fams if s not in rules]

    if isinstance(found, dict):
        found.update(unearnable=list(new_unearn), absent=list(new_absent),
                     families=[(s, over[s]) for s in new_fams])
        if stopped:
            found["stopped"] = [(s, over[s]) for s in stopped]
    act = []
    if new_unearn:
        act.append(f"!! FEED AUDIT — UNEARNABLE series: {', '.join(new_unearn)}. "
                   f"Programs pay only inside a window the bot's midnight-"
                   f"fallback cutoff can never touch (the KXTEMPMIAH class): "
                   f"likely a close-anchored series missing its override — "
                   f"add to IMM_TEMP_SERIES / IMM_AQI_SERIES / IMM_AVGT_SERIES "
                   f"or give it a SeriesOverride, then restart.")
        for l in a["miss_lines"]:
            if "UNEARNABLE" in l:
                act.append(f"  {l}")
        act.append("")
    if new_absent:
        gone = ", ".join(f"{s} (gone since {absent_since[s]:%m/%d %H:%MZ})"
                         for s in new_absent)
        act.append(f"FEED AUDIT — enrolled family's programs LEFT the feed "
                   f"{ABSENT_ALARM_H:.0f} h+ ago (the Aug-4 hourly-temp class; "
                   f"bot goes silently dark on it): {gone}. Shorter gaps such "
                   f"as Kalshi's weekend pauses never ping — python "
                   f"imm_feed_audit.py to recheck.")
        act.append("")
    if new_fams:
        act.append(f"FEED AUDIT — new paying famil{'ies' if len(new_fams) > 1 else 'y'} "
                   f"NOT in the allowlist (deliberate until you enroll them):")
        for s in new_fams:
            act.append(f"  {s:24s} ${over[s]:,.0f}/day pool")
        act.append("")

    info = [f"feed-audit: {len(a['unearnable'])} unearnable / "
            f"{len(a['absent'])} enrolled-absent"
            + (f" ({len(waiting)} under {ABSENT_ALARM_H:.0f} h: "
               f"{', '.join(waiting[:4])}{' ...' if len(waiting) > 4 else ''})"
               if waiting else "")
            + f" / {len(over)} not-allowed "
            f"families >= ${NEW_FAMILY_MIN_DPD:,.0f}/day"
            + (f" (top: {max(over, key=over.get)} "
               f"${over[max(over, key=over.get)]:,.0f}/day)" if over else "")]

    def cut(words):
        return words if len(words) <= STOP_LINE_CHARS else words[:STOP_LINE_CHARS - 3] + "..."

    quiet = []
    if new_pools:
        quiet.append("feed-audit: out of the feed with the next pool already listed, so not "
                     "asked: "
                     + "; ".join(f"{s} back {pools[s][0].astimezone(imm.ET):%m/%d %H:%M} ET "
                                 f"(${pools[s][1]:,.0f}/day pool)" for s in new_pools))
    if small:
        quiet.append(f"feed-audit: programs left the feed {ABSENT_ALARM_H:.0f} h+ ago, under "
                     f"${MIN_PAID_DPD:g}/day paid to us over {PAID_DAYS} days, so not asked: "
                     + "; ".join(f"{s} ${paid.get(s, 0.0):,.2f} in all" for s in small))
    if ruled:
        quiet.append("feed-audit: newly paying and kept out by your rules, so not asked: "
                     + "; ".join(f"{s} ${over[s]:,.0f}/day pool -- {cut(rules[s])}"
                                 for s in ruled))
    if stopped:
        quiet.append("feed-audit: newly paying and already stopped by you, so not asked: "
                     + "; ".join(f"{s} ${over[s]:,.0f}/day pool -- DON'T QUOTE: {cut(stops[s])}"
                                 for s in stopped))
    info += quiet
    if quiet and isinstance(found, dict):
        found["quiet"] = list(quiet)

    if save_state:
        try:
            with open(state_path, "w", encoding="utf-8") as f:
                json.dump({"ts": now.isoformat(),
                           "unearnable": sorted(a["unearnable"]),
                           "absent": a["absent"],
                           "absent_since": {s: absent_since[s].strftime("%Y-%m-%dT%H:%M:%SZ")
                                            for s in a["absent"]},
                           "absent_pinged": sorted(absent_pinged),
                           "absent_scheduled": pool_starts,
                           "not_allowed": sorted(over)}, f, indent=1)
        except OSError as e:
            info.append(f"feed-audit: state save FAILED ({e}) — "
                        f"next run will re-ping the same findings")
    return act, info


def main() -> int:
    print("\n".join(render(run_audit())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
