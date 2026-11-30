#!/usr/bin/env python3
"""Serve the IMM dashboard page to this box's tailnet (Jack 2026-11-28: "set
up the Tailscale route").

It listens on 127.0.0.1 only. `tailscale serve` (HTTPS on the box's
<name>.<tailnet>.ts.net address) is the one door in, so the page reaches
Jack's signed-in Tailscale devices and nothing else: no Funnel, no open port.

Only the pages in PAGES are served, never the folder, so cash_samples, logs
and caches stay on the box.

The page is ~28 MB (99.8% embedded data). The "KL imm dashboard" task writes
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

    pythonw imm_dashboard_serve.py [--port 8790] [--dir DASH_DIR] [--log PATH]
"""
import argparse
import gzip
import http.server
import os
import sys
import threading
import time
from datetime import datetime, timezone
from email.utils import formatdate

HERE = os.path.dirname(os.path.abspath(__file__))
DASH_DIR = os.path.join(HERE, "run-logs", "incentive-mm", "dashboard")
LOG = os.path.join(DASH_DIR, "serve.log")
PORT = 8790
PAGES = {"/imm_dashboard.html": "imm_dashboard.html"}
DEFAULT = "/imm_dashboard.html"
READ_TRIES = 5
GZIP_LEVEL = 1
WARM_SECS = 20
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


def make_handler(pages: dict):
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

        def _common(self, p: Page):
            self.send_header("ETag", p.etag)
            self.send_header("Last-Modified", formatdate(p.mtime, usegmt=True))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Vary", "Accept-Encoding")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Robots-Tag", "noindex, nofollow")

        def _serve(self, body: bool):
            path = self.path.split("?", 1)[0].split("#", 1)[0]
            if path in ("", "/"):
                self._plain(302, "see " + DEFAULT, body, {"Location": DEFAULT})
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
            who = self.headers.get("Tailscale-User-Login") or self.client_address[0]
            if self.headers.get("If-None-Match") == p.etag:
                self.send_response(304)
                self._common(p)
                self.end_headers()
                log(f"304 {self.command} {path} {who}")
                return
            gz_ok = "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
            data = p.gz if gz_ok else gzip.decompress(p.gz)
            self.send_response(200)
            self._common(p)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            if gz_ok:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if body:
                self.wfile.write(data)
            log(f"200 {self.command} {path} {who} {len(data) / 1e6:.1f} MB{'' if gz_ok else ' (uncompressed)'}")

        def log_message(self, fmt, *args):     # the default access log goes to stderr
            pass

    return Handler


def make_server(dash_dir: str, port: int, host: str = "127.0.0.1"):
    pages = {route: Page(os.path.join(dash_dir, name)) for route, name in PAGES.items()}
    srv = http.server.ThreadingHTTPServer((host, port), make_handler(pages))
    srv.daemon_threads = True
    srv.pages = pages
    return srv


def start_warm(pages: dict, every: float = WARM_SECS) -> threading.Thread:
    """Re-gzip each page soon after a new build lands, so no request waits."""
    def loop():
        while True:
            for p in pages.values():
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
    log(f"serving {a.dir} {sorted(PAGES)} on http://127.0.0.1:{a.port}/ (pid {os.getpid()})")
    start_warm(srv.pages)
    try:
        srv.serve_forever()
    finally:
        log("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
