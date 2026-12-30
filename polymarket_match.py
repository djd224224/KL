"""New Polymarket reward markets matched to Kalshi's by themselves (Jack 2026-12-30: "Add
new events automatically that fit our quoting").

polymarket_fair.py has hand-written rules for the events known on 2026-12-28. Here a child
process (`polymarket_fair.py match`, like the ski pass) looks at every other daily reward
market the bot saw and writes `pairs.json`: this Polymarket market = that Kalshi market.
FairBook then prices it off Kalshi's book like any twin, behind the same gates. Off switch:
an empty new_events_off.txt in the test's folder (polymarket_fair.FairBook).

A wrong pair is a wrong fair, so every step refuses when in doubt:
  1. words  the two event titles say the same thing: the same words once spelling and a
            short list of empty ones (FILLER) are gone. One word over on either side refuses:
            "first round", "nominees", "advance", "high", "#2", "US" are other questions.
  2. time   no year or month disagrees, and at least one agrees.
  3. one    exactly one Kalshi event fits, and one Polymarket event fits that.
  4. labels the same name, the same strike with the same sign ("75+" is not "above 75"),
            or the same rate move.
  5. price  the two sites agree now: middles within MAX_GAP on median, and Polymarket's
            inside Kalshi's quotes (plus the bot's own band) on nearly every market.
  6. fit    what the Kalshi bot would quote: an allowed category, not on its stopped list,
            its information-risk gate "open" (one person or one room knowing first = no).
An event that passes also gets its dates: when each market has to stand aside. What was
taken once stays in the file (`merge`): its fills and rewards still have to be counted.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import statistics
import time
import unicodedata
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, FrozenSet, Iterable, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_GAP = 0.02           # median distance between the two sites' middles, dollars
SLACK = 0.03             # Polymarket's middle this far outside Kalshi's quotes still agrees (the bot's band)
MIN_AGREE = 0.9          # share of the event's compared markets that must agree
MIN_USABLE = 2           # markets with a tight book on both sites
STAY_GAP = 0.04          # an event already in goes out only past these two: at night too few books
STAY_AGREE = 0.75        # ... are tight to tell, and the bot's own band guards each market meanwhile
MAX_SPREAD = 0.05        # a Polymarket book wider than this has no middle to compare
AWARD_LEAD = 2           # days before a show (or its nominations) a market leaves
VOTE_LEAD = 6            # as polymarket_fair.ELECTION_LAST_DAYS
OTHER_LEAD = 1           # Asia's central banks speak the evening before, ET
EVENT_PAGES = 200        # Kalshi's open events, 200 a page (87 pages on 2026-12-30)
MIN_EVENTS = 2000        # fewer than this is a list cut short: "exactly one fits" means nothing
SLUGS_A_READ = 150
UNREAD = "not read this pass"
NO_NOMINATIONS = "its nominations day is not known"

# Kalshi's categories we take new events from. Never prices that move by the second
# (Crypto, Financials, Commodities), companies' own numbers (Jack has not approved them),
# sports, weather (Polymarket's ski markets have their own model) or what somebody says.
CATEGORIES = frozenset({"Elections", "Politics", "Entertainment", "Economics", "World", "Health",
                        "Science and Technology", "AI", "Social", "Transportation"})
SKIP_SLUGS = ("kpic-", "apdc-", "cpc", "cpagsp-", "cpausp-", "cpngf-", "cpwtif-", "aaagaspc-", "skistc-", "raincli-")

# Series the Kalshi bot has stopped or never took, by name; its own gate covers the rest.
OUT = re.compile(r"^(?:KX)?(?:AAAGAS|DIESEL|NATGAS|NGAS|TTF|GAS|MARCELLUSGAS|PAGAS|QATARLNGPROD|NETFLIX|"
                 r"LOLTEEMO|NEXTSPEAKER|UTHOMEPRICE|NERIVISITS|MAMDANIEO|WYCOAL|ONIONACT|BILLSSIGNED|CASESSION|"
                 r"HFINSERVICECHAIR|INDIATARIFF|GOHMERTCONF|ONEILLCONF|KIRKCONF|ROGERSCONF|CONFIRMLANEVE|"
                 r"SULLIVANJUDGECONF|OPENSOURCESHARE|SCHUMERVOTES|VANHOLLENVOTES|TRUEV|OSCARAWARD|TRUMPVH|"
                 r"MOONVSPEND|ACTBLUETOP|SENATENYD)|CPI|ENDORSE|^KX[A-Z]{1,5}(?:EARN|10QK?)$")

_MONTH = {m: i + 1 for i, ms in enumerate((
    ("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",), ("june", "jun"),
    ("july", "jul"), ("august", "aug"), ("september", "sept", "sep"), ("october", "oct"),
    ("november", "nov"), ("december", "dec"))) for m in ms}
_SAME = {"tv": "television", "gop": "republican", "republicans": "republican", "democrat": "democratic",
         "democrats": "democratic", "film": "movie", "films": "movie", "movies": "movie", "nominees": "nominee",
         "nominations": "nominee", "nomination": "nominee", "presidential": "president", "actors": "actor",
         "nigerian": "nigeria", "french": "france", "argentine": "argentina", "argentinian": "argentina",
         "brazilian": "brazil", "german": "germany", "polish": "poland", "spanish": "spain", "mexican": "mexico",
         "korean": "korea", "japanese": "japan", "canadian": "canada", "colombian": "colombia", "chilean": "chile",
         "peruvian": "peru", "turkish": "turkey", "italian": "italy", "israeli": "israel", "kenyan": "kenya",
         "austrian": "austria", "hungarian": "hungary", "swedish": "sweden", "philippine": "philippines"}
# Words that never tell two questions apart. Everything else does.
FILLER = frozenset("""a an the of in at on for to will be is are does do and or who which what winner winners win
    wins won award awards best achievement election elections annual""".split())
_PHRASES = tuple((re.compile(rx), to) for rx, to in (
    (r"\bu\.\s?s\.(?:a\.)?|\bunited states\b|\busa\b", " us "),
    (r"\bvice[- ]president(?:ial)?\b", " vp "),
    (r"\bcentral bank of\b", " bank of "),
    (r"\brate decision\b", " decision "),
    (r"\bmotion pictures?\b", " "),                   # the Globes: beside "television" it says nothing
    (r"\bmusic\b(?=[ (]*original\b)", " "),           # the Oscars' "Best Music (Original Score)"
    (r"\bachievement in\b", " "),
    (r"(\w)['`]s\b", r"\1 ")))


def wanted(p: dict) -> bool:
    """A reward program row worth matching: a daily pool outside games and the kinds in SKIP_SLUGS."""
    slug = p.get("marketSlug") or ""
    return bool(slug) and (p.get("category") or "").upper() != "SPR" and not slug.startswith(SKIP_SLUGS) and any(
        t.get("period") in ("daily_event", "daily") and t.get("programType") == "liquidityProgram"
        and t.get("status") == "active" for t in p.get("timePeriods") or [])


def _ascii(text: str) -> str:
    text = (text or "").replace("’", "'").replace("‘", "'").replace("–", "-").replace("—", "-")
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


class Said:
    """What a title says: its telling words, and the years and months it names."""

    def __init__(self, text: str):
        s = _ascii(text)
        for rx, to in _PHRASES:
            s = rx.sub(to, s)
        toks = re.findall(r"[a-z]+|\d+(?:\.\d+)?(?:st|nd|rd|th)?|%", s.replace("&", " and "))
        self.years: Set[int] = set()
        self.months: Set[int] = set()
        words: List[str] = []
        for i, t in enumerate(toks):
            before, after = toks[i - 1] if i else "", toks[i + 1] if i + 1 < len(toks) else ""
            if re.fullmatch(r"20[2-4]\d", t):
                self.years.add(int(t))
            elif t in _MONTH and (t != "may" or before in ("in", "by", "for", "of", "end") or after[:1].isdigit()):
                self.months.add(_MONTH[t])
            else:
                words.append(_SAME.get(t, t))
        # "Best Comedy Series" is television, "Best Comedy" is not
        words = ["television" if w == "series" else w for w in words]
        self.words: FrozenSet[str] = frozenset(w for w in words if w not in FILLER)


_SLUG_ISO = re.compile(r"-(\d{4})-(\d\d)-(\d\d)(?=-|$)")
_SLUG_US = re.compile(r"-(\d\d)-(\d\d)-(\d{4})(?=-|$)")
_TICKER_DATE = re.compile(r"(\d\d)([A-Z]{3})(\d\d)?(?![A-Z0-9])")
_TICKER_YEAR = re.compile(r"-(?:20)?(2[5-9]|3\d)(?![0-9])")
_TICKER_YEAR_END = re.compile(r"[A-Z](2[5-9]|3\d)$")


def slug_date(slug: str) -> Optional[date]:
    """The day a slug names: '-2027-01-10-' or '-01-03-2027-'; the last one when it names two."""
    out = None
    for rx, (y, m, d) in ((_SLUG_ISO, (1, 2, 3)), (_SLUG_US, (3, 1, 2))):
        for hit in rx.finditer(slug):
            try:
                day = date(int(hit[y]), int(hit[m]), int(hit[d]))
            except ValueError:
                continue
            out = day if out is None or day > out else out
    return out


def ticker_time(event: str) -> Tuple[Optional[int], Optional[int]]:
    """(year, month) in a Kalshi event ticker: '-27JAN27' (2027, 1), '-26DEC' (2026, 12),
    '-27' and '-DACTO27' (2027, None), '-69' (None, None)."""
    tail = event.split("-", 1)[1] if "-" in event else ""
    m = _TICKER_DATE.search(tail)
    if m and m[2].lower() in _MONTH:
        return 2000 + int(m[1]), _MONTH[m[2].lower()]
    m = _TICKER_YEAR.search("-" + tail) or _TICKER_YEAR_END.search(tail)
    return (2000 + int(m[1]), None) if m else (None, None)


def same_time(p: Said, slug: str, k_title: Said, k_sub: Said, event: str) -> bool:
    """No year or month disagrees and one agrees. A monthly number comes out the month
    after: "December Unemployment Rate" with a January date is Kalshi's "in Dec 2026"."""
    day = slug_date(slug)
    ty, tm = ticker_time(event)
    ky = k_title.years or k_sub.years or ({ty} if ty else set())
    km = k_title.months or k_sub.months or ({tm} if tm and p.months else set())
    if p.months and km and not p.months & km:
        return False
    if p.months and not km:
        return False
    if km and not p.months and (day is None or day.month not in km):
        return False
    if p.years:
        return bool(ky and p.years & ky)
    if day is None or not ky:
        return False
    if day.year in ky:
        return True
    for y in ky:                                    # last month's number, out within two months
        for mo in p.months & km:
            end = date(y, mo, monthrange(y, mo)[1])
            if 0 <= (day - end).days <= 62:
                return True
    return False


# ---------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------

_NUM = r"\$?\s*(-?\d[\d,]*(?:\.\d+)?)\s*(%|k|m|b|bn|t|tn|thousand|million|billion|trillion)?"
_WHOLE = r"(?![\w.,]*\w)"         # the whole number and a unit known here: "1.5x" is not 1
_ABOVE = re.compile(rf"^(?:above|more than|over|greater than)\s+{_NUM}{_WHOLE}")
_BELOW = re.compile(rf"^(?:below|less than|under|fewer than)\s+{_NUM}{_WHOLE}")
_GE = re.compile(rf"^(?:(?:at least|no less than)\s+{_NUM}{_WHOLE}|{_NUM}\s*(?:\+|or (?:above|higher|more|greater|over)\b))")
_LE = re.compile(rf"^(?:(?:at most|no more than)\s+{_NUM}{_WHOLE}|{_NUM}\s*or (?:below|lower|less|fewer|under)\b)")
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9,
          "t": 1e12, "tn": 1e12, "trillion": 1e12}
_SLUG_STRIKE = re.compile(r"-(gte|ge|gt|lte|le|lt)(neg)?(\d+(?:pt\d+)?)(k|m|b|t)?(?:pct|bps|in)?$")
_KALSHI_SIGN = {"greater": "gt", "greater_or_equal": "ge", "less": "lt", "less_or_equal": "le"}
_MOVE = re.compile(r"^(?:(cut|hike)\s+(more than\s+)?(?:1-)?(\d+(?:\.\d+)?)\s*bps?"
                   r"|(\d+(?:\.\d+)?)(\+)?\s*bps?\s+(increase|decrease|hike|cut))\s*$")
_HOLD = re.compile(r"^(?:no change|hold|holds|maintain(?:s)? (?:the )?(?:current )?rates?|unchanged)$")


def move(label: str) -> Optional[Tuple[str, float, bool]]:
    """A central bank's step: ('cut', 25, False) for 25 bps, ('cut', 25, True) for more than
    25. "50+ bps" is "more than 25": banks move in quarters."""
    s = " ".join(_ascii(label).split())
    if _HOLD.match(s):
        return "hold", 0.0, False
    m = _MOVE.match(s)
    if not m:
        return None
    if m[1]:
        return m[1], float(m[3]), bool(m[2])
    way = {"increase": "hike", "decrease": "cut"}.get(m[6], m[6])
    x = float(m[4])
    if m[5]:
        return (way, 25.0, True) if x == 50 else None
    return way, x, False


def strike(label: str) -> Optional[Tuple[str, float]]:
    """('gt', 3.8) for "Above 3.8%", ('ge', 270) for "270+ Ships"."""
    s = " ".join(_ascii(label).split())
    for sign, rx in (("gt", _ABOVE), ("lt", _BELOW), ("ge", _GE), ("le", _LE)):
        m = rx.match(s)
        if m:
            num, unit = [g for g in m.groups() if g is not None and re.match(r"-?\d", g)][0], \
                next((g for g in m.groups() if g is not None and not re.match(r"-?\d", g)), "")
            return sign, float(num.replace(",", "")) * _SCALE.get(unit, 1.0)
    return None


def slug_strike(slug: str) -> Optional[Tuple[str, float]]:
    m = _SLUG_STRIKE.search(slug)
    if not m:
        return None
    x = float(m[3].replace("pt", ".")) * {"k": 1e3, "m": 1e6, "b": 1e9, "t": 1e12}.get(m[4] or "", 1.0)
    return {"gte": "ge", "lte": "le"}.get(m[1], m[1]), -x if m[2] else x


def name_of(label: str) -> str:
    """polymarket_fair.norm_name, with a party spelled one way."""
    from polymarket_fair import norm_name
    s = norm_name(_ascii(label))
    return {"democrat": "democratic party", "democratic": "democratic party", "democrats": "democratic party",
            "republican": "republican party", "republicans": "republican party", "gop": "republican party"}.get(s, s)


def _keys(label: str) -> List[object]:
    """What a label may be matched on, best first. Polymarket prints "Andrew Scott  Elsinore"
    (the dash is lost) and "Bully - Ye" where Kalshi has the actor or the album alone."""
    mv, st = move(label), strike(label)
    if mv:
        return [("move",) + mv]
    if st:
        return [("strike",) + st]
    keys = [("name", name_of(label))]
    for cut in (r"\s{2,}", r"\s+-\s+"):
        head = name_of(re.split(cut, _ascii(label).strip())[0])
        if head != keys[0][1]:
            keys.append(("name", head))
    return [k for k in keys if k[1]]


def kalshi_key(m: dict) -> Optional[tuple]:
    label = m.get("yes_sub_title") or ""
    mv = move(label)
    if mv:
        return ("move",) + mv
    sign = _KALSHI_SIGN.get(m.get("strike_type") or "")
    if sign:
        x = m.get("floor_strike") if sign in ("gt", "ge") else m.get("cap_strike")
        said = strike(label)
        if x is None or (said and (said[0] != sign or abs(said[1] - float(x)) > 1e-6 * max(1.0, abs(said[1])))):
            return None                              # its label and its strike disagree: not ours to guess
        return "strike", sign, round(float(x), 6)
    if m.get("strike_type") == "between":
        return None
    n = name_of(label)
    return ("name", n) if n else None


def same_markets(pm: Dict[str, str], kalshi: List[dict]) -> Dict[str, dict]:
    """slug -> Kalshi's market, for the labels that are alike and alone on both sides."""
    theirs: Dict[tuple, List[dict]] = defaultdict(list)
    for m in kalshi:
        k = kalshi_key(m)
        if k:
            theirs[k].append(m)
    ours: Dict[tuple, List[str]] = defaultdict(list)
    for slug, label in pm.items():
        keys = [k if k[0] != "strike" else ("strike", k[1], round(k[2], 6)) for k in _keys(label)]
        said = slug_strike(slug)
        if keys and keys[0][0] == "strike" and said and \
                (said[0] != keys[0][1] or abs(said[1] - keys[0][2]) > 1e-6 * max(1.0, abs(said[1]))):
            continue                                 # the title and the slug disagree
        k = next((k for k in keys if len(theirs.get(k, ())) == 1), None)
        if k:
            ours[k].append(slug)
    return {slugs[0]: theirs[k][0] for k, slugs in ours.items() if len(slugs) == 1}


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

def _f(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def same_events(pm: Dict[str, dict], events: Iterable[dict]) -> Tuple[Dict[tuple, dict], Dict[tuple, str]]:
    """({Polymarket event: Kalshi event}, {Polymarket event: why none}) from titles and dates
    alone. `pm`: slug -> {"question", ...}; a Polymarket event is (question, date)."""
    by_words: Dict[FrozenSet[str], List[tuple]] = defaultdict(list)
    for e in events:
        t = Said(e.get("title") or "")
        by_words[t.words].append((e, t, Said(e.get("sub_title") or "")))
    asked: Dict[tuple, str] = {}
    for slug, m in sorted(pm.items()):
        asked.setdefault((m.get("question") or "", str(slug_date(slug) or "")), slug)
    found: Dict[tuple, dict] = {}
    why: Dict[tuple, str] = {}
    for key, slug in asked.items():
        said = Said(key[0])
        alike = by_words.get(said.words, []) if len(said.words) >= 2 else []
        fits = [e for e, t, sub in alike if same_time(said, slug, t, sub, e.get("event_ticker") or "")]
        if len(fits) == 1:
            found[key] = fits[0]
        elif fits:
            why[key] = "more than one Kalshi event fits"
        elif alike:
            why[key] = "Kalshi has it for another date"
    back: Dict[str, List[tuple]] = defaultdict(list)
    for key, e in found.items():
        back[e["event_ticker"]].append(key)
    for event, keys in back.items():
        if len(keys) > 1:
            for key in keys:
                del found[key]
                why[key] = f"more than one Polymarket event fits {event}"
    return found, why


def prices_agree(pairs: Dict[str, dict], pm: Dict[str, dict]) -> dict:
    """How alike the two sites price these: {"tight" (books on both sites), "gap" (their
    median distance), "agree" (the share inside Kalshi's quotes)}."""
    gaps, inside = [], []
    for slug, k in pairs.items():
        bid, ask = pm[slug].get("bid"), pm[slug].get("ask")
        kb, ka = _f(k.get("yes_bid_dollars")), _f(k.get("yes_ask_dollars")) or 1.0
        if ask is None or not 0 < ask <= 1:
            continue
        bid = bid or 0.0
        if ask - bid > MAX_SPREAD + 1e-9:
            continue
        mid = (bid + ask) / 2
        if ka - kb <= 2 * MAX_SPREAD + 1e-9:
            inside.append(kb - SLACK - 1e-9 <= mid <= ka + SLACK + 1e-9)
        if ka - kb <= SLACK + 1e-9:
            gaps.append(abs(mid - (kb + ka) / 2))
    return {"tight": len(gaps), "gap": round(statistics.median(gaps), 4) if gaps else None,
            "agree": round(sum(inside) / len(inside), 3) if inside else None}


def price_why(st: dict, already_in: bool) -> str:
    """Why an event with these prices is not taken, or is let go; '' when it is fine."""
    if st["tight"] < MIN_USABLE:
        return "" if already_in else "too few tight books to compare"
    gap, agree = (STAY_GAP, STAY_AGREE) if already_in else (MAX_GAP, MIN_AGREE)
    return "" if st["gap"] <= gap + 1e-9 and st["agree"] >= agree else "the two sites do not price it alike"


def fits_us(e: dict, verdict: Callable[[str], str]) -> str:
    """Why this Kalshi event is not one we quote, '' when it is."""
    series = e.get("series_ticker") or (e.get("event_ticker") or "").split("-")[0]
    if e.get("category") not in CATEGORIES:
        return f"category {e.get('category')}"
    if OUT.search(series):
        return "stopped on Kalshi by name"
    v = verdict(series)
    return "" if v == "open" else f"information risk: {v}"


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------

_SHOW = re.compile(r"^(.{3,40}?)\s+(winner|nominees?|nominations?)\s*[:\-]", re.I)
_AWARD = re.compile(r"\b(?:awards?|oscars?|grammys?|emmys?|golden globes?|baftas?|critics'? choice)\b", re.I)
ET = ZoneInfo("America/New_York")


def show_of(question: str) -> Optional[Tuple[str, bool]]:
    """("oscar", True) for "Oscar Nominees: Best Actor", ("oscar", False) for its winner."""
    m = _SHOW.match(question or "")
    if not m:
        return None
    return " ".join(sorted(Said(m[1]).words)), m[2].lower().startswith("nomin")


def nominee_days(markets: Dict[str, dict]) -> Dict[str, date]:
    """show -> the day its nominees are read out, from Polymarket's own nominee markets."""
    out: Dict[str, date] = {}
    for slug, m in markets.items():
        show, day = show_of(m.get("question") or ""), slug_date(slug)
        if show and show[1] and day:
            out[show[0]] = min(day, out.get(show[0], day))
    return out


def listed_days(event: str, rows: Iterable[dict]) -> List[date]:
    """awards_dates_extra.json's days for a Kalshi event ("D1" or "D1+D2")."""
    out = []
    for r in rows:
        if fnmatch.fnmatchcase(event, str(r.get("glob") or "\0")):
            for d in str(r.get("date") or "").split("+"):
                try:
                    out.append(date.fromisoformat(d.strip()))
                except ValueError:
                    pass
    return out


def close_day(markets: Iterable[dict]) -> Optional[date]:
    """The first ET day one of these Kalshi markets closes for good."""
    days = []
    for m in markets:
        try:
            at = datetime.fromisoformat(str(m.get("close_time")).replace("Z", "+00:00"))
            days.append(at.astimezone(ET).date())
        except ValueError:
            pass
    return min(days, default=None)


def dark_days(question: str, slug: str, e: dict, reveals: Iterable[date] = (),
              closes: Optional[date] = None) -> Tuple[List[List[str]], str]:
    """([[first day out, last day out ('' = for good), why], ...] in ET days, or why no dates
    can be given). `reveals`: the days this show, or its nominations, are read out; without
    the nominations day of an award we would be quoting when they land."""
    day, show = slug_date(slug), show_of(question)
    if show is None and _AWARD.search(question + " " + (e.get("title") or "")):
        return [], "an award whose show is not named"
    if day and closes:                               # Tokyo decides on the ET evening before its date
        day = min(day, closes)
    out: List[List[str]] = []
    lead = AWARD_LEAD if show else VOTE_LEAD if e.get("category") == "Elections" else OTHER_LEAD
    if show:
        before = sorted(d for d in set(reveals) if day is None or d <= day)
        if show[1]:
            day = before.pop() if before else day    # some of its slugs carry a later day
        else:
            before = [d for d in before if d != day]
            if not before:
                return [], NO_NOMINATIONS
        out = [[(d - timedelta(days=lead)).isoformat(), d.isoformat(), "the show's nominations"] for d in before]
    if day is None:                                  # only a year: out before that year starts
        years = Said(question).years or {2000 + int(y) for y in re.findall(r"-20(\d\d)(?=-|$)", slug)}
        first = date(min(years), 1, 1) if years else date.min
        return out + [[first.isoformat(), "", "its day is not known"]], ""
    what = "its show" if show else "its vote" if lead == VOTE_LEAD else "its day"
    return out + [[(day - timedelta(days=lead)).isoformat(), "", f"{what} is on {day:%b} {day.day}"]], ""


def dark_now(spans: Iterable[List[str]], today: date) -> str:
    """The reason a market stands aside today, '' when it does not."""
    d = today.isoformat()
    return next((why for a, b, why in spans if a <= d and (not b or d <= b)), "")


# ---------------------------------------------------------------------------
# One pass
# ---------------------------------------------------------------------------

_PARTY = {"democratic party": 1, "republican party": -1}


def bets(slug: str, event: str, category: str, kind: tuple) -> Tuple[int, List[str]]:
    """(which way YES leans, the bets it shares with other markets), as polymarket_fair's
    direction() and groups(): a party, a data release or rate decision, a name."""
    day = slug_date(slug)
    if kind[0] == "name" and kind[1] in _PARTY:
        year = ticker_time(event)[0] or (day.year if day else 0)
        return _PARTY[kind[1]], [f"party:{year}"]
    lean = {"hold": 0, "cut": -1, "hike": 1, "lt": -1, "le": -1}.get(kind[1], 1)
    if category == "Economics" and day:
        return lean, [f"release:{day}"]
    return lean, [f"person:{kind[1]}"] if kind[0] == "name" else []


def match(pm: Dict[str, dict], events: List[dict], markets_of: Callable[[str], List[dict]],
          verdict: Callable[[str], str], reveals: Callable[[str], Iterable[date]] = lambda event: (),
          known: Optional[Dict[str, List[List[str]]]] = None, already_in: FrozenSet[str] = frozenset(),
          ) -> Tuple[Dict[str, dict], Dict[str, str], List[dict]]:
    """({slug: pair}, {slug: question} of the same events' markets without a pair, [one row
    per Polymarket event that matched by title: what became of it]).
    `pm`: slug -> {"question", "title", "bid", "ask"}; `events`: Kalshi's open events;
    `markets_of(event)`: its markets; `verdict(series)`: "open" or why not; `reveals(event)`:
    the days an award's nominees or winners are read out; `known`: the dark days on file for
    events taken before; `already_in`: those of them that are quoted now."""
    found, why = same_events(pm, events)
    days: Dict[str, Set[date]] = defaultdict(set)    # one show, one set of days, whatever the category
    for show, day in nominee_days(pm).items():
        days[show].add(day)
    for (question, _), e in found.items():
        show = show_of(question)
        if show:
            days[show[0]].update(reveals(e["event_ticker"]))
    members: Dict[tuple, Dict[str, str]] = defaultdict(dict)
    for slug, m in pm.items():
        members[(m.get("question") or "", str(slug_date(slug) or ""))][slug] = m.get("title") or ""
    pairs: Dict[str, dict] = {}
    others: Dict[str, str] = {}
    rows = [{"question": q, "date": d, "event": "", "why": w, "markets": len(members[q, d])}
            for (q, d), w in why.items()]
    for key, e in sorted(found.items(), key=lambda kv: kv[0]):
        event, show = e["event_ticker"], show_of(key[0])
        row = {"question": key[0], "date": key[1], "event": event, "title": e.get("title") or "",
               "markets": len(members[key]), "why": ""}
        rows.append(row)
        try:
            row["why"] = fits_us(e, verdict)
            theirs = [] if row["why"] else markets_of(event)
        except Exception as x:                       # the next pass reads it again
            row.update(why=UNREAD, error=repr(x)[:200])
        if row["why"]:
            continue
        got = same_markets(members[key], theirs)
        got = {s: k for s, k in got.items() if str(k.get("ticker") or "").startswith(event + "-")}
        st = prices_agree(got, pm)
        row.update(st, matched=len(got))
        dark, row["why"] = dark_days(key[0], min(got, default=""), e, days[show[0]] if show else (),
                                     close_day(got.values()))
        if row["why"] == NO_NOMINATIONS and (known or {}).get(event):
            dark, row["why"] = known[event], ""      # they were read out and their markets are gone
        row["why"] = "no market is the same" if not got else row["why"] or price_why(st, event in already_in)
        if row["why"]:
            continue
        for slug, k in got.items():
            lean, groups = bets(slug, event, e.get("category") or "", kalshi_key(k))
            pairs[slug] = {"event": event, "ticker": k["ticker"], "cat": e.get("category") or "",
                           "me": bool(e.get("mutually_exclusive")),
                           "dir": lean, "bets": groups, "question": key[0], "date": key[1],
                           "label": k.get("yes_sub_title") or "", "dark": dark}
        others.update({s: key[0] for s in members[key] if s not in got})
    return pairs, others, sorted(rows, key=lambda r: (bool(r["why"]), r["question"], r["date"]))


def merge(old: dict, pairs: Dict[str, dict], others: Dict[str, str], rows: List[dict],
          now: float, read: Iterable[str]) -> Tuple[Dict[str, dict], Dict[str, str]]:
    """(pairs, others) with this pass laid over the last. A market taken once stays: its
    position, fills and rewards still count. One that stopped fitting gets an `off` reason
    and no fair until it fits again; one that is not among the markets `read`, or whose event
    was not read or is gone, is left alone. A market never moves to another Kalshi market."""
    out = {s: dict(p) for s, p in (old.get("pairs") or {}).items()}
    why = {(r["question"], r["date"]): r["why"] for r in rows}
    for slug, p in pairs.items():
        was = out.get(slug)
        if was is None or was["ticker"] == p["ticker"]:
            out[slug] = {**p, "since": was["since"] if was else now}
    for slug, p in out.items():
        new, off = pairs.get(slug), None
        if new is None and slug not in read:
            continue
        if new is None:
            off = why.get((p["question"], p["date"]), UNREAD) or "its label no longer matches one"
        elif new["ticker"] != p["ticker"]:
            off = f"it now looks like {new['ticker']}"
        if off and off != UNREAD:
            p["off_at"] = p["off_at"] if p.get("off") else now
            p["off"] = off
    rest = {**(old.get("others") or {}), **others}
    return out, {s: q for s, q in rest.items() if s not in out}


# ---------------------------------------------------------------------------
# The child process
# ---------------------------------------------------------------------------

def kalshi_dir() -> str:
    """The Kalshi bot's status folder, only read. Never IMM_STATUS_DIR: the child's own points
    elsewhere, so that importing the Kalshi bot's module can write nothing there."""
    return os.environ.get("PMIMM_KALSHI_DIR") or os.path.join(HERE, "run-logs", "incentive-mm")


class Verdicts:
    """series -> "open" or not: Jack's keeps, the Kalshi bot's own verdicts, then our reading
    of a series it never looked at (three reads, kept in `path`)."""

    def __init__(self, folder: str, path: str, get: Callable):
        import imm_info_risk as ir
        self.ir, self.path, self.get = ir, path, get
        self.keeps = ir.load_keeps(os.path.join(folder, "info_risk_keep.json"))
        self.theirs = ir.load_verdicts(os.path.join(folder, "info_risk_verdicts.json"))
        self.own = ir.load_verdicts(path)

    def __call__(self, series: str) -> str:
        if series in self.keeps:
            return "open"
        v = self.theirs.get(series)
        if v is None:
            v = self.own.get(series)
            if self.ir.due(v, time.time()):
                v = self.own[series] = self.ir.verdict_for(series, self.get)
                self.ir.save_verdicts(self.own, self.path)
        return str(v.get("verdict") or "no verdict")


def award_days(folder: str) -> Callable[[str], List[date]]:
    """event -> the days the Kalshi bot has on file for an award."""
    try:
        with open(os.path.join(folder, "awards_dates_extra.json"), encoding="utf-8") as f:
            rows = json.load(f).get("rows") or []
    except (OSError, ValueError, AttributeError):
        rows = []

    def of(event: str) -> List[date]:
        import incentive_mm as imm                   # half a minute the first time, so only for an award
        return [w.astimezone(ET).date() for w in imm.awards_reveals(event)] + listed_days(event, rows)
    return of


def read_markets(client, slugs: List[str]) -> Dict[str, dict]:
    """slug -> question, title, quotes, sizes and when it was listed, SLUGS_A_READ at a time."""
    out: Dict[str, dict] = {}
    for i in range(0, len(slugs), SLUGS_A_READ):
        for m in client.markets(slug=slugs[i:i + SLUGS_A_READ], limit=200):
            out[m.get("slug")] = {"question": m.get("question") or "", "title": m.get("title") or "",
                                  "bid": _f((m.get("bestBidQuote") or {}).get("value")) or None,
                                  "ask": _f((m.get("bestAskQuote") or {}).get("value")) or None,
                                  "tick": m.get("orderPriceMinTickSize"), "min_qty": m.get("minimumTradeQty"),
                                  "since": m.get("startDate")}
    return {s: out[s] for s in slugs if s in out}


def child(root: str, client=None, get: Optional[Callable] = None, get_all: Optional[Callable] = None,
          verdict: Optional[Callable] = None, reveals: Optional[Callable] = None) -> str:
    """One pass: match_in.json's markets against Kalshi's open events, into pairs.json. A list
    that cannot be read leaves the last file as it was."""
    from polymarket_fair import read_json, write_json
    if client is None:
        from polymarket_us_client import PolymarketUSClient
        client = PolymarketUSClient()
    if get is None or get_all is None:
        from kalshi_reads import kalshi_get as get, kalshi_get_all as get_all
    path, folder = os.path.join(root, "pairs.json"), kalshi_dir()
    slugs = sorted(read_json(os.path.join(root, "match_in.json")).get("slugs") or [])
    pm = read_markets(client, slugs)
    events = {e["event_ticker"]: e for e in get_all("/events", {"status": "open", "limit": 200}, "events",
                                                    prefer="public", max_pages=EVENT_PAGES)}
    if not MIN_EVENTS <= len(events) < 200 * EVENT_PAGES:
        raise RuntimeError(f"Kalshi's list of open events has {len(events)}: not all of it")
    old = read_json(path)
    known: Dict[str, List[List[str]]] = {}
    on: Set[str] = set()
    for p in (old.get("pairs") or {}).values():
        known[p["event"]] = p["dark"]
        if not p.get("off"):
            on.add(p["event"])
    pairs, others, rows = match(
        pm, list(events.values()), lambda event: get("/markets", {"event_ticker": event, "limit": 1000}).get("markets") or [],
        verdict or Verdicts(folder, os.path.join(root, "match_verdicts.json"), get), reveals or award_days(folder),
        known, frozenset(on))
    now = time.time()
    everything, rest = merge(old, pairs, others, rows, now, pm)
    write_json(path, {"generated_at": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds"),
                      "looked": slugs, "pairs": everything, "others": rest, "rows": rows})
    bad = [r for r in rows if r["why"] == UNREAD]
    return (f"{len(pm)} of {len(slugs)} markets read, {len(events)} Kalshi events; {len(pairs)} markets fit in "
            f"{len({p['event'] for p in pairs.values()})} events, {len(everything) - len(old.get('pairs') or {})} of them new"
            + (f"; {len(bad)} events not read, first {bad[0]['event']}: {bad[0].get('error')}" if bad else ""))
