#!/usr/bin/env python3
"""What drove the weather bot's P&L: the analysis behind the "What happened"
lines, the week-by-week table and the forecast / fill columns of the morning
weather email (send_weather_pnl_email.py).

Jack 2026-12-01, on "Weather P&L Nov 30: $142.41 | 30d -$491.12": "email
should summarize what happened the past day/week/month that drove the
performance e.g. any specific region missed? did overall actuals come in high
or low vs forecast? are we getting filled more expensively or cheaper? is any
city doing poorly and should be adjusted? anything in our trading strategy
need to be adjusted?"

One answer per question, for yesterday, the last 7 and the last 30 market
days:

- Region: P&L and markets won by region, with how far the highs there came in
  from the forecast.
- Actual vs forecast: actual high (the CLI reading) minus the forecast the
  bot's morning run used, over all 24 cities, not only the ones traded. The
  forecast is the vendor average (forecast_avg: NWS / AccuWeather / Weather
  Underground) before the bot's own 14-day bias correction; the correction is
  replayed here from the bot's rule (compute_rolling_bias in
  high_temp_trading.py, its constants copied below) to show what is left
  after it.
- Fill prices: the average NO price paid, and the markout -- the NO mid in the
  order book an hour after each fill (KXHIGH_orderbook_log, polled every 15
  minutes) minus the price paid. Negative = the market moved against us.
- Which bands fill: how often the bands we filled on settled YES (against our
  NO), against the break-even (100 - the price paid) and against the model's
  P(YES) for them; and how often the bands we bid on that never filled
  settled YES. The gap between the two is adverse selection.
- Cities: every city's 30-day P&L tested day by day (t over the days it
  traded), with Benjamini-Hochberg at 10% across the cities. A city is named
  only when it passes -- single-window city cuts have flipped twice before
  (Aug and Sep 2026 analyses).
- Strategy: the same test on the ways the book splits -- when the order was
  placed and filled, the price paid, the hour the fill came in (ET) and the
  order's rain flag (is_wet, what the rain-day sizing keys on; Jack
  2026-12-03: "add by-hour cuts and rain/dry cuts since those are
  relevant"). A bucket that passes is a candidate to change, to be replayed
  before the bot is changed.

Every P&L figure is the email's own: the bot's fills valued by
high_temp_digest_pnl.build()'s settlement result, so the section's totals tie
to the email's tables to the cent.

No I/O in analyze(); fetch_inputs() does the reads, through
the query function the email passes in. For the newest market days, which
BigQuery's evening load (GitHub Actions) may not have reached by the morning,
the email passes the CLI highs and fills it read from Kalshi: the highs as
extra_actuals, the fills' ids as api_fill_ids (their markouts are read from
KXHIGH_orderbook_log by ticker, which the live logger writes).
"""
import datetime as dt
import math
import re
import statistics as st
from collections import defaultdict
from typing import Callable, Dict, Iterable, List, Optional, Tuple

import high_temp_digest_pnl as hp

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - tzdata missing
    import pytz
    ET = pytz.timezone("America/New_York")

WINDOWS = (1, 7, 30)
TREND_BLOCKS = 4                 # 4 x 7 market days ending yesterday
MORNING_RUN_BEFORE_CT = 10       # the morning slot runs 05:02 / 07:02 CT
DAYOF_SPLIT_ET = 10              # fills before / after 10:00 ET on the day
T_FLAG = 2.0                     # |t| shown as "leaning" below the FDR bar
FDR_Q = 0.10                     # Benjamini-Hochberg across cities / buckets
MIN_TEST_DAYS = 8                # days with fills before a city or bucket is tested
PRICE_BANDS = ((0, 40, "under 40c"), (40, 50, "40-49c"), (50, 60, "50-59c"), (60, 101, "60c and up"))

# high_temp_trading.py's bias correction (BIAS_* env defaults), replayed:
# per city mean(actual - earliest-run forecast) over the 15 days before the
# run, shrunk toward the all-city mean with n / (n + 10), the all-city mean
# for a city with under 5 days, clipped to +/-2F.
BIAS_LOOKBACK_DAYS = 14
BIAS_MIN_SAMPLE = 5
BIAS_SHRINKAGE_N = 10
BIAS_MAX_CORRECTION_F = 2.0

REGIONS = {
    "Northeast": ("NY", "TEWR", "TTTN", "PHIL", "TBOS", "TDC"),
    "Southeast": ("TATL", "MIA", "TNOLA"),
    "Midwest": ("CHI", "TMIN", "TSDF"),
    "Texas/Plains": ("AUS", "TDAL", "THOU", "TSATX", "TOKC"),
    "Mountain/Desert": ("DEN", "TPHX", "TLV"),
    "West Coast": ("LAX", "TSAN", "TSFO", "TSEA"),
}
REGION_OF = {c: r for r, cs in REGIONS.items() for c in cs}


def region_of(abv: str) -> str:
    return REGION_OF.get(abv, "Other")


# ------------------------------------------------------------- small helpers

def money(v: float, sign: bool = False) -> str:
    s = f"${abs(v):,.2f}"
    if round(v, 2) < 0:
        return "-" + s
    return ("+" + s) if sign and round(v, 2) > 0 else s


def deg(v: Optional[float]) -> str:
    return "-" if v is None else f"{round(v, 1) + 0.0:+.1f}°F"     # + 0.0: no "-0.0"


def pct(v: Optional[float]) -> str:
    return "-" if v is None else f"{v * 100:.0f}%"


def cents(v: Optional[float], sign: bool = False) -> str:
    if v is None:
        return "-"
    v = round(v, 1) + 0.0                                          # no "-0.0"
    return f"{v:+.1f}¢" if sign else f"{v:.1f}¢"


def ticker_day(ticker: str) -> Optional[dt.date]:
    """'KXHIGHNY-26NOV29-B55.5' -> 2026-11-29."""
    try:
        code = ticker.split("-")[1]
        return dt.date(2000 + int(code[:2]), hp.MONTHS.index(code[2:5]) + 1, int(code[5:7]))
    except (IndexError, ValueError):
        return None


def to_et(ts) -> Optional[dt.datetime]:
    if ts is None:
        return None
    if isinstance(ts, str):
        ts = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=dt.timezone.utc)
    return ts.astimezone(ET)


def naive_ct(run_date) -> dt.datetime:
    """KXHIGH_market_snapshot.run_date holds Central time typed as UTC: read it
    as naive CT (an hour of 5 is the 05:02 CT run)."""
    if isinstance(run_date, str):
        run_date = dt.datetime.fromisoformat(run_date.replace("Z", "+00:00"))
    return run_date.replace(tzinfo=None)


def t_stat(xs: List[float]) -> Optional[float]:
    if len(xs) < 2:
        return None
    sd = st.stdev(xs)
    if sd == 0:
        return None
    return st.mean(xs) / (sd / math.sqrt(len(xs)))


def p_two_sided(t: float, n: int) -> float:
    try:
        from scipy.stats import t as student
        return float(2 * student.sf(abs(t), n - 1))
    except Exception:  # pragma: no cover - scipy missing: normal approximation
        return math.erfc(abs(t) / math.sqrt(2))


def bh_pass(pvals: Dict[str, float], q: float = FDR_Q) -> set:
    """Benjamini-Hochberg: the keys whose p-values pass at false-discovery rate q."""
    ranked = sorted(pvals.items(), key=lambda kv: kv[1])
    m, k = len(ranked), 0
    for i, (_, p) in enumerate(ranked, 1):
        if p <= i / m * q:
            k = i
    return {key for key, _ in ranked[:k]}


# ------------------------------------------------------------- per-fill rows

def bot_fills(days: List[dt.date], fills: Dict[dt.date, List[dict]], built: Dict[dt.date, dict],
              imm_ids: Dict[dt.date, set], orders: Dict[str, dict],
              markout: Dict[str, float]) -> List[dict]:
    """The bot's fills on settled markets, each valued as build() values it
    (so the sums tie to the email), with its order's model fields and its
    markout."""
    rows = []
    for d in days:
        s = built.get(d)
        if not s:
            continue
        payout = {m["ticker"]: m["yes_payout"] for m in s["markets"]
                  if m["owner"] == "bot" and m["status"] == "settled" and m["yes_payout"] is not None}
        seen = set()
        for f in sorted(fills.get(d, []), key=lambda f: (f["market_ticker"], str(f.get("fill_ts") or ""))):
            if f["fill_id"] in seen:
                continue
            seen.add(f["fill_id"])
            t = f["market_ticker"]
            if hp.owner_of(f, imm_ids.get(d, set())) != "bot" or t not in payout:
                continue
            n = float(f["filled_count"])
            side, action = f["side"], f.get("action", "buy")
            yes_px, no_px = float(f["raw_yes_price_dollars"]), float(f["raw_no_price_dollars"])
            pnl, cost = hp.fill_value(side, action, n, yes_px, no_px,
                                      float(f.get("fee_cost_dollars") or 0), payout[t])
            px = (no_px if side == "no" else yes_px) * 100
            sgn = 1.0 if action == "buy" else -1.0
            # how much of this fill's side lost at settlement (1 = all of it)
            side_pays = payout[t] if side == "yes" else 1.0 - payout[t]
            o = orders.get(str(f.get("client_order_id") or ""), {})
            yp = o.get("yes_prob")
            mid = markout.get(f["fill_id"])
            mo = None
            if mid is not None:
                mo = sgn * ((mid if side == "no" else 100.0 - mid) - px)
            et = to_et(f.get("fill_ts"))
            rows.append({
                "day": d, "ticker": t, "city_abv": hp.parse_ticker(t)[0], "n": n, "cost": cost,
                "pnl": pnl, "px": px, "lost_share": 1.0 - side_pays,
                "model_lose": (None if yp is None else (float(yp) if side == "no" else 1.0 - float(yp))),
                "forecast": o.get("forecast_avg"), "slot": o.get("run_slot") or "unknown",
                "wet": o.get("is_wet"), "fill_et": et, "markout": mo})
    return rows


def when_bucket(r: dict) -> str:
    """The order's run slot and when it filled: 'morning order, filled
    day-of before 10 ET'."""
    et = r["fill_et"]
    if et is None:
        when = "time unknown"
    elif et.date() < r["day"]:
        when = "filled the day before"
    elif et.hour < DAYOF_SPLIT_ET:
        when = f"filled day-of before {DAYOF_SPLIT_ET} ET"
    else:
        when = f"filled day-of {DAYOF_SPLIT_ET} ET or later"
    return f"{r['slot']} order, {when}"


# the hour a fill came in (ET): the morning runs fire 05:02 / 07:02 ET in
# winter (10:02 / 12:02 UTC), the day-of cutoffs are 09:05 ET (East +
# Louisville) / 10:05 ET (the rest) in winter, 14:05 / 15:05 UTC all year
HOUR_KEYS = ("day before", "00-04", "05", "06", "07", "08", "09", "10", "11 and later", "unknown")
WX_KEYS = ("rain forecast", "dry forecast", "no rain flag")


def hour_bucket(r: dict) -> str:
    et = r["fill_et"]
    if et is None:
        return "unknown"
    if et.date() < r["day"]:
        return "day before"
    if et.hour < 5:
        return "00-04"
    if et.hour >= 11:
        return "11 and later"
    return f"{et.hour:02d}"


def wx_bucket(r: dict) -> str:
    """The order's rain flag (KXHIGH_orders.is_wet: the run's NWS short
    forecast for the city and day mentions rain), as the rain-day sizing and
    its readout read it."""
    return {True: "rain forecast", False: "dry forecast"}.get(r.get("wet"), "no rain flag")


def price_bucket(r: dict) -> str:
    for lo, hi, label in PRICE_BANDS:
        if lo <= r["px"] < hi:
            return f"price {label}"
    return "price unknown"


def agg_fills(rows: List[dict]) -> Optional[dict]:
    if not rows:
        return None
    n = sum(r["n"] for r in rows)
    if not n:
        return None
    cost = sum(r["cost"] for r in rows)
    model = [r for r in rows if r["model_lose"] is not None]
    mo = [r for r in rows if r["markout"] is not None]
    mn = sum(r["n"] for r in model)
    mon = sum(r["n"] for r in mo)
    avg = cost / n * 100
    return {"pnl": sum(r["pnl"] for r in rows), "contracts": n, "avg_px": avg,
            "lost": sum(r["n"] * r["lost_share"] for r in rows) / n,
            "breakeven": 1.0 - avg / 100,
            "model": (sum(r["n"] * r["model_lose"] for r in model) / mn) if mn else None,
            "markout": (sum(r["n"] * r["markout"] for r in mo) / mon) if mon else None,
            "markout_share": mon / n}


def day_series(rows: List[dict]) -> List[float]:
    by = defaultdict(float)
    for r in rows:
        by[r["day"]] += r["pnl"]
    return list(by.values())


def tested_buckets(rows: List[dict], key: Callable[[dict], str]) -> List[dict]:
    """P&L by bucket with a day-by-day t (days the bucket traded) and BH at
    FDR_Q across the buckets with MIN_TEST_DAYS days or more."""
    groups = defaultdict(list)
    for r in rows:
        groups[key(r)].append(r)
    out, pvals = [], {}
    for k, rs in groups.items():
        series = day_series(rs)
        t = t_stat(series)
        b = {"key": k, "agg": agg_fills(rs), "days": len(series), "t": t, "sig": False}
        if t is not None and len(series) >= MIN_TEST_DAYS:
            pvals[k] = p_two_sided(t, len(series))
        out.append(b)
    passed = bh_pass(pvals) if pvals else set()
    for b in out:
        b["sig"] = b["key"] in passed
    out.sort(key=lambda b: b["agg"]["pnl"] if b["agg"] else 0.0)
    return out


# ------------------------------------------------------------- bids that never filled

def bid_markets(days: List[dt.date], orders: Dict[str, dict], filled_tickers: set,
                built: Dict[dt.date, dict], actuals: Dict[Tuple[dt.date, str], float]) -> List[dict]:
    """Every market the bot bid on in the window: filled or not, the model's
    P(YES) (mean over its orders) and whether it settled YES (Kalshi's result
    for a market the bot holds, else the CLI high against the band)."""
    want = set(days)
    results = {}
    for s in built.values():
        for m in s["markets"]:
            if m["status"] == "settled" and m["yes_payout"] is not None:
                results[m["ticker"]] = m["yes_payout"]
    by = defaultdict(list)
    for o in orders.values():
        t = o.get("market_ticker") or ""
        if ticker_day(t) in want:
            by[t].append(o)
    out = []
    for t, os_ in by.items():
        d = ticker_day(t)
        yes = results.get(t)
        if yes is None:
            lo, hi = os_[0].get("low_range"), os_[0].get("high_range")
            a = actuals.get((d, hp.parse_ticker(t)[0]))
            if lo is None or hi is None or a is None:
                continue
            yes = 1.0 if lo < a < hi else 0.0
        yps = [float(o["yes_prob"]) for o in os_ if o.get("yes_prob") is not None]
        out.append({"ticker": t, "day": d, "filled": t in filled_tickers, "yes": yes,
                    "model": st.mean(yps) if yps else None})
    return out


def agg_bids(rows: List[dict]) -> Optional[dict]:
    if not rows:
        return None
    ms = [r["model"] for r in rows if r["model"] is not None]
    return {"markets": len(rows), "cities": len({hp.parse_ticker(r["ticker"])[0] for r in rows}),
            "yes": st.mean(r["yes"] for r in rows), "model": st.mean(ms) if ms else None}


# ------------------------------------------------------------- forecast vs actual

def city_forecasts(forecasts: Iterable[dict]) -> Tuple[Dict, Dict]:
    """{(day, abv): (forecast, sigma)} from the morning run (the last run on
    the day before MORNING_RUN_BEFORE_CT CT, else the last run before the day)
    and {(day, abv): forecast} from the earliest run (the bias rule's)."""
    runs = defaultdict(list)
    for r in forecasts:
        if r.get("forecast_avg") is None or not r.get("city_abv"):
            continue
        runs[(r["forecast_date"], r["city_abv"])].append(r)
    morning, earliest = {}, {}
    for key, rs in runs.items():
        d = key[0]
        rs = sorted(rs, key=lambda r: naive_ct(r["run_date"]))
        earliest[key] = float(rs[0]["forecast_avg"])
        cut = dt.datetime(d.year, d.month, d.day, MORNING_RUN_BEFORE_CT)
        before = [r for r in rs if naive_ct(r["run_date"]) < cut]
        if before:
            r = before[-1]
            sig = r.get("effective_sigma")
            morning[key] = (float(r["forecast_avg"]), None if sig is None else float(sig))
    return morning, earliest


def replay_bias(day: dt.date, earliest: Dict, actuals: Dict) -> Dict[str, float]:
    """The bias correction the bot's run on `day` applied, per city, by its
    rule (compute_rolling_bias): days day-15 .. day-1."""
    lo = day - dt.timedelta(days=BIAS_LOOKBACK_DAYS + 1)
    errs = defaultdict(list)
    for (d, abv), fc in earliest.items():
        if lo <= d <= day - dt.timedelta(days=1):
            a = actuals.get((d, abv))
            if a is not None:
                errs[abv].append(a - fc)
    if not errs:
        return {}
    total = sum(len(v) for v in errs.values())
    glob = sum(sum(v) for v in errs.values()) / total
    out = {}
    for abv in set(REGION_OF) | set(errs):
        v = errs.get(abv, [])
        if len(v) < BIAS_MIN_SAMPLE:
            c = glob
        else:
            w = len(v) / (len(v) + BIAS_SHRINKAGE_N)
            c = w * st.mean(v) + (1 - w) * glob
        out[abv] = max(-BIAS_MAX_CORRECTION_F, min(BIAS_MAX_CORRECTION_F, c))
    return out


def forecast_errors(days: List[dt.date], morning: Dict, earliest: Dict, actuals: Dict) -> List[dict]:
    """Per city-day in `days`: actual - morning forecast, and after the
    replayed bias correction."""
    out = []
    for d in days:
        corr = replay_bias(d, earliest, actuals)
        for (fd, abv), (fc, sig) in morning.items():
            if fd != d:
                continue
            a = actuals.get((d, abv))
            if a is None:
                continue
            c = corr.get(abv)
            out.append({"day": d, "city_abv": abv, "err": a - fc, "sigma": sig,
                        "err_corr": None if c is None else a - (fc + c)})
    return out


def agg_errors(rows: List[dict]) -> Optional[dict]:
    if not rows:
        return None
    by_day = defaultdict(list)
    for r in rows:
        by_day[r["day"]].append(r["err"])
    corr = [r["err_corr"] for r in rows if r["err_corr"] is not None]
    sig = [r["sigma"] for r in rows if r["sigma"] is not None]
    return {"n": len(rows), "days": len(by_day), "mean": st.mean(r["err"] for r in rows),
            "t": t_stat([st.mean(v) for v in by_day.values()]),
            "mean_corr": st.mean(corr) if corr else None,
            "rmse": math.sqrt(st.mean(r["err"] ** 2 for r in rows)),
            "sigma": st.mean(sig) if sig else None}


# ------------------------------------------------------------- cuts

def cut_rows(fills: List[dict], days: List[dt.date], key: Callable[[dict], str], order: Iterable[str],
             tested: List[dict]) -> List[dict]:
    """One row per bucket in `order` that traded in the 30 days: agg_fills()
    for yesterday, 7 and 30 days, and the 30 days' day-by-day t and BH pass
    (tested_buckets())."""
    t = {b["key"]: b for b in tested}
    out = []
    for k in order:
        if k not in t:
            continue
        row = {"key": k, "t": t[k]["t"], "sig": t[k]["sig"], "days": t[k]["days"]}
        for n in WINDOWS:
            ds = set(days[:n])
            row[n] = agg_fills([r for r in fills if r["day"] in ds and key(r) == k])
        out.append(row)
    return out


def wx_mults(orders: Dict[str, dict], day: dt.date) -> Dict[bool, float]:
    """The rain / dry size multiplier the day's orders logged (wx_size_mult,
    the most common per flag); empty before the rain-day sizing."""
    by = defaultdict(lambda: defaultdict(int))
    for o in orders.values():
        if ticker_day(o.get("market_ticker") or "") == day and o.get("is_wet") is not None                 and o.get("wx_size_mult") is not None:
            by[bool(o["is_wet"])][float(o["wx_size_mult"])] += 1
    return {w: max(c.items(), key=lambda kv: kv[1])[0] for w, c in by.items()}


# ------------------------------------------------------------- the analysis

def analyze(days: List[dt.date], per_day, built: Dict[dt.date, dict], inputs: dict) -> dict:
    """per_day: send_weather_pnl_email.split_days(); inputs: fetch_inputs()."""
    y = days[0]
    fills = bot_fills(days, inputs["fills"], built, inputs["imm_ids"], inputs["orders"],
                      inputs["markout"])
    markets = [dict(m, day=d) for d in days for m in per_day[d][0]]   # settled bot markets
    fc_at_fill = defaultdict(lambda: [0.0, 0.0])
    for r in fills:
        if r["forecast"] is not None:
            fc_at_fill[r["ticker"]][0] += r["n"] * float(r["forecast"])
            fc_at_fill[r["ticker"]][1] += r["n"]
    morning, earliest = city_forecasts(inputs["forecasts"])
    errs = forecast_errors(days, morning, earliest, inputs["actuals"])
    bids = bid_markets(days, inputs["orders"], {r["ticker"] for r in fills}, built, inputs["actuals"])

    win = {}
    for n in WINDOWS:
        ds = set(days[:n])
        ms = [m for m in markets if m["day"] in ds]
        e = [r for r in errs if r["day"] in ds]
        region_rows = defaultdict(list)
        for m in ms:
            region_rows[region_of(m["city_abv"])].append(m)
        region_err = defaultdict(list)
        for r in e:
            region_err[region_of(r["city_abv"])].append(r["err"])
        regions = []
        for reg, rs in region_rows.items():
            regions.append({"region": reg, "pnl": sum(m["pnl"] for m in rs), "mkts": len(rs),
                            "won": sum(1 for m in rs if m["pnl"] > 0),
                            "err": st.mean(region_err[reg]) if region_err.get(reg) else None})
        regions.sort(key=lambda r: r["pnl"])
        b = [r for r in bids if r["day"] in ds]
        win[n] = {"fills": agg_fills([r for r in fills if r["day"] in ds]),
                  "pnl": sum(m["pnl"] for m in ms), "mkts": len(ms),
                  "won": sum(1 for m in ms if m["pnl"] > 0),
                  "errors": agg_errors(e), "regions": regions,
                  "bids_all": agg_bids(b),
                  "bids_filled": agg_bids([r for r in b if r["filled"]]),
                  "bids_unfilled": agg_bids([r for r in b if not r["filled"]])}

    # 30-day city errors and tests
    ds30 = set(days[:30])
    f30 = [r for r in fills if r["day"] in ds30]
    city_err = defaultdict(list)
    for r in errs:
        if r["day"] in ds30:
            city_err[r["city_abv"]].append(r)
    cities = tested_buckets(f30, lambda r: r["city_abv"])
    for c in cities:
        c["err"] = agg_errors(city_err.get(c["key"], []))
    # every city's forecast bias, traded or not, tested day by day
    bias_t = {}
    for abv, rs in city_err.items():
        a = agg_errors(rs)
        if a and a["t"] is not None:
            bias_t[abv] = a
    strategy = (tested_buckets(f30, when_bucket), tested_buckets(f30, price_bucket),
                tested_buckets(f30, hour_bucket), tested_buckets(f30, wx_bucket))
    cuts = {"hour": cut_rows(fills, days, hour_bucket, HOUR_KEYS, strategy[2]),
            "wx": cut_rows(fills, days, wx_bucket, WX_KEYS, strategy[3])}

    # trend: 7-day blocks
    trend = []
    for i in range(TREND_BLOCKS):
        block = days[i * 7:(i + 1) * 7]
        if len(block) < 7:
            break
        bs = set(block)
        trend.append({"first": block[-1], "last": block[0],
                      "pnl": sum(m["pnl"] for m in markets if m["day"] in bs),
                      "fills": agg_fills([r for r in fills if r["day"] in bs]),
                      "errors": agg_errors([r for r in errs if r["day"] in bs]),
                      "unfilled": agg_bids([r for r in bids if r["day"] in bs and not r["filled"]])})

    movers = []
    for m in per_day[y][0]:
        f = fc_at_fill.get(m["ticker"])
        actual = m.get("actual")
        if actual is None:
            actual = inputs["actuals"].get((y, m["city_abv"]))
            actual = None if actual is None else int(actual)
        movers.append(dict(m, actual=actual, forecast=(f[0] / f[1]) if f and f[1] else None))
    movers.sort(key=lambda m: m["pnl"])
    return {"days": days, "yesterday": y, "windows": win, "cities": cities, "bias": bias_t,
            "strategy": strategy, "cuts": cuts, "wx_mult": wx_mults(inputs["orders"], y),
            "errors_y": [r for r in errs if r["day"] == y], "trend": trend, "movers": movers,
            "fills_total": sum(r["pnl"] for r in fills),
            "markets_total": sum(m["pnl"] for m in markets)}


# ------------------------------------------------------------- text

def ascii_text(s: str) -> str:
    """The email's text part stays ASCII (so --dry prints on a cp1252
    console)."""
    for a, b in (("°F", "F"), ("°", ""), ("¢", "c"), ("σ", "sigma"), ("–", "-")):
        s = s.replace(a, b)
    return s


# ------------------------------------------------------------- I/O

TICKER_OK = re.compile(r"^KXHIGH[A-Z]+-\d{2}[A-Z]{3}\d{2}-[BT]\d+(\.\d+)?$")


def _utc(ts) -> Optional[dt.datetime]:
    if ts is None:
        return None
    if isinstance(ts, str):
        ts = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return ts.replace(tzinfo=dt.timezone.utc) if ts.tzinfo is None else ts.astimezone(dt.timezone.utc)


def api_markouts(rows: List[dict], query: Callable[[str, dt.date, dt.date], List[dict]]) -> Dict[str, float]:
    """The NO mid 60-80 minutes after each fill (the first poll in the
    window), as the fills_clean markout query takes it, for fills read from
    Kalshi that BigQuery's fills table does not have yet."""
    rows = [f for f in rows if TICKER_OK.match(str(f.get("market_ticker") or "")) and _utc(f.get("fill_ts"))]
    if not rows:
        return {}
    ts = [_utc(f["fill_ts"]) for f in rows]
    tickers = ", ".join(f"'{t}'" for t in sorted({f["market_ticker"] for f in rows}))
    books = defaultdict(list)
    for r in query(f"""
            SELECT market_ticker, polled_at, (no_highest_bid + no_lowest_offer) / 2 AS mid
            FROM `{hp.PROJECT}.{hp.DATASET}.KXHIGH_orderbook_log`
            WHERE polled_at BETWEEN TIMESTAMP(@s) AND TIMESTAMP(DATE_ADD(@e, INTERVAL 1 DAY))
              AND market_ticker IN ({tickers})
              AND no_highest_bid > 0 AND no_lowest_offer > 0 AND no_lowest_offer < 100""",
                   min(ts).date(), max(ts).date()):
        if r["mid"] is not None:
            books[r["market_ticker"]].append((_utc(r["polled_at"]), float(r["mid"])))
    out = {}
    for f in rows:
        t0 = _utc(f["fill_ts"])
        lo, hi = t0 + dt.timedelta(minutes=60), t0 + dt.timedelta(minutes=80)
        polls = sorted(p for p in books.get(f["market_ticker"], []) if lo <= p[0] < hi)
        if polls:
            out[f["fill_id"]] = polls[0][1]
    return out


def fetch_inputs(days: List[dt.date], fills: Dict[dt.date, List[dict]],
                 query: Callable[[str, dt.date, dt.date], List[dict]],
                 extra_actuals: Optional[Dict[Tuple[dt.date, str], float]] = None,
                 api_fill_ids: Optional[set] = None) -> dict:
    """Everything analyze() needs past the email's own inputs. `query` is
    send_weather_pnl_email.bq_range (SQL with @s / @e DATE parameters).
    extra_actuals: {(day, city_abv): high} read from Kalshi where BigQuery has
    none; api_fill_ids: fills read from Kalshi (not in KXHIGH_fills_clean)."""
    start, end = days[-1], days[0]
    ds = f"`{hp.PROJECT}.{hp.DATASET}"
    orders = {}
    for r in query(f"""
            WITH o AS (
              SELECT client_order_id, market_ticker, run_slot, run_date, yes_prob, fair_no_cents, is_wet, wx_size_mult
              FROM {ds}.KXHIGH_orders`
              WHERE created_at BETWEEN DATETIME(DATE_SUB(@s, INTERVAL 3 DAY)) AND DATETIME(DATE_ADD(@e, INTERVAL 2 DAY))
              QUALIFY ROW_NUMBER() OVER (PARTITION BY client_order_id ORDER BY created_at DESC) = 1),
            s AS (
              SELECT market_ticker, run_date, forecast_avg, low_range, high_range
              FROM {ds}.KXHIGH_market_snapshot`
              WHERE forecast_date BETWEEN DATE_SUB(@s, INTERVAL 1 DAY) AND DATE_ADD(@e, INTERVAL 1 DAY)
              QUALIFY ROW_NUMBER() OVER (PARTITION BY market_ticker, run_date ORDER BY forecast_avg) = 1)
            SELECT o.*, s.forecast_avg, s.low_range, s.high_range
            FROM o LEFT JOIN s ON s.market_ticker = o.market_ticker AND DATETIME(s.run_date) = o.run_date""",
                   start, end):
        if ticker_day(r["market_ticker"] or "") and start <= ticker_day(r["market_ticker"]) <= end:
            orders[r["client_order_id"]] = r
    cli = query(f"""
            SELECT event_date, city_abv, city, high_temp_f FROM {ds}.KXHIGH_cli_readings`
            WHERE event_date BETWEEN DATE_SUB(@s, INTERVAL {BIAS_LOOKBACK_DAYS + 2} DAY) AND @e
            QUALIFY ROW_NUMBER() OVER (PARTITION BY event_date, city_abv ORDER BY fetched_at DESC) = 1""",
                start, end)
    actuals = {(r["event_date"], r["city_abv"]): float(r["high_temp_f"]) for r in cli
               if r["high_temp_f"] is not None}
    for k, v in (extra_actuals or {}).items():
        actuals.setdefault(k, float(v))
    abv_of = {r["city"]: r["city_abv"] for r in cli}
    forecasts = []
    for r in query(f"""
            SELECT city, forecast_date, run_date, forecast_avg, effective_sigma
            FROM {ds}.KXHIGH_market_snapshot`
            WHERE forecast_date BETWEEN DATE_SUB(@s, INTERVAL {BIAS_LOOKBACK_DAYS + 2} DAY) AND @e
              AND forecast_avg IS NOT NULL
            QUALIFY ROW_NUMBER() OVER (PARTITION BY city, forecast_date, run_date ORDER BY market_ticker) = 1""",
                   start, end):
        r["city_abv"] = abv_of.get(r["city"])
        forecasts.append(r)
    markout = {r["fill_id"]: float(r["mid_1h"]) for r in query(f"""
            WITH f AS (
              SELECT fill_id, market_ticker, fill_ts FROM {ds}.KXHIGH_fills_clean`
              WHERE event_date BETWEEN @s AND @e
              QUALIFY ROW_NUMBER() OVER (PARTITION BY fill_id ORDER BY pulled_ts DESC) = 1),
            b AS (
              SELECT market_ticker, polled_at, (no_highest_bid + no_lowest_offer) / 2 AS mid
              FROM {ds}.KXHIGH_orderbook_log`
              WHERE polled_at BETWEEN TIMESTAMP(DATE_SUB(@s, INTERVAL 2 DAY)) AND TIMESTAMP(DATE_ADD(@e, INTERVAL 2 DAY))
                AND no_highest_bid > 0 AND no_lowest_offer > 0 AND no_lowest_offer < 100)
            SELECT f.fill_id, ARRAY_AGG(b.mid ORDER BY b.polled_at LIMIT 1)[OFFSET(0)] AS mid_1h
            FROM f JOIN b ON b.market_ticker = f.market_ticker
              AND b.polled_at >= TIMESTAMP_ADD(f.fill_ts, INTERVAL 60 MINUTE)
              AND b.polled_at < TIMESTAMP_ADD(f.fill_ts, INTERVAL 80 MINUTE)
            GROUP BY f.fill_id""", start, end) if r["mid_1h"] is not None}
    if api_fill_ids:
        markout.update(api_markouts([f for d in days for f in fills.get(d, [])
                                     if f["fill_id"] in api_fill_ids], query))
    imm_ids = {d: hp.load_imm_fill_ids(d)[0] for d in days}
    return {"fills": fills, "orders": orders, "actuals": actuals, "forecasts": forecasts,
            "markout": markout, "imm_ids": imm_ids}
