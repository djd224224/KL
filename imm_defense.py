#!/usr/bin/env python3
r"""imm_defense.py -- P5: default defenses per risk class, scored every week
(Jack 2026-12-06: "build p5 and 7", P5 as the 12/03 intervention study put it:
"Every new family would start with the standard set for its risk type: a join
wait, a side halt, a sweep breaker, and a loss halt sized to the family. Once a
week, each defense would be scored by comparing live results with a replay run
without it. A defense that costs more than it saves would be narrowed or
switched to logging only. Bait-watch emails would shrink to one line in the
daily digest, unless a loss limit trips.")

Why: 89 of the 1,437 hand interventions to 12/03 were about defenses (join
waits, halts, breakers), set up one family at a time and usually after Jack
asked; and the lone-reference guard lost money for a week before he caught it.

This module is the shared, import-light part (no incentive_mm import):

  defense_class(series)   the risk class a series' defenses come from: mention,
                          live_price (FX, metals, crypto, index and yield
                          ladders), weather, data_print, politics,
                          sports_awards, other. It reads the dashboard's family
                          (imm_dashboard.family_of), the same names the daily
                          review and the digest use.
  CLASS_DEFAULTS          the standard set per class. Today every class gets the
                          join wait, the toxic side halt and the sweep breaker,
                          except the mention class, whose side halt and sweep
                          breaker are exempt (Jack's IMM_TOXIC_EXEMPT /
                          IMM_SWEEP_EXEMPT "MENTION", applied by word to the
                          series names; the class carries it to a mention
                          family whose ticker lacks the word). Every class gets
                          the loss halt sized to the series.
  loss_limit(size_usd)    the loss halt's limit: max(floor, frac x the series'
                          size in $, cap); size = its average $ resting today,
                          both sides, all its markets. incentive_mm sets the
                          knobs.
  new_fill_pnl(...)       a series' P&L on the roll day's own fills, marked to
                          market: sum of (pos_after - pos_before) x (mark -
                          price) / 100. Positions carried from before the day
                          do not count, so a carry re-mark never trips the halt
                          (the swings behind Jack's daily-loss-halt changes,
                          $150 -> $8,000 as the book grew, were marks on held
                          wave positions).
  the registry            defense_registry.json in the bot's status dir: every
                          series the bot knew when P5 went live (seeded once)
                          and each one first seen after, with its first day and
                          class. Only a series first seen after the seed is
                          "new": an existing family keeps exactly what it has.
  the overrides           defense_overrides.json, written by the weekly score
                          (imm_defense_score.py): a defense, or a defense in one
                          class, switched to logging only, each with an expiry.
                          override_mode() is what the bot asks.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Dict, Iterable, Optional

CLASSES = ("mention", "live_price", "weather", "data_print", "politics",
           "sports_awards", "other")

# The dashboard's families (imm_dashboard.family_of) -> risk class. A family
# not listed here is "other".
FAMILY_CLASS = {
    "TRUMP mentions": "mention",
    "Earnings mentions": "mention",
    "Other mentions": "mention",
    "Crypto": "live_price",
    "Weather & quakes": "weather",
    "Econ & rates": "data_print",
    "Gas & diesel": "data_print",
    "Company KPIs": "data_print",
    "Carbon Arc consumer": "data_print",
    "Other prints": "data_print",
    "Rotten Tomatoes": "data_print",
    "AI & tech": "data_print",
    "Commodities & shipping": "data_print",
    "Elections": "politics",
    "Politics & approval": "politics",
    "Sports & awards": "sports_awards",
}
# Inside "Econ & rates" and "Commodities & shipping" the live-price ladders
# (a spot that moves every second, quoted off a fair) are their own class: FX
# pairs, metals, the S&P / Nasdaq ladders, Treasury yields.
_LIVE_PRICE_GROUPS = {"Metals", "Treasury yields"}
_LIVE_PRICE_RE = re.compile(
    r"^KX(?:EURUSD|USDJPY|GBPUSD|USDCAD|AUDUSD|USDCHF|NZDUSD|EURJPY|USDMXN|USDCNH|"
    r"INX|NASDAQ100|NDX|DJI|GOLD|SILVER|PLAT|COPPER|BTC|ETH|SOL|XRP|DOGE|UST\d)")
# Used only when the dashboard module cannot be read: the series name alone.
_FALLBACK = (
    (re.compile(r"MENTION|SAY"), "mention"),
    (re.compile(r"^KX(?:RAIN|SNOW|HIGH|LOW|TEMP|PRECIP|QUAKE|HURR)"), "weather"),
    (re.compile(r"^KX(?:SENATE|HOUSE|GOV|VOTE|PRES|APR|TRUMPAPPROVE|ELECT)"), "politics"),
)

_class_memo: Dict[str, str] = {}


def defense_class(series: str) -> str:
    """The risk class a series' defenses come from (CLASSES)."""
    s = (series or "").upper()
    if s in _class_memo:
        return _class_memo[s]
    cls = None
    if _LIVE_PRICE_RE.match(s):
        cls = "live_price"
    else:
        try:
            import imm_families                       # noqa: WPS433 (lazy; the dashboard's families, without its page builder)
            fam, grp = imm_families.family_of(s)
            cls = ("live_price" if grp in _LIVE_PRICE_GROUPS
                   else FAMILY_CLASS.get(fam, "other"))
        except Exception:                             # the class never stops the bot
            for rx, c in _FALLBACK:
                if rx.search(s):
                    cls = c
                    break
    cls = cls or "other"
    _class_memo[s] = cls
    return cls


# The standard set per class. "on" = the defense acts; "exempt" = it is off for
# that class by design (Jack's word exemptions). The weekly score can put a
# class's "on" defense into logging only (defense_overrides.json) -- never an
# exempt one on, never a tail defense (loss halts, caps, the sweep / group /
# wave breakers) off.
_STD = {"join_wait": "on", "toxic": "on", "sweep": "on", "loss_halt": "on"}
CLASS_DEFAULTS: Dict[str, Dict[str, str]] = {c: dict(_STD) for c in CLASSES}
CLASS_DEFAULTS["mention"].update(toxic="exempt", sweep="exempt")

# The defenses the weekly score may switch to logging only (edge defenses: they
# trade reward for fills avoided, and their daily reports score both). The
# rest are tail defenses: scored and shown, never loosened by a rule.
SCORED_EDGE = ("toxic", "join_wait")
TAIL = ("loss_halt", "daily_loss_halt", "sweep", "group_breaker", "wave_breaker",
        "caps")


def class_default(cls: str, defense: str) -> str:
    return (CLASS_DEFAULTS.get(cls) or _STD).get(defense, "on")


# ---- the loss halt sized to the series ---------------------------------------------

def loss_limit(size_usd: float, frac: float, floor: float, cap: float) -> float:
    """The loss halt's limit for a series of `size_usd` (its average $ resting
    today, both sides, all its markets): frac x size, at least `floor`, at most
    `cap` (cap <= 0: none)."""
    lim = max(float(floor), float(frac) * max(0.0, float(size_usd or 0.0)))
    if cap and cap > 0:
        lim = min(lim, float(cap))
    return lim


def new_fill_pnl(fills: Iterable[tuple], marks: Dict[str, float]) -> float:
    """$ P&L of `fills` -- (ticker, signed contracts, price cents) each, signed
    contracts = pos_after - pos_before (a YES buy +, a YES sale -) -- marked at
    marks[ticker] (cents). Buy 10 at 40, sell 10 at 45, mark 50: +10 x 10c -
    10 x 5c = +$0.50, the round trip's realized 5c x 10. A ticker with no mark
    yet is marked at its own last fill price: a round trip still counts what it
    realized, and what is still open counts 0 until the bot marks it."""
    fills = list(fills)
    last: Dict[str, float] = {}
    for t, _n, px in fills:
        last[t] = float(px)
    total = 0.0
    for t, n, px in fills:
        m = marks.get(t)
        m = last[t] if m is None else float(m)
        total += float(n) * (m - float(px)) / 100.0
    return total


# ---- the registry: which series are new -------------------------------------------

REGISTRY_FILE = "defense_registry.json"


def load_registry(status_dir: str) -> dict:
    try:
        with open(os.path.join(status_dir, REGISTRY_FILE), encoding="utf-8") as f:
            reg = json.load(f)
        if isinstance(reg, dict) and isinstance(reg.get("series"), dict):
            return reg
    except (OSError, ValueError):
        pass
    return {}


def save_registry(status_dir: str, reg: dict) -> None:
    path = os.path.join(status_dir, REGISTRY_FILE)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(reg, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def seed_registry(known: Iterable[str], day: str) -> dict:
    """The registry on the day P5 goes live: every series the bot knows then is
    existing (first = "seed"), so its defenses stay exactly as they are."""
    return {"seeded": day, "series": {s: {"first": "seed", "class": defense_class(s)}
                                      for s in sorted({k for k in known if k})}}


def note_series(reg: dict, series: str, day: str) -> bool:
    """Record a series the first time it is seen; True when it was new."""
    ser = reg.setdefault("series", {})
    if not series or series in ser:
        return False
    ser[series] = {"first": day, "class": defense_class(series)}
    return True


def is_new(reg: dict, series: str) -> bool:
    """A series first seen after the seed: it runs on its class's standard set."""
    rec = (reg.get("series") or {}).get(series)
    return bool(rec) and rec.get("first") not in (None, "seed")


# ---- the weekly score's overrides --------------------------------------------------

OVERRIDES_FILE = "defense_overrides.json"


def _ts(iso: str) -> float:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def load_overrides(status_dir: str, now_ts: Optional[float] = None) -> dict:
    """The live actions in defense_overrides.json: {defense: {"all": action or
    None, "classes": {cls: action}}}, expired ones dropped. An action is a dict
    with mode "dry", since, until, why."""
    now_ts = datetime.now(timezone.utc).timestamp() if now_ts is None else now_ts
    try:
        with open(os.path.join(status_dir, OVERRIDES_FILE), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    out = {}
    for d, spec in ((raw or {}).get("defenses") or {}).items():
        if d not in SCORED_EDGE or not isinstance(spec, dict):
            continue                                  # a rule never touches a tail defense
        keep = {"all": None, "classes": {}}
        a = spec.get("all")
        if isinstance(a, dict) and a.get("mode") == "dry" and _ts(a.get("until", "")) > now_ts:
            keep["all"] = a
        for c, a in (spec.get("classes") or {}).items():
            if isinstance(a, dict) and a.get("mode") == "dry" and _ts(a.get("until", "")) > now_ts:
                keep["classes"][c] = a
        if keep["all"] or keep["classes"]:
            out[d] = keep
    return out


def override_mode(ov: dict, defense: str, cls: str) -> Optional[str]:
    """'dry' when the weekly score put `defense` into logging only for the whole
    book or for `cls`; else None (the configured mode stands)."""
    spec = ov.get(defense) if ov else None
    if not spec:
        return None
    if spec.get("all") or (spec.get("classes") or {}).get(cls):
        return "dry"
    return None
