"""The dashboard's first-screen cards that come from the daily review's books
(Jack 2026-12-28: "Do all", to "Put the farm's numbers on the first screen":
the capital map and the review's open decisions were only in the morning
email).

    cards(dash_dir) -> {"capital": {...} | None, "decisions": {...} | None}

Both are worked out by imm_review itself (capital_map, ledger_state), so the
page and the review can never disagree, and each is kept in
DASH_DIR/cache/review_cards.json until what it reads changes:

  * capital: every account position on the portfolio digest's newest 07:00 ET
    snapshot, by engine, the IMM's by whether a program pays the market at
    that hour. Re-read when a newer snapshot appears (once a day, ~4 s: it
    streams Kalshi's 90 MB program list).
  * decisions: the review ledger's findings still waiting for Jack's word
    (status "proposed"), P1 first. Re-read when ledger.jsonl changes.

imm_dashboard_light.py calls this once per build, in its own short process;
the bot never imports it. A card that cannot be read is left out and the
reason printed: the rest of the page goes out. IMM_DASH_CARDS=0 turns both
off. Read-only: no Kalshi call, nothing written but the cache file.

    scoreboard(dash_dir) -> {"paid", "tax", "firm", "limits", "opens"}

The farm's scoreboard (Jack 2026-12-28: "Build all", to the metrics the page
lacked). Each is None when it cannot be read; IMM_DASH_SCOREBOARD=0 turns all
five off:

  * paid: Kalshi's credits against the estimate for the periods they paid
    (imm_reward_recon's reward_calibration.json: 28 days, and from the next
    07:50 ET pull the newest pay day and the last 7). MEASURED against
    MODELLED, matched by period, never day against day.
  * tax: trading loss as a share of rewards over 7 and 28 days to yesterday,
    as measured and without the losses tagged as incidents
    (imm_review.tax_split). Re-read when the day or the registry changes.
    With it, "rules": whether each ruled incident's loss came back since its
    rule went live (imm_review.rules_since; IMM_DASH_RULES=0 leaves it out).
  * fam: the review's family file over 7 days beside 28, with the weeks that
    lost 90% of their rewards or more, and the edge watch
    (imm_review.family_brief). With it, "series": what is inside each family,
    from the day archives (imm_review.family_series; IMM_DASH_FAM_SERIES=0
    leaves it out). Re-read when the day or the family file changes.
  * firm: the profit run-rate against the baseline and the working milestone,
    and the risk line: drawdown from the peak, worst day and days green in 30
    (imm_review.firm_brief). Re-read when the balance history or the plan
    changes.
  * limits: the risk daemon's newest reading of the resting orders against
    the account (its limit 2) and of the largest name's bids (limit 5).
  * opens: which sections were opened over the last 7 days (serve.log's
    `open` lines), so a section is cut on what was read, not on a guess.
"""
import glob
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_NAME = "review_cards.json"
SNAP_RE = re.compile(r"pf_snapshot_(\d{4}-\d{2}-\d{2})\.json$")
TOP_DECISIONS = 3
TOP_FAMILIES = 3
TITLE_CHARS = 120
PRIORITY = {"P1": 0, "P2": 1, "P3": 2}
CALIB_NAME = "reward_calibration.json"
RISK_DIR = "risk"                       # run-logs/risk, beside the bot's status folder
TAX_DAYS = (7, 28)
PAID_GAP_ROWS = 4                       # series named each way under "paid against modeled"
PAID_GAP_MIN_USD = 5.0                  # a series paid within this of its estimate is not named
FAMILY_DAILY = "family_daily.csv"       # the daily review's family-by-day file, beside its incidents.json
CARD_V = 2                              # in the tax and family cache keys: a new shape is read again at once
SERIES_KEYS = ("name", "pnl", "pnl_carry", "rew", "cts", "pnl_long", "rew_long")   # the page works out the rest
RULE_BARS = (("cts", "RULES_SINCE_MIN_CTS"), ("usd", "RULES_SINCE_RECUR_USD"), ("x", "RULES_SINCE_RECUR_X"))
LIMITS_TAIL_BYTES = 400_000             # one line is ~20 KB
LIMITS_MAX_AGE_S = 1800.0
OPENS_DAYS = 7
OPENS_TAIL_BYTES = 4_000_000
OPEN_RE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\dZ) (open|seen) \S+ ?([a-z]{2,12})?", re.M)


def on() -> bool:
    return os.environ.get("IMM_DASH_CARDS", "1").strip() != "0"


def _load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path: str, d: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, separators=(",", ":"))
    os.replace(tmp, path)


def newest_snapshot(snap_dir: str):
    """The newest ET day with a portfolio snapshot, or None."""
    days = [m.group(1) for m in (SNAP_RE.search(p) for p in glob.glob(os.path.join(snap_dir, "pf_snapshot_*.json"))) if m]
    return max(days) if days else None


def capital_card(cm: dict):
    """imm_review.capital_map's answer cut to what the card draws, or None."""
    if not isinstance(cm, dict) or cm.get("off") or cm.get("error") or not cm.get("rows"):
        return None
    rows = [{"key": g["key"], "label": g["label"], "markets": g["markets"], "cost": g["cost"], "value": g["value"]}
            for g in cm["rows"] if g.get("markets")]
    return {"d": cm.get("d"), "asof": cm.get("asof"), "rows": rows, "value": cm.get("value"),
            "gap": cm.get("gap"), "cash": cm.get("cash"), "released": cm.get("released"),
            "account_value": cm.get("account_value"),
            "idle": [{"family": x["family"], "value": x["value"], "markets": x["markets"]}
                     for x in (cm.get("idle_families") or [])[:TOP_FAMILIES]]}


def decisions_card(state: dict):
    """The ledger's findings waiting for Jack's word: how many, and the first few (P1 first, newest first)."""
    wait = [r for r in (state or {}).values() if isinstance(r, dict) and r.get("status") == "proposed"]
    wait.sort(key=lambda r: str(r.get("id") or ""), reverse=True)
    wait.sort(key=lambda r: PRIORITY.get(str(r.get("severity") or ""), 9))
    return {"n": len(wait), "p1": sum(1 for r in wait if r.get("severity") == "P1"),
            "top": [{"id": r.get("id"), "p": r.get("severity") or "", "title": str(r.get("title") or "")[:TITLE_CHARS]}
                    for r in wait[:TOP_DECISIONS]]}


def scoreboard_on() -> bool:
    return on() and os.environ.get("IMM_DASH_SCOREBOARD", "1").strip() != "0"


def et_today(now: float = None) -> str:
    """The ET date now, as the rest of the repo reads it (pytz)."""
    import pytz                                         # noqa: PLC0415
    t = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc)
    return t.astimezone(pytz.timezone("America/New_York")).date().isoformat()


def paid_card(calib: dict):
    """reward_calibration.json's paid-against-estimate windows, shortest first, or None."""
    if not isinstance(calib, dict):
        return None
    wins = []
    for r in list(calib.get("recent_short") or []) + [calib.get("recent")]:
        if isinstance(r, dict) and r.get("days") and r.get("est") is not None and r.get("paid") is not None:
            wins.append({k: r.get(k) for k in ("days", "from", "to", "paid", "est", "n_paid", "n_est", "ratio")})
    if not wins:
        return None
    wins.sort(key=lambda r: r["days"])
    out = {"through": calib.get("ledger_through"), "at": calib.get("generated_at"), "wins": wins}
    gaps = paid_gaps((calib.get("recent") or {}).get("series"))
    if gaps:
        out["gaps"] = dict(gaps, days=(calib.get("recent") or {}).get("days"))
    return out


def paid_gaps(series, rows: int = PAID_GAP_ROWS, least: float = PAID_GAP_MIN_USD):
    """The series Kalshi paid furthest under and over the estimate, in $, from
    the calibration's by-series totals of its longest window (Jack 2026-12-28:
    "1-5", to "showing the worst few would tell you where the model is
    wrong"). None with no series."""
    if not isinstance(series, dict) or not series:
        return None
    got = []
    for s, v in series.items():
        if not isinstance(v, dict) or v.get("paid") is None or v.get("est") is None:
            continue
        got.append({"series": s, "paid": round(float(v["paid"]), 2), "est": round(float(v["est"]), 2),
                    "gap": round(float(v["paid"]) - float(v["est"]), 2),
                    "n_paid": v.get("n_paid"), "n_est": v.get("n_est")})
    if not got:
        return None
    got.sort(key=lambda r: (r["gap"], r["series"]))
    return {"n": len(got),
            "less": [r for r in got[:rows] if r["gap"] <= -least],
            "more": [r for r in got[::-1][:rows] if r["gap"] >= least],
            "within": sum(1 for r in got if abs(r["gap"]) < least)}


def tax_card(tx_by_days: dict, day: str):
    """imm_review.tax_split's answers cut to the scoreboard's line, or None."""
    wins = []
    for n in sorted(tx_by_days):
        tx = tx_by_days[n]
        if not isinstance(tx, dict) or not tx.get("days_read") or tx.get("tax") is None:
            continue
        inc = tx.get("incidents") or {}
        wins.append({"days": n, "days_read": tx["days_read"], "tax": tx["tax"], "tax_ex": tx.get("tax_ex"),
                     "rew_day": tx.get("rew_day"), "pnl_day": tx.get("pnl_day"),
                     "incidents": inc.get("n", 0), "incident_usd": tx.get("incident_usd", 0)})
    return {"to": day, "wins": wins} if wins else None


def rules_on() -> bool:
    return os.environ.get("IMM_DASH_RULES", "1").strip() != "0"


def fam_series_on() -> bool:
    return os.environ.get("IMM_DASH_FAM_SERIES", "1").strip() != "0"


def rules_card(rs: dict, tx: dict = None, rv=None):
    """Did each incident's rule hold (Jack 2026-12-28: "Yes", to the review's
    read of "whether each incident's rule has held since"; the tax cell already
    read the tax with and without the incidents)? imm_review.rules_since's
    verdict on every ruled incident -- its markets' new fills since the rule
    went live -- beside what the incident cost in the tax's longest window
    (tax_split's rows). An incident with a cost there and no rule read is
    listed too: "open" (no rule yet) or "not read". None with neither."""
    rows = [r for r in ((rs or {}).get("rows") or []) if isinstance(r, dict)]
    inc = (tx or {}).get("incidents") or {}
    cost = {str(r.get("id")): r for r in inc.get("rows") or [] if isinstance(r, dict)}
    out = []
    for r in rows:
        a, t, c = r.get("since") or {}, r.get("then") or {}, cost.pop(str(r.get("id")), None) or {}
        out.append({"id": r.get("id"), "title": str(r.get("title") or "")[:TITLE_CHARS], "verdict": r.get("verdict"),
                    "rule_live": r.get("rule_live"), "test": r.get("test"), "next_test": r.get("next_test"),
                    "new": a.get("new"), "cts": a.get("cts"), "c": a.get("c"), "days": a.get("days"),
                    "worst": a.get("worst"), "worst_day": a.get("worst_day"), "c_then": t.get("c"), "usd": c.get("usd")})
    for iid, c in cost.items():
        out.append({"id": iid, "title": str(c.get("title") or "")[:TITLE_CHARS],
                    "verdict": "open" if (c.get("status") or "open") == "open" else "not read",
                    "rule_live": c.get("rule_live"), "usd": c.get("usd")})
    if not out:
        return None
    card = {"to": (rs or {}).get("to"), "days": (tx or {}).get("days"), "n_rules": len(rows),
            "n_cost": inc.get("n", 0), "usd": (tx or {}).get("incident_usd"),
            "bars": {k: getattr(rv, name, None) for k, name in RULE_BARS}, "rows": out}
    for v in ("held", "recurred", "untested", "open"):
        card[v] = sum(1 for r in out if r["verdict"] == v)
    return card


def series_card(fs: dict):
    """imm_review.family_series cut to what the page draws: per family its
    rows (SERIES_KEYS; the page works out new fills, net and the tax), the sum
    of the ones left out, and the family's own sums. None with no family."""
    fams = (fs or {}).get("fams") if isinstance(fs, dict) else None
    if not fams:
        return None
    return {"to": fs.get("to"), "days": fs.get("days"), "long_days": fs.get("long_days"),
            "days_read": fs.get("days_read"), "long_days_read": fs.get("long_days_read"),
            "fams": {f: {"by": g.get("by"), "n": g.get("n"), "other": g.get("other"), "sum": g.get("sum"),
                         "rows": [{k: r.get(k) for k in SERIES_KEYS} for r in g.get("rows") or []]}
                     for f, g in fams.items() if isinstance(g, dict)}}


def limits_card(risk_dir: str, now: float = None, tail: int = LIMITS_TAIL_BYTES):
    """The risk daemon's newest line: the resting orders as a multiple of the
    account (its limit 2), the largest name's bids (limit 5), each with its
    warning line, and the account itself (limit 1: cash + positions at Kalshi's
    last trade on the main account, and its change since the 5am CT roll with
    deposits and withdrawals netted). None when there is no line, or it is over
    LIMITS_MAX_AGE_S old (the daemon's log gets a line every 5 minutes)."""
    now = time.time() if now is None else now
    files = sorted(glob.glob(os.path.join(risk_dir, "shadow_*.jsonl")))
    if not files:
        return None
    with open(files[-1], "rb") as f:
        f.seek(max(0, os.path.getsize(files[-1]) - tail))
        lines = [ln for ln in f.read().decode("utf-8", "replace").splitlines() if ln.strip()]
    row = None
    for ln in reversed(lines):
        try:
            row = json.loads(ln)
            break
        except ValueError:                              # the cut first line, or one still being written
            continue
    if not isinstance(row, dict) or not isinstance(row.get("limits"), dict):
        return None
    ts = row.get("t")                                   # epoch seconds ("ts" is the same instant in ISO)
    if not isinstance(ts, (int, float)) or now - ts > LIMITS_MAX_AGE_S:
        return None
    out = {"ts": round(ts)}
    l2, l5 = row["limits"].get("2_resting_ratio"), row["limits"].get("5_name_bids")
    if isinstance(l2, dict) and l2.get("value") is not None:
        out["resting"] = {k: l2.get(k) for k in ("value", "warn", "trip", "resting_usd", "account_usd", "state")}
    if isinstance(l5, dict) and l5.get("value") is not None:
        out["name"] = {k: l5.get(k) for k in ("value", "warn", "trip", "key", "state")}
    l1 = row["limits"].get("1_account_drop")
    if isinstance(l1, dict) and isinstance(l1.get("account_usd"), (int, float)):
        drop = l1.get("value")                          # baseline less the account now: a gain is negative
        out["account"] = {"usd": l1["account_usd"], "cash": l1.get("cash_usd"), "positions": l1.get("positions_usd"),
                          "chg": round(-drop, 2) if isinstance(drop, (int, float)) else None,
                          "roll": l1.get("roll"), "state": l1.get("state")}
    return out if len(out) > 1 else None


def opens_card(dash_dir: str, now: float = None, days: int = OPENS_DAYS):
    """serve.log's `open <who> <section>` lines over the last `days`: how often
    each section was opened, and the pages drawn in the same stretch (`seen`
    lines), or None with no log. Reads the log's last OPENS_TAIL_BYTES."""
    now = time.time() if now is None else now
    path = os.path.join(dash_dir, "serve.log")
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(max(0, size - OPENS_TAIL_BYTES))
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    lo = datetime.fromtimestamp(now, timezone.utc) - timedelta(days=days)
    floor = lo.strftime("%Y-%m-%d %H:%M:%SZ")
    by, pages, first = {}, 0, None
    for m in OPEN_RE.finditer(text):
        if m.group(1) < floor:
            continue
        if m.group(2) == "seen":
            pages += 1
            continue
        by[m.group(3)] = by.get(m.group(3), 0) + 1
        first = first or m.group(1)[:10]
    return {"days": days, "pages": pages, "by": by, "first": first, "whole": size <= OPENS_TAIL_BYTES}


def scoreboard(dash_dir: str, rv=None, say=print, now: float = None) -> dict:
    """The scoreboard's pieces (the module's head; "fam" = imm_review.family_brief). `rv` is imm_review (a
    test passes its own); it is imported only when the tax or the firm's line
    has to be read again."""
    out = {"paid": None, "tax": None, "firm": None, "limits": None, "opens": None, "fam": None}
    if not scoreboard_on():
        return out
    status_dir = os.path.dirname(os.path.abspath(dash_dir))
    path = os.path.join(dash_dir, "cache", CACHE_NAME)
    cache = _load(path)
    paths = dict(cache.get("paths") or {}) if rv is None else {}
    dirty = False
    box = {"rv": rv}

    def review():
        if box["rv"] is None:
            import imm_review                           # noqa: PLC0415
            box["rv"] = imm_review
        return box["rv"]

    def where(name, find):
        nonlocal dirty
        p = paths.get(name)
        if not p or not os.path.exists(os.path.dirname(p)):
            p = paths[name] = find()
            dirty = True
        return p

    def stamp(p):
        try:
            st = os.stat(p)
            return f"{st.st_mtime_ns}:{st.st_size}"
        except OSError:
            return "none"

    try:
        out["paid"] = paid_card(_load(os.path.join(status_dir, CALIB_NAME)))
    except Exception as e:                              # noqa: BLE001
        say(f"! no paid line: {type(e).__name__}: {e}")

    try:
        today = et_today(now)
        day = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=1)).date()
        key = (f"{day.isoformat()}:{stamp(where('incidents', lambda: review().incidents_path()))}"
               f":{CARD_V}:{int(rules_on())}")
        have = cache.get("tax") or {}
        if have.get("key") != key:
            tx = {n: review().tax_split(day, n) for n in TAX_DAYS}
            card = tax_card(tx, day.isoformat())
            if card and rules_on():
                try:                                    # its own try: the tax line goes out without it
                    card["rules"] = rules_card(review().rules_since(day), tx.get(max(TAX_DAYS)), review())
                except Exception as e:                  # noqa: BLE001
                    say(f"! no rules-held lines: {type(e).__name__}: {e}")
            if card:
                cache["tax"] = have = {"key": key, "card": card}
                dirty = True
            else:
                say(f"! tax line {day}: no day read; keeping {(have.get('card') or {}).get('to') or 'none'}")
        out["tax"] = have.get("card")
    except Exception as e:                              # noqa: BLE001
        say(f"! no tax line: {type(e).__name__}: {e}")
        out["tax"] = (cache.get("tax") or {}).get("card")

    try:
        today = et_today(now)
        key = (f"{today}:{stamp(where('balance', lambda: review().BALANCE_CSV))}"
               f":{stamp(where('northstar', lambda: review().northstar_path()))}")
        have = cache.get("firm") or {}
        if have.get("key") != key:
            card = review().firm_brief(datetime.strptime(today, "%Y-%m-%d").date())
            if card:
                cache["firm"] = have = {"key": key, "card": card}
                dirty = True
            else:
                say("! firm line: no balance rows; keeping the last")
        out["firm"] = have.get("card")
    except Exception as e:                              # noqa: BLE001
        say(f"! no firm line: {type(e).__name__}: {e}")
        out["firm"] = (cache.get("firm") or {}).get("card")

    try:
        today = et_today(now)
        day = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=1)).date()
        src = where("family_daily", lambda: os.path.join(os.path.dirname(review().incidents_path()), FAMILY_DAILY))
        key = f"{day.isoformat()}:{stamp(src)}:{CARD_V}:{int(fam_series_on())}"
        have = cache.get("fam") or {}
        if have.get("key") != key:
            card = review().family_brief(day)
            if card and fam_series_on():
                try:                                    # its own try: the family lines go out without it
                    to = datetime.strptime(card["to"], "%Y-%m-%d").date()
                    card["series"] = series_card(review().family_series(to))
                except Exception as e:                  # noqa: BLE001
                    say(f"! no series under the family lines: {type(e).__name__}: {e}")
            if card:
                cache["fam"] = have = {"key": key, "card": card}
                dirty = True
            else:
                say("! family lines: no row in the review's family file; keeping the last")
        out["fam"] = have.get("card")
    except Exception as e:                              # noqa: BLE001
        say(f"! no family lines: {type(e).__name__}: {e}")
        out["fam"] = (cache.get("fam") or {}).get("card")

    try:
        out["limits"] = limits_card(os.path.join(os.path.dirname(status_dir), RISK_DIR), now)
    except Exception as e:                              # noqa: BLE001
        say(f"! no limits line: {type(e).__name__}: {e}")

    try:
        out["opens"] = opens_card(dash_dir, now)
    except Exception as e:                              # noqa: BLE001
        say(f"! no sections-opened count: {type(e).__name__}: {e}")

    if dirty:
        fresh = _load(path)                             # cards() may have written since this call read it
        for k in ("tax", "firm", "fam"):
            if k in cache:
                fresh[k] = cache[k]
        if rv is None:
            fresh["paths"] = dict(fresh.get("paths") or {}, **paths)
        try:
            _save(path, fresh)
        except OSError as e:
            say(f"! scoreboard not cached: {e!r}")
    return out


def cards(dash_dir: str, rv=None, say=print) -> dict:
    """Both cards, from the cache where what they read has not changed. `rv` is
    imm_review (a test passes its own); `say` takes the one-line reasons.
    imm_review is imported only when a card has to be read again: the cache
    remembers where the snapshots and the ledger are (its ~2 s import would
    otherwise be paid by every 10-minute build)."""
    out = {"capital": None, "decisions": None}
    if not on():
        return out
    path = os.path.join(dash_dir, "cache", CACHE_NAME)
    cache = _load(path)
    paths = dict(cache.get("paths") or {}) if rv is None else {}
    dirty = False
    box = {"rv": rv}

    def review():
        if box["rv"] is None:
            import imm_review                           # noqa: PLC0415
            box["rv"] = imm_review
        return box["rv"]

    try:
        snap_dir = paths.get("snap_dir")
        if not snap_dir or not os.path.isdir(snap_dir):
            snap_dir = paths["snap_dir"] = os.path.dirname(review().BALANCE_CSV)
            dirty = True
        d = newest_snapshot(snap_dir)
        have = cache.get("capital") or {}
        if d and have.get("d") != d:
            t0 = time.time()
            card = capital_card(review().capital_map(d))
            if card:
                cache["capital"] = have = {"d": d, "card": card}
                dirty = True
                say(f"capital card {d}: read in {time.time() - t0:.1f}s")
            else:
                say(f"! capital card {d}: the map did not read; keeping {have.get('d') or 'none'}")
        out["capital"] = have.get("card")
    except Exception as e:                              # noqa: BLE001
        say(f"! no capital card: {type(e).__name__}: {e}")
        out["capital"] = (cache.get("capital") or {}).get("card")

    try:
        led = paths.get("ledger")
        if not led or not os.path.exists(led):
            led = paths["ledger"] = review().ledger_path()
            dirty = True
        st = os.stat(led)
        key = f"{st.st_mtime_ns}:{st.st_size}"
        have = cache.get("decisions") or {}
        if have.get("key") != key:
            cache["decisions"] = have = {"key": key, "card": decisions_card(review().ledger_state())}
            dirty = True
        out["decisions"] = have.get("card")
    except Exception as e:                              # noqa: BLE001
        say(f"! no decisions card: {type(e).__name__}: {e}")
        out["decisions"] = (cache.get("decisions") or {}).get("card")

    if dirty:
        if rv is None:
            cache["paths"] = paths
        try:
            _save(path, cache)
        except OSError as e:
            say(f"! review cards not cached: {e!r}")
    return out
