#!/usr/bin/env python3
"""The light copy of the IMM dashboard, for a phone on a slow link (Jack
2026-12-26: "https://jackdu.tailca3745.ts.net/imm_dashboard.html not working
again", then "Yes" to "have the page open with the summary first, and load the
per-day and per-market detail only when you tap into it", then "Make it
faster").

imm_dashboard.py writes the full page (~30 MB, 6.8 MB gzipped). When a new one
lands, imm_dashboard_serve.py runs this file on it, in a process of its own (the
box is short of RAM, and the server must keep answering). It is not a step of
imm_dashboard.py: the bot has that module loaded and restarts when it changes.
One folder per build:

    DASH_DIR/light/<build>/index.html.gz    the page, with the data its first
                                            screen needs (D.lite names the rest)
    DASH_DIR/light/<build>/<part>.json.gz   everything else, one file per part
    DASH_DIR/light/app-<hash>.js.gz         the page's program, the same file
                                            build after build, so a phone keeps it

split() takes the detail off the page, and stage() then cuts what is left into
a first screen and the BG parts, which the page loads by itself, in this order:

    base         the markets on the page, their events, and today's window
    wy w24 w7 wm the other windows' rows: yesterday, 24 hours, 7 days, and the
                 Movers' short ones
    fills        the fills, the fills-by-minute chart and the days' family curves
    cash         the Cash section
    more         Events, Dark markets and Opportunities

A section that reads something new needs it in one of these parts and in the
template's NEEDS, or it draws before its data is in.

The detail (the page fetches a part when a view needs it):

    d<YYYYMMDD>  one ET day's per-market rows, curves and closing worst cases,
                 with the markets of that day's events the page does not carry
    mk           the page's markets' 30-day and since-inception windows, and
                 the hourly paths (the market drawer, and those two windows)
    cold         every other market and event (those two windows)
    s<n>         one family's per-day rewards and trading by event and market
                 (the last 7 / 30 day columns of an open family)

One thing the full page does not carry is worked out here: the bot's share of
Kalshi's incentive programs per day (imm_share_days.py), which travels in base.

imm_dashboard_serve.py sends the newest build's page to the tailnet, and the
parts by build, so a page never mixes two builds. The full page stays as it
was: one file that needs no server.

THE CORE is every market of every event with something in a short window, on
the book, or on the bot's list. Whole events, so that an event's row, its open
markets and its totals read the same as on the full page.
"""
import gzip
import hashlib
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
KEEP_BUILDS = 12            # two hours of builds (6 until 2026-12-28): a page left open can still fetch its own parts
KEEP_APPS = 3               # the page's program, now and before the last two changes to it
GZIP_LEVEL = 5              # 2026-12-26: 3.1 s for a build against 4.3 s at 6, and 3% bigger
GZIP_FIRST = 9              # the first screen and the parts every open loads
LONG_WINDOWS = ("30d", "all")
WIN_PART = {"yesterday": "wy", "24h": "w24", "7d": "w7", "h3": "wm", "h1": "wm", "m30": "wm", "m15": "wm"}
EVENT_KEYS = ("ser", "fam", "grp")          # a market's own only where they differ from its event's
BG = ("base", "wy", "w24", "w7", "wm", "fills", "cash", "more")
# the page's top-level data by the part that brings it; a key not here stays on the first screen
TOP = {"base": ("changes", "fcurves", "realize", "struct_cover", "shares"), "fills": ("fday",), "cash": ("cash",),
       "more": ("evq", "dark", "opp", "sizes")}
# the summary's sums over the window's rows, as the template's addM makes them
SUMS = ("rew", "pnl", "net", "real", "du", "fills", "cts", "usd", "mk", "mk_n", "mk_cts", "fe", "fe_cts", "mt", "mt_cts", "rest")
BOOK_KEYS = ("pos", "cur", "sel", "guard", "halt", "fl", "scanm", "wc")
DATA_AT = "const D = "         # the full page holds its model right after this
BUILD_RE = re.compile(r"^\d{9,12}$")
APP_RE = re.compile(r"^app-[0-9a-f]{12}\.js\.gz$")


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


def pack(rows) -> dict:
    """Rows of dicts (or None) by column: {"n": rows, "at": which are there,
    "k": {field: [which of those have it, their values]}}. "Which" is 0 for all
    of them, else each one's distance from the one before. Nothing is lost: a
    null is a value, a field a row lacks is not in its column. The template's
    unpack() puts it back."""
    def gaps(ix, n):
        return 0 if len(ix) == n else [b - a for a, b in zip([0] + ix, ix)]

    there = [i for i, r in enumerate(rows) if r is not None]
    cols = {}
    for j, i in enumerate(there):
        for k, v in rows[i].items():
            c = cols.setdefault(k, ([], []))
            c[0].append(j)
            c[1].append(v)
    return {"n": len(rows), "at": gaps(there, len(rows)),
            "k": {k: [gaps(ix, len(there)), vals] for k, (ix, vals) in cols.items()}}


_ANY = object()             # equal to nothing in a page's data


def _truthy(v) -> bool:
    """As the page's own tests read it: an empty list or object counts."""
    return isinstance(v, (list, dict)) or bool(v)


def totals(markets: dict, win: str) -> dict:
    """The summary's figures for a window, the same sums the template's
    aggregate() makes once the markets are in."""
    t = {k: 0 for k in SUMS + ("q2", "q1", "qev", "held", "restNow", "u", "risk", "npos")}
    quoting = set()
    for m in markets.values():
        w = (m.get("w") or {}).get(win) or {}
        for k in SUMS:
            t[k] += _num(w.get(k))
        c = m.get("cur") or {}
        if c.get("q") in (1, 2):
            t["q%d" % c["q"]] += 1
            quoting.add(m["ev"])
        t["restNow"] += _num(c.get("usd"))
        if m.get("sel") and not c.get("q") and (_truthy(m.get("guard")) or _truthy(m.get("halt"))):
            t["held"] += 1
        if m.get("pos"):
            t["u"] += _num(m.get("u"))
            t["risk"] += _num(m.get("risk"))
            t["npos"] += 1
    t["qev"] = len(quoting)
    return {k: round(v, 6) for k, v in t.items()}


def biggest(markets: dict, win: str):
    """[market, trading P&L] of the window's biggest move, or None."""
    out = None
    for t, m in markets.items():
        w = (m.get("w") or {}).get(win)
        if w is not None and (out is None or abs(_num(w.get("pnl"))) > abs(out[1])):
            out = [t, _num(w.get("pnl"))]
    return out


def _first_opp(opp: dict) -> dict:
    """What the alerts line and the Opportunities badge read of it."""
    def rows(rs, keep, *keys):
        return [{k: r[k] for k in keys if k in r} for r in rs or [] if r.get(keep)]
    return {"new_groups": {"72": rows((opp.get("new_groups") or {}).get("72"), "flag", "ser", "g_est", "left", "flag", "routine")},
            "unquoted": {"rows": rows((opp.get("unquoted") or {}).get("rows"), "promising", "series", "x1", "promising")},
            "errors": opp.get("errors")}


def stage(page: dict, parts: dict):
    """split()'s page cut into (first screen, {part name: part} with the BG ones)."""
    markets, events, lite = page["markets"], page["events"], page["lite"]
    first = {k: v for k, v in page.items() if k not in ("markets", "events", "inc", "fills", "days", "curves", "lite")}
    bg = {n: {} for n in BG}
    for n, keys in TOP.items():
        bg[n]["top"] = {k: first.pop(k) for k in keys if k in first}
    if isinstance(page.get("opp"), dict):
        first["opp"] = _first_opp(page["opp"])

    in_event = {}
    for t, m in markets.items():
        in_event.setdefault(m["ev"], []).append(t)
    evs = list(in_event) + [ev for ev in events if ev not in in_event]
    rows = [markets[t] for ts in in_event.values() for t in ts]     # the order every part lists them in

    def slim(m):
        """A market's own fields: not its event's, nor what other lists hold."""
        e = events.get(m["ev"]) or {}
        return {k: v for k, v in m.items() if k not in ("t", "ev", "w", "cur") and not (k in EVENT_KEYS and e.get(k) == v)}

    bg["base"].update({
        "ev": evs, "n": [len(ts) for ts in in_event.values()],
        "t": [t[len(ev):] if t.startswith(ev) and t[len(ev):][:1] != "=" else "=" + t for ev, ts in in_event.items() for t in ts],
        "m": pack([{**slim(m), "p7": ((m.get("w") or {}).get("7d") or {}).get("pnl")} for m in rows]),
        "cur": pack([m.get("cur") or None for m in rows]),
        # an event's id is in "ev", and its markets are sent only when the list is not just the rows above
        "e": pack([{k: v for k, v in events[ev].items() if v != {"ev": ev, "mkts": in_event.get(ev, [])}.get(k, _ANY)}
                   if ev in events else None for ev in evs]),
        "inc": page["inc"], "lite": {k: lite[k] for k in ("tfam", "fams", "spans")}})
    wins = []
    for m in rows:
        wins += [k for k in m.get("w") or {} if k not in wins]
    for k in wins:
        bg[WIN_PART.get(k, "base")].setdefault("win", {})[k] = pack([(m.get("w") or {}).get(k) for m in rows])
    bg["fills"]["fills"] = pack(page.get("fills") or [])

    first["days"] = {}
    parts = dict(parts)
    for iso, d in page["days"].items():
        first["days"][iso] = {k: v for k, v in d.items() if k not in ("c", "fc", "ff", "wc")}
        bg["base"].setdefault("days", {})[iso] = {"ff": d["ff"]}
        if "wc" in d:
            bg["wy"].setdefault("days", {})[iso] = {"wc": d["wc"]}
        if "fc" in d:
            bg["fills"].setdefault("days", {})[iso] = {"fc": d["fc"]}
        n = "d" + iso.replace("-", "")
        parts[n] = {**parts[n], **{k: d[k] for k in ("c", "fc") if k in d}}
    curves = page.get("curves") or {}
    first["curves"] = {k: v for k, v in curves.items() if k not in LONG_WINDOWS}
    parts["mk"] = {**parts["mk"], "curves": {k: v for k, v in curves.items() if k in LONG_WINDOWS}}

    parts.update(bg)
    shown = [k for k in page.get("windows") or {} if k not in LONG_WINDOWS]
    first["lite"] = {
        "build": lite["build"], "parts": sorted(parts), "bg": list(BG), "tfam": {}, "fams": [], "spans": {},
        "win": {k: [WIN_PART[k]] for k in shown if k in WIN_PART},
        "tot": {k: totals(markets, k) for k in shown}, "big": {k: biggest(markets, k) for k in shown},
        "wc": sum(_num(e["wc"][0]) for e in events.values() if e.get("wc")),
    }
    return first, parts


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


class Shell:
    """A full page without its data: the HTML and program around it."""

    def __init__(self, head: str, tail: str):
        self.head, self.tail = head, tail
        code, self.after = tail.rsplit("</script>", 1)
        # a page cut off on the way has no data in it: try again
        self.app = ('"use strict";\nif (typeof D === "undefined") { setTimeout(() => location.reload(), 3000); '
                    'throw new Error("the page came in half"); }\n' + code.lstrip(";"))
        self.app_id = hashlib.sha256(self.app.encode("utf-8")).hexdigest()[:12]

    @staticmethod
    def _data(m: dict) -> str:
        """Escaped as imm_dashboard.render does it."""
        blob = json.dumps(m, separators=(",", ":"), default=str)
        return blob.replace("</", "<\\/").replace("<!--", "<\\!--")

    def full(self, m: dict) -> str:
        return self.head + self._data(m) + self.tail

    def light(self, m: dict) -> str:
        """The page with its program by address, asked for before anything else
        and again if it does not come."""
        src = f"/imm_dashboard/app-{self.app_id}.js"
        tag = (f'<script>function appAgain() {{ setTimeout(() => {{ const s = document.createElement("script"); s.src = "{src}"; '
               f's.onerror = appAgain; document.head.appendChild(s); }}, 3000); }}</script>\n'
               f'<script defer src="{src}" onerror="appAgain()"></script>\n')
        at = self.head.index("<style>")
        return self.head[:at] + tag + self.head[at:] + self._data(m) + ";\n</script>" + self.after


def open_page(html: str):
    """(model, Shell) of a full page."""
    at = html.index(DATA_AT) + len(DATA_AT)
    # "<\\!--" is imm_dashboard.render's escape: right in a script, not JSON
    data = html[at:].replace("<\\!--", "<!--")
    model, end = json.JSONDecoder().raw_decode(data)
    head, tail = html[:at], data[end:]
    if "LITE.tot" not in tail:
        raise ValueError("the full page is from a template that cannot load parts")
    return model, Shell(head, tail)


def write_app(root: str, shell: Shell) -> None:
    """The page's program, once per version; the oldest go."""
    path = os.path.join(root, f"app-{shell.app_id}.js.gz")
    if os.path.exists(path):
        os.utime(path)
    else:
        with open(path + ".tmp", "wb") as f:
            f.write(gzip.compress(shell.app.encode("utf-8"), compresslevel=GZIP_FIRST, mtime=0))
        os.replace(path + ".tmp", path)
    apps = [os.path.join(root, n) for n in os.listdir(root) if APP_RE.match(n)]
    for old in sorted(apps, key=os.path.getmtime)[:-KEEP_APPS]:
        os.remove(old)


def write_light(model: dict, dash_dir: str, shell: Shell) -> dict:
    """Write this build's folder, then drop all but the newest KEEP_BUILDS.
    `shell` comes from open_page. The folder gets its name only once it is
    complete, and nothing in it changes after that, so a reader never blocks a
    write or sees half a build."""
    page, parts = stage(*split(model))
    root = os.path.join(dash_dir, LIGHT_DIR)
    os.makedirs(root, exist_ok=True)
    for n in os.listdir(root):                      # a build that died half-way
        if n.endswith(".tmp"):
            shutil.rmtree(os.path.join(root, n), ignore_errors=True)
    write_app(root, shell)
    bid = build_id(model)
    tmp, dst = os.path.join(root, bid + ".tmp"), os.path.join(root, bid)
    os.makedirs(tmp)
    sizes = {}

    def put(name, text, level=GZIP_LEVEL):
        data = gzip.compress(text.encode("utf-8"), compresslevel=level, mtime=0)
        with open(os.path.join(tmp, name), "wb") as f:
            f.write(data)
        sizes[name] = len(data)

    put(INDEX, shell.light(page), GZIP_FIRST)
    for name, part in parts.items():
        put(name + ".json.gz", json.dumps(part, separators=(",", ":"), default=str), GZIP_FIRST if name in BG else GZIP_LEVEL)
    if os.path.isdir(dst):                          # the same second twice: keep the newer one
        shutil.rmtree(dst)
    os.replace(tmp, dst)
    for old in builds(dash_dir)[:-KEEP_BUILDS]:
        shutil.rmtree(os.path.join(root, old), ignore_errors=True)
    return {"build": bid, "page": sizes[INDEX], "bg": sum(sizes[n + ".json.gz"] for n in BG), "parts": len(parts),
            "total": sum(sizes.values()), "sizes": sizes}


def main(argv) -> int:
    """imm_dashboard_light.py PAGE: write PAGE's light copy beside it."""
    import imm_dashboard                            # its fast-cores switch
    import imm_share_days
    from imm_dashboard_serve import read_shared
    t0 = time.time()
    imm_dashboard.fast_cores()
    page = os.path.abspath(argv[0])
    shares = None
    try:                                            # before the page is in memory: the program list is 90 MB
        shares = imm_share_days.share_days(os.path.dirname(page))
    except Exception as e:                          # the page says so; the rest of it goes out
        print(f"! no share of Kalshi's programs: {type(e).__name__}: {e}")
    cards = None
    try:                                            # the review's capital map and open decisions (imm_dash_cards)
        import imm_dash_cards
        cards = imm_dash_cards.cards(os.path.dirname(page))
    except Exception as e:                          # the page goes out without them
        print(f"! no review cards: {type(e).__name__}: {e}")
    try:                                            # the scoreboard: paid, tax, firm, limits, sections opened
        import imm_dash_cards
        board = imm_dash_cards.scoreboard(os.path.dirname(page))
        if board:
            cards = dict(cards or {}, **board)
    except Exception as e:
        print(f"! no scoreboard: {type(e).__name__}: {e}")
    model, shell = open_page(read_shared(page).decode("utf-8"))
    model["shares"] = shares
    model["cards"] = cards
    r = write_light(model, os.path.dirname(page), shell)
    print(f"light copy {r['build']}: first screen {r['page'] / 1e3:.0f} KB gzip, {r['bg'] / 1e3:.0f} KB after it, "
          f"{r['parts']} parts, {r['total'] / 1e6:.1f} MB in all, in {time.time() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
