#!/usr/bin/env python3
"""The light copy of the IMM dashboard, for a phone on a slow link (Jack
2026-12-26: "https://jackdu.tailca3745.ts.net/imm_dashboard.html not working
again", then "Yes" to "have the page open with the summary first, and load the
per-day and per-market detail only when you tap into it").

imm_dashboard.py writes the full page (~30 MB, 6.8 MB gzipped). When a new one
lands, imm_dashboard_serve.py runs this file on it, in a process of its own (the
box is short of RAM, and the server must keep answering). It is not a step of
imm_dashboard.py: the bot has that module loaded and restarts when it changes.
One folder per build:

    DASH_DIR/light/<build>/index.html.gz    the page, with the data its opening
                                            views need (D.lite names the rest)
    DASH_DIR/light/<build>/<part>.json.gz   the detail, one file per part

The parts (the page fetches one when a view needs it):

    d<YYYYMMDD>  one ET day's per-market rows and closing worst cases, with the
                 markets of that day's events the page does not carry
    mk           the page's markets' 30-day and since-inception windows, and
                 the hourly paths (the market drawer, and those two windows)
    cold         every other market and event (those two windows)
    s<n>         one family's per-day rewards and trading by event and market
                 (the last 7 / 30 day columns of an open family)

imm_dashboard_serve.py sends the newest build's page to the tailnet, and the
parts by build, so a page never mixes two builds. The full page stays as it
was: one file that needs no server.

THE CORE is every market of every event with something in a short window, on
the book, or on the bot's list. Whole events, so that an event's row, its open
markets and its totals read the same as on the full page.
"""
import gzip
import json
import os
import re
import shutil
import sys
import time

LIGHT_DIR = "light"
INDEX = "index.html.gz"
OFF_FILE = "LIGHT_OFF"      # in DASH_DIR: no light copy, the tailnet gets the full page again
MAX_LAG_SECS = 25 * 60      # a light copy this much older than the full page is not served (two builds missed)
KEEP_BUILDS = 6             # an hour of builds: a page left open can still fetch its own parts
GZIP_LEVEL = 5              # 2026-12-26: 3.1 s for a build against 4.3 s at 6, and 3% bigger
LONG_WINDOWS = ("30d", "all")
BOOK_KEYS = ("pos", "cur", "sel", "guard", "halt", "fl", "scanm", "wc")
DATA_AT = "const D = "         # the full page holds its model right after this
BUILD_RE = re.compile(r"^\d{9,12}$")


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else 0


def _inc_event(t: str) -> str:
    cut = t.rfind("-")
    return t if cut < 0 else t[:cut]


def _strings(x):
    """Every string value inside x."""
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _strings(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _strings(v)


def split(model: dict):
    """(page model, {part name: part}). The model is not changed; the pieces
    share its objects."""
    markets = model.get("markets") or {}
    events = model.get("events") or {}
    days = model.get("days") or {}
    inc = model.get("inc") or {}
    fams = inc.get("fam") or {}
    # the full page skips an inc row whose market it already has
    inc_m = {t: r for t, r in (inc.get("m") or {}).items() if t not in markets}
    ev_of = {t: m["ev"] for t, m in markets.items()}
    fam_of = {t: m["fam"] for t, m in markets.items()}
    for t in inc_m:
        ev_of[t] = _inc_event(t)
        fam_of[t] = (fams.get(t.split("-")[0]) or ["Other"])[0]
    in_event = {}
    for t, ev in ev_of.items():
        in_event.setdefault(ev, []).append(t)

    core_ev = {ev for ev, e in events.items() if e.get("cred7") or e.get("wc")}
    for t, m in markets.items():
        if m["ev"] not in core_ev and (any(m.get(k) for k in BOOK_KEYS) or
                                       any(k not in LONG_WINDOWS for k in m.get("w") or {})):
            core_ev.add(m["ev"])

    def carry(evs):
        """These events with all their markets, as the page's loader takes them."""
        ts = [t for ev in evs for t in in_event.get(ev, ())]
        return {"markets": {t: markets[t] for t in ts if t in markets},
                "events": {ev: events[ev] for ev in evs if ev in events},
                "inc": {**inc, "m": {t: inc_m[t] for t in ts if t in inc_m}}}

    core = [ev for ev in in_event if ev in core_ev]
    cold = [ev for ev in in_event if ev not in core_ev]
    parts = {}
    page = {k: v for k, v in model.items() if k not in ("markets", "events", "days", "inc", "paths")}
    named = set(_strings(page))

    top = carry(core)
    page["inc"] = top["inc"]
    page["markets"] = {t: {**m, "w": {k: v for k, v in (m.get("w") or {}).items() if k not in LONG_WINDOWS}}
                       for t, m in top["markets"].items()}
    # an event with no market here still counts in the summary (its worst case) or names a family
    page["events"] = {ev: e for ev, e in events.items() if ev in core_ev or ev in named}
    parts["mk"] = {"w": {t: {k: m["w"][k] for k in LONG_WINDOWS if k in m["w"]}
                         for t, m in top["markets"].items()
                         if any(k in (m.get("w") or {}) for k in LONG_WINDOWS)},
                   "paths": model.get("paths")}
    parts["cold"] = carry(cold)

    # the days: the page keeps each one's curves and family totals
    fields = list(model.get("day_fields") or [])
    i_rew = fields.index("rew") if "rew" in fields else None
    i_pnl = fields.index("pnl") if "pnl" in fields else None

    def cell(row, i):
        return _num(row[i]) if i is not None and i < len(row) else 0

    y0 = ((model.get("windows") or {}).get("yesterday") or {}).get("start")
    isos = sorted(days)
    spans = {}                  # family -> {"e": {event: {day index: [rew, pnl]}}, "m": the same by market}
    page["days"] = {}
    for n, iso in enumerate(isos):
        d = days[iso]
        ff, by_ev, evs = {}, {}, {}
        for t, row in (d.get("m") or {}).items():
            if t not in ev_of:
                continue
            r, p, ev, fam = cell(row, i_rew), cell(row, i_pnl), ev_of[t], fam_of[t]
            evs[ev] = 1
            for acc, key in ((ff, fam), (by_ev, ev)):
                a = acc.setdefault(key, [0, 0])
                a[0] += r
                a[1] += p
            if r or p:
                spans.setdefault(fam, {"e": {}, "m": {}})["m"].setdefault(t, {})[n] = [r, p]
        for ev, a in by_ev.items():
            if a[0] or a[1]:
                for fam in {fam_of[t] for t in in_event[ev]}:
                    spans.setdefault(fam, {"e": {}, "m": {}})["e"].setdefault(ev, {})[n] = a
        for ev in d.get("wc") or {}:
            evs[ev] = 1
        page["days"][iso] = {**{k: v for k, v in d.items() if k not in ("m", "wc")}, "ff": ff}
        if y0 is not None and abs(d["s"] - y0) < 2:         # "Yesterday" shows that day's close
            page["days"][iso]["wc"] = d.get("wc") or {}
        parts["d" + iso.replace("-", "")] = {
            "m": d.get("m") or {}, "wc": d.get("wc") or {},
            **carry([ev for ev in evs if ev not in core_ev and ev in in_event])}

    sp_of = {}
    for i, fam in enumerate(sorted(spans)):
        sp_of[fam] = f"s{i}"
        parts[f"s{i}"] = spans[fam]

    on_page = set(page["markets"]) | set(page["inc"]["m"])
    page["lite"] = {
        "build": build_id(model), "parts": sorted(parts), "spans": sp_of,
        # markets the page names (a fill, a halt) without carrying them: ticker -> family
        "tfam": {t: fam_of[t] for t in sorted(named) if t in fam_of and t not in on_page},
        "fams": sorted(set(fam_of.values())),
    }
    return page, parts


def build_id(model: dict) -> str:
    return str(int(model["generated"]))


def builds(dash_dir: str) -> list:
    """The finished builds' ids, oldest first."""
    root = os.path.join(dash_dir, LIGHT_DIR)
    try:
        names = os.listdir(root)
    except OSError:
        return []
    return sorted((n for n in names if BUILD_RE.match(n)), key=int)


def current(dash_dir: str, full_page: str):
    """The build to serve, or None when the full page should go out: switched
    off, never written, or left behind by the full page's builds."""
    if os.path.exists(os.path.join(dash_dir, OFF_FILE)):
        return None
    have = builds(dash_dir)
    if not have:
        return None
    try:
        lag = os.stat(full_page).st_mtime - os.stat(os.path.join(dash_dir, LIGHT_DIR, have[-1], INDEX)).st_mtime
    except OSError:
        return None
    return have[-1] if lag <= MAX_LAG_SECS else None


def open_page(html: str):
    """(model, render) of a full page. `render` puts another model in the same
    page, escaped as imm_dashboard.render does it."""
    at = html.index(DATA_AT) + len(DATA_AT)
    # "<\\!--" is imm_dashboard.render's escape: right in a script, not JSON
    data = html[at:].replace("<\\!--", "<!--")
    model, end = json.JSONDecoder().raw_decode(data)
    head, tail = html[:at], data[end:]
    if "D.lite" not in tail:
        raise ValueError("the full page is from a template that cannot load parts")

    def render(m: dict) -> str:
        blob = json.dumps(m, separators=(",", ":"), default=str)
        return head + blob.replace("</", "<\\/").replace("<!--", "<\\!--") + tail
    return model, render


def write_light(model: dict, dash_dir: str, render) -> dict:
    """Write this build's folder, then drop all but the newest KEEP_BUILDS.
    `render` comes from open_page. The folder gets its name only once it is
    complete, and nothing in it changes after that, so a reader never blocks a
    write or sees half a build."""
    page, parts = split(model)
    root = os.path.join(dash_dir, LIGHT_DIR)
    os.makedirs(root, exist_ok=True)
    for n in os.listdir(root):                      # a build that died half-way
        if n.endswith(".tmp"):
            shutil.rmtree(os.path.join(root, n), ignore_errors=True)
    bid = build_id(model)
    tmp, dst = os.path.join(root, bid + ".tmp"), os.path.join(root, bid)
    os.makedirs(tmp)
    sizes = {}

    def put(name, text):
        data = gzip.compress(text.encode("utf-8"), compresslevel=GZIP_LEVEL, mtime=0)
        with open(os.path.join(tmp, name), "wb") as f:
            f.write(data)
        sizes[name] = len(data)

    put(INDEX, render(page))
    for name, part in parts.items():
        put(name + ".json.gz", json.dumps(part, separators=(",", ":"), default=str))
    if os.path.isdir(dst):                          # the same second twice: keep the newer one
        shutil.rmtree(dst)
    os.replace(tmp, dst)
    for old in builds(dash_dir)[:-KEEP_BUILDS]:
        shutil.rmtree(os.path.join(root, old), ignore_errors=True)
    return {"build": bid, "page": sizes[INDEX], "parts": len(parts), "total": sum(sizes.values()), "sizes": sizes}


def main(argv) -> int:
    """imm_dashboard_light.py PAGE: write PAGE's light copy beside it."""
    import imm_dashboard                            # its fast-cores switch
    from imm_dashboard_serve import read_shared
    t0 = time.time()
    imm_dashboard.fast_cores()
    page = os.path.abspath(argv[0])
    model, render = open_page(read_shared(page).decode("utf-8"))
    r = write_light(model, os.path.dirname(page), render)
    print(f"light copy {r['build']}: page {r['page'] / 1e6:.2f} MB gzip + {r['parts']} parts, "
          f"{r['total'] / 1e6:.1f} MB in all, in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
