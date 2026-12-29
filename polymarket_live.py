"""What Polymarket US says happened to our orders, for the live fair test.

Our own trades are the ledger: the account also holds positions from October and Jack trades
it by hand, so neither its cash nor its net position is ours to score. A trade row always
carries both sides and one of them is a stranger's, so a fill is ours by ORDER ID only.

The position list and the trade list do not move together. Reconciler says which part of
either is news: a fill seen first in the position protects the quotes at once and is booked
when its trade row arrives, without counting twice.

Pure apart from the reads through the client it is given.
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Dict, List, Optional

PAGE = 100
MAX_PAGES = 50
SEEN_MAX = 2000          # trade ids remembered; a page is 100
STRANGER_S = 600.0       # a trade nobody claimed is looked at again this long: the order that
                         # made it may still turn up as ours
DEAD_STATES = ("BUST", "CANCEL", "REJECT", "FAIL")


@dataclass(frozen=True)
class Fill:
    """One execution of an order of ours. `px` in dollars (YES), `left` contracts still resting."""
    trade_id: str
    order_id: str
    slug: str
    side: str
    qty: float
    px: float
    left: Optional[float]
    rebate: Optional[float]      # dollars the exchange paid us (+) or took (-)
    at: str
    taker: bool

    @property
    def signed(self) -> float:
        return self.qty if self.side == "bid" else -self.qty


def number(x) -> Optional[float]:
    """A plain number, a numeric string, or an Amount."""
    try:
        return float(x.get("value") if isinstance(x, dict) else x)
    except (TypeError, ValueError):
        return None


def fills_of(trade: dict, mine: Callable[[dict], bool], side_of: Callable[[dict], Optional[str]]) -> List[Fill]:
    """Our fills in a trade row (none, one, or both sides)."""
    out = []
    for key, taker in (("passiveExecution", False), ("aggressorExecution", True)):
        ex = trade.get(key) or {}
        o = ex.get("order") or {}
        qty, px, side = number(ex.get("lastShares")), number(ex.get("lastPx")), side_of(o)
        if not o.get("id") or not qty or px is None or side is None or not mine(o):
            continue
        fee = number(ex.get("commissionNotionalCollected"))
        out.append(Fill(str(trade.get("id")), o["id"], o.get("marketSlug") or trade.get("marketSlug") or "", side,
                        qty, px, number(o.get("leavesQuantity")), None if fee is None else -fee,
                        ex.get("transactTime") or trade.get("createTime") or "", taker))
    return out


class TradeTape:
    """The account's trades, each handed out once. `since` = the first live start."""

    def __init__(self, since: float, parse: Callable[[str], Optional[datetime]], seen: Optional[List[str]] = None):
        self.since = since
        self.parse = parse
        self.seen: Dict[str, None] = dict.fromkeys(seen or [])

    def _ts(self, trade: dict) -> float:
        t = self.parse(trade.get("createTime"))
        return t.timestamp() if t else float("inf")

    def read(self, client) -> List[dict]:
        """The rows not handled yet, oldest first. A whole page is read past the first known
        row, so one that was listed late is still found."""
        out, cursor = [], None
        for _ in range(MAX_PAGES):
            page = client.trades(limit=PAGE, cursor=cursor)
            rows = [a.get("trade") or {} for a in page.get("activities") or []]
            old = False
            for t in rows:
                if str(t.get("id")) in self.seen or self._ts(t) < self.since:
                    old = True
                elif not any(s in (t.get("state") or "") for s in DEAD_STATES):
                    out.append(t)
            cursor = page.get("nextCursor")
            if old or not rows or not cursor or page.get("eof"):
                break
        return sorted(out, key=self._ts)

    def done(self, trade: dict, ours: bool, now: float) -> None:
        """Do not hand this row out again."""
        if ours or now - self._ts(trade) > STRANGER_S:
            self.seen[str(trade.get("id"))] = None
            while len(self.seen) > SEEN_MAX:
                del self.seen[next(iter(self.seen))]


def _shared(a: float, b: float) -> float:
    """The part two signed amounts have in common."""
    if a * b <= 0:
        return 0.0
    return a if abs(a) < abs(b) else b


class Reconciler:
    """Signed contracts by market: what the position moved without a trade row yet, and what
    was booked from a trade row the position does not show yet."""

    def __init__(self, net: Dict[str, float]):
        self.net = dict(net)
        self.early: Dict[str, float] = {}      # in the position, no trade row yet
        self.owed: Dict[str, float] = {}       # in a trade row, not in the position yet

    def trade(self, slug: str, signed: float) -> float:
        """Book a trade; returns the part nothing has shown before."""
        known = _shared(self.early.get(slug, 0.0), signed)
        self.early[slug] = self.early.get(slug, 0.0) - known
        self.owed[slug] = self.owed.get(slug, 0.0) + signed - known
        return signed - known

    def position(self, slug: str, net: float) -> float:
        """Take the new net position; returns the change no trade row explains."""
        d = net - self.net.get(slug, 0.0)
        self.net[slug] = net
        known = _shared(self.owed.get(slug, 0.0), d)
        self.owed[slug] = self.owed.get(slug, 0.0) - known
        self.early[slug] = self.early.get(slug, 0.0) + d - known
        return d - known

    def settle(self, slug: str) -> None:
        self.early.pop(slug, None)
        self.owed.pop(slug, None)
