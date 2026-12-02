"""POLITICS: NEWS-DRIVEN OUT -- the tape half (Jack 2026-11-28: "remove easily
adversely selectable markets / news-driven from autoquoting in politics").
incentive_mm documents the rule (search POLITICS: NEWS-DRIVEN OUT) and owns
its knobs. Each family-watch run calls review(): every Politics auto member
not yet out is read for

  - a NEWS MOVE in its own trade tape (news_move), within
    POLITICS_NEWS_LOOKBACK_DAYS, in any of its open markets; and
  - an ADDING FILL-OUT in the bot's fills sink (adding_fill_out): a taker took
    all of an order of ours that grew the position.

The bot's own fill-outs (POLITICS_NEWS_FILLS_FILE, written at the fill) are
folded in as well. New ones go into POLITICS_NEWS_OUT_FILE (the bot reloads it
at every universe refresh), and one IMM-POLITICS email lists them.

The tape is cached in STATUS_DIR/politics_news_tape.json: each market's
trades over the lookback, plus where the last read ended, so a run reads
only the trades since. A series' market list is re-read every 6 hours.

ELECTION HEADCOUNT VOTES PAUSE (2026-11-30; Jack: "build 3 hour pause"): each
run also reads every election headcount vote's tape
(incentive_mm.election_headcount_members). A news move that qualified within
the last ELECTION_HEADCOUNT_PAUSE_H hours, and later than the one the series
last paused on, pauses the series for ELECTION_HEADCOUNT_PAUSE_H hours from
this run: an out-list entry with an "until", which the bot honours. There
is no email for a pause; the log names each one.

THE POLITICS FAMILY PAUSES TOO (2026-11-30; Jack: "yes" to "Switch the
Politics rule from out-for-good to a 3-hour pause?"): with
incentive_mm.POLITICS_NEWS_PAUSE_H on (3h), a member's fresh evidence -- a
news move, or an adding fill-out in the sink or the bot's own file, within
the last 3h and later than what it last paused on -- pauses it for 3h
instead of taking it out, again with no email. The bot pauses it at the
fill itself. IMM_POLITICS_NEWS_PAUSE_H=0 is the old out-for-good review.

NAMED EVENTS STAND DOWN 24H ON NEWS (2026-12-02; Jack: "Check when news comes
out and stand down", then "Yes, build it for both", of KXEBOLACOUNTRY-JAN28
and KXH5N1COUNT-28JAN01): review_named_events, each family-watch run, reads
every open market of each listed named event's series
(incentive_mm.named_event_news_events) with the same tape test at the named
events' own move (incentive_mm.NAMED_EVENT_NEWS_MOVE_C, 10c). A move that
qualified within the last NAMED_EVENT_NEWS_PAUSE_H hours, later than the one
the event last stood down on, stands it down that long from this run: an
entry with an "until" in incentive_mm.NAMED_EVENT_NEWS_FILE, which the bot
honours. Its own tape cache (NAMED_TAPE_FILE); no email, the log names each.

    python politics_news.py            # one review now (writes, emails)
    python politics_news.py --dry      # what it would take out; writes nothing
"""
import argparse
import bisect
import glob
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import imm_quote_gaps  # noqa: F401  (the launcher env, then incentive_mm)
import incentive_mm as imm

TAPE_FILE = "politics_news_tape.json"     # in imm.STATUS_DIR
NAMED_TAPE_FILE = "named_event_news_tape.json"   # ditto: the named events' own (2026-12-02)
MARKETS_TTL_S = 6 * 3600
MAX_PAGES = 20


def log(msg: str) -> None:
    imm.log(f"[POLNEWS] {msg}")


def _ts(s) -> float:
    if isinstance(s, (int, float)):
        return float(s)
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()


def news_move(trades, now_ts: Optional[float] = None) -> Optional[dict]:
    """The largest NEWS MOVE in one market's tape, or None. `trades` is a list
    of (time, yes price in cents, contracts, taker side[, trade id]). From the
    last trade before a window opens, the price moves POLITICS_NEWS_MOVE_C or
    more inside POLITICS_NEWS_WINDOW_MIN on POLITICS_NEWS_MIN_CT or more
    contracts, takers on the move's side ("yes" up, "no" down) at least
    POLITICS_NEWS_TAKER_SHARE of them, and it holds: the first trade an hour
    after the move (else the last trade) keeps at least POLITICS_NEWS_HOLD_FRAC
    of it. Only windows opening within POLITICS_NEWS_LOOKBACK_DAYS count."""
    now_ts = time.time() if now_ts is None else now_ts
    since = now_ts - imm.POLITICS_NEWS_LOOKBACK_DAYS * 86400
    win = imm.POLITICS_NEWS_WINDOW_MIN * 60
    pts = sorted((_ts(t), float(p), float(n), str(s or "")) for t, p, n, s, *_ in trades)
    best = None
    for i in range(1, len(pts)):
        if pts[i][0] < since:
            continue
        p0 = pts[i - 1][1]
        vol = 0.0
        side_vol = {"yes": 0.0, "no": 0.0}
        for j in range(i, len(pts)):
            if pts[j][0] - pts[i][0] > win:
                break
            vol += pts[j][2]
            if pts[j][3] in side_vol:
                side_vol[pts[j][3]] += pts[j][2]
            mv = pts[j][1] - p0
            if abs(mv) + 1e-9 < imm.POLITICS_NEWS_MOVE_C or vol < imm.POLITICS_NEWS_MIN_CT:
                continue
            side = "yes" if mv > 0 else "no"
            if side_vol[side] + 1e-9 < imm.POLITICS_NEWS_TAKER_SHARE * vol:
                continue
            later = next((q for q in pts[j + 1:] if q[0] >= pts[j][0] + win), None)
            after = later[1] if later else pts[-1][1]
            if (after - p0) * (1 if mv > 0 else -1) + 1e-9 < imm.POLITICS_NEWS_HOLD_FRAC * abs(mv):
                continue
            if best is None or abs(mv) > abs(best["move_c"]):
                best = {"move_c": round(mv, 1), "from_c": round(p0, 1),
                        "to_c": round(pts[j][1], 1), "contracts": round(vol),
                        "takers": side, "after_c": round(after, 1),
                        "at": datetime.fromtimestamp(pts[i][0], timezone.utc)
                        .strftime("%Y-%m-%d %H:%MZ")}
    return best


def latest_news_move(trades, now_ts: Optional[float] = None,
                     since_ts: Optional[float] = None,
                     move_c: Optional[float] = None) -> Optional[dict]:
    """The most recently QUALIFIED news move in one market's tape, or None:
    news_move's test (keep the two in sync), taken at the trade that
    completes the move ("qualify_ts"), for windows opening at or after
    `since_ts` (else the lookback). For a window that has not had its hour
    yet, the hold reads the last trade, as news_move's does. `move_c` sets
    the move (else POLITICS_NEWS_MOVE_C; the named events' 10c, 2026-12-02)."""
    now_ts = time.time() if now_ts is None else now_ts
    move = imm.POLITICS_NEWS_MOVE_C if move_c is None else float(move_c)
    since = now_ts - imm.POLITICS_NEWS_LOOKBACK_DAYS * 86400
    if since_ts is not None:
        since = max(since, float(since_ts))
    win = imm.POLITICS_NEWS_WINDOW_MIN * 60
    pts = sorted((_ts(t), float(p), float(n), str(s or "")) for t, p, n, s, *_ in trades)
    times = [q[0] for q in pts]
    best = None
    for i in range(1, len(pts)):
        if pts[i][0] < since:
            continue
        p0 = pts[i - 1][1]
        vol = 0.0
        side_vol = {"yes": 0.0, "no": 0.0}
        for j in range(i, len(pts)):
            if pts[j][0] - pts[i][0] > win:
                break
            vol += pts[j][2]
            if pts[j][3] in side_vol:
                side_vol[pts[j][3]] += pts[j][2]
            mv = pts[j][1] - p0
            if abs(mv) + 1e-9 < move or vol < imm.POLITICS_NEWS_MIN_CT:
                continue
            side = "yes" if mv > 0 else "no"
            if side_vol[side] + 1e-9 < imm.POLITICS_NEWS_TAKER_SHARE * vol:
                continue
            k = bisect.bisect_left(times, pts[j][0] + win, lo=j + 1)
            after = pts[k][1] if k < len(pts) else pts[-1][1]
            if (after - p0) * (1 if mv > 0 else -1) + 1e-9 < imm.POLITICS_NEWS_HOLD_FRAC * abs(mv):
                continue
            if best is None or pts[j][0] > best["qualify_ts"]:
                best = {"move_c": round(mv, 1), "from_c": round(p0, 1),
                        "to_c": round(pts[j][1], 1), "contracts": round(vol),
                        "takers": side, "after_c": round(after, 1),
                        "qualify_ts": pts[j][0],
                        "at": datetime.fromtimestamp(pts[i][0], timezone.utc)
                        .strftime("%Y-%m-%d %H:%MZ")}
            break                                   # this window's first qualifying trade
    return best


def adding_fill_out(row: dict) -> bool:
    """A fills-sink row (incentive_mm._log_fill) the bot's fill-time test
    would have taken: a maker fill that took all that was left of an adding
    order (imm.politics_news_fill_out)."""
    if row.get("is_taker"):
        return False
    try:
        return imm.politics_news_fill_out(
            float(row.get("count") or 0), row.get("our_left_before"),
            row.get("our_remaining_before"), float(row.get("pos_before") or 0),
            float(row.get("pos_after") or 0))
    except (TypeError, ValueError):
        return False


def _read_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(path: str, data) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def _pages(client, path: str, params: dict, key: str) -> List[dict]:
    out: List[dict] = []
    cursor = None
    for _ in range(MAX_PAGES):
        p = dict(params)
        if cursor:
            p["cursor"] = cursor
        js = client.get(path, params=p) or {}
        items = js.get(key) or []
        out += items
        cursor = js.get("cursor")
        if not cursor or not items:
            break
    return out


def _fills_rows(now_ts: float):
    """The fills sink's rows over the lookback (STATUS_DIR/fills_<day>.jsonl)."""
    since = now_ts - imm.POLITICS_NEWS_LOOKBACK_DAYS * 86400
    first = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%d")
    for path in sorted(glob.glob(os.path.join(imm.STATUS_DIR, "fills_20*.jsonl"))):
        day = os.path.basename(path)[6:16]
        if day < first:
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if float(row.get("ts") or 0) >= since:
                        yield row
        except OSError:
            continue


def _fill_entry(row: dict, source: str) -> dict:
    at = datetime.fromtimestamp(float(row.get("ts") or 0), timezone.utc)
    px = row.get("our_price_cents")
    px = row.get("yes_price_cents") if px is None else px
    pb, pa = float(row.get("pos_before") or 0), float(row.get("pos_after") or 0)
    return {"at": at.isoformat(timespec="seconds"), "source": source,
            "ticker": row.get("ticker"), "book_side": row.get("our_book_side"),
            "price_c": px, "count": row.get("count"), "pos_before": pb, "pos_after": pa,
            "fill_id": row.get("fill_id"),
            "why": (f"{row.get('ticker')}: a taker filled out our adding "
                    f"{row.get('our_book_side')} ({float(row.get('count') or 0):g} @ "
                    f"{float(px or 0):g}c, position {pb:+g} -> {pa:+g}) at "
                    f"{at:%Y-%m-%d %H:%M}Z")}


def _tape_entry(ticker: str, mv: dict) -> dict:
    return {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": "tape", "ticker": ticker, "move": mv,
            "why": (f"{ticker}: {mv['from_c']:g}c -> {mv['to_c']:g}c on "
                    f"{mv['contracts']:,} contracts within the hour from {mv['at']} "
                    f"({mv['takers'].upper()} takers), {mv['after_c']:g}c an hour on")}


def _member_markets(client, series: str, cache: dict, now_ts: float) -> List[str]:
    ent = (cache.setdefault("markets", {})).get(series) or {}
    if ent and now_ts - float(ent.get("read_at") or 0) < MARKETS_TTL_S:
        return list(ent.get("tickers") or [])
    ms = _pages(client, "/markets", {"series_ticker": series, "status": "open",
                                     "limit": 200}, "markets")
    tickers = sorted(m["ticker"] for m in ms if m.get("ticker"))
    cache["markets"][series] = {"read_at": now_ts, "tickers": tickers}
    return tickers


def _market_tape(client, ticker: str, cache: dict, now_ts: float) -> list:
    """The market's cached trades plus every trade since the last read, cut to
    the lookback (and a window before it, for the first move's prior trade)."""
    tapes = cache.setdefault("tapes", {})
    ent = tapes.get(ticker) or {"read_to": 0.0, "trades": []}
    keep_from = now_ts - (imm.POLITICS_NEWS_LOOKBACK_DAYS + 2) * 86400
    min_ts = max(float(ent.get("read_to") or 0) - 300, keep_from)
    rows = _pages(client, "/markets/trades", {"ticker": ticker, "limit": 1000,
                                              "min_ts": int(min_ts)}, "trades")
    trades = [tuple(t) for t in ent.get("trades") or []]
    ids = {t[4] for t in trades if len(t) > 4 and t[4]}
    for r in rows:
        tid = r.get("trade_id")
        if tid and tid in ids:
            continue
        ids.add(tid)
        px = r.get("yes_price_dollars")
        px = float(px) * 100 if px not in (None, "") else float(r.get("yes_price") or 0)
        n = r.get("count_fp")
        n = float(n) if n not in (None, "") else float(r.get("count") or 0)
        trades.append((_ts(r["created_time"]), px, n, r.get("taker_side"), tid))
    trades = sorted((t for t in trades if t[0] >= keep_from), key=lambda t: t[0])
    tapes[ticker] = {"read_to": now_ts, "trades": [list(t) for t in trades]}
    return trades


def review(client, now_ts: Optional[float] = None, dry: bool = False,
           notify: bool = True) -> Dict[str, dict]:
    """Take the news-driven members out (see the module docstring); the new
    {series: evidence}. Writes nothing when `dry`, or when the rule is off."""
    if not imm.POLITICS_NEWS_GUARD:
        return {}
    now_ts = time.time() if now_ts is None else now_ts
    imm.load_politics_auto_series()
    out_path, fills_path = imm.politics_news_paths()
    have = _read_json(out_path, {}).get("series") or {}
    bot = _read_json(fills_path, {}).get("series") or {}
    tape_path = os.path.join(imm.STATUS_DIR, TAPE_FILE)
    cache = _read_json(tape_path, {}) or {}
    new: Dict[str, dict] = {}
    paused: Dict[str, dict] = {}
    errors = 0
    pause = imm.POLITICS_NEWS_PAUSE_H > 0
    if pause:
        # A 3-HOUR PAUSE (2026-11-30): every member is read each run, paused or not
        members = sorted(s for s in imm.POLITICS_AUTO_SERIES
                         if s not in imm.POLITICS_NEWS_KEEP)
        got, errs = _pause_scan(client, cache, now_ts, members, have, bot,
                                imm.POLITICS_NEWS_PAUSE_H, fills=True)
        paused.update(got)
        errors += errs
    else:
        # OUT FOR GOOD (IMM_POLITICS_NEWS_PAUSE_H=0): a member out, or paused, sits it out
        members = sorted(s for s in imm.POLITICS_AUTO_SERIES
                         if (s not in have or _run_out(have[s], now_ts))
                         and s not in imm.POLITICS_NEWS_KEEP)
        # 1. the bot's own fill-outs, taken at the fill
        for s, e in bot.items():
            if s in members and not _run_out(e, now_ts):
                new[s] = dict(e, source="fill")
        # 2. the fills sink's history: adding fill-outs over the lookback
        for row in _fills_rows(now_ts):
            s = str(row.get("series") or "")
            if s in members and s not in new and adding_fill_out(row):
                new[s] = _fill_entry(row, "fill (sink)")
        # 3. the tape
        for s in members:
            if s in new:
                continue
            try:
                for t in _member_markets(client, s, cache, now_ts):
                    mv = news_move(_market_tape(client, t, cache, now_ts), now_ts)
                    if mv:
                        new[s] = _tape_entry(t, mv)
                        break
            except Exception as e:                   # noqa: BLE001
                errors += 1
                log(f"! {s}: tape unread ({type(e).__name__}: {e})"[:300])
    politics_paused = set(paused)
    live = set(imm.POLITICS_AUTO_SERIES)
    # 4. the election headcount votes: a pause on a fresh news move (2026-11-30)
    hc_members: List[str] = []
    if imm.ELECTION_HEADCOUNT_NEWS:
        imm.load_election_extra_series()
        hc_members = sorted(s for s in imm.election_headcount_members()
                            if s not in imm.POLITICS_NEWS_KEEP)
        got, errs = _pause_scan(client, cache, now_ts, hc_members, have, bot,
                                imm.ELECTION_HEADCOUNT_PAUSE_H, fills=False)
        paused.update(got)
        errors += errs
    # the series reviewed next run
    still = (set(members) if pause else set(members) - set(new)) | set(hc_members)
    cache["tapes"] = {t: v for t, v in (cache.get("tapes") or {}).items()
                      if imm.series_of(t) in still}
    cache["markets"] = {k: v for k, v in (cache.get("markets") or {}).items() if k in still}
    if dry:
        return dict(new, **paused)
    _write_json(tape_path, cache)
    # a PAUSE that has run out leaves the file (the bot reads it as over
    # already); an entry with no "until" stays -- out for good again under
    # IMM_POLITICS_NEWS_PAUSE_H=0
    expired = sorted(s for s, e in have.items() if e.get("until") and _run_out(e, now_ts))
    if new or paused or expired:
        merged = {s: e for s, e in have.items() if s not in expired}
        merged.update(new)
        merged.update(paused)
        _write_json(out_path, {"series": merged})
        imm.load_politics_news_out()
    if new:
        log(f"{len(new)} Politics series out, news-driven: "
            + "; ".join(f"{s} ({e['why']})" for s, e in sorted(new.items())))
        if notify:
            try:
                _notify(new, len(live))
            except Exception as e:                   # noqa: BLE001
                log(f"! the out email failed: {e!r}")
    for kind, which in (("Politics", politics_paused),
                        ("election headcount", set(paused) - politics_paused)):
        if which:
            log(f"{len(which)} {kind} series paused, news-driven: "
                + "; ".join(f"{s} ({paused[s]['why']})" for s in sorted(which)))
    if errors:
        log(f"! {errors} series' tapes unread this run (read again next run)")
    return dict(new, **paused)


def _run_out(entry: dict, now_ts: float) -> bool:
    """An out-list entry that has ended (a pause past its end)."""
    u = imm.news_entry_until_ts(entry)
    return u is not None and u <= now_ts


def _pause_entry(ticker: str, mv: dict, now_ts: float, until_ts: float,
                 hold_h: float) -> dict:
    until = datetime.fromtimestamp(until_ts, timezone.utc)
    q = datetime.fromtimestamp(mv["qualify_ts"], timezone.utc)
    return {"at": datetime.fromtimestamp(now_ts, timezone.utc).isoformat(timespec="seconds"),
            "source": "tape (pause)", "ticker": ticker, "move": mv,
            "qualify_ts": mv["qualify_ts"], "until": until.isoformat(timespec="seconds"),
            "why": (f"{ticker}: {mv['from_c']:g}c -> {mv['to_c']:g}c on "
                    f"{mv['contracts']:,} contracts within the hour from {mv['at']} "
                    f"({mv['takers'].upper()} takers, there by {q:%H:%M}Z); paused "
                    f"{hold_h:g}h to {until:%Y-%m-%d %H:%M}Z")}


def _fill_pause_entry(row: dict, now_ts: float, until_ts: float, hold_h: float) -> dict:
    until = datetime.fromtimestamp(until_ts, timezone.utc)
    e = _fill_entry(row, "fill (sink, pause)")
    e.update(at=datetime.fromtimestamp(now_ts, timezone.utc).isoformat(timespec="seconds"),
             qualify_ts=float(row.get("ts") or 0), until=until.isoformat(timespec="seconds"),
             why=f"{e['why']}; paused {hold_h:g}h to {until:%Y-%m-%d %H:%M}Z")
    return e


def _pause_scan(client, cache: dict, now_ts: float, members: List[str],
                have: Dict[str, dict], bot: Dict[str, dict], hold_h: float,
                fills: bool):
    """THE PAUSES (module docstring): ({series: pause entry}, the number of
    series whose tape went unread). A series pauses when its latest evidence
    -- a news move that qualified, or (with `fills`) one of our adding orders
    a taker filled out -- falls within the last `hold_h` hours and comes after
    the evidence it last paused on (either out-list's "qualify_ts"), for
    `hold_h` hours from now. A series out for good (an entry that never ends)
    is left alone."""
    hold = hold_h * 3600
    win = imm.POLITICS_NEWS_WINDOW_MIN * 60
    want = set(members)
    rows: Dict[str, list] = {}
    if fills:
        for row in _fills_rows(now_ts):
            s = str(row.get("series") or "")
            if s in want and float(row.get("ts") or 0) >= now_ts - hold and adding_fill_out(row):
                rows.setdefault(s, []).append(row)
    out: Dict[str, dict] = {}
    errors = 0
    for s in members:
        prevs = [e for e in (have.get(s), bot.get(s)) if e]
        if any(imm.news_entry_until_ts(e) is None for e in prevs):
            continue                       # out for good: leave it
        last = max([float(e.get("qualify_ts") or 0) for e in prevs] or [0.0])
        best = None                        # (evidence time, entry maker)
        for row in rows.get(s, []):
            ft = float(row["ts"])
            if ft > last + 1e-6 and (best is None or ft > best[0]):
                best = (ft, lambda row=row: _fill_pause_entry(row, now_ts, now_ts + hold, hold_h))
        try:
            for t in _member_markets(client, s, cache, now_ts):
                mv = latest_news_move(_market_tape(client, t, cache, now_ts), now_ts,
                                      since_ts=now_ts - hold - win)
                if mv and mv["qualify_ts"] >= now_ts - hold \
                        and mv["qualify_ts"] > last + 1e-6 \
                        and (best is None or mv["qualify_ts"] > best[0]):
                    best = (mv["qualify_ts"],
                            lambda t=t, mv=mv: _pause_entry(t, mv, now_ts, now_ts + hold, hold_h))
        except Exception as e:                       # noqa: BLE001
            errors += 1
            log(f"! {s}: tape unread ({type(e).__name__}: {e})"[:300])
            continue
        if best:
            out[s] = best[1]()
    return out, errors


def review_named_events(client, now_ts: Optional[float] = None,
                        dry: bool = False) -> Dict[str, dict]:
    """NAMED EVENTS STAND DOWN 24H ON NEWS (the module docstring): {event:
    its new stand-down entry}. Writes nothing when `dry`."""
    now_ts = time.time() if now_ts is None else now_ts
    events = imm.named_event_news_events(datetime.fromtimestamp(now_ts, timezone.utc))
    path = imm.named_event_news_path()
    have = imm.read_named_event_news(path)
    tape_path = os.path.join(imm.STATUS_DIR, NAMED_TAPE_FILE)
    cache = _read_json(tape_path, {}) or {}
    hold_h = imm.NAMED_EVENT_NEWS_PAUSE_H
    hold = hold_h * 3600
    win = imm.POLITICS_NEWS_WINDOW_MIN * 60
    out: Dict[str, dict] = {}
    errors = 0
    for ev in events:
        prev = have.get(ev)
        if prev is not None and imm.named_event_news_until_ts(prev) is None:
            continue                       # an end that does not read: left alone (dark)
        last = float((prev or {}).get("qualify_ts") or 0)
        best = None                        # (ticker, move)
        try:
            for t in _member_markets(client, imm.series_of(ev), cache, now_ts):
                mv = latest_news_move(_market_tape(client, t, cache, now_ts), now_ts,
                                      since_ts=now_ts - hold - win,
                                      move_c=imm.NAMED_EVENT_NEWS_MOVE_C)
                if mv and mv["qualify_ts"] >= now_ts - hold \
                        and mv["qualify_ts"] > last + 1e-6 \
                        and (best is None or mv["qualify_ts"] > best[1]["qualify_ts"]):
                    best = (t, mv)
        except Exception as e:                       # noqa: BLE001
            errors += 1
            log(f"! {ev}: tape unread ({type(e).__name__}: {e})"[:300])
            continue
        if best:
            entry = _pause_entry(best[0], best[1], now_ts, now_ts + hold, hold_h)
            entry.update(source="tape (named event stand-down)", event=ev)
            out[ev] = entry
    series = {imm.series_of(ev) for ev in events}
    cache["tapes"] = {t: v for t, v in (cache.get("tapes") or {}).items()
                      if imm.series_of(t) in series}
    cache["markets"] = {k: v for k, v in (cache.get("markets") or {}).items() if k in series}
    if dry:
        return out
    _write_json(tape_path, cache)
    expired = sorted(ev for ev, e in have.items() if _run_out_named(e, now_ts))
    if out or expired:
        merged = {ev: e for ev, e in have.items() if ev not in expired}
        merged.update(out)
        _write_json(path, {"events": merged})
        imm.load_named_event_news()
    for ev, e in sorted(out.items()):
        log(f"named event {ev} stands down, news-driven: {e['why']}")
    if errors:
        log(f"! {errors} named event(s)' tapes unread this run (read again next run)")
    return out


def _run_out_named(entry: dict, now_ts: float) -> bool:
    """A named-event stand-down that has ended."""
    u = imm.named_event_news_until_ts(entry)
    return u is not None and u <= now_ts


def _notify(new: Dict[str, dict], n_members: int) -> None:
    subject = (f"IMM: {len(new)} Politics series out, news-driven -- "
               f"{', '.join(sorted(new))}")
    subject = subject if len(subject) <= 180 else subject[:177] + "..."
    lines = [subject, ""]
    for s, e in sorted(new.items()):
        lines.append(f"- {s}: {e.get('why')}")
    lines += ["",
              "The rule (Jack 2026-11-28: \"remove easily adversely selectable markets / "
              "news-driven from autoquoting in politics\"): a Politics auto member leaves "
              f"for good on a news move in its tape (>= {imm.POLITICS_NEWS_MOVE_C:g}c "
              f"within {imm.POLITICS_NEWS_WINDOW_MIN:g} min on >= "
              f"{imm.POLITICS_NEWS_MIN_CT:g} contracts, held an hour on) or when a taker "
              "fills out an order of ours that adds to the position. Its positions ride.",
              f"{n_members} series were in the family before this run.",
              "To keep one in: IMM_POLITICS_NEWS_KEEP=<series> in the launcher (a restart), "
              "or ask Claude."]
    imm.Alerter("IMM-POLITICS", live=True).send_message("\n".join(lines), subject)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dry", action="store_true", help="write nothing, email nothing")
    args = ap.parse_args(argv)
    client = imm.build_client()
    new = review(client, dry=args.dry)
    for s, e in sorted(new.items()):
        print(f"{s}: {e['why']}")
    print(f"{len(new)} series {'would go out or pause' if args.dry else 'out or paused'}")
    named = review_named_events(client, dry=args.dry)
    for ev, e in sorted(named.items()):
        print(f"{ev}: {e['why']}")
    print(f"{len(named)} named event(s) {'would stand' if args.dry else 'stood'} down")
    return 0


if __name__ == "__main__":
    sys.exit(main())
