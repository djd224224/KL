#!/usr/bin/env python3
"""The weekly small coins' size test: 4 contracts a rung against 2 (Jack
2027-01-01: "Yes", to building it).

Each week a random draw names which of BNB, DOGE, HYPE, SOL and XRP rest 4
contracts a rung on the weekly above/below event; the others stay at 2. Eight
Friday expiries, 2027-01-08 to 2027-02-26, drawn once before the start (SEED):
2 or 3 coins a week and every coin 4 weeks at each size, 20 coin-weeks an arm.

Rules, as approved:
  * the 4-contract coins lose STOP_LOSS dollars in total -> everyone back to 2.
    --check, every 15 minutes (task "KL crypto-weekly-size-test"), works the
    P&L out from our fills, marked to market, and writes OFF_FILE in the
    bots' status dir when it is reached; they read it every cycle.
  * after the last expiry: all five move to 4 if the 4-contract coins made more
    dollars per coin-week, else they stay at 2. --check emails that once.
    The size itself goes back to 2 with the last expiry either way.

The stop is only as good as its check, so with no good check in CHECK_MAX_AGE
the bots rest 2 until one comes back.

Off by hand: create OFF_FILE (no restart), or CUD_WEEKLY_SIZE_TEST=0 (restart).

  python crypto_weekly_size_test.py                # the score now, writes nothing
  python crypto_weekly_size_test.py --check        # what the task runs

crypto_updown_mm imports the draw and the switch; everything that reads Kalshi
is below them and imported only when run."""
import argparse
import json
import os
import random
import sys
import time
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
COINS = ("BNB", "DOGE", "HYPE", "SOL", "XRP")
BASE_SIZE, TEST_SIZE = 2, 4
SEED = "KL weekly size test 2027-01-01"
FIRST, WEEKS = date(2027, 1, 8), 8
# expiry (ET date) -> the coins resting TEST_SIZE: draw(SEED), written out so
# the live sizes cannot move with the random library
DRAW: Dict[date, Tuple[str, ...]] = {
    date(2027, 1, 8): ("DOGE", "SOL"),
    date(2027, 1, 15): ("DOGE", "SOL", "XRP"),
    date(2027, 1, 22): ("BNB", "HYPE", "SOL"),
    date(2027, 1, 29): ("BNB", "DOGE", "XRP"),
    date(2027, 2, 5): ("HYPE", "SOL", "XRP"),
    date(2027, 2, 12): ("DOGE", "HYPE"),
    date(2027, 2, 19): ("BNB", "HYPE"),
    date(2027, 2, 26): ("BNB", "XRP"),
}
STOP_LOSS = 100.0                       # $ lost by the 4-contract coins, all weeks together
OFF_FILE = "weekly_size4_off.txt"
STATE_FILE = "weekly_size_test.json"    # its mtime = the last good check
SENT_FILE = "weekly_size_readout_sent.txt"
CHECK_MAX_AGE = 3 * 3600.0              # past Kalshi's two-hour Thursday closure
NULL_DRAWS = 2000                       # the readout's chance line (about 20 s)


def draw(seed: str) -> Dict[date, Tuple[str, ...]]:
    """One draw of the design: 2 or 3 coins a week, each coin WEEKS / 2 weeks."""
    rng = random.Random(seed)
    while True:
        counts = [2, 3] * (WEEKS // 2)
        rng.shuffle(counts)
        picks = [tuple(sorted(rng.sample(COINS, k))) for k in counts]
        if all(sum(c in p for p in picks) == WEEKS // 2 for c in COINS):
            return {FIRST + timedelta(days=7 * i): p for i, p in enumerate(picks)}


def enabled() -> bool:
    return os.environ.get("CUD_WEEKLY_SIZE_TEST", "1").strip() != "0"


def drawn_size(asset: str, end_utc: datetime) -> Optional[int]:
    """The size this coin drew for the weekly event ending then; None outside
    the test."""
    picks = DRAW.get(end_utc.astimezone(ET).date())
    if picks is None or asset not in COINS or not enabled():
        return None
    return TEST_SIZE if asset in picks else BASE_SIZE


def rung_size(asset: str, end_utc: datetime, status_dir: str,
              now_ts: float) -> Tuple[Optional[int], str]:
    """(contracts a rung, why) for a weekly event; (None, "") outside the test.
    TEST_SIZE only while the stop is armed: no off file, and a good P&L check
    within CHECK_MAX_AGE."""
    size = drawn_size(asset, end_utc)
    if size != TEST_SIZE:
        return size, "" if size is None else f"drew {size}"
    if os.path.exists(os.path.join(status_dir, OFF_FILE)):
        return BASE_SIZE, f"drew {size}, test off ({OFF_FILE})"
    try:
        age = now_ts - os.path.getmtime(os.path.join(status_dir, STATE_FILE))
    except OSError:
        return BASE_SIZE, f"drew {size}, no P&L check yet"
    if age > CHECK_MAX_AGE:
        return BASE_SIZE, f"drew {size}, last P&L check {age / 3600:.1f}h ago"
    return size, f"drew {size}"


# ---- the P&L check ---------------------------------------------------------

def event_ticker(coin: str, expiry: date) -> str:
    return f"KX{coin}D-{expiry:%y%b%d}17".upper()


def listed(expiry: date, now_utc: datetime) -> bool:
    """The event has opened (16:00 ET, a week before its expiry)."""
    opens = datetime(expiry.year, expiry.month, expiry.day, 16, tzinfo=ET) - timedelta(days=7)
    return now_utc >= opens


def _num(m: dict, key: str) -> Optional[float]:
    v = m.get(key)
    return None if v in (None, "") else float(v)


def settled_value(m: dict) -> Optional[float]:
    """Dollars a YES contract paid; None while the market is unsettled."""
    if m.get("result") in ("yes", "no"):
        return 1.0 if m["result"] == "yes" else 0.0
    return _num(m, "settlement_value_dollars")


def market_value(m: dict) -> float:
    """Dollars a YES contract is worth now: what it settled at, else the middle
    of the book, else (a side missing) the last trade."""
    v = settled_value(m)
    if v is not None:
        return v
    bid, ask = _num(m, "yes_bid_dollars") or 0.0, _num(m, "yes_ask_dollars") or 1.0
    last = _num(m, "last_price_dollars") or 0.0
    if (bid <= 0.0 or ask >= 1.0) and last > 0.0:
        return min(max(last, bid), ask)
    return (bid + ask) / 2.0


def fills_pnl(fills: List[dict], value: float) -> Tuple[float, float]:
    """(P&L dollars after fees, contracts) of one market's fills."""
    pnl = contracts = 0.0
    for f in fills:
        n, px = float(f["count_fp"]), float(f["yes_price_dollars"])
        sign = {"bid": 1.0, "ask": -1.0}[f["book_side"]]
        pnl += sign * n * (value - px) - float(f.get("fee_cost") or 0.0)
        contracts += n
    return pnl, contracts


def _pages(client, path: str, key: str, **params) -> List[dict]:
    out, cursor = [], None
    for _ in range(50):
        q = "&".join(f"{k}={v}" for k, v in {**params, "limit": 200, "cursor": cursor}.items() if v)
        resp = client.get(f"{path}?{q}")
        out += resp.get(key) or []
        cursor = resp.get("cursor")
        if not cursor:
            return out
    raise RuntimeError(f"{path} {params}: over 50 pages")


def event_score(client, event: str, known: List[str]) -> dict:
    """One coin-week from our own fills. `known`: tickers traded in earlier
    checks (a settled position leaves Kalshi's position list)."""
    markets = {m["ticker"]: m for m in _pages(client, "/markets", "markets", event_ticker=event)}
    if not markets:
        raise RuntimeError(f"{event}: no markets listed")
    traded = set(known)
    for path, key in (("/portfolio/positions", "market_positions"),
                      ("/portfolio/settlements", "settlements")):
        traded |= {r["ticker"] for r in _pages(client, path, key, event_ticker=event)}
    pnl = contracts = 0.0
    for t in sorted(traded):
        p, n = fills_pnl(_pages(client, "/portfolio/fills", "fills", ticker=t),
                         market_value(markets[t]))
        pnl, contracts = pnl + p, contracts + n
    return {"pnl": round(pnl, 4), "contracts": round(contracts, 2), "traded": sorted(traded),
            "final": all(settled_value(m) is not None for m in markets.values())}


def score(client, now_utc: datetime, old: Optional[dict] = None) -> dict:
    """Every coin-week listed so far; settled ones are kept from `old`."""
    weeks = {}
    for expiry, picks in DRAW.items():
        if not listed(expiry, now_utc):
            continue
        for coin in COINS:
            event = event_ticker(coin, expiry)
            row = ((old or {}).get("coin_weeks") or {}).get(event) or {}
            if not row.get("final"):
                row = event_score(client, event, row.get("traded") or [])
            weeks[event] = {**row, "coin": coin, "expiry": expiry.isoformat(),
                            "drew": TEST_SIZE if coin in picks else BASE_SIZE}
    return {"at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), "coin_weeks": weeks,
            "pnl": {str(s): round(sum(r["pnl"] for r in weeks.values() if r["drew"] == s), 2)
                    for s in (BASE_SIZE, TEST_SIZE)}}


def readout(state: dict, stopped: str = "") -> Tuple[str, str]:
    """(subject, text): the approved rule on the finished test."""
    rows = list(state["coin_weeks"].values())
    arm = {s: [r for r in rows if r["drew"] == s] for s in (BASE_SIZE, TEST_SIZE)}
    mean = {s: sum(r["pnl"] for r in v) / len(v) for s, v in arm.items()}
    gap = mean[TEST_SIZE] - mean[BASE_SIZE]
    # the same coin-weeks under other draws: how often chance alone does this
    pnl = {(r["coin"], r["expiry"]): r["pnl"] for r in rows}
    total, n, as_big = sum(pnl.values()), len(arm[TEST_SIZE]), 0
    for i in range(NULL_DRAWS):
        big = sum(pnl[c, d.isoformat()] for d, picks in draw(f"null {i}").items() for c in picks)
        as_big += big / n - (total - big) / (len(rows) - n) >= gap - 1e-9
    if stopped:
        verdict = f"STAY AT {BASE_SIZE}: the test was switched off early ({stopped})."
    elif gap > 0:
        verdict = (f"MOVE ALL FIVE TO {TEST_SIZE}: {TEST_SIZE} contracts made more a coin-week. "
                   f"Sizes are at {BASE_SIZE} until that change is made.")
    else:
        verdict = f"STAY AT {BASE_SIZE}: {TEST_SIZE} contracts did not make more a coin-week."
    lines = [f"ACTION: {verdict}", "",
             f"Weekly small coins, {FIRST:%b %d} to {max(DRAW):%b %d}, from our fills, after fees:"]
    for s, v in arm.items():
        lines.append(f"  drew {s}: {len(v)} coin-weeks, ${sum(r['pnl'] for r in v):,.2f} total, "
                     f"${mean[s]:,.2f} a coin-week, {sum(r['contracts'] for r in v):,.0f} contracts, "
                     f"{sum(r['pnl'] < 0 for r in v)} losing, worst ${min(r['pnl'] for r in v):,.2f}")
    lines += ["", f"Gap: ${gap:,.2f} a coin-week. If size made no difference, {100 * as_big / NULL_DRAWS:.0f}% "
              "of random draws would still favour the larger size by this much or more.",
              f"A thin read: {len(rows)} coin-weeks, and the coins move together within a week.", "",
              f"By coin, $ a coin-week (drew {BASE_SIZE} / drew {TEST_SIZE}):"]
    for c in COINS:
        m = [[r["pnl"] for r in arm[s] if r["coin"] == c] for s in (BASE_SIZE, TEST_SIZE)]
        lines.append(f"  {c}: {sum(m[0]) / len(m[0]):,.2f} / {sum(m[1]) / len(m[1]):,.2f}")
    return "Weekly small coins size test: " + verdict.split(":")[0], "\n".join(lines)


# ---- the command -----------------------------------------------------------

def _write(path: str, text: str) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def check(client, status_dir: str, now_utc: datetime, send, sleep=time.sleep) -> dict:
    """Score, arm the stop, and send the readout once everything has settled.
    Raises on any failed read, leaving the last good state (and its age)."""
    path, off = os.path.join(status_dir, STATE_FILE), os.path.join(status_dir, OFF_FILE)
    state = score(client, now_utc, json.loads(_read(path) or "{}"))
    if state["pnl"][str(TEST_SIZE)] <= -STOP_LOSS and not os.path.exists(off):
        sleep(60)       # a second look: one bad book must not end the test
        state = score(client, now_utc, state)
        loss = -state["pnl"][str(TEST_SIZE)]
        if loss >= STOP_LOSS:
            why = f"{state['at']} stop: the {TEST_SIZE}-contract coins are down ${loss:,.2f}"
            _write(off, why + "\n")
            send("Weekly small coins size test STOPPED",
                 f"{why} (limit ${STOP_LOSS:,.0f}). All five are back to {BASE_SIZE} contracts a "
                 "rung. ACTION: none.")
    _write(path, json.dumps(state, indent=1))
    sent = os.path.join(status_dir, SENT_FILE)
    done = len(state["coin_weeks"]) == WEEKS * len(COINS) and all(
        r["final"] for r in state["coin_weeks"].values())
    if done and not os.path.exists(sent) and send(*readout(state, _read(off).strip())):
        _write(sent, state["at"] + "\n")
    return state


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true",
                    help="write the state, arm the stop, send the readout")
    args = ap.parse_args(argv)
    import kalshi_key
    for v in ("ALERT_EMAIL_FROM", "ALERT_EMAIL_PASSWORD"):   # a task session may lack them
        if not os.environ.get(v) and kalshi_key._user_env(v):
            os.environ[v] = kalshi_key._user_env(v)
    import crypto_touch_mm as mm
    import crypto_updown_mm as ud
    status_dir, now_utc = ud.STATUS_DIR, datetime.now(timezone.utc)
    off = os.path.join(status_dir, OFF_FILE)
    if args.check and os.path.exists(os.path.join(status_dir, SENT_FILE)):
        print("readout sent: nothing left to check")
        return 0
    client = mm.build_bot_client()
    if args.check:
        alerter = mm.Alerter("weekly size test", live=True)
        state = check(client, status_dir, now_utc,
                      lambda subject, body: alerter.send_message(body, subject))
    else:
        state = score(client, now_utc, json.loads(_read(os.path.join(status_dir, STATE_FILE)) or "{}"))
    for event, r in state["coin_weeks"].items():
        print(f"{event} drew {r['drew']}: ${r['pnl']:,.2f} on {r['contracts']:,.0f} contracts"
              + (" (final)" if r["final"] else ""))
    print(f"{state['at']} total: drew {TEST_SIZE} ${state['pnl'][str(TEST_SIZE)]:,.2f} "
          f"(stop -${STOP_LOSS:,.0f}), drew {BASE_SIZE} ${state['pnl'][str(BASE_SIZE)]:,.2f}"
          + (f" | OFF: {_read(off).strip()}" if os.path.exists(off) else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
