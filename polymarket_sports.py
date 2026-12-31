"""Season-long sport the Polymarket bot quotes because Kalshi's bot quotes the same bets (Jack
2026-12-31: "Quote families if it's quoted on kalshi eg rotten tomatoes"): how many goals or
points an NHL player ends the season with, when the 2027 baseball season opens, how many games
it has. All other sport stays out, here as in polymarket_imm (Config.daily_exclude_categories).

Rules read on both sites on 2026-12-31. NHL: "40+" here, above 39.5 there. Games: "more than"
the same number. Opening day: "by March 24" here is "before March 25" there. What Kalshi lacks
(120 points, some players, the ends of months) goes by Polymarket's own price.

`Games` is the Kalshi bot's rule for them (incentive_mm.espn_live_verdict): nothing rests while a
game of the league is on, nor for 15 minutes after one ends, by ESPN's scoreboard. The number of
baseball games has no such rule there and none here.
"""
from __future__ import annotations

import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
ESPN = "https://site.web.api.espn.com/apis/site/v2/sports/{}/scoreboard?dates={:%Y%m%d}"
LEAGUES = {"NHL": ("hockey/nhl", 4.0), "MLB": ("baseball/mlb", 8.0)}     # a final that began this many hours ago is long over
LATE_ET = 4              # until this hour yesterday's games count too
COOLDOWN_S = 15 * 60.0   # out this long after a game ends
READ_S = 60.0            # the scoreboard is read this often while a game could end ...
SHORTEST_S = 2 * 3600.0  # ... which none does sooner than this after its start ...
QUIET_S = 15 * 60.0      # ... and this often otherwise: when games start is known
MAX_AGE_S = 50 * 60.0    # with no newer scoreboard than this nothing is quoted

_NHL_RE = re.compile(r"^aachc-nhl-plr(goals|pts)(\d+)-(\d{4})-\d\d-\d\d-([a-z0-9]+)$")
_NHL = {"goals": "KXNHLSEASONGOALS", "pts": "KXNHLSEASONPPTS"}
_GAMES_RE = re.compile(r"^agpcmlb-mlb-seasongames-(\d{4})-\d\d-\d\d-gt(\d+)$")
_OPENING_RE = re.compile(r"^asscmlb-mlb-openingday-(\d{4})-\d\d-\d\d-([a-z]{3}\d\d)$")
_DATE_RE = re.compile(r"-(\d{4}-\d\d-\d\d)-")


class Bet(NamedTuple):
    kalshi: str               # Kalshi's event
    how: str                  # as polymarket_fair.Twin
    key: object
    event: str                # what moves together here: a player's strikes, a ladder
    league: Optional[str]     # out while one of its games is on
    last: date                # the day it is decided at the latest: out from then on


def bet(slug: str) -> Optional[Bet]:
    """What a market asks, or None: not one of these."""
    if not slug.startswith(("aachc-nhl-", "agpcmlb-", "asscmlb-")):
        return None
    m = _DATE_RE.search(slug)
    try:
        last = date.fromisoformat(m[1]) if m else None
        if last and (m := _NHL_RE.match(slug)):
            return Bet(f"{_NHL[m[1]]}-{m[3][2:]}C{m[2]}", "name", None, f"nhl-{m[3]}-{m[4]}", "NHL", last)
        if last and (m := _GAMES_RE.match(slug)):
            event = f"KXMLBSEASONGAMES-{m[1][2:]}"
            return Bet(event, "strike", float(m[2]), event, None, last)
        if last and (m := _OPENING_RE.match(slug)):
            day, event = datetime.strptime(m[1] + m[2], "%Y%b%d").date(), f"KXMLBOPENINGDAY-{m[1][2:]}"
            return Bet(event, "ticker", f"{day + timedelta(days=1):%y%b%d}".upper(), event, "MLB", day)
    except ValueError:
        pass
    return None


def past(b: Bet, today: date) -> Optional[str]:
    return "its date is today or has passed" if today >= b.last else None


def _espn(url: str) -> dict:
    import requests
    r = requests.get(url, timeout=15)
    r.raise_for_status()
    return r.json()


def games_of(board: dict) -> List[tuple]:
    """(ESPN's id, its start or None, 'pre' | 'in' | 'post') of the games a scoreboard has on."""
    out = []
    for e in board["events"]:
        st = (e.get("status") or {}).get("type") or {}
        if st.get("name") in ("STATUS_POSTPONED", "STATUS_CANCELED", "STATUS_CANCELLED"):
            continue
        try:
            start = datetime.fromisoformat(str(e.get("date")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            start = None
        state = str(st.get("state") or "")
        out.append((str(e["id"]), start, state if state == "in" else "post" if state == "post" or st.get("completed") else "pre"))
    return out


class Games:
    """The leagues' scoreboards. `tick` reads them on its own thread; `out` answers from the
    last ones, whose start times say when the next game is on without another read."""

    def __init__(self, get: Callable[[str], dict] = _espn, log: Callable[[str], None] = print):
        self._get, self.log = get, log
        self.boards: Dict[str, Tuple[float, List[tuple]]] = {}       # league -> (when read, games_of)
        self.ended: Dict[str, float] = {}                 # game -> when it was first seen over
        self._tried: Dict[str, float] = {}
        self._thread: Optional[threading.Thread] = None

    def _on(self, league: str, now: float) -> List[float]:
        """The starts of the games that keep `league` out."""
        over_h, on = LEAGUES[league][1], []
        for game, start, state in self.boards[league][1]:
            if state == "post":
                recent = start is None or now - start <= over_h * 3600
                if recent and now - self.ended.get(game, now) < COOLDOWN_S:
                    on.append(start or 0.0)
            elif state == "in" or (start is not None and start <= now):
                on.append(start or 0.0)
        return on

    def out(self, league: Optional[str], now: float) -> Optional[str]:
        """Why nothing of this league may be quoted at `now`."""
        if league is None:
            return None
        if now - self.boards.get(league, (0.0, []))[0] > MAX_AGE_S:
            return f"no {league} scoreboard to go by"
        return f"{league} games are on" if self._on(league, now) else None

    def due(self, league: str, now: float) -> bool:
        if league not in self.boards:
            return now - self._tried.get(league, 0.0) >= READ_S
        on = self._on(league, now)
        wait = READ_S if on and now - max(on) >= SHORTEST_S else QUIET_S
        return now - self.boards[league][0] >= wait and now - self._tried.get(league, 0.0) >= READ_S

    def read(self, league: str, now: float) -> None:
        here = datetime.fromtimestamp(now, timezone.utc).astimezone(ET)
        days = [here.date()] + [here.date() - timedelta(days=1)] * (here.hour < LATE_ET)
        games = [g for d in days for g in games_of(self._get(ESPN.format(LEAGUES[league][0], d)))]
        for game, _, state in games:
            if state == "post":
                self.ended.setdefault(game, now)
        self.boards = {**self.boards, league: (now, games)}

    def tick(self, leagues, now: Optional[float] = None) -> None:
        """Read the scoreboards that are due, those of `leagues` alone."""
        now = time.time() if now is None else now
        due = [x for x in sorted(leagues) if self.due(x, now)]
        if not due or (self._thread and self._thread.is_alive()):
            return

        def work():
            for league in due:
                try:
                    self.read(league, now)
                except Exception as e:           # the last one lives on until it is too old
                    self.log(f"{league} scoreboard: {e!r}")
        self._tried.update(dict.fromkeys(due, now))
        self.ended = {g: t for g, t in self.ended.items() if now - t < 86400.0}
        self._thread = threading.Thread(target=work, name="pm-games", daemon=True)
        self._thread.start()

    def dump(self) -> dict:
        return {"boards": {k: [t, list(map(list, games))] for k, (t, games) in dict(self.boards).items()}, "ended": dict(self.ended)}

    def load(self, was: dict) -> None:
        self.boards = {k: (float(t), [tuple(g) for g in games]) for k, (t, games) in (was.get("boards") or {}).items() if k in LEAGUES}
        self.ended = {str(g): float(t) for g, t in (was.get("ended") or {}).items()}
