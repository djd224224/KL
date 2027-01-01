#!/usr/bin/env python3
"""THE OLD ACCOUNT'S POSITIONS STAY IN THE CAPS (Jack 2027-01-01: "Yes", to "the old
account's positions keep counting toward the limits until they settle").

While two bots run, each publishes its book and the caps count both (incentive_mm, CAPS
OVER BOTH ACCOUNTS). When the main bot moves to the second account (MIRROR_RUNBOOK.md,
Phase 3) the old account's bot stops for good, and its positions would drop out of every
cap while they still ride. So:

* switch_accounts.py bots --do saves that bot's own book beside the main bot, BOOK_FILE:
  {ticker: [YES contracts, YES mark]}, with the old account's key ids. Never rewritten.
  No such file = nothing here runs, which is every day before the switch.
* The main bot counts it exactly as it counts a second bot's book: it only ever SHRINKS a
  room, and a close of our own position is never held back.
* Reader, a thread in the main bot, reads the old account every 5 minutes (GETs only, with
  the key the reports read it by, IMM_B_KALSHI_*) and lets a position go once it is gone:
  TWO complete reads in a row must agree. What counts = the saved size, or what the account
  still holds of it when that is less; a hand position there never adds to it. Marks are
  re-read hourly: they only size the group caps, for markets the main bot does not price.
* A read that fails, stops short, or is of any other account lets nothing go: the last
  count stands (HELD_FILE, so a restart goes on from it).

Off: IMM_SIB_POS_CAPS=off, as for two bots. Over when HELD_FILE's book is empty."""
import json
import math
import os
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

BOOK_FILE = "old_account_book.json"     # the switch writes it, once
HELD_FILE = "old_account_held.json"     # what of it still counts: the main bot's output
BASE = "https://api.elections.kalshi.com/trade-api/v2"    # the bot's own
EVERY_SECS = 300.0
MARKS_EVERY_SECS = 3600.0
PAGE, PAGES, TICKERS = 200, 60, 100
EPS = 1e-9

Book = Dict[str, Tuple[float, float]]


def _clean(raw: Any) -> Book:
    """{ticker: (contracts, mark)}; ValueError on anything else: unknown is not flat."""
    out: Book = {}
    if not isinstance(raw, dict):
        raise ValueError("no book in it")
    for t, v in raw.items():
        q, mk = float(v[0]), float(v[1])
        if not (math.isfinite(q) and math.isfinite(mk)):
            raise ValueError(f"{t}: {v}")
        if abs(q) >= EPS:
            out[str(t)] = (q, mk)
    return out


def _write(path: str, rec: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, separators=(",", ":"))
    os.replace(tmp, path)


def save_book(folder: str, pos: Dict[str, float], marks: Dict[str, float], keys: Iterable[str],
              now: Optional[float] = None) -> int:
    """Write BOOK_FILE and read it back; the markets in it."""
    book = {t: [round(float(q), 4), round(float(marks.get(t, 50.0)), 2)]
            for t, q in sorted(pos.items()) if abs(float(q)) >= EPS}
    _write(os.path.join(folder, BOOK_FILE),
           {"taken_at": time.time() if now is None else now, "keys": sorted(k[:8].lower() for k in keys),
            "book": book})
    got = load(folder)
    if got is None or len(got["book"]) != len(book):
        raise ValueError(f"{BOOK_FILE} does not read back")
    return len(book)


def load(folder: str) -> Optional[dict]:
    """{"taken_at", "keys", "book"}; None = no file. ValueError when it cannot be read."""
    path = os.path.join(folder, BOOK_FILE)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return {"taken_at": float(d["taken_at"]), "keys": [str(k) for k in d["keys"]], "book": _clean(d["book"])}
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
        raise ValueError(f"{path} cannot be read ({type(e).__name__}: {e})") from None


def counted(folder: str, key_id: Optional[str] = None) -> Tuple[Book, float]:
    """(what counts now, when the old account was last read; 0 = not yet), from the two files.
    ({}, 0) = nothing to count: no saved book, or the bot signing with `key_id` (default:
    the one its saved state names) IS that account, the way back. ValueError when BOOK_FILE
    is there and cannot be read."""
    d = load(folder)
    if d is None:
        return {}, 0.0
    if key_id is None:
        with open(os.path.join(folder, "imm_state.json"), encoding="utf-8") as f:
            key_id = str(json.load(f).get("account_key_id") or "")
    if key_id[:8].lower() in d["keys"]:
        return {}, 0.0
    try:
        with open(os.path.join(folder, HELD_FILE), encoding="utf-8") as f:
            h = json.load(f)
        if float(h["taken_at"]) == d["taken_at"]:
            return _clean(h["book"]), float(h["read_at"])
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        pass                                     # none yet, or torn: the whole saved book counts
    return d["book"], 0.0


def still_held(saved: Book, reads: List[Dict[str, float]]) -> Book:
    """What of the saved book the reads leave: on each market the largest any of them still
    shows in the saved direction, never more than was saved."""
    out: Book = {}
    for t, (q, mk) in saved.items():
        way = 1.0 if q > 0 else -1.0
        n = min(abs(q), max([way * r.get(t, 0.0) for r in reads] + [0.0]))
        if n >= EPS:
            out[t] = (way * n, mk)
    return out


def read_positions(client: Any) -> Dict[str, float]:
    """{ticker: YES contracts} of every open market on the account; raises on a short read."""
    out: Dict[str, float] = {}
    cursor = None
    for _ in range(PAGES):
        resp = client.get_positions(limit=PAGE, cursor=cursor, settlement_status="unsettled")
        rows = resp.get("market_positions")
        if rows is None:
            raise ValueError("no market_positions in the reply")
        for p in rows:
            if p.get("ticker") and p.get("position") is not None:
                out[p["ticker"]] = float(p["position"])
        cursor = resp.get("cursor")
        if not cursor:
            return out
    raise ValueError(f"more than {PAGES} pages")


def read_marks(client: Any, tickers: Iterable[str]) -> Dict[str, float]:
    """{ticker: YES mark in cents}: the mid of a two-sided book, else the last trade."""
    out: Dict[str, float] = {}
    ts = sorted(tickers)
    for i in range(0, len(ts), TICKERS):
        for m in client.get_markets(limit=TICKERS, tickers=",".join(ts[i:i + TICKERS])).get("markets") or []:
            bid, ask, last = (float(m.get(k) or 0) * 100 for k in
                              ("yes_bid_dollars", "yes_ask_dollars", "last_price_dollars"))
            mk = (bid + ask) / 2 if 0 < bid < ask < 100 else last
            if m.get("ticker") and 0 < mk < 100:
                out[m["ticker"]] = mk
    return out


def old_client() -> Any:
    """The old account's client: the key the reports read the second account by."""
    import imm_account
    from KalshiClientsBaseV2ApiKey_FIXED import ExchangeClient
    acct = imm_account.resolve(instance="b")
    return ExchangeClient(exchange_api_base=BASE, key_id=acct.key_id,
                          private_key=imm_account.load_imm_key(acct))


class Reader:
    """The saved book, let go of as it settles. book() for the cycle; step() on its thread."""

    def __init__(self, folder: str, key_id: str, log: Callable[[str], None] = print,
                 make_client: Callable[[], Any] = old_client, clock: Callable[[], float] = time.time):
        self.folder, self.log, self.make_client, self.clock = folder, log, make_client, clock
        self.saved = load(folder)
        self.now = counted(folder, key_id)       # (book, read at): replaced whole, never edited
        self.on = bool(self.now[0])
        self.client: Any = None
        self.reads: List[Dict[str, float]] = []
        self.marks: Dict[str, float] = {}
        self.marks_at = self.said_at = -math.inf

    def book(self) -> Tuple[Book, float]:
        return self.now

    def _checked_client(self) -> Any:
        if self.client is None:
            c = self.make_client()
            ids = {str(k.get("api_key_id") or "")[:8].lower() for k in c.get("/api_keys").get("api_keys") or []}
            if not ids & set(self.saved["keys"]):
                raise RuntimeError(f"IMM_B_KALSHI_* signs on another account (keys {', '.join(sorted(ids)) or 'none'})")
            self.client = c
        return self.client

    def step(self) -> bool:
        """One read of the old account. Never raises; False = nothing was let go."""
        try:
            c = self._checked_client()
            self.reads = (self.reads + [read_positions(c)])[-2:]
        except Exception as e:  # noqa: BLE001
            self.reads = []                      # two in a row, or nothing goes
            if self.clock() - self.said_at >= 3600:
                self.said_at = self.clock()
                self.log(f"! the old account was not read ({type(e).__name__}: {str(e)[:200]}): "
                         f"its last count stands, {len(self.now[0]):,} market(s)")
            return False
        if len(self.reads) < 2:
            return False
        left = still_held(self.saved["book"], self.reads)
        if left and self.clock() - self.marks_at >= MARKS_EVERY_SECS:
            self.marks_at = self.clock()
            try:
                self.marks.update(read_marks(c, left))
            except Exception as e:  # noqa: BLE001
                self.log(f"! the old account's marks were not re-read ({type(e).__name__}: {str(e)[:120]})")
        was = self.now[0]
        self.now = ({t: (q, self.marks.get(t, mk)) for t, (q, mk) in left.items()}, self.clock())
        if len(left) != len(was):
            self.log(f"the old account: {len(was):,} -> {len(left):,} market(s) still count toward the caps"
                     + ("" if left else ": all settled"))
        try:
            _write(os.path.join(self.folder, HELD_FILE),
                   {"taken_at": self.saved["taken_at"], "read_at": self.now[1],
                    "book": {t: [round(q, 4), round(mk, 2)] for t, (q, mk) in self.now[0].items()}})
        except OSError as e:
            self.log(f"! {HELD_FILE} not written ({e})")
        return True

    def _run(self) -> None:
        while True:
            self.step()
            time.sleep(EVERY_SECS)

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="old-account").start()
