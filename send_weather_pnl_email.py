#!/usr/bin/env python3
"""The weather bot's (KXHIGH) one morning email: yesterday's result, what
drove it, and the 7- and 30-day picture.

Jack 2026-12-03: "combine these into a single daily morning email, and clean
it up. make it succinct, clear, informative" -- of "Weather P&L Dec 01: no
trades | 30d -$514.21 | fills missing" (this script, 10:15 ET) and
"High-temp digest 2026-12-01: -$174.63 on $532.88, 8W/6L, settled" (the
evening claude -p digest, run_high_temp_digest.ps1, task "KL high-temp-digest",
now disabled). The two disagreed: the morning email had no Dec 01 trades.

Why the morning email missed them: it read the day's fills, settlements and
CLI highs from BigQuery, loaded by run_high_temp_monitoring.yml on a GitHub
cron at 21:00Z that GitHub ran 4-19 hours late in the week to 12/02 (the 12/01
run started 12/02 16:28Z, an hour after the email). Now the newest LIVE_DAYS
market days are completed from Kalshi itself when BigQuery lacks them:
- fills: the account's fills API (read-only), a fill the bot's when its
  order_id is in KXHIGH_orders (written live by the trading runs), the IMM's
  when in its fill log, as the load attributes them;
- results: Kalshi's market records (as before);
- highs: each city's settled market's expiration_value.
The email says when it did. If Kalshi cannot be read either, "fills
unverified" goes in the subject.

The numbers are high_temp_digest_pnl.build()'s (the digest's): the bot's own
fills, each valued at how its market settled, settled markets only; pending
ones are named, outside the P&L. "What happened" reads
weather_pnl_drivers.analyze() (Jack 2026-12-01: "any specific region missed?
did overall actuals come in high or low vs forecast? are we getting filled
more expensively or cheaper? is any city doing poorly and should be adjusted?
anything in our trading strategy need to be adjusted?"), one line each. If it
cannot be built, one line says so and the email still goes.

Layout: subject = yesterday | 7d | 30d; the day in one paragraph (the
digest's Overall Summary, computed: Jack 2026-12-03 "Still keep the overall
summary that's in the high temp digest"); a scoreboard (yesterday / 7 / 30
days); four lines of what happened over 7 / 30 days; yesterday market by
market; by fill hour and rain vs dry forecast (Jack, same day: "add by-hour
cuts and rain/dry cuts since those are relevant"); the last four weeks;
cities worst first; notes.

Settlement: Kalshi settles KXHIGH at about 07:08 ET (East) to 10:07 ET
(Pacific), so the task runs at 10:15 ET; a bot market of yesterday's not final
yet is re-read every 5 minutes for up to 45 minutes. One email per market day
(a sent-marker in run-logs/weather-pnl/).

    python send_weather_pnl_email.py              # yesterday's email, once
    python send_weather_pnl_email.py --dry        # print the subject and text, no email
    python send_weather_pnl_email.py --day 2026-12-01 --test   # send now, [TEST] in the subject
    python send_weather_pnl_email.py --html out.html --dry     # write the page too
    python send_weather_pnl_email.py --day 2026-12-01 --dry --as-if-unloaded   # the newest days from Kalshi only

Run by run_weather_pnl_email.ps1 (task "KL weather-pnl-email", 10:15 ET daily).
Email settings: ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD / ALERT_EMAIL_TO
(env, else HKCU\\Environment), as KL's other reports.
"""
import argparse
import datetime as dt
import os
import re
import smtplib
import sys
import textwrap
import time
from collections import defaultdict
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape
from typing import Dict, List, Optional, Tuple

import high_temp_digest_pnl as hp
import weather_pnl_drivers as drivers

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - tzdata missing
    import pytz
    ET = pytz.timezone("America/New_York")

UTC = dt.timezone.utc
KL_DIR = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(KL_DIR, "run-logs", "weather-pnl")
DAYS = 30
LIVE_DAYS = 3                  # the newest market days completed from Kalshi
SETTLE_WAIT_TRIES = 9          # 9 x 5 min = 45 min after the first read
SETTLE_WAIT_SECS = 300
SEND_TRIES, SEND_WAIT = 3, 60
TICKER_RE = re.compile(r"^KXHIGH[A-Z]+-\d{2}[A-Z]{3}\d{2}-[BT]\d+(\.\d+)?$")

# the cli_readings city names, for a city with no reading in the window
CITY_NAMES = {
    "AUS": "Austin", "CHI": "Chicago", "DEN": "Denver", "LAX": "Los Angeles",
    "MIA": "Miami", "NY": "New York", "PHIL": "Philadelphia", "TATL": "Atlanta",
    "TBOS": "Boston", "TDAL": "Dallas", "TDC": "Washington DC", "TEWR": "Newark",
    "THOU": "Houston", "TLV": "Las Vegas", "TMIN": "Minneapolis", "TNOLA": "New Orleans",
    "TOKC": "Oklahoma City", "TPHX": "Phoenix", "TSAN": "San Diego", "TSATX": "San Antonio",
    "TSDF": "Louisville", "TSEA": "Seattle", "TSFO": "San Francisco", "TTTN": "Trenton",
}


def setting(name: str) -> str:
    v = os.environ.get(name, "")
    if v:
        return v
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, name)[0] or "")
    except Exception:
        return ""


def city_name(abv: str) -> str:
    return CITY_NAMES.get(abv, abv)


def money(v: float, sign: bool = False) -> str:
    """-$1.23 / $1.23 (+$1.23 with sign)."""
    if round(v, 2) < 0:
        return f"-${abs(v):,.2f}"
    return ("+" if sign and round(v, 2) > 0 else "") + f"${abs(v):,.2f}"


def ct(n: float) -> str:
    """Contracts: whole when whole, else one decimal (fills can be fractional)."""
    return f"{n:,.0f}" if abs(n - round(n)) < 0.05 else f"{n:,.1f}"


def band(b: str) -> str:
    """'75-76F' -> '75-76°', '<71F' -> '<71°'."""
    return b.replace("F", "°")


# ------------------------------------------------------------- aggregation

def agg(rows: List[dict]) -> Optional[dict]:
    """Settled market rows -> {pnl, mkts, contracts, cost, avg (cents), wins,
    losses}; None for no rows."""
    if not rows:
        return None
    n = sum(r["yes_ct"] + r["no_ct"] for r in rows)
    cost = sum(r["cost"] for r in rows)
    return {"pnl": sum(r["pnl"] for r in rows), "mkts": len(rows), "contracts": n, "cost": cost,
            "avg": (cost / n * 100) if n else None,
            "wins": sum(1 for r in rows if r["pnl"] > 0),
            "losses": sum(1 for r in rows if r["pnl"] <= 0)}


def split_days(days: List[dt.date], built: Dict[dt.date, dict]):
    """Per day: (settled bot rows, pending bot rows, other owners' totals,
    account check). `built` is high_temp_digest_pnl.build() per day."""
    out = {}
    for d in days:
        s = built.get(d)
        if not s:
            out[d] = ([], [], {}, None)
            continue
        bot = [m for m in s["markets"] if m["owner"] == "bot"]
        settled = [m for m in bot if m["status"] == "settled" and m["pnl"] is not None]
        pending = [m for m in bot if not (m["status"] == "settled" and m["pnl"] is not None)]
        others = {o: s["totals"][o] for o in ("imm", "unattributed") if s["totals"][o]["markets"]}
        out[d] = (settled, pending, others, s.get("check"))
    return out


def summarize(days: List[dt.date], per_day) -> dict:
    """Everything the email shows but the analysis, from split_days()."""
    y = days[0]
    day_rows = []
    for d in days:
        settled, pending, _, _ = per_day[d]
        day_rows.append({"day": d, "agg": agg(settled), "pending": len(pending),
                         "cities": len({m["city_abv"] for m in settled + pending})})
    all_settled = [m for d in days for m in per_day[d][0]]
    week = set(days[:7])
    by_city = defaultdict(lambda: {"30": [], "7": [], "1": [], "pending": 0})
    for d in days:
        settled, pending, _, _ = per_day[d]
        for m in settled:
            c = by_city[m["city_abv"]]
            c["30"].append(m)
            if d in week:
                c["7"].append(m)
            if d == y:
                c["1"].append(m)
        for m in pending:
            if d == y:
                by_city[m["city_abv"]]["pending"] += 1
    cities = []
    for abv, c in by_city.items():
        cities.append({"abv": abv, "name": city_name(abv), "d30": agg(c["30"]),
                       "d7": agg(c["7"]), "d1": agg(c["1"]), "pending": c["pending"]})
    # worst 30 days first: the ones to look at
    cities.sort(key=lambda c: ((c["d30"]["pnl"] if c["d30"] else 0.0), c["name"]))
    y_settled, y_pending, y_others, _ = per_day[y]
    failed_checks = [d for d in days if per_day[d][3] and per_day[d][3]["markets"]
                     and not per_day[d][3]["ok"]]
    return {"days": days, "yesterday": y, "day_rows": day_rows, "total": agg(all_settled),
            "total_7": agg([m for d in days[:7] for m in per_day[d][0]]),
            "cities": cities, "y_markets": y_settled + y_pending,
            "y_pending": len(y_pending), "y_others": y_others, "failed_checks": failed_checks}


# ------------------------------------------------------------- what happened

def _band_side(m: dict) -> str:
    """Where the high landed against a between band: 'in the band' /
    'above the band' / 'below the band'; '' for a tail or an unknown high."""
    b = re.match(r"^(\d+)-(\d+)F$", m.get("band") or "")
    a = m.get("actual")
    if not b or a is None:
        return ""
    lo, hi = int(b.group(1)), int(b.group(2))
    return "in the band" if lo <= a <= hi else ("above the band" if a > hi else "below the band")


def _summary_mkt(m: dict, first: bool) -> str:
    n = m["yes_ct"] + m["no_ct"]
    s = f"{city_name(m['city_abv'])} {band(m['band'])} {money(m['pnl'], sign=True)}"
    bits = [f"{ct(n)} @ {m['cost'] / n * 100:.1f}¢"] if n else []
    if m.get("actual") is not None:
        hi = f"{m['actual']:.0f}°"
        if m.get("forecast") is not None:
            hi += f" vs {m['forecast']:.1f}°" + (" forecast" if first else "")
        side = _band_side(m)
        bits.append(hi + (f", {side}" if side else ""))
    return s + (f" ({'; '.join(bits)})" if bits else "")


def overall_summary(s: dict, a: Optional[dict]) -> str:
    """The day in one paragraph, as the evening digest's Overall Summary had
    it (Jack 2026-12-03: "Still keep the overall summary that's in the high
    temp digest"), every number computed: P&L on capital, won-lost, markets
    filled out of bid, the highs against the morning forecast, the losses and
    wins that made it, and one high that won one band and lost its
    neighbour."""
    y = s["yesterday"]
    r = s["day_rows"][0]
    ya, pend = r["agg"], r["pending"]
    day = f"{y:%B} {y.day}"
    if not ya:
        return f"{day}: no settled trades" + (f"; {pend} market(s) not settled yet." if pend else ".")
    W = (a or {}).get("windows") or {}
    bids = (W.get(1) or {}).get("bids_all")
    settled = [m for m in s["y_markets"] if m["status"] == "settled" and m["pnl"] is not None]
    nc = len({m["city_abv"] for m in settled})
    out = [f"{day} {'made' if ya['pnl'] >= 0 else 'lost'} {money(abs(ya['pnl']))} on {money(ya['cost'])} "
           f"deployed ({ya['pnl'] / ya['cost'] * 100:+.1f}%): {ya['wins']} won, {ya['losses']} lost across "
           f"{ya['mkts']} filled market{'s' if ya['mkts'] != 1 else ''} in {nc} cit{'ies' if nc != 1 else 'y'}"
           + (f", out of {bids['markets']} markets bid across {bids['cities']} cities" if bids else "") + "."
           + (f" {pend} more not settled yet." if pend else "")]
    errs = (a or {}).get("errors_y") or []
    if errs:
        n, up = len(errs), sum(1 for e in errs if e["err"] >= 0)
        mean = sum(e["err"] for e in errs) / n
        cities = f"cit{'ies' if n != 1 else 'y'}"
        if up >= 0.6 * n:
            out.append(f"Highs ran warm: {up} of {n} {cities} came in at or above the morning forecast, "
                       f"{drivers.deg(mean)} on average.")
        elif up <= 0.4 * n:
            out.append(f"Highs ran cool: {n - up} of {n} {cities} came in below the morning forecast, "
                       f"{drivers.deg(mean)} on average.")
        else:
            out.append(f"Highs were mixed: {up} of {n} {cities} at or above the morning forecast, "
                       f"{drivers.deg(mean)} on average.")
    # the movers carry the forecast at the fills and the high from the CLI
    mv = {m["ticker"]: m for m in (a or {}).get("movers", [])}
    ms = sorted((dict(m, forecast=mv.get(m["ticker"], {}).get("forecast"),
                      actual=m["actual"] if m.get("actual") is not None else mv.get(m["ticker"], {}).get("actual"))
                 for m in settled), key=lambda m: m["pnl"])
    for name, side in (("Lost", [m for m in ms if m["pnl"] < 0]),
                       ("Won", [m for m in reversed(ms) if m["pnl"] >= 0])):
        if not side:
            continue
        top, rest = side[:3], side[3:]
        line = f"{name}: " + "; ".join(_summary_mkt(m, i == 0) for i, m in enumerate(top))
        if rest:
            line += (f"; and {len(rest)} smaller ({money(sum(m['pnl'] for m in rest), sign=True)})")
        out.append(line + ".")
    pairs = []
    by_city = defaultdict(list)
    for m in ms:
        if _band_side(m):
            by_city[m["city_abv"]].append(m)
    for abv, cm in sorted(by_city.items()):
        won = [m for m in cm if m["pnl"] > 0]
        lost = [m for m in cm if m["pnl"] < 0]
        if won and lost:
            pairs.append(f"{city_name(abv)}'s {cm[0]['actual']:.0f}° won "
                         + ", ".join(band(m["band"]) for m in won) + " and lost "
                         + ", ".join(band(m["band"]) for m in lost))
    if pairs:
        out.append("Same high, both sides: " + "; ".join(pairs) + ".")
    return " ".join(out)


def headlines(s: dict, a: dict) -> List[Tuple[str, str]]:
    """(label, one line) for regions, forecasts, fills and what to change --
    Jack's 12/01 questions over 7 and 30 days, short (the day itself is the
    overall summary)."""
    y, W = s["yesterday"], a["windows"]
    out = []

    parts = []
    for n in (7, 30):
        regs = W[n]["regions"]
        if regs:
            lo = regs[0]
            parts.append(f"{n} days worst {lo['region']} {money(lo['pnl'], sign=True)} "
                         f"({lo['won']} of {lo['mkts']} won"
                         + (f", highs {drivers.deg(lo['err'])}" if lo["err"] is not None else "") + ")")
    regs30 = W[30]["regions"]
    if regs30 and regs30[-1]["pnl"] > 0:
        hi = regs30[-1]
        parts.append(f"30 days best {hi['region']} {money(hi['pnl'], sign=True)}")
    if parts:
        out.append(("Regions", "; ".join(parts) + "."))

    e30 = W[30]["errors"]
    if e30:
        t = e30["t"] or 0.0
        word = ("warm" if e30["mean"] > 0 else "cold") if abs(t) >= drivers.T_FLAG else "in line"
        line = (f"highs {drivers.deg(e30['mean'])} vs forecast over 30 days (t {t:+.1f}: {word})"
                + (f", {drivers.deg(e30['mean_corr'])} after the bot's 14-day correction"
                   if e30["mean_corr"] is not None else "") + ".")
        if e30["sigma"]:
            line += (f" Typical miss {e30['rmse']:.1f}°F vs the {e30['sigma']:.1f}°F the model prices with"
                     + (" (the model's spread is too wide)." if e30["rmse"] < e30["sigma"] - 0.2 else
                        " (the model's spread is too narrow)." if e30["rmse"] > e30["sigma"] + 0.2 else "."))
        biased = sorted(((abv, b) for abv, b in a["bias"].items() if abs(b["t"]) >= 3),
                        key=lambda kv: -abs(kv[1]["mean"]))[:3]
        if biased:
            line += " Most off: " + ", ".join(f"{city_name(abv)} {drivers.deg(b['mean'])}"
                                              for abv, b in biased) + "."
        out.append(("Forecasts", line))

    f1, f7, f30 = W[1]["fills"], W[7]["fills"], W[30]["fills"]
    if f30:
        recent = f1 or f7
        line = f"paid {drivers.cents(f30['avg_px'])} a contract over 30 days"
        if recent:
            line += (f", {drivers.cents(recent['avg_px'])} {'on ' + format(y, '%b %d') if f1 else 'over 7 days'}"
                     + (" (dearer)" if recent["avg_px"] > f30["avg_px"] + 1 else
                        " (cheaper)" if recent["avg_px"] < f30["avg_px"] - 1 else ""))
        line += (f". {drivers.pct(f30['lost'])} of contracts were on bands that hit vs "
                 f"{drivers.pct(f30['breakeven'])} break-even"
                 + (f" and the model's {drivers.pct(f30['model'])}" if f30["model"] is not None else ""))
        bu = W[30]["bids_unfilled"]
        if bu:
            line += f"; bands bid but never filled hit {drivers.pct(bu['yes'])}"
        bf = W[30]["bids_filled"]
        if (bf and bu and bf["yes"] - bu["yes"] >= 0.15 and bf["model"] is not None
                and bf["yes"] > bf["model"] + 0.1):
            line += " -- fills are adverse-selected"
        line += "."
        mo = (f7 or {}).get("markout")
        if mo is not None:
            line += f" 1h markout {drivers.cents(mo, sign=True)} (7 days)."
        out.append(("Fills", line))

    tested = [c for c in a["cities"] if c["days"] >= drivers.MIN_TEST_DAYS and c["t"] is not None]
    flagged = [c for c in tested if c["sig"]]
    buckets = [dict(b, label=_split_label(gi, b["key"])) for gi, g in enumerate(a["strategy"]) for b in g]
    sig = [b for b in buckets if b["sig"]]
    lean = [b for b in buckets if not b["sig"] and b["t"] is not None and abs(b["t"]) >= drivers.T_FLAG
            and b["days"] >= drivers.MIN_TEST_DAYS]
    if flagged or sig:
        line = ("beyond noise over 30 days (Benjamini-Hochberg 10%): " + "; ".join(
            [f"{city_name(c['key'])} {money(c['agg']['pnl'], sign=True)} (t {c['t']:+.1f})" for c in flagged]
            + [f"{b['label']} {money(b['agg']['pnl'], sign=True)} (t {b['t']:+.1f})" for b in sig])
            + ". Replay on the archived book before changing the bot.")
    elif tested:
        worst, best = tested[0], tested[-1]
        line = (f"none -- no city ({len(tested)} tested) and no order-time, price, fill-hour or rain/dry "
                f"split is beyond noise "
                f"over 30 days (Benjamini-Hochberg 10%). Worst city {city_name(worst['key'])} "
                f"{money(worst['agg']['pnl'], sign=True)} (t {worst['t']:+.1f})"
                + (f", best {city_name(best['key'])} {money(best['agg']['pnl'], sign=True)} "
                   f"(t {best['t']:+.1f})" if best["agg"]["pnl"] > 0 else "") + ".")
    else:
        line = "too few trading days to test."
    if lean and not sig:
        line += " Leaning: " + "; ".join(f"{b['label']} (t {b['t']:+.1f})" for b in lean) + "."
    # one corner of the book, or all of it?
    for group, name in zip(a["strategy"], SPLIT_NAMES):
        traded = [b for b in group if b["agg"] and b["days"] >= drivers.MIN_TEST_DAYS]
        if (len(traded) >= 2 and W[30]["pnl"] < 0
                and all(b["agg"]["lost"] > b["agg"]["breakeven"] for b in traded)):
            line += (f" Every {name} split ({len(traded)}) hit above its break-even: the loss runs "
                     "through the whole book, not one corner.")
            break
    out.append(("Changes", line))
    return out


SPLIT_NAMES = ("order-time", "price", "fill-hour", "rain/dry")    # weather_pnl_drivers' strategy groups


def _split_label(group: int, key: str) -> str:
    if group == 2:
        return {"day before": "fills the day before", "11 and later": "fills 11 ET and later",
                "unknown": "fills at an unknown time", "00-04": "fills 00-04 ET"}.get(key, f"fills at {key} ET")
    return key


def market_rows(s: dict, a: Optional[dict]) -> List[dict]:
    """Yesterday's bot markets, worst first, pending last, each with the
    forecast its fills were placed on and the actual high."""
    fc = {m["ticker"]: m.get("forecast") for m in (a or {}).get("movers", [])}
    rows = []
    for m in s["y_markets"]:
        n = m["yes_ct"] + m["no_ct"]
        settled = m["status"] == "settled" and m["pnl"] is not None
        rows.append(dict(m, n=n, avg=(m["cost"] / n * 100) if n else None, settled=settled,
                         forecast=fc.get(m["ticker"])))
    rows.sort(key=lambda r: (not r["settled"], r["pnl"] if r["settled"] else 0.0, r["city"]))
    return rows


def notes(s: dict, a: Optional[dict], data: dict) -> Tuple[List[str], List[str]]:
    """(warnings, notes): warnings in red at the top of the notes."""
    y = s["yesterday"]
    warn, info = [], []
    if s["y_pending"]:
        warn.append(f"{s['y_pending']} of {y:%b %d}'s markets not settled yet: outside the P&L.")
    if data.get("kalshi_ok") is False:
        warn.append("Kalshi's fills could not be read, so days BigQuery has not loaded yet may be "
                    "missing fills (fills unverified).")
    o = s["y_others"]
    if o.get("unattributed"):
        u = o["unattributed"]
        warn.append(f"{u['fills']} KXHIGH fill(s) in {u['markets']} market(s) on {y:%b %d} are neither the "
                    "bot's orders nor the IMM's (a manual trade, or a gap in KXHIGH_orders): not counted.")
    if s["failed_checks"]:
        warn.append("Account check failed on " + ", ".join(f"{d:%b %d}" for d in s["failed_checks"])
                    + " (the fills don't sum to Kalshi's settlement records): fills may be missing.")
    if a is None and data.get("drivers_error"):
        warn.append(f"What happened: not built today ({data['drivers_error']}).")
    if a is not None and abs(a["fills_total"] - a["markets_total"]) >= 0.05:
        warn.append(f"The fills behind What happened sum to {money(a['fills_total'])} and the markets to "
                    f"{money(a['markets_total'])}: its fill figures are missing fills.")
    added = data.get("added") or {}
    if added:
        days = ", ".join(f"{d:%b %d}" for d in sorted(added))
        info.append(f"{days}: fills, results and highs read from Kalshi -- BigQuery's evening load "
                    "(GitHub Actions) had not run yet.")
    if o.get("imm"):
        n = o["imm"]["fills"]
        info.append(f"The IMM's KXHIGH quoting on the same account ({n} fill{'s' if n != 1 else ''} on {y:%b %d}) "
                    "is in the IMM's P&L, not here.")
    info.append("P&L = this bot's own fills, each valued at how its market settled, after fees; settled "
                "markets only. Hit = the band settled YES against our NO; break-even = 100 minus the "
                "price paid. Highs vs forecast = the CLI high minus the morning run's vendor average. "
                "Markout = the NO mid an hour after a fill minus the price paid."
                + (" t = the 30 days' day-by-day t (days the row traded); * = beyond noise at "
                   "Benjamini-Hochberg 10% within its table." if a and a.get("cuts") else ""))
    return warn, info


# ------------------------------------------------------------- rendering

FONT = "font-family:-apple-system,Segoe UI,Arial,sans-serif;font-size:13px;color:#222"
TD = "padding:3px 9px;text-align:right;border-bottom:1px solid #eee;white-space:nowrap;"
TH = "padding:4px 9px;text-align:right;border-bottom:2px solid #333;font-weight:600;white-space:nowrap;"
H = "font-size:14px;margin:18px 0 6px"


def _col(v: Optional[float]) -> str:
    if v is None or round(v, 2) == 0:
        return "#555"
    return "#1a7f37" if v > 0 else "#cf222e"


def _pnl(a: Optional[dict], pending: int = 0) -> str:
    if a is None:
        return "pending" if pending else "-"
    return money(a["pnl"])


def _wl(a: Optional[dict]) -> str:
    return f"{a['wins']}-{a['losses']}" if a else "-"


def scoreboard(s: dict, a: Optional[dict]) -> List[List[Tuple[str, Optional[float]]]]:
    """Rows of (text, value for color): the label, then yesterday / 7 / 30 days."""
    y = s["yesterday"]
    aggs = [s["day_rows"][0]["agg"], s["total_7"], s["total"]]
    W = (a or {}).get("windows") or {}
    win = [W.get(n) for n in (1, 7, 30)]
    rows = [[("", None), (f"{y:%a %b %d}", None), ("7 days", None), ("30 days", None)],
            [("P&L", None)] + [(_pnl(x, s["day_rows"][0]["pending"] if i == 0 else 0),
                                x["pnl"] if x else None) for i, x in enumerate(aggs)],
            [("Won-lost", None)] + [(_wl(x), None) for x in aggs],
            [("Contracts @ avg NO price", None)] + [
                (f"{ct(x['contracts'])} @ {x['avg']:.1f}¢" if x and x["contracts"] else "-", None) for x in aggs],
            [("Return on cost", None)] + [
                (f"{x['pnl'] / x['cost'] * 100:+.1f}%" if x and x["cost"] else "-",
                 x["pnl"] if x else None) for x in aggs]]
    if a:
        rows.append([("Bands that hit (break-even)", None)] + [
            (f"{drivers.pct(w['fills']['lost'])} ({drivers.pct(w['fills']['breakeven'])})"
             if w and w["fills"] else "-",
             (w["fills"]["breakeven"] - w["fills"]["lost"]) if w and w["fills"] else None) for w in win])
        rows.append([("Highs vs forecast", None)] + [
            (drivers.deg(w["errors"]["mean"]) if w and w["errors"] else "-", None) for w in win])
    return rows


def week_rows(a: Optional[dict]) -> List[List[str]]:
    out = [["Market days", "P&L", "Hit (break-even)", "Avg price", "Highs vs fcst", "1h markout"]]
    for b in (a or {}).get("trend", []):
        f, e = b["fills"], b["errors"]
        out.append([f"{b['first']:%b %d} - {b['last']:%b %d}", money(b["pnl"]),
                    f"{drivers.pct(f['lost'])} ({drivers.pct(f['breakeven'])})" if f else "-",
                    drivers.cents(f["avg_px"]) if f else "-",
                    drivers.deg(e["mean"]) if e else "-",
                    drivers.cents(f["markout"], sign=True) if f else "-"])
    return out if len(out) > 1 else []


CUT_TITLES = {"hour": "By fill hour (ET)", "wx": "Rain vs dry forecast"}
HOUR_SHOW = {"day before": "the day before", "11 and later": "11 and later", "unknown": "unknown"}


def cut_rows_table(a: Optional[dict], which: str, y: dt.date) -> List[List[str]]:
    """weather_pnl_drivers' cut rows: 30 days (P&L, contracts, cents a
    contract, hit vs break-even, day-by-day t; * = beyond noise, BH 10%), then
    7 days and yesterday's P&L."""
    rows = ((a or {}).get("cuts") or {}).get(which) or []
    out = [["Filled" if which == "hour" else "Forecast", "30 days", "Contracts", "Per ct",
            "Hit (break-even)", "t", "7 days", f"{y:%b %d}"]]
    for r in rows:
        f = r[30]
        label = HOUR_SHOW.get(r["key"], r["key"]) if which == "hour" else r["key"].replace(" forecast", "")
        out.append([label, money(f["pnl"]) if f else "-", ct(f["contracts"]) if f else "-",
                    f"{f['pnl'] / f['contracts'] * 100:+.1f}¢" if f else "-",
                    f"{drivers.pct(f['lost'])} ({drivers.pct(f['breakeven'])})" if f else "-",
                    (f"{r['t']:+.1f}" + ("*" if r["sig"] else "")) if r["t"] is not None else "-",
                    money(r[7]["pnl"]) if r[7] else "-", money(r[1]["pnl"]) if r[1] else "-"])
    return out if len(out) > 1 else []


def cut_note(a: Optional[dict], which: str) -> str:
    if which == "hour":
        return "day-of cutoffs 14:05 UTC East + Louisville, 15:05 UTC the rest (09:05 / 10:05 ET in winter)"
    m = (a or {}).get("wx_mult") or {}
    note = "the order's rain flag (the run's NWS forecast mentions rain)"
    if m.get(True) is not None and m.get(False) is not None and (m[True] != 1 or m[False] != 1):
        note += f"; sized rain x{m[True]:g}, dry x{m[False]:g}"
    return note


def city_rows(s: dict) -> List[List[str]]:
    y = s["yesterday"]
    out = [["City", "30 days", "W-L", "7 days", f"{y:%b %d}"]]
    for c in s["cities"]:
        out.append([c["name"], _pnl(c["d30"]), _wl(c["d30"]), _pnl(c["d7"]),
                    _pnl(c["d1"], c["pending"] if c["d1"] is None else 0)])
    return out if len(out) > 1 else []


def mkt_table(rows: List[dict]) -> List[List[str]]:
    out = [["City", "Band", "Fcst", "Actual", "Contracts @ price", "P&L"]]
    for r in rows:
        out.append([city_name(r["city_abv"]), band(r["band"]),
                    f"{r['forecast']:.1f}°" if r.get("forecast") is not None else "-",
                    f"{r['actual']:.0f}°" if r.get("actual") is not None else "-",
                    f"{ct(r['n'])} @ {r['avg']:.1f}¢" if r["avg"] is not None else "-",
                    money(r["pnl"]) if r["settled"] else "pending"])
    return out if len(out) > 1 else []


def _html_table(rows: List[List[str]], total: Optional[List[str]] = None) -> str:
    if not rows:
        return ""
    head = "".join(f'<th style="{TH}{"text-align:left" if i == 0 else ""}">{escape(x)}</th>'
                   for i, x in enumerate(rows[0]))

    def tr(r, extra=""):
        return "<tr>" + "".join(
            f'<td style="{TD}{extra}{"text-align:left" if i == 0 else ""}'
            f'{";color:#cf222e" if x.startswith("-$") else ";color:#1a7f37" if x.startswith(("$", "+$")) and x not in ("$0.00",) else ""}'
            f'{";color:#999;font-style:italic" if x == "pending" else ""}">{escape(x)}</td>'
            for i, x in enumerate(r)) + "</tr>"
    body = "".join(tr(r) for r in rows[1:])
    if total:
        body += tr(total, "border-top:2px solid #333;font-weight:600;")
    return f'<table style="border-collapse:collapse;margin:0 0 4px">{"<tr>" + head + "</tr>"}{body}</table>'


def _text_table(rows: List[List[str]], total: Optional[List[str]] = None) -> str:
    if not rows:
        return ""
    rows = rows + ([total] if total else [])
    w = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(x.ljust(w[i]) if i == 0 else x.rjust(w[i]) for i, x in enumerate(r))
                     for r in rows)


def _mkt_total(s: dict, rows: List[dict]) -> Optional[List[str]]:
    ya = s["day_rows"][0]["agg"]
    if not ya or len(rows) < 2:
        return None
    return ["Total", "", "", "", f"{ct(ya['contracts'])} @ {ya['avg']:.1f}¢", money(ya["pnl"])]


def _filled_line(s: dict, a: Optional[dict]) -> str:
    ba = ((a or {}).get("windows") or {}).get(1, {}).get("bids_all") if a else None
    n = len(s["y_markets"])
    if not n:
        return ""
    cities = s["day_rows"][0]["cities"]
    return (f"{n} market{'s' if n != 1 else ''} filled in {cities} cit{'ies' if cities != 1 else 'y'}"
            + (f", of {ba['markets']} bid" if ba else "") + ".")


def render_html(s: dict, a: Optional[dict], data: dict) -> str:
    y = s["yesterday"]
    sb = scoreboard(s, a)
    sb_html = ('<table style="border-collapse:collapse;margin:0 0 4px"><tr>'
               + "".join(f'<th style="{TH}{"text-align:left" if i == 0 else ""}">{escape(t)}</th>'
                         for i, (t, _) in enumerate(sb[0])) + "</tr>"
               + "".join("<tr>" + "".join(
                   f'<td style="{TD}{"text-align:left" if i == 0 else ""};color:{_col(v) if i else "#222"}'
                   f'{";font-weight:600" if r[0][0] == "P&L" and i else ""}">{escape(t)}</td>'
                   for i, (t, v) in enumerate(r)) + "</tr>" for r in sb[1:]) + "</table>")
    bullets = ""
    if a:
        bullets = ('<ul style="margin:0;padding-left:18px">' + "".join(
            f'<li style="margin:0 0 5px"><b>{escape(h)}:</b> {escape(t)}</li>' for h, t in headlines(s, a))
            + "</ul>")
    mrows = market_rows(s, a)
    warn, info = notes(s, a, data)
    parts = [f'<div style="{FONT}">',
             f'<p style="font-size:15px;margin:0 0 8px"><b>Weather bot (KXHIGH)</b> &mdash; market day '
             f'{y:%a %b %d}</p>',
             f'<p style="margin:0 0 12px;line-height:1.45;max-width:760px">{escape(overall_summary(s, a))}</p>',
             sb_html]
    if bullets:
        parts += [f'<p style="{H}"><b>What happened</b></p>', bullets]
    if mrows:
        parts += [f'<p style="{H}"><b>{y:%b %d} by market</b> <span style="color:#777">'
                  f'{escape(_filled_line(s, a))}</span></p>',
                  _html_table(mkt_table(mrows), _mkt_total(s, mrows))]
    for which in ("hour", "wx"):
        ct_ = cut_rows_table(a, which, y)
        if ct_:
            parts += [f'<p style="{H}"><b>{CUT_TITLES[which]}</b> <span style="color:#777">'
                      f'{escape(cut_note(a, which))}</span></p>', _html_table(ct_)]
    wk = week_rows(a)
    if wk:
        parts += [f'<p style="{H}"><b>Last four weeks</b></p>', _html_table(wk)]
    cr = city_rows(s)
    if cr:
        parts += [f'<p style="{H}"><b>Cities</b> <span style="color:#777">worst 30 days first</span></p>',
                  _html_table(cr)]
    parts += [f'<p style="margin:12px 0 0;color:#cf222e">{escape(w)}</p>' for w in warn]
    parts += [f'<p style="margin:8px 0 0;color:#777;font-size:11px">{escape(n)}</p>' for n in info]
    parts.append("</div>")
    return "\n".join(parts)


def render_text(s: dict, a: Optional[dict], data: dict) -> str:
    y = s["yesterday"]
    out = [f"WEATHER BOT (KXHIGH) - market day {y:%a %b %d}", "",
           textwrap.fill(overall_summary(s, a), 100), "",
           _text_table([[t for t, _ in r] for r in scoreboard(s, a)])]
    if a:
        out += ["", "WHAT HAPPENED"] + [f"- {h}: {t}" for h, t in headlines(s, a)]
    mrows = market_rows(s, a)
    if mrows:
        out += ["", f"{y:%b %d} BY MARKET  {_filled_line(s, a)}",
                _text_table(mkt_table(mrows), _mkt_total(s, mrows))]
    for which in ("hour", "wx"):
        ct_ = cut_rows_table(a, which, y)
        if ct_:
            out += ["", f"{CUT_TITLES[which].upper()} -- {cut_note(a, which)}", _text_table(ct_)]
    wk = week_rows(a)
    if wk:
        out += ["", "LAST FOUR WEEKS", _text_table(wk)]
    cr = city_rows(s)
    if cr:
        out += ["", "CITIES (worst 30 days first)", _text_table(cr)]
    warn, info = notes(s, a, data)
    out += [""] + [f"WARNING: {w}" for w in warn] + info
    return drivers.ascii_text("\n".join(out).rstrip() + "\n")


def subject_line(s: dict, data: Optional[dict] = None) -> str:
    data = data or {}
    r = s["day_rows"][0]
    a = r["agg"]
    if a:
        head = f"{money(a['pnl'])} ({a['wins']}-{a['losses']})" + (
            f" +{r['pending']} pending" if r["pending"] else "")
    else:
        head = f"{r['pending']} pending" if r["pending"] else "no trades"
    t7 = (s["total_7"] or {"pnl": 0.0})["pnl"]
    t30 = (s["total"] or {"pnl": 0.0})["pnl"]
    flags = []
    if data.get("kalshi_ok") is False:
        flags.append("fills unverified")
    if s["failed_checks"]:
        flags.append("check failed")
    return (f"Weather {s['yesterday']:%b %d}: {head} | 7d {money(t7)} | 30d {money(t30)}"
            + "".join(f" | {f}" for f in flags))


# ------------------------------------------------------------- I/O

def bq_range(sql: str, start: dt.date, end: dt.date) -> List[dict]:
    os.environ.setdefault("CLOUDSDK_PYTHON", r"C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe")
    from google.cloud import bigquery
    client = bigquery.Client(project=hp.PROJECT, location=hp.LOCATION)
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("s", "DATE", start),
        bigquery.ScalarQueryParameter("e", "DATE", end)])
    return [dict(r.items()) for r in client.query(sql, job_config=cfg, location=hp.LOCATION).result()]


def kalshi_get(path: str, params: dict, prefer: Optional[str] = None):
    sys.path.insert(0, KL_DIR)
    from kalshi_reads import kalshi_get as get
    return get(path, params, prefer=prefer) if prefer else get(path, params)


def market_meta(tickers) -> Dict[str, dict]:
    """Kalshi's market records (strike_type, result), single-market reads."""
    meta = {}
    for t in sorted(tickers):
        try:
            m = kalshi_get(f"/markets/{t}", {}, prefer="public")["market"]
            meta[t] = {"strike_type": m.get("strike_type") or "", "result": m.get("result") or "",
                       "settlement_value": m.get("settlement_value_dollars")}
        except Exception as e:  # noqa: BLE001
            print(f"meta: {t} unread ({type(e).__name__})")
    return meta


def _num(v, scale: float = 1.0) -> Optional[float]:
    try:
        return float(v) * scale
    except (TypeError, ValueError):
        return None


def api_fill_row(f: dict, coid_by_order: Dict[str, str]) -> dict:
    """A Kalshi fills-API fill as the KXHIGH_fills_clean row fetch() reads, the
    way high_temp_monitoring.py loads it: the raw yes/no prices as Kalshi gives
    them, the bot's client_order_id by its order_id in KXHIGH_orders.
    side / action in the customer view the loader's client gives them
    (KalshiClientsBaseV2ApiKey_FIXED._customer_side_action): Kalshi's V2 fills
    report the YES-book leg (a NO buy reads action=sell, book_side=ask), so
    the outcome bought is outcome_side, a buy iff yes<->bid / no<->ask."""
    side, action = str(f.get("side") or "").lower(), str(f.get("action") or "buy").lower()
    outcome, book = f.get("outcome_side"), f.get("book_side")
    if outcome in ("yes", "no") and book in ("bid", "ask"):
        side, action = outcome, ("buy" if (outcome == "yes") == (book == "bid") else "sell")
    yes = _num(f.get("yes_price_dollars"))
    no = _num(f.get("no_price_dollars"))
    n = _num(f.get("count_fp"))
    ts = f.get("ts")
    if ts:
        when = dt.datetime.fromtimestamp(int(ts), UTC)
    else:
        when = dt.datetime.fromisoformat(str(f.get("created_time")).replace("Z", "+00:00"))
    return {"fill_id": f["fill_id"],
            "client_order_id": coid_by_order.get(str(f.get("order_id") or "")),
            "market_ticker": f.get("market_ticker") or f.get("ticker"),
            "side": side, "action": action,
            "filled_count": n if n is not None else (_num(f.get("count")) or 0.0),
            "raw_yes_price_dollars": yes if yes is not None else _num(f.get("yes_price"), 0.01),
            "raw_no_price_dollars": no if no is not None else _num(f.get("no_price"), 0.01),
            "fee_cost_dollars": _num(f.get("fee_cost")) or 0.0, "fill_ts": when}


def kalshi_fills(since_ts: int) -> Optional[List[dict]]:
    """The account's KXHIGH fills since `since_ts` (Kalshi's fills API,
    read-only); None when it cannot be read."""
    out, cur = [], None
    try:
        for _ in range(200):
            p = {"min_ts": since_ts, "max_ts": int(time.time()), "limit": 1000}
            if cur:
                p["cursor"] = cur
            js = kalshi_get("/portfolio/fills", p)
            fs = js.get("fills") or []
            out += [f for f in fs if f.get("fill_id")
                    and str(f.get("market_ticker") or f.get("ticker") or "").startswith("KXHIGH")]
            cur = js.get("cursor")
            if not cur or not fs:
                break
    except Exception as e:  # noqa: BLE001
        print(f"kalshi fills: unread ({type(e).__name__})")
        return None
    return out


def bot_order_ids(start: dt.date, end: dt.date, query=None) -> Dict[str, str]:
    """Kalshi order_id -> the bot's client_order_id (KXHIGH_orders, written by
    the trading runs as they place)."""
    ds = f"`{hp.PROJECT}.{hp.DATASET}"
    rows = (query or bq_range)(f"""
            SELECT kalshi_order_id, client_order_id FROM {ds}.KXHIGH_orders`
            WHERE created_at BETWEEN DATETIME(DATE_SUB(@s, INTERVAL 3 DAY)) AND DATETIME(DATE_ADD(@e, INTERVAL 2 DAY))
              AND kalshi_order_id IS NOT NULL AND client_order_id IS NOT NULL""", start, end)
    return {str(r["kalshi_order_id"]): str(r["client_order_id"]) for r in rows}


def live_days(days: List[dt.date], today: Optional[dt.date] = None) -> List[dt.date]:
    """The market days BigQuery's evening load may not have reached yet: the
    last LIVE_DAYS before today (ET), oldest first."""
    today = today or dt.datetime.now(ET).date()
    return sorted(d for d in days if today - dt.timedelta(days=LIVE_DAYS) <= d < today)


def complete_fills(live: List[dt.date], fills, api: Optional[List[dict]],
                   query=None) -> Tuple[Dict[dt.date, int], set]:
    """Adds to `fills` (by market day) every KXHIGH fill on the `live` market
    days that Kalshi has and BigQuery does not; returns how many per day and
    their fill_ids."""
    live = sorted(live)
    code_day = {"-" + hp.date_code(d) + "-": d for d in live}
    have = {f["fill_id"] for d in live for f in fills.get(d, [])}
    new = []
    for f in api or []:
        t = str(f.get("market_ticker") or f.get("ticker") or "")
        d = next((day for c, day in code_day.items() if c in t), None)
        if d is not None and f["fill_id"] not in have:
            have.add(f["fill_id"])
            new.append((d, f))
    added: Dict[dt.date, int] = defaultdict(int)
    if new:
        coid = bot_order_ids(live[0], live[-1], query)
        for d, f in new:
            fills[d].append(api_fill_row(f, coid))
            added[d] += 1
    return dict(added), {f["fill_id"] for _, f in new}


def kalshi_highs(day: dt.date, abvs) -> Dict[str, Tuple[str, float]]:
    """{city_abv: (city, high)} from each city's settled KXHIGH markets'
    expiration_value -- the CLI high Kalshi settled on."""
    out = {}
    for abv in sorted(abvs):
        try:
            ev = kalshi_get(f"/events/KXHIGH{abv}-{hp.date_code(day)}",
                            {"with_nested_markets": "true"}, prefer="public")
        except Exception:  # noqa: BLE001
            continue
        e = ev.get("event", ev)
        for m in e.get("markets") or ev.get("markets") or []:
            v = _num(m.get("expiration_value"))
            if v is not None and str(m.get("result") or "").lower() in ("yes", "no"):
                out[abv] = (city_name(abv), v)
                break
    return out


def add_kalshi_highs(day: dt.date, abvs, acts, data) -> None:
    """The highs Kalshi settled on, for cities BigQuery has none for."""
    got = kalshi_highs(day, set(abvs) - set(acts.get(day, {})))
    if got:
        acts[day].update(got)
        data["highs_added"][day] = data["highs_added"].get(day, 0) + len(got)


def fetch(days: List[dt.date], data: Optional[dict] = None, as_if_unloaded: bool = False):
    """{day: fills}, {day: settlements}, {day: actuals}, meta -- the inputs of
    high_temp_digest_pnl.build() for every day; `data` (when given) is filled
    with what came from Kalshi. as_if_unloaded drops BigQuery's rows for the
    days Kalshi completes first (a check of the Kalshi path)."""
    start, end = days[-1], days[0]
    ds = f"`{hp.PROJECT}.{hp.DATASET}"
    fills, setts, acts = defaultdict(list), defaultdict(list), defaultdict(dict)
    for r in bq_range(f"""
            SELECT event_date, fill_id, client_order_id, market_ticker, side, action, filled_count,
                   raw_yes_price_dollars, raw_no_price_dollars, fee_cost_dollars, fill_ts
            FROM {ds}.KXHIGH_fills_clean` WHERE event_date BETWEEN @s AND @e""", start, end):
        fills[r.pop("event_date")].append(r)
    for r in bq_range(f"""
            SELECT event_date, market_ticker, result, revenue_dollars, yes_total_cost_dollars,
                   no_total_cost_dollars, fee_cost_dollars
            FROM {ds}.KXHIGH_settlements_clean` WHERE event_date BETWEEN @s AND @e""", start, end):
        setts[r.pop("event_date")].append(r)
    for r in bq_range(f"""
            SELECT event_date, city_abv, city, high_temp_f FROM {ds}.KXHIGH_cli_readings`
            WHERE event_date BETWEEN @s AND @e
            QUALIFY ROW_NUMBER() OVER (PARTITION BY event_date, city_abv ORDER BY fetched_at DESC) = 1""",
                         start, end):
        acts[r["event_date"]][r["city_abv"]] = (r["city"], r["high_temp_f"])
    # the newest days BigQuery's evening load may not have reached, from Kalshi
    data = data if data is not None else {}
    data.update({"kalshi_ok": None, "added": {}, "api_fill_ids": set(), "highs_added": {}})
    live = live_days(days)
    if as_if_unloaded:
        for d in live:
            fills.pop(d, None), setts.pop(d, None), acts.pop(d, None)
    if live:
        since = int(dt.datetime(live[0].year, live[0].month, live[0].day, tzinfo=ET).timestamp()) - 86400
        api = kalshi_fills(since)
        data["kalshi_ok"] = api is not None
        if api is not None:
            data["added"], data["api_fill_ids"] = complete_fills(live, fills, api)
        for d in live:
            if d in data["added"] or not acts.get(d):
                add_kalshi_highs(d, set(CITY_NAMES), acts, data)
    # Kalshi's record: a market BigQuery has no result for yet, and the tails'
    # direction for yesterday's by-market table (as the digest reads it)
    settled = {s["market_ticker"] for d in days for s in setts[d]
               if str(s.get("result") or "").lower() in ("yes", "no")}
    need = set()
    for d in days:
        for f in fills[d]:
            t = f["market_ticker"]
            if t not in settled or (d == end and hp.parse_ticker(t)[1] != "B"):
                need.add(t)
    return fills, setts, acts, market_meta(need)


def build_all(days, fills, setts, acts, meta) -> Dict[dt.date, dict]:
    built = {}
    for d in days:
        if not fills.get(d):
            continue
        imm_ids, seen = hp.load_imm_fill_ids(d)
        built[d] = hp.build(d, fills[d], setts.get(d, []), acts.get(d, {}), meta, imm_ids, seen)
    return built


def analysis(days, per_day, built, fills, acts, data, query=None) -> Optional[dict]:
    """weather_pnl_drivers.analyze() over the email's own inputs, the highs
    read from Kalshi included; None (the reason in data) if it fails."""
    extra = {(d, abv): float(v[1]) for d in data.get("highs_added", {})
             for abv, v in acts.get(d, {}).items() if v[1] is not None}
    try:
        return drivers.analyze(days, per_day, built, drivers.fetch_inputs(
            days, fills, query or bq_range, extra_actuals=extra,
            api_fill_ids=data.get("api_fill_ids") or set()))
    except Exception as e:  # noqa: BLE001
        data["drivers_error"] = f"{type(e).__name__}: {e}"
        print(f"what happened: not built ({data['drivers_error']})")
        return None


def unsettled_bot_tickers(built: Dict[dt.date, dict], day: dt.date) -> List[str]:
    s = built.get(day)
    if not s:
        return []
    return sorted({m["ticker"] for m in s["markets"]
                   if m["owner"] == "bot" and m["status"] != "settled"})


def send(subject: str, html: str, text: str) -> bool:
    frm, pw = setting("ALERT_EMAIL_FROM"), setting("ALERT_EMAIL_PASSWORD")
    to = setting("ALERT_EMAIL_TO") or frm
    if not frm or not pw:
        print("send: ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD not configured")
        return False
    msg = MIMEMultipart("alternative")
    msg["Subject"], msg["From"], msg["To"] = subject, frm, to
    msg.attach(MIMEText(text, "plain", "utf-8"))
    msg.attach(MIMEText(html, "html", "utf-8"))
    rcpt = [r.strip() for r in to.split(",") if r.strip()]
    for i in range(SEND_TRIES):
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as srv:
                srv.login(frm, pw)
                srv.sendmail(frm, rcpt, msg.as_string())
            print(f"send: ok ({len(rcpt)} recipient(s))")
            return True
        except Exception as e:  # noqa: BLE001
            print(f"send: try {i + 1} failed: {type(e).__name__}")
            if i + 1 < SEND_TRIES:
                time.sleep(SEND_WAIT)
    print("send: FAILED")
    return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The weather bot's (KXHIGH) morning email.")
    ap.add_argument("--day", help="the last market day (default: yesterday, ET)")
    ap.add_argument("--dry", action="store_true", help="print the subject and text, no email")
    ap.add_argument("--test", action="store_true", help="send now with [TEST] in the subject")
    ap.add_argument("--force", action="store_true", help="send even if already sent")
    ap.add_argument("--no-wait", action="store_true", help="do not wait for yesterday to settle")
    ap.add_argument("--as-if-unloaded", action="store_true",
                    help="drop BigQuery's rows for the newest days (as if its load had not run)")
    ap.add_argument("--html", help="also write the page to this file")
    a = ap.parse_args(argv)

    today = dt.datetime.now(ET).date()
    y = dt.date.fromisoformat(a.day) if a.day else today - dt.timedelta(days=1)
    days = [y - dt.timedelta(days=i) for i in range(DAYS)]   # newest first
    os.makedirs(OUT_DIR, exist_ok=True)
    marker = os.path.join(OUT_DIR, f"sent_{y.isoformat()}.txt")
    if not (a.dry or a.test or a.force) and os.path.exists(marker):
        print(f"already sent for {y} ({marker})")
        return 0

    print(f"{dt.datetime.now(ET):%Y-%m-%d %H:%M} ET: market days {days[-1]} .. {y}")
    data: dict = {}
    fills, setts, acts, meta = fetch(days, data, as_if_unloaded=a.as_if_unloaded)
    for d, n in sorted(data["added"].items()):
        print(f"kalshi: {n} fill(s) on {d}'s markets not in BigQuery yet, read from Kalshi")
    if data["kalshi_ok"] is False:
        print("kalshi: fills unread -- days BigQuery has not loaded may be incomplete")
    built = build_all(days, fills, setts, acts, meta)
    wait = not (a.dry or a.no_wait)
    for i in range(SETTLE_WAIT_TRIES if wait else 0):
        open_ = unsettled_bot_tickers(built, y)
        if not open_:
            break
        print(f"{len(open_)} of {y}'s markets not final yet ({', '.join(open_)}); waiting 5 min")
        time.sleep(SETTLE_WAIT_SECS)
        meta.update(market_meta(open_))
        if y in data["highs_added"]:
            add_kalshi_highs(y, {hp.parse_ticker(t)[0] for t in open_}, acts, data)
        built = build_all(days, fills, setts, acts, meta)

    per_day = split_days(days, built)
    s = summarize(days, per_day)
    an = analysis(days, per_day, built, fills, acts, data)
    subject = ("[TEST] " if a.test else "") + subject_line(s, data)
    text = render_text(s, an, data)
    html = render_html(s, an, data)
    if a.html:
        with open(a.html, "w", encoding="utf-8") as f:
            f.write(html)
    if a.dry:
        print(subject)
        print(text)
        return 0
    if not send(subject, html, text):
        return 1
    if not a.test:
        with open(marker, "w", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now(dt.timezone.utc).isoformat()} {subject}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
