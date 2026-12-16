"""THE BLEND FROM NOAA (Jack 2026-12-16: "yes build it", to "read NOAA's
extended Blend bulletins directly every 15 minutes ... the fair would update
four times a day, each about 15 minutes after NOAA posts, instead of twice a
day with 5-hour-old numbers").

The National Blend's extended station text -- blend_nbetx (to ~8 days) and
blend_nbxtx (to ~11 days) -- posts every hour, but its 12-hour PoPs change
only at the 01, 07, 13 and 19Z cycles (posted ~02:05, ~08:15, ~14:35 and
~20:15Z; on 12/15-16 each changed ~55-60% of the station x period values,
15-24% by 5+ points). The IEM keeps only the 00Z and 12Z runs, and those are
copies of the 19Z and 07Z content (97% and 96% identical over every station),
so the weather fairs that read the IEM -- rain_wknd_fair (weekend, rain-day,
holiday and snow-day rain), precip_days_fair and snow_days_fair -- took each
update 5+ hours after NOAA posted it and never saw the 01Z and 13Z ones. The
snow-day fit read the 13Z run, and the IEM's 2020-26 archive held the
01/07/13/19Z runs.

station_rows reads the newest posted UPDATE cycle (UPDATE_HOURS) from NOAA's
archive on AWS (the hourly NBS reader's host): both bulletins must be posted.
Each station's block is read by byte range at its offset in the last whole
file of that size (a layout); a block not at its offset is looked for in a
window around where the same cycle hour last had it (a day apart the layout
is the same), and only then is the whole file read once (at MAX_BPS) and its
layout indexed: after a restart, once per cycle hour (~17-22 s from the box;
then 2-3 s for ~55 stations). Every block is checked to be
its station's, its bulletin's and its cycle's. The rows come back in the
IEM's mos.json shape ('runtime', 'ftime', 'runtime_utc', 'ftime_utc' and the
bulletin's rows by lower-case name, raw: S12's -99 stays -99), so each
writer's own parser reads them. A failure leaves the station to the writer's
IEM read: every writer keeps the IEM as its fallback, and the newer run wins.

The state (layouts, the newest cycle, the cycles' parsed blocks) is shared by
the writers in one process and kept in memory only: after a restart the first
read of each bulletin is a whole file.

IMM_NBM_TEXT=0 puts every writer back on the IEM alone.
"""
import concurrent.futures as cf
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple

import requests

ENABLE = os.environ.get("IMM_NBM_TEXT", "1") != "0"
BASE_URL = os.environ.get("IMM_NBM_TEXT_URL", "https://noaa-nbm-grib2-pds.s3.amazonaws.com")


def _env_hours(raw: str, default=(1, 7, 13, 19)) -> tuple:
    """IMM_NBM_TEXT_HOURS ('1,7,13,19'); a bad value is the default, never an
    import error (the bot imports this through its weather writers)."""
    try:
        hrs = tuple(sorted({int(h) for h in raw.split(",") if h.strip()}))
        return hrs if hrs and all(0 <= h <= 23 for h in hrs) else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


UPDATE_HOURS = _env_hours(os.environ.get("IMM_NBM_TEXT_HOURS", "1,7,13,19"))
KINDS = ("nbe", "nbx")
LOOKBACK_HOURS = 36          # how far back the newest posted update cycle is looked for
CYCLE_TTL_SECS = 120         # the newest cycle found, shared by the writers this long
CYCLES_KEPT = 4              # cycles whose parsed blocks are kept
LAYOUTS_KEPT = 6             # layouts (by size) kept per bulletin
WINDOW_PAD = 16384           # bytes searched each side of a block's last offset
READ_THREADS = 6             # range reads at once (each ~0.5 s from the box)
MAX_BPS = _env_float("IMM_NBM_TEXT_MAX_BPS", 2000000.0)   # 0: unthrottled
HTTP_TIMEOUT = 30
USER_AGENT = "KL-IMM-nbm-text/1.0"
# the NBM station list's names for renamed stations (precip_days_fair's
# NBM_IDS: Palm Beach is KDJT on Kalshi's rules, KPBI in the bulletins)
NBM_IDS = {"KDJT": "KPBI"}

_HDR = (r"^ (\S+)\s+NBM\s+(?:\S+\s+)?(NBE|NBX) GUIDANCE\s+(\d{1,2})/\s*(\d{1,2})/(\d{4})"
        r"\s+(\d\d)00 UTC")
_HDR_RE = re.compile(_HDR)
_HDR_BYTES_RE = re.compile(_HDR.encode("ascii"), re.M)
_LABEL_RE = re.compile(r"^\s*([A-Z][A-Z0-9]{1,3})(?=\s|$)")
_NUM_RE = re.compile(r"-?\d+")

_session_lock = threading.Lock()
_session_box: list = []


def _http(http):
    """`http` as given, or for the requests module itself one pooled session
    (a range read on a fresh TLS connection takes ~1 s from the box)."""
    if http is not requests:
        return http
    with _session_lock:
        if not _session_box:
            s = requests.Session()
            a = requests.adapters.HTTPAdapter(pool_connections=2, pool_maxsize=READ_THREADS + 2)
            s.mount("https://", a)
            s.mount("http://", a)
            _session_box.append(s)
        return _session_box[0]


_lock = threading.RLock()        # the state
_read_lock = threading.RLock()   # one writer reads NOAA at a time (no double downloads)
_state: dict = {}


def reset() -> None:
    """Forget every layout, position, cycle and block (tests)."""
    with _lock:
        _state.clear()
        _state.update(layouts={k: {} for k in KINDS}, last={k: {} for k in KINDS},
                      catalog={k: {} for k in KINDS}, newest=None, newest_at=0.0,
                      sizes={}, blocks={})


reset()
_SKIP_LABELS = {"MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN", "UTC"}


def url_for(cycle: datetime, kind: str) -> str:
    return (f"{BASE_URL}/blend.{cycle:%Y%m%d}/{cycle:%H}/text/"
            f"blend_{kind}tx.t{cycle:%H}z")


def parse_block(text: str) -> Tuple[Optional[str], Optional[str], Optional[datetime], List[dict]]:
    """(station, 'nbe' or 'nbx', runtime, rows) of one station's block: a
    header naming the station, bulletin and cycle, then rows of a label and
    right-aligned numbers, each column's under its FHR (hours after the
    run). A row's number with no FHR above it (the NBE's CLIMO columns) is
    not read; a blank is None. The rows are the IEM's mos.json NBE rows'
    shape (both bulletins read 'NBE' there)."""
    lines = (text or "").splitlines()
    m = _HDR_RE.match(lines[0]) if lines else None
    if not m:
        return None, None, None, []
    rt = datetime(int(m.group(5)), int(m.group(3)), int(m.group(4)), int(m.group(6)),
                  tzinfo=timezone.utc)
    fhr: Dict[int, int] = {}
    rows: Dict[str, Dict[int, int]] = {}
    for ln in lines[1:]:
        lm = _LABEL_RE.match(ln)
        if not lm or lm.group(1) in _SKIP_LABELS:
            continue
        vals = {n.end(): int(n.group()) for n in _NUM_RE.finditer(ln, lm.end())}
        if lm.group(1) == "FHR":
            fhr = vals
        else:
            rows[lm.group(1).lower()] = vals
    out = []
    for end, h in sorted(fhr.items()):
        ft = rt + timedelta(hours=h)
        r = {"runtime": f"{rt:%Y-%m-%d %H:%M}", "ftime": f"{ft:%Y-%m-%d %H:%M}",
             "runtime_utc": f"{rt:%Y-%m-%dT%H:%M:%S}.000",
             "ftime_utc": f"{ft:%Y-%m-%dT%H:%M:%S}.000",
             "model": "NBE", "station": m.group(1)}
        blank = True
        for k, vals in rows.items():
            r[k] = vals.get(end)
            blank = blank and r[k] is None
        if not blank:                    # the 13Z NBX's columns past day 11 are empty
            out.append(r)
    return m.group(1), m.group(2).lower(), rt, out


def _blocks_in(data: bytes, base: int = 0) -> Dict[str, Tuple[int, int]]:
    """{station: (offset, length)} of every block in `data` (offsets + base);
    the last block runs to the end of `data`."""
    hs = list(_HDR_BYTES_RE.finditer(data))
    out = {}
    for i, m in enumerate(hs):
        end = hs[i + 1].start() if i + 1 < len(hs) else len(data)
        out[m.group(1).decode("ascii", "replace")] = (base + m.start(), end - m.start())
    return out


def _download(http, url: str) -> bytes:
    """A whole bulletin, read at most MAX_BPS (a ~20 MB file must not crowd
    the bots' own connection)."""
    r = http.get(url, headers={"User-Agent": USER_AGENT}, timeout=max(HTTP_TIMEOUT, 120),
                 stream=True)
    r.raise_for_status()
    buf = bytearray()
    t0 = time.monotonic()
    for chunk in r.iter_content(65536):
        buf += chunk
        if MAX_BPS > 0:
            ahead = len(buf) / MAX_BPS - (time.monotonic() - t0)
            if ahead > 0:
                time.sleep(ahead)
    return bytes(buf)


def _range(http, url: str, off: int, ln: int) -> bytes:
    r = http.get(url, headers={"User-Agent": USER_AGENT, "Range": f"bytes={off}-{off + ln - 1}"},
                 timeout=HTTP_TIMEOUT)
    if r.status_code != 206:
        raise RuntimeError(f"range read answered {r.status_code}")
    return r.content


def _ok(data: bytes, sid: str, kind: str, cycle: datetime) -> Optional[List[dict]]:
    s, k, rt, rows = parse_block(data.decode("ascii", "replace"))
    return rows if (s == sid and k == kind and rt == cycle and rows) else None


def _size(http, url: str) -> Optional[int]:
    """The posted file's size, or None when it is not posted."""
    h = http.head(url, headers={"User-Agent": USER_AGENT}, timeout=HTTP_TIMEOUT)
    if h.status_code != 200:
        return None
    return int(h.headers.get("Content-Length") or 0) or None


def update_cycles(now: datetime, back_hours: int = LOOKBACK_HOURS) -> List[datetime]:
    """The UPDATE_HOURS cycles from `now` back `back_hours`, newest first."""
    base = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return [c for c in (base - timedelta(hours=i) for i in range(back_hours + 1))
            if c.hour in UPDATE_HOURS]


def _sizes(http, cyc: datetime) -> Optional[Dict[str, int]]:
    """{kind: size} when both bulletins of `cyc` are posted, else None."""
    key = cyc.isoformat()
    with _lock:
        if key in _state["sizes"]:
            return dict(_state["sizes"][key])
    sizes = {}
    for kind in KINDS:
        n = _size(http, url_for(cyc, kind))
        if n is None:
            return None
        sizes[kind] = n
    with _lock:
        _state["sizes"][key] = sizes
        while len(_state["sizes"]) > 4 * CYCLES_KEPT:
            _state["sizes"].pop(min(_state["sizes"]))
    return dict(sizes)


def newest_cycle(now: datetime, http=requests) -> Tuple[Optional[datetime], Dict[str, int], str]:
    """(the newest update cycle with both bulletins posted, {kind: size},
    how) -- found once and shared for CYCLE_TTL_SECS."""
    with _lock:
        hit = _state["newest"]
        if hit and time.monotonic() - _state["newest_at"] < CYCLE_TTL_SECS:
            return hit[0], dict(hit[1]), "cached"
    for cyc in update_cycles(now):
        sizes = _sizes(http, cyc)
        if sizes:
            with _lock:
                _state["newest"] = (cyc, sizes)
                _state["newest_at"] = time.monotonic()
            return cyc, sizes, "found"
    return None, {}, f"no update cycle posted in the last {LOOKBACK_HOURS} hours"


def _read_kind(http, cyc: datetime, kind: str, size: int, sids: List[str]
               ) -> Tuple[Dict[str, List[dict]], str]:
    """{station: rows} of `kind` at `cyc` for `sids` (NBM names), and how:
    at the block's offset in this size's layout, else in a window around its
    last offset at the same cycle hour, else (a station the hour's last whole
    file held, or none read yet) from the whole file, its layout indexed. A
    station the hour's last whole file did not hold is not in the bulletin.
    Layouts go by the cycle's hour (measured 12/14-16 on every station: the
    same hour a day apart, the same layout; another hour, blocks up to 156 KB
    apart, as dear to search as the whole file)."""
    url = url_for(cyc, kind)
    hr = cyc.hour
    with _lock:
        lay = dict(_state["layouts"][kind].get(size) or {})
        last = dict(_state["last"][kind].get(hr) or {})
        catalog = set(_state["catalog"][kind].get(hr) or ())
    got: Dict[str, List[dict]] = {}
    pos: Dict[str, Tuple[int, int, int]] = {}
    hows = set()

    def exact(sid):
        off, ln = lay[sid]
        rows = _ok(_range(http, url, off, ln), sid, kind, cyc)
        return (rows, (size, off, ln)) if rows is not None else None

    def window(sid):
        lsize, off, ln = last[sid]
        pad = WINDOW_PAD + abs(size - lsize)
        a = max(0, off - pad)
        data = _range(http, url, a, ln + 2 * pad)
        hit = _blocks_in(data, a).get(sid)
        # a block the window's end cuts is not taken
        if hit and hit[0] + hit[1] < a + len(data):
            rows = _ok(data[hit[0] - a:hit[0] - a + hit[1]], sid, kind, cyc)
            if rows is not None:
                return rows, (size, hit[0], hit[1])
        return None

    def run(fn, todo, label):
        left = []
        with cf.ThreadPoolExecutor(max(1, READ_THREADS)) as ex:
            for sid, r in zip(todo, ex.map(fn, todo)):
                if r is None:
                    left.append(sid)
                else:
                    got[sid], pos[sid] = r
                    hows.add(label)
        return left

    need = run(exact, [s_ for s_ in sids if s_ in lay], "by range") + \
        [s_ for s_ in sids if s_ not in lay]
    still = run(window, [s_ for s_ in need if s_ in last], "by window") + \
        [s_ for s_ in need if s_ not in last]
    full = None
    if still and (not catalog or any(s in catalog for s in still)):
        data = _download(http, url)
        full = _blocks_in(data)
        for sid in still:
            if sid in full:
                off, ln = full[sid]
                rows = _ok(data[off:off + ln], sid, kind, cyc)
                if rows is not None:
                    got[sid], pos[sid] = rows, (size, off, ln)
        hows.add("whole file (its layout indexed)")
    with _lock:
        lays = _state["layouts"][kind]
        if full is not None:
            lays.pop(size, None)
            lays[size] = full
            _state["catalog"][kind][hr] = set(full)
        for sid, (sz, off, ln) in pos.items():
            lays.setdefault(sz, {})[sid] = (off, ln)
            _state["last"][kind].setdefault(hr, {})[sid] = (sz, off, ln)
        while len(lays) > LAYOUTS_KEPT:
            lays.pop(next(iter(lays)))
    return got, ", ".join(sorted(hows)) or "none read"


def _sandboxed() -> bool:
    """Is the test sandbox installed in this process (imm_test_sandbox)? A
    test reads NOAA only through an `http` of its own."""
    m = sys.modules.get("imm_test_sandbox")
    return bool(m is not None and getattr(m, "installed", lambda: False)())


def station_rows(sids: Iterable[str], now: Optional[datetime] = None,
                 cycle: Optional[datetime] = None, http=requests
                 ) -> Tuple[Optional[datetime], Dict[str, List[dict]], str]:
    """(cycle, {station: IEM-shaped rows of the NBE and NBX columns}, how)
    for `sids` (the writers' ICAOs; NBM_IDS maps a renamed one) at `cycle`,
    else the newest posted update cycle. A station the bulletins do not
    carry, or whose block fails its checks, is left out; (None, {}, why)
    when no cycle is posted. A failed read raises."""
    if not ENABLE:
        return None, {}, "IMM_NBM_TEXT=0"
    if http is requests and _sandboxed():
        raise RuntimeError("no NOAA reads under the test sandbox")
    now = now or datetime.now(timezone.utc)
    http = _http(http)
    want = {NBM_IDS.get(s, s): s for s in sids}
    with _read_lock:
        if cycle is None:
            cyc, sizes, how = newest_cycle(now, http)
            if cyc is None:
                return None, {}, how
        else:
            cyc, sizes = cycle, _sizes(http, cycle)
            if not sizes:
                return None, {}, f"the {cycle:%m-%d %H}Z bulletins are not posted"
        key = cyc.isoformat()
        with _lock:
            have = _state["blocks"].setdefault(key, {})
            while len(_state["blocks"]) > CYCLES_KEPT:
                _state["blocks"].pop(min(_state["blocks"]))
            missing = {k: [n for n in want if (n, k) not in have] for k in KINDS}
        hows = []
        for kind in KINDS:
            if not missing[kind]:
                continue
            try:
                got, how = _read_kind(http, cyc, kind, sizes[kind], missing[kind])
            except Exception:
                with _lock:                          # a file re-posted: its size asked again
                    _state["sizes"].pop(key, None)
                    if _state["newest"] and _state["newest"][0] == cyc:
                        _state["newest"] = None
                raise
            hows.append(f"{kind.upper()} {how}")
            with _lock:
                for n in missing[kind]:
                    have[(n, kind)] = got.get(n)      # None: not in the bulletin
        out: Dict[str, List[dict]] = {}
        with _lock:
            for n, s in want.items():
                e, x = have.get((n, "nbe")), have.get((n, "nbx"))
                if not e:                            # the NBX alone is no run
                    continue
                seen = {r["ftime"] for r in e}
                out[s] = sorted(list(e) + [r for r in (x or []) if r["ftime"] not in seen],
                                key=lambda r: r["ftime"])
    return cyc, out, ("; ".join(hows) or "cached")
