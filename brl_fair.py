#!/usr/bin/env python3
"""
brl_fair.py -- the live fair value of Kalshi's USD/BRL strikes at a stated minute (KXUSDBRLH: "Will
USD/BRL be above 5.6977 at 8:30 AM ET on Dec 28?"), for the IMM's FX event gate. Jack 2026-12-26:
"Build fair for Brazilian real and quote". fx_event_fair.FxEventWatch owns one BrlWatch beside the
peso's CclWatch; the gate, the fair hold pull, the und:<NAME> group and the waves' --fair-file read it
as they read every other series there.

WHAT SETTLES: Pyth's FX.USD/BRL spot, the last one-second close before the stated minute, 4 decimals,
strictly above K. That feed runs 9:00-17:00 Sao Paulo time on weekdays (its own holiday list: CLOSED)
and its live price needs a key.

THE MODEL: "above K at T" = a fat-tailed bell on ln(S / K)
  S   the central bank's last PTAX fix (four a day, ~10:07-13:10 Sao Paulo) x USDT/BRL's move since,
      less USDT/BRL's own premium over the last FIX_N fixes. While the real trades, and overnight, the
      whole move counts. Over a weekend or a holiday of 3+ days only a part does: USDT/BRL carries a
      ~45 bp premium then and says little about Monday until Monday nears. MEASURED on 2026's 49 such
      gaps (the 10/4 and 10/25 election weekends left out), the move USDT/BRL has made since the last
      17:00 against Monday's 11:00 fix: slope 0.3 a day or more out, 0.5 at 8 h, 0.65 at 1-4 h, 0.9 at
      10 min (PASS). Taking all of it misses by more than ignoring it does.
  sd  sqrt(vol^2 x (DAY_SHARE x 8-hour sessions + OPEN_SHARE a weekday opening, GAP_SHARE one after 3+
      days) + BASIS^2). vol = half the last 60 days' median-based daily move, half 0.8%.
  tail TAIL_W of the weight sits on a bell TAIL_K x as wide: Brazil's weekends jump (+8.7% and -4.8%
      on the 2026 election weekends).
  EDGE_C 2c each side of the fair, as the peso's: PTAX and USDT stand in for Pyth's price.
STANDS ASIDE (err; fails closed): no USDT/BRL read or a wide book, Binance and OKX apart, no fix of the
last finished session, a premium past PREM_MAX, no vol, a contract that is not "at <time> ET on <date>
is strictly above K", a measurement while Pyth's feed is shut.
HOLD: USDT/BRL itself (not the damped S) moved over JUMP_PCT inside JUMP_WINDOW_SECS.
CUTOFF: the FX ladders' 12 open-market hours (Fri 5 PM - Sun 5 PM ET left out), not Brazil's sessions.

Public sources, no key: data-api.binance.vision, okx.com, olinda.bcb.gov.br.
Dry read (no orders):  python fx_event_fair.py KXUSDBRLH
"""

import json
import math
import os
import re
import statistics
import time
from collections import deque
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Deque, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from ccl_fair import _get, _N

SERIES = ("KXUSDBRLH",)
ET = ZoneInfo("America/New_York")
BRT = timezone(timedelta(hours=-3))          # Sao Paulo: no daylight saving
OPEN_H, CLOSE_H = 9, 17                      # Pyth's FX.USD/BRL session, Sao Paulo time
# Weekdays Pyth's feed is shut: its own schedule (hermes.pyth.network, read 2026-12-26).
CLOSED = frozenset(date(*d) for d in (
    (2026, 12, 24), (2026, 12, 25), (2026, 12, 31),
    (2027, 1, 1), (2027, 2, 8), (2027, 2, 9), (2027, 3, 26), (2027, 4, 21), (2027, 5, 27), (2027, 9, 7),
    (2027, 10, 12), (2027, 11, 2), (2027, 11, 15), (2027, 12, 24), (2027, 12, 31)))
LATE_OPEN = {date(2027, 2, 10): 13}          # Ash Wednesday

# (hours to the first fix after a 3+ day gap, share of USDT/BRL's move since the last 17:00, less this)
PASS = ((0.2, 0.90, 0.0005), (1.0, 0.66, 0.0017), (4.0, 0.66, 0.0018), (8.0, 0.52, 0.0016),
        (14.0, 0.37, 0.0016), (20.0, 0.32, 0.0015))
FIRST_FIX_H = 1.1                            # the first fix comes ~10:07, after the 9:00 open
GAP_DAYS = 3                                 # a gap this long, last fix's date to next session's, is damped
FIX_N = 4                                    # the premium: this many last fixes (one full session)
PREM_MAX = 0.02
VOL_BASE, VOL_N, VOL_MIN_N = 0.008, 60, 40
VOL_RANGE = (0.002, 0.04)
DAY_SHARE, OPEN_SHARE, GAP_SHARE = 0.6, 0.4, 0.6
TAIL_W, TAIL_K = 0.10, 5.0
BASIS = 0.0015                               # PTAX / USDT against Pyth
RISK_SIG_D = 0.0125                          # the und: group's day, at least
EDGE_C = float(os.environ.get("IMM_BRL_EDGE_C", "2") or 2)
JUMP_PCT, JUMP_WINDOW_SECS, JUMP_HOLD_SECS = 0.30, 300, 300
USDT_MAX_SPREAD = 0.003
USDT_MAX_APART = 0.005
FIX_SECS_OPEN, FIX_SECS_SHUT, RETRY_SECS = 300, 1800, 60
CUTOFF_H = 12.0

USDT_URL = "https://data-api.binance.vision/api/v3/ticker/bookTicker?symbol=USDTBRL"
KLINES_URL = ("https://data-api.binance.vision/api/v3/klines?symbol=USDTBRL&interval=1m&limit=15"
              "&startTime={a}&endTime={b}")
OKX_URL = "https://www.okx.com/api/v5/market/ticker?instId=USDT-BRL"
PTAX_URL = ("https://olinda.bcb.gov.br/olinda/servico/PTAX/versao/v1/odata/CotacaoMoedaPeriodo("
            "moeda=@moeda,dataInicial=@dataInicial,dataFinalCotacao=@dataFinalCotacao)?@moeda='USD'"
            "&@dataInicial='{a:%m-%d-%Y}'&@dataFinalCotacao='{b:%m-%d-%Y}'&$top=2000&$format=json")

# one minute of one date: Kalshi's highs, lows and ranges ("at any time by", "between") are not this
_RULE_RE = re.compile(r"\bat (\d{1,2}):(\d{2}) ([AP])M ET on ([A-Z][a-z]+ \d{1,2}, \d{4}) is strictly above (\d+(?:\.\d+)?)")


# ------------------------------------------------------------------ the feed's calendar
def is_session(d: date) -> bool:
    return d.weekday() < 5 and d not in CLOSED


def _bounds(d: date) -> Tuple[datetime, datetime]:
    return (datetime(d.year, d.month, d.day, LATE_OPEN.get(d, OPEN_H), tzinfo=BRT),
            datetime(d.year, d.month, d.day, CLOSE_H, tzinfo=BRT))


def in_session(now: datetime) -> bool:
    d = now.astimezone(BRT).date()
    o, c = _bounds(d)
    return is_session(d) and o <= now < c


def last_session(now: datetime) -> date:
    """The latest session finished at `now`."""
    d = now.astimezone(BRT).date()
    for _ in range(30):
        if is_session(d) and _bounds(d)[1] <= now:
            return d
        d -= timedelta(days=1)
    raise ValueError("no session within 30 days")


def next_session(now: datetime) -> date:
    """The session `now` is in, else the next one."""
    d = now.astimezone(BRT).date()
    for _ in range(30):
        if is_session(d) and _bounds(d)[1] > now:
            return d
        d += timedelta(days=1)
    raise ValueError("no session within 30 days")


def model_days(now: datetime, t: datetime) -> float:
    """The daily variances from now to t: DAY_SHARE for each eight hours of session, OPEN_SHARE for each
    opening still ahead, GAP_SHARE for one after GAP_DAYS or more."""
    n, d, prev = 0.0, now.astimezone(BRT).date(), None
    for i in range(1, 30):                       # the session before the first opening counted
        if is_session(d - timedelta(days=i)):
            prev = d - timedelta(days=i)
            break
    end = t.astimezone(BRT).date()
    while d <= end:
        if is_session(d):
            o, c = _bounds(d)
            n += DAY_SHARE * max(0.0, (min(t, c) - max(now, o)).total_seconds()) / 28800
            if now < o <= t:
                n += GAP_SHARE if prev is None or (d - prev).days >= GAP_DAYS else OPEN_SHARE
            prev = d
        d += timedelta(days=1)
    return n


# ------------------------------------------------------------------ the contract
def measured_at(market: dict) -> datetime:
    """The strike's measurement (UTC), or ValueError: not an "at <time> ET on <date> is strictly above K"
    contract, one whose own time Kalshi's does not bear out, or one measured while the feed is shut."""
    if market.get("strike_type") != "greater" or not market.get("floor_strike"):
        raise ValueError("not an 'above' strike")
    m = _RULE_RE.search(str(market.get("rules_primary") or ""))
    if not m:
        raise ValueError("its rules are not 'at <time> ET on <date> is strictly above'")
    if abs(float(m.group(5)) - float(market["floor_strike"])) > 1e-6:
        raise ValueError(f"its rules' strike {m.group(5)} is not Kalshi's {market['floor_strike']}")
    d = datetime.strptime(m.group(4), "%B %d, %Y")
    t = datetime(d.year, d.month, d.day, int(m.group(1)) % 12 + (12 if m.group(3) == "P" else 0),
                 int(m.group(2)), tzinfo=ET).astimezone(timezone.utc)
    k = market.get("occurrence_datetime") or market.get("expected_expiration_time")
    if not k or datetime.fromisoformat(str(k).replace("Z", "+00:00")) != t:
        raise ValueError(f"its rules' time {t:%Y-%m-%d %H:%MZ} is not Kalshi's ({k})")
    if not in_session(t):
        raise ValueError("measured while Pyth's feed is shut")
    return t


# ------------------------------------------------------------------ the sources
def fetch_usdt(get: Callable) -> float:
    q = get(USDT_URL)
    b, a = float(q["bidPrice"]), float(q["askPrice"])
    if not 0 < b <= a:
        raise ValueError(f"USDT/BRL bad book {b} / {a}")
    mid = (a + b) / 2
    if (a - b) / mid > USDT_MAX_SPREAD:
        raise ValueError(f"USDT/BRL book {100 * (a - b) / mid:.2f}% wide")
    return mid


def fetch_okx(get: Callable) -> float:
    r = get(OKX_URL)["data"][0]
    b, a = float(r["bidPx"]), float(r["askPx"])
    if not 0 < b <= a:
        raise ValueError(f"OKX bad book {b} / {a}")
    return (a + b) / 2


def fetch_usdt_at(get: Callable, ts: float) -> float:
    """USDT/BRL's last one-minute close at ts (within 15 minutes before it)."""
    k = get(KLINES_URL.format(a=int((ts - 840) * 1000), b=int(ts * 1000)))
    if not k:
        raise ValueError("no USDT/BRL bar at a fix's time")
    return float(k[-1][4])


def fetch_fixes(get: Callable, now: datetime) -> List[List[float]]:
    """[[time, mid], ...]: the central bank's USD fixes of the last 110 days, oldest first. The day's
    "Fechamento" is their average, not a price of its own time: left out."""
    d = now.astimezone(BRT).date()
    out = []
    for r in get(PTAX_URL.format(a=d - timedelta(days=110), b=d))["value"]:
        if str(r.get("tipoBoletim") or "").startswith("Fechamento"):
            continue
        t = datetime.fromisoformat(str(r["dataHoraCotacao"])[:19]).replace(tzinfo=BRT).timestamp()
        x = (float(r["cotacaoCompra"]) + float(r["cotacaoVenda"])) / 2
        if not (math.isfinite(x) and x > 0) or t > now.timestamp() + 300:
            raise ValueError(f"bad fix {r}")
        out.append([t, x])
    if len(out) < FIX_N:
        raise ValueError(f"only {len(out)} fixes")
    return sorted(out)


def vol_of(fixes: List[List[float]]) -> float:
    """The daily vol: half the last VOL_N days' first-fix moves (1.4826 x their median size), half
    VOL_BASE."""
    first: Dict[date, float] = {}
    for t, x in fixes:
        first.setdefault(datetime.fromtimestamp(t, BRT).date(), x)
    x = [first[d] for d in sorted(first)][-(VOL_N + 1):]
    r = [abs(math.log(q / p)) for p, q in zip(x, x[1:])]
    if len(r) < VOL_MIN_N:
        raise ValueError(f"only {len(r)} daily fix moves")
    v = 1.4826 * statistics.median(r)
    if not VOL_RANGE[0] <= v <= VOL_RANGE[1]:
        raise ValueError(f"a {100 * v:.2f}% daily vol is not believed")
    return 0.5 * v + 0.5 * VOL_BASE


# ------------------------------------------------------------------ the price
def passed(h: float) -> Tuple[float, float]:
    """(share, less) of USDT/BRL's move over a 3+ day gap, h hours before its first fix (PASS)."""
    if h <= PASS[0][0]:
        return PASS[0][1:]
    for (h0, b0, a0), (h1, b1, a1) in zip(PASS, PASS[1:]):
        if h <= h1:
            w = (h - h0) / (h1 - h0)
            return b0 + w * (b1 - b0), a0 + w * (a1 - a0)
    return PASS[-1][1:]


def spot_now(fix: float, fix_day: date, prem: float, usdt: float, usdt_close: Optional[float], now: datetime) -> float:
    """USD/BRL now off the last fix: S in THE MODEL. usdt_close: USDT/BRL when the real last stopped
    trading (17:00 on the fix's day), None before then."""
    full = math.log(usdt / fix) - prem
    nxt = next_session(now)
    if usdt_close is None or (nxt - fix_day).days < GAP_DAYS:
        return fix * math.exp(full)
    move = math.log(usdt / usdt_close)
    h = (_bounds(nxt)[0] - now).total_seconds() / 3600 + FIRST_FIX_H
    b, a = passed(h)
    return fix * math.exp(full - move + b * move - a)


def strike_fair(spot: float, strike: float, n: float, vol_d: float) -> Tuple[float, int, int, float]:
    """(p 0-1, bid_max, ask_min, log sd) for "above strike" n model_days out."""
    sd = math.sqrt(vol_d ** 2 * n + BASIS ** 2)
    x = math.log(spot / strike) / sd
    p = (1 - TAIL_W) * _N(x) + TAIL_W * _N(x / TAIL_K)
    return p, max(0, int(math.floor(100 * p - EDGE_C + 1e-9))), min(100, int(math.ceil(100 * p + EDGE_C - 1e-9))), sd


class BrlWatch:
    """The sources' state, CclWatch's shape: entry(now) = the series' snapshot entry; strike(market, entry,
    now) = one market's. `state` = the last run's keep() (the status file's "brl"): its fixes and vol
    stand after a restart until the central bank answers, under the same age rule."""

    def __init__(self, get: Optional[Callable] = None, state: Optional[dict] = None):
        self._get = get or _get
        self.usdt: Optional[dict] = None             # {"mid", "ts"}
        self.okx: Optional[dict] = None              # {"mid", "ts"}
        self.fix: Optional[dict] = None              # {"rows": the last FIX_N, "usdt": at each, "prem", "vol_d", "at"}
        self.close: Optional[dict] = None            # {"ts", "usdt"}: USDT/BRL at _shut_at()
        self.next: Dict[str, float] = {}
        self.why: Dict[str, str] = {}                # source -> its last failure
        self.hist: Deque[Tuple[float, float]] = deque()
        self.hold_until = 0.0
        try:
            f, c = (state or {}).get("fix"), (state or {}).get("close")
            if f:
                self.fix = {"rows": [[float(t), float(x)] for t, x in f["rows"]], "usdt": [float(x) for x in f["usdt"]],
                            "prem": float(f["prem"]), "vol_d": float(f["vol_d"]), "at": float(f["at"])}
                self.fix["rows"][-1]
            if c:
                self.close = {"ts": float(c["ts"]), "usdt": float(c["usdt"])}
        except (TypeError, ValueError, KeyError, AttributeError, IndexError):
            self.fix = self.close = None

    def keep(self) -> dict:
        return {"fix": self.fix, "close": self.close, "okx": self.okx, "why": dict(self.why)}

    def _try(self, name: str, now_ts: float, every: float, retry: float, fn: Callable) -> None:
        if now_ts < self.next.get(name, 0.0):
            return
        try:
            fn()
            self.why.pop(name, None)
            self.next[name] = now_ts + every
        except Exception as e:  # noqa: BLE001 -- the last good read stands until its own age rules it out
            self.why[name] = f"{type(e).__name__}: {str(e)[:100]}"
            self.next[name] = now_ts + retry

    def _fix_day(self) -> date:
        return datetime.fromtimestamp(self.fix["rows"][-1][0], BRT).date()

    def _shut_at(self) -> datetime:
        """When the real stopped trading on the last fix's day: 17:00, or the fix itself on a day Pyth's
        feed is shut and the central bank still fixed (12/24, 12/31)."""
        d = self._fix_day()
        if not is_session(d):
            return datetime.fromtimestamp(self.fix["rows"][-1][0], timezone.utc)
        return datetime(d.year, d.month, d.day, CLOSE_H, tzinfo=BRT)

    def _has_close(self) -> bool:
        return (self.close or {}).get("ts") == self._shut_at().timestamp()

    def _read(self, now_ts: float, now: datetime) -> None:
        def usdt():
            self.usdt = {"mid": fetch_usdt(self._get), "ts": now_ts}

        def okx():
            self.okx = {"mid": fetch_okx(self._get), "ts": now_ts}

        def fixes():
            rows = fetch_fixes(self._get, now)
            last, old = rows[-FIX_N:], self.fix or {"rows": [], "usdt": []}
            had = {r[0]: u for r, u in zip(old["rows"], old["usdt"])}
            u = [had.get(t) or fetch_usdt_at(self._get, t) for t, _x in last]
            self.fix = {"rows": last, "usdt": u, "vol_d": vol_of(rows), "at": now_ts,
                        "prem": sum(math.log(a / r[1]) for a, r in zip(u, last)) / len(last)}

        def close():
            if self.fix and self._shut_at() <= now and not self._has_close():
                ts = self._shut_at().timestamp()
                self.close = {"ts": ts, "usdt": fetch_usdt_at(self._get, ts)}

        self._try("usdt", now_ts, 0.0, 0.0, usdt)
        self._try("okx", now_ts, 0.0, RETRY_SECS, okx)
        self._try("fix", now_ts, FIX_SECS_OPEN if in_session(now) else FIX_SECS_SHUT, RETRY_SECS, fixes)
        self._try("close", now_ts, 0.0, RETRY_SECS, close)

    def _err(self, now_ts: float, now: datetime) -> Optional[str]:
        u, o, f = self.usdt, self.okx, self.fix
        if not u:
            return f"no USDT/BRL read ({self.why.get('usdt', 'not read yet')})"
        if not f:
            return f"no central bank fix ({self.why.get('fix', 'not read yet')})"
        # OKX down leaves Binance alone (its book, the hold and the age rule still stand)
        if o and now_ts - o["ts"] < 60 and now_ts - u["ts"] < 60 and abs(math.log(o["mid"] / u["mid"])) > USDT_MAX_APART:
            return f"the two USDT/BRL reads are apart (Binance {u['mid']:.4f}, OKX {o['mid']:.4f})"
        # strict: a fix a session old would have that session's own move damped as a weekend's
        if self._fix_day() < last_session(now):
            return (f"the last central bank fix is {self._fix_day():%m/%d}'s, the last session "
                    f"{last_session(now):%m/%d}'s ({self.why.get('fix', 'not out')})")
        if abs(f["prem"]) > PREM_MAX:
            return f"USDT/BRL sat {100 * f['prem']:+.1f}% from the fixes (over {100 * PREM_MAX:g}%)"
        if self._shut_at() <= now and not self._has_close():
            return f"no USDT/BRL price at the last close ({self.why.get('close', 'not read yet')})"
        return None

    def entry(self, now_ts: float) -> dict:
        now = datetime.fromtimestamp(now_ts, timezone.utc)
        self._read(now_ts, now)
        u, f = self.usdt or {}, self.fix or {}
        if u.get("ts") == now_ts:
            h = self.hist
            h.append((now_ts, u["mid"]))
            while now_ts - h[0][0] > JUMP_WINDOW_SECS:
                h.popleft()
            lo, hi = min(x for _t, x in h), max(x for _t, x in h)
            if max(u["mid"] / lo - 1, 1 - u["mid"] / hi) * 100 > JUMP_PCT:
                self.hold_until = now_ts + JUMP_HOLD_SECS
        e = self._err(now_ts, now)
        spot = None
        if not e:
            spot = spot_now(f["rows"][-1][1], self._fix_day(), f["prem"], u["mid"],
                            self.close["usdt"] if self._shut_at() <= now else None, now)
        return {"kind": "brl", "mid": u.get("mid"), "mid_ts": u.get("ts"),
                "ref": f["usdt"][-1] if f else None, "close": f["rows"][-1][1] if f else None,
                "fix_ts": f["rows"][-1][0] if f else None, "prem": round(f["prem"], 6) if f else None,
                "spot": round(spot, 5) if spot else None, "hold_until": self.hold_until or None,
                "vol_d": round(f["vol_d"], 6) if f else None, "err": e}

    def strike(self, market: dict, se: dict, now_ts: float, hours_left: Callable[[datetime, datetime], float]) -> dict:
        """One market's snapshot row off the series entry `se`: priced, or {"series", "err"[, "cut",
        "risk"]}. hours_left(now, t): the pre-event window's hours (fx_event_fair's)."""
        s = str(market.get("ticker") or "").split("-")[0]
        if se.get("err"):
            return {"series": s, "err": se["err"]}
        try:
            t = measured_at(market)
        except (ValueError, TypeError) as e:
            return {"series": s, "err": str(e)[:120]}
        now = datetime.fromtimestamp(now_ts, timezone.utc)
        if t <= now:
            return {"series": s, "err": "measured"}
        k, sp, vol = float(market["floor_strike"]), float(se["spot"]), float(se["vol_d"])
        n = model_days(now, t)
        p, bmax, amin, sd = strike_fair(sp, k, n, vol)
        risk = {"p": round(p, 6), "sd": round(sd, 6), "sig_d": max(RISK_SIG_D, vol)}
        if hours_left(now, t) < CUTOFF_H:
            return {"series": s, "err": f"within {CUTOFF_H:g} h of its measurement (open-market hours)", "cut": True,
                    "risk": risk}
        return {"series": s, "strike": k, "close_ts": t.timestamp(), "t_days": round(n, 4), "p": round(p, 5),
                "margin": EDGE_C, "bid_max": bmax, "ask_min": amin, "spot": se["spot"], "spot_ts": se["mid_ts"],
                "hold_until": se.get("hold_until"), "risk": risk}


if __name__ == "__main__":                               # a dry read of the sources
    w = BrlWatch()
    print(json.dumps(w.entry(time.time()), indent=1))
    print(json.dumps(w.keep(), indent=1))
