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

A connection takes 10 subscriptions of 100 markets, and the 11th ends it ("max subscriptions per
connection reached": six times 2027-01-01, each at the 11th, and again at the 11th on a connection
opened to count them). So the books come over as many connections as the markets need, plus one
that takes what a ranking adds: a `Lane` each (Jack 2027-01-01: "Remove market limit"). Two ran
beside the bot's own that day and it lost nothing.

KalshiStream watches Kalshi's books for the markets priced from them (Jack 2026-12-30: "Why not do
kalshi live stream ?"). It is an alarm, never a price: a move there brings the next pass forward,
and that pass reads the order books itself. While it is down the bot still reads them every pass.
"""
import json
import ssl
import threading
import time
from typing import Callable, Dict, Iterable, List, Optional, Set

from kalshi_ws import KalshiFeed, WSClosed, WSConnection, WSError
from polymarket_fair import TWIN_MIN_SIZE

URL = "wss://api.polymarket.us"
MARKETS, PRIVATE = "/v1/ws/markets", "/v1/ws/private"
CHUNK = 100              # markets per subscription (their limit)
SUBS_MAX = 10            # subscriptions a connection takes (measured; see above)
LANE_MAX = CHUNK * SUBS_MAX
LANES_MAX = 3            # connections for books at once: this many ran side by side 2027-01-01, more is untried
LEFT_MAX = 100           # markets we no longer quote, before a new connection drops them
TURN_S = 1.0             # how long a quiet socket keeps the thread from its other work
PING_S = 10.0
QUIET_S = 25.0           # nothing heard for this long, not even a pong: the connection is dead
RETRY_S = (1.0, 60.0)    # the wait before connecting again doubles from the first to the second
STEADY_S = 60.0          # a connection counts as back once it has lasted this long
KALSHI, KALSHI_PATH = "wss://api.elections.kalshi.com", "/trade-api/ws/v2"
MOVE = 0.01              # Kalshi's middle this far from the one a pass priced from calls the next pass
GATHER_S = 0.2           # the changes of one move are looked at together


class Stream(threading.Thread):
    """One socket, opened again whenever it drops. All three run on this thread, and an exception
    in any of them drops the connection: `on_open(conn)`, `on_turn(conn)` about once a second, and
    `on_message(dict)`."""

    def __init__(self, path: str, sign: Callable[[str, str], Dict[str, str]], log: Callable[[str], None],
                 on_open: Callable, on_turn: Callable, on_message: Callable[[dict], None], connect: Callable,
                 label: str = ""):
        self.label = label or path               # in the log: the path, and which connection of several
        super().__init__(name="pmimm" + self.label.replace("/", "-"), daemon=True)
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
                    self.log(f"stream {self.label} dropped: {e!r}"[:300])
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
                        self.log(f"stream {self.label} is back")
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


class Lane:
    """One /v1/ws/markets connection and the markets it carries. The bot's thread gives it `want`,
    a new set each time; everything else is its own thread's."""

    def __init__(self, feed: "PolymarketFeed", n: int):
        self.feed, self.closed = feed, False
        self.want: Set[str] = set()
        self.asked: Set[str] = set()             # on this connection
        self.got: Set[str] = set()               # the books it has put in feed.books
        self.subs = 0                            # subscriptions used on this connection
        self.stream = Stream(MARKETS, feed.sign, feed.log, self._open, self._subscribe, self._on_book, feed.connect,
                             label=MARKETS if n == 1 else f"{MARKETS}#{n}")

    def free(self, more: int) -> bool:
        """Whether `more` new markets and one further fit without a new connection. One that is
        not connected asks for all its markets at once when it is."""
        waiting = len(self.want - self.asked) + more + 1
        return self.stream.conn is None or self.subs + -(-waiting // CHUNK) <= SUBS_MAX

    def _open(self, conn) -> None:
        for slug in self.got:                    # nothing from before the break is served
            self.feed.books.pop(slug, None)
        self.asked, self.got, self.subs = set(), set(), 0

    def _subscribe(self, conn) -> None:
        """Ask for what is new: naming a market twice refuses the whole request, and there is
        no way to drop one, so a new connection does that. It also does when the subscriptions
        are used up: it then asks for every market in full requests."""
        want = self.want
        if len(self.asked - want) > LEFT_MAX:
            raise WSClosed("too many markets we no longer quote")
        rows = sorted(want - self.asked)
        if self.subs and self.subs + -(-len(rows) // CHUNK) > SUBS_MAX:
            raise WSClosed("no subscription left on this connection")
        rows = rows[:CHUNK * (SUBS_MAX - self.subs)]
        for slug in rows:                        # whatever another connection left of it
            if slug not in self.got:
                self.feed.books.pop(slug, None)
        for i in range(0, len(rows), CHUNK):
            self.feed._n += 1
            self.subs += 1
            conn.send_json({"subscribe": {"requestId": f"books-{self.feed._n}",
                                          "subscriptionType": "SUBSCRIPTION_TYPE_MARKET_DATA",
                                          "marketSlugs": rows[i:i + CHUNK]}})
        self.asked.update(rows)

    def _on_book(self, msg: dict) -> None:
        md = msg.get("marketData") or {}
        slug = md.get("marketSlug")
        if not slug or self.closed:
            return
        self.got.add(slug)
        self.feed.books[slug] = md
        why = self.feed.look(slug, md)
        if why:
            self.feed.nudge(why)


class PolymarketFeed:
    """`look(slug, book)` runs on a stream's thread at every change and says why the bot should
    not wait for its next pass, or ''. `woke` is set then, and at a fill; `why` is the reason.
    `markets` is the first connection for books, which is never closed; `lanes` has them all."""

    def __init__(self, sign: Callable[[str, str], Dict[str, str]], look: Callable[[str, dict], str],
                 log: Callable[[str], None], connect: Callable = WSConnection):
        self.look, self.sign, self.log, self.connect = look, sign, log, connect
        self.woke = threading.Event()
        self.why = ""
        self.books: Dict[str, dict] = {}
        self.want: Set[str] = set()
        self._n = self._opened = self._gone = self._out = 0
        self._started = False
        self._lane: Dict[str, Lane] = {}         # market -> the connection that carries it
        self.lanes: List[Lane] = []
        self.markets = self._new_lane().stream
        self.fills = Stream(PRIVATE, sign, log, self._open_fills, lambda conn: None, self._on_execution, connect)

    def _new_lane(self) -> Lane:
        self._opened += 1
        lane = Lane(self, self._opened)
        self.lanes.append(lane)
        if self._started:
            lane.stream.start()
        return lane

    def start(self) -> None:
        self._started = True
        for lane in self.lanes:
            lane.stream.start()
        self.fills.start()

    def stop(self) -> None:
        for lane in self.lanes:
            lane.stream.stop()
        self.fills.stop()

    def set_markets(self, slugs: Iterable[str]) -> None:
        """What to carry, asked for on each connection's next turn. A market stays on its
        connection. A new one goes where it costs no new connection: where it is still subscribed,
        else the first with a subscription left; with none left, a further connection while there
        is only what the markets need (so one takes what the rankings add), else the smallest,
        which connects again for it. What LANES_MAX connections cannot carry is read from REST."""
        self.want = want = set(slugs)
        for slug in [s for s in self._lane if s not in want]:
            del self._lane[slug]
        for lane in self.lanes:
            if not lane.want <= want:
                lane.want = lane.want & want
        adds: Dict[Lane, Set[str]] = {}
        out = 0
        for slug in sorted(want - self._lane.keys()):
            lane = self._pick(slug, adds)
            if lane is None:
                out += 1
                continue
            adds.setdefault(lane, set()).add(slug)
            self._lane[slug] = lane
        for lane, new in adds.items():
            lane.want = lane.want | new
        if out and not self._out:
            self.log(f"{out} markets fit on no stream connection ({LANES_MAX} of {LANE_MAX}): their books come from REST")
        self._out = out
        for lane in [x for x in self.lanes[1:] if not x.want]:      # the first stays: `markets`
            lane.closed = True
            lane.stream.stop()
            self.lanes.remove(lane)
            self._gone += lane.stream.drops
            for slug in lane.got:
                self.books.pop(slug, None)

    def _pick(self, slug: str, adds: Dict[Lane, Set[str]]) -> Optional[Lane]:
        more = {lane: len(adds.get(lane, ())) for lane in self.lanes}
        room = [lane for lane in self.lanes if len(lane.want) + more[lane] < LANE_MAX]
        for lane in room:
            if slug in lane.asked:
                return lane
        for lane in room:
            if lane.free(more[lane]):
                return lane
        if len(self.lanes) < min(-(-len(self.want) // LANE_MAX) + 1, LANES_MAX):
            return self._new_lane()
        return min(room, key=lambda lane: len(lane.want) + more[lane]) if room else None

    def lane(self, slug: str) -> Stream:
        """The connection that carries this market's book."""
        return self._lane.get(slug, self.lanes[0]).stream

    def alive(self) -> bool:
        """Whether every book comes from a stream now."""
        return all(lane.stream.alive() for lane in self.lanes)

    def book(self, slug: str) -> Optional[dict]:
        """The book now, in REST's shape, or None: read REST."""
        return self.books.get(slug) if self.lane(slug).alive() else None

    def nudge(self, why: str) -> None:
        self.why = why
        self.woke.set()

    def status(self) -> dict:
        """`markets` is down while one of its connections is, since the first of them went."""
        down = [lane.stream.down_since for lane in self.lanes if lane.stream.down_since is not None]
        return {"markets": {"down_since": min(down) if down else None, "connections": len(self.lanes),
                            "drops": self._gone + sum(lane.stream.drops for lane in self.lanes)},
                "fills": {"down_since": self.fills.down_since, "drops": self.fills.drops}}

    def _open_fills(self, conn) -> None:
        conn.send_json({"subscribe": {"requestId": "orders", "subscriptionType": "SUBSCRIPTION_TYPE_ORDER"}})

    def _on_execution(self, msg: dict) -> None:
        ex = (msg.get("orderSubscriptionUpdate") or {}).get("execution") or {}
        if "FILL" in (ex.get("type") or ""):
            self.nudge("fill")


def kalshi_feed(log: Callable[[str], None]) -> KalshiFeed:
    import kalshi_reads                          # imported late: it builds the signed client
    client = kalshi_reads.signed_client()

    def headers() -> Dict[str, str]:
        ts = str(int(time.time() * 1000))
        return {"KALSHI-ACCESS-KEY": client.key_id, "KALSHI-ACCESS-TIMESTAMP": ts,
                "KALSHI-ACCESS-SIGNATURE": client.sign_pss_text(f"{ts}GET{KALSHI_PATH}")}
    return KalshiFeed(KALSHI + KALSHI_PATH, headers, log=log, want_fills=False, want_order_groups=False)


def middle(yes: Dict[float, float], no: Dict[float, float]) -> float:
    """Of a Kalshi order book, between the best levels a fair would take. An order of one contract
    does not move it, and a side swept empty counts as gone all the way."""
    bid, best_no = (max((p for p, q in side.items() if q >= TWIN_MIN_SIZE), default=0.0) for side in (yes, no))
    return (bid + 1 - best_no) / 2


class KalshiStream(threading.Thread):
    """`nudge("kalshi")` when Kalshi's middle leaves the one the last pass priced from (`watch`)
    by MOVE, and again at every further MOVE. A market without a book here says nothing."""

    def __init__(self, nudge: Callable[[str], None], log: Callable[[str], None], feed: Optional[KalshiFeed] = None):
        super().__init__(name="pmimm-kalshi", daemon=True)
        self.nudge, self.log = nudge, log
        self.feed = feed or kalshi_feed(log)
        self.want: Set[str] = set()
        self.used: Dict[str, float] = {}         # Kalshi's market -> the fair of the last pass
        self.calls = 0
        self.down_since: Optional[float] = time.time()
        self._seen: Optional[Dict[str, float]] = None
        self._told: Dict[str, float] = {}        # market -> the middle it was last reported at
        self._end = False

    def watch(self, tickers: Iterable[str], used: Dict[str, float]) -> None:
        """Once a pass: what it quotes on, and the middles it used. Nothing = switched off."""
        self.want, self.used = set(tickers), used
        self.feed.set_markets(self.want)

    def start(self) -> None:
        self.feed.start()
        super().start()

    def stop(self) -> None:
        self._end = True
        self.feed.stop()

    def run(self) -> None:
        said = ""
        while not self._end:
            try:
                self.feed.event_flag.wait(TURN_S)
                self.turn()
                said = ""
            except Exception as e:               # an alarm that breaks must not end: the next pass comes anyway
                if repr(e) != said:
                    said = repr(e)
                    self.log(f"Kalshi's stream: {said}"[:300])
            time.sleep(GATHER_S)

    def turn(self) -> None:
        changed, used = self.feed.drain()[0], self.used
        for t in changed & used.keys() if used is self._seen else used:      # a new pass: every market once
            self._look(t, used[t])
        self._seen = used
        ready = self.feed.ready(self.want)
        if 2 * ready >= len(self.want):
            self.down_since = None
        elif self.down_since is None:
            self.down_since = time.time()

    def _look(self, ticker: str, p: float) -> None:
        book = self.feed.book_levels(ticker)
        if book is None:
            return
        mid = middle(*book)
        if abs(mid - p) < MOVE - 1e-9:
            self._told.pop(ticker, None)
        elif abs(mid - self._told.get(ticker, p)) >= MOVE - 1e-9:
            self._told[ticker] = mid
            self.calls += 1
            self.nudge("kalshi")

    def status(self) -> dict:
        return {"down_since": self.down_since, "drops": self.feed.stats["disconnects"], "calls": self.calls,
                "markets": len(self.want), "ready": self.feed.ready(self.want)}
