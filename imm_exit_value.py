"""The exit book priced: what closing each held market whose program ended would
free, against what it would give up (review R-261214-09; Jack 2026-12-15: "yes",
to "Have a session price the exit book by collateral held against residual
upside, and bring back a close list?").

On 12/14 cash bound (the bot trimmed live wave quotes for cash) while nobody had
priced which markets of the exit book -- every held market whose series had no
paying pool on the day (imm_review.exit_book, R-261125-07) -- are worth closing.
For every exit-book market this works out, from the sinks alone:

  held side   a long holds YES, a short holds NO; the held side's value at the
              mark is the YES mark for a long, 100 minus it for a short. The
              mark is Kalshi's last trade, else the bot's mark (the review's
              held-mark convention, imm_quoted_windows.latest_held_marks),
              held inside the external touch where a book was read: a stale
              print outside it is no price (the bot's touch_mark_cents rule;
              12/15: a BTC range's last trade 54c against a 25c ask).
  bid         the held side's best EXTERNAL bid -- a long sells into the YES
              bids, a short into the NO bids (100 - the YES ask) -- MEASURED
              from the newest book read: the book_depth sink's tail (raw levels,
              our own resting size netted out, with depth) or the fair_marks
              sink (Kalshi's top of book, hourly; no depth). With no read inside
              BOOK_MAX_AGE_H it is MODELLED: the held side at the mark less a
              haircut, the median gap between mark and bid on the measured lines.
  cash freed  bid x contracts, less Kalshi's taker fee (MODELLED: 0.07 x C x
              P x (1 - P), multiplier 1, up to the cent), less the collateral
              Kalshi released early on the event that the close takes back.
              Kalshi releases the guaranteed part of an event's positions up
              front (NO legs of mutually exclusive outcomes, YES/NO pairs on a
              strike ladder: send_portfolio_digest.collateral_returned) and
              takes it back as the positions change, so a leg it has already
              released frees little or nothing, or costs cash, when sold. Per
              event that takes back the event's guaranteed payout before less
              after the close, from a scenario model (exclusive outcomes, or the
              ladder's strikes from markets_meta) used only where it reproduces
              Kalshi's own measured refund on the event (the portfolio digest's
              07:00 ET snapshot); else the upper bound min(refund, contracts x $1).
  give-up     (held side's value at the mark - bid) x contracts + fee: MODELLED,
              the mark taken as the probability. A line whose held side at
              the mark is its own measured bid (mostly a stale print held at
              the touch) gives up the fee alone: a floor, marked * (at_bid).
  upside      (100 - bid) x contracts: the most holding could still earn.
  days        to the market's close, MODELLED from the ticker's date (Kalshi's
              close time is in no sink, and this reads no Kalshi endpoint): a
              full date (YYMONDD; one that reads both ways takes the reading
              nearer the day), else a month (its last day), else a bare year
              (its 1 January, the earliest it can close).
  earns       the cash freed at the book's own net per $1k resting a day (the
              review's 30-day book, moat/priors.json) over the days to close:
              MODELLED, an average, not what the next dollar earns.
  verdict     NOTHING TO FREE: the held side's bid is DEAD_BID_C or less (or
              none), or the close frees under MIN_FREE_USD (fee and refund
              counted); CLOSE: the close gives nothing up at the mark, or the
              freed cash earns more than it gives up; HOLD otherwise.

CLOSE lines rank by cash freed per dollar given up (nothing given up first),
with the running cash and give-up down the list. The totals count each event's
refund take-back once, for its CLOSE lines together. Closing is Jack's call.

READ-ONLY: it places, cancels and amends nothing, imports no bot code and calls
no Kalshi endpoint. Its one write is <review dir>/<day>/exit_value.json. The
daily review reads it into evidence section 2c (IMM_REVIEW_EXIT_VALUE=0 turns
it off there).

    python imm_exit_value.py --day YYYY-MM-DD [--top 15] [--json]
"""
import argparse
import glob
import json
import math
import os
import re
import statistics
import sys
import time
import zlib
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple

import imm_logfiles  # noqa: E402  (stdlib only: plain or .gz day files)

TOP = 15                        # CLOSE lines in the pack and on the console
BOOK_TAIL_BYTES = 12 << 20      # the newest book_depth bytes read (~30 min of reads)
BOOK_MAX_AGE_H = 26.0           # an older book read is no book read
FAIR_MARK_DAYS = 2              # fair_marks UTC days read, the newest last
HAIRCUT_DEFAULT_C = 3.0         # the modelled bid's haircut under the mark, with too few measured books
HAIRCUT_MIN_N = 20              # measured books needed to set the haircut from them
HAIRCUT_FLOOR_C = 1.0
DEAD_BID_C = 1.0                # a held side bid at or under this frees nothing
MIN_FREE_USD = 1.0              # a close freeing less than this frees nothing
FEE_RATE = 0.07                 # Kalshi's taker fee rate (fee_multiplier 1)
REFUND_TOL_USD = 0.5            # a model reproduces an event's refund within max(this, REFUND_TOL_FRAC)
REFUND_TOL_FRAC = 0.01
FILE = "exit_value.json"

CLOSE, HOLD, NOTHING = "CLOSE", "HOLD", "NOTHING TO FREE"
LADDER_ST = ("greater", "greater_or_equal", "less", "less_or_equal", "between")
MONTHS = {m: i + 1 for i, m in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP",
                                          "OCT", "NOV", "DEC"))}
_MON_RX = "|".join(MONTHS)
_FULL = re.compile(rf"(?<!\d)(\d{{2}})({_MON_RX})(\d{{2}})")     # anywhere: REDROCKS28JAN01
_MONTH = re.compile(rf"^(\d{{2}})({_MON_RX})(?!\d)")
_YEAR = re.compile(r"^(?:20)?(\d{2})(EOY)?$")                   # 28, 2028, 26EOY
_ROW_TICKER = re.compile(rb'"ticker":\s*"([^"]+)"')


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _fn(v) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _ts(v) -> Optional[float]:
    """epoch seconds from an epoch number or an ISO string (Z or offset)."""
    if isinstance(v, (int, float)):
        return float(v)
    if not isinstance(v, str) or not v:
        return None
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


# ---------------------------------------------------------------------------
# Days to close (MODELLED from the ticker)
# ---------------------------------------------------------------------------

def close_date(ticker: str, ref: date) -> Tuple[Optional[date], str]:
    """(the market's close as the ticker dates it, how it was read). The first
    full date after the series wins (YYMONDD, anywhere in a segment; a date
    that reads both ways, as DDMONYY too, takes the reading nearer `ref`:
    21JAN27 is 2027-01-21, not 2021), then a month (YYMON: its last day), then
    a year this year or later (28 or 2028: its 1 January while ahead, else this
    year's 31 December; 26EOY: its 31 December)."""
    toks = (ticker or "").split("-")[1:]
    for tok in toks:
        m = _FULL.search(tok)
        if not m:
            continue
        a, mon, b = m.groups()
        cands = []
        for y, d in ((a, b), (b, a)):          # year first (Kalshi's usual order), then day first
            try:
                cands.append(date(2000 + int(y), MONTHS[mon], int(d)))
            except ValueError:
                pass
        if cands:
            pick = min(cands, key=lambda x: abs((x - ref).days))      # a tie keeps year first
            return pick, "ticker date" + (", read the nearer way" if len(set(cands)) > 1 else "")
    for tok in toks:
        m = _MONTH.match(tok)
        if m:
            y, mo = 2000 + int(m.group(1)), MONTHS[m.group(2)]
            nxt = date(y + 1, 1, 1) if mo == 12 else date(y, mo + 1, 1)
            return nxt - timedelta(days=1), "ticker month, its last day"
    for tok in toks:
        m = _YEAR.match(tok)
        if m:
            y = 2000 + int(m.group(1))
            if y < ref.year:
                continue
            if m.group(2):
                return date(y, 12, 31), "ticker year end, its 31 December"
            first = date(y, 1, 1)
            if first > ref:
                return first, "ticker year, its 1 January (the earliest it can close)"
            return date(y, 12, 31), "ticker year, this year's 31 December"
    return None, "no date in the ticker"


# ---------------------------------------------------------------------------
# Book reads (MEASURED): book_depth's tail, then fair_marks
# ---------------------------------------------------------------------------

def _gz_tail_lines(data: bytes) -> Iterable[bytes]:
    """The lines of every whole gzip member in `data`, from the first offset
    where one decompresses (a tail read starts mid-member). A truncated last
    member (a write in progress) yields nothing."""
    i = 0
    while True:
        j = data.find(b"\x1f\x8b\x08", i)
        if j < 0:
            return
        dec = zlib.decompressobj(wbits=31)
        try:
            acc = dec.decompress(data[j:])
        except zlib.error:
            i = j + 1
            continue
        if dec.eof:
            break
        i = j + 1
    while True:
        yield from acc.splitlines()
        rest = dec.unused_data
        if not rest:
            return
        dec = zlib.decompressobj(wbits=31)
        try:
            acc = dec.decompress(rest)
        except zlib.error:
            return
        if not dec.eof:
            return


def _levels(row: dict, side: str) -> List[Tuple[float, float]]:
    """A book_depth row's EXTERNAL bids on one side, best first: [(price in
    that side's cents, contracts)], our own resting size netted out ("yes":
    YES bids; "no": NO bids, keyed by NO cents)."""
    unit = row.get("unit") or "cents"
    own = {}
    for p, n in row.get("own_yes_cents" if side == "yes" else "own_no_cents") or []:
        own[round(_f(p), 2)] = own.get(round(_f(p), 2), 0.0) + _f(n)
    out = []
    for lvl in row.get(side) or []:
        try:
            p, n = float(lvl[0]), float(lvl[1])
        except (TypeError, ValueError, IndexError):
            continue
        pc = p * 100.0 if unit == "dollars" else p
        ext = n - own.get(round(pc, 2), 0.0)
        if ext > 1e-9 and pc > 0:
            out.append((round(pc, 4), ext))
    out.sort(reverse=True)
    return out


def read_book_depth(status_dir: str, want: set, now: float, budget: int = BOOK_TAIL_BYTES) -> Dict[str, dict]:
    """{ticker: book} from the tail of the newest book_depth files (the UTC
    days of now and the day before, newest first, `budget` bytes in all): the
    newest row per wanted ticker, its external levels both sides."""
    out: Dict[str, dict] = {}
    if not want:
        return out
    days = {datetime.fromtimestamp(now - k * 86400.0, timezone.utc).date().isoformat() for k in (0, 1)}
    files = [p for u in days for p in glob.glob(os.path.join(status_dir, "book_depth", f"book_depth_{u}_*.jsonl.gz"))]
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    left = budget
    for p in files:
        if left <= 0:
            break
        try:
            size = os.path.getsize(p)
            start = max(0, size - left)
            with open(p, "rb") as fh:
                fh.seek(start)
                data = fh.read()
        except OSError:
            continue
        left -= len(data)
        for ln in _gz_tail_lines(data):
            m = _ROW_TICKER.search(ln)
            if not m:
                continue
            t = m.group(1).decode("ascii", "replace")
            if t not in want:
                continue
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            ts = _ts(r.get("ts"))
            if ts is None or ts > now + 60:
                continue
            old = out.get(t)
            if old and (old["ts"] > ts or (old["ts"] == ts and old.get("source") == "managed")):
                continue
            out[t] = {"src": "book_depth", "ts": ts, "source": r.get("source"),
                      "yes": _levels(r, "yes"), "no": _levels(r, "no"), "depth": True}
    return out


def read_fair_marks(status_dir: str, want: set, now: float, days: int = FAIR_MARK_DAYS) -> Dict[str, dict]:
    """{ticker: book} from the fair_marks sink (imm_fair_marks: Kalshi's top of
    book read hourly, or the bot's cycle-log touch): the newest row per wanted
    ticker with a bid or an ask. Top of book only: no depth."""
    out: Dict[str, dict] = {}
    if not want:
        return out
    for k in range(days - 1, -1, -1):
        u = datetime.fromtimestamp(now - k * 86400.0, timezone.utc).date().isoformat()
        p = imm_logfiles.resolve(os.path.join(status_dir, f"fair_marks_{u}.jsonl"))
        try:
            fh = imm_logfiles.open_bin(p)
        except OSError:
            continue
        with fh:
            for ln in fh:
                m = _ROW_TICKER.search(ln)
                if not m:
                    continue
                t = m.group(1).decode("ascii", "replace")
                if t not in want:
                    continue
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                bid, ask = _fn(r.get("bid")), _fn(r.get("ask"))
                if bid is None and ask is None:
                    continue
                ts = _ts(r.get("book_ts")) or _ts(r.get("ts"))
                if ts is None or ts > now + 60:
                    continue
                if t in out and out[t]["ts"] > ts:
                    continue
                out[t] = {"src": "fair_marks" + (f" ({r['book_src']})" if r.get("book_src") else ""), "ts": ts,
                          "yes": [(bid, None)] if bid is not None and bid > 0 else [],
                          "no": [(round(100.0 - ask, 4), None)] if ask is not None and ask < 100 else [],
                          "depth": False}
    return out


def read_books(status_dir: str, want: set, now: float) -> Dict[str, dict]:
    """Every wanted ticker's newest book read within BOOK_MAX_AGE_H: book_depth
    (with depth) where it has one, else fair_marks."""
    lim = now - BOOK_MAX_AGE_H * 3600.0
    bd = {t: b for t, b in read_book_depth(status_dir, want, now).items() if b["ts"] >= lim}
    fm = {t: b for t, b in read_fair_marks(status_dir, want - set(bd), now).items() if b["ts"] >= lim}
    return {**fm, **bd}


# ---------------------------------------------------------------------------
# Kalshi's early-released collateral (the per-event refund)
# ---------------------------------------------------------------------------

def _yes_at(m: dict, v: float) -> Optional[bool]:
    st = m.get("st")
    try:
        if st == "greater":
            return v > float(m["lo"])
        if st == "greater_or_equal":
            return v >= float(m["lo"])
        if st == "less":
            return v < float(m["hi"])
        if st == "less_or_equal":
            return v <= float(m["hi"])
        if st == "between":
            return float(m["lo"]) <= v <= float(m["hi"])
    except (KeyError, TypeError, ValueError):
        return None
    return None


def _payout(legs: Dict[str, float], yes: Callable[[str], bool]) -> float:
    """Contracts paid ($1 each) under one outcome: a YES leg when its market is
    YES, a NO leg when it is not."""
    return sum((q if yes(t) else 0.0) if q > 0 else (0.0 if yes(t) else -q) for t, q in legs.items())


def g_ladder(legs: Dict[str, float], meta: Dict[str, dict]) -> Optional[float]:
    """The legs' guaranteed payout on a strike ladder: the least over the
    underlying's values at, around and between every strike."""
    if not legs:
        return 0.0
    ms = {t: meta.get(t) or {} for t in legs}
    pts = sorted({float(x) for m in ms.values() for x in (m.get("lo"), m.get("hi"))
                  if isinstance(x, (int, float)) and math.isfinite(x)})
    if not pts:
        return None
    eps = 1e-6
    vals = [pts[0] - 1.0, pts[-1] + 1.0] + [p + d for p in pts for d in (-eps, 0.0, eps)] \
        + [(a + b) / 2.0 for a, b in zip(pts, pts[1:])]
    best = None
    for v in vals:
        ys = {t: _yes_at(ms[t], v) for t in legs}
        if any(y is None for y in ys.values()):
            return None
        tot = _payout(legs, ys.__getitem__)
        best = tot if best is None else min(best, tot)
    return best


def g_exclusive(legs: Dict[str, float], none: bool = True) -> float:
    """The legs' guaranteed payout when at most one market resolves YES: the
    least over each held market YES alone, and (`none`) none of them."""
    if not legs:
        return 0.0
    outs = list(legs) + ([None] if none else [])
    return min(_payout(legs, lambda t, i=i: t == i) for i in outs)


MODELS = {"ladder": lambda legs, meta: g_ladder(legs, meta),
          "exclusive": lambda legs, meta: g_exclusive(legs, True),
          "exclusive, every outcome held": lambda legs, meta: g_exclusive(legs, False)}


def _models_for(legs: Dict[str, float], meta: Dict[str, dict], excl: Optional[bool]) -> List[str]:
    out = []
    if legs and all((meta.get(t) or {}).get("st") in LADDER_ST for t in legs):
        out.append("ladder")
    if excl is not False:               # Kalshi marks it mutually exclusive, or never read its flag
        out += ["exclusive", "exclusive, every outcome held"]
    return out


def _without(legs: Dict[str, float], take: Dict[str, float]) -> Tuple[Dict[str, float], bool]:
    """(the legs once `take` -- the bot's signed positions -- is sold, whether
    every taken leg was found the same way round in the account's legs)."""
    out, ok = dict(legs), True
    for t, q in take.items():
        a = out.get(t, 0.0)
        if not a or (a > 0) != (q > 0):
            ok = False
            continue
        rest = a - q if abs(q) < abs(a) else 0.0
        if abs(rest) > 1e-9:
            out[t] = rest
        else:
            out.pop(t, None)
    return out, ok


def refund_back(refund: float, legs: Dict[str, float], take: Dict[str, float], meta: Dict[str, dict],
                excl: Optional[bool]) -> dict:
    """What closing `take` (ticker -> the bot's signed position) takes back of
    the event's early-released collateral `refund` ($, Kalshi's measured
    figure; `legs` the account's positions on the event): the guaranteed payout
    before less after under each scenario model that reproduces `refund`
    (the largest when two do), else the upper bound min(refund, contracts)."""
    if refund < 0.005:
        return {"back": 0.0, "basis": "no refund on the event"}
    after, found = _without(legs, take)
    hits = []
    for name in _models_for(legs, meta, excl):
        g0 = MODELS[name](legs, meta)
        if g0 is None or abs(g0 - refund) > max(REFUND_TOL_USD, REFUND_TOL_FRAC * refund):
            continue
        g1 = MODELS[name](after, meta)
        if g1 is None:
            continue
        hits.append((max(0.0, min(refund, g0 - g1)), name))
    if hits:
        back, name = max(hits)
        return {"back": round(back, 2), "basis": f"MODELLED ({name}; reproduces Kalshi's refund)"
                + ("" if found else "; a leg not in the account read")}
    bound = min(refund, sum(abs(q) for q in take.values()))
    return {"back": round(bound, 2), "basis": "UPPER BOUND (no model reproduces Kalshi's refund)"}


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------

def load_portfolio(pf_dir: str, now: float) -> Tuple[dict, Optional[str]]:
    """The newest portfolio digest snapshot (pf_snapshot_<day>.json, 07:00 ET)
    made by `now`: Kalshi's per-event refund and the account's positions."""
    files = sorted(glob.glob(os.path.join(pf_dir, "pf_snapshot_*.json")), reverse=True)
    for p in files:
        try:
            with open(p, encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            continue
        at = _ts(d.get("created_utc"))
        if at is not None and at > now + 60:
            continue
        if isinstance(d.get("events"), dict) and isinstance(d.get("tickers"), dict):
            return d, d.get("created_utc")
    return {}, None


def load_exclusive(status_dir: str) -> Dict[str, Optional[bool]]:
    try:
        with open(os.path.join(status_dir, "event_exclusive.json"), encoding="utf-8") as fh:
            ev = (json.load(fh) or {}).get("events") or {}
        return {k: bool(v.get("x")) for k, v in ev.items() if isinstance(v, dict) and "x" in v}
    except (OSError, ValueError, AttributeError):
        return {}


def load_rate(moat_dir: str) -> Tuple[Optional[float], Optional[str]]:
    """(the book's net per $1k resting a day over the review's 30-day window,
    the day it is as of) from moat/priors.json."""
    try:
        with open(os.path.join(moat_dir, "priors.json"), encoding="utf-8") as fh:
            p = json.load(fh) or {}
    except (OSError, ValueError):
        return None, None
    return _fn((p.get("book") or {}).get("net_per_1k")), p.get("as_of")


def taker_fee(bid_c: float, qty: float) -> float:
    """Kalshi's taker fee on selling `qty` at `bid_c` (one order), in $:
    FEE_RATE x C x P x (1 - P), up to the cent."""
    if qty <= 0 or bid_c <= 0:
        return 0.0
    p = min(max(bid_c / 100.0, 0.0), 1.0)
    return math.ceil(FEE_RATE * 100.0 * qty * p * (1.0 - p) - 1e-9) / 100.0


def _walk(bids: List[Tuple[float, Optional[float]]], qty: float) -> Tuple[Optional[float], Optional[float]]:
    """(contracts the visible bids take, $ for them), best first; None without depth."""
    if any(n is None for _p, n in bids):
        return None, None
    left, got, usd = qty, 0.0, 0.0
    for p, n in bids:
        k = min(left, n)
        got += k
        usd += k * p / 100.0
        left -= k
        if left <= 1e-9:
            break
    return round(got, 2), round(usd, 2)


# ---------------------------------------------------------------------------
# The pass
# ---------------------------------------------------------------------------

def price_lines(rows: List[dict], books: Dict[str, dict], now: float, ref: date) -> Tuple[List[dict], dict]:
    """Each exit-book row priced up to its bid (measured, else modelled), its
    days and its fee; the refund and the verdict come after (finish_lines).
    Returns (lines, the haircut used)."""
    lines = []
    for r in rows:
        pos = _f(r.get("pos"))
        if not pos:
            continue
        last, bot = _fn(r.get("last_c")), _fn(r.get("mark_c"))
        raw = last if last is not None else bot
        long_ = pos > 0
        mark, src = raw, ("last trade" if last is not None else ("bot mark" if bot is not None else None))
        b = books.get(r["ticker"])
        if b is not None and mark is not None:
            # a stale print outside the read touch is no price: held inside it (the bot's touch_mark_cents rule)
            yb = b["yes"][0][0] if b["yes"] else None
            ya = 100.0 - b["no"][0][0] if b["no"] else None
            if not (yb is not None and ya is not None and yb > ya):
                mark = min(mark, ya) if ya is not None else mark
                mark = max(mark, yb) if yb is not None else mark
                if mark != raw:
                    src += ", held inside the read touch"
        x = {"ticker": r["ticker"], "event": r.get("event") or r["ticker"].rsplit("-", 1)[0],
             "family": r.get("family"), "side": "YES" if long_ else "NO", "pos": pos, "qty": abs(pos),
             "mark_raw_c": raw, "mark_c": mark, "mark_src": src,
             "value_c": (mark if long_ else 100.0 - mark) if mark is not None else None,
             "_raw_value": (raw if long_ else 100.0 - raw) if raw is not None else None}
        if b is not None:
            lv = b["yes" if long_ else "no"]
            x.update({"bid_c": lv[0][0] if lv else None, "bid_src": b["src"], "bid_measured": True,
                      "bid_age_min": round(max(0.0, now - b["ts"]) / 60.0, 1)})
            x["depth_ct"] = round(sum(n for _p, n in lv), 2) if b.get("depth") else None
            x["walk_ct"], x["walk_usd"] = _walk(lv, x["qty"]) if b.get("depth") else (None, None)
        else:
            x.update({"bid_c": None, "bid_src": None, "bid_measured": False, "bid_age_min": None,
                      "depth_ct": None, "walk_ct": None, "walk_usd": None})
        cd, how = close_date(r["ticker"], ref)
        x["close"], x["close_basis"] = (cd.isoformat() if cd else None), how
        x["days"] = max(0, (cd - ref).days) if cd else None
        lines.append(x)
    gaps = [x["_raw_value"] - x["bid_c"] for x in lines
            if x["bid_measured"] and x["bid_c"] is not None and x["_raw_value"] is not None]
    if len(gaps) >= HAIRCUT_MIN_N:
        hc = {"c": round(max(HAIRCUT_FLOOR_C, statistics.median(gaps)), 2), "n": len(gaps),
              "basis": f"the median gap between the held side at the mark and its measured bid, on {len(gaps)} lines"}
    else:
        hc = {"c": HAIRCUT_DEFAULT_C, "n": len(gaps),
              "basis": f"the default ({len(gaps)} measured lines, under {HAIRCUT_MIN_N})"}
    for x in lines:
        del x["_raw_value"]
        if not x["bid_measured"] and x["value_c"] is not None:
            x["bid_c"] = round(max(0.0, x["value_c"] - hc["c"]), 4)
            x["bid_src"] = "MODELLED (mark less the haircut)"
        bid = x["bid_c"]
        x["proceeds"] = round(bid * x["qty"] / 100.0, 2) if bid else 0.0
        x["fee"] = taker_fee(bid, x["qty"]) if bid and bid > DEAD_BID_C else 0.0
        x["give_up"] = (round((x["value_c"] - bid) * x["qty"] / 100.0 + x["fee"], 2)
                        if bid is not None and x["value_c"] is not None else None)
        x["upside"] = round((100.0 - bid) * x["qty"] / 100.0, 2) if bid is not None else None
    return lines, hc


def _event_legs(pf: dict) -> Tuple[Dict[str, Dict[str, float]], Dict[str, str]]:
    """({event: {ticker: the account's signed position}}, {ticker: event})."""
    legs: Dict[str, Dict[str, float]] = {}
    ev_of: Dict[str, str] = {}
    for e, tk in (pf.get("tickers") or {}).items():
        if not isinstance(tk, dict):
            continue
        for t, rec in tk.items():
            q = _f((rec or {}).get("pos"))
            ev_of[t] = e
            if abs(q) > 1e-9:
                legs.setdefault(e, {})[t] = q
    return legs, ev_of


def finish_lines(lines: List[dict], pf: dict, meta: Dict[str, dict], excl: Dict[str, Optional[bool]],
                 rate: Optional[float]) -> None:
    """Each line's refund take-back, cash freed, earnings, ratio and verdict."""
    legs, ev_of = _event_legs(pf)
    events = pf.get("events") or {}
    for x in lines:
        e = ev_of.get(x["ticker"]) or x["event"]
        x["event"] = e
        ref = _f((events.get(e) or {}).get("refund")) if pf else 0.0
        x["refund_event"] = round(ref, 2)
        if not pf:
            rb = {"back": 0.0, "basis": "not read (no portfolio snapshot): the cash may overstate"}
        else:
            rb = refund_back(ref, legs.get(e, {}), {x["ticker"]: x["pos"]}, meta, excl.get(e))
        x["refund_back"], x["refund_basis"] = rb["back"], rb["basis"]
        x["cash"] = round(x["proceeds"] - x["fee"] - x["refund_back"], 2)
        x["earn"] = (round(max(0.0, x["cash"]) * rate / 1000.0 * x["days"], 2)
                     if rate is not None and x["days"] is not None else None)
        gu = x["give_up"]
        x["ratio"] = (round(x["cash"] / gu, 2) if gu is not None and gu > 0 and x["cash"] > 0 else None)
        bid = x["bid_c"]
        if bid is None or bid <= DEAD_BID_C:
            x["verdict"] = NOTHING
            x["why"] = (f"bid {bid:g}c" if bid is not None else "no bid on the held side" if x["bid_measured"]
                        else "no book read and no mark")
        elif x["cash"] < MIN_FREE_USD:
            x["verdict"] = NOTHING
            x["why"] = ("the event's refund takes it back" if x["refund_back"] > 0
                        and x["proceeds"] - x["fee"] >= MIN_FREE_USD else "frees under $1")
        elif gu is None:
            x["verdict"], x["why"] = HOLD, "no mark"
        elif gu <= 0:
            x["verdict"], x["why"] = CLOSE, "gives nothing up at the mark"
        elif x["earn"] is None:
            x["verdict"], x["why"] = HOLD, ("no close date" if x["days"] is None else "no book rate")
        elif x["earn"] > gu:
            x["verdict"], x["why"] = CLOSE, "the freed cash earns more than it gives up"
        else:
            x["verdict"], x["why"] = HOLD, "gives up more than the freed cash earns"


def at_bid(x: dict) -> bool:
    """The held side at the mark is its own bid (mostly a stale print held at
    the read touch): the give-up is the taker fee alone, a floor, and the line
    ranks near the top on that floor."""
    return (x.get("bid_measured") and x.get("value_c") is not None and x.get("bid_c") is not None
            and abs(x["value_c"] - x["bid_c"]) < 1e-9)


def _close_key(x: dict):
    gu = x["give_up"] or 0.0
    return (0 if gu <= 0 else 1, -(x["ratio"] or 0.0), -x["cash"])


def totals(lines: List[dict], pf: dict, meta: Dict[str, dict], excl: Dict[str, Optional[bool]]) -> dict:
    """The book's totals; the CLOSE lines' cash counts each event's refund
    take-back once, for its CLOSE lines together."""
    def s(xs, k):
        return round(sum(_f(x.get(k)) for x in xs), 2)

    cl = [x for x in lines if x["verdict"] == CLOSE]
    ho = [x for x in lines if x["verdict"] == HOLD]
    no = [x for x in lines if x["verdict"] == NOTHING]
    legs, _ev = _event_legs(pf)
    events = pf.get("events") or {}
    joint, by_ev = 0.0, {}
    for x in cl:
        if x["refund_event"] > 0:
            by_ev.setdefault(x["event"], {})[x["ticker"]] = x["pos"]
    for e, take in by_ev.items():
        joint += refund_back(_f((events.get(e) or {}).get("refund")), legs.get(e, {}), take, meta,
                             excl.get(e))["back"]
    q_all = sum(x["qty"] for x in lines) or 1.0
    thin = [x for x in cl if x["walk_ct"] is not None and x["walk_ct"] < x["qty"] - 1e-6]
    mod = [x for x in cl if not x["bid_measured"]]
    ab = [x for x in cl if at_bid(x)]
    cash_close = round(s(cl, "proceeds") - s(cl, "fee") - joint, 2)
    return {
        "lines": len(lines), "contracts": round(sum(x["qty"] for x in lines)),
        "value_at_mark": round(sum(_f(x["value_c"]) * x["qty"] / 100.0 for x in lines), 2),
        "close": {"lines": len(cl), "contracts": round(sum(x["qty"] for x in cl)), "proceeds": s(cl, "proceeds"),
                  "fee": s(cl, "fee"), "refund_back": round(joint, 2), "cash": cash_close,
                  "give_up": s(cl, "give_up"), "earn": s(cl, "earn"), "upside": s(cl, "upside"),
                  "free_lines": sum(1 for x in cl if (x["give_up"] or 0) <= 0),
                  "modelled_bid": {"lines": len(mod), "cash": s(mod, "cash")},
                  "at_bid": {"lines": len(ab), "cash": s(ab, "cash")},
                  "thin": {"lines": len(thin), "cash": s(thin, "cash"), "visible_usd": s(thin, "walk_usd")}},
        "hold": {"lines": len(ho), "contracts": round(sum(x["qty"] for x in ho)), "cash": s(ho, "cash"),
                 "give_up": s(ho, "give_up"),
                 "no_date": sum(1 for x in ho if x["why"] == "no close date")},
        "nothing": {"lines": len(no), "contracts": round(sum(x["qty"] for x in no)),
                    "share_lines": round(len(no) / len(lines), 3) if lines else None,
                    "share_contracts": round(sum(x["qty"] for x in no) / q_all, 3),
                    "no_bid": sum(1 for x in no if x["why"] == "no bid on the held side"),
                    "dead_bid": sum(1 for x in no if x["why"].startswith("bid ")),
                    "refund": sum(1 for x in no if x["why"] == "the event's refund takes it back"),
                    "under_1": sum(1 for x in no if x["why"] == "frees under $1")},
        "refund": {"lines": sum(1 for x in lines if x["refund_event"] > 0),
                   "events": len({x["event"] for x in lines if x["refund_event"] > 0}),
                   "modelled": sum(1 for x in lines if x["refund_event"] > 0 and x["refund_basis"].startswith("MOD")),
                   "bound": sum(1 for x in lines if x["refund_event"] > 0 and x["refund_basis"].startswith("UPPER"))},
    }


def build(day: date, rv, now: Optional[float] = None) -> dict:
    """The whole pass for the review day (rv: the imm_review module, for its
    exit book and paths). Read-only."""
    now = time.time() if now is None else float(now)
    ex = rv.exit_book(day, top=None)
    out = {"day": day.isoformat(), "generated": now, "ledger": "R-261214-09", "read_only": True}
    if ex.get("note") or ex.get("error"):
        out["note"] = ex.get("note") or ex.get("error")
        return out
    rows = ex.get("rows") or []
    snap_ts = _fn(ex.get("snapshot_ts")) or now
    ref = datetime.fromtimestamp(snap_ts, timezone.utc).date()
    books = read_books(rv.STATUS_DIR, {r["ticker"] for r in rows}, now)
    pf, pf_at = load_portfolio(os.path.dirname(rv.BALANCE_CSV), now)
    meta = rv._markets_meta() or {}
    excl = load_exclusive(rv.STATUS_DIR)
    rate, rate_as_of = load_rate(rv.MOAT_DIR)
    lines, hc = price_lines(rows, books, now, ref)
    finish_lines(lines, pf, meta, excl, rate)
    lines.sort(key=lambda x: ({CLOSE: 0, HOLD: 1, NOTHING: 2}[x["verdict"]],) + _close_key(x))
    cum_c = cum_g = 0.0
    for x in lines:
        if x["verdict"] != CLOSE:
            break
        cum_c += x["cash"]
        cum_g += x["give_up"] or 0.0
        x["cum_cash"], x["cum_give_up"] = round(cum_c, 2), round(cum_g, 2)
    src: Dict[str, int] = {}
    for x in lines:
        if not x["bid_measured"]:
            k = "modelled" if x["bid_c"] is not None else "no book read and no mark"
        elif x["bid_c"] is None:
            k = "measured, no bid on the held side"
        else:
            k = x["bid_src"].split(" (")[0]
        src[k] = src.get(k, 0) + 1
    out.update({
        "snapshot_at": ex.get("snapshot_at"), "snapshot_ts": snap_ts, "exit_book": {
            k: ex.get(k) for k in ("markets", "contracts", "unrealized", "closed_day", "riding")},
        "inputs": {"bid_sources": src, "book_tail_mb": round(BOOK_TAIL_BYTES / (1 << 20), 1),
                   "book_max_age_h": BOOK_MAX_AGE_H, "haircut": hc,
                   "rate_net_per_1k_day": rate, "rate_as_of": rate_as_of,
                   "portfolio_snapshot": pf_at, "exclusive_flags": len(excl),
                   "dead_bid_c": DEAD_BID_C, "min_free_usd": MIN_FREE_USD, "fee_rate": FEE_RATE},
        "totals": totals(lines, pf, meta, excl),
        "lines": lines})
    return out


def run(day: date, rv, now: Optional[float] = None, write: bool = True) -> dict:
    """build, then write <review dir>/<day>/exit_value.json (its one write)."""
    d = build(day, rv, now=now)
    if write:
        p = os.path.join(rv.REVIEW_DIR, day.isoformat(), FILE)
        rv._write_json(p, d)
        d["path"] = p
    return d


def review_block(d: dict, top: int = TOP) -> dict:
    """The pack's copy: everything but the lines, and the top CLOSE lines."""
    out = {k: v for k, v in d.items() if k != "lines"}
    out["top"] = [x for x in d.get("lines") or [] if x.get("verdict") == CLOSE][:top]
    return out


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------

def _u(x, signed: bool = False) -> str:
    if x is None:
        return "n/a"
    x = _f(x)
    s = "${:,.0f}".format(abs(x)) if abs(x) >= 1000 else "${:,.2f}".format(abs(x))
    return ("-" if x < 0 else ("+" if signed else "")) + s


def _c(x) -> str:
    return "n/a" if x is None else f"{_f(x):.1f}c"


def render(d: Optional[dict], a: Callable[[str], None], top: int = TOP) -> None:
    a("\n## 2c. The exit book priced: collateral against residual upside (R-261214-09)")
    if not d:
        a("- not collected (IMM_REVIEW_EXIT_VALUE=0 turns it off)")
        return
    if d.get("error"):
        a(f"- ERROR: {d['error']}")
        return
    if d.get("note"):
        a(f"- {d['note']}")
        return
    t, i = d.get("totals") or {}, d.get("inputs") or {}
    cl, ho, no, rf = t.get("close") or {}, t.get("hold") or {}, t.get("nothing") or {}, t.get("refund") or {}
    hc = i.get("haircut") or {}
    a(f"Every exit-book market (section 2: {t.get('lines')} held markets whose program no longer pays, "
      f"{_f(t.get('contracts')):,.0f} contracts, the bot's snapshot at {d.get('snapshot_at')} ET), priced for a "
      "close: the held side's bid [M where read], the cash the sale frees net of the taker fee [MOD] and of the "
      "collateral Kalshi released early on the event that the sale takes back [MOD where a model reproduces "
      "Kalshi's refund, else its upper bound], the give-up at the mark [MOD], and what the freed cash earns at "
      f"the book's net {_u(i.get('rate_net_per_1k_day'))} per $1k resting a day (moat priors as of "
      f"{i.get('rate_as_of')}) over the days to close [MOD: the ticker's date]. **Closing is Jack's call: this "
      "places nothing.**")
    bs = i.get("bid_sources") or {}
    a("- Bids: " + ", ".join(f"{k} {v}" for k, v in sorted(bs.items(), key=lambda kv: -kv[1]))
      + f"; a modelled bid is the held side at the mark less {_f(hc.get('c')):g}c ({hc.get('basis')}). Refunds "
      f"from the portfolio snapshot of {i.get('portfolio_snapshot') or 'n/a (not read)'}: {rf.get('lines', 0)} "
      f"lines on {rf.get('events', 0)} events carry one ({rf.get('modelled', 0)} modelled, {rf.get('bound', 0)} "
      "at the bound).")
    a(f"- **CLOSE: {cl.get('lines', 0)} lines free {_u(cl.get('cash'))}** (sale {_u(cl.get('proceeds'))}, fee "
      f"{_u(cl.get('fee'))}, refund taken back {_u(cl.get('refund_back'))}) for a give-up of "
      f"{_u(cl.get('give_up'))} [MOD]; the freed cash earns {_u(cl.get('earn'))} to their closes [MOD]; "
      f"{cl.get('free_lines', 0)} give nothing up at the mark. Upside left if held: {_u(cl.get('upside'))}. "
      f"{(cl.get('modelled_bid') or {}).get('lines', 0)} of them on a modelled bid "
      f"({_u((cl.get('modelled_bid') or {}).get('cash'))}); {(cl.get('thin') or {}).get('lines', 0)} hold more "
      f"than the visible bids take ({_u((cl.get('thin') or {}).get('cash'))} at the touch, "
      f"{_u((cl.get('thin') or {}).get('visible_usd'))} into the visible book). "
      f"{(cl.get('at_bid') or {}).get('lines', 0)} are priced at their own bid "
      f"({_u((cl.get('at_bid') or {}).get('cash'))}; marked *): the last trade sat at or outside the read touch, "
      "so their give-up is the taker fee alone, a floor, and they rank high on it.")
    a(f"- HOLD: {ho.get('lines', 0)} lines ({_u(ho.get('cash'))} freeable for {_u(ho.get('give_up'))} given up; "
      f"{ho.get('no_date', 0)} with no date in the ticker). **NOTHING TO FREE: {no.get('lines', 0)} lines, "
      f"{_pct(no.get('share_lines'))} of the exit book and {_pct(no.get('share_contracts'))} of its contracts** "
      f"(no bid {no.get('no_bid', 0)}, bid {DEAD_BID_C:g}c or under {no.get('dead_bid', 0)}, the event's refund "
      f"takes it back {no.get('refund', 0)}, under $1 {no.get('under_1', 0)}).")
    rows = (d.get("top") or [x for x in d.get("lines") or [] if x.get("verdict") == CLOSE])[:top]
    if not rows:
        return
    a(f"\nThe CLOSE list, most cash per dollar given up first (top {len(rows)}; every line in "
      f"daily_review/{d.get('day')}/{FILE}):")
    a("| # | Market | Held | Held side at the mark | Its bid | Cash freed | Give-up [MOD] | Upside | Days [MOD] "
      "| Earns [MOD] | Running freed / given up |")
    a("|---:|---|---:|---:|---|---:|---:|---:|---:|---:|---:|")
    for n, x in enumerate(rows, 1):
        bid = (f"{_c(x.get('bid_c'))} "
               + ("[M]" if x.get("bid_measured") else "[MOD]")
               + (f", the book takes {_f(x['walk_ct']):,.0f}" if x.get("walk_ct") is not None
                  and x["walk_ct"] < x["qty"] else ""))
        cash = _u(x.get("cash")) + (f" (refund -{_u(x['refund_back'])})" if _f(x.get("refund_back")) > 0 else "")
        gu = _u(x.get("give_up")) + (" *" if at_bid(x) else "")
        a(f"| {n} | {x['ticker']} | {_f(x['qty']):,.0f} {x['side']} | {_c(x.get('value_c'))} | {bid} | {cash} | "
          f"{gu} | {_u(x.get('upside'))} | {x.get('days') if x.get('days') is not None else 'n/a'} "
          f"| {_u(x.get('earn'))} | {_u(x.get('cum_cash'))} / {_u(x.get('cum_give_up'))} |")


def _pct(v) -> str:
    return "n/a" if v is None else f"{_f(v) * 100:.0f}%"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--day", help="ET day (default: yesterday)")
    ap.add_argument("--top", type=int, default=TOP)
    ap.add_argument("--json", action="store_true", help="print the totals and top lines as JSON")
    a = ap.parse_args(argv)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import imm_review as rv
    day = date.fromisoformat(a.day) if a.day else rv.prior_et_day()
    d = run(day, rv)
    blk = review_block(d, a.top)
    if a.json:
        print(json.dumps(blk, indent=1, default=str))
    else:
        render(blk, print, a.top)
        if d.get("path"):
            print(f"\n(wrote {d['path']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
