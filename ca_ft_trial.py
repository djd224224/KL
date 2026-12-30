"""THE FOOT TRAFFIC LONGSHOT TRIAL's lister (Jack 2026-12-10: "1-2c only", to
"Build it at up to 5c, $50 a market, with the $300 trial stop?").

The 12/09 band study: 76 Carbon Arc foot traffic markets sat out as
extreme_mid (mid outside the bot's 5-90c band) on $1,494/day of programs. A
1-2c rung on the longshot side of 60 of them modelled ~$249/day; November's
favourite-buying sweeps in those hours put break-even at ~5% of the pool
(the model: ~30%). Both MODELLED. The trial measured it for one program period
(to 12/16), then ran on to 12/31 (Jack 2026-12-14) and to 1/31 (Jack 2026-12-23): every
program period ending by then.

Every 15 min (task "KL ca-ft-trial") this writes the bot's trial list,
run-logs/incentive-mm/ca_cheap_trial.json (incentive_mm CA_TRIAL_FILE), in
the cheap-side list's entry shape; the bot rests the cheap-side book's one
rung on each (cheap_side_quote, its unwinds), stops every trial rung once the
trial's markets hold $300 at cost, and keeps the trial out of its events' caps.

  Scope: Carbon Arc foot traffic monthly series (incentive_mm ca_category
  "foot traffic", the series ending FT: no dailies, no arrays) with a live
  liquidity program ending by --until (the trial's last program end).
  A market LISTS when it is active and not blocked; the bot is flat there and
  rests nothing there (it sits out); no order of yours rests there; its mid
  (the book without the bot's orders) is outside the bot's fresh band
  (incentive_mm MID_BAND_LO..MID_BAND_HI, 5-90c); and a 1-2c rung within
  --max-usd (the bot's IMM_CA_TRIAL_MAX_USD, $100; $50 to 12/23) projects --bar
  ($1.10) by its stop (cheap_scan's
  rung_cands and pick_rung: the bot's own cheap_side_quote; the smallest $
  earning 75% of the best).
  THE MONTH-END STOP (Jack 2026-12-23, with the $100: "add a caveat to only quote 1 week
  before end of the month to limit pickoffs"): a rung stops MONTH_STOP_DAYS (7) before the
  month its market measures ends, or at its program end if that is sooner, held or not. On
  432 settled foot traffic markets (October and November together) the trades that would
  have hit a 1-2c longshot rung cost it $34 a day 14 to 7 days out, $100 a day 7 to 5 days
  out and $125 a day in the last 5, and every one of them lost.
  THE $1 MINIMUM (Jack 2026-12-23: "Yes", to pulling any foot traffic rung that can't reach
  $1 before its stop): Kalshi pays nothing on a market whose program period earns under $1.
  A listed rung whose $ so far this period plus its modelled $ to its stop come to less than
  FLOOR_USD moves to the smallest rung within --max-usd that gets there, or leaves the list.
  The first list under the month-end stop had 33 of its 38 rungs there, $2,620 at risk. Not
  while the bot holds a position: the trial's $300 stop counts the listed markets only.
  A LISTED market stays to its stop while the bot holds a position
  there (as listed). Unheld, it is re-priced each run, and leaves when its
  mid comes back inside the band (normal quoting takes over), no 1-2c rung
  earns, or none reaches THE $1 MINIMUM. A failed read keeps it as it is. Past
  its stop it leaves the list (a held position rides to settlement). From --until
  on the list is empty.

Writes only when a rung changes; each write appends the whole list to
run-logs/ca-ft-trial/list_history.jsonl (the trial email's spans:
send_cheap_report.py --trial). Log: run-logs/ca-ft-trial/lister.log.

THE LONGSHOT TRIAL (--trial ls; Jack 2026-12-14: "Yes, build it", to "Should I
build a second longshot trial on the departures and headliner series (1-2c, $50 a
market, its own $300 stop, skipping markets already decided)?"): the same lister
on incentive_mm LS_TRIAL_SERIES (KXTRUMPADMINLEAVE, KXHEADLINE), writing
run-logs/incentive-mm/longshot_trial.json (LS_TRIAL_FILE; the bot stops its rungs
at its own $300), logging to run-logs/ls-trial/, to LS_UNTIL (12/31 ET). Plus THE
DECIDED GUARD (decided_why, on Kalshi's own market record): a market that carries
a result, closes within DECIDED_CLOSE_DAYS (7), or left the bot's band in the last
24 h (its price 24 h ago inside 5-90c, or a move of DECIDED_MOVE_C (5c)+ since:
news may have landed) is never listed, and leaves the list, held or not (a held
position rides to settlement: no rung buys more of a decided market).
...AND THE OTHER CARBON ARC LONGSHOTS (Jack 2026-12-15: "For other carbon arc
longshots can rest all day"): the longshot trial's scope is the bot's own
(incentive_mm trial_admits "ls"), which with LS_TRIAL_CA also takes every Carbon Arc
series outside this trial's FT monthlies (credit card, the point-of-sale and app
arrays, ad spend), under the same list, guard and $300 stop. They rest all day (no
Carbon Arc series is a nights member). IMM_LS_TRIAL_CA=off in the bot's env drops them.

USAGE:
  python ca_ft_trial.py                 # dry: print what it would list
  python ca_ft_trial.py --write         # write the bot's trial list
  python ca_ft_trial.py --trial ls [--write]    # the longshot trial's
OFF: IMM_CA_CHEAP_TRIAL=off (IMM_LS_TRIAL=off) in the bot's env, or an empty
list; the tasks:
  Unregister-ScheduledTask -TaskName 'KL ca-ft-trial' -Confirm:$false
  Unregister-ScheduledTask -TaskName 'KL ls-trial' -Confirm:$false
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import imm_launcher_env                          # noqa: E402

imm_launcher_env.apply_launcher_env()            # the bot's config, before incentive_mm loads
import cheap_scan as cs                          # noqa: E402  (reads, rung scoring)
import incentive_mm as imm                       # noqa: E402
import payout_floor                              # noqa: E402  (Kalshi's $0.01 minimum)
import imm_quote_gaps as qg                      # noqa: E402  (the batch book read)

OUT_DIR = os.path.join(HERE, "run-logs", "ca-ft-trial")
LOCK = os.path.join(OUT_DIR, "lister.lock")
HISTORY = os.path.join(OUT_DIR, "list_history.jsonl")
UNTIL = "2027-02-01T05:00:00Z"      # the trial's end: 1/31 24:00 ET (Jack 2026-12-23: "Yes", to
                                   # "Should I extend the trial from 12/31 to 1/31?", at $100 a
                                   # market, the $300 stop and THE MONTH-END STOP; it first ran one
                                   # period, to 12/16 05:00Z, then to 12/31, Jack 2026-12-14)
KEYS = ("side", "px", "size", "stop")
LS_UNTIL = "2027-01-01T05:00:00Z"   # THE LONGSHOT TRIAL's own end, 12/31 24:00 ET (Jack
                                   # 2026-12-14: "Yes, build it"; register_ls_trial.ps1's task)
MONTH_STOP_DAYS = float(os.environ.get("IMM_CA_TRIAL_MONTH_STOP_DAYS", "7"))   # THE MONTH-END STOP
                                   # (the foot traffic trial's; 0 = off: to the program end)
FLOOR_USD = float(os.environ.get("IMM_CA_TRIAL_FLOOR_USD", imm.PAYOUT_FLOOR_DOLLARS))   # THE $1
                                   # MINIMUM (the foot traffic trial's; 0 = off)
DECIDED_CLOSE_DAYS = 7.0            # THE DECIDED GUARD: a market closing this soon is the clock's
DECIDED_MOVE_C = 5.0                # ...and one that moved this much in 24 h, news's
BATCH_BOOKS = os.environ.get("IMM_TRIAL_BATCH_BOOKS", "1") != "0"   # read_books: 100 a call


def log(msg: str) -> None:
    line = f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')} {msg}"
    print(line, flush=True)
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(os.path.join(OUT_DIR, "lister.log"), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def in_scope(t: str) -> bool:
    """A Carbon Arc foot traffic MONTHLY market: the category the bot's loader
    admits (CA_TRIAL_CATS) and a series ending FT (no FTD dailies, no arrays): the
    bot's ca_ft_trial_series, which the longshot trial's Carbon Arc scope leaves out."""
    return imm.ca_ft_trial_series(cs.series_of(t))


def ls_in_scope(t: str) -> bool:
    """THE LONGSHOT TRIAL's market: a series the bot's loader admits (LS_TRIAL_SERIES,
    and with LS_TRIAL_CA every other Carbon Arc series than the FT monthlies)."""
    return imm.trial_admits("ls", t)


# each trial's lister: its scope, its list, its log folder, its end, and whether
# THE DECIDED GUARD runs (the foot traffic trial is unchanged)
PROFILES = {
    "ca": {"label": "foot traffic trial", "scope": in_scope, "path": lambda: imm.ca_trial_path(),
           "out": "ca-ft-trial", "until": UNTIL, "decided": False, "task": "KL ca-ft-trial"},
    "ls": {"label": "longshot trial", "scope": ls_in_scope, "path": lambda: imm.ls_trial_path(),
           "out": "ls-trial", "until": LS_UNTIL, "decided": True, "task": "KL ls-trial"},
}


def use(key: str) -> dict:
    """Point the log, the lock and the history at `key`'s trial; its profile."""
    global OUT_DIR, LOCK, HISTORY
    p = PROFILES[key]
    OUT_DIR = os.path.join(HERE, "run-logs", p["out"])
    LOCK = os.path.join(OUT_DIR, "lister.lock")
    HISTORY = os.path.join(OUT_DIR, "list_history.jsonl")
    return p


def _cents(m: dict, k: str):
    """A market record's price in cents (Kalshi's *_dollars field), None when absent."""
    v = m.get(k + "_dollars")
    if v in (None, ""):
        v = m.get(k)
        return None if v in (None, "") else float(v)
    try:
        return float(v) * 100.0
    except (TypeError, ValueError):
        return None


def decided_why(m: dict, now, mid=None) -> str:
    """THE DECIDED GUARD on Kalshi's own market record: why a market is decided or
    may be ("" when not): a result; a close within DECIDED_CLOSE_DAYS; a mid 24 h
    ago inside the bot's band, both sides quoted, with `mid` (now) outside it (it
    left the band since: news may have landed); or, when it traded in the 24 h, a
    move of DECIDED_MOVE_C+ since the price 24 h ago."""
    if not m:
        return ""
    if str(m.get("result") or "").strip():
        return f"result {m.get('result')}"
    close = m.get("close_time")
    if close:
        try:
            days = (cs.ts(close) - now).total_seconds() / 86400
        except (TypeError, ValueError):
            days = None
        if days is not None and days < DECIDED_CLOSE_DAYS:
            return f"closes in {days:.1f} days"
    # the book 24 h ago (both sides quoted): a mid inside the band then, outside now
    # (`mid`, the book without the bot's orders; None, a side empty, reads outside)
    pb, pa = _cents(m, "previous_yes_bid"), _cents(m, "previous_yes_ask")
    if pb and pa and 0 < pb <= pa < 100 and imm.MID_BAND_LO <= (pb + pa) / 2.0 <= imm.MID_BAND_HI \
            and (mid is None or out_of_band(mid)):
        return f"left the band: its mid 24 h ago was {(pb + pa) / 2.0:.1f}c"
    # ...and the tape: a move since the price 24 h ago, only when it traded in the 24 h
    # (a thin longshot's last trade can be weeks old)
    try:
        vol = float(m.get("volume_24h_fp") or m.get("volume_24h") or 0)
    except (TypeError, ValueError):
        vol = 0.0
    last, pl = _cents(m, "last_price"), _cents(m, "previous_price")
    if vol > 0 and last and pl and abs(last - pl) >= DECIDED_MOVE_C - 1e-9:
        return f"moved {last - pl:+.0f}c in 24 h"
    return ""


def active_programs(client, keep, now):
    """{market: {pd, start, end, target, df}}: the liquidity program running NOW
    on each market `keep` accepts (cheap_scan.programs takes the latest-ending
    one, which is the NEXT period once Kalshi posts it ahead)."""
    per = {}
    for p in cs.snp.fetch_programs_raw(client):
        t = p.get("market_ticker") or ""
        if p.get("incentive_type") != "liquidity" or not p.get("end_date") or not p.get("start_date"):
            continue
        if not (cs.ts(p["start_date"]) <= now < cs.ts(p["end_date"])) or not keep(t):
            continue
        per.setdefault(t, []).append(p)
    out = {}
    for t, ps in per.items():
        end = min(cs.ts(p["end_date"]) for p in ps)
        cur = [p for p in ps if cs.ts(p["end_date"]) == end]
        st = min(cs.ts(p["start_date"]) for p in cur)
        days = max((end - st).total_seconds() / 86400, 1 / 24)
        out[t] = {"pd": sum(float(p.get("period_reward") or 0) / 10000 for p in cur) / days,
                  "start": st, "end": end, "target": float(cur[0].get("target_size_fp") or 1000),
                  "df": (cur[0].get("discount_factor_bps") or 5000) / 10000}
    return out


def month_stop(t):
    """THE MONTH-END STOP: MONTH_STOP_DAYS before the month `t` measures ends (00:00 ET on
    the 1st of its ticker's month), or None (off, or no date in the ticker)."""
    me = imm.ca_month_end_utc(t) if MONTH_STOP_DAYS > 0 else None
    return None if me is None else me - timedelta(days=MONTH_STOP_DAYS)


def book_mid(ob, own):
    """The mid of the book without the bot's own orders, in YES cents; None
    when a side is empty (the bot screens that one_sided, not on the band)."""
    y0, n0 = imm.orderbook_levels(ob)
    ye, ne = imm.external_levels(y0, n0, own)
    yb = max((float(p) for p, q in ye if q > 0), default=None)
    nb = max((float(p) for p, q in ne if q > 0), default=None)
    if yb is None or nb is None:
        return None
    return (yb + (100.0 - nb)) / 2.0


def out_of_band(mid) -> bool:
    return mid is not None and not (imm.MID_BAND_LO <= mid <= imm.MID_BAND_HI)


def decide(t, listed, pr, ob, own, own_exact, foreign, held, mid, now, a, step, market=None,
           banked=None, floor_rule=False):
    """(entry or None, why): what the list holds for `t` after this run. With
    `a.decided` (THE LONGSHOT TRIAL), a market THE DECIDED GUARD calls decided
    (decided_why on its `market` record) is off the list, held or not. `banked`:
    the $ earned there so far this period, for THE $1 MINIMUM (None: unknown, no
    test). Once Kalshi's $0.01 minimum covers the period (cheap_scan.day_rate; Jack
    2026-12-30: "Yes"), a new rung needs that $ a day in place of --bar, and with
    `floor_rule` (the trial runs THE $1 MINIMUM) a listed rung under cs.EXIT_FRAC of
    it leaves the list: nothing is topped up to reach a dollar there."""
    hrs = (pr["end"] - max(now, pr["start"])).total_seconds() / 3600
    old = listed.get(t)
    if getattr(a, "decided", False):
        dw = decided_why(market or {}, now, mid)
        if dw:
            return None, f"decided ({dw})"
    if old is not None and abs(held) >= 1:
        if pr.get("month_stop") and cs.ts(old["stop"]) > pr["month_stop"]:
            return dict(old, stop=cs.zs(pr["month_stop"])), "held: kept, to its month-end stop"
        return old, "held: kept as listed to its stop"
    if old is None:
        if t in foreign:
            return None, "your orders there"
        if abs(held) >= 1:
            return None, "the bot holds a position there"
        if own:
            return None, "the bot quotes it"
    if old is None and not out_of_band(mid):
        return None, "in band" + (f" (mid {mid:.1f}c)" if mid is not None else " (a side is empty)")
    if old is not None and mid is not None and not out_of_band(mid):
        # (a listed market whose own rung is the whole cheap side reads no mid
        # without it: it stays, re-priced, rather than flapping off and on)
        return None, f"back in band (mid {mid:.1f}c)"
    # the 1-2c rungs (no sub-penny) the bot would rest and score, within max_usd:
    # cheap_scan's candidates, its LESS AT STAKE pick
    cands = [c for c in cs.rung_cands(t, pr, ob, own, own_exact, a.max_usd, hrs, step=step)
             if c["px"] >= 1]
    p = cs.pick_rung(cands, a.max_usd)
    if p is None:
        return None, "no 1-2c rung earns"
    rate = cs.day_rate(pr, now)
    if old is None and rate is not None and p["usd_day"] < rate:
        return None, f"under bar (${p['usd_day']:.2f} a day, under ${rate:.2f})"
    if old is None and rate is None and p["proj"] < a.bar:
        return None, f"under bar (${p['proj']:.2f} by its end)"
    if old is not None and rate is not None:
        if floor_rule and p["usd_day"] < rate * cs.EXIT_FRAC:
            return None, (f"earns ${p['usd_day']:.2f} a day, under ${rate * cs.EXIT_FRAC:.2f} "
                          f"(Kalshi pays from $0.01 now)")
    elif old is not None and banked is not None and banked + p["proj"] < FLOOR_USD:   # THE $1 MINIMUM
        best = banked + max(c["proj"] for c in cands)
        p, _ = cs.floor_rung(cands, banked, hrs, FLOOR_USD, FLOOR_USD)
        if p is None:
            return None, f"cannot reach ${FLOOR_USD:g} by its stop (${best:.2f}, ${banked:.2f} of it so far)"
    stamp = now.strftime("%Y-%m-%dT%H:%MZ")
    e = {"side": p["side"], "px": int(p["px"]), "size": int(p["size"]), "stop": cs.zs(pr["end"]),
         "period_start": cs.zs(pr["start"]), "event": t.rsplit("-", 1)[0],
         "pool_day": round(pr["pd"], 2), "est_usd_day": round(p["usd_day"], 2),
         "proj_period": round(p["proj"], 2), "risk_usd": round(p["risk"], 2),
         "mid": None if mid is None else round(mid, 1),
         "added": f"ca_ft_trial {stamp} (share {p['share'] * 100:.0f}%)"}
    if old is not None and all(old.get(k) == e[k] for k in KEYS):
        return old, "kept"
    return e, ("re-priced" if old is not None else "LIST")


def write_list(path, doc, now) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1, sort_keys=True)
    os.replace(tmp, path)
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(HISTORY, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": cs.zs(now), "markets": {
                t: {k: e.get(k) for k in KEYS} for t, e in doc["markets"].items()}}) + "\n")
    except OSError as e:
        log(f"! list_history.jsonl not appended ({e!r})")


def read_books(client, tickers, single) -> dict:
    """{ticker: book} for `tickers`: Kalshi's batch read, 100 a call (imm_quote_gaps
    fetch_books: GET /markets/orderbooks, each book in the single read's shape, live in
    the 07:20 gaps scan since 11/25); a book a batch call leaves out, or every book of a
    batch call that fails, falls back to `single(t) -> (t, book)`, 4 at a time.
    WHY: each single read opened its own TLS connection. With the other Carbon Arc
    markets in the longshot trial (12/15) a run read ~230 books, and the 08:00 ET run
    took 20 min on a loaded box (the 15-min task skipped every other run); a profiled
    dry run spent ~195 s of its 207 s in handshakes. IMM_TRIAL_BATCH_BOOKS=0: single
    reads only, as before."""
    out = {}
    if BATCH_BOOKS:
        for i in range(0, len(tickers), qg.BATCH_SIZE):
            chunk = tickers[i:i + qg.BATCH_SIZE]
            try:
                got = qg.fetch_books(client, chunk)
            except Exception as e:  # noqa: BLE001  (the single reads below)
                log(f"! batch book read failed ({e!r}): {len(chunk)} single read(s) instead")
                continue
            out.update({t: b for t, b in got.items() if t in chunk and b})
    rest = [t for t in tickers if not out.get(t)]
    if rest:
        with ThreadPoolExecutor(4) as ex:
            out.update(dict(ex.map(single, rest)))
    return out


def run(a) -> int:
    now = datetime.now(timezone.utc)
    payout_floor.load(imm.STATUS_DIR)       # Kalshi's $0.01 minimum, once its date is set
    until = cs.ts(a.until)
    prof = PROFILES[getattr(a, "trial", "ca")]
    path = prof["path"]()
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh) or {}
    except FileNotFoundError:
        doc = {}
    except (OSError, ValueError) as e:
        log(f"! {path} unreadable ({e!r}): nothing written")
        return 1
    listed = {t: e for t, e in (doc.get("markets") or {}).items() if isinstance(e, dict)}
    L, why = {}, {}
    if now < until:
        try:
            client = imm._fair_reader_client()
            progs = {t: p for t, p in active_programs(client, prof["scope"], now).items()
                     if p["end"] <= until}
            own, own_exact, foreign = cs.own_orders(client)
        except Exception as e:  # noqa: BLE001  (the list stays as it is)
            log(f"! programs / resting orders unread ({e!r}): nothing written")
            return 1
        if prof is PROFILES["ca"]:                    # THE MONTH-END STOP
            for t in list(progs):
                ms = month_stop(t)
                if ms is not None and ms <= now:
                    progs.pop(t)
                    why[t] = f"inside its month's last {MONTH_STOP_DAYS:g} days"
                elif ms is not None:
                    progs[t] = dict(progs[t], end=min(progs[t]["end"], ms), month_stop=ms)
        # THE $1 MINIMUM reads each market's $ so far this period (the foot traffic trial only)
        banked = cs.period_banked() if prof is PROFILES["ca"] and FLOOR_USD > 0 else {}
        held = cs.held_positions()
        if not held and listed:
            log("! the bot's positions (imm_state.json) unread: nothing written")
            return 1
        tick = sorted(progs)
        mk, unread = {}, set()
        for i in range(0, len(tick), 100):
            j = cs.rd("/markets", {"tickers": ",".join(tick[i:i + 100]), "limit": 1000})
            if j is None:
                unread.update(tick[i:i + 100])
                continue
            for m in j.get("markets") or []:
                mk[m["ticker"]] = m

        def book(t):
            ob = cs.rd(f"/markets/{t}/orderbook")
            time.sleep(0.2)
            return t, ob
        live = [t for t in tick if t in mk and mk[t].get("status") in ("active", "open")
                and not imm.IncentiveMarketMaker._blocked(t)]
        books = read_books(client, live, book)
        for t in tick:
            if t in unread or (t in live and not books.get(t)):
                if t in listed:
                    L[t] = listed[t]              # a failed read: kept as it is
                why[t] = "read failed"
                continue
            if t not in live:
                why[t] = "not active or blocked"
                continue
            ob = books[t]
            mid = book_mid(ob, own.get(t, []))
            e, w = decide(t, listed, progs[t], ob, own.get(t, []), own_exact.get(t, []), foreign,
                          (held.get(t) or (0.0, None))[0], mid, now, a, imm.market_price_step(mk[t]),
                          market=mk[t], banked=cs.banked_for(banked, t, progs[t]["start"]),
                          floor_rule=prof is PROFILES["ca"] and FLOOR_USD > 0)
            why[t] = w
            if e is not None:
                L[t] = e
        # a listed market with no program this run (ended, or past --until): off,
        # unless its read failed above
        for t, e in listed.items():
            if t not in L and t not in why:
                why[t] = "its program ended" if cs.ts(e.get("stop") or "1970-01-01T00:00:00Z") <= now \
                    else "no live program by the trial's end"
    for t in [t for t, e in L.items() if cs.ts(e.get("stop") or "1970-01-01T00:00:00Z") <= now]:
        L.pop(t)
        why[t] = "past its stop"
    counts = {}
    for w in why.values():
        k = w.split(" (")[0]
        counts[k] = counts.get(k, 0) + 1
    risk = sum(e["size"] * e["px"] / 100.0 for e in L.values())
    est = sum(float(e.get("est_usd_day") or 0) for e in L.values())
    log(f"ca_ft_trial{'' if prof is PROFILES['ca'] else ' --trial ' + a.trial}: {len(L)} listed "
        f"(${risk:,.0f} if every rung fills, ~${est:,.2f}/day "
        f"modelled){' -- the trial is over (--until passed)' if now >= until else ''}; {counts}")
    for t in sorted(L, key=lambda t: -float(L[t].get("est_usd_day") or 0)):
        e = L[t]
        print(f"  {t:36} {e['side'].upper():3} {e['px']}c x{e['size']:<5} ${e.get('est_usd_day', 0):6.2f}/day "
              f"pool ${e.get('pool_day', 0):6.2f} mid {e.get('mid', '-')} to {e['stop'][5:16]}  {why.get(t, '')}")
    before = {t: {k: e.get(k) for k in KEYS} for t, e in listed.items()}
    after = {t: {k: e.get(k) for k in KEYS} for t, e in L.items()}
    if not a.write:
        print("dry run: nothing written")
        return 0
    # the end the file states (its "stop") moves with --until even when no rung moved:
    # the trial email reads its end from it
    if before == after and os.path.exists(path) and doc.get("stop") == a.until:
        log(f"no rung changed: {path} left as is ({len(L)} listed)")
        return 0
    doc = {"stop": a.until, "markets": L,
           "last_write": f"ca_ft_trial.py {now.strftime('%Y-%m-%dT%H:%MZ')}: {len(L)} listed, "
                         f"max ${a.max_usd:g} a market, until {a.until}"}
    write_list(path, doc, now)
    added = sorted(set(after) - set(before))
    gone = sorted(set(before) - set(after))
    moved = sorted(t for t in set(after) & set(before) if after[t] != before[t])
    log(f"WROTE {len(L)} listed -> {path}: +{len(added)} {added[:8]} -{len(gone)} "
        f"{[(t, why.get(t)) for t in gone[:8]]} changed {len(moved)} {moved[:8]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write", action="store_true", help="write the bot's trial list (it hot-loads it)")
    ap.add_argument("--trial", choices=sorted(PROFILES), default="ca",
                    help="ca: the foot traffic trial (default); ls: the longshot trial")
    ap.add_argument("--until", default=None,
                    help="the trial's end: programs ending later are not listed (default: its own)")
    ap.add_argument("--max-usd", type=float, default=None,
                    help="size x px a market, at most (default: the bot's own cap for the trial)")
    ap.add_argument("--bar", type=float, default=1.10, help="$ a new rung must project by its stop")
    a = ap.parse_args(argv)
    # the module's paths are the foot traffic trial's; another trial points them at its own
    prof = use(a.trial) if a.trial != "ca" else PROFILES["ca"]
    a.until = a.until or prof["until"]
    a.decided = prof["decided"]
    cap = imm.trial_max_usd(a.trial)
    if a.max_usd is None:
        a.max_usd = cap
    if a.max_usd > cap + 1e-9:
        log(f"! --max-usd {a.max_usd:g} is past the bot's {a.trial.upper()}_TRIAL_MAX_USD {cap:g}: "
            f"capped (the bot would skip the market)")
        a.max_usd = cap
    os.makedirs(OUT_DIR, exist_ok=True)
    if os.path.exists(LOCK) and time.time() - os.path.getmtime(LOCK) < 1800:
        log("another ca_ft_trial run is going -- skipped")
        return 0
    open(LOCK, "w").close()
    try:
        return run(a)
    finally:
        try:
            os.remove(LOCK)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
