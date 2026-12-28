"""The dashboard's first-screen cards that come from the daily review's books
(Jack 2026-12-28: "Do all", to "Put the farm's numbers on the first screen":
the capital map and the review's open decisions were only in the morning
email).

    cards(dash_dir) -> {"capital": {...} | None, "decisions": {...} | None}

Both are worked out by imm_review itself (capital_map, ledger_state), so the
page and the review can never disagree, and each is kept in
DASH_DIR/cache/review_cards.json until what it reads changes:

  * capital: every account position on the portfolio digest's newest 07:00 ET
    snapshot, by engine, the IMM's by whether a program pays the market at
    that hour. Re-read when a newer snapshot appears (once a day, ~4 s: it
    streams Kalshi's 90 MB program list).
  * decisions: the review ledger's findings still waiting for Jack's word
    (status "proposed"), P1 first. Re-read when ledger.jsonl changes.

imm_dashboard_light.py calls this once per build, in its own short process;
the bot never imports it. A card that cannot be read is left out and the
reason printed: the rest of the page goes out. IMM_DASH_CARDS=0 turns both
off. Read-only: no Kalshi call, nothing written but the cache file.
"""
import glob
import json
import os
import re
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_NAME = "review_cards.json"
SNAP_RE = re.compile(r"pf_snapshot_(\d{4}-\d{2}-\d{2})\.json$")
TOP_DECISIONS = 3
TOP_FAMILIES = 3
TITLE_CHARS = 120
PRIORITY = {"P1": 0, "P2": 1, "P3": 2}


def on() -> bool:
    return os.environ.get("IMM_DASH_CARDS", "1").strip() != "0"


def _load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path: str, d: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, separators=(",", ":"))
    os.replace(tmp, path)


def newest_snapshot(snap_dir: str):
    """The newest ET day with a portfolio snapshot, or None."""
    days = [m.group(1) for m in (SNAP_RE.search(p) for p in glob.glob(os.path.join(snap_dir, "pf_snapshot_*.json"))) if m]
    return max(days) if days else None


def capital_card(cm: dict):
    """imm_review.capital_map's answer cut to what the card draws, or None."""
    if not isinstance(cm, dict) or cm.get("off") or cm.get("error") or not cm.get("rows"):
        return None
    rows = [{"key": g["key"], "label": g["label"], "markets": g["markets"], "cost": g["cost"], "value": g["value"]}
            for g in cm["rows"] if g.get("markets")]
    return {"d": cm.get("d"), "asof": cm.get("asof"), "rows": rows, "value": cm.get("value"),
            "gap": cm.get("gap"), "cash": cm.get("cash"), "released": cm.get("released"),
            "account_value": cm.get("account_value"),
            "idle": [{"family": x["family"], "value": x["value"], "markets": x["markets"]}
                     for x in (cm.get("idle_families") or [])[:TOP_FAMILIES]]}


def decisions_card(state: dict):
    """The ledger's findings waiting for Jack's word: how many, and the first few (P1 first, newest first)."""
    wait = [r for r in (state or {}).values() if isinstance(r, dict) and r.get("status") == "proposed"]
    wait.sort(key=lambda r: str(r.get("id") or ""), reverse=True)
    wait.sort(key=lambda r: PRIORITY.get(str(r.get("severity") or ""), 9))
    return {"n": len(wait), "p1": sum(1 for r in wait if r.get("severity") == "P1"),
            "top": [{"id": r.get("id"), "p": r.get("severity") or "", "title": str(r.get("title") or "")[:TITLE_CHARS]}
                    for r in wait[:TOP_DECISIONS]]}


def cards(dash_dir: str, rv=None, say=print) -> dict:
    """Both cards, from the cache where what they read has not changed. `rv` is
    imm_review (a test passes its own); `say` takes the one-line reasons.
    imm_review is imported only when a card has to be read again: the cache
    remembers where the snapshots and the ledger are (its ~2 s import would
    otherwise be paid by every 10-minute build)."""
    out = {"capital": None, "decisions": None}
    if not on():
        return out
    path = os.path.join(dash_dir, "cache", CACHE_NAME)
    cache = _load(path)
    paths = dict(cache.get("paths") or {}) if rv is None else {}
    dirty = False
    box = {"rv": rv}

    def review():
        if box["rv"] is None:
            import imm_review                           # noqa: PLC0415
            box["rv"] = imm_review
        return box["rv"]

    try:
        snap_dir = paths.get("snap_dir")
        if not snap_dir or not os.path.isdir(snap_dir):
            snap_dir = paths["snap_dir"] = os.path.dirname(review().BALANCE_CSV)
            dirty = True
        d = newest_snapshot(snap_dir)
        have = cache.get("capital") or {}
        if d and have.get("d") != d:
            t0 = time.time()
            card = capital_card(review().capital_map(d))
            if card:
                cache["capital"] = have = {"d": d, "card": card}
                dirty = True
                say(f"capital card {d}: read in {time.time() - t0:.1f}s")
            else:
                say(f"! capital card {d}: the map did not read; keeping {have.get('d') or 'none'}")
        out["capital"] = have.get("card")
    except Exception as e:                              # noqa: BLE001
        say(f"! no capital card: {type(e).__name__}: {e}")
        out["capital"] = (cache.get("capital") or {}).get("card")

    try:
        led = paths.get("ledger")
        if not led or not os.path.exists(led):
            led = paths["ledger"] = review().ledger_path()
            dirty = True
        st = os.stat(led)
        key = f"{st.st_mtime_ns}:{st.st_size}"
        have = cache.get("decisions") or {}
        if have.get("key") != key:
            cache["decisions"] = have = {"key": key, "card": decisions_card(review().ledger_state())}
            dirty = True
        out["decisions"] = have.get("card")
    except Exception as e:                              # noqa: BLE001
        say(f"! no decisions card: {type(e).__name__}: {e}")
        out["decisions"] = (cache.get("decisions") or {}).get("card")

    if dirty:
        if rv is None:
            cache["paths"] = paths
        try:
            _save(path, cache)
        except OSError as e:
            say(f"! review cards not cached: {e!r}")
    return out
