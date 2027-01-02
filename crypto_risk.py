r"""crypto_risk.py -- the crypto fleet's shared risk gate: what the whole
book loses in a sharp move, per coin and across all coins, capped
(Jack 2026-11-30).

WHY. Every crypto cap was per market, per event or per bot, counted by YES
vs NO contract side. Nothing summed a coin across the monthly MAX / MIN,
weekly and annual bots, nothing summed the coins, and the annual per-coin
cap netted a "how high" long against a "how low" short although both are
long the coin. The 11/30 book was flat on direction (+$0.01 per 1%) yet
lost $450 if every coin fell 10% and $990 at 20%: the short "how low"
strikes pay out in a crash, which only a scenario loss sees.

THE SCENARIOS (Jack 2026-11-30: "$300 per coin, $800 on 10%, $2000 on 20%",
and to "scaling each coin by its 90-day move relative to BTC": "yes do
this"; then "raise to $500 per coin, $1.2k for all coins. then go live" --
the all-coins +-10% limit; +-20% stays $2,000):
  coin-10 / coin+10   that coin alone moves -10% / +10%      limit $500 a coin
  all-10  / all+10    BTC -10% / +10%, each coin x its beta  limit $1,200
  all-20  / all+20    BTC -20% / +20%, each coin x its beta  limit $2,000
A monthly touch bot whose event has a live liquidity reward program gates
against these limits x2.5 (Gate limit_mult; Jack 2026-12-01: "raise these
commensurately by 2.5x", with its x2.5 program ladder); every other bot
keeps the 1x limits. (That multiplier is off since 2026-12-05.)
THE COIN LIMIT IN REWARD TIME (Jack 2027-01-02, of the $500 a coin: "Increases it to
1000", "Only when there are rewards"): a monthly or yearly bot with a live reward
program on a market of its own gates against $1,000 a coin (Gate coin_limit, set by
$ProgramCoinRisk in its launcher), $500 again the cycle none is live. The all-coins
limits do not move. Nothing is sold to get back under; the bots still on $500 (the
weekly and daily ones, and a coin with no program) only reduce while the coin is past it.
A coin's beta is its 90-day daily log-return beta to BTC, from the fleet's
own Kraken daily candle cache (BTC = 1). Every held market is repriced
INSTANTLY with the bots' own models (crypto_touch_mm.touch_prob,
crypto_updown_mm.terminal_prob, crypto_annual_mm.terminal_fair_prob) at the
moved spot, the same sigma and time left: a strike the move crosses counts
as touched. Settled strikes, and touch strikes the window's extreme has
already crossed, do not move.

HOW IT RUNS. No new process and no API calls. Each bot prices its own legs
every cycle (exposure) and writes the result into the status file it
already writes ("risk" block, publish_block). Before quoting, it reads every
crypto bot's status file (fleet_view, its own entry replaced by this
cycle's numbers) and builds a Gate: the room left under each limit, the
whole of it for every bot (Jack 2026-11-30: "Yes, match backtest"). The
first live version split it across the live bots (4 a coin, all 31 for the
all-coins limits) so bots reading one snapshot could not spend the same
dollars; at 59% of the all-coins limit that left ~$16 a bot a cycle and cut
54% of the weekly / annual quoting room, where the backtest, which had no
split, bound on 11 of 151 days. Without it, the worst overshoot is one
cycle's fills (30-60 s) before every bot recomputes from actual positions.
Gate.room(side) caps a market's buy or sell room to what the remaining loss
allows if its whole ladder fills, and Gate.commit spends that room so the
bot's later markets see less, the way the per-event $-at-risk cap already
works; an order that shrinks a position is never cut.
A bot whose status is stale still counts at its last numbers (its positions
still exist) and is listed in view["stale"].

MODES: CRYPTO_RISK_GATE = off | dry | on (default dry). dry computes and
logs what it would cut; on applies it; off skips the gate (the bots still
publish their exposure, which the email reads).
"""
import json
import glob
import math
import os
import time
from datetime import datetime, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple

MODE = (os.environ.get("CRYPTO_RISK_GATE") or "dry").strip().lower()
LIMIT_COIN_10 = float(os.environ.get("CRYPTO_RISK_COIN_10") or 500.0)
LIMIT_ALL_10 = float(os.environ.get("CRYPTO_RISK_ALL_10") or 1200.0)
LIMIT_ALL_20 = float(os.environ.get("CRYPTO_RISK_ALL_20") or 2000.0)
BETA_DAYS = 90
BETA_MIN_POINTS = 30
BETA_REFRESH_SECS = 6 * 3600
STALE_SECS = 30 * 60
WATCH_RATIO = 0.8          # a scenario at 80%+ of its limit is logged every cycle

# name -> (scope, move, limit)
SCENARIOS: Dict[str, Tuple[str, float, float]] = {
    "coin-10": ("coin", -0.10, LIMIT_COIN_10),
    "coin+10": ("coin", +0.10, LIMIT_COIN_10),
    "all-10": ("all", -0.10, LIMIT_ALL_10),
    "all+10": ("all", +0.10, LIMIT_ALL_10),
    "all-20": ("all", -0.20, LIMIT_ALL_20),
    "all+20": ("all", +0.20, LIMIT_ALL_20),
}
LIVE_STATUSES = ("active", "open", "initialized", "unopened")
KINDS = ("touch_max", "touch_min", "updown", "terminal")

PriceFn = Callable[[float], float]


def mode() -> str:
    m = (os.environ.get("CRYPTO_RISK_GATE") or MODE or "dry").strip().lower()
    return m if m in ("off", "dry", "on") else "dry"


def coin_move(scen: str, beta: float) -> float:
    """The coin's own move in a scenario: the move itself for coin-*, BTC's
    move x the coin's beta for all-* (never below -95%)."""
    scope, move, _limit = SCENARIOS[scen]
    m = move if scope == "coin" else move * beta
    return max(-0.95, m)


# ---- pricing one held market ---------------------------------------------------

def _parse_ts(s) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def leg_fn(market: dict, kind: str, spot: float, sigma: float, now_utc: datetime,
           extreme: Optional[float] = None) -> Tuple[Optional[PriceFn], Optional[str]]:
    """(spot -> P(YES), None) for one held market with the bots' own models,
    or (None, why) when it does not move with spot: "settled", "touched" (a
    touch strike `extreme` -- the window's high for touch_max, low for
    touch_min -- or spot itself has crossed), "expired", "unpriced shape",
    "no sigma". kind: touch_max / touch_min (monthly and annual touches),
    updown (KX*D above-strike), terminal (KX*Y rungs)."""
    import crypto_touch_mm as mm
    import crypto_updown_mm as ud
    if market.get("result") in ("yes", "no") or \
            (market.get("status") and market.get("status") not in LIVE_STATUSES):
        return None, "settled"
    if not sigma or sigma <= 0 or not spot or spot <= 0:
        return None, "no sigma"
    if kind in ("touch_max", "touch_min"):
        d = "max" if kind == "touch_max" else "min"
        strike = mm.market_strike(market, d)
        if strike is None:
            return None, "unpriced shape"
        if mm.breached(strike, extreme, d) or mm.breached(strike, spot, d):
            return None, "touched"
        end = _parse_ts(market.get("expected_expiration_time")) or _parse_ts(market.get("close_time"))
        if end is None:
            return None, "expired"
        t = (end - now_utc).total_seconds() / 86400.0
        if t <= 0:
            return None, "expired"
        return (lambda s: mm.touch_prob(s, strike, sigma, t, d)), None
    end = ud.market_end_utc(market)
    if end is None:
        return None, "expired"
    t = (end - now_utc).total_seconds() / 86400.0
    if t <= 0:
        return None, "expired"
    if kind == "updown":
        strike = ud.updown_strike(market)
        if strike is None:
            return None, "unpriced shape"
        return (lambda s: ud.terminal_prob(s, strike, sigma, t)), None
    if kind == "terminal":
        import crypto_annual_mm as ca
        if ca.terminal_fair_prob(market, spot, sigma, t) is None:
            return None, "unpriced shape"
        return (lambda s: ca.terminal_fair_prob(market, s, sigma, t)[0]), None
    return None, "unpriced shape"


def direction(fn: PriceFn, spot: float) -> int:
    """+1 when a YES on this market gains as the coin rises (long the
    coin), -1 when it loses, 0 when it barely moves (under 0.01c per 1%)."""
    d = fn(spot * 1.01) - fn(spot * 0.99)
    return 0 if abs(d) < 1e-4 else (1 if d > 0 else -1)


def per_contract(fn: PriceFn, spot: float, beta: float) -> Dict[str, float]:
    """{scenario: $ one YES contract makes} (a NO contract: the negative)."""
    p0 = fn(spot)
    return {s: fn(spot * (1.0 + coin_move(s, beta))) - p0 for s in SCENARIOS}


def exposure(legs: Iterable[Tuple[PriceFn, float]], spot: float, beta: float) -> dict:
    """{"delta_1pct": $ per 1% rise, "pnl": {scenario: $}} over priced legs
    [(fn, position)] (position > 0 YES, < 0 NO)."""
    pnl = {s: 0.0 for s in SCENARIOS}
    delta = 0.0
    for fn, pos in legs:
        if abs(pos) < 0.01:
            continue
        delta += pos * (fn(spot * 1.01) - fn(spot * 0.99)) / 2.0
        for s, v in per_contract(fn, spot, beta).items():
            pnl[s] += pos * v
    return {"delta_1pct": delta, "pnl": pnl}


# ---- betas ---------------------------------------------------------------------

def beta_from_candles(coin: List[tuple], btc: List[tuple], days: int = BETA_DAYS) -> Optional[float]:
    """The coin's beta to BTC: cov / var of daily log returns over the last
    `days` complete days both series share (rows (ts, close, high, low); the
    newest row is the in-progress day and is dropped). None under
    BETA_MIN_POINTS returns."""
    c = {int(r[0]): float(r[1]) for r in coin[:-1]}
    b = {int(r[0]): float(r[1]) for r in btc[:-1]}
    days_ = sorted(set(c) & set(b))[-(days + 1):]
    rc, rb = [], []
    for t0, t1 in zip(days_, days_[1:]):
        if c[t0] > 0 and c[t1] > 0 and b[t0] > 0 and b[t1] > 0:
            rc.append(math.log(c[t1] / c[t0]))
            rb.append(math.log(b[t1] / b[t0]))
    if len(rb) < BETA_MIN_POINTS:
        return None
    mc, mb = sum(rc) / len(rc), sum(rb) / len(rb)
    var = sum((x - mb) ** 2 for x in rb)
    if var <= 0:
        return None
    return sum((x - mb) * (y - mc) for x, y in zip(rb, rc)) / var


_BETAS: Dict[str, Tuple[float, float]] = {}      # asset -> (beta, read at)


def coin_beta(asset: str, now: Optional[float] = None) -> float:
    """The coin's beta from the fleet's daily candle caches, refreshed
    every BETA_REFRESH_SECS in a process; 1.0 for BTC, and 1.0 when the
    caches cannot give one (a missing cache never blocks quoting)."""
    if asset in ("BTC", "XBT"):
        return 1.0
    now = time.time() if now is None else now
    hit = _BETAS.get(asset)
    if hit and now - hit[1] < BETA_REFRESH_SECS:
        return hit[0]
    beta = 1.0
    try:
        import crypto_touch_mm as mm
        pairs = {cfg.asset: cfg.kraken_pair for cfg in mm.MARKETS.values()}
        rows = {}
        for a in (asset, "BTC"):
            with open(mm._cache_path("ohlc1440", pairs[a]), encoding="utf-8") as f:
                rows[a] = sorted(tuple(r) for r in json.load(f))
        got = beta_from_candles(rows[asset], rows["BTC"])
        if got is not None:
            beta = got
    except Exception:
        pass
    _BETAS[asset] = (beta, now)
    return beta


# ---- publish and read the fleet ---------------------------------------------------

def publish_block(asset: str, fleet: str, spot: float, beta: float, expo: dict,
                  n_legs: int, unpriced: List[str], now_utc: datetime,
                  coin_limit: float = 0.0) -> dict:
    """The "risk" block a bot writes into its status JSON each cycle. coin_limit =
    its reward-time coin limit while that holds (0 = the normal one), for the email."""
    return {**({"coin_limit": coin_limit} if coin_limit > 0 else {}),
            "asset": asset, "fleet": fleet, "at": now_utc.astimezone(timezone.utc).isoformat(timespec="seconds"),
            "spot": spot, "beta": round(beta, 4), "delta_1pct": round(expo["delta_1pct"], 4),
            "pnl": {s: round(v, 4) for s, v in expo["pnl"].items()},
            "legs": n_legs, "unpriced": list(unpriced)[:10]}


def coin_limit_of(block: Optional[dict], now_utc: Optional[datetime] = None) -> float:
    """The coin limit a bot's published block says it is gating on: its reward-time
    one from a fresh block, else LIMIT_COIN_10."""
    at = _parse_ts((block or {}).get("at"))
    now_utc = now_utc or datetime.now(timezone.utc)
    if at is None or (now_utc - at).total_seconds() > STALE_SECS:
        return LIMIT_COIN_10
    try:
        return max(LIMIT_COIN_10, float(block.get("coin_limit") or 0.0))
    except (TypeError, ValueError):
        return LIMIT_COIN_10


def status_dirs() -> List[str]:
    import crypto_touch_mm as mm
    import crypto_updown_mm as ud
    import crypto_annual_mm as ca
    out = []
    for d in (mm.STATUS_DIR, ud.STATUS_DIR, ca.STATUS_DIR):
        if d not in out:
            out.append(d)
    return out


def fleet_view(dirs: Optional[List[str]] = None, now_utc: Optional[datetime] = None,
               replace: Optional[Tuple[str, dict]] = None) -> dict:
    """Every crypto bot's published risk, summed: {"coin": {asset: {scen: $}},
    "all": {scen: $}, "live": {asset: bots}, "live_total": bots, "bots": n,
    "stale": [(status file, age s)], "missing": [status files with no risk
    block]}. `replace` = (this bot's status path, this cycle's block) puts
    the caller's fresh numbers in place of what it wrote last cycle. A stale
    bot still counts at its last numbers; "live" counts the fresh ones."""
    now_utc = now_utc or datetime.now(timezone.utc)
    coin: Dict[str, Dict[str, float]] = {}
    allv = {s: 0.0 for s in SCENARIOS}
    live: Dict[str, int] = {}
    stale, missing, unreadable = [], [], []
    seen = set()
    entries = []
    for d in (dirs if dirs is not None else status_dirs()):
        for path in sorted(glob.glob(os.path.join(d, "status_*.json"))):
            key = os.path.normcase(os.path.abspath(path))
            if key in seen:
                continue
            seen.add(key)
            if replace and key == os.path.normcase(os.path.abspath(replace[0])):
                entries.append((path, replace[1]))
                continue
            block, ok = _read_risk(path)
            if not ok:
                # A read that collides with the writer's os.replace (Windows)
                # must not drop the bot's exposure: its last good block counts.
                block = _LAST_GOOD.get(key)
                unreadable.append(os.path.basename(path))
            else:
                _LAST_GOOD[key] = block
            entries.append((path, block))
    if replace and os.path.normcase(os.path.abspath(replace[0])) not in seen:
        entries.append((replace[0], replace[1]))
    for path, r in entries:
        if not r or not r.get("asset"):
            missing.append(os.path.basename(path))
            continue
        a = r["asset"]
        c = coin.setdefault(a, {s: 0.0 for s in SCENARIOS})
        for s in SCENARIOS:
            v = float((r.get("pnl") or {}).get(s, 0.0))
            c[s] += v
            allv[s] += v
        at = _parse_ts(r.get("at"))
        age = (now_utc - at).total_seconds() if at else float("inf")
        if age <= STALE_SECS:
            live[a] = live.get(a, 0) + 1
        else:
            stale.append((os.path.basename(path), age))
    return {"coin": coin, "all": allv, "live": live, "live_total": sum(live.values()),
            "bots": len(entries), "stale": stale, "missing": missing, "unreadable": unreadable}


_LAST_GOOD: Dict[str, Optional[dict]] = {}    # status path -> its last readable risk block
READ_TRIES = 3
READ_WAIT_SECS = 0.05


def _read_risk(path: str) -> Tuple[Optional[dict], bool]:
    """(the status file's risk block, read ok), retrying a read that
    collides with the writer's replace."""
    for i in range(READ_TRIES):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f).get("risk"), True
        except (OSError, ValueError):
            if i + 1 < READ_TRIES:
                time.sleep(READ_WAIT_SECS)
    return None, False


def usage(view: dict) -> List[dict]:
    """Every limit's use: [{"scen", "scope", "asset" (coin scope), "loss",
    "limit", "ratio"}], worst first. Loss = -P&L (a gain reads as 0)."""
    out = []
    for s, (scope, _m, limit) in SCENARIOS.items():
        if scope == "coin":
            for a, c in view["coin"].items():
                loss = max(0.0, -c[s])
                out.append({"scen": s, "scope": scope, "asset": a, "loss": loss, "limit": limit,
                            "ratio": loss / limit if limit else 0.0})
        else:
            loss = max(0.0, -view["all"][s])
            out.append({"scen": s, "scope": scope, "asset": None, "loss": loss, "limit": limit,
                        "ratio": loss / limit if limit else 0.0})
    out.sort(key=lambda u: -u["ratio"])
    return out


# ---- the gate ----------------------------------------------------------------------

class Gate:
    """One bot's room under the fleet limits for one cycle. rem[scen] is the
    $ of further loss this bot may add in that scenario: the limit less the
    scope's current loss (the coin's, or all coins'), not split across bots
    (Jack 2026-11-30: "Yes, match backtest")."""

    def __init__(self, asset: str, view: dict, beta: float, gate_mode: Optional[str] = None,
                 limit_mult: float = 1.0, coin_limit: float = 0.0):
        """coin_limit = this bot's reward-time limit a coin, in place of LIMIT_COIN_10
        where it is higher (Jack 2027-01-02); 0 = none.
        limit_mult scales every limit for THIS bot's gate only: the monthly
        touch bot x2.5 while its event's reward program is live (Jack
        2026-12-01: "raise these commensurately by 2.5x"). The other bots
        keep the 1x limits, so once the book is past them they only reduce."""
        self.asset, self.beta = asset, beta
        self.mode = gate_mode or mode()
        self.limit_mult = limit_mult
        self.coin_limit = coin_limit
        self.limits: Dict[str, float] = {}
        self.rem: Dict[str, float] = {}
        self.cuts: List[str] = []
        c = view["coin"].get(asset) or {s: 0.0 for s in SCENARIOS}
        for s, (scope, _m, limit) in SCENARIOS.items():
            pnl = c[s] if scope == "coin" else view["all"][s]
            self.limits[s] = limit * limit_mult
            if scope == "coin":
                self.limits[s] = max(self.limits[s], coin_limit)
            self.rem[s] = self.limits[s] + pnl

    def room(self, fn: PriceFn, spot: float, pos: float, side: str) -> Tuple[float, Optional[str]]:
        """(contracts this side may add, the binding scenario or None) for one
        market: buy = YES bought, sell = YES sold (NO bought). Unlimited
        (inf) when no scenario loses on this side. An order that only shrinks
        the position is never cut: buying back a short, selling a long."""
        pc = per_contract(fn, spot, self.beta)
        room, why = float("inf"), None
        for s, v in pc.items():
            marginal = v if side == "buy" else -v
            if marginal < -1e-9:
                r = max(0.0, self.rem[s]) / -marginal
                if r < room:
                    room, why = r, s
        shrink = -pos if (side == "buy" and pos < 0) else pos if (side == "sell" and pos > 0) else 0.0
        if shrink > room:
            room, why = shrink, None
        return room, why

    def commit(self, fn: PriceFn, spot: float, side: str, n: float) -> None:
        """Spend the room of n contracts quoted on a side (assumed to fill,
        as the bots' other caps assume), so the next market sees less."""
        if n <= 0:
            return
        for s, v in per_contract(fn, spot, self.beta).items():
            marginal = v if side == "buy" else -v
            if marginal < 0:
                self.rem[s] += n * marginal

    def apply(self, fn: PriceFn, spot: float, pos: float, room_buy: float, room_sell: float,
              ticker: str = "") -> Tuple[float, float, List[str]]:
        """(room_buy, room_sell, notes) after the gate, for the bots' quoting
        step. dry: the rooms come back unchanged and the notes say what on
        would have cut; off: unchanged, no notes."""
        if self.mode == "off":
            return room_buy, room_sell, []
        notes = []
        out = {"buy": room_buy, "sell": room_sell}
        for side in ("buy", "sell"):
            r, why = self.room(fn, spot, pos, side)
            if why is not None and r < out[side] - 1e-9:
                tag = "risk gate" if self.mode == "on" else "risk gate (dry)"
                notes.append(f"{tag} {side} room {out[side]:.0f} -> {r:.0f} ({why})")
                self.cuts.append(f"{ticker} {side} {out[side]:.0f}->{r:.0f} {why}")
                if self.mode == "on":
                    out[side] = r
        return out["buy"], out["sell"], notes

    def summary(self, view: dict) -> Optional[str]:
        """One log line when any of this coin's or the fleet's limits is at
        WATCH_RATIO or more, else None."""
        k = self.limit_mult
        lim = self.limits
        hot = [u for u in usage(view) if u["loss"] >= WATCH_RATIO * lim[u["scen"]]
               and (u["scope"] == "all" or u["asset"] == self.asset)]
        if not hot:
            return None
        return (f"risk gate ({self.mode}{f', limits x{k:g}' if k != 1.0 else ''}): " + "; ".join(
            f"{u['asset'] + ' ' if u['asset'] else 'all coins '}{u['scen']} loses ${u['loss']:,.0f} "
            f"of ${lim[u['scen']]:,.0f}" for u in hot)
            + (f"; stale bots {len(view['stale'])}" if view["stale"] else ""))
