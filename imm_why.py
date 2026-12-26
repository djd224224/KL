#!/usr/bin/env python3
"""WHY IS IT DARK? (Jack 2026-12-03: "Build P1 and P3" -- P3 of the
hand-intervention study, "every dark market says why". In the four weeks to
12/03 he asked why a market was dark 93 times; in 44% of the asks the bot was
right by his own rules and only never said why.)

    python imm_why.py KXFOO-26DEC31-T5     # one market: each step, the binding reason, the cheapest fix
    python imm_why.py KXFOO-26DEC31        # an event: one line per screened market
    python imm_why.py KXFOO                # a series: one line per screened market
    python imm_why.py --dark               # every admitted market with a program resting nothing 30+ min
    python imm_why.py --dark --json PATH   # ...as JSON (imm_dashboard's DARK MARKETS section)

It walks the bot's own decision chain, in the bot's order, from what the bot
itself wrote -- its status, the hourly selection snapshot and every decision
change since (selection_events), its guard holds (guard_skips), the last 30
minutes of its cycle log -- and from its config, imported read-only with the
launcher env (the admission table, the blocks, the info-risk gate, the news
pauses, the hand stops). For one market it also reads Kalshi: the market, our
resting orders and our position. The FIRST step that stops the market is the
binding reason, and each reason names what would change it -- "none" when the
bot is right by a rule Jack made. A market a guard or one of the bot's holds
let go within RELEASE_GRACE_MIN reads as just let go, not as failing: its
first cycle back logs the size it wants before its orders rest. Read-only: it
writes nothing but the --json file it is asked for.
"""
import argparse
import csv
import io
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import imm_launcher_env

imm_launcher_env.apply_launcher_env()
import incentive_mm as imm  # noqa: E402
import imm_upcoming  # noqa: E402  (rule_stop: a stop by rule names its rule)

DARK_MIN = 30.0                    # --dark: resting nothing at least this long
LOOK_USD = 1.0                     # worth a look: dark for a reason that needs a decision, est $1+/day
RELEASE_GRACE_MIN = 10.0           # a guard or hold that let go this recently explains a market resting nothing
STATUS_STALE_MIN = 15.0            # a status older than this: the bot is not running
CYCLE_TAIL_BYTES = 96 << 20        # the most of the cycle log read back (~39 MB an hour)
READ_CHUNK = 4 << 20               # read back a chunk at a time, only as far as the window
SNAP_TAIL_BYTES = 40 << 20         # ...of the snapshot (one hourly block is ~10 MB)
EVENTS_TAIL_BYTES = 48 << 20       # ...of selection_events (~7 MB an hour)

# ------------------------------------------------------------------ the words
# A screen decision (selection snapshot / events) -> (what it means, the fix).
# "{x}" fields come from the decision's own row. A fix of "none" means the bot
# is right by a rule Jack made; the rule is named.
DECISIONS: Dict[str, Tuple[str, str]] = {
    "manual": ("you hold a position or stand off here: the bot yields to the human",
               "none (your 2026-07-11 rule); it quotes again once you are out"),
    "hand_stop": ("a hand stop (market_stop.json) until its time",
                  "none until then; delete its entry to relight it early"),
    "cutoff": ("past its trade cutoff ({cutoff})",
               "none by rule; a later verified date on file moves the cutoff"),
    "no_event_window": ("no event window on file (a broadcast or close time)",
                        "put its start on file: python imm_earnings_overrides.py --set EVENT "
                        "\"YYYY-MM-DDTHH:MM:00-05:00\""),
    "trial_undated": ("a QUOTE trial with no stand-down guard: no day in its ticker, no "
                      "occurrence, no start on file (the open scan's rule)",
                      "put its start on file: python imm_earnings_overrides.py --set EVENT "
                      "\"YYYY-MM-DDTHH:MM:00-05:00\""),
    "trial_live_source": ("a QUOTE trial settled on a live feed: its reward window covers its "
                          "resolution, or it is a categorical",
                          "none (your 2026-09-24 live-feed rule)"),
    "trial_sources_unknown": ("a QUOTE trial whose settlement sources were never read",
                              "none: the family watch reads them when it enrolls a trial"),
    "trial_unbuffered": ("a QUOTE trial whose only cutoff has no buffer: Kalshi's occurrence or "
                         "expiration minute, an uncorroborated ticker date or an undated call's "
                         "lead (orders would rest to the release minute)",
                         "put its start on file: python imm_earnings_overrides.py --set EVENT "
                         "\"YYYY-MM-DDTHH:MM:00-05:00\""),
    "closing": ("it closes within its series' minimum hours", "none: closing"),
    "program_over": ("its program ended", "none: nothing left to earn"),
    "gb_no_read": ("its GasBuddy fair has no fresh read", "none: relights on the next read"),
    "gb_fair": ("its GasBuddy fair gate rejects the book", "none: relights when the book "
                "comes back inside the fair"),
    "share_no_read": ("its OpenRouter share fair has no fresh read", "none: relights on the "
                      "next read"),
    "share_fair": ("its OpenRouter share fair gate rejects the book", "none"),
    "one_sided": ("one side of its book is empty", "none: relights when both sides quote"),
    "wide": ("its spread is wider than the bot joins", "none"),
    "extreme_mid": ("its mid ({mid_cents}c) is outside its quoting band", "none: the band is "
                    "the family's"),
    "no_volume": ("it has not traded", "none"),
    "breaker": ("its breaker is cooling down", "none: clears by itself"),
    "benched": ("benched after losses", "none: clears by itself"),
    "no_target": ("no target size", "none"),
    "book_unreadable": ("its book did not read at the refresh", "none: next refresh"),
    "no_new": ("a company family that admits no fresh markets", "none (your 2026-07-28 rule)"),
    "hopeless": ("it cannot reach the $1 payout before its program ends (the hopeless exit)",
                 "none: quoting it is fill risk for no reward"),
    "rate_floor": ("its estimate (${rate_est:.2f}/day) is under its series' rate floor and "
                   "the horizon escape", "none: relights if its estimate rises"),
    "zero_yield": ("the estimator gives it no reward yield", "none"),
    "payout_floor": ("projected ${projected_total:.2f} this period against its "
                     "${floor_bar:.2f} bar{by_mult}",
                     "none: the playbook never sizes up just to clear $1 (11/26); it relights "
                     "when its projection reaches the bar"),
    "admit_pending": ("over its bar (${projected_total:.2f} vs ${floor_bar:.2f}) for "
                      "{above_min:.0f} of the {sustain_min:.0f} min it must hold first",
                      "none: it enters once the projection holds"),
    "event_top_n": ("its event's quoting slots went to siblings that earn more", "none"),
    "finecon_top_n": ("its group's quoting slots went to members that earn more", "none"),
    "scan_top_n": ("the open-scan tier's slots went to markets that earn more", "none"),
    "budget": ("the capital budget is used up", "your call: the budget (IMM_BUDGET)"),
    "crypto_budget": ("the crypto budget is used up", "your call: the crypto budget"),
    "not_ranked": ("screened but not ranked this refresh", "none: next refresh"),
}
# A guard (guard_skips) -> what it means; every guard clears by itself.
GUARDS: Dict[str, str] = {
    "league_live": "its game is live (the league stand-down)",
    "astest_window": "outside the AS test's window",
    "cutoff_passed": "past its cutoff",
    "family_hours": "its family's stand-down hours",
    "cannot_qualify": "it cannot qualify for rewards at its target (a side's book is too thin)",
    "band_both_out": "both of its sides are outside its price band",
    "named_dark_hours": "a named event's dark hours",
    "cpi_blackout": "a CPI release blackout",
    "aprpotus_blackout": "the approval rating's morning stand-down",
    "series_dark_hours": "its series' own stand-down hours",
    "astest_fill_pause": "paused after a fill (AS test)",
    "breaker_cooldown": "a breaker's cooldown",
    "move_breaker": "a price move tripped its breaker",
    "quake_hold": "the quake gate holds it",
    "hand_stop": "a hand stop (market_stop.json)",
}


def guard_words(g: Optional[str], inputs: Optional[dict]) -> str:
    if not g:
        return ""
    if g in GUARDS:
        return GUARDS[g]
    if g.endswith("_fair") or g in ("treasury_yield",):
        r = (inputs or {}).get("reason")
        return f"its fair gate ({g}) stands it aside" + (f": {r}" if r else "")
    return g.replace("_", " ")


def _fmt(template: str, row: dict) -> str:
    """A DECISIONS text with the row's numbers; a missing number leaves the
    plain words."""
    vals = dict(row)
    fbm = row.get("floor_by_mult") or []
    # each step: [size mult, weight, $/day] (+ the bid / ask mults of a split step)
    vals["by_mult"] = ("; at each size step it earns " + ", ".join(
        f"x{float(x[0]):g} ${float(x[2]):.2f}/day" for x in fbm
        if len(x) >= 3 and float(x[0]) > 0)) if fbm else ""
    vals["above_min"] = float(row.get("above_secs") or 0) / 60.0
    vals["sustain_min"] = float(getattr(imm, "ADMIT_SUSTAIN_SECS", 1800)) / 60.0
    try:
        return template.format(**vals)
    except (KeyError, ValueError, TypeError):
        return template.split("(")[0].split("{")[0].strip()


# ------------------------------------------------------------------ the sinks
def _path(prefix: str, day: datetime, ext: str) -> str:
    return os.path.join(imm.STATUS_DIR, f"{prefix}_{day:%Y-%m-%d}.{ext}")


def _tail(path: str, max_bytes: int) -> List[bytes]:
    """The whole lines in the last `max_bytes` of `path` (a last line its writer
    has not ended yet waits for the next read)."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
                f.readline()
            return [ln.rstrip(b"\r") for ln in f.read().split(b"\n")[:-1]]
    except OSError:
        return []


def _tail_since(path: str, since: str, ts_of, cap: int) -> List[bytes]:
    """The whole lines at the end of `path` whose time (ts_of(line), an ISO
    string) is at or after `since`, read backwards a chunk at a time until a
    line is older -- or `cap` bytes, whichever comes first. A window of minutes
    reads megabytes, not the day."""
    try:
        f = open(path, "rb")
    except OSError:
        return []
    with f:
        f.seek(0, os.SEEK_END)
        end = pos = f.tell()
        chunks: List[bytes] = []
        while pos > 0 and end - pos < cap:
            step = min(READ_CHUNK, pos, cap - (end - pos))
            pos -= step
            f.seek(pos)
            chunks.append(f.read(step))
            # the first whole line of what is read so far
            head = chunks[-1]
            i = head.find(b"\n")
            j = head.find(b"\n", i + 1) if i >= 0 else -1
            if i >= 0 and j > i and ts_of(head[i + 1:j]) < since:
                break
        buf = b"".join(reversed(chunks))
    lines = buf.split(b"\n")[:-1]                   # a last line not ended yet waits
    if pos > 0:
        lines = lines[1:]                           # a partial first line
    return [ln.rstrip(b"\r") for ln in lines if ln.strip() and ts_of(ln) >= since]


def _json_ts(ln: bytes) -> str:
    """A sink row's "ts" (seconds), read without parsing the row."""
    i = ln.find(b"\"ts\": \"")
    return ln[i + 7:i + 26].decode("ascii", "replace") if i >= 0 else "9999"


def _csv_ts(ln: bytes) -> str:
    return ln[:19].decode("ascii", "replace")


def _keep(line: bytes, wanted: Optional[List[bytes]]) -> bool:
    return wanted is None or any(w in line for w in wanted)


def _wanted(tickers) -> Optional[List[bytes]]:
    return None if tickers is None else [f"\"{t}".encode() for t in tickers]


def read_status() -> Tuple[dict, Optional[float]]:
    """(the bot's status file, its age in minutes)."""
    try:
        with open(os.path.join(imm.STATUS_DIR, "status_incentive_mm.json"), encoding="utf-8") as f:
            st = json.load(f) or {}
    except (OSError, ValueError):
        return {}, None
    at = imm.parse_iso_utc(st.get("updated_at") or "")
    return st, ((time.time() - at.timestamp()) / 60.0 if at else None)


def latest_decisions(now: datetime, tickers=None) -> Tuple[Dict[str, dict], Optional[str]]:
    """(ticker -> the bot's newest screen row, the snapshot's time): the last
    hourly snapshot block, then every decision change logged after it."""
    wanted = _wanted(tickers)
    rows: Dict[str, dict] = {}
    snap_ts = None
    for day in (now, now - timedelta(days=1)):
        path = _path("selection_snapshot", day, "jsonl")
        last = [ln for ln in _tail(path, 64 << 10) if ln.strip()]
        for ln in reversed(last):                   # the newest row that reads
            try:
                snap_ts = json.loads(ln).get("ts")
                break
            except ValueError:
                continue
        if snap_ts is None:
            continue
        for ln in reversed(_tail_since(path, str(snap_ts)[:19], _json_ts, SNAP_TAIL_BYTES)):
            if not ln.startswith(b"{\"ts\": \"" + str(snap_ts).encode()):
                break
            if _keep(ln, wanted):
                try:
                    r = json.loads(ln)
                except ValueError:                  # a torn row: the others still read
                    continue
                rows.setdefault(r["ticker"], r)
        break
    if snap_ts is None:
        return rows, None
    snap_day = imm.parse_iso_utc(snap_ts)
    days = [snap_day] + ([now] if now.date() != snap_day.date() else [])
    for day in days:
        for ln in _tail_since(_path("selection_events", day, "jsonl"), str(snap_ts)[:19],
                              _json_ts, EVENTS_TAIL_BYTES):
            if not ln.strip() or not _keep(ln, wanted):
                continue
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if str(r.get("ts") or "") > snap_ts and (tickers is None or r.get("ticker") in tickers):
                rows[r["ticker"]] = r
    return rows, snap_ts


def guard_state(now: datetime, tickers=None) -> Tuple[Dict[str, dict], Dict[str, dict]]:
    """(held, released). held: ticker -> the guard row holding it now -- the
    last guard snapshot's rows, then every enter after it, less every clear
    after it. released: ticker -> {"guard", "ts"}, the guard that let it go
    within RELEASE_GRACE_MIN (a clear row names no guard: the row before does)."""
    wanted = _wanted(tickers)
    rows: List[dict] = []
    for day in (now - timedelta(days=1), now):
        for ln in _tail(_path("guard_skips", day, "jsonl"), 64 << 20):
            if ln.strip() and (b"\"kind\": \"cycle\"" in ln or _keep(ln, wanted)):
                try:
                    rows.append(json.loads(ln))
                except ValueError:
                    pass
    last_cycle = max((r["ts"] for r in rows if r.get("kind") == "cycle"), default="")
    since = (now - timedelta(minutes=RELEASE_GRACE_MIN)).strftime("%Y-%m-%dT%H:%M:%S")
    held: Dict[str, dict] = {}
    released: Dict[str, dict] = {}
    last_guard: Dict[str, str] = {}
    for r in rows:
        k, t = r.get("kind"), r.get("ticker")
        if not t or (tickers is not None and t not in tickers):
            continue
        if k in ("snapshot", "enter") and r.get("guard"):
            last_guard[t] = r["guard"]
        if k == "snapshot":
            if r["ts"] == last_cycle:
                held[t] = r
        elif k == "enter":
            released.pop(t, None)
            if r["ts"] >= last_cycle:
                held[t] = r
        elif k == "clear":
            if r["ts"] >= last_cycle:
                held.pop(t, None)
            g = last_guard.pop(t, None)
            if g and str(r["ts"]) >= since:
                released[t] = {"guard": g, "ts": r["ts"]}
    return held, released


def guard_holds(now: datetime, tickers=None) -> Dict[str, dict]:
    """ticker -> the guard row holding it now (guard_state's first half)."""
    return guard_state(now, tickers)[0]


def cycle_rows(now: datetime, minutes: float, tickers=None) -> Tuple[Dict[str, List[dict]], Optional[str]]:
    """(ticker -> its cycle-log rows of the last `minutes` -- at most two, oldest
    first: the newest row that rested anything, when it is not the newest, and
    the newest; the newest cycle time read). Yesterday's file too when the
    window crosses 00:00Z."""
    since_dt = now - timedelta(minutes=minutes)
    since = since_dt.strftime("%Y-%m-%dT%H:%M:%S")
    wanted = None if tickers is None else [f",{t},".encode() for t in tickers]
    days = [now] if since_dt.date() == now.date() else [since_dt, now]
    newest_row: Dict[str, dict] = {}
    rested_row: Dict[str, dict] = {}
    newest = None
    for day in days:
        path = _path("cycle_log", day, "csv")
        try:
            with open(path, encoding="utf-8") as f:
                header = next(csv.reader([f.readline()]))
        except (OSError, StopIteration):
            continue
        if "ticker" not in header:                  # an empty file, or its header cut short
            continue
        it = header.index("ticker")
        rest_ix = [header.index(k) for k in ("own_bid_ct", "own_ask_ct", "own_pad_bid_ct",
                                             "own_pad_ask_ct") if k in header]
        lines = [ln for ln in _tail_since(path, since, _csv_ts, CYCLE_TAIL_BYTES)
                 if _keep(ln, wanted)]
        for vals in csv.reader(ln.decode("utf-8", "replace") for ln in lines):
            if len(vals) <= it or vals[0] == "ts":
                continue
            t = vals[it]
            r = dict(zip(header, vals))
            newest_row[t] = r
            if _resting_vals(vals, rest_ix) > 0:
                rested_row[t] = r
            newest = vals[0] if newest is None or vals[0] > newest else newest
    out: Dict[str, List[dict]] = {}
    for t, last in newest_row.items():
        rr = rested_row.get(t)
        out[t] = [rr, last] if rr is not None and rr is not last else [last]
    return out, newest


def _resting_vals(vals: List[str], ix: List[int]) -> float:
    tot = 0.0
    for k in ix:
        try:
            tot += float(vals[k] or 0)
        except (ValueError, IndexError):
            pass
    return tot


def _resting(r: dict) -> float:
    tot = 0.0
    for k in ("own_bid_ct", "own_ask_ct", "own_pad_bid_ct", "own_pad_ask_ct"):
        try:
            tot += float(r.get(k) or 0)
        except ValueError:
            pass
    return tot


# ------------------------------------------------------------------ the chain
def _step(steps: list, name: str, text: str) -> None:
    steps.append((name, text))


def explain(t: str, ctx: dict) -> dict:
    """The bot's decision chain for market `t`: {"steps": [(step, text)],
    "binding": code, "why": text, "fix": text, "dark": bool, ...}. `ctx`
    holds what the sinks said (status, decisions, holds, cycles, now) and,
    for one market, Kalshi's reads."""
    now = ctx["now"]
    now_ts = now.timestamp()
    series = imm.series_of(t)
    steps: List[Tuple[str, str]] = []
    dec = (ctx.get("decisions") or {}).get(t)
    out = {"ticker": t, "series": series, "event": imm.event_ticker_of(t),
           "pool_per_day": (dec or {}).get("dollars_per_day"),
           "est_per_day": (dec or {}).get("est_dollars_per_day"),
           "decision": (dec or {}).get("decision"), "steps": steps}

    def bind(code: str, why: str, fix: str, dark: bool = True) -> dict:
        out.update(binding=code, why=why, fix=fix, dark=dark)
        return out

    # 1. the bot itself
    st, age = ctx.get("status") or {}, ctx.get("status_age")
    if age is None or age > STATUS_STALE_MIN:
        _step(steps, "bot", f"status {'unread' if age is None else f'{age:.0f} min old'}")
        return bind("bot_down", "the bot is not running (no fresh status)",
                    "restart it: restart_imm.ps1 keeps the book")
    _step(steps, "bot", f"running ({st.get('mode')}), status {age:.0f} min old")
    if float(st.get("halted_until") or 0) > now_ts:
        if (st.get("low_risk") or {}).get("tripped_at"):
            # a sit-out ends at out_until (2026-12-22); the roll with --out-minutes 0
            _lr = st["low_risk"]
            _to = (_lr.get("out_until") if (_lr.get("out_minutes") or 0) > 0 else None) or "5am CT"
            return bind("halted", f"low-risk mode's stop holds the whole bot since "
                        f"{_lr['tripped_at']}", f"none: it lifts at {_to} by itself "
                        "(python imm_low_risk.py off lifts it now)")
        hu = datetime.fromtimestamp(float(st["halted_until"]), timezone.utc)
        return bind("halted", f"the whole bot is halted to {hu:%Y-%m-%d %H:%M}Z",
                    "none: it resumes by itself (see the halt alert)")
    # 2. Kalshi (one market only)
    m = ctx.get("market")
    if m is not None:
        _step(steps, "market", f"{m.get('status')}: {m.get('title') or ''}".strip())
        if m.get("status") not in (None, "active", "open"):
            return bind("closed", f"the market is {m.get('status')}", "none")
    # 3. blocks
    if imm.IncentiveMarketMaker._blocked(t):
        _step(steps, "block", block_reason(t))
        return bind("blocked", block_reason(t), "none: a block you set; lift it only on your word")
    # 4. admission, in _allowed's order
    ne = imm.named_event_of(t)
    if ne is not None:
        nout = imm.named_event_news_out(t)
        _step(steps, "admitted", f"named event {ne}" + (f"; stood down: {nout.get('why')}"
                                                         if nout else ""))
        if nout is not None:
            return bind("news_stand_down", f"a news move stood its named event down to "
                        f"{nout.get('until')}", "none: it relights at that time")
    elif not imm.ALLOWLIST_ONLY:
        _step(steps, "admitted", "the allowlist is off: every market")
    elif imm.pvd_entry(t) is not None:
        e = imm.pvd_entry(t) or {}
        _step(steps, "admitted", f"a wave list ({e.get('wave') or str(e.get('added') or '')[:40]}"
                                 f"), stop {e.get('stop') or '?'}")
    else:
        hc = imm.election_headcount_out(series)
        if hc is not None:
            _step(steps, "admitted", f"paused: {hc.get('why')}")
            return bind("news_pause", f"a headcount vote paused on a news move to "
                        f"{hc.get('until')}", "none: it relights at that time")
        g = imm.info_risk_held(series)
        if g is not None and not imm.info_risk_hand_listed(series):
            _step(steps, "admitted", f"held by the info-risk gate: {g.get('kind')} "
                                     f"(\"{g.get('word')}\")")
            return bind("info_risk", f"the info-risk gate holds it: {g.get('why')}",
                        f"none: your rule (12/03), one person or office decides it when it "
                        f"chooses; to quote it anyway: python imm_info_risk.py --keep {series} "
                        f"--why \"...\" (it is on the Monday list)")
        paths = imm.IncentiveMarketMaker.admission_paths(t)
        if not paths and dec is not None:
            # the bot's own screen has it: the open-scan tier, or a family this
            # process did not load -- the bot's record outranks this reading
            su = imm.scan_universe_reason(t)
            _step(steps, "admitted", "by the open-scan tier" if su is None else
                  "by the bot's own screen (its family is not one this tool read)")
        elif not paths:
            pn = imm.politics_news_out(series) if series in imm.POLITICS_AUTO_SERIES else None
            u = imm.news_entry_until_ts(pn) if pn is not None else None
            if u is not None:
                _step(steps, "admitted", f"Politics member, paused: {pn.get('why')}")
                return bind("news_pause", f"the Politics news rule paused it to "
                            f"{datetime.fromtimestamp(u, timezone.utc):%Y-%m-%d %H:%M}Z",
                            "none: it relights at that time")
            if pn is not None:
                # out for good (IMM_POLITICS_NEWS_PAUSE_H=0, or an end that will
                # not read): a rule Jack made, not a gap to fix
                _step(steps, "admitted", f"Politics member, out for good: {pn.get('why')}")
                return bind("news_out", "the Politics news rule has it out for good (its news "
                            "moves it)", f"none: out on purpose (your 11/28 rule); "
                            f"IMM_POLITICS_NEWS_KEEP={series} puts it back")
            su = imm.scan_universe_reason(t)
            _step(steps, "admitted", f"no family admits it (scan: {su})")
            return bind("no_family", "no family or list admits it"
                        + (f" (scan tier: {su})" if su not in (None, "off", "allowed") else ""),
                        "your call: the family watch's Monday-to-Friday alerts name it when "
                        "it pays; enroll it or leave it")
        else:
            _step(steps, "admitted", "by " + "; ".join(paths))
    # 5. a hand stop
    hs = imm.market_stopped(t, now_ts)
    if hs:
        _step(steps, "hand stop", str(hs))
        return bind("hand_stop", f"a hand stop: {hs}", DECISIONS["hand_stop"][1])
    # 6. the screen (the newest decision). A market that left the candidates
    # after the snapshot (a "gone" row: the refresh no longer screens it) is as
    # unscreened as one never in it (2026-12-03: KX30YMORTW's markets read
    # "gone -- see the bot's log", in the needs-a-look group)
    gone = dec is not None and dec.get("decision") == "gone"
    if dec is None or gone:
        if gone:
            _step(steps, "screen", f"left the candidates at {str(dec.get('ts'))[:16]}Z "
                                   f"(was {dec.get('prev') or 'unscreened'})")
        else:
            _step(steps, "screen", f"not among the last refresh's candidates "
                                   f"({ctx.get('snap_ts') or 'no snapshot'})")
        return bind("not_screened", "no live program, or its ticker date / cutoff passed "
                    "before the screen", "none, if its program is over; otherwise the next "
                    "refresh screens it")
    d = dec.get("decision")
    _step(steps, "screen", f"{d} at {str(dec.get('ts'))[:16]}Z; pool ${float(dec.get('dollars_per_day') or 0):,.2f}/day, "
                           f"our est ${float(dec.get('est_dollars_per_day') or 0):,.2f}/day, cutoff "
                           f"{dec.get('cutoff') or 'none'}")
    if d != "selected":
        words, fix = DECISIONS.get(d, (d.replace("_", " "), "see the bot's log"))
        if d == "cutoff":
            rs = rule_stop_words(t, dec)
            words = _fmt(words, dec) + (f" -- {rs}" if rs else "")
            return bind(d, words, fix)
        return bind(d, _fmt(words, dec), fix)
    # 7. a guard
    h = (ctx.get("holds") or {}).get(t)
    if h:
        gw = guard_words(h.get("guard"), h.get("inputs"))
        _step(steps, "guard", f"{h.get('guard')} since {str(h.get('ts'))[:16]}Z: {gw}")
        return bind("guard:" + str(h.get("guard")), f"selected, but a guard holds it: {gw}",
                    "none: it clears by itself when that ends")
    # 8. a hold the bot put on after the quote loop (a breaker, a halt, a bait
    # stop): the cycle log shows such a market wanting size and resting nothing
    hr = None
    if ctx.get("bot") is not None:
        try:
            hr = ctx["bot"].hold_reason(t, now_ts)
        except Exception:                            # noqa: BLE001
            hr = None
    # 9. the cycles
    rows = (ctx.get("cycles") or {}).get(t) or []
    if not rows and hr:
        _step(steps, "hold", hr)
        return bind("hold", f"selected, but {hr}", "none: it clears by itself when the hold ends")

    def released() -> Optional[Tuple[str, str]]:
        # a guard or hold that let go of it within RELEASE_GRACE_MIN: the market
        # was dark for that, and the first cycle back logs the size it wants
        # before its orders rest (2026-12-03: KXAPRPOTUS's 08-12 ET stand-down
        # cleared at 17:00:31Z, the list built at 17:01Z read its first cycle
        # back -- wanting 175, resting 0 -- as "placement failing", and at
        # 17:02Z it rested 125 bid / 50 ask). Asked only where that misreads
        # (nothing worked, nothing resting): caps and the loop's own wants
        # keep their reasons.
        rel = (ctx.get("released") or {}).get(t)
        if rel:
            return guard_words(rel.get("guard"), None), f"until {str(rel.get('ts'))[11:16]}Z"
        if ctx.get("bot") is not None:
            try:
                was = ctx["bot"].hold_reason(t, now_ts - RELEASE_GRACE_MIN * 60)
            except Exception:                        # noqa: BLE001
                was = None
            if was:
                return was, f"ended within the last {RELEASE_GRACE_MIN:.0f} min"
        return None

    def bind_released(what: str, until: str) -> dict:
        _step(steps, "released", f"{what} ({until})")
        return bind("released", f"selected, just let go: {what} ({until}); its first cycles "
                    "back place again", "none: it rests again within a few cycles")

    if not rows:
        rel = released()
        if rel:
            return bind_released(*rel)
        _step(steps, "cycles", f"no cycle row in the last {ctx.get('minutes', DARK_MIN):.0f} min")
        return bind("not_worked", "selected, but the quote loop has not worked it in "
                    f"{ctx.get('minutes', DARK_MIN):.0f} min", "check the bot's log for it "
                    "(a skipped shard, a held event)")
    last = rows[-1]
    rest = _resting(last)
    _step(steps, "cycles", f"{last['ts']}: resting {last.get('own_bid_ct')} bid / "
                           f"{last.get('own_ask_ct')} ask (want {last.get('want_bid_ct')} / "
                           f"{last.get('want_ask_ct')}), room buy {last.get('room_buy')} / sell "
                           f"{last.get('room_sell')}, reduce-only {last.get('reduce_only')}")
    k = ctx.get("kalshi")
    if k is not None:
        _step(steps, "Kalshi", f"{k.get('resting', 0)} resting order(s), position "
                               f"{k.get('position', 0):+g}")
    if any(_resting(r) > 0 for r in rows):
        # rested within the window: not dark for the list, whatever this cycle shows
        return bind("quoting", "quoting" + ("" if rest > 0 else " (nothing this cycle, but it "
                    f"rested within the last {ctx.get('minutes', DARK_MIN):.0f} min)"), "none",
                    dark=False)
    if hr:
        _step(steps, "hold", hr)
        return bind("hold", f"selected, but {hr}", "none: it clears by itself when the hold ends")
    want = sum(float(last.get(x) or 0) for x in ("want_bid_ct", "want_ask_ct", "want_pad_ct"))
    if str(last.get("reduce_only")) == "1":
        return bind("reduce_only", "reduce-only: it may only close what it holds, and the "
                    "close does not rest", "none")
    if want <= 0 and float(last.get("room_buy") or 0) <= 0 and float(last.get("room_sell") or 0) <= 0:
        return bind("no_room", "its event or side caps are full (room 0 both ways)",
                    "your call: the event cap")
    if want <= 0:
        return bind("want_zero", "the quote loop wants nothing on either side (a gate, a "
                    "band or the fair stood it aside this cycle)", "see its guard_skips and log")
    rel = released()
    if rel:
        return bind_released(*rel)
    return bind("not_resting", f"the loop wants {want:g} but nothing rests (placement "
                "failing or cancelled each cycle)", "check the bot's log for its orders")


def block_reason(t: str) -> str:
    """Which block stops `t`, in _blocked's order."""
    s = imm.series_of(t)
    if t in getattr(imm, "ENS_SKIP_MARKETS", ()):
        return "an election-night session skips it"
    if imm.earnings_date_series(s):
        return "a company's earnings date: never quoted, nights included (Jack 2026-12-26)"
    if any(t.startswith(p) for p in imm.SERIES_BLOCKLIST_PREFIXES):
        p = next(p for p in imm.SERIES_BLOCKLIST_PREFIXES if t.startswith(p))
        return f"blocklisted by prefix {p}"
    if imm.series_pattern_blocked(s):
        return "blocklisted by a series pattern"
    if imm.event_pattern_blocked(t):
        return "blocklisted by an event pattern"
    if imm.company_kpi_series(s):
        return "a company KPI series (blocked)"
    if imm.ca_family_blocked(s):
        return "a Carbon Arc family block"
    if s in imm.FREEZE_SERIES:
        return "frozen (FREEZE_SERIES)"
    return "blocked (an ended pilot, or a strike-suffix block)"


def rule_stop_words(t: str, dec: dict) -> str:
    """The deliberate rule behind a cutoff, when one of the bot's tighteners
    set it (imm_upcoming.rule_stop), else ""."""
    try:
        close = imm.parse_iso_utc(dec.get("close_time") or "") if dec.get("close_time") else None
        rs = imm_upcoming.rule_stop(imm.series_of(t), imm.event_ticker_of(t), None, close)
    except Exception:                                # noqa: BLE001
        return ""
    return f"by rule: {rs[1]}" if rs else ""


# ------------------------------------------------------------------ the reads
def context(now: datetime, tickers=None, minutes: float = DARK_MIN) -> dict:
    try:
        imm.reload_hot_files(now)    # every file the bot re-reads each refresh, its list
    except Exception as e:                           # noqa: BLE001
        print(f"! why: reload_hot_files failed ({e!r:.80}); admission may read narrow",
              file=sys.stderr)
    st, age = read_status()
    decisions, snap_ts = latest_decisions(now, tickers)
    cycles, newest = cycle_rows(now, minutes, tickers)
    holds, released = guard_state(now, tickers)
    return {"now": now, "status": st, "status_age": age, "decisions": decisions,
            "snap_ts": snap_ts, "holds": holds, "released": released, "cycles": cycles,
            "cycle_newest": newest, "minutes": minutes, "bot": holds_bot()}


def holds_bot():
    """An offline bot (no client: it never cycles, never saves) whose
    constructor puts back the running bot's saved holds from imm_state.json --
    the sweep, group, candidate and wave breakers, the toxic halts and bait
    stops -- so IncentiveMarketMaker.hold_reason answers with the bot's own
    checks. These holds pull orders after the quote loop and write no guard
    row; None when it cannot be built (the chain then reads the sinks only)."""
    try:
        return imm.IncentiveMarketMaker(client=None, live=False)
    except Exception as e:                           # noqa: BLE001
        print(f"! why: no offline bot ({e!r:.80}); the breakers' holds go unread",
              file=sys.stderr)
        return None


def kalshi_reads(t: str) -> Tuple[Optional[dict], Optional[dict]]:
    """(the market, {"resting": n, "position": p}) from Kalshi; None on a failed read."""
    from kalshi_reads import kalshi_get
    m = k = None
    try:
        m = (kalshi_get(f"/markets/{t}", prefer="public") or {}).get("market")
    except Exception:                                # noqa: BLE001
        pass
    try:
        o = (kalshi_get("/portfolio/orders", {"ticker": t, "status": "resting"}) or {}).get("orders") or []
        p = (kalshi_get("/portfolio/positions", {"ticker": t}) or {}).get("market_positions") or []
        pos = sum(float(x.get("position_fp") or x.get("position") or 0) for x in p
                  if x.get("ticker") == t)
        k = {"resting": len(o), "position": pos}
    except Exception:                                # noqa: BLE001
        pass
    return m, k


# ------------------------------------------------------------------ the dark list
def dark_list(now: Optional[datetime] = None, minutes: float = DARK_MIN) -> dict:
    """Every market the bot screened at its last refresh (admitted, with a live
    program) that rested nothing for `minutes`, with its binding reason:
    {"at", "snapshot", "minutes", "n_screened", "n_dark", "n_look", "by_reason":
    [{code, why, fix, n, n_look, est_per_day, pool_per_day, markets: [...]}]},
    the reasons that need a decision first, then the most estimated $/day. A
    group's why and fix are its markets' when they all say the same (fixes that
    each name their series read as GROUP_FIX's); it is by design only when every
    market's fix is. A market gone from the candidates since the snapshot is not
    screened now: neither dark nor counted.
    n_look: the markets worth a look, $LOOK_USD+/day by the bot's estimate in a
    reason that needs a decision, counted before any reader trims the lists."""
    now = now or datetime.now(timezone.utc)
    ctx = context(now, None, minutes)
    screened = sorted(t for t, d in ctx["decisions"].items()
                      if (d or {}).get("decision") != "gone")
    rows = []
    for t in screened:
        r = explain(t, ctx)
        if r.get("dark"):
            rows.append(r)
    by: Dict[str, dict] = {}
    for r in rows:
        key = r["binding"]
        g = by.setdefault(key, {"code": key, "whys": {}, "fixes": {}, "n": 0,
                                "est_per_day": 0.0, "pool_per_day": 0.0, "markets": []})
        g["whys"][r["why"]] = None                  # each distinct one, in order
        g["fixes"][r["fix"]] = None
        g["n"] += 1
        g["est_per_day"] += float(r.get("est_per_day") or 0)
        g["pool_per_day"] += float(r.get("pool_per_day") or 0)
        g["markets"].append({"ticker": r["ticker"], "why": r["why"],
                             "est_per_day": round(float(r.get("est_per_day") or 0), 2),
                             "pool_per_day": round(float(r.get("pool_per_day") or 0), 2)})
    for g in by.values():
        g["markets"].sort(key=lambda x: -x["est_per_day"])
        g["n_look"] = sum(1 for x in g["markets"] if x["est_per_day"] >= LOOK_USD)
        g["est_per_day"] = round(g["est_per_day"], 2)
        g["pool_per_day"] = round(g["pool_per_day"], 2)
        if g["code"].startswith("guard:"):
            g["label"] = "a guard holds it: " + guard_words(g["code"].split(":", 1)[1], None)
        else:
            g["label"] = REASON_LABEL.get(g["code"]) or g["code"].replace("_", " ")
        # from ALL its markets, not the first one's (2026-12-03: an info-risk
        # group showed its first market's --keep line for every series)
        whys, fixes = list(g.pop("whys")), list(g.pop("fixes"))
        g["why"] = whys[0] if len(whys) == 1 else None
        g["deliberate"] = all(f.startswith("none") for f in fixes)
        g["fix"] = (fixes[0] if len(fixes) == 1 else GROUP_FIX.get(g["code"])
                    or next((f for f in fixes if not f.startswith("none")), fixes[0]))
    groups = sorted(by.values(), key=lambda g: (g["deliberate"], -g["est_per_day"]))
    return {"at": now.isoformat(timespec="seconds"), "snapshot": ctx["snap_ts"],
            "cycle_newest": ctx["cycle_newest"], "minutes": minutes,
            "n_screened": len(screened), "n_dark": len(rows),
            "n_look": sum(g["n_look"] for g in groups if not g["deliberate"]),
            "look_usd": LOOK_USD, "by_reason": groups}


REASON_LABEL = {
    "payout_floor": "under the $1 payout floor", "cutoff": "past its cutoff",
    "extreme_mid": "mid outside its band", "one_sided": "one-sided book",
    "admit_pending": "admission clock running", "event_top_n": "event slots taken",
    "finecon_top_n": "group slots taken", "rate_floor": "under the rate floor",
    "zero_yield": "no reward yield", "hand_stop": "hand stop", "manual": "you hold it",
    "guard": "a guard holds it", "not_worked": "selected, not worked",
    "no_room": "caps full", "want_zero": "the loop wants nothing",
    "not_resting": "wanted but not resting", "reduce_only": "reduce-only",
    "info_risk": "info-risk gate", "news_pause": "news pause", "news_out": "news-driven out",
    "news_stand_down": "news stand-down", "no_family": "no family",
    "blocked": "blocked", "bot_down": "the bot is down", "halted": "halted",
    "hopeless": "hopeless exit", "not_screened": "not screened",
    "hold": "held on purpose (a breaker, a halt or a bait stop)",
    "released": "just let go by a guard or hold",
}
# A group's fix when its markets' fixes differ (each names its own series):
# the reason's, for any of them. Each market's own is in `imm_why.py TICKER`.
GROUP_FIX = {
    "info_risk": "none: your rule (12/03), one person or office decides it when it chooses; "
                 "to quote one anyway: python imm_info_risk.py --keep SERIES --why \"...\" "
                 "(each is on the Monday list)",
    "news_out": "none: out on purpose (your 11/28 rule); IMM_POLITICS_NEWS_KEEP=SERIES puts "
                "one back",
}


def dark_text(d: dict, per_reason: int = 6) -> str:
    lines = [f"DARK MARKETS: {d['n_dark']} of the {d['n_screened']} screened at "
             f"{str(d['snapshot'])[:16]}Z rested nothing for {d['minutes']:.0f}+ min "
             f"(cycle log to {d['cycle_newest']})", ""]
    for g in d["by_reason"]:
        lines.append(f"{g['label'].upper()} -- {g['n']} market(s), est ${g['est_per_day']:,.2f}/day"
                     f" (pools ${g['pool_per_day']:,.2f}/day); fix: {g['fix']}")
        for x in g["markets"][:per_reason]:
            lines.append(f"   {x['ticker']:38s} est ${x['est_per_day']:7.2f}/day  {x['why'][:110]}")
        if g["n"] > per_reason:
            lines.append(f"   ... and {g['n'] - per_reason} more")
        lines.append("")
    return "\n".join(lines)


# ------------------------------------------------------------------ CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("target", nargs="?", help="a market, an event or a series ticker")
    ap.add_argument("--dark", action="store_true", help="every dark admitted market, by reason")
    ap.add_argument("--json", metavar="PATH", help="with --dark: write the list as JSON")
    ap.add_argument("--minutes", type=float, default=DARK_MIN)
    ap.add_argument("--no-kalshi", action="store_true", help="one market: skip Kalshi's reads")
    a = ap.parse_args(argv)
    now = datetime.now(timezone.utc)
    if a.dark:
        d = dark_list(now, a.minutes)
        if a.json:
            tmp = a.json + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, indent=1)
            os.replace(tmp, a.json)
        print(dark_text(d))
        return 0
    if not a.target:
        ap.error("name a market, an event or a series, or pass --dark")
    t = a.target.strip().upper()
    if t.count("-") >= 2:                       # one market: every step
        ctx = context(now, [t], a.minutes)
        if not a.no_kalshi:
            ctx["market"], ctx["kalshi"] = kalshi_reads(t)
        r = explain(t, ctx)
        print(f"{t}  (series {r['series']}, event {r['event']})")
        for name, text in r["steps"]:
            print(f"  {name:10s} {text}")
        print(f"  => {'DARK' if r.get('dark') else 'QUOTING'}: {r['why']}")
        print(f"     fix: {r['fix']}")
        return 0
    # an event or a series: every market the last refresh screened
    ctx = context(now, None, a.minutes)
    mine = sorted(x for x in ctx["decisions"]
                  if x.startswith(t + "-") and (t.count("-") == 1 or imm.series_of(x) == t))
    if not mine:
        print(f"{t}: no market of it among the last refresh's candidates "
              f"({ctx['snap_ts']}); try a market ticker for the admission steps")
        return 0
    for x in mine:
        r = explain(x, ctx)
        print(f"{x:40s} {'dark' if r.get('dark') else 'ok  '}  {r['why'][:120]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
