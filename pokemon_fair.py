#!/usr/bin/env python3
"""Collectr ungraded-price fair values for incentive_mm's Pokemon gate.

Jack 2026-10-03: "yes build the gate to quote all pokemon events", after
"are you able to quote KXPOKEMON-26OCTCHA based on Collectr realtime data".

THE MARKETS (rules text read 2026-10-03): KXPOKEMON-<YY><MON><CODE>-<K>, one
market per item per month, listed around the 2nd at 22:00 ET:
  "If the Ungraded Price of the <item> on Collectr is above $<K> on
   <Mon DD, YYYY>, then the market resolves to Yes."
<K> is Collectr's price when Kalshi lists the event (an at-the-money "Up or
Down"), strike_type greater, close 23:59 ET on the date; Kalshi settles on
the Collectr price it reads just after (September: 04:31Z on Oct 1). The
event code is NOT stable across months -- 26SEPCHA was "Charmander",
26OCTCHA is "Charizard" -- so products are mapped per EVENT, and the map's
item name must equal the rules'.

THE FEED -- TCGplayer, never Collectr:
  Collectr's catalog ids ARE TCGplayer product ids, and its ungraded price is
  TCGplayer's Market Price for the printing, or with no Market Price the
  listed median: 26OCTMEWBRG's strike 5010.87 is 717609's listedMedianPrice
  (no market price); on 2026-10-03 Collectr matched TCGplayer within 1% on
  11 of 13 cards, the gaps being Collectr's refresh lag (26OCTCHA: Collectr
  194.14, TCGplayer 171.77 the same morning). TCGplayer LEADS the source.
  Collectr has no public API -- its backend 403s non-browser clients and an
  AWS WAF CAPTCHA follows ~30 browser calls -- so it is not read here.
  TCGplayer (undocumented, plain requests):
    pricepoints  mpapi.tcgplayer.com/v2/product/<id>/pricepoints -- market
                 price + listed median per printing, every refresh
    details      mp-search-api.tcgplayer.com/v2/product/<id>/details --
                 sellers / listings, with the meta refresh
    search       mp-search-api.tcgplayer.com/v1/search/request (--suggest)

PRODUCT MAP -- pokemon_products.json (tracked; re-read when it changes):
event ticker -> {item, tcgplayer_id, printing, kind}. An open event with no
entry, or whose rules name another item, gets an `err` (the gate stands it
aside). `python pokemon_fair.py --suggest` lists TCGplayer candidates for
the unmapped events. Since 2026-12-04 the AUTO-MAP (below) maps an event the
map lacks when its item names exactly one TCGplayer product near the strike,
and alerts on the rest; `_held` (events) and `_held_products` (TCGplayer ids)
keep an event out.

MODEL -- the settlement value V log-normal from today's TCGplayer value V0
over tau = months (30.44 days) to the close:
    ln(V / V0) ~ N(mu * tau, sigma^2 * tau)
    P(YES) = Phi((ln(V0 / (K + 0.005)) + mu * tau) / (sigma * sqrt(tau)))
("above" is strict and Collectr shows cents, hence K + 0.005). Calibrated
on the 53 settled KXPOKEMON markets of Jul-Sep 2026, strike -> settlement
(~1 month each; the 26SEPCHA mis-settlement at 190.24 dropped): cards
mean -9.0% sd 15.0% (n 25), sealed mean -4.4% sd 7.1% (n 28); 11 of 53
at-the-money strikes resolved YES. Defaults shrink the drift a third toward
zero and widen sigma: cards mu -6% sigma 18%, sealed mu -3% sigma 8%.
THIN items -- fewer than THIN_SELLERS sellers, or no Market Price (Collectr
then shows the listed median) -- move only when something sells: with
q = exp(-THIN_MOVES * tau) the chance that nothing does,
    P(YES) = q * [V0 > K + 0.005] + (1 - q) * P(sigma = THIN_SIGMA)
so an unmoved price that sits at its own strike (26OCTMEWRRG 6000.27) does
not clear it.
"""

import argparse
import json
import math
import os
from replace_retry import replace_retry  # a reader holding the file (the bot, the fair snapshotter) no longer costs a refresh (review R-261130-02)
import re
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from statistics import NormalDist
from typing import Callable, Dict, List, Optional, Tuple

import requests

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:                                   # pragma: no cover
    ET = timezone(timedelta(hours=-5))


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


SERIES_TICKER = os.environ.get("IMM_POKE_SERIES_TICKER", "KXPOKEMON")
PRODUCTS_FILE = os.environ.get(
    "IMM_POKE_PRODUCTS_FILE",
    os.path.join(os.path.dirname(os.path.abspath(__file__)),
                 "pokemon_products.json"))
# per-month drift and sigma of ln(V), by kind (see the docstring)
MU_CARD = _env_float("IMM_POKE_MU_CARD", -0.06)
SIGMA_CARD = _env_float("IMM_POKE_SIGMA_CARD", 0.18)
MU_SEALED = _env_float("IMM_POKE_MU_SEALED", -0.03)
SIGMA_SEALED = _env_float("IMM_POKE_SIGMA_SEALED", 0.08)
# thin items: fewer sellers than this (or no Market Price) price only on a sale
THIN_SELLERS = _env_float("IMM_POKE_THIN_SELLERS", 15)
THIN_SIGMA = _env_float("IMM_POKE_THIN_SIGMA", 0.25)
THIN_MOVES = _env_float("IMM_POKE_THIN_MOVES_PER_MONTH", 1.0)
# |ln(V0 / K)| past this reads as a wrong product, not a move (x2 / x0.5)
MAX_STRIKE_GAP = _env_float("IMM_POKE_MAX_STRIKE_GAP", 0.7)
# a read that moves V0 by at least this much stamps `moved_at` (the gate
# holds off for IMM_POKE_MOVE_HOLD_MIN after it)
MOVE_PCT = _env_float("IMM_POKE_MOVE_PCT", 0.05)
META_REFRESH_SECS = _env_float("IMM_POKE_META_REFRESH_SECS", 900)
TCG_MIN_GAP_SECS = _env_float("IMM_POKE_TCG_MIN_GAP_SECS", 0.25)

MONTH_DAYS = 30.4375
KALSHI_BASE = "https://api.elections.kalshi.com/trade-api/v2"
TCG_PRICEPOINTS = "https://mpapi.tcgplayer.com/v2/product/{pid}/pricepoints"
TCG_DETAILS = "https://mp-search-api.tcgplayer.com/v2/product/{pid}/details"
TCG_SEARCH = "https://mp-search-api.tcgplayer.com/v1/search/request"
HTTP_TIMEOUT = 15.0
KINDS = ("card", "sealed")

_RULES_RE = re.compile(
    r"Ungraded Price of the (?P<item>.+?) on Collectr is (?P<dir>above|below) "
    r"\$(?P<k>\d[\d,]*(?:\.\d+)?) on (?P<date>[A-Z][a-z]+\.? \d{1,2}, \d{4})")
_CARD_NO_RE = re.compile(r"\s+-\s+\d+/\d+$")       # "Mew ex - 158/128"
_N = NormalDist()


def _log(msg: str) -> None:
    # ASCII only: the IMM task console is cp1252
    print(f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')} "
          f"[poke-fair] {msg}", flush=True)


def _num(v) -> Optional[float]:
    try:
        x = float(str(v).replace(",", "")) if v is not None else None
    except (TypeError, ValueError):
        return None
    return x if x is not None and math.isfinite(x) else None


def norm_item(s: str) -> str:
    """Item names compared the way a reader would: NFKC, straight quotes,
    one space, case-blind ("Team Rocket's" vs "Team Rocket’s")."""
    s = unicodedata.normalize("NFKC", str(s or ""))
    s = s.replace("’", "'").replace("‘", "'")
    return " ".join(s.split()).casefold()


def et_date(ts_utc: datetime) -> date:
    return ts_utc.astimezone(ET).date()


def _parse_ts(s) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def parse_rules(text: str) -> Optional[dict]:
    """{'item', 'dir', 'k', 'date'} from a KXPOKEMON rules_primary, else None."""
    m = _RULES_RE.search(text or "")
    if not m:
        return None
    k = _num(m.group("k"))
    raw = m.group("date").replace(".", "")
    d = None
    for fmt in ("%b %d, %Y", "%B %d, %Y"):
        try:
            d = datetime.strptime(raw, fmt).date()
            break
        except ValueError:
            continue
    if k is None or d is None:
        return None
    return {"item": " ".join(m.group("item").split()), "dir": m.group("dir"),
            "k": k, "date": d}


# ------------------------------------------------------------------- model

def p_above(v0: float, k: float, tau_m: float, mu: float, sigma: float) -> float:
    """P(V > K) for ln(V / v0) ~ N(mu tau, sigma^2 tau): strict, at cents."""
    bar = k + 0.005
    if tau_m <= 0 or sigma <= 0:
        return 1.0 if v0 > bar else 0.0
    return _N.cdf((math.log(v0 / bar) + mu * tau_m) / (sigma * math.sqrt(tau_m)))


def p_thin(v0: float, k: float, tau_m: float, mu: float, sigma: float,
           moves_per_month: float) -> Tuple[float, float]:
    """(P(YES), q) for an item whose price moves only on a sale: q the
    chance nothing sells by the close, when V stays V0."""
    q = math.exp(-max(moves_per_month, 0.0) * max(tau_m, 0.0))
    stay = 1.0 if v0 > k + 0.005 else 0.0
    return q * stay + (1.0 - q) * p_above(v0, k, tau_m, mu, sigma), q


def pick_price(points, printing: Optional[str]) -> dict:
    """V0 the way Collectr shows it: TCGplayer's Market Price for the mapped
    printing, else its listed median. {'v0', 'src', 'market', 'median',
    'printing'} or {'err'}."""
    rows = [p for p in (points if isinstance(points, list) else [])
            if isinstance(p, dict)]
    if printing:
        rows = [p for p in rows
                if str(p.get("printingType") or "").casefold() == printing.casefold()]
        if not rows:
            return {"err": f"no {printing} printing on TCGplayer"}
    else:
        rows = [p for p in rows if _num(p.get("marketPrice"))
                or _num(p.get("listedMedianPrice"))]
        if len(rows) != 1:
            return {"err": f"{len(rows)} priced printings and none mapped"}
    p = rows[0]
    mk, md = _num(p.get("marketPrice")), _num(p.get("listedMedianPrice"))
    base = {"market": mk, "median": md, "printing": p.get("printingType")}
    if mk is not None and mk > 0:
        return dict(base, v0=mk, src="market")
    if md is not None and md > 0:
        return dict(base, v0=md, src="median")
    return {"err": "no TCGplayer market price or listed median"}


def market_entry(m: dict, spec: Optional[dict], price: Optional[dict],
                 sellers: Optional[float], now: datetime) -> dict:
    """One market's gate entry: {'p', 'k', 'v0', ...} or {'err': why}."""
    t = m.get("ticker") or ""
    ev = m.get("event_ticker") or t.rsplit("-", 1)[0]
    r = parse_rules(m.get("rules_primary") or "")
    if r is None:
        return {"event": ev, "err": "rules: not 'Ungraded Price of the <item> "
                                    "on Collectr is above $K on <date>'"}
    e = {"event": ev, "item": r["item"], "k": r["k"],
         "date": r["date"].isoformat()}
    if r["dir"] != "above" or (m.get("strike_type") or "greater") != "greater":
        return dict(e, err=f"{r['dir']} / strike_type {m.get('strike_type')}")
    fk, tk = _num(m.get("floor_strike")), _num(t.rsplit("-", 1)[-1])
    if fk is None or tk is None or abs(fk - r["k"]) > 0.005 \
            or abs(tk - r["k"]) > 0.005:
        return dict(e, err=f"strike mismatch: rules {r['k']} floor {fk} "
                           f"ticker {t.rsplit('-', 1)[-1]}")
    ct = _parse_ts(m.get("close_time"))
    if ct is None:
        return dict(e, err="no close_time")
    if et_date(ct) != r["date"]:
        return dict(e, err=f"close {et_date(ct)} is not the rules date {r['date']}")
    if spec is None:
        return dict(e, err="unmapped event (pokemon_products.json)")
    if norm_item(spec.get("item")) != norm_item(r["item"]):
        return dict(e, err=f"rules name '{r['item']}', the map "
                           f"'{spec.get('item')}'")
    pid = spec["tcgplayer_id"]
    e["pid"] = pid
    if price is None:
        return dict(e, err=f"no TCGplayer read for {pid} yet")
    if price.get("err"):
        return dict(e, err=f"TCGplayer {pid}: {price['err']}")
    if sellers is None:
        return dict(e, err=f"no TCGplayer seller count for {pid} yet")
    v0 = float(price["v0"])
    gap = math.log(v0 / r["k"])
    if abs(gap) > MAX_STRIKE_GAP:
        return dict(e, v0=v0, err=f"TCGplayer {v0:.2f} is {gap:+.0%} (log) from "
                                  f"the strike: check the mapping")
    kind = spec.get("kind") or "card"
    mu, sigma = (MU_SEALED, SIGMA_SEALED) if kind == "sealed" else (MU_CARD, SIGMA_CARD)
    tau = max((ct - now).total_seconds(), 0.0) / (MONTH_DAYS * 86400.0)
    thin = price["src"] != "market" or sellers < THIN_SELLERS
    e.update(kind=kind, v0=v0, src=price["src"], sellers=sellers, thin=thin,
             tau_m=round(tau, 4), mu=mu, price_ts=price.get("ts"),
             moved_at=price.get("moved_at"), last_move=price.get("last_move"))
    if thin:
        p, q = p_thin(v0, r["k"], tau, mu, THIN_SIGMA, THIN_MOVES)
        e.update(sigma=THIN_SIGMA, q=round(q, 4), p=p)
    else:
        e.update(sigma=sigma, p=p_above(v0, r["k"], tau, mu, sigma))
    return e


# ---------------------------------------------------------------- auto-map
# AUTO-MAP (Jack 2026-12-04, "Yes" to "build the auto-mapper with its
# alert"). December's 25 events stood aside unmapped from listing until a
# hand map went in at 05:49Z, 48 minutes into a 48-hour $115-a-market
# program, and nothing had alerted. Programs pay only for a day or two after
# the ~22:00 ET listing, so a month that waits on a human loses its window.
# Since Dec 2026 the rules name each item "<name> #<number> (<Collectr set>,
# <printing>)" ("Mew ex #158/128 (30th Celebration, Holofoil)"; sealed
# products carry no number), enough to find its one TCGplayer product. An
# open event with no hand entry is mapped when
#   - its item text is one the map already carries for an earlier event, by
#     hand or here: the same product, printing and kind; or
#   - exactly one TCGplayer search result has its name ("<name> - <number>",
#     or the bare name with TCGplayer's card number equal; a sealed item its
#     exact name and no card number -- TCGplayer's own `sealed` flag reads
#     False on boxes), and a set whose words hold all of Collectr's ("SV: 151" in "SV: Scarlet & Violet 151"); with no set
#     agreeing, a sole name match is taken only within AUTOMAP_SET_MISS_GAP
#     of the strike (Collectr files Blooming Waters under Miscellaneous,
#     TCGplayer under SV 151);
# and either way TCGplayer prices the printing (Holofoil -> Foil, Normal ->
# Normal), the product is not under `_held_products`, and its price is within
# AUTOMAP_MAX_GAP (log) of the strike -- a wrong-product guard. The strike
# IS Collectr's price at listing, trailing TCGplayer by days, so a true
# match can sit well off it: at their first TCGplayer 3-day bucket after
# listing, 35 of 37 Sep-Nov true matches were within 25% (out: Oct Mew ex
# -25%, Nov Pikachu ex -63%), and December's 22 within 15% on 12/04 (Mew ex
# +15.0% at 12Z). The gap is no junk-sale screen: December's Mew RGBs sat
# 16-26% under, Mew ex 15% over, and in the Sep-Nov backtest the >15%
# markets quoted ask-only and won (+16c, 5 markets) while the Mew RGB bids
# lost at small gaps (-20c). Junk sales are what `_held_products` is for,
# and TCGplayer's sales feed refuses non-browser clients, so no sales screen.
# Hand entries win; `_held` events are never mapped, and a hold added later
# takes an auto entry back out. Auto entries are sticky and persist in
# auto_file (run-logs, untracked: the main sync never reverts it); a failure
# is retried every AUTOMAP_RETRY_SECS. `alert(body, key)` gets one message
# when events map and when an event still fails after AUTOMAP_TRIES tries --
# never twice for the same event, restarts included. IMM_POKE_AUTOMAP=0 off.
AUTOMAP_ENABLE = os.environ.get("IMM_POKE_AUTOMAP", "1") == "1"
AUTOMAP_MAX_GAP = _env_float("IMM_POKE_AUTOMAP_MAX_GAP", 0.25)
AUTOMAP_SET_MISS_GAP = _env_float("IMM_POKE_AUTOMAP_SET_MISS_GAP", 0.05)
AUTOMAP_RETRY_SECS = _env_float("IMM_POKE_AUTOMAP_RETRY_SECS", 900)
AUTOMAP_TRIES = 2
PRINTINGS = {"holofoil": "Foil", "normal": "Normal"}    # Collectr -> TCGplayer
NO_NAME_MATCH = "no TCGplayer product by that name and number"
_ITEM_RE = re.compile(r"^(?P<name>.+?)(?: #(?P<num>[^\s()]+))? "
                      r"\((?P<set>[^()]+), (?P<printing>[^(),]+)\)$")


def parse_item(item) -> Optional[dict]:
    """{'name', 'num', 'set', 'printing'} from a Dec-2026-form item name
    ('num' None for sealed), else None."""
    m = _ITEM_RE.match(" ".join(str(item or "").split()))
    if not m:
        return None
    return {k: (m.group(k).strip() if m.group(k) else None)
            for k in ("name", "num", "set", "printing")}


def _canon(s) -> str:
    """norm_item, accents off and dashes as spaces ("Ultra-Premium" = "Ultra
    Premium", "Mew ex - 158/128" = "Mew ex 158/128")."""
    s = unicodedata.normalize("NFKD", norm_item(s))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.sub("[-\u2010-\u2015]", " ", s).split())


def _ascii(s) -> str:
    """For logs and alerts: the IMM task console is cp1252."""
    s = unicodedata.normalize("NFKD", str(s))
    return "".join(c for c in s if not unicodedata.combining(c)
                   ).encode("ascii", "replace").decode("ascii")


def _num_key(s) -> str:
    """Card numbers without leading zeros: '004/102' = '4/102'."""
    parts = _canon(s).replace(" ", "").split("/")
    return "/".join((p.lstrip("0") or "0") if p.isdigit() else p for p in parts)


def _set_words(s) -> set:
    """A set name's words, plural s off ('Mega Evolution Promos' sits in
    'ME: Mega Evolution Promo')."""
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w
            for w in re.findall(r"[a-z0-9]+", _canon(s))}


def names_item(it: dict, c: dict) -> bool:
    """TCGplayer search result `c` is the item `it` (parse_item) by name and
    number: "<name> - <number>", or the bare name with TCGplayer's own card
    number equal; a sealed item is its exact name with no card number."""
    name = _canon(c.get("name"))
    have = c.get("number")
    if not it.get("num"):
        return name == _canon(it["name"]) and not have
    if have and _num_key(have) != _num_key(it["num"]):
        return False
    if name == _canon(f"{it['name']} - {it['num']}"):
        return True
    return bool(have) and name == _canon(it["name"])


def pick_product(it: dict, cands: List[dict]) -> Tuple[Optional[dict], str]:
    """(the one product, '' -- or 'set differs' for a sole name match filed
    under another set) or (None, why not)."""
    named = list({c["pid"]: c for c in cands
                  if c.get("pid") and names_item(it, c)}.values())
    if not named:
        return None, NO_NAME_MATCH
    want = _set_words(it["set"])
    in_set = [c for c in named if want and want <= _set_words(c.get("set"))]
    if len(in_set) == 1:
        return in_set[0], ""
    if in_set:
        return None, (f"{len(in_set)} TCGplayer products by that name in set "
                      f"'{it['set']}': "
                      + ", ".join(str(c["pid"]) for c in in_set[:4]))
    if len(named) == 1:
        return named[0], "set differs"
    return None, (f"{len(named)} TCGplayer products by that name, none in set "
                  f"'{it['set']}'")


def known_items(entries: Dict[str, dict]) -> Dict[str, dict]:
    """Dec-2026-form item -> the product an earlier event mapped it to
    ({tcgplayer_id, printing, kind, product, from}); an item mapped to two
    products is no evidence and is left out."""
    out: Dict[str, dict] = {}
    bad = set()
    for ev, e in sorted(entries.items()):
        if parse_item(e.get("item")) is None:
            continue
        key = norm_item(e["item"])
        cur = out.get(key)
        if cur and (cur["tcgplayer_id"], cur["printing"]) != (
                e["tcgplayer_id"], e.get("printing")):
            bad.add(key)
        out[key] = {"tcgplayer_id": e["tcgplayer_id"],
                    "printing": e.get("printing"),
                    "kind": e.get("kind") or "card",
                    "product": e.get("product") or "", "from": ev}
    for key in bad:
        out.pop(key, None)
    return out


def automap_message(mapped: Dict[str, dict], failing: Dict[str, dict],
                    held: Dict[str, str]) -> str:
    """The alert body: newly mapped events, every event still failing, and
    the held ones for context. ASCII."""
    lines = [f"KXPOKEMON auto-map: {len(mapped)} newly mapped and quoting"
             f"{', ' + str(len(failing)) + ' NOT mapped (standing aside)' if failing else ''}"
             f"{', ' + str(len(held)) + ' held' if held else ''}."]
    if failing:
        lines += ["", "NOT MAPPED -- map by hand in pokemon_products.json "
                      "(python pokemon_fair.py --suggest), or list under _held "
                      "to leave it out:"]
        lines += [f"  {ev}  '{f.get('item')}'  K {f.get('k')}: {f['err']}"
                  for ev, f in sorted(failing.items())]
    if mapped:
        lines += ["", "MAPPED (auto):"]
        lines += [f"  {ev} -> TCGplayer {e['tcgplayer_id']} {e.get('product')} "
                  f"({e['printing']}, {e['kind']}): {e.get('v0', 0):.2f} vs K "
                  f"{e.get('k', 0):.2f} ({e.get('gap', 0):+.1%}); {e.get('why')}"
                  for ev, e in sorted(mapped.items())]
    if held:
        lines += ["", "HELD (_held / _held_products):"]
        lines += [f"  {ev}: {why[:140]}" for ev, why in sorted(held.items())]
    return _ascii("\n".join(lines))


# ------------------------------------------------------------------- reads

_signed_err: Optional[str] = None


def _read(get_json: Optional[Callable[[str, dict], dict]], path: str,
          params: dict) -> dict:
    """A Kalshi read: signed through `get_json` when given, else -- or when
    that fails -- the public endpoint (raises on a public failure)."""
    global _signed_err
    if get_json is not None:
        try:
            js = get_json(path, dict(params))
            if not isinstance(js, dict):
                raise ValueError(f"signed read returned {type(js).__name__}")
            if _signed_err is not None:
                _log("signed Kalshi reads back")
                _signed_err = None
            return js
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:120]}"
            if err != _signed_err:
                _log(f"! signed Kalshi read failed ({err}); reading the public endpoint")
            _signed_err = err
    last: Optional[Exception] = None
    for attempt in range(3):
        try:
            r = requests.get(KALSHI_BASE + path, params=params, timeout=HTTP_TIMEOUT)
            if r.status_code == 429 or r.status_code >= 500:
                raise RuntimeError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r.json()
        except Exception as e:                      # noqa: BLE001
            last = e
            time.sleep(2.0 * (attempt + 1) ** 2)
    raise RuntimeError(f"Kalshi {path} failed: {last}")


def _markets(get_json, params: dict) -> List[dict]:
    out: List[dict] = []
    cursor = None
    for _ in range(10):
        p = dict(params)
        if cursor:
            p["cursor"] = cursor
        js = _read(get_json, "/markets", p)
        out.extend(js.get("markets") or [])
        cursor = js.get("cursor")
        if not cursor:
            break
    return out


def load_products(path: str = PRODUCTS_FILE) -> Dict[str, dict]:
    """event ticker -> validated map entry. Raises on an unreadable file;
    a malformed entry is dropped (its event then reads as unmapped)."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    out: Dict[str, dict] = {}
    for ev, ent in ((data or {}).get("events") or {}).items():
        if not isinstance(ent, dict):
            continue
        try:
            pid = int(ent["tcgplayer_id"])
            item = str(ent["item"]).strip()
        except (KeyError, TypeError, ValueError):
            continue
        kind = str(ent.get("kind") or "card")
        if pid <= 0 or not item or kind not in KINDS:
            continue
        out[str(ev)] = {"item": item, "tcgplayer_id": pid, "kind": kind,
                        "printing": (str(ent["printing"]) if ent.get("printing")
                                     else None)}
    return out


def load_extras(path: str = PRODUCTS_FILE
                ) -> Tuple[Dict[str, str], Dict[int, str], Dict[str, dict]]:
    """The map's holds and raw entries: (`_held` event -> why,
    `_held_products` TCGplayer id -> why, event -> raw entry)."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f) or {}
    held = {str(k): str(v) for k, v in (data.get("_held") or {}).items()
            if not str(k).startswith("_")}
    held_products: Dict[int, str] = {}
    for k, v in (data.get("_held_products") or {}).items():
        try:
            held_products[int(k)] = str(v)
        except (TypeError, ValueError):
            continue
    raw = {str(k): v for k, v in (data.get("events") or {}).items()
           if isinstance(v, dict)}
    return held, held_products, raw


class PokemonWatch:
    """The refresher's state: the family's open markets, the product map and
    the TCGplayer seller counts every META_REFRESH_SECS, each mapped item's
    TCGplayer price every call; `snap` is what the gate reads. Events the
    hand map lacks go through the auto-map (above) on first sight and every
    AUTOMAP_RETRY_SECS while they fail."""

    def __init__(self, get_json: Optional[Callable[[str, dict], dict]] = None,
                 session=None, products_file: str = PRODUCTS_FILE,
                 auto_file: Optional[str] = None,
                 alert: Optional[Callable[[str, str], None]] = None):
        self.get_json = get_json
        self.session = session if session is not None else requests.Session()
        self.products_file = products_file
        self.products: Dict[str, dict] = {}
        self.products_mtime: Optional[float] = None
        self.held: Dict[str, str] = {}               # _held: event -> why
        self.held_products: Dict[int, str] = {}      # _held_products: id -> why
        self.raw: Dict[str, dict] = {}               # hand entries as written
        self.meta_at = 0.0
        self.family: List[dict] = []
        self.sellers: Dict[int, float] = {}          # pid -> last good count
        self.prices: Dict[int, dict] = {}            # pid -> last read
        self._tcg_at = 0.0
        self.snap: Optional[dict] = None
        self.auto_file = auto_file                   # None: in memory only
        self.alert = alert                           # None: no alerts
        self.auto: Dict[str, dict] = {}              # event -> auto entry
        self.auto_fail: Dict[str, dict] = {}         # event -> the last try
        self.alerted: Dict[str, list] = {"mapped": [], "failing": []}
        self._load_auto()

    def _wait(self) -> None:
        gap = TCG_MIN_GAP_SECS - (time.time() - self._tcg_at)
        if gap > 0:
            time.sleep(gap)
        self._tcg_at = time.time()

    def _tcg(self, url: str):
        self._wait()
        r = self.session.get(url, timeout=HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json()

    def _search(self, q: str) -> List[dict]:
        self._wait()
        return search_tcgplayer(self.session, q)

    def _load_products(self, errors: List[str]) -> None:
        try:
            mt = os.path.getmtime(self.products_file)
        except OSError as e:
            errors.append(f"map: {type(e).__name__}: {str(e)[:100]}")
            return
        if mt == self.products_mtime:
            return
        try:
            products = load_products(self.products_file)
            held, held_products, raw = load_extras(self.products_file)
            self.products, self.held, self.held_products, self.raw = (
                products, held, held_products, raw)
            self.products_mtime = mt
            _log(f"product map: {len(self.products)} events"
                 + (f", {len(held)} held" if held else "")
                 + (f", {len(held_products)} products held" if held_products else ""))
        except (OSError, ValueError) as e:
            errors.append(f"map: {type(e).__name__}: {str(e)[:100]}")

    # --- auto-map

    def _load_auto(self) -> None:
        if not self.auto_file or not os.path.exists(self.auto_file):
            return
        try:
            with open(self.auto_file, encoding="utf-8") as f:
                data = json.load(f) or {}
        except (OSError, ValueError) as e:
            _log(f"! auto-map file unreadable ({type(e).__name__}): starting empty")
            return
        for ev, e in (data.get("events") or {}).items():
            try:
                pid, item = int(e["tcgplayer_id"]), str(e["item"]).strip()
            except (KeyError, TypeError, ValueError):
                continue
            if pid > 0 and item and e.get("kind") in KINDS:
                self.auto[str(ev)] = dict(e, tcgplayer_id=pid, item=item)
        al = data.get("alerted") or {}
        self.alerted = {"mapped": list(al.get("mapped") or []),
                        "failing": list(al.get("failing") or [])}
        if self.auto:
            _log(f"auto-map: {len(self.auto)} events from {self.auto_file}")

    def _save_auto(self, errors: List[str]) -> None:
        if not self.auto_file:
            return
        try:
            d = os.path.dirname(self.auto_file)
            if d:
                os.makedirs(d, exist_ok=True)
            tmp = self.auto_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"_doc": "pokemon_fair's auto-map: events it mapped "
                                   "(the hand map wins) and what it has alerted",
                           "events": self.auto, "alerted": self.alerted},
                          f, indent=1, sort_keys=True)
            replace_retry(tmp, self.auto_file)
        except Exception as e:                      # noqa: BLE001
            errors.append(f"auto-map save: {type(e).__name__}: {str(e)[:80]}")

    def mapped(self) -> Dict[str, dict]:
        """The map the gate reads: the hand map over the auto entries, none
        for a held event or product."""
        out = {ev: e for ev, e in self.auto.items()
               if ev not in self.held and e["tcgplayer_id"] not in self.held_products}
        out.update(self.products)
        return out

    def carry(self) -> Dict[str, dict]:
        """Items earlier events mapped, by hand (winning) or here."""
        hand = {ev: dict(spec, product=(self.raw.get(ev) or {}).get("product"))
                for ev, spec in self.products.items()}
        return known_items(dict(self.auto, **hand))

    def automap_one(self, r: dict, carry: Dict[str, dict]) -> dict:
        """One event from its parsed rules: {'entry': {...}} or {'err': why}
        ('held' True when a product hold says no). Raises on a failed read."""
        it = parse_item(r["item"])
        if it is None:
            return {"err": "item not in the '<name> #<number> (<set>, "
                           "<printing>)' form"}
        printing = PRINTINGS.get(it["printing"].casefold())
        if printing is None:
            return {"err": f"printing '{it['printing']}' has no known "
                           f"TCGplayer printing"}
        kind, gap_max = ("card" if it["num"] else "sealed"), AUTOMAP_MAX_GAP
        known = carry.get(norm_item(r["item"]))
        if known is not None:
            pid, product = known["tcgplayer_id"], known.get("product") or ""
            printing = known.get("printing") or printing
            kind = known.get("kind") or kind
            why = f"same item as {known['from']}"
        else:
            q = it["name"] + (f" {it['num']}" if it["num"] else "")
            pick, note = pick_product(it, self._search(q))
            if pick is None and note == NO_NAME_MATCH and it["num"]:
                pick, note = pick_product(it, self._search(it["name"]))
            if pick is None:
                return {"err": note}
            pid, product = pick["pid"], f"{pick['name']}, {pick['set']}"
            why = "name, number and set" if it["num"] else "name and set"
            if note:
                why = f"name match only, {note} (TCGplayer files it under {pick['set']})"
                gap_max = min(gap_max, AUTOMAP_SET_MISS_GAP)
        if pid in self.held_products:
            return {"err": f"TCGplayer {pid} is under _held_products: "
                           f"{self.held_products[pid][:120]}", "held": True}
        price = pick_price(self._tcg(TCG_PRICEPOINTS.format(pid=pid)), printing)
        if price.get("err"):
            return {"err": f"TCGplayer {pid}: {price['err']}"}
        gap = math.log(price["v0"] / r["k"])
        if abs(gap) > gap_max:
            return {"err": f"TCGplayer {pid} ({product}) {price['v0']:.2f} is "
                           f"{gap:+.1%} (log) from the strike, past the "
                           f"{gap_max:.0%} auto-map bound"}
        return {"entry": {"item": r["item"], "tcgplayer_id": pid,
                          "printing": printing, "kind": kind, "product": product,
                          "why": why, "v0": price["v0"], "src": price["src"],
                          "k": r["k"], "gap": round(gap, 4)}}

    def _automap(self, now_ts: float, errors: List[str]) -> Dict[str, dict]:
        """Map what is due; returns the open events (event -> a market)."""
        open_ev: Dict[str, dict] = {}
        for m in self.family:
            ev = m.get("event_ticker") or (m.get("ticker") or "").rsplit("-", 1)[0]
            if ev:
                open_ev.setdefault(ev, m)
        for ev in list(self.auto_fail):
            if ev not in open_ev or ev in self.products or ev in self.held:
                del self.auto_fail[ev]
        changed, carry = False, None
        for ev, m in sorted(open_ev.items()):
            if ev in self.products or ev in self.held or ev in self.auto:
                continue
            last = self.auto_fail.get(ev)
            if last and now_ts - last["at"] < AUTOMAP_RETRY_SECS:
                continue
            r = parse_rules(m.get("rules_primary") or "")
            if r is None:
                got: dict = {"err": "rules not parsed"}
            else:
                if carry is None:
                    carry = self.carry()
                try:
                    got = self.automap_one(r, carry)
                except Exception as e:              # noqa: BLE001
                    got = {"err": f"TCGplayer read failed: {type(e).__name__}: "
                                  f"{str(e)[:80]}"}
            if "entry" in got:
                e = dict(got["entry"], mapped_at=datetime.fromtimestamp(
                    now_ts, timezone.utc).isoformat(timespec="seconds"))
                self.auto[ev] = e
                self.auto_fail.pop(ev, None)
                changed = True
                _log(_ascii(f"auto-mapped {ev} -> TCGplayer {e['tcgplayer_id']} "
                            f"{e['product']} ({e['printing']}, {e['kind']}) "
                            f"{e['v0']:.2f} vs K {e['k']:.2f} ({e['gap']:+.1%}); "
                            f"{e['why']}"))
            else:
                if not last or last.get("err") != got["err"]:
                    _log(_ascii(f"auto-map {ev}: not mapped: {got['err']}"))
                self.auto_fail[ev] = {
                    "err": got["err"], "tries": (last or {}).get("tries", 0) + 1,
                    "at": now_ts, "held": bool(got.get("held")),
                    "item": (r or {}).get("item"), "k": (r or {}).get("k")}
        if changed:
            self._save_auto(errors)
        return open_ev

    def _maybe_alert(self, open_ev: Dict[str, dict], errors: List[str]) -> None:
        if self.alert is None:
            return
        mapped = {ev: e for ev, e in self.mapped().items()
                  if ev in self.auto and ev not in self.products and ev in open_ev}
        failing = {ev: f for ev, f in self.auto_fail.items() if not f["held"]}
        if any(f["tries"] < AUTOMAP_TRIES for f in failing.values()):
            return                                  # one more try first
        new_m = sorted(set(mapped) - set(self.alerted["mapped"]))
        new_f = sorted(set(failing) - set(self.alerted["failing"]))
        if not (new_m or new_f):
            return
        held = {ev: why for ev, why in self.held.items() if ev in open_ev}
        held.update({ev: f["err"] for ev, f in self.auto_fail.items() if f["held"]})
        body = automap_message({ev: mapped[ev] for ev in new_m}, failing, held)
        try:
            self.alert(body, "automap " + ",".join(new_m + new_f)[:200])
        except Exception as e:                      # noqa: BLE001
            errors.append(f"auto-map alert: {type(e).__name__}: {str(e)[:80]}")
            return
        keep = set(open_ev)
        self.alerted = {
            "mapped": sorted((set(self.alerted["mapped"]) & keep) | set(mapped)),
            "failing": sorted((set(self.alerted["failing"]) & keep) | set(failing))}
        self._save_auto(errors)

    # --- prices

    def mapped_pids(self) -> Dict[int, Optional[str]]:
        """pid -> printing for the mapped events with an open market."""
        out: Dict[int, Optional[str]] = {}
        products = self.mapped()
        for m in self.family:
            ev = m.get("event_ticker") or (m.get("ticker") or "").rsplit("-", 1)[0]
            spec = products.get(ev)
            if spec:
                out[spec["tcgplayer_id"]] = spec.get("printing")
        return out

    def _read_price(self, pid: int, printing: Optional[str], now_ts: float) -> None:
        got = pick_price(self._tcg(TCG_PRICEPOINTS.format(pid=pid)), printing)
        prev = self.prices.get(pid) or {}
        got["ts"] = now_ts
        got["moved_at"] = prev.get("moved_at")
        got["last_move"] = prev.get("last_move")
        pv = prev.get("v0")
        if "v0" in got and pv:
            mv = math.log(got["v0"] / pv)
            if abs(mv) >= MOVE_PCT:
                got["moved_at"], got["last_move"] = now_ts, round(mv, 4)
                _log(f"{pid}: {pv:.2f} -> {got['v0']:.2f} ({mv:+.1%}, {got['src']})")
        self.prices[pid] = got

    def refresh(self, now_ts: Optional[float] = None) -> dict:
        now_ts = time.time() if now_ts is None else now_ts
        errors: List[str] = []
        self._load_products(errors)
        meta_due = now_ts - self.meta_at >= META_REFRESH_SECS or not self.family
        if meta_due:
            try:
                self.family = _markets(self.get_json, {
                    "series_ticker": SERIES_TICKER, "status": "open",
                    "limit": 1000})
                self.meta_at = now_ts
            except Exception as e:                  # noqa: BLE001
                errors.append(f"meta: {type(e).__name__}: {str(e)[:100]}")
        open_ev: Dict[str, dict] = {}
        if AUTOMAP_ENABLE:
            open_ev = self._automap(now_ts, errors)
        for pid, printing in sorted(self.mapped_pids().items()):
            if meta_due or pid not in self.sellers:
                try:
                    s = _num(self._tcg(TCG_DETAILS.format(pid=pid)).get("sellers"))
                    if s is not None:
                        self.sellers[pid] = s
                except Exception as e:              # noqa: BLE001
                    errors.append(f"details {pid}: {type(e).__name__}: {str(e)[:80]}")
            try:
                self._read_price(pid, printing, now_ts)
            except Exception as e:                  # noqa: BLE001
                # the last good read stays; its price_ts ages out in the gate
                errors.append(f"price {pid}: {type(e).__name__}: {str(e)[:80]}")
        if AUTOMAP_ENABLE:
            self._maybe_alert(open_ev, errors)
        products = self.mapped()
        snap = build_snapshot(now_ts, self.family, products, self.prices,
                              self.sellers, errors)
        auto = sorted(ev for ev in products
                      if ev in self.auto and ev not in self.products)
        for e in snap["markets"].values():
            if e.get("event") in self.auto and e.get("event") not in self.products \
                    and e.get("event") in products:
                e["map"] = "auto"
        snap["automap"] = {
            "enabled": AUTOMAP_ENABLE, "mapped": auto,
            "failed": {ev: f["err"] for ev, f in sorted(self.auto_fail.items())},
            "held": sorted(ev for ev in self.held if ev in open_ev),
            "auto_file": self.auto_file}
        self.snap = snap
        return self.snap


def build_snapshot(now_ts: float, family: List[dict], products: Dict[str, dict],
                   prices: Dict[int, dict], sellers: Dict[int, float],
                   errors: Optional[List[str]] = None) -> dict:
    now = datetime.fromtimestamp(now_ts, timezone.utc)
    entries: Dict[str, dict] = {}
    unmapped = set()
    for m in family:
        t = m.get("ticker")
        if not t:
            continue
        ev = m.get("event_ticker") or t.rsplit("-", 1)[0]
        spec = products.get(ev)
        if spec is None:
            unmapped.add(ev)
        pid = spec["tcgplayer_id"] if spec else None
        entries[t] = market_entry(m, spec, prices.get(pid) if pid else None,
                                  sellers.get(pid) if pid else None, now)
    return {
        "ts": now_ts,
        "fetched_at": now.isoformat(),
        "markets": entries,
        "prices": {str(k): dict(v, sellers=sellers.get(k))
                   for k, v in sorted(prices.items())},
        "unmapped": sorted(unmapped),
        "errors": list(errors or []),
        "model": {"mu_card": MU_CARD, "sigma_card": SIGMA_CARD,
                  "mu_sealed": MU_SEALED, "sigma_sealed": SIGMA_SEALED,
                  "thin_sellers": THIN_SELLERS, "thin_sigma": THIN_SIGMA,
                  "thin_moves_per_month": THIN_MOVES,
                  "max_strike_gap": MAX_STRIKE_GAP, "move_pct": MOVE_PCT,
                  "meta_refresh_secs": META_REFRESH_SECS,
                  "products_file": PRODUCTS_FILE,
                  "automap_max_gap": AUTOMAP_MAX_GAP,
                  "automap_set_miss_gap": AUTOMAP_SET_MISS_GAP,
                  "automap_retry_secs": AUTOMAP_RETRY_SECS},
    }


def write_status(path: str, snap: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(snap, f, indent=1, sort_keys=True, default=str)
    replace_retry(tmp, path)


# ---------------------------------------------------------------- --suggest

def search_tcgplayer(session, q: str, size: int = 24) -> List[dict]:
    """TCGplayer's own site search, Pokemon product line only."""
    body = {"algorithm": "sales_dismax", "from": 0, "size": size,
            "filters": {"term": {"productLineName": ["pokemon"]},
                        "range": {}, "match": {}},
            "listingSearch": {"context": {"cart": {}}, "filters": {
                "term": {"sellerStatus": "Live", "channelId": 0},
                "range": {"quantity": {"gte": 1}},
                "exclude": {"channelExclusion": 0}}},
            "context": {"cart": {}, "shippingCountry": "US", "userProfile": {}},
            "settings": {"useFuzzySearch": True, "didYouMean": {}}, "sort": {}}
    r = session.post(TCG_SEARCH, params={"q": q, "isList": "false"}, json=body,
                     timeout=HTTP_TIMEOUT)
    r.raise_for_status()
    res = ((r.json().get("results") or [{}])[0].get("results")) or []
    return [{"pid": int(x.get("productId") or 0),
             "name": str(x.get("productName") or ""),
             "set": str(x.get("setName") or ""),
             "number": (x.get("customAttributes") or {}).get("number"),
             "market": _num(x.get("marketPrice"))} for x in res]


def suggest(get_json=None, session=None, products_file: str = PRODUCTS_FILE
            ) -> List[str]:
    """Lines for a human: each open event the hand map lacks, what the
    auto-map makes of it, and its TCGplayer candidates (name matches first;
    the old bare names with the card number stripped as Collectr strips it)
    against the strike."""
    session = session if session is not None else requests.Session()
    w = PokemonWatch(get_json, session=session, products_file=products_file)
    errs: List[str] = []
    w._load_products(errs)
    if errs:
        raise RuntimeError("; ".join(errs))
    carry = w.carry()
    lines: List[str] = []
    for m in _markets(get_json, {"series_ticker": SERIES_TICKER,
                                 "status": "open", "limit": 1000}):
        ev = m.get("event_ticker") or ""
        if ev in w.products:
            continue
        r = parse_rules(m.get("rules_primary") or "")
        if r is None:
            lines.append(f"{ev}: rules not parsed")
            continue
        lines.append(f"{ev}  item '{r['item']}'  K {r['k']:.2f}  "
                     f"(opened {m.get('open_time')})"
                     + ("  [_held]" if ev in w.held else ""))
        try:
            got = w.automap_one(r, carry)
        except Exception as e:                      # noqa: BLE001
            got = {"err": f"TCGplayer read failed: {type(e).__name__}"}
        if "entry" in got:
            e = got["entry"]
            lines.append(f"    auto-map: {e['tcgplayer_id']} {e['product']} "
                         f"({e['printing']}, {e['kind']}) {e['v0']:.2f} "
                         f"{e['gap']:+.1%}; {e['why']}")
        else:
            lines.append(f"    auto-map: no -- {got['err']}")
        it = parse_item(r["item"])
        q = (it["name"] + (f" {it['num']}" if it["num"] else "")) if it else r["item"]
        cands = search_tcgplayer(session, q)
        if it:
            exact = [c for c in cands if names_item(it, c)]
        else:
            exact = [c for c in cands if norm_item(_CARD_NO_RE.sub("", c["name"]))
                     == norm_item(r["item"])]
        for c in (exact or cands)[:8]:
            try:
                pr = pick_price(session.get(TCG_PRICEPOINTS.format(pid=c["pid"]),
                                            timeout=HTTP_TIMEOUT).json(), None)
            except Exception as e:                  # noqa: BLE001
                pr = {"err": type(e).__name__}
            v = pr.get("v0")
            lines.append(
                f"    {'=' if c in exact else '~'} {c['pid']:>8}  {c['name'][:44]:44} "
                f"{c['set'][:34]:34} "
                + (f"{v:10.2f} ({pr['src']}, {pr['printing']}) {math.log(v / r['k']):+.1%}"
                   if v else pr.get("err", "")))
            time.sleep(TCG_MIN_GAP_SECS)
    return lines


if __name__ == "__main__":                          # a dry read, no orders
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    ap = argparse.ArgumentParser(description="KXPOKEMON fair values (read-only)")
    ap.add_argument("--suggest", action="store_true",
                    help="TCGplayer candidates for the open, unmapped events")
    args = ap.parse_args()
    try:
        from kalshi_reads import kalshi_get
        gj = lambda p, q: kalshi_get(p, q)          # noqa: E731
    except Exception:                               # pragma: no cover
        gj = None
    if args.suggest:
        for line in suggest(gj):
            print(line)
        raise SystemExit(0)
    snap = PokemonWatch(gj).refresh()          # auto-map in memory only
    print(f"unmapped {snap['unmapped']}, errors {snap['errors']}")
    am = snap.get("automap") or {}
    print(f"auto-map: {len(am.get('mapped') or [])} would map, held "
          f"{am.get('held')}")
    for ev, why in (am.get("failed") or {}).items():
        print(_ascii(f"  not mapped {ev}: {why}"))
    for t, e in sorted(snap["markets"].items()):
        if "p" in e:
            print(f"  {t:34} p {e['p'] * 100:5.1f}c  V0 {e['v0']:9.2f} ({e['src']}"
                  f"{', thin q ' + format(e['q'], '.2f') if e['thin'] else ''}) "
                  f"K {e['k']:9.2f}  {math.log(e['v0'] / e['k']):+6.1%}  "
                  f"tau {e['tau_m']:.2f}m  sellers {e['sellers']:g}")
        else:
            print(f"  {t:34} {e.get('err', '')}")
