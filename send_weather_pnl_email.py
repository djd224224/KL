#!/usr/bin/env python3
"""Daily P&L email for the high-temp (KXHIGH) weather bot, made after Jane's
daily P&L email (Documents/kalshi_jane/jane_pnl_email.py, task "JanePnLEmail")
-- Jack 2026-11-30: "also create a version of daily Jane PnL email, for my
weather bot".

Same shape as Jane's: the trailing 30 market days ending yesterday (ET), P&L
by the market's own day (from the ticker: KXHIGHNY-26NOV29-B55.5 -> Nov 29),
settled markets only, each P&L with "markets traded . contracts @ average
price paid" under it, and yesterday market by market. Two differences:

- Jane trades 3 cities; this bot traded 24 in the 30 days to 11/29, so a
  day x city grid would be 26 columns wide. The email has a day table
  (30 rows) and a city table (30 days / last 7 / yesterday) instead.
- This bot shares its Kalshi account with the IMM, which has quoted KXHIGH
  markets since 2026-10-24, so the account's settlement records mix the two.
  The P&L here is the bot's own fills only, each valued at how its market
  settled: high_temp_digest_pnl.build(), the high-temp digest's numbers
  (fills in BigQuery's KXHIGH_fills_clean with an order in KXHIGH_orders;
  IMM and unattributed fills kept apart and named in a footnote).

Checks before it sends:
- Yesterday's fills: the Kalshi fills API's KXHIGH fills for yesterday's
  markets against BigQuery's (loaded by the evening high_temp_monitoring run).
  Fills missing from BigQuery put "fills missing" in the subject.
- Settlement: Kalshi settles KXHIGH at about 07:08 ET (East), 08:07 (Central),
  09:07 (Mountain) and 10:07 (Pacific), so the task runs at 10:15 ET. A bot
  market of yesterday's not final yet is re-read every 5 minutes for up to
  45 minutes; one still open after that shows as pending, outside the P&L.
- The digest's account check (fills sum vs Kalshi's settlement records, the
  netted YES/NO pairs aside), per day: a day that fails is named.

One email per market day (a sent-marker in run-logs/weather-pnl/).

"What drove it" opens the email (weather_pnl_drivers.py; Jack 2026-12-01:
"email should summarize what happened the past day/week/month that drove the
performance e.g. any specific region missed? did overall actuals come in high
or low vs forecast? are we getting filled more expensively or cheaper? is any
city doing poorly and should be adjusted? anything in our trading strategy
need to be adjusted?"): yesterday's biggest markets, the regions, the highs
against the forecast, the prices paid and where the market went after, which
bands fill against the ones that don't, and the cities and splits of the book
tested day by day. If it cannot be built, one line says so and the P&L email
still goes.

    python send_weather_pnl_email.py              # yesterday's email, once
    python send_weather_pnl_email.py --dry        # print the subject and text, no email
    python send_weather_pnl_email.py --day 2026-11-29 --test   # send now, [TEST] in the subject
    python send_weather_pnl_email.py --html out.html --dry     # write the page too

Run by run_weather_pnl_email.ps1 (task "KL weather-pnl-email", 10:15 ET daily).
Email settings: ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD / ALERT_EMAIL_TO
(env, else HKCU\\Environment), as Jane's and KL's other reports.
"""
import argparse
import datetime as dt
import os
import smtplib
import sys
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

KL_DIR = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(KL_DIR, "run-logs", "weather-pnl")
DAYS = 30
SETTLE_WAIT_TRIES = 9          # 9 x 5 min = 45 min after the first read
SETTLE_WAIT_SECS = 300
SEND_TRIES, SEND_WAIT = 3, 60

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


def money(v: float) -> str:
    """Jane's format: -$1.23 / $1.23."""
    return f"-${abs(v):,.2f}" if round(v, 2) < 0 else f"${abs(v):,.2f}"


# ------------------------------------------------------------- aggregation

def agg(rows: List[dict]) -> Optional[dict]:
    """Settled market rows -> {pnl, mkts, contracts, avg (cents), wins, losses};
    None for no rows."""
    if not rows:
        return None
    n = sum(r["yes_ct"] + r["no_ct"] for r in rows)
    cost = sum(r["cost"] for r in rows)
    return {"pnl": sum(r["pnl"] for r in rows), "mkts": len(rows), "contracts": n,
            "avg": (cost / n * 100) if n else None,
            "wins": sum(1 for r in rows if r["pnl"] > 0),
            "losses": sum(1 for r in rows if r["pnl"] <= 0)}


def ct(n: float) -> str:
    """Contracts: whole when whole, else one decimal (fills can be fractional)."""
    return f"{n:,.0f}" if abs(n - round(n)) < 0.05 else f"{n:,.1f}"


def stats_line(a: Optional[dict]) -> str:
    """'3 mkts · 1,250 ct @ 12.3¢' (Jane's)."""
    if not a or not a["contracts"]:
        return ""
    m = f"{a['mkts']} mkt{'s' if a['mkts'] != 1 else ''}"
    return f"{m} · {ct(a['contracts'])} ct @ {a['avg']:.1f}¢"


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
    """Everything the email shows, from split_days()."""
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
            c = by_city[m["city_abv"]]
            if d == y:                                  # (the yesterday column's)
                c["pending"] += 1
    cities = []
    for abv, c in by_city.items():
        cities.append({"abv": abv, "name": city_name(abv), "d30": agg(c["30"]),
                       "d7": agg(c["7"]), "d1": agg(c["1"]), "pending": c["pending"]})
    cities.sort(key=lambda c: (-(c["d30"]["pnl"] if c["d30"] else 0.0), c["name"]))
    y_settled, y_pending, y_others, _ = per_day[y]
    failed_checks = [d for d in days if per_day[d][3] and per_day[d][3]["markets"]
                     and not per_day[d][3]["ok"]]
    return {"days": days, "yesterday": y, "day_rows": day_rows, "total": agg(all_settled),
            "total_7": agg([m for d in days[:7] for m in per_day[d][0]]),
            "cities": cities, "y_markets": sorted(y_settled + y_pending,
                                                  key=lambda m: (m["city"], m["ticker"])),
            "y_pending": len(y_pending), "y_others": y_others, "failed_checks": failed_checks}


# ------------------------------------------------------------- rendering

TD = "padding:4px 10px;text-align:right;border-bottom:1px solid #eee;vertical-align:top;"
TH = "padding:6px 10px;text-align:right;border-bottom:2px solid #333;"
TOP = "border-top:2px solid #333;"
SUB = "font-size:11px;color:#888;font-weight:400;white-space:nowrap"


def pnl_color(v: float) -> str:
    return "#1a7f37" if round(v, 2) > 0 else ("#cf222e" if round(v, 2) < 0 else "#555")


def html_cell(a: Optional[dict], bold: bool = False, extra: str = "", pending: int = 0) -> str:
    w = "font-weight:600;" if bold else ""
    pend = (f'<br><span style="{SUB};font-style:italic">{pending} pending</span>'
            if pending else "")
    if a is None:
        if pending:
            return f'<td style="{TD}{extra}color:#999;font-style:italic">{pending} pending</td>'
        return f'<td style="{TD}{extra}color:#bbb">&ndash;</td>'
    sub = stats_line(a)
    sub = f'<br><span style="{SUB}">{sub}</span>' if sub else ""
    return (f'<td style="{TD}{extra}{w}"><span style="color:{pnl_color(a["pnl"])}">'
            f'{money(a["pnl"])}</span>{sub}{pend}</td>')


def wl(a: Optional[dict]) -> str:
    return f"{a['wins']}&ndash;{a['losses']}" if a else "&ndash;"


def footnotes(s: dict, missing: Optional[List[str]]) -> List[str]:
    notes = []
    o = s["y_others"]
    if o:
        parts = [f"{'IMM' if k == 'imm' else 'unattributed'} {v['fills']} fills in "
                 f"{v['markets']} markets" for k, v in sorted(o.items())]
        notes.append(f"Not counted on {s['yesterday']:%b %d} ({', '.join(parts)}): fills on this "
                     "account that are not this bot's orders (KXHIGH_orders).")
    if missing:
        notes.append(f"WARNING: {len(missing)} of yesterday's KXHIGH fills on Kalshi are not in "
                     "BigQuery yet (KXHIGH_fills_clean, loaded by the evening high_temp_monitoring "
                     "run), so yesterday's P&L is incomplete.")
    if s["failed_checks"]:
        notes.append("WARNING: the account check failed on "
                     + ", ".join(f"{d:%b %d}" for d in s["failed_checks"])
                     + " (fills sum vs Kalshi's settlement records beyond the netted YES/NO pairs):"
                     " fills may be missing from BigQuery on those days.")
    return notes


def render_html(s: dict, missing: Optional[List[str]] = None, drivers_html: str = "") -> str:
    days, y = s["days"], s["yesterday"]
    total = s["total"] or {"pnl": 0.0}
    # by day
    head = (f'<tr><th style="{TH}text-align:left">Day</th><th style="{TH}">P&amp;L</th>'
            f'<th style="{TH}">W&ndash;L</th><th style="{TH}">Cities</th></tr>')
    body = ""
    for r in s["day_rows"]:
        body += (f'<tr><td style="{TD}text-align:left;white-space:nowrap">{r["day"]:%a %b %d}</td>'
                 + html_cell(r["agg"], bold=True, pending=r["pending"])
                 + f'<td style="{TD}">{wl(r["agg"])}</td>'
                 + f'<td style="{TD}">{r["cities"] or "&ndash;"}</td></tr>')
    foot = (f'<tr><td style="{TD}{TOP}text-align:left;font-weight:600">30-day total</td>'
            + html_cell(s["total"], bold=True, extra=TOP)
            + f'<td style="{TD}{TOP}font-weight:600">{wl(s["total"])}</td>'
            + f'<td style="{TD}{TOP}font-weight:600">{len(s["cities"])}</td></tr>')
    day_table = f'<table style="border-collapse:collapse">{head}{body}{foot}</table>'

    # by city
    ch = (f'<tr><th style="{TH}text-align:left">City</th><th style="{TH}">30 days</th>'
          f'<th style="{TH}">Last 7 days</th><th style="{TH}">{y:%a %b %d}</th></tr>')
    cb = ""
    for c in s["cities"]:
        cb += (f'<tr><td style="{TD}text-align:left;white-space:nowrap">{c["name"]}</td>'
               + html_cell(c["d30"], bold=True) + html_cell(c["d7"])
               + html_cell(c["d1"], pending=c["pending"] if c["d1"] is None else 0) + "</tr>")
    cf = (f'<tr><td style="{TD}{TOP}text-align:left;font-weight:600">Total</td>'
          + html_cell(s["total"], bold=True, extra=TOP) + html_cell(s["total_7"], bold=True, extra=TOP)
          + html_cell(s["day_rows"][0]["agg"], bold=True, extra=TOP,
                      pending=s["day_rows"][0]["pending"]) + "</tr>")
    city_table = (f'<p style="font-size:14px;margin:24px 0 8px"><b>By city</b> '
                  f'<span style="color:#555;font-weight:400">(best 30 days first)</span></p>'
                  f'<table style="border-collapse:collapse">{ch}{cb}{cf}</table>') if s["cities"] else ""

    # yesterday by market
    detail = ""
    for m in s["y_markets"]:
        n = m["yes_ct"] + m["no_ct"]
        side = "NO" if m["no_ct"] and not m["yes_ct"] else ("YES" if m["yes_ct"] and not m["no_ct"] else "both")
        avg = f"{m['cost'] / n * 100:.1f}¢" if n else "&ndash;"
        settled = m["status"] == "settled" and m["pnl"] is not None
        res = m["result"] if settled else "pending"
        pnl = (f'<td style="{TD}color:{pnl_color(m["pnl"])}">{money(m["pnl"])}</td>' if settled
               else f'<td style="{TD}color:#999;font-style:italic">pending</td>')
        detail += (f'<tr><td style="{TD}text-align:left">{city_name(m["city_abv"])}</td>'
                   f'<td style="{TD}text-align:left">{m["band"].replace("F", "°")}</td>'
                   f'<td style="{TD}">{side}</td><td style="{TD}">{ct(n)}</td>'
                   f'<td style="{TD}">{avg}</td><td style="{TD}">{res}</td>{pnl}</tr>')
    if detail:
        dh = "".join(f'<th style="{TH}{"text-align:left" if i < 2 else ""}">{h}</th>'
                     for i, h in enumerate(["City", "Market", "Side", "Contracts", "Avg price",
                                            "Result", "P&amp;L"]))
        detail = (f'<p style="font-size:14px;margin:24px 0 8px"><b>{y:%a %b %d} by market</b></p>'
                  f'<table style="border-collapse:collapse"><tr>{dh}</tr>{detail}</table>')
    notes = "".join(f'<p style="margin:12px 0 0;color:{"#cf222e" if n.startswith("WARNING") else "#555"}">'
                    f'{n}</p>' for n in footnotes(s, missing))

    return f"""<div style="font-family:-apple-system,Segoe UI,Arial,sans-serif;font-size:13px;color:#222">
<p style="font-size:15px;margin:0 0 4px"><b>Weather bot KXHIGH P&amp;L</b> &mdash; {days[-1]:%b %d} to {days[0]:%b %d}</p>
<p style="margin:0 0 12px;color:#555">30-day total: <b>{money(total["pnl"])}</b>; last 7 days: <b>{money((s["total_7"] or {"pnl": 0.0})["pnl"])}</b>. By market day, settled markets only, this bot's own fills (the IMM's KXHIGH quoting on the same account is not counted). Under each P&amp;L: markets traded &middot; contracts @ average price paid ("pending" = a market not settled yet, outside the P&amp;L). W&ndash;L = markets won&ndash;lost.</p>
{drivers_html}
{day_table}
{city_table}
{detail}
{notes}
</div>"""


def render_text(s: dict, missing: Optional[List[str]] = None, drivers_text: str = "") -> str:
    def fmt(a, pending=0):
        if a is None:
            return "pending" if pending else "-"
        sub = f" ({ct(a['contracts'])}@{a['avg']:.0f}c)" if a["contracts"] else ""
        return money(a["pnl"]) + sub + (f" +{pending} pending" if pending else "")

    def table(rows):
        widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
        return "\n".join("  ".join(x.rjust(w) if i else x.ljust(w)
                                   for i, (x, w) in enumerate(zip(r, widths))) for r in rows)

    rows = [["Day", "P&L", "W-L", "Cities"]]
    for r in s["day_rows"]:
        a = r["agg"]
        rows.append([r["day"].strftime("%a %b %d"), fmt(a, r["pending"]),
                     f"{a['wins']}-{a['losses']}" if a else "-", str(r["cities"] or "-")])
    t = s["total"]
    rows.append(["30-day total", fmt(t), f"{t['wins']}-{t['losses']}" if t else "-",
                 str(len(s["cities"]))])
    crow = [["City", "30 days", "Last 7 days", s["yesterday"].strftime("%b %d")]]
    for c in s["cities"]:
        crow.append([c["name"], fmt(c["d30"]), fmt(c["d7"]),
                     fmt(c["d1"], c["pending"] if c["d1"] is None else 0)])
    out = ([drivers_text.rstrip("\n"), ""] if drivers_text else []) + [table(rows)]
    if s["cities"]:
        out += ["", table(crow)]
    out += [""] + footnotes(s, missing)
    return "\n".join(out).rstrip() + "\n"


def subject_line(s: dict, missing: Optional[List[str]] = None) -> str:
    y = s["day_rows"][0]
    if y["agg"]:
        y_pnl = money(y["agg"]["pnl"]) + (f" (+{y['pending']} pending)" if y["pending"] else "")
    else:
        y_pnl = "pending" if y["pending"] else "no trades"
    total = (s["total"] or {"pnl": 0.0})["pnl"]
    flag = " | fills missing" if missing else ""
    return f"Weather P&L {s['yesterday']:%b %d}: {y_pnl} | 30d {money(total)}{flag}"


# ------------------------------------------------------------- I/O

def bq_range(sql: str, start: dt.date, end: dt.date) -> List[dict]:
    os.environ.setdefault("CLOUDSDK_PYTHON", r"C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe")
    from google.cloud import bigquery
    client = bigquery.Client(project=hp.PROJECT, location=hp.LOCATION)
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("s", "DATE", start),
        bigquery.ScalarQueryParameter("e", "DATE", end)])
    return [dict(r.items()) for r in client.query(sql, job_config=cfg, location=hp.LOCATION).result()]


def market_meta(tickers) -> Dict[str, dict]:
    """Kalshi's market records (strike_type, result), single-market reads."""
    sys.path.insert(0, KL_DIR)
    from kalshi_reads import kalshi_get
    meta = {}
    for t in sorted(tickers):
        try:
            m = kalshi_get(f"/markets/{t}", prefer="public")["market"]
            meta[t] = {"strike_type": m.get("strike_type") or "", "result": m.get("result") or "",
                       "settlement_value": m.get("settlement_value_dollars")}
        except Exception as e:  # noqa: BLE001
            print(f"meta: {t} unread ({type(e).__name__})")
    return meta


def fetch(days: List[dt.date]):
    """{day: fills}, {day: settlements}, {day: actuals}, meta -- the inputs of
    high_temp_digest_pnl.build() for every day, in three queries."""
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


def build_drivers(days, per_day, built, fills, query=None) -> Tuple[str, str]:
    """The "What drove it" section (weather_pnl_drivers.py) as (html, text).
    It reads more than the P&L does (orders, forecasts, the order book), so a
    failure there leaves one line in its place and the email still goes."""
    try:
        a = drivers.analyze(days, per_day, built,
                            drivers.fetch_inputs(days, fills, query or bq_range))
        return drivers.render_html(a), drivers.render_text(a)
    except Exception as e:  # noqa: BLE001
        msg = f"What drove it: not built today ({type(e).__name__}: {e})"
        print(msg)
        return f'<p style="margin:0 0 12px;color:#cf222e">{escape(msg)}</p>', msg + "\n"


def unsettled_bot_tickers(built: Dict[dt.date, dict], day: dt.date) -> List[str]:
    s = built.get(day)
    if not s:
        return []
    return sorted({m["ticker"] for m in s["markets"]
                   if m["owner"] == "bot" and m["status"] != "settled"})


def missing_fills(day: dt.date, bq_fills: List[dict]) -> Optional[List[str]]:
    """fill_ids of KXHIGH fills on `day`'s markets that Kalshi's fills API has
    and BigQuery does not; None when the API could not be read. The bot trades
    a day's markets from the day before (listing) to the morning after."""
    sys.path.insert(0, KL_DIR)
    from kalshi_reads import kalshi_get
    code = "-" + hp.date_code(day) + "-"
    start = int(dt.datetime(day.year, day.month, day.day, tzinfo=ET).timestamp()) - 86400
    api, cur = set(), None
    try:
        for _ in range(200):
            p = {"min_ts": start, "max_ts": int(time.time()), "limit": 1000}
            if cur:
                p["cursor"] = cur
            js = kalshi_get("/portfolio/fills", p)
            fs = js.get("fills") or []
            for f in fs:
                t = str(f.get("ticker") or f.get("market_ticker") or "")
                if t.startswith("KXHIGH") and code in t and f.get("fill_id"):
                    api.add(f["fill_id"])
            cur = js.get("cursor")
            if not cur or not fs:
                break
    except Exception as e:  # noqa: BLE001
        print(f"fills check: Kalshi fills unread ({type(e).__name__})")
        return None
    return sorted(api - {f["fill_id"] for f in bq_fills})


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
    ap = argparse.ArgumentParser(description="Email the weather bot's daily P&L (Jane's email, for KXHIGH).")
    ap.add_argument("--day", help="the last market day (default: yesterday, ET)")
    ap.add_argument("--dry", action="store_true", help="print the subject and text, no email")
    ap.add_argument("--test", action="store_true", help="send now with [TEST] in the subject")
    ap.add_argument("--force", action="store_true", help="send even if already sent")
    ap.add_argument("--no-wait", action="store_true", help="do not wait for yesterday to settle")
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
    fills, setts, acts, meta = fetch(days)
    built = build_all(days, fills, setts, acts, meta)
    wait = not (a.dry or a.no_wait)
    for i in range(SETTLE_WAIT_TRIES if wait else 0):
        open_ = unsettled_bot_tickers(built, y)
        if not open_:
            break
        print(f"{len(open_)} of {y}'s markets not final yet ({', '.join(open_)}); waiting 5 min")
        time.sleep(SETTLE_WAIT_SECS)
        meta.update(market_meta(open_))
        built = build_all(days, fills, setts, acts, meta)
    missing = missing_fills(y, fills.get(y, []))
    if missing:
        print(f"fills check: {len(missing)} KXHIGH fill(s) for {y} on Kalshi, not in BigQuery")

    per_day = split_days(days, built)
    s = summarize(days, per_day)
    subject = ("[TEST] " if a.test else "") + subject_line(s, missing)
    drivers_html, drivers_text = build_drivers(days, per_day, built, fills)
    text = render_text(s, missing, drivers_text)
    html = render_html(s, missing, drivers_html)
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
