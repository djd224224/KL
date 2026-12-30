"""Polymarket's own streams, for the live fair test (Jack 2026-12-29: "Start live"; "It should
have same risk controls as kalshi").

The REST book comes from a public cache and can be 30 seconds old (`Cache-Control: max-age=30`,
measured 2026-12-29 on every market we quoted). Polymarket's docs say to stream books instead
(docs.polymarket.us/api-reference/rate-limits, "Don't poll"). Two sockets, one thread each:

- /v1/ws/markets sends a market's whole book when we subscribe and again at every change, about
  0.1 s after it: the same book, counts and transactTime as REST (36 of 36 markets, 12/29);
- /v1/ws/private sends our orders' executions. A fill only wakes the bot: it is still booked
  from the account's trade list.

The contract is the Kalshi feed's (kalshi_ws.py, whose socket this uses): a book is served only
while its connection is alive. Anything else is None, and the caller reads REST. Nothing here
places or cancels an order. Only the stream's own thread touches its socket: one TLS connection
does not take a read and a write from two threads at once.
"""
import json
import ssl
import threading
import time
from typing import Callable, Dict, Iterable, Optional, Set

from kalshi_ws import WSClosed, WSConnection, WSError

URL = "wss://api.polymarket.us"
MARKETS, PRIVATE = "/v1/ws/markets", "/v1/ws/private"
CHUNK = 100              # markets per subscription (their limit)
LEFT_MAX = 100           # markets we no longer quote, before a new connection drops them
TURN_S = 1.0             # how long a quiet socket keeps the thread from its other work
PING_S = 10.0
QUIET_S = 25.0           # nothing heard for this long, not even a pong: the connection is dead
RETRY_S = (1.0, 60.0)    # the wait before connecting again doubles from the first to the second
STEADY_S = 60.0          # a connection counts as back once it has lasted this long


class Stream(threading.Thread):
    """One socket, opened again whenever it drops. All three run on this thread, and an exception
    in any of them drops the connection: `on_open(conn)`, `on_turn(conn)` about once a second, and
    `on_message(dict)`."""

    def __init__(self, path: str, sign: Callable[[str, str], Dict[str, str]], log: Callable[[str], None],
                 on_open: Callable, on_turn: Callable, on_message: Callable[[dict], None], connect: Callable):
        super().__init__(name="pmimm" + path.replace("/", "-"), daemon=True)
        self.path, self.sign, self.log, self.connect = path, sign, log, connect
        self.on_open, self.on_turn, self.on_message = on_open, on_turn, on_message
        self.conn = None
        self.down_since: Optional[float] = time.time()     # None once a connection has been steady
        self.drops = 0
        self._again = self._end = False

    def alive(self) -> bool:
        conn = self.conn
        return conn is not None and not self._again and time.monotonic() - conn.last_rx <= QUIET_S

    def again(self) -> None:
        """Start over with a new connection."""
        self._again = True

    def stop(self) -> None:
        self._end = True

    def run(self) -> None:
        wait = RETRY_S[0]
        while not self._end:
            try:
                self._session()
            except Exception as e:                   # the socket, the handshake, or a message we cannot take
                if self.down_since is None or not self.drops:
                    self.log(f"stream {self.path} dropped: {e!r}"[:300])
                if self.down_since is None:
                    self.down_since, wait = time.time(), RETRY_S[0]
                self.drops += 1
                time.sleep(wait)
                wait = min(2 * wait, RETRY_S[1])

    def _session(self) -> None:
        headers = self.sign("GET", self.path)
        headers.pop("Content-Type", None)
        conn = self.connect(URL + self.path, headers=headers)
        conn.connect()
        try:
            conn.settimeout(TURN_S)
            self.on_open(conn)
            self._again = False
            self.conn = conn
            opened = pinged = time.monotonic()
            while not self._end:
                if self._again:
                    raise WSClosed("a new connection was asked for")
                now = time.monotonic()
                if now - conn.last_rx > QUIET_S:
                    raise WSClosed(f"nothing heard for {QUIET_S:.0f} s")
                if self.down_since is not None and now - opened >= STEADY_S:
                    self.down_since = None
                    if self.drops:
                        self.log(f"stream {self.path} is back")
                if now - pinged >= PING_S:
                    pinged = now
                    conn.ping()
                self.on_turn(conn)
                try:
                    _, raw = conn.recv_message()
                except (TimeoutError, ssl.SSLWantReadError):     # the second is a wait that ended on the clock's tick
                    continue
                msg = json.loads(raw)
                if msg.get("error"):
                    raise WSError(str(msg["error"]))
                self.on_message(msg)
        finally:
            self.conn = None
            conn.close()


class PolymarketFeed:
    """`look(slug, book)` runs on the stream's thread at every change and says why the bot should
    not wait for its next pass, or ''. `woke` is set then, and at a fill; `why` is the reason."""

    def __init__(self, sign: Callable[[str, str], Dict[str, str]], look: Callable[[str, dict], str],
                 log: Callable[[str], None], connect: Callable = WSConnection):
        self.look = look
        self.woke = threading.Event()
        self.why = ""
        self.books: Dict[str, dict] = {}
        self.want: Set[str] = set()
        self._asked: Set[str] = set()            # on this connection
        self._n = 0
        self.markets = Stream(MARKETS, sign, log, self._open_markets, self._subscribe, self._on_book, connect)
        self.fills = Stream(PRIVATE, sign, log, self._open_fills, lambda conn: None, self._on_execution, connect)

    def start(self) -> None:
        self.markets.start()
        self.fills.start()

    def stop(self) -> None:
        self.markets.stop()
        self.fills.stop()

    def set_markets(self, slugs: Iterable[str]) -> None:
        self.want = set(slugs)                   # asked for on the stream's next turn

    def book(self, slug: str) -> Optional[dict]:
        """The book now, in REST's shape, or None: read REST."""
        return self.books.get(slug) if self.markets.alive() else None

    def nudge(self, why: str) -> None:
        self.why = why
        self.woke.set()

    def status(self) -> dict:
        return {name: {"down_since": s.down_since, "drops": s.drops}
                for name, s in (("markets", self.markets), ("fills", self.fills))}

    def _open_markets(self, conn) -> None:
        self.books.clear()                       # nothing from before the break is served
        self._asked = set()

    def _subscribe(self, conn) -> None:
        """Ask for what is new: naming a market twice refuses the whole request, and there is
        no way to drop one, so a new connection does that."""
        want = self.want
        if len(self._asked - want) > LEFT_MAX:
            raise WSClosed("too many markets we no longer quote")
        rows = sorted(want - self._asked)
        for i in range(0, len(rows), CHUNK):
            self._n += 1
            conn.send_json({"subscribe": {"requestId": f"books-{self._n}",
                                          "subscriptionType": "SUBSCRIPTION_TYPE_MARKET_DATA",
                                          "marketSlugs": rows[i:i + CHUNK]}})
        self._asked.update(rows)

    def _on_book(self, msg: dict) -> None:
        md = msg.get("marketData") or {}
        slug = md.get("marketSlug")
        if not slug:
            return
        self.books[slug] = md
        why = self.look(slug, md)
        if why:
            self.nudge(why)

    def _open_fills(self, conn) -> None:
        conn.send_json({"subscribe": {"requestId": "orders", "subscriptionType": "SUBSCRIPTION_TYPE_ORDER"}})

    def _on_execution(self, msg: dict) -> None:
        ex = (msg.get("orderSubscriptionUpdate") or {}).get("execution") or {}
        if "FILL" in (ex.get("type") or ""):
            self.nudge("fill")
