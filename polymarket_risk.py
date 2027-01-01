"""The Kalshi IMM's risk controls, for the Polymarket US fair test (Jack 2026-12-29: "It
should have same risk controls as kalshi").

RiskBook turns fills, tape and marks into HOLDS: a side of a market, an event, a person, a
storm region or a party that stays out until a time. polymarket_imm asks `blocked(slug)`
before every quote and cancels what a new hold covers at once. Times are Kalshi's; sizes
are scaled to our 50 contracts a side, and stay there for the elections' 100 (Kalshi's are
for up to thousands):

- a fill that takes all that was left of an order, or 20+ contracts on one side of an event
  inside a pass, pulls that side of the event for 10 min; a repeat inside 30 min of the
  last hold is 30 min, a third 60. Where one market wins the event the others lose both
  sides, since buying one is selling the rest;
- two events of one bet (region, release, party) swept the same way in 10 min pull that
  side of the bet for 20 min;
- a full lot taken on a person pulls the same side in all of that person's markets, 10 min
  per $50 it cost, 10 to 60 min;
- the side that filled stays out of that market for 61 min in the families where Kalshi
  tests the pause (weather, politics), in events the bot added by itself, and where nothing
  but Polymarket's own price says what a market is worth (polymarket_own.py);
- 100+ contracts traded in an event inside a pass pull both sides for 60 s;
- two markets of an event marked as picked off in an hour pull the event for 30 min;
- a person we are net short past half the person limit gets no more asks until we are flat;
- a family that lost its day's limit is out until midnight New York.

Stops reads the files Kalshi's bot already publishes (hand stops, news pauses), plus a hand
stop file of our own.

Pure apart from the file reads. The caller saves `dump()`.
"""
import json
import os
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, FrozenSet, List, Optional, Set, Tuple

import polymarket_fair as pf

HERE = os.path.dirname(os.path.abspath(__file__))
PIPS = 10_000            # polymarket_imm.PIPS (it imports this module)

EVENT_HOLD_S = (600.0, 1800.0, 3600.0)
EVENT_RELAPSE_S = 1800.0      # clean this long after a hold: the next one is a first again
PASS_S = 30.0                 # fills this close together are one sweep
CLUSTER_QTY = 20.0            # Kalshi's order group: 20 contracts per event and side
BIG_QTY = 25.0                # a full lot (or a halved one)
BET_WINDOW_S = 600.0
BET_EVENTS = 2
BET_HOLD_S = 1200.0
BET_GROUPS = ("region:", "release:", "party:")
PERSON_USD = 50.0             # 10 minutes for every one of these ...
PERSON_HOLD_S = (600.0, 3600.0)    # ... at least, at most
PAUSE_S = 3660.0
PAUSE_FAMILIES = ("ski", "weather", "elections", "states", "auto", "sports")
TAPE_QTY = 100.0
TAPE_HOLD_S = 60.0
TOXIC_WINDOW_S = 3600.0
TOXIC_MARKETS = 2
TOXIC_HOLD_S = 1800.0
DRIFT_S = 300.0               # the middle now against this long ago ...
DRIFT_TOWARD = 50.0           # ... more than 0.5c toward a side (pips)
DRIFT_AWAY = 200.0            # ... or 2c away from it: half size, until 300 s after it ends
SIDES = frozenset(("bid", "ask"))


def day_end(now: float) -> float:
    """The next midnight in New York."""
    d = datetime.fromtimestamp(now, pf.ET).date() + timedelta(days=1)
    return datetime(d.year, d.month, d.day, tzinfo=pf.ET).timestamp()


def drift_sides(hist: List[Tuple[float, float]], now: float) -> FrozenSet[str]:
    """The sides the middle drifted against, from (ts, middle in pips) rows. A bid is hit by
    a falling price; one that ran 2c up is about to be sold into."""
    then = [m for ts, m in hist if now - ts >= DRIFT_S]
    if not then or not hist:
        return frozenset()
    d = hist[-1][1] - then[-1]
    return frozenset(side for side, x in (("bid", d), ("ask", -d)) if x < -DRIFT_TOWARD or x >= DRIFT_AWAY)


def baited(filled: float, left: float, others: float, traded: float, min_join: float) -> bool:
    """Somebody sold exactly our whole order into a touch only we were holding: they put the
    price there for us. `others` = size that was at our price or better, `traded` = the
    market's volume since that read."""
    return filled > 0 and left <= 1e-9 and others < min_join and abs(traded - filled) < 0.5


class RiskBook:
    """`title(slug)` names the person a market is about."""

    def __init__(self, title: Callable[[str], str] = lambda slug: "", log: Callable[[str], None] = print,
                 state: Optional[dict] = None, sink: Optional[Callable[[str, dict], None]] = None):
        self.title = title
        self.log = log
        self.sink = sink                            # a row per new hold, for the dashboard
        self.holds: List[dict] = []                 # {key, side, bet, hit, until, why}
        self.hits: Dict[str, list] = {}             # event -> [count, start, end]
        self.runs: Dict[Tuple[str, str], list] = {}      # (event, side) -> [(ts, contracts)]
        self.sweeps: Dict[str, list] = {}           # bet group -> [(ts, event, bet)]
        self.toxics: Dict[str, list] = {}           # event -> [(ts, slug)]
        self.trades: Dict[str, list] = {}           # event -> [(ts, contracts)]
        self.drift: Dict[Tuple[str, str], float] = {}    # (slug, side) -> half size until
        self.unwind: Dict[str, float] = {}          # person group -> since when no asks
        self.counts: Dict[str, int] = {}            # why -> holds since the bot started
        self._keys: Dict[Tuple[str, str], List[str]] = {}
        for k, v in (state or {}).items():
            if k in ("holds", "hits", "sweeps", "toxics", "unwind"):
                setattr(self, k, v)

    def dump(self) -> dict:
        return {k: getattr(self, k) for k in ("holds", "hits", "sweeps", "toxics", "unwind")}

    # ---------------------------------------------------------------- what a market belongs to

    def groups(self, slug: str) -> List[str]:
        return self.keys(slug)[3:]

    def keys(self, slug: str) -> List[str]:
        """The market, its event, its family, then the bets it shares."""
        at = (slug, self.title(slug) or "")
        if at not in self._keys:
            self._keys[at] = [slug, "event:" + pf.event_of(slug), "family:" + pf.family(slug), *pf.groups(*at)]
        return self._keys[at]

    # ---------------------------------------------------------------- holds

    def hold(self, key: str, until: float, why: str, side: str = "both", bet: int = 0, hit: str = "") -> bool:
        """Keep `side` of everything under `key` out until then; with `bet` the side that
        adds to that bet; with `hit` both sides, except that market's other one. True when
        nothing as long was already there."""
        for h in self.holds:
            if (h["key"], h["side"], h["bet"], h["hit"]) == (key, side, bet, hit):
                if h["until"] >= until - 1.0:
                    return False
                longer, h["until"], h["why"] = until - h["until"], until, why
                if longer < 120.0:                  # a burst that goes on: said once
                    return True
                break
        else:
            self.holds.append({"key": key, "side": side, "bet": bet, "hit": hit, "until": until, "why": why})
        self.counts[why] = self.counts.get(why, 0) + 1
        if self.sink:
            self.sink("risk", {"event": "hold", "key": key, "side": side if not bet else "same bet",
                               "until": round(until), "why": why})
        self.log(f"HOLD {key} {side if not bet else 'the same bet'} until "
                 f"{datetime.fromtimestamp(until, pf.ET):%H:%M} ET: {why}")
        return True

    def _sides(self, h: dict, slug: str) -> FrozenSet[str]:
        if h["bet"]:
            d = pf.direction(slug)
            return frozenset(("bid" if d == h["bet"] else "ask",)) if d else frozenset()
        if h["side"] == "both" or (h["hit"] and h["hit"] != slug):
            return SIDES
        return frozenset((h["side"],))

    def blocked(self, slug: str, now: float) -> Dict[str, str]:
        """side -> why it may not be quoted."""
        keys = self.keys(slug)
        out: Dict[str, str] = {}
        for h in self.holds:
            if h["until"] > now and h["key"] in keys:
                for side in self._sides(h, slug):
                    out.setdefault(side, h["why"])
        if "ask" not in out and any(k in self.unwind for k in keys[3:]):
            out["ask"] = "net short this person: no asks until flat"
        return out

    def tidy(self, now: float) -> None:
        self.holds = [h for h in self.holds if h["until"] > now]
        self.drift = {k: t for k, t in self.drift.items() if t > now}
        self.hits = {k: v for k, v in self.hits.items() if v[2] + EVENT_RELAPSE_S > now}

    # ---------------------------------------------------------------- what sets them

    def on_fill(self, slug: str, side: str, qty: float, px: float, swept: bool, now: float) -> None:
        """A fill of ours. `px` in pips; `swept` = it took all that was left of the order."""
        ev = pf.event_of(slug)
        run = [r for r in self.runs.get((ev, side), []) if now - r[0] <= PASS_S] + [(now, qty)]
        self.runs[(ev, side)] = run
        if pf.family(slug) in PAUSE_FAMILIES or pf.covers(slug) in ("book", "yield"):
            self.hold(slug, now + PAUSE_S, "filled within the hour", side)
        if not ((swept and qty >= 1) or sum(q for _, q in run) >= CLUSTER_QTY):
            return
        n, start, end = self.hits.get(ev, (0, 0.0, 0.0))
        if now - start > PASS_S:                   # not the same sweep still landing
            n = min(n + 1, len(EVENT_HOLD_S)) if now < end + EVENT_RELAPSE_S else 1
            start, end = now, now + EVENT_HOLD_S[n - 1]
            self.hits[ev] = [n, start, end]
        self.hold("event:" + ev, end, f"swept ({n})", side, hit=slug if pf.exclusive(slug) else "")
        if qty < BIG_QTY:
            return
        bet = pf.direction(slug) * (1 if side == "bid" else -1)
        for g in self.groups(slug):
            if g.startswith("person:"):
                cost = qty * (px if side == "bid" else PIPS - px) / PIPS
                lo, hi = PERSON_HOLD_S
                self.hold(g, now + min(hi, max(lo, lo * cost / PERSON_USD)), "a full lot on this person", side)
            elif g.startswith(BET_GROUPS) and bet:
                rows = [r for r in self.sweeps.get(g, []) if now - r[0] <= BET_WINDOW_S] + [(now, ev, bet)]
                self.sweeps[g] = rows
                if len({r[1] for r in rows if r[2] == bet}) >= BET_EVENTS:
                    self.hold(g, now + BET_HOLD_S, "two events of one bet swept", bet=bet)

    def on_tape(self, slug: str, contracts: float, now: float) -> None:
        """Contracts traded in the market since its last read."""
        if contracts <= 0:
            return
        ev = pf.event_of(slug)
        rows = [r for r in self.trades.get(ev, []) if now - r[0] <= PASS_S] + [(now, contracts)]
        self.trades[ev] = rows
        if sum(q for _, q in rows) >= TAPE_QTY:
            self.hold("event:" + ev, now + TAPE_HOLD_S, "a burst of trades")

    def on_toxic(self, slug: str, now: float) -> None:
        """The market was just stopped for a fill that marked badly."""
        ev = pf.event_of(slug)
        rows = [r for r in self.toxics.get(ev, []) if now - r[0] <= TOXIC_WINDOW_S] + [(now, slug)]
        self.toxics[ev] = rows
        if len({r[1] for r in rows}) >= TOXIC_MARKETS:
            self.hold("event:" + ev, now + TOXIC_HOLD_S, "two markets picked off")

    def on_bait(self, slug: str, side: str, now: float) -> None:
        self.hold(slug, day_end(now), "baited", side)

    def on_family_loss(self, fam: str, now: float) -> None:
        self.hold("family:" + fam, day_end(now), "the family lost its limit today")

    def halved(self, slug: str, hist: List[Tuple[float, float]], now: float) -> FrozenSet[str]:
        """The sides at half size: drifting now, or did within the last five minutes."""
        for side in drift_sides(hist, now):
            self.drift[(slug, side)] = now + DRIFT_S
        return frozenset(s for s in SIDES if self.drift.get((slug, s), 0.0) > now)

    def on_people(self, net_short: Dict[str, float], cap: Optional[float], now: float) -> None:
        """Dollars at risk short minus long by person, from what we hold."""
        for g, usd in net_short.items():
            if g not in self.unwind and cap and usd > cap / 2:
                self.unwind[g] = now
                self.log(f"UNWIND {g}: net short past half the person limit, no asks until flat")
        for g in [g for g in self.unwind if net_short.get(g, 0.0) <= 0]:
            del self.unwind[g]
            self.log(f"UNWIND {g}: flat, asks are back")


# ---------------------------------------------------------------------------
# Stops written by hand, and the pauses Kalshi's bot publishes
# ---------------------------------------------------------------------------

NEWS_PAUSE_H = 3.0            # a Kalshi news pause without an end (incentive_mm.POLITICS_NEWS_PAUSE_H)
CHECK_S = 5.0


def _ts(text) -> Optional[float]:
    try:
        t = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()


def ends_at(entry, fallback_h: Optional[float]) -> float:
    """When an entry ends: its `until`, else `at` plus the fallback. A time that does not
    read stands for good in Kalshi's pauses and is no stop in a hand file, as there."""
    e = entry if isinstance(entry, dict) else {}
    if fallback_h is None:
        return _ts(e.get("until")) or 0.0
    if e.get("until"):
        return _ts(e["until"]) or float("inf")
    at = _ts(e.get("at"))
    return at + fallback_h * 3600 if at else float("inf")


class _File:
    """One section of a json file, read again when the file changes; a bad read keeps the
    last good one, no file is nothing."""

    def __init__(self, path: str, section: str, fallback_h: Optional[float]):
        self.path, self.section, self.fallback_h = path, section, fallback_h
        self.rows: Dict[str, dict] = {}
        self._mtime: Optional[float] = None
        self._checked = float("-inf")

    def get(self, now: float) -> Dict[str, dict]:
        if abs(now - self._checked) >= CHECK_S:
            self._checked = now
            try:
                mtime = os.path.getmtime(self.path)
                if mtime != self._mtime:
                    with open(self.path, encoding="utf-8") as f:
                        rows = (json.load(f) or {}).get(self.section) or {}
                    self.rows, self._mtime = dict(rows), mtime
            except FileNotFoundError:
                self.rows, self._mtime = {}, None
            except (OSError, ValueError, TypeError, AttributeError):
                pass
        return self.rows


KALSHI_PAY_DAYS = 7           # whole days of the Kalshi dashboard's archive that `kalshi_pay` reads
KALSHI_PAY_STALE_DAYS = 2     # its newest day is older than this: nothing is compared
# Kalshi events that count as quoted by Kalshi's bot though it rests nothing there now. Jack
# 2027-01-01, of "the 2028 nominee, winner": "i quote these normally but there aren't any rewards
# right now. So that should still count". With no rewards there, Kalshi's pay for the dollar is 0
KALSHI_NO_PROGRAM = frozenset({"KXPRESNOMD-28", "KXPRESNOMR-28", "KXPRESPERSON-28", "KXPRESPARTY-2028"})


def kalshi_pay(today: date, kalshi_dir: Optional[str] = None, days: int = KALSHI_PAY_DAYS) -> Tuple[Set[str], Dict[str, float]]:
    """What Kalshi's bot earns where it quotes: (the tickers it had orders resting on over the
    newest archived day, Kalshi event -> its $ of rewards a day for every $1,000 it had resting
    there, over the newest `days`). From its dashboard's archive of whole New York days
    (dashboard/cache/day_archive/<day>.json = {"f": the fields, "m": {ticker: a row of them}};
    `rew` is the bot's own estimate of its rewards, `rest` its resting $ averaged over the day):
    MODELLED, like what it is compared with. Nothing when the archive is not there or its newest
    day is more than KALSHI_PAY_STALE_DAYS old."""
    d = os.path.join(kalshi_dir or os.environ.get("IMM_STATUS_DIR") or os.path.join(HERE, "run-logs", "incentive-mm"),
                     "dashboard", "cache", "day_archive")
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".json") and n[:10] < today.isoformat())[-days:]
        if not names or (today - date.fromisoformat(names[-1][:10])).days > KALSHI_PAY_STALE_DAYS:
            return set(), {}
        quoted: Set[str] = set()
        sums: Dict[str, List[float]] = {}
        for name in names:
            with open(os.path.join(d, name), encoding="utf-8") as f:
                day = json.load(f)
            rew, rest = day["f"].index("rew"), day["f"].index("rest")
            for ticker, row in day["m"].items():
                if float(row[rest] or 0.0) <= 0:
                    continue
                if name == names[-1]:
                    quoted.add(ticker)
                total = sums.setdefault(ticker.rsplit("-", 1)[0], [0.0, 0.0])
                total[0] += float(row[rew] or 0.0)
                total[1] += float(row[rest])
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return set(), {}
    return quoted, {event: 1000.0 * r / usd for event, (r, usd) in sums.items() if usd > 0}


class Stops:
    """Our hand stop file ({"tickers": {slug or the start of one: {"until", "why"}}}, the
    shape of Kalshi's market_stop.json) and Kalshi's: a market we price off a stopped Kalshi
    market or a paused Kalshi series or event is out too."""

    def __init__(self, own_path: str, kalshi_dir: Optional[str] = None):
        d = kalshi_dir or os.environ.get("IMM_STATUS_DIR") or os.path.join(HERE, "run-logs", "incentive-mm")
        self.own = _File(own_path, "tickers", None)
        self.tickers = _File(os.path.join(d, "market_stop.json"), "tickers", None)
        self.series = [_File(os.path.join(d, n), "series", NEWS_PAUSE_H)
                       for n in ("politics_news_fills.json", "politics_news_out.json")]
        self.events = _File(os.path.join(d, "named_event_news.json"), "events", NEWS_PAUSE_H)

    def why(self, slug: str, ticker: str, now: float) -> str:
        """The reason this market is stopped, '' when it is not."""
        for name, e in self.own.get(now).items():
            if slug.startswith(name) and ends_at(e, None) > now:
                return "stopped by hand"
        if not ticker:
            return ""
        for t in ticker.split(","):              # a fair off a whole event's books names them all
            e = self.tickers.get(now).get(t)
            if e is not None and ends_at(e, None) > now:
                return "stopped by hand on Kalshi"
        event = pf.event_of(slug)
        for f, key in [(f, event.split("-")[0]) for f in self.series] + [(self.events, event)]:
            e = f.get(now).get(key)
            if e is not None and ends_at(e, f.fallback_h) > now:
                return "paused on Kalshi for news"
        return ""
