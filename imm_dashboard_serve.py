#!/usr/bin/env python3
"""Serve the IMM dashboard page to this box's tailnet (Jack 2026-11-28: "set
up the Tailscale route").

It listens on 127.0.0.1 only. `tailscale serve` (HTTPS on the box's
<name>.<tailnet>.ts.net address) is the one door in, so the page reaches
Jack's signed-in Tailscale devices and nothing else: no Funnel, no open port.

Only the pages in PAGES and the light copy's own files are served, never the
folder, so cash_samples, logs and caches stay on the box.

THE LIGHT COPY (Jack 2026-12-26, "Yes" to "have the page open with the summary
first, and load the per-day and per-market detail only when you tap into it").
Each new full page is handed to imm_dashboard_light.py in a process of its own.
/imm_dashboard.html is the newest build's first screen (~0.05 MB gzipped against
6.8 MB for the full page), /imm_dashboard/app-<hash>.js is its program, which a
browser keeps until the template changes, and /imm_dashboard/<build>/<part>.json
is the rest, a piece at a time. Without a fresh light copy the full page goes
out at that address, as before. /imm_dashboard_full.html is always the full page.

Each open of the page reports once how long it took on that device, in ms from
the tap (/imm_dashboard/seen): `got` the page came in, `first` its first screen
was drawn, `fam` the family table, `all` everything (0 = the reader left before
that, at `now`), `fail` pieces that had to be asked for again, `left` pieces
never got, `off` first-screen sums the full data did not confirm (always 0
unless the two programs disagree). It is a line in serve.log, nothing else.

The full page is ~28 MB (99.8% embedded data). The "KL imm dashboard" task writes
it every ~10 min through tmp + os.replace, with no retry. On Windows, a
reader holding the target open makes that replace fail, so this server holds
it as briefly as it can (and imm_dashboard.py retries the swap): a request
stats the file (no handle). Only when the mtime or size changed does it read
the bytes (the file is held ~50 ms), close it, and
gzip once to ~6 MB in memory (level 1: 1.4 s against 3.3 s for level 6's
4.8 MB, and the task runs below normal priority on a CPU the build pins at
100%, where level 6 took 20 s). A background thread does that within WARM_SECS
of each new build landing, well clear of the next swap, so no viewer waits on
it. Every request is answered from that copy, with an ETag, so the page's own
10-minute reload is a 304 when no new build has landed.

Since 2026-12-28 (Jack: "Do all"):
  * /imm_dashboard/live.json is the page's one-line strip between builds: the
    newest build's id (the page reloads itself when it is not the one it
    shows, so a tab the phone brings back never sits on old numbers) and a
    few fields of the bot's own status file, re-read at most every
    LIVE_TTL seconds. No Kalshi read; nothing is logged for it;
  * /imm_dashboard/open?s=<section> logs "open <who> <section>": which
    sections get read, so a section is cut on evidence. No figure is in it.

Since 2026-12-29 (Jack: "Build an IMM dashboard for Polymarket ... have it on
Tailscale too"): /pm_dashboard.html is the Polymarket bot's page (pm_dashboard.py,
task "KL polymarket dashboard") and /pm_dashboard/live.json its strip. A fault in
either is that page's alone: the Kalshi page does not wait on it.

    pythonw imm_dashboard_serve.py [--port 8790] [--dir DASH_DIR] [--log PATH]
"""
import argparse
import gzip
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from email.utils import formatdate

import imm_dash_cards
import imm_dashboard_light as light

HERE = os.path.dirname(os.path.abspath(__file__))
DASH_DIR = os.path.join(HERE, "run-logs", "incentive-mm", "dashboard")
LOG = os.path.join(DASH_DIR, "serve.log")
PORT = 8790
PAGES = {"/imm_dashboard.html": "imm_dashboard.html",          # the light copy when there is a fresh one
         "/imm_dashboard_full.html": "imm_dashboard.html"}
DEFAULT = "/imm_dashboard.html"
PM_ROUTE = "/pm_dashboard.html"
PM_LIVE = "/pm_dashboard/live.json"
PM_PAGE = os.path.join(HERE, "run-logs", "polymarket-imm", "fair-test", "dashboard", "pm_dashboard.html")
PART_RE = re.compile(r"^/imm_dashboard/(\d{9,12})/([a-z0-9]{1,12})\.json$")
APP_RE = re.compile(r"^/imm_dashboard/(app-[0-9a-f]{12}\.js)$")
SEEN = "/imm_dashboard/seen"
SEEN_RE = re.compile(r"(build|got|first|fam|ready|all|now|fail|off|left|fold)=(\d{1,12})")
OPEN = "/imm_dashboard/open"
OPEN_RE = re.compile(r"s=([a-z]{2,12})")
LIVE = "/imm_dashboard/live.json"
LIVE_RISK_TAIL = 100_000             # bytes of the risk daemon's log read for the strip (a line is 4-20 KB)
LIVE_TTL = 5.0                      # seconds one read of the bot's status file answers for
STATUS_FILE = "status_incentive_mm.json"        # in the bot's status folder, the one above DASH_DIR
QUOTED_RE = re.compile(r"(\d+)/(\d+) mkts quoted .*?est \$([0-9.,]+)/day")
READ_TRIES = 5
GZIP_LEVEL = 1
WARM_SECS = 20
LIGHT_TIMEOUT = 240
LOG_MAX = 5_000_000

_log_path = None
_log_lock = threading.Lock()


def log(msg: str) -> None:
    line = f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%SZ} {msg}\n"
    if not _log_path:
        sys.stderr.write(line)
        return
    with _log_lock:
        try:
            if os.path.exists(_log_path) and os.path.getsize(_log_path) > LOG_MAX:
                os.replace(_log_path, _log_path + ".1")
            with open(_log_path, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass


def _epoch(iso) -> float:
    try:
        return datetime.strptime(str(iso), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return 0.0


def live_state(dash_dir: str, full_page: str, now: float = None) -> dict:
    """What the page's strip shows between builds: the build to be on, and the
    bot's own latest cycle (its status file, written at each cycle's end).
    `pnl` is the bot's own day (it rolls at 05:00 CT), not the page's window."""
    now = time.time() if now is None else now
    status_dir = os.path.dirname(os.path.abspath(dash_dir))
    out = {"now": round(now), "build": light.current(dash_dir, full_page) or ""}
    try:
        with open(os.path.join(status_dir, STATUS_FILE), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        return out
    if not isinstance(st, dict):
        return out
    m = QUOTED_RE.search(str(st.get("markets_line") or ""))
    out.update({
        "at": round(_epoch(st.get("updated_at"))), "mode": str(st.get("mode") or "")[:12],
        "quoted": int(m.group(1)) if m else None, "of": int(m.group(2)) if m else None,
        "est": float(m.group(3).replace(",", "")) if m else None,
        "pnl": st.get("pnl_today") if isinstance(st.get("pnl_today"), (int, float)) else None,
        "halted": st.get("halted_until") if isinstance(st.get("halted_until"), (int, float)) else 0,
        "errors": st.get("errors_today") if isinstance(st.get("errors_today"), int) else None,
        "low_risk": bool((st.get("low_risk") or {}).get("on")) if isinstance(st.get("low_risk"), dict) else False,
        "halt_file": os.path.exists(os.path.join(status_dir, "HALT"))})
    acct = live_account(status_dir, now)
    if acct:
        out["acct"] = acct
    return out


def live_account(status_dir: str, now: float):
    """The account between builds (Jack 2026-12-28: "1-5", to "the strip has no
    account figure"): the risk daemon's newest logged reading (a line every 5
    minutes, so "at" goes with it) -- cash + positions at Kalshi's last trade on the main account, its
    change since the 5am CT roll (deposits and withdrawals netted), and the
    resting orders as a multiple of it. None with no reading under 30 minutes
    old; never an error to the page."""
    try:
        lim = imm_dash_cards.limits_card(os.path.join(os.path.dirname(status_dir), imm_dash_cards.RISK_DIR), now,
                                         tail=LIVE_RISK_TAIL)
    except Exception:  # noqa: BLE001 -- the strip without the account, never a failed strip
        return None
    a, r = (lim or {}).get("account"), (lim or {}).get("resting") or {}
    if not a:
        return None
    return {"at": lim["ts"], "usd": a["usd"], "chg": a.get("chg"), "x": r.get("value"), "warn": r.get("warn")}


class Live:
    """live_state as bytes, one read every LIVE_TTL seconds however many ask."""

    def __init__(self, dash_dir: str, full_page: str):
        self.dash_dir, self.full_page = dash_dir, full_page
        self.lock = threading.Lock()
        self.at, self.body = 0.0, b"{}"

    def get(self) -> bytes:
        with self.lock:
            if time.time() - self.at >= LIVE_TTL:
                self.body = json.dumps(self.state(), separators=(",", ":")).encode("utf-8")
                self.at = time.time()
            return self.body

    def state(self) -> dict:
        return live_state(self.dash_dir, self.full_page)


class PmLive(Live):
    """The Polymarket page's strip, from the bot's own status file."""

    def state(self) -> dict:
        try:
            import pm_dashboard                  # here, so a fault in it never stops the Kalshi page
            return pm_dashboard.live_strip(os.path.dirname(self.dash_dir))
        except Exception as e:  # noqa: BLE001
            log(f"! {PM_LIVE}: {e!r}")
            return {}


def read_shared(path: str) -> bytes:
    """All of path's bytes, with the file held for the read alone (~50 ms for
    the 28 MB page): no parse, no gzip and no socket write while it is open.
    Windows refuses os.replace onto a file any reader holds, whatever share
    flags the reader passed, so the short read is the protection (and
    imm_dashboard.py retries its final swap)."""
    with open(path, "rb") as f:
        return f.read()


class Page:
    """One served file, gzipped in memory and re-read only when it changes."""

    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        self.key = None
        self.gz = None
        self.etag = None
        self.mtime = 0.0

    def get(self) -> "Page":
        st = os.stat(self.path)                 # no handle: never blocks the writer's swap
        key = (st.st_mtime_ns, st.st_size)
        with self.lock:
            if key == self.key and self.gz is not None:
                return self
            t0 = time.time()
            raw = None
            for attempt in range(READ_TRIES):
                try:
                    raw = read_shared(self.path)
                    break
                except FileNotFoundError:
                    if attempt == READ_TRIES - 1:
                        raise
                    time.sleep(0.2)             # inside the writer's swap
                except OSError:
                    if attempt == READ_TRIES - 1:
                        if self.gz is not None:
                            log(f"! read failed, serving the previous build: {self.path}")
                            return self
                        raise
                    time.sleep(0.2)
            # If a new build landed between the stat and the read, the bytes are
            # the newer file under the older key: the next request's stat differs
            # and re-reads, so nothing stale is ever pinned.
            self.gz = gzip.compress(raw, compresslevel=GZIP_LEVEL, mtime=0)
            self.key = key
            self.mtime = st.st_mtime
            self.etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
            log(f"cached {os.path.basename(self.path)}: {len(raw) / 1e6:.1f} MB -> "
                f"{len(self.gz) / 1e6:.1f} MB gzip in {time.time() - t0:.1f}s")
            del raw
            return self


class Built:
    """A file the builder gzipped and will never change: read, not packed."""

    def __init__(self, path: str):
        st = os.stat(path)
        self.gz = read_shared(path)
        self.mtime = st.st_mtime
        self.etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'


class Front:
    """The page at the plain address: the newest light copy, or the full page
    when there is none to trust."""

    def __init__(self, dash_dir: str, full: Page):
        self.dash_dir, self.full, self.path = dash_dir, full, full.path
        self.built = (None, None)

    def get(self):
        bid = light.current(self.dash_dir, self.full.path)
        if bid:
            have, page = self.built
            if have == bid:
                return page
            try:
                page = Built(os.path.join(self.dash_dir, light.LIGHT_DIR, bid, light.INDEX))
            except OSError as e:
                log(f"! light copy {bid}: {e!r}; serving the full page")
            else:
                self.built = (bid, page)
                return page
        return self.full.get()


def make_handler(pages: dict, dash_dir: str = DASH_DIR):
    strips = {LIVE: Live(dash_dir, pages[DEFAULT].path)}
    if PM_ROUTE in pages:
        strips[PM_LIVE] = PmLive(os.path.dirname(pages[PM_ROUTE].path), pages[PM_ROUTE].path)

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "imm-dash"
        sys_version = ""
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            self._serve(True)

        def do_HEAD(self):
            self._serve(False)

        def _plain(self, code: int, text: str, body: bool = True, extra=None):
            data = (text + "\n").encode("utf-8")
            self.send_response(code)
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if body:
                self.wfile.write(data)

        def _common(self, p, cache: str = "no-cache"):
            self.send_header("ETag", p.etag)
            self.send_header("Last-Modified", formatdate(p.mtime, usegmt=True))
            self.send_header("Cache-Control", cache)
            self.send_header("Vary", "Accept-Encoding")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Robots-Tag", "noindex, nofollow")

        def _serve(self, body: bool):
            path = self.path.split("?", 1)[0].split("#", 1)[0]
            if path in ("", "/"):
                self._plain(302, "see " + DEFAULT, body, {"Location": DEFAULT})
                return
            if path in strips:
                data = strips[path].get()
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                if body:
                    self.wfile.write(data)
                return
            if path == OPEN:
                m = OPEN_RE.fullmatch(self.path.partition("?")[2])
                if m:
                    log(f"open {self._who()} {m.group(1)}")
                self.send_response(204)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            m = PART_RE.match(path)
            if m:
                try:                              # a build's parts never change
                    p = Built(os.path.join(dash_dir, light.LIGHT_DIR, m.group(1), m.group(2) + ".json.gz"))
                except OSError:
                    self._plain(404, "not found", body)
                    return
                self._send(path, p, "application/json; charset=utf-8", body, "private, max-age=3600, immutable")
                return
            m = APP_RE.match(path)
            if m:
                try:                              # named by its content: a browser may keep it
                    p = Built(os.path.join(dash_dir, light.LIGHT_DIR, m.group(1) + ".gz"))
                except OSError:
                    self._plain(404, "not found", body)
                    return
                self._send(path, p, "text/javascript; charset=utf-8", body, "private, max-age=31536000, immutable")
                return
            if path == SEEN:
                got = [q for q in self.path.partition("?")[2].split("&") if SEEN_RE.fullmatch(q)]
                log(f"seen {self._who()} {' '.join(got[:11])}")
                self.send_response(204)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            page = pages.get(path)
            if page is None:
                self._plain(404, "not found", body)
                return
            try:
                p = page.get()
            except FileNotFoundError:
                self._plain(503, "the dashboard has not been built yet", body)
                return
            except OSError as e:
                log(f"! {path}: {e!r}")
                self._plain(503, "the page could not be read; try again in a minute", body)
                return
            self._send(path, p, "text/html; charset=utf-8", body)

        def _who(self) -> str:
            return self.headers.get("Tailscale-User-Login") or self.client_address[0]

        def _send(self, path: str, p, ctype: str, body: bool, cache: str = "no-cache"):
            who = self._who()
            if self.headers.get("If-None-Match") == p.etag:
                self.send_response(304)
                self._common(p, cache)
                self.end_headers()
                log(f"304 {self.command} {path} {who}")
                return
            gz_ok = "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
            data = p.gz if gz_ok else gzip.decompress(p.gz)
            self.send_response(200)
            self._common(p, cache)
            self.send_header("Content-Type", ctype)
            if gz_ok:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if body:
                self.wfile.write(data)
            log(f"200 {self.command} {path} {who} {len(data) / 1e6:.2f} MB{'' if gz_ok else ' (uncompressed)'}")

        def log_message(self, fmt, *args):     # the default access log goes to stderr
            pass

    return Handler


def make_server(dash_dir: str, port: int, host: str = "127.0.0.1", pm_page: str = PM_PAGE):
    full = {name: Page(os.path.join(dash_dir, name)) for name in PAGES.values()}
    pages = {route: full[name] for route, name in PAGES.items()}
    pages[DEFAULT] = Front(dash_dir, pages[DEFAULT])
    pages[PM_ROUTE] = Page(pm_page)
    srv = http.server.ThreadingHTTPServer((host, port), make_handler(pages, dash_dir))
    srv.daemon_threads = True
    srv.pages = pages
    return srv


class Maker:
    """Writes the light copy of each new full page, once per page."""

    def __init__(self, dash_dir: str, full: str):
        self.dash_dir, self.full, self.tried = dash_dir, full, None

    def due(self) -> bool:
        if os.path.exists(os.path.join(self.dash_dir, light.OFF_FILE)):
            return False
        st = os.stat(self.full)
        if st.st_mtime_ns == self.tried:
            return False
        self.tried = st.st_mtime_ns
        have = light.builds(self.dash_dir)
        return not have or os.stat(os.path.join(self.dash_dir, light.LIGHT_DIR, have[-1],
                                                light.INDEX)).st_mtime < st.st_mtime

    def run(self) -> None:
        if not self.due():
            return
        r = subprocess.run([sys.executable, os.path.join(HERE, "imm_dashboard_light.py"), self.full],
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=LIGHT_TIMEOUT, encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) |
                           getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        out = r.stdout.strip()
        log(out if r.returncode == 0 else f"! no light copy of this build (rc {r.returncode}): {out[-600:]}")


def start_warm(pages: dict, every: float = WARM_SECS, maker: Maker = None) -> threading.Thread:
    """Have the page at the plain address ready soon after a new build lands,
    so no request waits. The full page is gzipped only when that address needs
    it or someone opens it."""
    def loop():
        while True:
            if maker:
                try:
                    maker.run()
                except FileNotFoundError:
                    pass
                except Exception as e:
                    log(f"! light copy: {e!r}")
            for p in [pages[DEFAULT]]:
                try:
                    p.get()
                except FileNotFoundError:
                    pass
                except Exception as e:
                    log(f"! warm {os.path.basename(p.path)}: {e!r}")
            time.sleep(every)
    t = threading.Thread(target=loop, name="warm", daemon=True)
    t.start()
    return t


def main() -> int:
    global _log_path
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--dir", default=DASH_DIR)
    ap.add_argument("--log", default=LOG)
    a = ap.parse_args()
    _log_path = a.log
    try:
        srv = make_server(a.dir, a.port)
    except OSError as e:
        log(f"! cannot listen on 127.0.0.1:{a.port}: {e!r} (another copy running?)")
        return 1
    log(f"serving {a.dir} {sorted(srv.pages)} on http://127.0.0.1:{a.port}/ (pid {os.getpid()})")
    start_warm(srv.pages, maker=Maker(a.dir, srv.pages[DEFAULT].path))
    try:
        srv.serve_forever()
    finally:
        log("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
