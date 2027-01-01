#!/usr/bin/env python3
"""
power_fair.py -- fairs for Kalshi's monthly wholesale power prices (Jack 2027-01-01: "ensure
upcoming crypto, treasury, commodities, power, hurricane markets will quote. build fairs where
necessary"): KXERCOTHOUM / KXERCOTNORTHM / KXERCOTWESTM, KXMISOINDM, KXPJMWESTM / KXPJMDOMM /
KXPJMAEPDAYM, seven strikes each, $203 a day a series.

THE MARKET. "If the all-hours average real-time power price at <hub> is above $K/MWh in
<month>": the simple average of every interval of the month (ERCOT's 15-minute prices on
Central days, the others' hourly ones on Eastern standard days), so each day that passes is a
known thirtieth of the answer.

THE MODEL. The month is what has happened plus the days left, and the days left average
LEVEL x exp(z), z = a normal of sd SD, or with chance STORM_Q x (days left / 31) the storm
case, N(STORM_MU, STORM_SD): January 2026's took ERCOT North's month to $53 and MISO's to $95
from a $35-46 December. Where LEVEL comes from differs by hub:
  ERCOT, MISO  the median of the last LEVEL_DAYS days' averages, from the operators' own pages
               (no key): of nine ways to set it, the one that missed the next 30 days least over
               14 months of the four hubs (sd of the log miss 0.36). Their month-to-date is
               the settlement's own: the pages reproduce the seven November and December
               months Kalshi has settled within 3 cents.
  PJM          NO PUBLIC PRICE READS WITHOUT A KEY, and no neighbour's price tracks it (MISO's
               Indiana hub ran 35%, 57% and 59% of PJM West in three weeks of November). LEVEL is the market's OWN: each
               hour of the last ANCHOR_H hours, the level that fits that hour's whole ladder of
               Kalshi's two-sided books, then the median hour. It is not an independent
               forecast: it says a strike fits its neighbours and the last two days, which is
               what a baited or a broken book does not. It must sit within ANCHOR_RATIO of the
               hub's last settled Kalshi weeks (the exact prices, two weeks late).

SCORED (this module's own functions on November's and December's events, every 4 h, books 25c
wide or tighter; Brier, fair / mid): ERCOT (6 events) 0.078 / 0.063 with more than 14 days left,
0.052 / 0.041 at 7-14, 0.040 / 0.027 at 3-7; MISO (2) 0.096 / 0.136, 0.039 / 0.043, 0.002 /
0.002; PJM (6, 4) 0.184 / 0.179, 0.118 / 0.081. The median distance from the mid is 4-8c. So the
MARKET IS THE BETTER FORECASTER on ERCOT and PJM: this is a wide band that catches a baited or a
broken book, never a price to lead on. Fourteen events of two months: thin. SD and the storm
case are a judgment on 14 months of daily prices, one winter in them.

FAILS CLOSED: no fair on a rule text it does not read, with the newest complete day more than
MAX_LAG_DAYS old, when the operator's pages stop answering (the fair keeps the time of the last
good read and ages out under the bot's own limit), in a price spike (ERCOT's last hour over
SPIKE_X levels), or inside the last STOP_DAYS (PJM: PJM_STOP_DAYS -- there the month-to-date is
known to others and not to us).

The file is bway_fair's shape for the bot's loader (markets: p / event / fetched_at); `days`
keeps the daily averages, so a restart reads only what is missing.

usage: python power_fair.py [--out FILE]   (dry run: fairs vs Kalshi's book)
"""
import argparse
import json
import math
import os
from replace_retry import replace_retry
import re
import statistics
import time
from calendar import month_name, monthrange
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

import requests

from ercot_fair import _iso_z, _read_json, central_date

USER_AGENT = "power-price-reader/1.0"
HTTP_TIMEOUT = 20
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
ERCOT_URL = "https://www.ercot.com/content/cdr/html/{:%Y%m%d}_real_time_spp.html"
MISO_URL = "https://docs.misoenergy.org/marketreports/{:%Y%m%d}_rt_lmp_{}.csv"
MISO_ROW = "INDIANA.HUB,Hub,LMP,"
# series -> (the hub as the rules name it, the source, its key there, its weekly series)
HUBS: Dict[str, Tuple[str, str, str, str]] = {
    "KXERCOTHOUM": ("ERCOT Houston Hub", "ercot", "HB_HOUSTON", "KXERCOTHOUW"),
    "KXERCOTNORTHM": ("ERCOT North Hub", "ercot", "HB_NORTH", "KXERCOTNORTHW"),
    "KXERCOTWESTM": ("ERCOT West Hub", "ercot", "HB_WEST", "KXERCOTWESTW"),
    "KXMISOINDM": ("MISO Indiana Hub", "miso", "INDIANA", "KXMISOINDW"),
    "KXPJMWESTM": ("PJM Western Hub", "pjm", "", "KXPJMWESTW"),
    "KXPJMDOMM": ("PJM Dominion Hub", "pjm", "", "KXPJMDOMW"),
    "KXPJMAEPDAYM": ("PJM AEP-Dayton Hub", "pjm", "", "KXPJMAEPDAYW"),
}
SERIES = frozenset(HUBS)
SD = 0.32                        # of log(the days left / LEVEL)
STORM_Q, STORM_MU, STORM_SD = 0.12, 0.6, 0.5
LEVEL_DAYS = 30
LEVEL_MIN_DAYS = 20
LEVEL_FLOOR = 5.0                # $/MWh, the least a level is (West goes negative)
MAX_LAG_DAYS = 3                 # MISO posts a day's prices the next day, now and then later
STOP_DAYS = 3.0
PJM_STOP_DAYS = 7.0
SPIKE_X, SPIKE_MIN = 5.0, 150.0  # ERCOT's last hour over both: no fair until it is back under
ANCHOR_H = 48
ANCHOR_MIN_HOURS = 4
ANCHOR_MAX_SPREAD_C = 25.0
ANCHOR_RATIO = (0.5, 2.0)
ANCHOR_TTL_SECS = 1800
EVENTS_TTL_SECS = 900
DAYS_TTL_SECS = 900              # today's ERCOT page, and a day not posted yet
MAX_PAGES = 130                  # days read in one pass, READERS at a time (a first start: 60-120)
READERS = 4
DAYS_KEEP = 70
_RULE_RE = re.compile(r"If the all-hours average real-time power price at (.+?) is above "
                      r"\$([\d.,]+)/MWh in ([A-Z][a-z]+) (\d{4}), then the market resolves to Yes\.")
_MONTHS = {n: i for i, n in enumerate(month_name) if n}


def _log(msg: str) -> None:
    print(f"{_iso_z(datetime.now(timezone.utc))} [power-fair] {msg}", flush=True)


def _ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


# ---- the model ------------------------------------------------------------------------------
def p_above(k: float, level: float, days_total: float, days_done: float = 0.0,
            done_avg: float = 0.0) -> float:
    """P(the month's average > k), `days_done` of its `days_total` days having averaged
    `done_avg` and the rest to come at `level`."""
    left = days_total - days_done
    if left <= 1e-9:
        return float(done_avg > k)
    need = (k * days_total - done_avg * days_done) / left
    if need <= 0:
        return 1.0
    z = math.log(need / level)
    q = STORM_Q * min(1.0, left / 31.0)
    return (1 - q) * _ncdf(-z / SD) + q * _ncdf(-(z - STORM_MU) / STORM_SD)


def level_of(days: Dict[str, list], before: date) -> Optional[float]:
    """The median of the LEVEL_DAYS days' averages before `before`, or None."""
    v = [days[d][1] for d in (str(before - timedelta(days=i)) for i in range(1, LEVEL_DAYS + 1)) if d in days]
    if len(v) < LEVEL_MIN_DAYS:
        return None
    return max(LEVEL_FLOOR, statistics.median(v))


def month_state(days: Dict[str, list], year: int, month: int, today: date,
                part: Optional[list] = None) -> dict:
    """{total, done, avg, level, newest} at `today`: the month's days with a price, in order from
    its first (a gap ends them: the days after it count as still to come), today's hours so far
    (`part` = [share of the day, average]) when yesterday is in."""
    n = monthrange(year, month)[1]
    got, d = [], date(year, month, 1)
    while d.month == month and d < today and str(d) in days:
        got.append(days[str(d)][1])
        d += timedelta(days=1)
    done, tot = float(len(got)), sum(got)
    if part and d == today and d.month == month and 0 < part[0] <= 1:
        done, tot = done + part[0], tot + part[0] * part[1]
    newest = max((x for x in days if x < str(today)), default=None)
    return {"total": n, "done": done, "avg": tot / done if done else 0.0, "level": level_of(days, d),
            "newest": newest}


def fit_level(ladder: List[Tuple[float, float]], days_total: float) -> Optional[float]:
    """The level whose ladder has the same mean price as `ladder` [(strike, mid 0-1)], two
    strikes or more, or None."""
    if len(ladder) < 2:
        return None
    want = sum(m for _k, m in ladder)
    lo, hi = 1.0, 2000.0
    for _ in range(60):
        mid = math.sqrt(lo * hi)
        if sum(p_above(k, mid, days_total) for k, _m in ladder) < want:
            lo = mid
        else:
            hi = mid
    return math.sqrt(lo * hi)


def anchor_level(hours: Dict[int, List[Tuple[float, float]]], days_total: float,
                 now_ts: float) -> Tuple[Optional[float], int]:
    """(the median hour's fitted level, the hours behind it) over the last ANCHOR_H."""
    v = [x for t, lad in hours.items() if now_ts - ANCHOR_H * 3600 <= t <= now_ts + 3600
         for x in [fit_level(lad, days_total)] if x]
    return (statistics.median(v), len(v)) if len(v) >= ANCHOR_MIN_HOURS else (None, len(v))


# ---- Kalshi ---------------------------------------------------------------------------------
def parse_market(series: str, m: dict) -> dict:
    """{k, year, month} of a monthly strike, or {err}."""
    hub = HUBS.get(series)
    mm = _RULE_RE.fullmatch((m.get("rules_primary") or "").strip())
    sec = m.get("rules_secondary") or ""
    if hub is None or mm is None or mm.group(1) != hub[0]:
        return {"err": "the rules do not name this hub's monthly average"}
    if "Simple average of all applicable" not in sec or m.get("strike_type") != "greater":
        return {"err": "not a simple average above a strike"}
    mon = _MONTHS.get(mm.group(3))
    k = float(mm.group(2).replace(",", ""))
    try:
        if mon is None or abs(float(m.get("floor_strike")) - k) > 1e-9:
            raise ValueError
        close = datetime.fromisoformat(str(m["close_time"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return {"err": "strike, month or close unreadable"}
    year = int(mm.group(4))
    end = datetime(year, mon, monthrange(year, mon)[1], tzinfo=timezone.utc) + timedelta(days=1)
    if not timedelta(0) < close - end < timedelta(hours=8):
        return {"err": "it does not close at its month's end"}
    return {"k": k, "year": year, "month": mon}


def _public_get(path: str, params: dict) -> dict:
    for attempt in range(3):
        r = requests.get(KALSHI + path, params=params, timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT})
        if (r.status_code == 429 or r.status_code >= 500) and attempt < 2:
            time.sleep(3 * (attempt + 1) ** 2)
            continue
        r.raise_for_status()
        return r.json() or {}
    return {}


def read_events(get: Callable) -> Dict[str, dict]:
    """{event: {series, year, month, markets: {ticker: k}, err?}} of the seven open ladders."""
    out: Dict[str, dict] = {}
    for s in sorted(HUBS):
        for m in get("/markets", {"series_ticker": s, "status": "open", "limit": 200}).get("markets") or []:
            e = out.setdefault(m["event_ticker"], {"series": s, "markets": {}})
            sp = parse_market(s, m)
            if "err" in sp:
                e["err"] = f"{m['ticker']}: {sp['err']}"
                continue
            if (e.setdefault("year", sp["year"]), e.setdefault("month", sp["month"])) != (sp["year"], sp["month"]):
                e["err"] = "two months in one event"
            e["markets"][m["ticker"]] = sp["k"]
    return out


def read_anchor(get: Callable, ev: dict, now_ts: float) -> dict:
    """{level, hours, weeks, why?} of a PJM ladder (anchor_level, checked against the weeks)."""
    hours: Dict[int, List[Tuple[float, float]]] = {}
    for t, k in ev["markets"].items():
        js = get(f"/series/{ev['series']}/markets/{t}/candlesticks",
                 {"start_ts": int(now_ts - ANCHOR_H * 3600), "end_ts": int(now_ts), "period_interval": 60})
        for c in js.get("candlesticks") or []:
            try:
                b = 100 * float((c.get("yes_bid") or {})["close_dollars"])
                a = 100 * float((c.get("yes_ask") or {})["close_dollars"])
            except (KeyError, TypeError, ValueError):
                continue
            if b >= 1 and a <= 99 and 0 < a - b <= ANCHOR_MAX_SPREAD_C:
                hours.setdefault(int(c["end_period_ts"]), []).append((k, (a + b) / 200.0))
    n = monthrange(ev["year"], ev["month"])[1]
    lvl, cnt = anchor_level(hours, n, now_ts)
    wk: Dict[str, float] = {}
    for m in get("/markets", {"series_ticker": HUBS[ev["series"]][3], "status": "settled", "limit": 60}).get("markets") or []:
        try:
            wk[m["close_time"]] = float(m["expiration_value"])
        except (KeyError, TypeError, ValueError):
            continue
    weeks = [wk[t] for t in sorted(wk)[-3:]]
    out = {"level": lvl, "hours": cnt, "weeks": weeks, "at": now_ts}
    if lvl is None:
        out["why"] = f"{cnt} hour(s) with a readable ladder in {ANCHOR_H} h, {ANCHOR_MIN_HOURS} needed"
    elif not weeks:
        out["why"] = "no settled week to check the market's level against"
    elif not ANCHOR_RATIO[0] <= lvl / statistics.mean(weeks) <= ANCHOR_RATIO[1]:
        out["why"] = f"the market's level ${lvl:.0f} is far from the last weeks' ${statistics.mean(weeks):.0f}"
    return out


# ---- the operators' pages ---------------------------------------------------------------------
def _http(url: str) -> Optional[str]:
    """The page, or None when the day is not posted (404). A MISO file (1.3 MB) is read only to
    its hub's row, about a quarter of the way in."""
    with requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=HTTP_TIMEOUT, stream=True) as r:
        if r.status_code == 404:
            return None
        r.raise_for_status()
        if not url.endswith(".csv"):
            return r.text
        for line in r.iter_lines(chunk_size=32768):
            if line.startswith(MISO_ROW.encode()):
                return line.decode()
        return ""


def parse_ercot(text: str) -> Dict[str, List[float]]:
    """{hub: its 15-minute prices} of a real_time_spp page; {} when it holds none."""
    hd, out = None, {}
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S):
        c = [re.sub(r"<[^>]+>|&nbsp;", "", x).strip() for x in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, re.S)]
        if "HB_HOUSTON" in c:
            hd = {h: c.index(h) for h in ("HB_HOUSTON", "HB_NORTH", "HB_WEST") if h in c}
        elif hd and len(c) > max(hd.values()):
            try:
                v = {h: float(c[i].replace(",", "")) for h, i in hd.items()}
            except ValueError:
                continue
            for h, x in v.items():
                out.setdefault(h, []).append(x)
    return out


def parse_miso(text: str) -> List[float]:
    for line in text.splitlines():
        if line.startswith(MISO_ROW):
            return [float(x) for x in line[len(MISO_ROW):].split(",") if x.strip()]
    return []


def update_days(store: Dict[str, dict], now: datetime, first: date,
                get_text: Callable[[str], Optional[str]] = _http
                ) -> Tuple[Dict[str, list], List[str], Dict[str, bool]]:
    """Fill `store` ({hub key: {day: [n, average]}}) with the days from `first` to yesterday
    that it lacks; (today's ERCOT hours so far {hub: [share, average, last hour's average]},
    the errors, {source: did it answer}: ERCOT for today's page, MISO for any of its days).
    A MISO day read off the preliminary file is read again for the final one, which replaces
    it on MISO's site a day or two later."""
    errs, today_part = [], {}
    c_today = central_date(now)
    e_today = (now - timedelta(hours=5)).date()                # MISO's days are EST all year

    def ercot(d: date):
        return parse_ercot(get_text(ERCOT_URL.format(d)) or "")

    def miso(d: date):
        for kind in (("final",) if str(d) in store.get("INDIANA", {}) else ("final", "prelim")):
            v = parse_miso(get_text(MISO_URL.format(d, kind)) or "")
            if len(v) >= 23:
                return [len(v), sum(v) / len(v), kind]
        return None

    jobs = [(ercot, "ERCOT", d) for d in (first + timedelta(days=i) for i in range((c_today - first).days + 1))
            if d == c_today or not all(str(d) in store.get(h, {}) for h in ("HB_HOUSTON", "HB_NORTH", "HB_WEST"))]
    jobs += [(miso, "MISO", d) for d in (first + timedelta(days=i) for i in range((e_today - first).days))
             if (store.get("INDIANA", {}).get(str(d)) or [0, 0, ""])[2] != "final"]
    jobs = sorted(jobs, key=lambda j: j[2], reverse=True)[:MAX_PAGES]     # the newest days first

    def run(j):
        try:
            return j, j[0](j[2])
        except Exception as e:  # noqa: BLE001 -- the day stays missing and is asked for again
            return j, e
    with ThreadPoolExecutor(READERS) as ex:
        got = list(ex.map(run, jobs))
    miso_px = [px for (_f, src, _d), px in got if src == "MISO"]
    ok = {"ercot": any(src == "ERCOT" and d == c_today and not isinstance(px, Exception)
                       for (_f, src, d), px in got),
          "miso": not miso_px or any(not isinstance(px, Exception) for px in miso_px)}
    for (_f, src, d), px in got:
        if isinstance(px, Exception):
            errs.append(f"{src} {d}: {type(px).__name__}: {str(px)[:60]}")
            continue
        if src == "MISO":
            if px:
                store.setdefault("INDIANA", {})[str(d)] = px
            continue
        for h, v in px.items():
            if d == c_today:
                today_part[h] = [min(1.0, len(v) / 96.0), sum(v) / len(v), sum(v[-4:]) / len(v[-4:])]
            elif len(v) >= 92:                     # (96; 92 and 100 on the clock-change days)
                store.setdefault(h, {})[str(d)] = [len(v), sum(v) / len(v), "final"]
    for h in store:
        for d in sorted(store[h])[:-DAYS_KEEP]:
            del store[h][d]
    return today_part, errs, ok


# ---- an event ---------------------------------------------------------------------------------
def event_fair(ev: dict, store: Dict[str, dict], part: Dict[str, list], anchor: Optional[dict],
               now: datetime) -> dict:
    """{ps: {ticker: p}, level, days_left, ...} or {why}."""
    if ev.get("err"):
        return {"why": ev["err"]}
    _name, src, key, _w = HUBS[ev["series"]]
    y, mo = ev["year"], ev["month"]
    today = central_date(now) if src == "ercot" else (now - timedelta(hours=5)).date()
    if src == "pjm":
        total = monthrange(y, mo)[1]
        end = datetime(y, mo, total, 5, tzinfo=timezone.utc) + timedelta(days=1)
        left = (end - now).total_seconds() / 86400.0
        if left < PJM_STOP_DAYS:
            return {"why": f"{left:.1f} days left: PJM's month-to-date is not public", "days_left": left}
        if not anchor or anchor.get("why") or not anchor.get("level"):
            return {"why": (anchor or {}).get("why") or "the market's level not read", "days_left": left}
        lvl = anchor["level"]
        return {"ps": {t: p_above(k, lvl, total) for t, k in ev["markets"].items()}, "level": round(lvl, 2),
                "level_from": f"the market's own ladder, {anchor['hours']} h; last settled weeks {anchor['weeks']}",
                "days_left": round(left, 2)}
    days = store.get(key) or {}
    st = month_state(days, y, mo, today, (part.get(key) or [None])[:2] if part.get(key) else None)
    left = st["total"] - st["done"]
    info = {"days_left": round(left, 2), "month_to_date": round(st["avg"], 2), "days_done": round(st["done"], 2),
            "newest_day": st["newest"], "level_from": f"{LEVEL_DAYS} days of the operator's prices"}
    if st["newest"] is None or (today - date.fromisoformat(st["newest"])).days > MAX_LAG_DAYS:
        return dict(info, why=f"the newest price day is {st['newest']}")
    if st["level"] is None:
        return dict(info, why=f"under {LEVEL_MIN_DAYS} of the last {LEVEL_DAYS} days read")
    info["level"] = round(st["level"], 2)
    if left < STOP_DAYS:
        return dict(info, why=f"{left:.1f} days left")
    last = part[key][2] if part.get(key) and len(part[key]) > 2 else None
    if last is not None and last > max(SPIKE_MIN, SPIKE_X * st["level"]):
        return dict(info, why=f"a price spike: ${last:.0f} in the last hour")
    return dict(info, ps={t: p_above(k, st["level"], st["total"], st["done"], st["avg"])
                          for t, k in ev["markets"].items()})


def write_fair_file(path: str, now: Optional[datetime] = None, get_json: Optional[Callable] = None,
                    get_text: Callable[[str], Optional[str]] = _http) -> Tuple[int, int]:
    """Build and atomically write the fair file; (markets with a fair, events without one)."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    ts, old, errs = now.timestamp(), _read_json(path), []
    get = get_json or _public_get
    events, events_at = old.get("events") or {}, float(old.get("events_at") or 0)
    if not events or ts - events_at >= EVENTS_TTL_SECS:
        try:
            events, events_at = read_events(get), ts
        except Exception as e:  # noqa: BLE001 -- the cached list stands in
            errs.append(f"Kalshi events: {type(e).__name__}: {str(e)[:60]}")
    store, part = old.get("days") or {}, old.get("today") or {}
    days_at, src_at = float(old.get("days_at") or 0), dict(old.get("src_at") or {})
    months = [date(e["year"], e["month"], 1) for e in events.values() if "year" in e and HUBS[e["series"]][1] != "pjm"]
    if months and ts - days_at >= DAYS_TTL_SECS - 1:
        first = min([*months, now.date()]) - timedelta(days=LEVEL_DAYS + 1)
        part2, e2, ok = update_days(store, now, first, get_text)
        errs += e2
        days_at = ts
        part = part2 if ok["ercot"] else part
        src_at.update({k: ts for k, v in ok.items() if v})
    anchors = old.get("anchors") or {}
    out_m: Dict[str, dict] = {}
    out_e: Dict[str, dict] = {}
    for ev, e in sorted(events.items()):
        pjm = HUBS[e["series"]][1] == "pjm"
        if pjm and not e.get("err") and ts - float((anchors.get(ev) or {}).get("at") or 0) >= ANCHOR_TTL_SECS - 1:
            try:
                anchors[ev] = read_anchor(get, e, ts)
            except Exception as x:  # noqa: BLE001 -- the last read ages out under its own time
                errs.append(f"{ev} books: {type(x).__name__}: {str(x)[:60]}")
        r = event_fair(e, store, part, anchors.get(ev), now)
        at = float(((anchors.get(ev) or {}).get("at") if pjm else src_at.get(HUBS[e["series"]][1])) or 0)
        for t, p in (r.pop("ps", None) or {}).items():
            out_m[t] = {"p": round(p, 4), "event": ev, "fetched_at": _iso_z(datetime.fromtimestamp(at, timezone.utc))}
        out_e[ev] = r
    obj = {"generated_at": _iso_z(now), "markets": out_m, "event_fair": out_e, "events": events,
           "events_at": events_at, "days": store, "today": part, "days_at": days_at, "src_at": src_at,
           "anchors": {k: v for k, v in anchors.items() if k in events}, "errors": errs}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    replace_retry(tmp, path)
    return len(out_m), sum(1 for r in out_e.values() if r.get("why"))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(os.environ.get("TEMP", "."), "power_fair_dry.json"))
    a = ap.parse_args(argv)
    t0 = time.time()
    try:                                     # signed: the public endpoint throttles this box
        from kalshi_reads import kalshi_get as get
    except ImportError:
        get = _public_get
    n, miss = write_fair_file(a.out, get_json=get)
    js = _read_json(a.out)
    print(f"{n} markets priced, {miss} event(s) without, {time.time() - t0:.1f}s; errors {js['errors']}")
    for ev, r in js["event_fair"].items():
        print(ev, r)
        ms = {m["ticker"]: m for m in get("/markets", {"event_ticker": ev, "limit": 50}).get("markets") or []}
        print("   ", "  ".join(f"{k:g}: {100 * js['markets'][t]['p']:.0f} ({100 * float(ms[t].get('yes_bid_dollars') or 0):.0f}x"
                               f"{100 * float(ms[t].get('yes_ask_dollars') or 0):.0f})"
                               for t, k in sorted(js["events"][ev]["markets"].items(), key=lambda x: x[1]) if t in js["markets"] and t in ms))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
