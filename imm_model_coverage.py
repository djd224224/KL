#!/usr/bin/env python3
"""IMM model coverage: is every paying market in a per-entity-modeled family
actually modeled? (Jack 2026-10-09: "when new markets are added onto an event
that is modeled separately like cities in rain, they should automatically be
modeled generally....ensure i get alerted if this is not the case".)

Several IMM families price each market through a per-entity table: a rain
city's NWS station, a Carbon Arc series' Prism entity, a monthly rain / snow
city's climate station, a Pokemon product, an NFL player, ... When Kalshi
adds a market whose entity the table lacks, the family's gate either
quotes it WITHOUT the model's protection (fail-OPEN: daily rain, Carbon Arc)
or stands it aside for good (fail-CLOSED: monthly rain / snow, Pokemon,
NFL props, ...). On 10/09 thirteen rain cities had no station
(CMH/TAM/ABQ/LEX were -$196 that day) and three Carbon Arc foot-traffic
series had never been gated; nothing said so.

Where an entity can be resolved from the market itself it now is (daily
rain: rain_fair reads each new city's CLI station from its rules). Every
family below is CHECKED on each IMM family-watch run (every 30 min): a gap is
emailed on first sight and re-sent every REALERT_HOURS while it stays open
(imm_family_watch pass 5). Each check reads the bot's own membership test
and the fair file its refresher writes, so "covered" means what the live
gate means. A check that errors is itself reported (an unreadable fair file
is a coverage gap of its own), once it has failed two passes running.

  python imm_model_coverage.py           # print the current gaps (read-only)
"""

import glob
import json
import os
import re
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional

# imm_quote_gaps FIRST: it mirrors the launcher's env before incentive_mm reads
# its config, so the membership tests below mean what the live bot means
import imm_quote_gaps  # noqa: F401
import incentive_mm as imm

REALERT_HOURS = float(os.environ.get("IMM_MODEL_GAP_REALERT_HOURS", "24"))
# a fair file older than this is a gap of its own: its refresher has stopped,
# so nothing it would add (or alert on) is happening
FAIR_STALE_HOURS = float(os.environ.get("IMM_MODEL_FAIR_STALE_HOURS", "6"))
# A "never read this event" gap waits this long after first sight before it
# is emailed (2026-10-22, Jack pasted a KXTTNSNOWM-26DEC [NEW] three days
# after its fix): after a restart the rain / snow refreshers write once
# before the first programs read hands them the feed's cities, so those
# events sit unread for one refresh (10 min; 04:47:29Z -> 04:57:32Z on
# 10/22), and a watch pass inside that window reported a closed gap. One
# pass later a real gap is still open.
NEVER_READ_SETTLE_SECS = float(os.environ.get("IMM_MODEL_GAP_SETTLE_MIN", "20")) * 60
# A check that raises waits the same way (Jack 2026-12-27: "Yes fix the
# first"): the 21:50 ET pass on 12/26 started one second before a landing
# changed the bot's files, ran the NEW checks on the OLD incentive_mm, and
# emailed an AttributeError that was gone at the next pass. Passes are 30 min
# apart, so a check that is really broken is emailed on its second failure.
CHECK_FAILED_SETTLE_SECS = float(os.environ.get(
    "IMM_MODEL_CHECK_FAILED_SETTLE_MIN", "20")) * 60
# the bot's day logs in STATUS_DIR (incentive_mm's log(), by UTC date), read
# for a refresher's last outcome line
BOT_LOG_GLOB = "incentive-mm-20??-??-??.log"


def _read(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f) or {}


def _series(t: str) -> str:
    return t.split("-")[0]


def _gap(family: str, entity: str, markets: Iterable[str], fail: str,
         why: str, fix: str) -> dict:
    mk = sorted(set(markets))
    return {"key": f"{family}|{entity}", "family": family, "entity": entity,
            "markets": mk, "fail": fail, "why": why, "fix": fix}


def _age_hours(iso_or_ts, now_ts: float) -> Optional[float]:
    if iso_or_ts is None:
        return None
    try:
        ts = float(iso_or_ts)
    except (TypeError, ValueError):
        dt = imm.parse_iso_utc(str(iso_or_ts))
        if dt is None:
            return None
        ts = dt.timestamp()
    return (now_ts - ts) / 3600.0


def _stale_gap(family: str, path: str, data: dict, key: str, now_ts: float,
               markets: Iterable[str]) -> List[dict]:
    age = _age_hours(data.get(key), now_ts)
    if age is None or age > FAIR_STALE_HOURS:
        return [_gap(family, "(fair file)", markets, "open",
                     f"{os.path.basename(path)} last written "
                     + (f"{age:.1f}h ago" if age is not None else "never"),
                     "the bot's refresher thread for this family has stopped; "
                     "check the bot log for its refresh lines, restart if needed")]
    return []


def _bot_log_last(needle: str, days: int = 2) -> Optional[str]:
    """The newest line holding `needle` in the bot's last `days` day logs,
    or None."""
    paths = sorted(glob.glob(os.path.join(imm.STATUS_DIR, BOT_LOG_GLOB)))[-days:]
    for path in reversed(paths):
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            continue
        i = data.rfind(needle.encode("utf-8"))
        if i >= 0:
            end = data.find(b"\n", i)
            return data[data.rfind(b"\n", 0, i) + 1:end if end >= 0 else None] \
                .decode("utf-8", "replace").strip()
    return None


# Carbon Arc's feed ENDED (Jack 2026-12-06: "carbon arc subscription ended";
# 12/07: "Keep as is" -- the family keeps quoting without its reads). The
# stale file is that decision, not a fault: it is reported ONCE under its own
# key, saying so, instead of every REALERT_HOURS with a fix to make a new
# token (12/06-12/08: "IMM-WATCH model coverage: 1 gap(s), 571 market(s)",
# daily). The mark covers only a file that froze AT the lapse: last written
# from CA_FEED_ENDED_LEAD_DAYS before that date to the end of it (the file
# froze 2026-12-05 19:33Z). A file written later means the feed came back,
# and one frozen earlier stopped for another reason, so either alerts as
# before. IMM_CA_FEED_ENDED="" turns the mark off.
CA_FEED_ENDED = os.environ.get("IMM_CA_FEED_ENDED", "2026-12-06").strip()
CA_FEED_ENDED_LEAD_DAYS = 2


def _ca_feed_ended(data: dict) -> Optional[str]:
    """CA_FEED_ENDED when the fair file froze at the lapse, else None -- no
    mark, a bad mark, a file with no readable stamp, or one last written
    outside the lapse's window alert as before."""
    if not CA_FEED_ENDED:
        return None
    try:
        end = datetime.strptime(CA_FEED_ENDED, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    wrote = imm.parse_iso_utc(str(data.get("generated_at") or ""))
    if wrote is None or not (end - timedelta(days=CA_FEED_ENDED_LEAD_DAYS)
                             <= wrote < end + timedelta(days=1)):
        return None
    return CA_FEED_ENDED


def _ca_refresh_fix() -> Optional[str]:
    """A stale Carbon Arc file's fix, from the refresher's last log line (it
    logs only when its outcome changes, and again on each bot start). The
    thread runs on through a failed read, so a restart fixes nothing: on
    11/01 from 01:13Z every read was "401 Client Error: Unauthorized" --
    Carbon Arc voided the token when the account's free trial ran out (Jack:
    "my free trial ran out"). None when the last line is not a failure (the
    thread itself may be gone: the generic fix)."""
    line = _bot_log_last("ca-fair refresh")
    if not line or "refresh failed:" not in line:
        return None
    err = line.split("refresh failed:", 1)[1].strip()[:200]
    m = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d)", line)
    said = err + (f"; bot log {m.group(1)}Z" if m else "")
    every = f"every {max(30, imm.CA_FAIR_REFRESH_SECS) / 60:g} min"
    if re.match(r"40[13]\b", err):
        import carbon_arc_fair
        return (f"Carbon Arc rejects the API token ({said}): check the account's "
                f"plan is active (a lapsed plan or trial voids the token); if the "
                f"token still fails, make a new one (app.carbonarc.ai, User Portal -> "
                f"API Access) and save it in {carbon_arc_fair.CA_FEED_CONFIG} as "
                f"{{\"token\": \"...\"}}. The refresher re-reads that file {every}, "
                f"so no restart")
    return (f"the refresher runs but its Carbon Arc reads fail ({said}); it retries "
            f"{every}: fix the cause, no restart needed")


# ---------------------------------------------------------------- checks ---
# Each check: (progs: {market ticker: program}, now_ts) -> [gap, ...].
# progs = the markets in an active reward program (what the bot can quote).

def check_rain_daily(progs: Dict[str, dict], now_ts: float) -> List[dict]:
    """KXRAIN city binaries: a city needs a station in rain_fair.STATIONS or
    an auto-resolved row in the fair file (FAIL-OPEN: the NWS gate and the
    directional take don't apply to an unpriced city on events 2+ days out;
    the next-day event is exempt from the gate by design either way)."""
    import rain_fair
    mk = [t for t in progs if t.split("-")[0] == imm.RAIN_FAIR_SERIES
          and len(t.split("-")) == 3]
    if not mk:
        return []
    data = _read(imm.RAIN_FAIR_FILE)
    out = _stale_gap("Daily rain (rain_fair)", imm.RAIN_FAIR_FILE, data,
                     "generated_at", now_ts, mk)
    covered = set(rain_fair.STATIONS) | set(data.get("auto_stations") or {})
    unmapped = data.get("unmapped") or {}
    by_city = defaultdict(list)
    for t in mk:
        by_city[t.split("-")[2]].append(t)
    for city, ts in sorted(by_city.items()):
        if city not in covered:
            out.append(_gap(
                "Daily rain (rain_fair)", city, ts, "open",
                unmapped.get(city) or "no station row and not auto-resolved yet",
                "rain_fair resolves a new city from its rules' CLI code within "
                "6h; if it can't, add a STATIONS row (NWS station record)"))
    return out


def check_carbon_arc(progs: Dict[str, dict], now_ts: float) -> List[dict]:
    """Carbon Arc-settled series (carbon_arc_settled, the gate's own test) need a Prism
    entity in the fair file's series_map (FAIL-OPEN: without one the CA
    gate never reads the series, so it quotes on the book alone).

    A market past its late-month stop (imm.ca_stop_utc) is never quoted
    again, so it is no gap (Jack 2026-11-01: "there are no nov markets for
    carbon arc yet, so why am i getting this email?"). A month's events are
    dated by their print day early the next month and pay a week past the
    stop: on 11/01 all 966 October markets (KXAALCC-26NOV07, ...) were
    stopped yet still in a program, and a stale file emailed "the bot quotes
    it now". A stale file is still reported then -- the next month's markets
    will quote on it -- but as idle (nothing quoted now), under the key it
    always had; with markets quoted it takes its own key, so they alert at
    once rather than on the idle gap's daily re-send. Either way its fix is
    the refresher's last error (_ca_refresh_fix), not a restart."""
    now = datetime.fromtimestamp(now_ts, timezone.utc)
    by_ser = defaultdict(list)
    stopped = 0
    for t in progs:
        s = _series(t)
        if imm.carbon_arc_settled(s):
            stop = imm.ca_stop_utc(t)
            if stop is not None and stop <= now:
                stopped += 1
                continue
            by_ser[s].append(t)
    if not by_ser and not stopped:
        return []
    data = _read(imm.CA_FAIR_FILE)
    quoted = [t for ts in by_ser.values() for t in ts]
    out = _stale_gap("Carbon Arc (carbon_arc_fair)", imm.CA_FAIR_FILE, data,
                     "generated_at", now_ts, quoted)
    ended = _ca_feed_ended(data) if out else None
    for g in out:
        if ended:
            import carbon_arc_fair
            every = f"{max(30, imm.CA_FAIR_REFRESH_SECS) / 60:g} min"
            g["key"] += "|ended"
            g["once"] = g["ended"] = True
            g["why"] = (f"the Carbon Arc subscription ended {ended} (Jack), so "
                        f"{os.path.basename(imm.CA_FAIR_FILE)} has not been written since "
                        f"{str(data.get('generated_at'))[:16].replace('T', ' ')}Z; "
                        + (f"{len(quoted)} market(s) quote without Carbon Arc reads"
                           if quoted else
                           f"nothing is quoted on it now: all {stopped} Carbon Arc markets "
                           f"still in a program are past the bot's stop"))
            g["fix"] = (f"none: Jack 2026-12-07 kept the family quoting (\"Keep as is\"), "
                        f"so this is sent once. If the subscription is renewed, save the "
                        f"new token in {carbon_arc_fair.CA_FEED_CONFIG} as "
                        f"{{\"token\": \"...\"}}: the refresher re-reads it every {every}, "
                        f"and the file's next write ends this mark")
            continue
        g["fix"] = _ca_refresh_fix() or g["fix"]
        if quoted:
            g["key"] += "|quoted"
        else:
            g["idle"] = True
            g["why"] += (f"; nothing is quoted on it now: all {stopped} Carbon Arc "
                         f"markets still in a program are past the bot's stop "
                         f"({imm.CA_LATE_STOP_DAYS:g} days before their data month ends)")
    mapped = set(data.get("series_map") or {})
    for s, ts in sorted(by_ser.items()):
        if s in mapped:
            continue
        if s.endswith("ARRAY"):
            # A KNOWN gap (Jack 2026-10-16: "mark the ARRAY series as a known
            # coverage gap"): the sector arrays' settlement link is the
            # generic carbonarc.ai/prisms page and their prisms 404 for our
            # token, so no map fixes them; carbon_arc_fair's shadow rebuilds
            # each from its brand prism until the October prints say which
            # composite is the array. Reported once, then remembered.
            g = _gap("Carbon Arc (carbon_arc_fair)", s, ts, "open",
                     "Carbon Arc sector array: no prism in its settlement link and "
                     "the array prisms 404 for our token; the shadow "
                     "(carbon_arc_fair CA_ARRAY_SHADOW) rebuilds it from its brand prism",
                     "none until the October prints settle (imm_ca_shadow_report.py)")
            g["once"] = True
            out.append(g)
            continue
        out.append(_gap(
            "Carbon Arc (carbon_arc_fair)", s, ts, "open",
            "no Prism entity in carbon_arc_fair's series map (its settlement "
            "link did not resolve to a Carbon Arc entity)",
            "map the series to its Carbon Arc entity in carbon_arc_fair "
            "(CA_SERIES_MAP_EXTRA when the link names no prism)"))
    return out


def _weather_events(family: str, path: str, member: Callable[[str], bool],
                    progs: Dict[str, dict], now_ts: float, fix: str) -> List[dict]:
    """Monthly / period weather books priced per event from a CLI station
    (rain_monthly_fair, snow_monthly_fair): FAIL-CLOSED -- the gate stands a
    market aside without a fair. An event is a gap when the writer marks it
    "no station" (the rules' CLI code is not in its station table) or has
    never read it at all."""
    by_ev = defaultdict(list)
    for t in progs:
        if member(t):
            by_ev[imm.event_ticker_of(t)].append(t)
    if not by_ev:
        return []
    data = _read(path)
    out = _stale_gap(family, path, data, "generated_at", now_ts,
                     [t for ts in by_ev.values() for t in ts])
    state = data.get("event_state") or {}
    known = set(data.get("events") or {}) | set(state)
    # rain_monthly_fair's auto-mapping failures (2026-10-26): what failed
    unmapped = data.get("unmapped") or {}
    for ev, ts in sorted(by_ev.items()):
        st = state.get(ev) or {}
        if ev not in known:
            g = _gap(family, ev, ts, "closed",
                     "the fair writer has never read this event", fix)
            g["settle_secs"] = NEVER_READ_SETTLE_SECS
            out.append(g)
        elif st.get("error") == "no station":
            # (snow_monthly_fair's own reason rides the event, 2026-12-17)
            why = (unmapped.get(str(st.get("code"))) or {}).get("why") or st.get("why")
            out.append(_gap(family, ev, ts, "closed",
                            f"no station for CLI code {st.get('code')!r} in the "
                            f"writer's station table"
                            + (f" (auto-mapping failed: {why})" if why else ""), fix))
    return out


def check_rain_monthly(progs: Dict[str, dict], now_ts: float) -> List[dict]:
    """Monthly city rain (KXRAIN<CITY>M) and the period totals (KXRAINNAPAM,
    any KXRAIN two-date shape) -- rain_monthly_fair."""
    return _weather_events(
        "Monthly / period rain (rain_monthly_fair)", imm.RAIN_MONTHLY_FILE,
        lambda t: imm.rain_monthly_series(_series(t)) or imm.rain_period_gated(t),
        progs, now_ts,
        "the writer auto-maps a new CLI code when the NWS record, IEM currents, "
        "IEM's CLI and ACIS all check out (retried every 6h); when one cannot, "
        "add a hand row to rain_monthly_fair.CLI_STATIONS (IEM network, ACIS "
        "id, coordinates, zone) and restart")


def check_snow_monthly(progs: Dict[str, dict], now_ts: float) -> List[dict]:
    """Monthly city snow (KX<CITY>SNOWM) -- snow_monthly_fair."""
    return _weather_events(
        "Monthly snow (snow_monthly_fair)", imm.SNOW_MONTHLY_FILE,
        lambda t: imm.snow_monthly_series(_series(t)), progs, now_ts,
        "the writer maps a new city from the settlement dashboard's station list "
        "when every check passes (retried every 6h); when one cannot, "
        "add the city to snow_monthly_fair CITY_CODES + SNOW_STATIONS and "
        "restart (restart_imm.ps1)")


def _per_market(family: str, path: str, member: Callable[[str], bool],
                progs: Dict[str, dict], now_ts: float, stamp: str,
                group: Callable[[str, dict], str], fix: str,
                extra_unmapped: Iterable[str] = ()) -> List[dict]:
    """Books priced per market from a fair file's "markets" map (Pokemon,
    NFL props): FAIL-CLOSED -- the gate stands a market aside when it is
    missing from the read or carries an "err". Grouped by `group` (the
    entity: an item, a player) so one new player is one alert line."""
    mk = [t for t in progs if member(t)]
    if not mk:
        return []
    data = _read(path)
    out = _stale_gap(family, path, data, stamp, now_ts, mk)
    entries = data.get("markets") or {}
    unmapped_ev = set(extra_unmapped)
    groups: Dict[tuple, List[str]] = defaultdict(list)
    for t in mk:
        e = entries.get(t)
        if imm.event_ticker_of(t) in unmapped_ev:
            why = "event not mapped"
        elif e is None:
            why = "market not in the read"
        elif e.get("err"):
            why = str(e["err"])[:120]
        else:
            continue
        groups[(group(t, e or {}), why)].append(t)
    for (entity, why), ts in sorted(groups.items()):
        # digits out of the key, so "only 2 games" -> "only 3 games" next
        # week stays the same open gap instead of a new one
        out.append(_gap(family, f"{entity}: {re.sub(r'[0-9]+', 'N', why)}",
                        ts, "closed", why, fix))
    return out


def check_pokemon(progs: Dict[str, dict], now_ts: float) -> List[dict]:
    """KXPOKEMON items -- pokemon_fair (an event needs its TCGplayer product
    in pokemon_products.json, mapped by hand each month)."""
    path = os.path.join(imm.STATUS_DIR, "pokemon_fair.json")
    try:
        unmapped = _read(path).get("unmapped") or []
    except (OSError, ValueError):
        unmapped = []
    return _per_market(
        "Pokemon (pokemon_fair)", path, lambda t: imm.poke_series(_series(t)),
        progs, now_ts, "fetched_at",
        lambda t, e: imm.event_ticker_of(t),
        "map the event in pokemon_products.json (python pokemon_fair.py "
        "--candidates lists TCGplayer candidates)", unmapped)


def check_nfl_props(progs: Dict[str, dict], now_ts: float) -> List[dict]:
    """NFL ladders / escalators -- nfl_prop_fair's player-history fair (a
    player it can't read or match, too little history, or a ladder series
    its stat table lacks)."""
    return _per_market(
        "NFL props (nfl_prop_fair)", os.path.join(imm.STATUS_DIR, "nfl_prop_fair.json"),
        lambda t: imm.nfl_series(_series(t)), progs, now_ts, "fetched_at",
        lambda t, e: f"{_series(t)} {e.get('player') or t.rsplit('-', 1)[-1]}",
        "nfl_prop_fair: add the series to SERIES / fix the player match")


def check_treasury(progs: Dict[str, dict], now_ts: float) -> List[dict]:
    """Treasury yields gated on CNBC's live yield (treasury_fair.classify /
    strike_of): FAIL-CLOSED -- an unmodelled series or ticker shape stands
    aside."""
    import treasury_fair as tf
    groups: Dict[tuple, List[str]] = defaultdict(list)
    for t in progs:
        s = _series(t)
        if not imm.treasury_gated_series(s):
            continue
        if tf.classify(s) is None:
            groups[(s, "no Treasury fair model for this series")].append(t)
        elif tf.strike_of(t) is None:
            groups[(s, "ticker shape not parsed (strike)")].append(t)
    return [_gap("Treasury yields (treasury_fair)", f"{s}: {why}", ts, "closed", why,
                 "teach treasury_fair.classify / strike_of the new shape")
            for (s, why), ts in sorted(groups.items())]


def check_vercel(progs: Dict[str, dict], now_ts: float) -> List[dict]:
    """Vercel AI-gateway labs (vercel_fair.LAB_SERIES + the open-weights
    share): FAIL-CLOSED -- an enrolled series the model has no lab for, or
    an event it can't date, never gets a read.

    The family DISCOVERS its series (2026-11-13), and the bot registers what
    it finds in its refresher thread only, so in this process vercel_fair
    has the base eight. Its saved discoveries (VERCEL_SERIES_FILE) are
    registered here first, so "covered" means what the live gate means.
    Before that, every discovered series read "no lab" while the bot quoted
    it (Jack 2026-11-17: "Yes, fix both", after the 11/13, 11/14 and 11/17
    alerts on KXGOOGVSPEND / KXOSSPEND / KXZAIVREQ / KXZAIVSPEND)."""
    import vercel_fair as vf
    path = getattr(imm, "VERCEL_SERIES_FILE", None)
    if path and hasattr(vf, "load_specs"):
        vf.register(vf.load_specs(path))
    groups: Dict[tuple, List[str]] = defaultdict(list)
    for t in progs:
        s = _series(t)
        if not imm.vercel_series(s):
            continue
        if s not in vf.ALL_SERIES:
            groups[(s, "no lab for this series in vercel_fair.LAB_SERIES")].append(t)
        elif imm.vercel_measured_day(imm.event_ticker_of(t)) is None:
            groups[(s, "event ticker not parsed (measured day)")].append(t)
    return [_gap("Vercel labs (vercel_fair)", f"{s}: {why}", ts, "closed", why,
                 "add the lab to vercel_fair.LAB_SERIES / teach the parser the shape")
            for (s, why), ts in sorted(groups.items())]


def check_datacenter(progs: Dict[str, dict], now_ts: float) -> List[dict]:
    """State data-center counts (datacenter_fair): every state with a program
    is read automatically; a state with paying markets but no count in the
    file, or a paying strike with no fair value, is FAIL-CLOSED (the gate
    stands it aside)."""
    by_state = defaultdict(list)
    for t in progs:
        st = imm.dc_state_of(_series(t))
        if st:
            by_state[st].append(t)
    if not by_state:
        return []
    data = _read(imm.DC_FAIR_FILE)
    out = _stale_gap("Data-center counts (datacenter_fair)", imm.DC_FAIR_FILE, data,
                     "updated_at", now_ts, [t for ts in by_state.values() for t in ts])
    have = set(data.get("states") or {})
    for st, ts in sorted(by_state.items()):
        if st not in have:
            out.append(_gap("Data-center counts (datacenter_fair)", st, ts, "closed",
                            "no count read for this state",
                            "check the datacenter refresher's source for the state"))
            continue
        if not imm.DC_PRICE_ENABLE:
            continue
        no_price = [t for t in ts if t not in (data.get("markets") or {})]
        if no_price:
            why = (data.get("unpriced") or {}).get(no_price[0], "not in Kalshi's list yet")
            out.append(_gap("Data-center counts (datacenter_fair)", f"{st}: no fair value", no_price,
                            "closed", why, "teach datacenter_fair.parse_market the wording / "
                            "add the state's spring 2025 count to datacenter_history.json"))
    return out


def check_youtube_weekly(progs: Dict[str, dict], now_ts: float) -> List[dict]:
    """KXYTVIEWSW: a pilot quoted per artist (YTW_ARTISTS, each admitted on
    evidence) against the realtime nowcast. Another artist's event gets no
    fair BY DESIGN -- reported once (not daily) so Jack can decide."""
    groups = defaultdict(list)
    for t in progs:
        if imm.ytw_series(_series(t)):
            code = imm.ytw_event_code(imm.event_ticker_of(t))
            if code not in imm.YTW_ARTISTS:
                groups[code or "?"].append(t)
    out = []
    for code, ts in sorted(groups.items()):
        g = _gap("YouTube weekly pilot (yt_weekly_fair)", code, ts, "closed",
                 f"artist {code} is not in the pilot (YTW_ARTISTS), so no nowcast",
                 "admit the artist (IMM_YTW_PILOT_ARTISTS) if its tape supports it")
        g["once"] = True
        out.append(g)
    return out


# sports ladders / escalators: only the NFL has a player fair (nfl_prop_fair);
# the pattern allowlist admits every league's ladders
MODELED_LADDER_LEAGUES = frozenset({"NFL"})
_ALLOW_BOT = None


def _allowed(ticker: str) -> bool:
    """The live bot's allow test (blocklist, allowlists and every file the bot
    hot-loads: imm.reload_hot_files), built once per process and only when a
    check needs it -- the feed audit's own recipe."""
    global _ALLOW_BOT
    if _ALLOW_BOT is None:
        imm.reload_hot_files()
        _ALLOW_BOT = imm.IncentiveMarketMaker(client=None, live=False)
    return _ALLOW_BOT._allowed(ticker)


def check_sports_ladders(progs: Dict[str, dict], now_ts: float) -> List[dict]:
    """Ladders / escalators of a league with no player fair (NBA, NHL, MLB
    ...): FAIL-OPEN -- the bot quotes them on the book alone."""
    groups = defaultdict(list)
    for t in progs:
        s = _series(t)
        lg = imm.sports_ladder_league(s)
        if lg and lg not in MODELED_LADDER_LEAGUES:
            groups[(lg, s)].append(t)
    out = []
    for (lg, s), ts in sorted(groups.items()):
        if not any(_allowed(t) for t in ts[:3]):
            continue                 # not quoted (a new family is the watch's
                                     # not-allowed alert, pass 4)
        out.append(_gap("Sports ladders without a model", f"{lg} {s}", ts, "open",
                        f"{lg} ladders / escalators quote with no player fair "
                        f"(only the NFL has one: nfl_prop_fair)",
                        "build a fair for the league, or block the series"))
    return out


# A lab outside the open sum is reported once on first sight; once its token
# share reaches LAB_REALERT_SHARE (the larger of the export block's days,
# yesterday complete and today running) it is reported once more, under its
# own key (Jack 2026-10-22: "Yes" -- Reflection, baselined at 0.002% on
# 10/16, carried 7.4% of tokens by 10/21 that Vercel's chart counts as open,
# and the sum ran ~9 pp low with no alert). A lab whose gateway models are
# all untagged stays quiet at any share: its tokens are rightly outside the
# open sum (spacexai's Grok, typesafe-ai's Jev).
LAB_REALERT_SHARE = float(os.environ.get("IMM_MODEL_GAP_LAB_REALERT_SHARE", "0.5"))
GATEWAY_MODELS_URL = "https://ai-gateway.vercel.sh/v1/models"
_gateway_cache: Dict[str, Optional[dict]] = {}


def _gateway_weights() -> Optional[Dict[str, dict]]:
    """{lab: {"open": [open-weights model ids], "n": models}} from the AI
    Gateway's public model list (its owned_by is the export's lab name),
    read once per process; None when the list cannot be read."""
    if "labs" not in _gateway_cache:
        labs: Optional[Dict[str, dict]] = None
        try:
            import requests
            import vercel_fair as vf
            r = requests.get(GATEWAY_MODELS_URL, headers=vf.UA, timeout=20)
            r.raise_for_status()
            labs = {}
            for m in (r.json() or {}).get("data") or []:
                e = labs.setdefault(str(m.get("owned_by") or ""), {"open": [], "n": 0})
                e["n"] += 1
                if "open-weights" in (m.get("tags") or []):
                    e["open"].append(str(m.get("id") or ""))
        except Exception:                            # noqa: BLE001 - alert unfiltered
            labs = None
        _gateway_cache["labs"] = labs
    return _gateway_cache["labs"]


def _lab_realert(family: str, lab: str, share: float, day: Optional[str],
                 markets: List[str]) -> Optional[dict]:
    """The second report of a lab outside the open sum, at LAB_REALERT_SHARE
    or more of tokens; None when the gateway lists its models and none is
    tagged open-weights."""
    gw = _gateway_weights()
    info = (gw or {}).get(lab)
    if info and info["n"] and not info["open"]:
        return None
    add = ("add it to vercel_fair.OPEN_WEIGHT_LABS (KXOPENSOURCESHARE's sum), "
           "then restart_imm.ps1")
    if not info:
        tags = ("the gateway model list was unreadable" if gw is None
                else "the gateway lists no model of it")
        fix = "if it ships only open-weight models, " + add
    elif len(info["open"]) == info["n"]:
        tags = f"all {info['n']} of its gateway models are tagged open-weights"
        fix = add
    else:
        tags = (f"{len(info['open'])} of its {info['n']} gateway models are tagged "
                f"open-weights ({', '.join(info['open'][:3])})")
        fix = ("a mixed lab cannot join the lab sum: check KXOPENSOURCESHARE's fair "
               "against Vercel's weight-class chart (gateway-model-leaderboard"
               "?groupBy=weightClass) before quoting")
    return _gap(family, f"{lab} (>= {LAB_REALERT_SHARE:g}% of tokens)", markets, "open",
                f"lab {lab!r} now carries {share:.2f}% of tokens ({day}) but is not in "
                f"OPEN_WEIGHT_LABS; {tags}", fix)


def check_vercel_labs(progs: Dict[str, dict], now_ts: float) -> List[dict]:
    """KXOPENSOURCESHARE sums a fixed list of open-weight labs
    (vercel_fair.OPEN_WEIGHT_LABS): a lab that is new to Vercel's export is
    left out of the sum silently. Each one is reported once (on the pass's
    first run the labs already there are recorded without an email), and
    once more if its token share reaches LAB_REALERT_SHARE. Quiet while the
    fair reads Vercel's weight-class chart instead (anchor.open_source
    "chart", 2026-10-22): the chart counts every lab's models, so the list is
    only the fallback; on the lab sum the reports resume."""
    import glob
    import vercel_fair as vf
    if not any(_series(t) == vf.OPEN_SERIES for t in progs):
        return []
    try:
        src = (_read(imm.VERCEL_FAIR_FILE).get("anchor") or {}).get("open_source")
    except (OSError, ValueError):
        src = None
    if src == "chart":
        return []
    family = "Vercel open-weight labs (vercel_fair)"
    files = sorted(glob.glob(os.path.join(vf.INTRADAY_DIR, "export_*.jsonl")))
    if not files:
        return [_gap(family, "(export files)", [],
                     "open", f"no vercel-logger export in {vf.INTRADAY_DIR}",
                     "check the vercel-logger task")]
    last = None
    with open(files[-1], encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                last = line
    labs_by_day = (json.loads(last).get("labs") or {}) if last else {}
    day = max(labs_by_day) if labs_by_day else None
    shares = defaultdict(float)                      # token share, the open sum's metric
    for k, v in (labs_by_day.get(day) or {}).items():
        lab, _, metric = k.partition("|")
        shares[lab] += float(v or 0) if metric == "tokens" else 0.0
    peak: Dict[str, tuple] = {}                      # lab -> (largest share, its day)
    for d, block in labs_by_day.items():
        for k, v in (block or {}).items():
            lab, _, metric = k.partition("|")
            if metric == "tokens" and float(v or 0) > peak.get(lab, (-1.0, None))[0]:
                peak[lab] = (float(v or 0), d)
    known = set(vf.OPEN_WEIGHT_LABS) | {lab for lab, _m in vf.LAB_SERIES.values()}
    markets = [t for t in progs if _series(t) == vf.OPEN_SERIES][:3]
    out = []
    for lab, sh in sorted(shares.items()):
        if lab in known:
            continue
        top, top_day = peak.get(lab, (sh, day))
        g = (_lab_realert(family, lab, top, top_day, markets)
             if top >= LAB_REALERT_SHARE else None)
        if g is None:
            g = _gap(family, lab, markets, "open",
                     f"lab {lab!r} is in Vercel's export ({sh:.2f}% of tokens on {day}) "
                     f"but not in OPEN_WEIGHT_LABS", "if it ships only open-weight "
                     "models, add it to vercel_fair.OPEN_WEIGHT_LABS (KXOPENSOURCESHARE's sum)")
        g["once"] = True
        out.append(g)
    return out



CHECKS: List[Callable[[Dict[str, dict], float], List[dict]]] = [
    check_rain_daily, check_carbon_arc, check_rain_monthly, check_snow_monthly,
    check_pokemon, check_nfl_props, check_treasury, check_vercel,
    check_datacenter, check_youtube_weekly, check_sports_ladders, check_vercel_labs]


def find_gaps(progs: Dict[str, dict], now_ts: Optional[float] = None,
              checks: Optional[List[Callable]] = None) -> Dict[str, dict]:
    """{gap key: gap} over every check; a check that raises is a gap too."""
    now_ts = time.time() if now_ts is None else now_ts
    gaps: Dict[str, dict] = {}
    for chk in (checks if checks is not None else CHECKS):
        try:
            for g in chk(progs, now_ts):
                gaps[g["key"]] = g
        except Exception as e:                       # noqa: BLE001 - reported
            g = _gap(chk.__name__, "(check failed)", [], "unknown",
                     f"{type(e).__name__}: {str(e)[:160]}",
                     "the coverage check itself failed; fix the check or the "
                     "file it reads")
            g["settle_secs"] = CHECK_FAILED_SETTLE_SECS
            gaps[g["key"]] = g
    return gaps


ONCE_MEMORY_DAYS = 30


def due(state: Dict[str, dict], gaps: Dict[str, dict], now_ts: float,
        realert_hours: float = REALERT_HOURS, baseline_once: bool = False):
    """(gaps to email now, new state). New on first sight; re-sent every
    realert_hours while open. A by-design exclusion ("once": a pilot's
    unadmitted artist) is sent once and remembered ONCE_MEMORY_DAYS after it
    closes, so next week's event of the same artist stays quiet; with
    baseline_once (the pass's first run) today's exclusions are recorded
    without an email. A gap with "settle_secs" is held that long after first
    sight (NEVER_READ_SETTLE_SECS). Any other closed gap leaves the state."""
    new_state: Dict[str, dict] = {}
    out = []
    for k, g in sorted(gaps.items()):
        st = dict(state.get(k) or {"first": now_ts})
        st["seen"] = now_ts
        if g.get("once"):
            st["once"] = True
        last = st.get("sent")
        if last is None and g.get("settle_secs") and \
                now_ts - float(st.get("first", now_ts)) < float(g["settle_secs"]):
            new_state[k] = st                        # a restart's window: wait a pass
            continue
        if last is None and baseline_once and g.get("once"):
            st["sent"] = now_ts                      # known on day one: no email
        elif last is None or (not g.get("once")
                              and now_ts - float(last) >= realert_hours * 3600.0):
            out.append((k, g, st.get("first", now_ts), last is None))
            st["sent"] = now_ts
        new_state[k] = st
    for k, st in state.items():                      # remembered exclusions
        if k not in new_state and st.get("once") and \
                now_ts - float(st.get("seen", 0)) < ONCE_MEMORY_DAYS * 86400:
            new_state[k] = st
    return out, new_state


def body(items, call=None) -> tuple:
    """(subject, text) for the due gaps. `call(gap) -> (call, why)` adds the
    family watch's quote-or-not advice under each (Jack 2026-10-19)."""
    n_new = sum(1 for _k, _g, _f, is_new in items if is_new)
    n_mk = sum(len(g["markets"]) for _k, g, _f, _n in items)
    subject = (f"IMM-WATCH model coverage: {len(items)} gap(s), {n_mk} market(s)"
               + (f", {n_new} new" if n_new else ""))
    lines = ["Paying markets in a per-entity-modeled family whose model has no",
             "entry for them. FAIL-OPEN = the bot quotes them without that",
             "model's protection; FAIL-CLOSED = they sit dark.", ""]
    by_fam = defaultdict(list)
    for k, g, first, is_new in items:
        by_fam[g["family"]].append((g, first, is_new))
    now = time.time()
    for fam in sorted(by_fam):
        lines.append(fam)
        for g, first, is_new in by_fam[fam]:
            age = (now - float(first)) / 3600.0
            tag = "NEW" if is_new else f"open {age:.0f}h"
            mk = g["markets"]
            mk_txt = ", ".join(mk[:4]) + (f" +{len(mk) - 4} more" if len(mk) > 4 else "")
            lines.append(f"  [{tag}] {g['entity']} -- FAIL-{g['fail'].upper()}: {g['why']}")
            if mk:
                lines.append(f"      markets: {mk_txt}")
            lines.append(f"      fix: {g['fix']}")
            if call is not None:
                try:
                    c, why = call(g)
                    lines.append(f"      call: {c} -- {why}")
                except Exception:                    # advice never costs the email
                    pass
        lines.append("")
    # a gap marked "once" (a known exclusion, the ended Carbon Arc feed) is
    # never re-sent: the footer says so rather than promising a daily re-send
    once = sum(1 for _k, g, _f, _n in items if g.get("once"))
    lines.append(("Sent once; not re-sent while open" if once == len(items) else
                  f"Re-sent every {REALERT_HOURS:g}h while open"
                  + (f" ({once} marked sent once are not)" if once else ""))
                 + " (imm_model_coverage.py, IMM family watch pass 5).")
    return subject, "\n".join(lines)


def main(argv=None) -> int:
    import imm_earnings_overrides as ieo
    import imm_feed_audit as ifa
    client = ieo.build_client()
    progs = ifa.fetch_active_programs(client)
    gaps = find_gaps(progs)
    if not gaps:
        print(f"model coverage: no gaps over {len(progs)} paying markets")
        return 0
    _subject, text = body([(k, g, time.time(), True) for k, g in sorted(gaps.items())])
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
