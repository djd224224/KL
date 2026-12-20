#!/usr/bin/env python3
"""
ccl_fair.py -- the live fair value of Kalshi's USD/ARS "contado con liquidacion" month-end strikes
(KXUSDARSCCL: "Will USD/ARS CCL close above 1,775 on Dec 30, 2026?"), for the IMM's FX event gate.
Jack 2026-12-19: "KXUSDARSCCL-26DEC30, KXUSDARSCCL-27JAN29 and similar shaped families should quote
like the FX wave". fx_event_fair.FxEventWatch owns one CclWatch; the gate, the fair hold pull, the
und:<NAME> group and the waves' --fair-file read it as they read every other series there.

WHAT SETTLES (Kalshi's USDARSCCL terms, read 2026-12-20): CCL = BYMA's 24hs closing price of AL30 (ARS)
/ AL30C (USD cable) on the date, unrounded, strictly above K; no session or no close that day = the most
recent earlier session with both. Trading stays open to a week after the date; the CCL is known at the
17:00 ART (20:00Z) close, so that is the measurement here, not Kalshi's close_time.

THE MODEL: "above K at T" = N(ln(F / K) / sd)
  S   the CCL now = the last AL30 24hs CCL read (criptoya, with its time) x (Binance USDT/ARS now /
      USDT/ARS at that time). BYMA trades 11:00-17:00 ART on weekdays; USDT/ARS trades round the clock.
      MEASURED on 398 closes 5/2025-12/2026: USDT/ARS at 20:00Z less the CCL close averaged -0.01%, sd
      0.47% (0.31% since 6/2026); its close-to-close moves correlate 0.92 (beta 1.04), over weekends 0.95.
  F   S x exp(CARRY_K x (the peso T-bill's monthly rate - the dollar's) x months to T). CARRY_K 0.75:
      the CCL rose 1.33% per 20 sessions in 2026 and 2.14% since 5/2025 while the bills paid ~2% a month
      and up; 0.75 of today's 1.7% parity = 1.3%. A JUDGEMENT, not a fit: the bill's history is not read.
  sd  sqrt(vol^2 x BYMA sessions to T + BASIS^2). vol = half the last 60 sessions' rms daily move (floor
      0.5%), half 0.8%: on 5/2025-12/2026 at 3-45 sessions out its Brier was the best or next to it of
      0.6 / 0.8 / 1.0% fixed, the 60-session vol alone and a t(4) (0.0492 / 0.0707 / 0.1072).
  EDGE_C 2c each side of the fair (the FX ladders rest at 0c): one BASIS of spot error moves an
      at-the-money December strike ~5c, so this fair is not as exact as the FX ones.
STANDS ASIDE (err; fails closed): no USDT read, a CCL read that missed the last two sessions, the CCL
more than BASIS_MAX from USDT/ARS at its own time (worst of 398 closes: 2.6%, 9/30/2025), the two USDT
sources apart, no vol or T-bill read in SLOW_MAX_AGE_D, a contract that is not "above K on <date>".
HOLD: S moved over JUMP_PCT inside JUMP_WINDOW_SECS: JUMP_HOLD_SECS out (on 11/29-12/20's minutes ~1 a day).
CUTOFF: the gate's 12 open-market hours count BYMA's: the last two sessions before the measurement.

Public sources, no key: data-api.binance.vision, criptoya.com, data912.com, api.argentinadatos.com.
Dry read (no orders):  python fx_event_fair.py KXUSDARSCCL
"""

import json
import math
import os
import re
import time
import urllib.request
from collections import deque
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Deque, Dict, List, Optional, Tuple

SERIES = ("KXUSDARSCCL",)
ART = timezone(timedelta(hours=-3))          # Argentina: no daylight saving
OPEN_H, CLOSE_H = 11, 17                     # BYMA's session, ART
# Weekdays with no BYMA session. 2026: byma.com.ar's calendar (read 2026-12-20; 12/24 does trade).
# 2027: Argentina's fixed national holidays + the 12/31 close -- BYMA's own 2027 list is not out yet.
CLOSED = frozenset(date(*d) for d in (
    (2026, 12, 8), (2026, 12, 25), (2026, 12, 31),
    (2027, 1, 1), (2027, 2, 8), (2027, 2, 9), (2027, 3, 24), (2027, 3, 26), (2027, 5, 25), (2027, 7, 9),
    (2027, 12, 8), (2027, 12, 31)))

VOL_BASE, VOL_FLOOR, VOL_N = 0.008, 0.005, 60
BASIS = 0.003
BASIS_MAX = 0.025
RISK_SIG_D = 0.0115                          # the und: group's day, at least: the daily sd since 5/2025
CARRY_K = 0.75
USD_MONTH_PCT = 0.33                         # ~4% a year
TEM_RANGE = (0.3, 10.0)                      # % a month; a bill outside is not read
EDGE_C = float(os.environ.get("IMM_CCL_EDGE_C", "2") or 2)
JUMP_PCT, JUMP_WINDOW_SECS, JUMP_HOLD_SECS = 0.30, 300, 300
USDT_MAX_SPREAD = 0.003
USDT_MAX_APART = 0.015
ANCHOR_SECS_OPEN, ANCHOR_SECS_SHUT, RETRY_SECS = 60, 900, 60
SLOW_SECS, SLOW_RETRY_SECS, SLOW_MAX_AGE_D = 6 * 3600, 900, 7.0
CUTOFF_H = 12.0                              # open BYMA hours

USDT_URL = "https://data-api.binance.vision/api/v3/ticker/bookTicker?symbol=USDTARS"
KLINES_URL = ("https://data-api.binance.vision/api/v3/klines?symbol=USDTARS&interval=1m&limit=15"
              "&startTime={a}&endTime={b}")
CCL_URL = "https://criptoya.com/api/dolar"
HIST_URL = "https://data912.com/historical/bonds/{s}"
BILLS_URL = "https://api.argentinadatos.com/v1/finanzas/letras"

_MON = {m: i for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), 1)}
_EVENT_RE = re.compile(r"^(\d{2})(" + "|".join(_MON) + r")(\d{2})$")
# one date, closing above: the terms also allow ranges ("between X and Y", touched once), which this is not
_RULE_RE = re.compile(r"\bon [A-Z][a-z]{2,8}\.? \d{1,2}, \d{4} is above\b")


def _get(url: str, timeout: float = 6.0):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _N(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


# ------------------------------------------------------------------ BYMA's calendar
def is_session(d: date) -> bool:
    return d.weekday() < 5 and d not in CLOSED


def _bounds(d: date) -> Tuple[datetime, datetime]:
    return (datetime(d.year, d.month, d.day, OPEN_H, tzinfo=ART), datetime(d.year, d.month, d.day, CLOSE_H, tzinfo=ART))


def in_session(now: datetime) -> bool:
    d = now.astimezone(ART).date()
    o, c = _bounds(d)
    return is_session(d) and o <= now < c


def last_close(now: datetime) -> datetime:
    """The latest finished session's 17:00 ART close at or before `now`."""
    d = now.astimezone(ART).date()
    for _ in range(30):
        if is_session(d) and _bounds(d)[1] <= now:
            return _bounds(d)[1].astimezone(timezone.utc)
        d -= timedelta(days=1)
    raise ValueError("no BYMA session within 30 days")


def _open_secs(a: datetime, b: datetime) -> float:
    s, d, end = 0.0, a.astimezone(ART).date(), b.astimezone(ART).date()
    while d <= end:
        if is_session(d):
            o, c = _bounds(d)
            s += max(0.0, (min(b, c) - max(a, o)).total_seconds())
        d += timedelta(days=1)
    return s


def open_hours(a: datetime, b: datetime) -> float:
    """Hours BYMA trades from a to b (0 when b is not after a)."""
    return _open_secs(a, b) / 3600.0 if b > a else 0.0


def sessions(a: datetime, b: datetime) -> float:
    """BYMA sessions from a to b, a part-done one by its hours left."""
    return open_hours(a, b) / (CLOSE_H - OPEN_H)


# ------------------------------------------------------------------ the contract
def measured_at(market: dict) -> datetime:
    """The strike's measurement (the 17:00 ART close of its event's date, UTC), or ValueError: not an
    "above K on <date>" contract, or a ticker date Kalshi's own does not bear out."""
    if market.get("strike_type") != "greater" or not market.get("floor_strike"):
        raise ValueError("not an 'above' strike")
    if not _RULE_RE.search(str(market.get("rules_primary") or "")):
        raise ValueError("its rules are not 'on <date> is above'")
    m = _EVENT_RE.match((str(market.get("ticker") or "").split("-") + [""])[1])
    if not m:
        raise ValueError("no date in its ticker")
    d = date(2000 + int(m.group(1)), _MON[m.group(2)], int(m.group(3)))
    k = market.get("occurrence_datetime") or market.get("expected_expiration_time")
    if not k or datetime.fromisoformat(str(k).replace("Z", "+00:00")).astimezone(ART).date() != d:
        raise ValueError(f"its ticker's date {d} is not Kalshi's ({k})")
    return _bounds(d)[1].astimezone(timezone.utc)


# ------------------------------------------------------------------ the sources
def fetch_usdt(get: Callable) -> float:
    q = get(USDT_URL)
    b, a = float(q["bidPrice"]), float(q["askPrice"])
    if not 0 < b <= a:
        raise ValueError(f"USDT/ARS bad book {b} / {a}")
    mid = (a + b) / 2
    if (a - b) / mid > USDT_MAX_SPREAD:
        raise ValueError(f"USDT/ARS book {100 * (a - b) / mid:.2f}% wide")
    return mid


def fetch_ccl(get: Callable) -> dict:
    """{"ccl", "ts", "usdt2"}: the AL30 24hs CCL, its time, and criptoya's own USDT/ARS mid."""
    d = get(CCL_URL)
    r, u = d["ccl"]["al30"]["24hs"], d["cripto"]["usdt"]
    out = {"ccl": float(r["price"]), "ts": float(r["timestamp"]), "usdt2": (float(u["ask"]) + float(u["bid"])) / 2}
    if not all(math.isfinite(v) and v > 0 for v in out.values()):
        raise ValueError(f"bad CCL read {out}")
    return out


def fetch_usdt_at(get: Callable, ts: float) -> float:
    """USDT/ARS's last one-minute close at ts (within 15 minutes before it)."""
    k = get(KLINES_URL.format(a=int((ts - 840) * 1000), b=int(ts * 1000)))
    if not k:
        raise ValueError("no USDT/ARS bar at the CCL's time")
    return float(k[-1][4])


def fetch_vol(get: Callable, now_ts: float) -> dict:
    """{"vol_d", "rms", "n", "last", "last_ccl"} off the bonds' daily 24hs closes (the same numbers the
    Boletin Diario prints: 12/16/2026's 85,130 / 48.80 is the terms' own example)."""
    a, c = ({r["date"]: float(r["c"]) for r in get(HIST_URL.format(s=s)) if r.get("c")} for s in ("AL30", "AL30C"))
    ds = sorted(set(a) & set(c))[-(VOL_N + 1):]
    x = [a[d] / c[d] for d in ds if c[d] > 0]
    if len(x) < 41:
        raise ValueError(f"only {len(x)} AL30 / AL30C closes")
    if now_ts - datetime.fromisoformat(ds[-1]).replace(tzinfo=ART).timestamp() > 10 * 86400:
        raise ValueError(f"the last AL30 / AL30C close is {ds[-1]}")
    r = [math.log(q / p) for p, q in zip(x, x[1:])]
    rms = math.sqrt(sum(v * v for v in r) / len(r))
    if not 0 < rms < 0.10:
        raise ValueError(f"a {100 * rms:.1f}% daily vol is not believed")
    return {"vol_d": 0.5 * (max(VOL_FLOOR, rms) + VOL_BASE), "rms": rms, "n": len(r), "last": ds[-1], "last_ccl": x[-1]}


def fetch_bills(get: Callable) -> List[list]:
    """[[maturity ISO, % a month], ...]: the peso fixed-rate Treasury bills (S...) and bonds (T...)."""
    d = get(BILLS_URL)
    out = []
    for r in d["letras"]:
        t, m = str(r.get("ticker") or ""), r.get("temPorcentaje")
        if re.match(r"^[ST]\d", t) and (r.get("monedaCupon") or "ARS") == "ARS" and m is not None \
                and TEM_RANGE[0] <= float(m) <= TEM_RANGE[1]:
            out.append([str(r["fechaVencimiento"])[:10], float(m)])
    if len(out) < 3:
        raise ValueError(f"only {len(out)} peso T-bill rates")
    return sorted(out)


def carry_month_pct(bills: List[list], t: datetime) -> float:
    """The peso rate (% a month) at T: the median of the three bills maturing nearest it."""
    d = t.date()
    near = sorted(bills, key=lambda r: abs((date.fromisoformat(r[0]) - d).days))[:3]
    return sorted(r[1] for r in near)[1]


# ------------------------------------------------------------------ the price
def strike_fair(spot: float, strike: float, n: float, months: float, vol_d: float, tem: float
                ) -> Tuple[float, int, int, float]:
    """(p 0-1, bid_max, ask_min, log sd) for "above strike" n sessions / `months` months out."""
    sd = math.sqrt(vol_d ** 2 * n + BASIS ** 2)
    p = _N((math.log(spot / strike) + CARRY_K * (tem - USD_MONTH_PCT) / 100 * months) / sd)
    return p, max(0, int(math.floor(100 * p - EDGE_C + 1e-9))), min(100, int(math.ceil(100 * p + EDGE_C - 1e-9))), sd


class CclWatch:
    """The sources' state. entry(now) = the series' snapshot entry (fx_event_fair's shape); strike(market,
    entry, now) = one market's. `state` = the last run's keep() (the status file's "ccl"), so a restart
    reads the two slow sources again only when due."""

    def __init__(self, get: Optional[Callable] = None, state: Optional[dict] = None):
        self._get = get or _get
        self.usdt: Optional[dict] = None             # {"mid", "ts"}
        self.anchor: Optional[dict] = None           # {"ccl", "ts", "usdt", "usdt2"}
        self.vol: Optional[dict] = None              # fetch_vol's + "at"
        self.bills: Optional[dict] = None            # {"rows", "at"}
        self.next: Dict[str, float] = {}
        self.why: Dict[str, str] = {}                # source -> its last failure
        self.hist: Deque[Tuple[float, float]] = deque()
        self.hold_until = 0.0
        try:
            for k in ("vol", "bills"):
                v = (state or {}).get(k)
                if v and v.get("at"):
                    setattr(self, k, dict(v))
                    self.next[k] = float(v["at"]) + SLOW_SECS
            if self.vol:
                float(self.vol["vol_d"])
            if self.bills:
                carry_month_pct(self.bills["rows"], datetime.now(timezone.utc))
        except (TypeError, ValueError, KeyError, AttributeError, IndexError):
            self.vol = self.bills = None
            self.next = {}

    def keep(self) -> dict:
        return {"vol": self.vol, "bills": self.bills, "anchor": self.anchor, "why": dict(self.why)}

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

    def _read(self, now_ts: float, now: datetime) -> None:
        def usdt():
            self.usdt = {"mid": fetch_usdt(self._get), "ts": now_ts}

        def ccl():
            r = fetch_ccl(self._get)
            if r["ts"] > now_ts + 300:
                raise ValueError("a CCL time in the future")
            if self.anchor and r["ts"] == self.anchor["ts"]:
                self.anchor = dict(self.anchor, ccl=r["ccl"], usdt2=r["usdt2"], at=now_ts)
            else:
                self.anchor = dict(r, usdt=fetch_usdt_at(self._get, r["ts"]), at=now_ts)

        def vol():
            self.vol = dict(fetch_vol(self._get, now_ts), at=now_ts)

        def bills():
            self.bills = {"rows": fetch_bills(self._get), "at": now_ts}

        self._try("usdt", now_ts, 0.0, 0.0, usdt)
        self._try("ccl", now_ts, ANCHOR_SECS_OPEN if in_session(now) else ANCHOR_SECS_SHUT, RETRY_SECS, ccl)
        self._try("vol", now_ts, SLOW_SECS, SLOW_RETRY_SECS, vol)
        self._try("bills", now_ts, SLOW_SECS, SLOW_RETRY_SECS, bills)

    def _err(self, now_ts: float, now: datetime) -> Optional[str]:
        u, a = self.usdt, self.anchor
        if not u:
            return f"no USDT/ARS read ({self.why.get('usdt', 'not read yet')})"
        if not a:
            return f"no CCL read ({self.why.get('ccl', 'not read yet')})"
        # it may miss ONE finished session (a short 12/24, a holiday CLOSED has not heard of): USDT/ARS
        # carries it; two and the source is stuck
        lc = last_close(last_close(now) - timedelta(seconds=1))
        if a["ts"] < lc.timestamp() - 1800:
            return (f"the CCL read is {datetime.fromtimestamp(a['ts'], timezone.utc):%m/%d %H:%MZ}'s, before the "
                    f"{lc:%m/%d %H:%MZ} close")
        b = math.log(a["ccl"] / a["usdt"])
        if abs(b) > BASIS_MAX:
            return f"the CCL sat {100 * b:+.1f}% from USDT/ARS at its own time (over {100 * BASIS_MAX:g}%)"
        if now_ts - a["at"] < 2 * ANCHOR_SECS_SHUT and now_ts - u["ts"] < 60 \
                and abs(math.log(a["usdt2"] / u["mid"])) > USDT_MAX_APART:
            return f"the two USDT/ARS reads are apart ({u['mid']:,.1f} / {a['usdt2']:,.1f})"
        for k, what in (("vol", "AL30 / AL30C history"), ("bills", "peso T-bill")):
            v = getattr(self, k)
            if not v or now_ts - float(v["at"]) > SLOW_MAX_AGE_D * 86400:
                return f"no {what} read ({self.why.get(k, 'too old')})"
        v = self.vol
        if v["last"] == datetime.fromtimestamp(a["ts"], ART).date().isoformat() and not in_session(now) \
                and abs(math.log(a["ccl"] / v["last_ccl"])) > USDT_MAX_APART:
            return f"the CCL read {a['ccl']:,.1f} is not its day's close {v['last_ccl']:,.1f}"
        return None

    def entry(self, now_ts: float) -> dict:
        now = datetime.fromtimestamp(now_ts, timezone.utc)
        self._read(now_ts, now)
        e = self._err(now_ts, now)
        spot = None
        if not e:
            spot = self.anchor["ccl"] * self.usdt["mid"] / self.anchor["usdt"]
            h = self.hist
            h.append((now_ts, spot))
            while now_ts - h[0][0] > JUMP_WINDOW_SECS:
                h.popleft()
            lo, hi = min(x for _t, x in h), max(x for _t, x in h)
            if max(spot / lo - 1, 1 - spot / hi) * 100 > JUMP_PCT:
                self.hold_until = now_ts + JUMP_HOLD_SECS
        u, a = self.usdt or {}, self.anchor or {}
        return {"kind": "ccl", "mid": u.get("mid"), "mid_ts": u.get("ts"), "ref": a.get("usdt"), "close": a.get("ccl"),
                "ccl_ts": a.get("ts"), "spot": round(spot, 3) if spot else None, "hold_until": self.hold_until or None,
                "vol_d": round(self.vol["vol_d"], 6) if self.vol else None, "err": e}

    def strike(self, market: dict, se: dict, now_ts: float) -> dict:
        """One market's snapshot row off the series entry `se`: priced, or {"series", "err"[, "cut",
        "risk"]}."""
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
        n = sessions(now, t)
        p, bmax, amin, sd = strike_fair(sp, k, n, (t - now).total_seconds() / 86400 / 30.4375, vol,
                                        carry_month_pct(self.bills["rows"], t))
        risk = {"p": round(p, 6), "sd": round(sd, 6), "sig_d": max(RISK_SIG_D, vol)}
        if open_hours(now, t) < CUTOFF_H:
            return {"series": s, "err": f"within {CUTOFF_H:g} h of its measurement (BYMA hours)", "cut": True, "risk": risk}
        return {"series": s, "strike": k, "close_ts": t.timestamp(), "t_days": round(n, 4), "p": round(p, 5),
                "margin": EDGE_C, "bid_max": bmax, "ask_min": amin, "spot": se["spot"], "spot_ts": se["mid_ts"],
                "hold_until": se.get("hold_until"), "risk": risk}


if __name__ == "__main__":                               # a dry read of the sources
    w = CclWatch()
    print(json.dumps(w.entry(time.time()), indent=1))
    print(json.dumps(dict(w.keep(), bills=(w.bills or {}).get("rows")), indent=1))
