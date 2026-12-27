#!/usr/bin/env python3
r"""datacenter_fair.py -- Data Center Map's state counts for the
KX<state>DATACENTERS family: the live read the IMM gate quotes against, the
log of every read, and the fair value of each strike (THE FAIR VALUE below).

Jack 2026-10-01: "allowlist the datacenter family, use the live feed to quote
realtime. and start the logger so we can hone the fair value." Data Center Map
gave permission the same day -- their terms otherwise forbid programmatic
reads ("only direct, human access via standard web browsers is permitted
unless otherwise authorized by a licensing agreement"). Keep the pace polite.

SETTLEMENT. "the whole-number summary count displayed on the Data Center Map
directory page for <state>" at 11:59:59 PM ET Dec 31 -- the page's "We
currently have N data centers listed" line. The page is server-rendered and
uncached (Vercel, cache-control no-store), so every read is the live count.
The same N is in the page title ("Texas Data Centers - 537 Facilities from
197 Operators"); the per-market breakdown does NOT always add up to it (Texas
on 10/1: 533 across 44 markets vs 537), so it is logged, never used as N.

THE FAIR VALUE (Jack 2026-12-26: "Build fair for data centers"). Kalshi's terms
count the HIGHEST figure displayed in the period, and it settles that way: every
2026 strike a count touched was settled YES within days, "at the end of December
31" ones too (Ohio's 290 on 12/17 at 291; the page is back at 287). So a strike's
fair is the chance the count TOUCHES it by the period's last minute:
  - r = the state's yearly log growth since spring 2025 (datacenter_history.json,
    Wayback Machine captures of the same pages), held to [R_LO, R_CAP];
  - the coming pace is A + W*r, with a Student-t(4) spread that is wider for a
    fast-growing state and for a small count;
  - around that pace the count wanders (NOISE_*, off our own log), which is what
    gives a flat state its touches; no strike is likelier than the count rising
    at all in the time left (LULL_*, off our log), which bites in the last weeks.
`python datacenter_fair.py backtest` scores it on five archive windows and on our
log. HONEST LIMITS: the archive holds only three or so separate draws of the
country's common pace (0.11 a year in 2025-26, 0.45 in 2024-25), and against a
base rate that KNOWS each window's outcome the model scores 0.40 to its 0.42 of
log loss. In the last two weeks it still says too much for the strikes just above
the count (0.48 said, 0.21 happened at 5 days), so the bot does not use it
there. It is a WIDE band, not a price: the bot's tolerance on it is 15c. Against
Kalshi's daily mids on the 2026 strikes (10/01-12/16, one common path, so weak
evidence) its log loss was .69 to the book's .68 in October, .38 to .51 in
November and .31 to .32 in December; where the two were 15c+ apart the model was
nearer the outcome on both sides (26% touched against a book at 46c and a model
at 17c; 54% against 27c and 56c).

FILES (written by the IMM's refresher thread every IMM_DC_REFRESH_SECS):
  datacenter_fair.json   {"updated_at", "states": {"TX": {"count",
                         "read_at", "changed_at", "prev_count"}}} -- what
                         the gate reads. changed_at = the first read that
                         saw the current count (null until a change is seen).
                         A failed read keeps the previous entry, which ages
                         out of the gate's TTL: the gate fails closed.
                         + "highs" {ST: [[last seen, count], ...]}, the counts
                         no later read has passed (highest_since: a touch stays
                         a touch when a listing is removed), and "markets"
                         {ticker: {p, event, fetched_at, need, count, high,
                         decided, growth, end}} for every open strike whose rules
                         parse; "unpriced" {ticker: why}.
  datacenter_counts_YYYY-MM-DD.jsonl  one row per read per state (UTC day):
                         kind "read" (count, title count, operators, market
                         count, ms) or "error"; plus kind "detail" -- the
                         per-market counts and Data Center Map's capacity
                         stats -- on the first read of a day and whenever the
                         count or the breakdown changes.

USAGE: python datacenter_fair.py --once [--states TX,PA] [--dir DIR]
       python datacenter_fair.py backtest
"""
import argparse
import glob
import json
import math
import os
from replace_retry import replace_retry  # a reader holding the file (the bot, the fair snapshotter) no longer costs a refresh (review R-261130-02)
import re
import sys
import time
from datetime import datetime, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

BASE = "https://www.datacentermap.com/{path}/"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/129.0 Safari/537.36 "
              "KL-datacenter-fair/1.0")
TIMEOUT = 20.0
PAUSE_SECS = 1.0              # between two state pages in one pass

# Data Center Map's state slugs (verified 2026-10-01 for the nine listed
# states; the rest follow the same lower-case, hyphenated form). DC has no
# verified slug: a series for it gets no read and stands aside.
STATE_SLUGS = {
    "AL": "alabama", "AK": "alaska", "AZ": "arizona", "AR": "arkansas",
    "CA": "california", "CO": "colorado", "CT": "connecticut",
    "DE": "delaware", "FL": "florida", "GA": "georgia", "HI": "hawaii",
    "ID": "idaho", "IL": "illinois", "IN": "indiana", "IA": "iowa",
    "KS": "kansas", "KY": "kentucky", "LA": "louisiana", "ME": "maine",
    "MD": "maryland", "MA": "massachusetts", "MI": "michigan",
    "MN": "minnesota", "MS": "mississippi", "MO": "missouri",
    "MT": "montana", "NE": "nebraska", "NV": "nevada",
    "NH": "new-hampshire", "NJ": "new-jersey", "NM": "new-mexico",
    "NY": "new-york", "NC": "north-carolina", "ND": "north-dakota",
    "OH": "ohio", "OK": "oklahoma", "OR": "oregon", "PA": "pennsylvania",
    "RI": "rhode-island", "SC": "south-carolina", "SD": "south-dakota",
    "TN": "tennessee", "TX": "texas", "UT": "utah", "VT": "vermont",
    "VA": "virginia", "WA": "washington", "WV": "west-virginia",
    "WI": "wisconsin", "WY": "wyoming",
}
# Country counts in the same family (KXMXDATACENTERS, listed 2026-12-25: "in
# Mexico during 2027"), read off the country's own page. Named one by one, on
# codes no US state uses: a country code in general can be a state's (CA, DE,
# IN). MX verified 2026-12-26: the page read 73.
COUNTRY_PATHS = {"MX": "mexico"}


def page_path(code: str) -> Optional[str]:
    """The site path of a state's or listed country's page, else None."""
    if code in STATE_SLUGS:
        return f"usa/{STATE_SLUGS[code]}"
    return COUNTRY_PATHS.get(code)


_VISIBLE_RE = re.compile(
    r"We currently have\s*(?:<[^>]+>\s*)*([0-9][0-9,]*)\s*(?:<[^>]+>\s*)*data centers",
    re.I)
_TITLE_RE = re.compile(
    r"Data Centers\s*-\s*([0-9][0-9,]*)\s+Facilities(?:\s+from\s+([0-9][0-9,]*)\s+Operators)?",
    re.I)
_NEXT_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_STAT_KEYS = ("operators", "mw_live", "mw_planned", "mw_pipeline",
              "mw_builtout", "mw_referenced")


def _int(s: str) -> int:
    return int(s.replace(",", ""))


def parse_page(html: str) -> dict:
    """The counts on one state page. Raises ValueError without a count."""
    vis = _VISIBLE_RE.search(html)
    title = _TITLE_RE.search(html)
    out: dict = {"count": None, "title_count": None, "operators": None,
                 "markets": None, "geo_sum": None, "geos": {}, "stats": {}}
    if title:
        out["title_count"] = _int(title.group(1))
        if title.group(2):
            out["operators"] = _int(title.group(2))
    nd = _NEXT_RE.search(html)
    if nd:
        try:
            pp = (json.loads(nd.group(1)).get("props") or {}).get("pageProps") or {}
        except ValueError:
            pp = {}
        geos = (pp.get("mapdata") or {}).get("geos") or []
        for g in geos:
            p = g.get("properties") or {}
            if p.get("link") is not None and p.get("datacenters") is not None:
                out["geos"][str(p["link"])] = int(p["datacenters"])
        if geos:
            out["markets"] = len(geos)
            out["geo_sum"] = sum(out["geos"].values())
        dcs = (((pp.get("geodata") or {}).get("meta_stats") or {}).get("dcs")) or {}
        out["stats"] = {k: dcs.get(k) for k in _STAT_KEYS if k in dcs}
        if out["title_count"] is None:
            t2 = _TITLE_RE.search(str(pp.get("pageTitle") or ""))
            if t2:
                out["title_count"] = _int(t2.group(1))
                if t2.group(2):
                    out["operators"] = _int(t2.group(2))
    # The displayed summary line is what settles; the title carries the same
    # number and stands in only if the line's markup ever changes.
    out["count"] = _int(vis.group(1)) if vis else out["title_count"]
    if out["count"] is None:
        raise ValueError("no data center count on the page")
    return out


def fetch_page(path: str, session=None) -> str:
    import requests
    get = (session or requests).get
    r = get(BASE.format(path=path), headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT)
    r.raise_for_status()
    return r.text


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def _append(log_dir: str, rows: List[dict], now: float) -> None:
    if not rows:
        return
    day = datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-%d")
    os.makedirs(log_dir, exist_ok=True)
    with open(os.path.join(log_dir, f"datacenter_counts_{day}.jsonl"), "a",
              encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")


# ---------------------------------------------------------------------------
# THE FAIR VALUE (module docstring)
# ---------------------------------------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))
HISTORY_FILE = os.path.join(HERE, "datacenter_history.json")   # {ST: [[date, count], ...]}
ET = ZoneInfo("America/New_York")
YEAR_S = 365 * 86400.0
ANCHOR = datetime(2025, 4, 17, tzinfo=timezone.utc)   # r is measured from the capture nearest this
ANCHOR_TOL_DAYS = 75
A, W = 0.03, 0.75                  # the coming pace = A + W*r
R_LO, R_CAP = -0.10, 0.40
SPREAD0, SPREAD_G, SPREAD_N = 0.10, 0.30, 1.2      # hypot(SPREAD0 + SPREAD_G*pace, SPREAD_N/sqrt(count))
NOISE0, NOISE_G = 0.05, 0.35       # the count's own wander, per sqrt(year)
LULL0, LULL_G = 0.025, 0.35        # days on which the count rises at all, a day (our log: FL 0.02, TX 0.21)
MIN_COUNT = 40                     # the fit's states start at 45: a smaller count is not priced
P_EDGE = 0.005                     # no strike is called surer than this


def _t4_quantile(q: float) -> float:
    a = math.sqrt(4 * q * (1 - q))
    return math.copysign(2 * math.sqrt(max(0.0, math.cos(math.acos(a) / 3) / a - 1)), q - 0.5)


_T4 = [_t4_quantile((i + 0.5) / 60) for i in range(60)]


def _log_ncdf(z: float) -> float:
    if z > -30:
        return math.log(max(0.5 * math.erfc(-z / math.sqrt(2)), 1e-300))
    return -z * z / 2 - math.log(-z * math.sqrt(2 * math.pi))


def _walk_touch(x: float, mu: float, sd: float) -> float:
    """P(a walk drifting to mu with end spread sd ever reaches x > 0)."""
    return min(1.0, math.exp(_log_ncdf((mu - x) / sd))
               + math.exp(min(0.0, 2 * mu * x / (sd * sd) + _log_ncdf((-x - mu) / sd))))


def touch_prob(count: int, need: int, r: float, years: float) -> float:
    """P(the count reads `need` or more at some time in the next `years`)."""
    if need <= count:
        return 1 - P_EDGE
    if years <= 0:
        return P_EDGE
    pace = A + W * max(R_LO, min(R_CAP, r))
    g = max(pace, 0.0)
    spread = math.hypot(SPREAD0 + SPREAD_G * g, SPREAD_N / math.sqrt(count))
    sd = (NOISE0 + NOISE_G * g) * math.sqrt(years)
    x = math.log((need - 0.5) / count)
    p = sum(_walk_touch(x, (pace + spread * t) * years, sd) for t in _T4) / len(_T4)
    moves = 1 - math.exp(-(LULL0 + LULL_G * g) * years * 365)     # it rises at all by then
    return min(1 - P_EDGE, max(P_EDGE, min(p, moves)))


def load_history(path: str = HISTORY_FILE) -> Dict[str, List[Tuple[float, int]]]:
    return {st: [(datetime.fromisoformat(d).replace(tzinfo=timezone.utc).timestamp(), int(c))
                 for d, c in rows] for st, rows in _load(path).items()}


def nearest(rows: List[Tuple[float, int]], ts: float,
            tol_days: float) -> Optional[Tuple[float, int]]:
    near = [(abs(t - ts), t, c) for t, c in rows if abs(t - ts) <= tol_days * 86400]
    return min(near)[1:] if near else None


def growth(rows: List[Tuple[float, int]], count: int, now: float) -> Optional[float]:
    """r: the yearly log growth from the archive's spring-2025 count to `count`."""
    a = nearest(rows, ANCHOR.timestamp(), ANCHOR_TOL_DAYS)
    return math.log(count / a[1]) / ((now - a[0]) / YEAR_S) if a and count > 0 else None


_RULE_RE = re.compile(
    r"If the number of data centers listed by Data Center Map in (?P<place>[A-Z][A-Za-z ]+?) "
    r"(?:during (?P<y1>20\d\d)"
    r"|at the end of (?:December 31, )?(?P<y2>20\d\d)(?: at 11:59 PM ET)?"
    r"|before the end of (?P<y3>20\d\d)) "
    r"is (?P<how>at least|above) (?P<n>\d[\d,]*), then the market resolves to Yes\.?", re.I)


def parse_market(m: dict) -> Tuple[Optional[dict], str]:
    """({ticker, event, state, need, start, end}, "") off a Kalshi market's own
    rules, else (None, why): a wording not read before is never priced."""
    t = str(m.get("ticker") or "")
    sm = re.fullmatch(r"KX([A-Z]{2})DATACENTERS-.+-T(\d+)", t)
    if not sm:
        return None, "ticker"
    st, strike = sm.group(1), int(sm.group(2))
    r = _RULE_RE.fullmatch(" ".join(str(m.get("rules_primary") or "").split()))
    if not r:
        return None, "rules wording"
    if r["place"].lower().replace(" ", "-") != (page_path(st) or "").rsplit("/", 1)[-1]:
        return None, f"rules name {r['place']}"
    above = r["how"].lower() == "above"
    if _int(r["n"]) != strike or m.get("strike_type") != ("greater" if above else "greater_or_equal"):
        return None, "strike and rules differ"
    year = int(r["y1"] or r["y2"] or r["y3"])
    end = datetime(year + 1, 1, 1, tzinfo=ET).timestamp()
    try:
        start = datetime.fromisoformat(str(m["open_time"]).replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError):
        return None, "no open time"
    if r["y1"]:                         # "during 2027": figures shown from its first minute
        start = max(start, datetime(year, 1, 1, tzinfo=ET).timestamp())
    return {"ticker": t, "event": str(m.get("event_ticker") or t.rsplit("-", 1)[0]), "state": st,
            "need": strike + above, "start": start, "end": end}, ""


def list_markets(get_json: Callable, states: Iterable[str]) -> List[dict]:
    """Every open market of the states' series."""
    out: List[dict] = []
    for st in sorted(set(states)):
        cursor = None
        for _ in range(20):
            p = {"series_ticker": f"KX{st}DATACENTERS", "status": "open", "limit": 1000}
            if cursor:
                p["cursor"] = cursor
            page = get_json("/markets", p) or {}
            items = page.get("markets") or []
            out += items
            cursor = page.get("cursor")
            if not cursor or not items:
                break
    return out


def add_high(highs: List[list], ts: float, count: int) -> List[list]:
    """`highs` ([[last seen, count], ...], oldest first, counts falling) with one more read."""
    return [h for h in highs if h[1] > count] + [[ts, count]]


def highest_since(highs: List[list], start: float) -> Optional[int]:
    """The highest count read at or after `start`, else None."""
    return next((c for ts, c in highs if ts >= start), None)


def price_markets(markets: List[dict], states: Dict[str, dict], highs: Dict[str, List[list]],
                  history: Dict[str, List[Tuple[float, int]]], now: float
                  ) -> Tuple[Dict[str, dict], Dict[str, str]]:
    """({ticker: priced entry}, {ticker: why it has none}). An entry carries its
    count's own read time, so a state that stops reading ages out."""
    priced: Dict[str, dict] = {}
    unpriced: Dict[str, str] = {}
    for m in markets:
        t = str(m.get("ticker") or "")
        spec, why = parse_market(m)
        if spec is None:
            unpriced[t] = why
            continue
        e = states.get(spec["state"]) or {}
        count = e.get("count")
        r = growth(history.get(spec["state"]) or [], count, now) if count else None
        if not count:
            why = "no count"
        elif now >= spec["end"]:
            why = "period over"
        elif r is None:
            why = "no spring 2025 count"
        elif count < MIN_COUNT:
            why = f"count under {MIN_COUNT}"
        if why:
            unpriced[t] = why
            continue
        high = highest_since(highs.get(spec["state"]) or [], spec["start"])
        decided = high is not None and high >= spec["need"]
        p = 1 - P_EDGE if decided else touch_prob(count, spec["need"], r, (spec["end"] - now) / YEAR_S)
        priced[t] = {"p": round(p, 4), "event": spec["event"], "fetched_at": e["read_at"],
                     "need": spec["need"], "count": count, "high": high, "decided": decided,
                     "growth": round(r, 3), "end": _iso(spec["end"])}
    return priced, unpriced


# --- backtest -----------------------------------------------------------------
_BT_WINDOWS = (("2023-09-29", "2024-07-15", "2025-04-17"), ("2024-02-26", "2024-10-15", "2025-04-17"),
               ("2024-02-26", "2025-04-17", "2026-12-27"), ("2025-04-17", "2026-10-01", "2026-12-27"),
               ("2023-09-29", "2024-02-26", "2025-04-17"))
_BT_MOVES = (.02, .05, .1, .2, .3, .45, .6, .8)


def _loss(p: float, y: bool) -> float:
    return -math.log(p if y else 1 - p)


def daily_log(log_dir: str) -> Dict[str, List[Tuple[float, int]]]:
    """Our own log: each UTC day's last read per state."""
    out: Dict[str, Dict[float, int]] = {}
    for f in sorted(glob.glob(os.path.join(log_dir, "datacenter_counts_*.jsonl"))):
        day = datetime.fromisoformat(f[-16:-6]).replace(tzinfo=timezone.utc).timestamp()
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                if '"kind":"read"' in line:
                    r = json.loads(line)
                    out.setdefault(r["state"], {})[day] = r["count"]
    return {st: sorted(v.items()) for st, v in out.items()}


def backtest(log_dir: str) -> None:
    hist, log = load_history(), daily_log(log_dir)
    full = {st: sorted(dict(rows + log.get(st, [])).items()) for st, rows in hist.items() if st != "USA"}

    def at(d: str) -> float:
        return datetime.fromisoformat(d).replace(tzinfo=timezone.utc).timestamp()
    print("archive windows (growth measured first to second, priced second to third; log loss a strike):")
    tot = []
    for a, b, c in _BT_WINDOWS:
        rows = []
        for v in full.values():
            pa, pb, pc = (nearest(v, at(x), ANCHOR_TOL_DAYS) for x in (a, b, c))
            if not (pa and pb and pc) or not pa[0] < pb[0] < pc[0] or pb[1] < 45 \
                    or pb[0] - pa[0] < 120 * 86400 or pc[0] - pb[0] < 60 * 86400:
                continue
            r = math.log(pb[1] / pa[1]) / ((pb[0] - pa[0]) / YEAR_S)
            top = max(n for t, n in v if pb[0] < t <= pc[0])
            for x in _BT_MOVES:
                need = math.ceil(pb[1] * math.exp(x))
                rows.append((touch_prob(pb[1], need, r, (pc[0] - pb[0]) / YEAR_S), top >= need, x))
        base = {x: sum(y for _, y, z in rows if z == x) / sum(z == x for _, _, z in rows) for x in _BT_MOVES}
        model = sum(_loss(p, y) for p, y, _ in rows) / len(rows)
        known = sum(_loss(min(1 - P_EDGE, max(P_EDGE, base[x])), y) for _, y, x in rows) / len(rows)
        tot.append((model, known))
        print(f"  {a} > {b} > {c}: {len(rows) // len(_BT_MOVES)} places, model {model:.3f}, "
              f"base rate that knows the window {known:.3f}")
    print(f"  mean: model {sum(m for m, _ in tot) / len(tot):.3f}, base rate {sum(k for _, k in tot) / len(tot):.3f}")
    print("our log since 2026-10-01 (one common path, overlapping windows):")
    for days in (5, 14, 30, 60):
        got = []
        for st, v in log.items():
            for t, n in v[::7]:
                ahead = [c for q, c in v if t < q <= t + days * 86400]
                r = growth(hist.get(st) or [], n, t)
                if t + days * 86400 > v[-1][0] or not ahead or r is None:
                    continue
                for x in (.005, .01, .02, .04, .07, .12):
                    need = n + max(1, round(n * x))
                    got.append((touch_prob(n, need, r, days / 365), max(ahead) >= need))
        cells = []
        for lo in (0, .2, .4, .6, .8):
            c = [(p, y) for p, y in got if lo <= p < lo + .2]
            if c:
                cells.append(f"{sum(p for p, _ in c) / len(c):.2f} -> {sum(y for _, y in c) / len(c):.2f} ({len(c)})")
        print(f"  {days} days: loss {sum(_loss(p, y) for p, y in got) / max(1, len(got)):.3f}; "
              "said -> happened (n): " + ", ".join(cells))


def _kalshi_get(path: str, params: dict) -> dict:
    sys.path.insert(0, HERE)
    from kalshi_reads import kalshi_get  # noqa: E402
    return kalshi_get(path, params, prefer="signed")


def write_fair_file(path: str, log_dir: str, states: Iterable[str],
                    now: Optional[float] = None,
                    fetch: Optional[Callable[[str], str]] = None,
                    pause: float = PAUSE_SECS, markets: Iterable[dict] = ()
                    ) -> Tuple[int, List[str], List[str]]:
    """Read every state in `states`, append the log rows and rewrite `path`,
    `markets` (list_markets' rows) priced off the counts just read.
    Returns (states read, states that failed, changes as text)."""
    prev = _load(path)
    entries: Dict[str, dict] = dict(prev.get("states") or {})
    details: Dict[str, str] = dict(prev.get("detail_keys") or {})
    highs: Dict[str, List[list]] = dict(prev.get("highs") or {})
    rows: List[dict] = []
    changes: List[str] = []
    ok, failed = 0, []
    fetch = fetch or fetch_page
    for i, st in enumerate(sorted(set(states))):
        page_at = page_path(st)
        if not page_at:
            failed.append(st)
            continue
        if i and pause:
            time.sleep(pause)
        t0 = time.time()
        ts = now if now is not None else t0
        try:
            page = parse_page(fetch(page_at))
        except Exception as e:
            failed.append(st)
            rows.append({"ts": _iso(ts), "kind": "error", "state": st,
                         "err": f"{type(e).__name__}: {str(e)[:160]}"})
            continue
        ms = int((time.time() - t0) * 1000)
        ok += 1
        old = entries.get(st) or {}
        changed_at = old.get("changed_at")
        prev_count = old.get("prev_count")
        if old.get("count") is not None and old["count"] != page["count"]:
            changed_at, prev_count = _iso(ts), old["count"]
            changes.append(f"{st} {old['count']} -> {page['count']}")
        entries[st] = {"count": page["count"], "read_at": _iso(ts),
                       "changed_at": changed_at, "prev_count": prev_count}
        highs[st] = add_high(highs.get(st) or [], ts, page["count"])
        rows.append({"ts": _iso(ts), "kind": "read", "state": st,
                     "count": page["count"], "title_count": page["title_count"],
                     "operators": page["operators"], "markets": page["markets"],
                     "ms": ms})
        key = json.dumps([page["count"], page["geos"]], sort_keys=True)
        day = _iso(ts)[:10]
        if details.get(st) != f"{day}|{key}":
            details[st] = f"{day}|{key}"
            rows.append({"ts": _iso(ts), "kind": "detail", "state": st,
                         "count": page["count"], "geo_sum": page["geo_sum"],
                         "geos": page["geos"], "stats": page["stats"]})
    _append(log_dir, rows, now if now is not None else time.time())
    at = now if now is not None else time.time()
    priced, unpriced = price_markets(list(markets), entries, highs, load_history(), at)
    out = {"updated_at": _iso(at), "states": entries, "detail_keys": details,
           "highs": highs, "markets": priced, "unpriced": unpriced}
    tmp = path + ".tmp"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f)
    replace_retry(tmp, path)
    return ok, failed, changes


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", nargs="?", choices=["backtest"])
    ap.add_argument("--once", action="store_true", help="one pass, then print")
    ap.add_argument("--states", default="AZ,CA,FL,GA,NY,OH,PA,TX,VA")
    ap.add_argument("--dir", default=os.environ.get(
        "IMM_STATUS_DIR", r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm"))
    a = ap.parse_args(argv)
    if a.cmd == "backtest":
        backtest(a.dir)
        return 0
    if not a.once:
        ap.error("only --once is supported; the IMM's refresher thread loops")
    path = os.path.join(a.dir, "datacenter_fair.json")
    states = [s.strip().upper() for s in a.states.split(",") if s.strip()]
    ok, failed, changes = write_fair_file(path, a.dir, states, markets=list_markets(_kalshi_get, states))
    data = _load(path)
    for st, e in sorted((data.get("states") or {}).items()):
        print(f"{st} {e.get('count')} read {e.get('read_at')} changed {e.get('changed_at')}")
    for t, e in sorted((data.get("markets") or {}).items()):
        print(f"{t} {100 * e['p']:.0f}c (count {e['count']}, needs {e['need']}"
              + (", touched" if e["decided"] else "") + ")")
    for t, why in sorted((data.get("unpriced") or {}).items()):
        print(f"{t} not priced: {why}")
    print(f"read {ok}, failed {failed or 'none'}, changes {changes or 'none'}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
