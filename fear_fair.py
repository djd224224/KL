"""fear_fair.py -- the KXFEAR fair (Jack 2026-12-15: "Build v1", of the 12/15 study
"how to start quoting KXFEAR? can there be a fair value?").

THE MARKETS. One event per Friday (KXFEAR-26DEC18 = Dec 18), five markets: CNN's Fear &
Greed rating at the 4:00 PM ET print is Extreme Fear / Fear / Neutral / Greed / Extreme
Greed (custom_strike "Value"). All five close at the print (early close); Kalshi lists
close and expiration SEVEN DAYS LATER (DEC18 -> 12/25), so a cutoff must come from the
print date, never the close. Weekly programs since 10/26 ($50 a market a week on the
listed weeks, $160 a market for the newest week's first ~4.5 days).

THE SOURCE. CNN's own JSON, the page Kalshi settles on:
production.dataviz.cnn.io/index/fearandgreed/graphdata/<YYYY-MM-DD> (history from that
day; it wants a browser User-Agent). The score is the mean of seven input scores
(checked 12/15: 23.94 = the mean of the seven). Daily history goes back to 2020-07-15
(2020-01-01 answers 500). A read of the last few days is ~3 KB; we read it every
CNN_REFRESH_SECS.
  Bucket edges from CNN's own labels, 2022-06..2026-12: < 25 / 25-45 / 45-55 / 55-75 /
  >= 75 (Extreme Fear max 24.77, Fear 25.09-44.86, Neutral 45.01-54.97, Greed
  55.03-74.66, Extreme Greed from 75.09).

THE MODEL (level analog, leave-one-year-out on the 2020-07..2026-12 daily closes, scored
on the five buckets at 5 / 8 / 12 / 17 trading days):
  the print's value ~ Normal(center + m, sqrt(v + PRINT_SD^2)), where (m, v) are the
  mean and variance of the h-day change over every past day, each weighted
  exp(-((its level - center) / BANDWIDTH)^2 / 2). Brier (5 buckets) at h = 5 / 8 / 12 / 17:
      driftless normal      0.5773 0.6563 0.7234 0.7857
      OU (mu 46, phi .957)  0.5637 0.6316 0.6908 0.7359
      level analog, bw 10   0.5608 0.6259 0.6852 0.7289  (THIS module's moments/bucket_probs;
                            0.5620 0.6266 0.6851 0.7286 with PRINT_SD 3; bw 6 and 18 worse)
  Low levels revert: from under 30 the index rose +4.5 points over 4 days and +11.6 over
  11 (2022-06..2026-12). The model is fitted on CNN's DAILY CLOSES; Kalshi settles on
  the 4:00 PM reading, which is NOT the close -- 3 of the 9 settled weeks were Extreme Fear
  at 4pm while the close was Fear (10/30 26.3, 11/27 29.5, 12/11 27.8). Several inputs
  update after 4pm (12/14 stamps: put/call 16:25, momentum 16:53, strength + breadth
  18:59, junk bonds 20:00 ET). PRINT_SD is a GUESS for that gap (MODELLED, not measured);
  the recorder below measures it (CNN's "previous_close" may be the 4pm reading: logged).
  CENTER = CNN's latest score + BETA x the S&P perp's move since CNN's own S&P read (its
  market_momentum timestamp): BETA = 2.6 index points per 1% (daily index change on the
  S&P's log return, 2022-06..2026-12, VIX change controlled; r 0.61, R^2 0.38 -- most of a
  day's move is NOT the S&P). The perp is Hyperliquid trade.xyz xyz:SP500 (the index touch
  fair's feed).
  h = NYSE trading days after today up to the print day, plus the share of today's session
  still to come (1 before 09:30 ET, 0 from 16:00).

STAND ASIDE (each market's "why", or the read's "hold"; the bot's gate fails closed):
  - the settling week: a print less than CUTOFF_DAYS away (5 d, Jack 2026-12-15: "Yes, move
    to 5", was 7: never a trading day of the print's own week -- a Friday print's quoting
    ends the Sunday before at 16:00 ET, a Thursday print's the Saturday -- while the Friday
    and the weekend before stay in; the print's week joins once the recorder has measured
    the 4pm gap);
  - CNN read older than CNN_MAX_AGE_S, a perp read older than PERP_MAX_AGE_S, no perp price
    at CNN's S&P read;
  - the S&P perp PERP_HOLD_PCT or more from where CNN last read the S&P (the score is behind);
  - the perp's jump hold: JUMP_PCT inside JUMP_WINDOW_SECS -> JUMP_HOLD_SECS out;
  - hold_reason(): on NYSE trading days 08:25-08:40 (data) and 09:25-09:40 ET (the open),
    the close through CNN's evening input updates (15:55-20:15 ET; 12:55 on an early close),
    FOMC days 13:55-15:00;
  - a market whose ticker date and rules date disagree, or whose bucket it cannot read.
Every open market is still priced (the settling week too), so the fair scorecard
(imm_fair_marks reads markets -> ticker -> "p") scores the model at every horizon.

THE RECORDER. Each CNN read that changed anything (or every RECORD_HEARTBEAT_SECS) appends
one line to <record_dir>/fear_<UTC date>.jsonl: the score, rating, CNN's timestamp and
previous_close, each input's score and timestamp, and the perp. At most a few hundred KB
a day (~700 bytes a line); kept on purpose, nothing prunes it (the 4pm-vs-close gap and
the intraday update schedule are measured from it).

Off: IMM_FEAR_FAMILY=0 (the bot's family switch; the recorder has IMM_FEAR_RECORD).
"""
from __future__ import annotations

import json
import math
import os
import re
import time
import urllib.request
from collections import deque
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Callable, Deque, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from replace_retry import replace_retry

import index_touch_fair as itf

ET = ZoneInfo("America/New_York")
SERIES = "KXFEAR"
CNN_URL = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata/{start}"
CNN_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
HIST_START = "2020-07-15"
PERP_COIN = "xyz:SP500"


def _envf(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


EDGES = (25.0, 45.0, 55.0, 75.0)
BUCKETS = ("Extreme Fear", "Fear", "Neutral", "Greed", "Extreme Greed")
BUCKET_OF_VALUE = {b.lower(): i for i, b in enumerate(BUCKETS)}
BUCKET_OF_SUFFIX = {"XFEAR": 0, "FEAR": 1, "NEUT": 2, "GREE": 3, "XGREE": 4}
BANDWIDTH = _envf("IMM_FEAR_BANDWIDTH", 10.0)
PRINT_SD = _envf("IMM_FEAR_PRINT_SD", 3.0)        # MODELLED: the 4pm reading vs the close
BETA = _envf("IMM_FEAR_BETA", 2.6)                # index points per 1% S&P
CUTOFF_DAYS = _envf("IMM_FEAR_CUTOFF_DAYS", 5.0)   # incentive_mm.FEAR_CUTOFF_DAYS: same var, same default
MAX_H = 60.0                                       # trading days; beyond, the h=60 moments
PERP_HOLD_PCT = _envf("IMM_FEAR_PERP_HOLD_PCT", 1.0)
JUMP_PCT = _envf("IMM_FEAR_JUMP_PCT", 0.35)
JUMP_WINDOW_SECS = 300
JUMP_HOLD_SECS = 300
CNN_REFRESH_SECS = 60
CNN_MAX_AGE_S = 300
PERP_MAX_AGE_S = 120
HIST_REFRESH_SECS = 6 * 3600
HIST_RETRY_SECS = 600
META_REFRESH_SECS = 600
CANDLE_REFRESH_SECS = 900
CANDLE_DAYS = 7.0
RECORD_HEARTBEAT_SECS = 900
# weekday windows, ET, on NYSE trading days (start, end, why)
DAY_WINDOWS = ((dtime(8, 25), dtime(8, 40), "the 08:30 data window"),
               (dtime(9, 25), dtime(9, 40), "the open"))
EVENING = (dtime(15, 55), dtime(20, 15))
EVENING_EARLY = (dtime(12, 55), dtime(20, 15))
EVENING_WHY = ("the close and CNN's evening input updates (put/call ~16:25, momentum ~16:53, "
               "strength + breadth ~18:59, junk bonds ~20:00 ET)")
FOMC_WINDOW = (dtime(13, 55), dtime(15, 0))

_TICKER_DATE_RE = re.compile(r"-(\d{2})([A-Z]{3})(\d{2})$")
_RULES_RE = re.compile(r"at (\d{1,2}):(\d{2}) ?(AM|PM) ET on ([A-Z][a-z]{2})[a-z]* (\d{1,2}), (\d{4})")
_MON = {m: i + 1 for i, m in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL",
                                        "AUG", "SEP", "OCT", "NOV", "DEC"))}


# ---------------------------------------------------------------------------
# the model
# ---------------------------------------------------------------------------

def bucket(y: float) -> int:
    for i, e in enumerate(EDGES):
        if y < e:
            return i
    return 4


def _phi(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def bucket_probs(mu: float, sd: float) -> List[float]:
    """P(each bucket) for a Normal(mu, sd) reading (the tails take everything past 0 / 100)."""
    sd = max(sd, 1e-6)
    cdf = [0.0] + [_phi((e - mu) / sd) for e in EDGES] + [1.0]
    return [max(0.0, cdf[i + 1] - cdf[i]) for i in range(5)]


def parse_history(d: dict, today: Optional[date] = None) -> List[Tuple[date, float]]:
    """[(trading date, CNN's final score)] from a graphdata body: the points stamped 00:00
    UTC (a day's own final value; the in-progress day, `today` ET or later, left out)."""
    out: Dict[date, float] = {}
    for r in ((d or {}).get("fear_and_greed_historical") or {}).get("data") or []:
        try:
            t = datetime.fromtimestamp(float(r["x"]) / 1000.0, timezone.utc)
            y = float(r["y"])
        except (KeyError, TypeError, ValueError):
            continue
        if (t.hour, t.minute, t.second) != (0, 0, 0) or t.weekday() >= 5:
            continue
        if today is not None and t.date() >= today:
            continue
        if 0.0 <= y <= 100.0:
            out[t.date()] = y
    return sorted(out.items())


def _moments_int(ys: List[float], y0: float, h: int, bw: float) -> Tuple[float, float]:
    """Kernel-weighted (mean, variance) of the h-day change, days weighted by level."""
    if h <= 0:
        return 0.0, 0.0
    sw = swc = swcc = 0.0
    for i in range(len(ys) - h):
        k = math.exp(-0.5 * ((ys[i] - y0) / bw) ** 2)
        if k < 1e-4:
            continue
        c = ys[i + h] - ys[i]
        sw += k
        swc += k * c
        swcc += k * c * c
    if sw <= 0.0:
        raise ValueError(f"no history near {y0:.1f}")
    m = swc / sw
    return m, max(0.0, swcc / sw - m * m)


def moments(ys: List[float], y0: float, h: float, bw: float = BANDWIDTH) -> Tuple[float, float]:
    """(mean, variance) of the change over h trading days (h fractional: linear between
    the whole days on each side, 0 at h = 0)."""
    h = max(0.0, min(MAX_H, h))
    lo = int(math.floor(h))
    m0, v0 = _moments_int(ys, y0, lo, bw)
    if h == lo:
        return m0, v0
    m1, v1 = _moments_int(ys, y0, lo + 1, bw)
    f = h - lo
    return m0 + f * (m1 - m0), v0 + f * (v1 - v0)


def trading_days_to(now: datetime, print_day: date) -> float:
    """h: NYSE trading days after today (ET) through the print day, plus the share of
    today's session still ahead (1 before 09:30, 0 from the close)."""
    e = now.astimezone(ET)
    today = e.date()
    n = 0
    d = today + timedelta(days=1)
    while d <= print_day:
        if itf.trading_day(d):
            n += 1
        d += timedelta(days=1)
    f = 0.0
    if itf.trading_day(today) and today <= print_day:
        o, c = itf.session_bounds(today)
        u = now.astimezone(timezone.utc)
        if u < o:
            f = 1.0
        elif u < c:
            f = (c - u).total_seconds() / (c - o).total_seconds()
    return n + f


def hold_reason(now: datetime) -> Optional[str]:
    """A time window to stand aside in (NYSE trading days only), else None."""
    e = now.astimezone(ET)
    d = e.date()
    if not itf.trading_day(d):
        return None
    t = e.time()
    for a, b, why in DAY_WINDOWS:
        if a <= t < b:
            return f"{why} ({a:%H:%M}-{b:%H:%M} ET)"
    a, b = EVENING_EARLY if d in itf.NYSE_EARLY_CLOSES else EVENING
    if a <= t < b:
        return f"{EVENING_WHY} ({a:%H:%M}-{b:%H:%M} ET)"
    if d in itf.FOMC_DAYS and FOMC_WINDOW[0] <= t < FOMC_WINDOW[1]:
        return f"FOMC ({FOMC_WINDOW[0]:%H:%M}-{FOMC_WINDOW[1]:%H:%M} ET)"
    return None


# ---------------------------------------------------------------------------
# the markets
# ---------------------------------------------------------------------------

def ticker_print_day(event_ticker: str) -> Optional[date]:
    """KXFEAR-26DEC18 -> 2026-12-18 (YYMONDD)."""
    m = _TICKER_DATE_RE.search(event_ticker or "")
    if not m or m.group(2) not in _MON:
        return None
    try:
        return date(2000 + int(m.group(1)), _MON[m.group(2)], int(m.group(3)))
    except ValueError:
        return None


def rules_print(rules: str) -> Optional[datetime]:
    """The print time the rules name ("If the value at 4:00 PM ET on Jan 8, 2027 ..."), ET."""
    m = _RULES_RE.search(rules or "")
    if not m:
        return None
    hh, mm, ap, mon, dd, yy = m.groups()
    h = int(hh) % 12 + (12 if ap == "PM" else 0)
    try:
        return datetime(int(yy), _MON[mon.upper()[:3]], int(dd), h, int(mm), tzinfo=ET)
    except (KeyError, ValueError):
        return None


def market_spec(m: dict) -> dict:
    """{ticker, event, bucket, print_ts} or {ticker, event, err}."""
    t = str(m.get("ticker") or "")
    ev = str(m.get("event_ticker") or t.rsplit("-", 1)[0])
    out = {"ticker": t, "event": ev}
    val = str(((m.get("custom_strike") or {}).get("Value")) or "").strip().lower()
    b = BUCKET_OF_VALUE.get(val)
    if b is None:
        b = BUCKET_OF_SUFFIX.get(t.rsplit("-", 1)[-1])
    if b is None:
        out["err"] = f"bucket unread ({val or t})"
        return out
    td = ticker_print_day(ev)
    rp = rules_print(str(m.get("rules_primary") or ""))
    if td is None:
        out["err"] = "no date in the ticker"
        return out
    if rp is None:
        rp = datetime.combine(td, dtime(16, 0), ET)
    elif rp.date() != td:
        out["err"] = f"ticker date {td} vs rules {rp.date()}"
        return out
    out.update(bucket=b, print_ts=rp.timestamp(), print_et=rp.isoformat())
    return out


# ---------------------------------------------------------------------------
# reads
# ---------------------------------------------------------------------------

def _cnn_get(start: str, timeout: float = 15.0) -> dict:
    req = urllib.request.Request(CNN_URL.format(start=start), headers={
        "User-Agent": CNN_UA, "Accept": "application/json", "Referer": "https://www.cnn.com/"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _iso_ts(v) -> Optional[float]:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) / (1000.0 if v > 1e11 else 1.0)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def parse_now(d: dict) -> dict:
    """The live read: score, rating, CNN's timestamp, previous_close, and each input's
    (score, timestamp)."""
    fg = (d or {}).get("fear_and_greed") or {}
    score = float(fg["score"])
    comp = {}
    for k, v in (d or {}).items():
        if k in ("fear_and_greed", "fear_and_greed_historical") or not isinstance(v, dict):
            continue
        try:
            comp[k] = [float(v["score"]), _iso_ts(v.get("timestamp"))]
        except (KeyError, TypeError, ValueError):
            continue
    return {"score": score, "rating": fg.get("rating"), "cnn_ts": _iso_ts(fg.get("timestamp")),
            "previous_close": fg.get("previous_close"), "comp": comp,
            "sp_ts": (comp.get("market_momentum_sp500") or [None, None])[1]}


class FearWatch:
    """The fair's state. refresh() every ~30 s: Kalshi's open KXFEAR markets every
    META_REFRESH_SECS, CNN's history every HIST_REFRESH_SECS, CNN's live read every
    CNN_REFRESH_SECS, the perp every refresh, the perp's 15m candles every
    CANDLE_REFRESH_SECS. `snap` is what the bot's gate reads (and the status file):
      {"checked_ts", "generated_at", "cnn": {...}, "perp": {...}, "hold", "hold_until",
       "markets": {ticker: {event, bucket, print_et, p, h, center, sd, why} or {event, err}},
       "model": {...}, "errors"}"""

    def __init__(self, get_json: Optional[Callable[[str, dict], dict]],
                 cnn_get: Optional[Callable[[str], dict]] = None,
                 post: Optional[Callable] = None,
                 record_dir: Optional[str] = None,
                 clock: Callable[[], float] = time.time):
        self.get_json = get_json
        self.cnn_get = cnn_get or _cnn_get
        self.post = post or itf._post
        self.record_dir = record_dir
        self.clock = clock
        self.meta_at = self.hist_at = self.cnn_at = self.candle_at = 0.0
        self.hist_try_at = 0.0
        self.specs: List[dict] = []
        self.ys: List[float] = []
        self.hist_span: Tuple[Optional[str], Optional[str]] = (None, None)
        self.cnn: Optional[dict] = None
        self.cnn_ok_at = 0.0
        self.perp: Optional[float] = None
        self.perp_at = 0.0
        self.candles: List[Tuple[float, float]] = []      # (start ts, close)
        self.ring: Deque[Tuple[float, float]] = deque()
        self.hold_until = 0.0
        self.rec_key = None
        self.rec_at = 0.0
        self.snap: Optional[dict] = None

    def _get(self):
        if self.get_json is not None:
            return self.get_json
        from kalshi_reads import kalshi_get
        return kalshi_get

    # -- reads -------------------------------------------------------------
    def _list_markets(self) -> List[dict]:
        get = self._get()
        out: List[dict] = []
        cursor = None
        for _ in range(10):
            params = {"series_ticker": SERIES, "status": "open", "limit": 1000}
            if cursor:
                params["cursor"] = cursor
            body = get("/markets", params) or {}
            out += [m for m in body.get("markets") or [] if isinstance(m, dict)]
            cursor = body.get("cursor")
            if not cursor:
                break
        return out

    def _ref_price(self, ts: Optional[float]) -> Optional[float]:
        """The perp's 15m close of the candle holding `ts` (the last one starting at or
        before it), None if the candles don't reach back that far."""
        if ts is None or not self.candles or ts < self.candles[0][0]:
            return None
        px = None
        for t0, c in self.candles:
            if t0 <= ts:
                px = c
            else:
                break
        return px

    def _record(self, now: float) -> None:
        if not self.record_dir or self.cnn is None:
            return
        c = self.cnn
        key = (c["score"], c.get("cnn_ts"), c.get("previous_close"),
               tuple(sorted((k, tuple(v)) for k, v in c["comp"].items())))
        if key == self.rec_key and now - self.rec_at < RECORD_HEARTBEAT_SECS:
            return
        row = {"ts": round(now, 1), "score": c["score"], "rating": c.get("rating"),
               "cnn_ts": c.get("cnn_ts"), "previous_close": c.get("previous_close"),
               "comp": c["comp"], "perp": self.perp, "changed": key != self.rec_key}
        os.makedirs(self.record_dir, exist_ok=True)
        day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
        with open(os.path.join(self.record_dir, f"fear_{day}.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")
        self.rec_key, self.rec_at = key, now

    def refresh(self) -> dict:
        now = self.clock()
        now_dt = datetime.fromtimestamp(now, timezone.utc)
        errors: List[str] = []
        if now - self.meta_at >= META_REFRESH_SECS or not self.specs:
            try:
                self.specs = [market_spec(m) for m in self._list_markets()]
                self.meta_at = now
            except Exception as e:  # noqa: BLE001 -- keep the last list
                errors.append(f"markets: {type(e).__name__}: {str(e)[:100]}")
        if (now - self.hist_at >= HIST_REFRESH_SECS or not self.ys) \
                and now - self.hist_try_at >= (HIST_RETRY_SECS if self.ys else 60):
            self.hist_try_at = now
            try:
                rows = parse_history(self.cnn_get(HIST_START), today=now_dt.astimezone(ET).date())
                if len(rows) < 250:
                    raise ValueError(f"only {len(rows)} days of history")
                self.ys = [y for _d, y in rows]
                self.hist_span = (rows[0][0].isoformat(), rows[-1][0].isoformat())
                self.hist_at = now
            except Exception as e:  # noqa: BLE001 -- keep the last history
                errors.append(f"history: {type(e).__name__}: {str(e)[:100]}")
        if now - self.cnn_at >= CNN_REFRESH_SECS:
            self.cnn_at = now
            try:
                start = (now_dt.astimezone(ET).date() - timedelta(days=7)).isoformat()
                self.cnn = parse_now(self.cnn_get(start))
                self.cnn_ok_at = now
            except Exception as e:  # noqa: BLE001 -- the age check fails it closed
                errors.append(f"cnn: {type(e).__name__}: {str(e)[:100]}")
        try:
            px = itf.fetch_mids(self.post).get("SP500")
            if px:
                self.perp, self.perp_at = float(px), now
                self.ring.append((now, float(px)))
        except Exception as e:  # noqa: BLE001
            errors.append(f"perp: {type(e).__name__}: {str(e)[:100]}")
        while self.ring and now - self.ring[0][0] > JUMP_WINDOW_SECS:
            self.ring.popleft()
        if self.ring and self.perp:
            worst = max(abs(math.log(self.perp / p)) for _t, p in self.ring) * 100.0
            if worst >= JUMP_PCT:
                self.hold_until = max(self.hold_until, now + JUMP_HOLD_SECS)
        if now - self.candle_at >= CANDLE_REFRESH_SECS or not self.candles:
            try:
                rows = itf.fetch_candles(PERP_COIN, "15m", CANDLE_DAYS, self.post, now)
                cs = sorted((int(r["t"]) / 1000.0, float(r["c"])) for r in rows)
                if cs:
                    self.candles, self.candle_at = cs, now
            except Exception as e:  # noqa: BLE001
                errors.append(f"candles: {type(e).__name__}: {str(e)[:100]}")
        try:
            self._record(now)
        except Exception as e:  # noqa: BLE001 -- observability only
            errors.append(f"record: {type(e).__name__}: {str(e)[:100]}")

        # the read-wide state: the CNN score, the perp's move since CNN's S&P read, holds
        hold = kind = ""
        cnn = self.cnn
        move = ref = None
        if cnn is None or now - self.cnn_ok_at > CNN_MAX_AGE_S:
            hold, kind = (f"no CNN read for {now - self.cnn_ok_at:.0f}s" if cnn is not None
                          else "no CNN read yet"), "cnn"
        elif self.perp is None or now - self.perp_at > PERP_MAX_AGE_S:
            hold, kind = "S&P perp read stale", "perp_stale"
        else:
            ref = self._ref_price(cnn.get("sp_ts"))
            if ref is None:
                hold, kind = "no perp price at CNN's S&P read", "no_ref"
            else:
                move = math.log(self.perp / ref) * 100.0
                if abs(move) >= PERP_HOLD_PCT:
                    hold, kind = (f"S&P perp {move:+.2f}% since CNN's S&P read "
                                  f"(hold at {PERP_HOLD_PCT:g}%)"), "perp_move"
        if not hold and self.hold_until > now:
            hold, kind = f"S&P perp jump hold ({(self.hold_until - now) / 60:.0f}m left)", "jump"
        if not hold and not self.ys:
            hold, kind = "no CNN history", "history"
        center = None
        if cnn is not None:
            center = cnn["score"] + BETA * (move or 0.0)
        markets: Dict[str, dict] = {}
        gen = now_dt.isoformat()
        for s in self.specs:
            t = s["ticker"]
            if s.get("err"):
                markets[t] = {"event": s["event"], "err": s["err"]}
                continue
            e = {"event": s["event"], "bucket": BUCKETS[s["bucket"]], "print_et": s["print_et"],
                 "cutoff_ts": s["print_ts"] - CUTOFF_DAYS * 86400.0, "why": ""}
            if s["print_ts"] <= now:
                e["err"] = "printed"
                markets[t] = e
                continue
            if center is None or not self.ys:
                e["err"] = "no CNN read" if center is None else "no CNN history"
                markets[t] = e
                continue
            try:
                pday = datetime.fromtimestamp(s["print_ts"], ET).date()
                h = trading_days_to(now_dt, pday)
                m, v = moments(self.ys, center, h)
                sd = math.sqrt(v + PRINT_SD ** 2)
                p = bucket_probs(center + m, sd)[s["bucket"]]
            except Exception as ex:  # noqa: BLE001
                e["err"] = f"model: {type(ex).__name__}: {str(ex)[:80]}"
                markets[t] = e
                continue
            e.update(p=round(p, 5), fetched_at=gen, h=round(h, 3), center=round(center, 2),
                     mean=round(center + m, 2), sd=round(sd, 2))
            if now >= e["cutoff_ts"]:
                e["why"] = (f"the settling week: out from "
                            f"{datetime.fromtimestamp(e['cutoff_ts'], ET):%a %m-%d %H:%M} ET "
                            f"({CUTOFF_DAYS:g} d before the print)")
            markets[t] = e
        self.snap = {
            "checked_ts": now, "generated_at": gen, "hold": hold, "hold_kind": kind,
            "hold_until": self.hold_until if self.hold_until > now else None,
            "cnn": None if cnn is None else {
                "score": cnn["score"], "rating": cnn.get("rating"), "cnn_ts": cnn.get("cnn_ts"),
                "sp_ts": cnn.get("sp_ts"), "previous_close": cnn.get("previous_close"),
                "read_age_s": round(now - self.cnn_ok_at, 1)},
            "perp": {"px": self.perp, "age_s": round(now - self.perp_at, 1) if self.perp_at else None,
                     "ref": ref, "move_pct": None if move is None else round(move, 3)},
            "markets": markets,
            "model": {"bandwidth": BANDWIDTH, "print_sd": PRINT_SD, "beta": BETA,
                      "cutoff_days": CUTOFF_DAYS, "perp_hold_pct": PERP_HOLD_PCT,
                      "jump_pct": JUMP_PCT, "hist_days": len(self.ys),
                      "hist_first": self.hist_span[0], "hist_last": self.hist_span[1]},
            "errors": errors,
        }
        return self.snap


def write_status(path: str, snap: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(snap, f, indent=1, sort_keys=True, default=str)
    replace_retry(tmp, path)


if __name__ == "__main__":                               # a dry read, no orders
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    from kalshi_reads import kalshi_get
    w = FearWatch(lambda p, q: kalshi_get(p, q))
    snap = w.refresh()
    print("hold:", snap["hold"] or "-", "| cnn:", snap["cnn"], "| perp:", snap["perp"])
    print("model:", snap["model"], "| errors:", snap["errors"])
    for t, e in sorted(snap["markets"].items()):
        if "p" in e:
            print(f"{t:24s} p {100 * e['p']:5.1f}  h {e['h']:5.2f}  mean {e['mean']:5.1f} "
                  f"sd {e['sd']:5.2f}  {e['why'] or ''}")
        else:
            print(t, e)
