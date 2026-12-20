"""The clock-shift harness of the weekly test sweep (clock_sweep/sweep.py,
2026-12-06). First built as a scratch tool for the 2026-12-04 date-bomb sweep.

Put this folder on PYTHONPATH and a Python process starts with these changes.

The wall clock moves by CLOCK_SHIFT_DAYS (a float, which may be negative):
- time.time and time_ns;
- gmtime / localtime / ctime / asctime / strftime when called with no time;
- datetime.now / utcnow / today and date.today. These are set on the REAL types
  in place: on 12/04 a subclass swapped in for datetime.datetime crashed
  pandas at import (stack overflow 0xC00000FD);
- file times read through os.stat / lstat / fstat move by the shift, and
  os.utime's explicit times move back by it, so a file written "now" still
  looks fresh.

Monotonic and perf clocks don't move. NOT covered:
- clocks read in C: pandas' Timestamp.now, numpy's datetime64('now'),
  sqlite's 'now', OpenSSL;
- the stat() of os.scandir entries;
- child processes started without this PYTHONPATH. A child that inherits the
  environment keeps the shift.

A guard is on from the first line. It refuses:
- any write, delete, rename, mkdir or sqlite connect under the live KL tree,
  KL-data, or any extra root in CLOCK_SWEEP_LIVE_ROOTS (os.pathsep-separated;
  these add to the defaults, never replace them);
- any SMTP or IMAP session, and any socket to a mail port.

Each refusal prints "[clock-sweep] REFUSED ..." to stderr and raises
PermissionError. Each non-loopback connect prints "[clock-sweep] net connect
host:port" once.

The process runs at below-normal CPU priority, and its children inherit that.

A SWEEP INSIDE A SHIFTED RUN (2026-12-20): CLOCK_SHIFT_BASE_DAYS is added to
CLOCK_SHIFT_DAYS. sweep.child_env sets it to the shift its own process runs at,
so a sweep started under the harness (test_clock_sweep's end-to-end fixture,
when the weekly sweep runs that module at +N days) gives its children the same
"now" it has itself. Without it they ran from the REAL date, N days behind the
fixture's deadline: three of that module's tests read as date bombs at any
outer shift past 25.5 days (or 1 day), whatever the calendar said.

CLOCK_SHIFT_DAYS=0 keeps every patch and guard but moves nothing: the harness's
own baseline. CLOCK_SWEEP_SKIP (hook, time, datetime, stat; comma-separated)
leaves a part out. Use it only to isolate a harness artifact.
"""
import datetime as _dt
import os
import sys
import time as _time

ACTIVE = True
SHIFT_DAYS = (float(os.environ.get("CLOCK_SHIFT_DAYS", "0") or 0)
              + float(os.environ.get("CLOCK_SHIFT_BASE_DAYS", "0") or 0))
SHIFT = SHIFT_DAYS * 86400.0
SHIFT_NS = int(round(SHIFT * 1e9))
SHIFT_INT = int(round(SHIFT))
_SKIP = set(filter(None, (x.strip() for x in os.environ.get("CLOCK_SWEEP_SKIP", "").split(","))))

# ---------------------------------------------------------------- the guard
_DEFAULT_LIVE = (r"C:\Users\jackd\Documents\KL", r"C:\Users\jackd\Documents\KL-data")
_EXTRA_LIVE = tuple(p for p in os.environ.get("CLOCK_SWEEP_LIVE_ROOTS", "").split(os.pathsep) if p.strip())
LIVE_ROOTS = tuple(sorted({os.path.normcase(os.path.abspath(p)).rstrip("\\/") + os.sep
                           for p in _DEFAULT_LIVE + _EXTRA_LIVE}))
_MAIL_EVENTS = ("smtplib.connect", "smtplib.send", "imaplib.open")
_MAIL_PORTS = frozenset({25, 465, 587, 2525, 143, 993})
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}
_seen_net = set()
_PATH_ARGS = {
    "os.remove": (0,), "os.rmdir": (0,), "os.mkdir": (0,), "os.chmod": (0,),
    "os.chown": (0,), "os.utime": (0,), "os.truncate": (0,), "os.rename": (0, 1),
    "os.link": (1,), "os.symlink": (1,), "shutil.rmtree": (0,), "shutil.move": (0, 1),
    "shutil.copyfile": (1,), "shutil.copytree": (1,), "shutil.chown": (0,),
    "sqlite3.connect": (0,),
}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC


def is_live(p) -> bool:
    if isinstance(p, int) or p is None:
        return False
    try:
        p = os.fsdecode(os.fspath(p))
    except TypeError:
        return False
    if p.startswith("file:"):                      # sqlite3.connect("file:...?mode=rw", uri=True)
        q = p[5:].split("?", 1)[0]
        s = q.lstrip("/")
        p = s if s[1:2] == ":" else q              # file:///C:/x -> C:/x
    full = os.path.normcase(os.path.abspath(p))
    return full.startswith(LIVE_ROOTS) or (full + os.sep) in LIVE_ROOTS


def _refuse(event, what):
    sys.stderr.write(f"[clock-sweep] REFUSED {event} {what}\n")
    raise PermissionError(13, f"clock sweep: refused {event} of {what} (clock_sweep/shift_site)")


def _hook(event, args):
    if event in _MAIL_EVENTS:
        _refuse(event, "(no test sends or reads email)")
    if event == "open":
        path, mode, flags = (tuple(args) + (None, None, None))[:3]
        w = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            isinstance(flags, int) and bool(flags & _WRITE_FLAGS))
        if w and is_live(path):
            _refuse(event, path)
    elif event in _PATH_ARGS:
        for i in _PATH_ARGS[event]:
            if i < len(args) and is_live(args[i]):
                _refuse(event, args[i])
    elif event == "socket.connect":
        addr = args[1] if len(args) > 1 else None
        if isinstance(addr, tuple) and len(addr) >= 2:
            host, port = addr[0], addr[1]
            if port in _MAIL_PORTS:
                _refuse(event, f"{host}:{port} (a mail port)")
            if host not in _LOOPBACK and (host, port) not in _seen_net:
                _seen_net.add((host, port))
                sys.stderr.write(f"[clock-sweep] net connect {host}:{port}\n")


if "hook" not in _SKIP:
    sys.addaudithook(_hook)


# ---------------------------------------------------------------- the clock
class _Fn:
    """A plain callable, not a descriptor, so it stays unbound as a class
    attribute the way the builtins it stands in for do
    (logging.Formatter.converter = time.localtime)."""

    def __init__(self, f, real):
        self._f = f
        self.__name__ = getattr(real, "__name__", "fn")
        self.__wrapped__ = real

    def __call__(self, *a, **k):
        return self._f(*a, **k)

    def __repr__(self):
        return f"<clock-shifted {self.__name__}>"


_real_time, _real_time_ns = _time.time, _time.time_ns
_real_gmtime, _real_localtime = _time.gmtime, _time.localtime
_real_ctime, _real_asctime, _real_strftime = _time.ctime, _time.asctime, _time.strftime


def _now():
    return _real_time() + SHIFT


def _given(a):
    return bool(a) and a[0] is not None


if "time" not in _SKIP:
    _time.time = _Fn(_now, _real_time)
    _time.time_ns = _Fn(lambda: _real_time_ns() + SHIFT_NS, _real_time_ns)
    _time.gmtime = _Fn(lambda *a: _real_gmtime(*a) if _given(a) else _real_gmtime(_now()), _real_gmtime)
    _time.localtime = _Fn(lambda *a: _real_localtime(*a) if _given(a) else _real_localtime(_now()),
                          _real_localtime)
    _time.ctime = _Fn(lambda *a: _real_ctime(*a) if _given(a) else _real_ctime(_now()), _real_ctime)
    _time.asctime = _Fn(lambda *a: _real_asctime(*a) if a else _real_asctime(_real_localtime(_now())),
                        _real_asctime)
    _time.strftime = _Fn(lambda fmt, *a: _real_strftime(fmt, *a) if a
                         else _real_strftime(fmt, _real_localtime(_now())), _real_strftime)

_real_date, _real_datetime = _dt.date, _dt.datetime


def _set_type_attr(cls, name, value):
    """Set an attribute on a built-in type in place: its dict, then the type
    cache. That way the type stays the one C extensions hold."""
    import ctypes
    import gc
    gc.get_referents(cls.__dict__)[0][name] = value
    ctypes.pythonapi.PyType_Modified(ctypes.py_object(cls))


if "datetime" not in _SKIP:
    _set_type_attr(_real_datetime, "now",
                   classmethod(lambda cls, tz=None: cls.fromtimestamp(_now(), tz)))
    _set_type_attr(_real_datetime, "utcnow", classmethod(
        lambda cls: cls.fromtimestamp(_now(), _dt.timezone.utc).replace(tzinfo=None)))
    _set_type_attr(_real_datetime, "today", classmethod(lambda cls: cls.fromtimestamp(_now())))
    _set_type_attr(_real_date, "today", classmethod(lambda cls: cls.fromtimestamp(_now())))

# ------------------------------------------------------------ file times
_TIME_F = {"st_atime", "st_mtime", "st_ctime", "st_birthtime"}
_TIME_NS = {"st_atime_ns", "st_mtime_ns", "st_ctime_ns", "st_birthtime_ns"}


class _Stat:
    """An os.stat_result with its times moved by the shift."""

    def __init__(self, st):
        self._st = st

    def __getattr__(self, k):
        v = getattr(self._st, k)
        if k in _TIME_F:
            return v + SHIFT
        if k in _TIME_NS:
            return v + SHIFT_NS
        return v

    def _seq(self):
        t = list(self._st)
        for i in (7, 8, 9):
            t[i] = t[i] + SHIFT_INT
        return tuple(t)

    def __getitem__(self, i):
        return self._seq()[i]

    def __iter__(self):
        return iter(self._seq())

    def __len__(self):
        return len(self._st)

    def __eq__(self, other):
        return self._st == (other._st if isinstance(other, _Stat) else other)

    def __hash__(self):
        return hash(self._st)

    def __repr__(self):
        return repr(self._st)


_real_stat, _real_lstat, _real_fstat, _real_utime = os.stat, os.lstat, os.fstat, os.utime


def _utime(path, times=None, *, ns=None, dir_fd=None, follow_symlinks=True):
    kw = {}
    if ns is not None:
        kw["ns"] = (ns[0] - SHIFT_NS, ns[1] - SHIFT_NS)
    if dir_fd is not None:
        kw["dir_fd"] = dir_fd
    if not follow_symlinks:
        kw["follow_symlinks"] = False
    if times is not None:
        times = (times[0] - SHIFT, times[1] - SHIFT)
    return _real_utime(path, times, **kw)


if "stat" not in _SKIP:
    for _nm, _real, _new in (
            ("stat", _real_stat, lambda *a, **k: _Stat(_real_stat(*a, **k))),
            ("lstat", _real_lstat, lambda *a, **k: _Stat(_real_lstat(*a, **k))),
            ("fstat", _real_fstat, lambda *a, **k: _Stat(_real_fstat(*a, **k))),
            ("utime", _real_utime, _utime)):
        _w = _Fn(_new, _real)
        setattr(os, _nm, _w)
        for _s in (os.supports_dir_fd, os.supports_fd, os.supports_follow_symlinks,
                   os.supports_effective_ids):
            if _real in _s:
                _s.add(_w)

# ------------------------------------------------------------ priority
PRIORITY_SET = False
if os.name == "nt":
    try:
        import ctypes
        from ctypes import wintypes
        _k = ctypes.WinDLL("kernel32", use_last_error=True)
        _k.GetCurrentProcess.restype = wintypes.HANDLE                     # a 64-bit pseudo-handle:
        _k.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)   # as c_int it fails silently
        _k.SetPriorityClass.restype = wintypes.BOOL
        PRIORITY_SET = bool(_k.SetPriorityClass(_k.GetCurrentProcess(), 0x00004000))   # BELOW_NORMAL
    except Exception:  # noqa: BLE001
        pass
