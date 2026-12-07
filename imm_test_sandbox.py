"""A test process never touches the live run-logs (2026-11-29).

At 02:08Z 11/29 a debug script subclassed test_incentive_mm.TestPostVoteDeadBooks and
ran it from its own TestSuite. unittest runs a module's setUpModule only for that
module's own classes, so the sandbox never came up: the test's setup and cleanup
replaced and then deleted the LIVE post_vote_dead_books.json (the bot went from 7,804
wave markets to 24), deleted the live UNWIND_ONLY_WAVES switch, imm_state.json and the
order journal. Most other test modules sandboxed imm.STATUS_DIR alone, so the paths
incentive_mm fixes at import (HALT_FILE, the switch files, PERSIST_PATH ...) pointed
at the live files even under the normal runner.

install(imm) runs at IMPORT of every test module that imports incentive_mm, so no
runner can skip it: every incentive_mm path under the live run-logs folder -- a
module global or a class attribute, a str -- is pointed at the same spot under one
temporary folder for the process, and so is any already-imported KL module's global
of that kind (ws_stale_score's DEFAULT_DIR copy, say). It is idempotent. refuse_live(path)
raises before a test helper deletes or writes a live path. LIVE_RUNLOGS is where the
live box keeps them.

INDIRECT IMPORTERS (2026-12-01). At ~14:10Z 12/01 `python -m unittest
test_send_rt_settled_monitor` -- a module that reaches incentive_mm only through
send_rt_settled_monitor -> send_comp_lead_monitor, so the 11/29 static check (a module
that imports incentive_mm DIRECTLY installs this) never asked it to -- wrote its test
day into the live run-logs and its tearDown deleted the files: the hourly reward cache,
the 10/30 day log, fills and selection snapshot, and rt_settled_report.json. 40 test
modules reached incentive_mm that way without install(). Now install() also
- sets IMM_STATUS_DIR to the sandbox's incentive-mm folder (unless already a non-live
  folder), so a module imported later that defaults its folder from it starts there,
  and so do the child processes a test starts;
- puts a meta-path hook first: every KL module imported AFTER install() is swept as
  soon as it has run (a test's own lazy `import imm_quoted_windows`, say), and
test_imm_test_sandbox checks that every test module whose imports reach incentive_mm,
directly or not, calls install() at import.

EVERY TEST MODULE, AND A WRITE GUARD (2026-12-03, review R-261201-01). 111 test modules
-- the crypto bots', the SMS inbox's, the wave alerts', the fair writers' -- never
installed it, though about 60 of them import code that keeps run-logs paths. Now every
test_*.py calls install() first thing, and install() adds an audit hook that refuses
any write, delete or rename of a live run-logs path however the path was built (see
_guard).

AND NO EMAIL (2026-12-03). The same hook refuses an SMTP connection or send, and any
socket to a mail port, so no test can email or text Jack whatever credentials it finds
(see _MAIL_EVENTS). Since 2026-12-06 that covers IMAP too: no test reads his inbox.

BEFORE ANY KL IMPORT (2026-12-04; Jack: "Do this task here", to "Test sandbox: forget
all live import-time loads"). 70 test modules imported the code they test before they
called install(), and in 44 of them that code read the LIVE run-logs at import:
incentive_mm's import-time loaders read 15 files (on 12/04: 8,146 wave markets in
PVD_MARKETS and 1,348 events in FORCE_EVENTS, 412 election series, 175 family
verdicts, 1,269 election date rows, the Saturday gate's PASS ...); imm_quote_gaps,
imm_saturday_tracker and send_imm_digest copied Jack's live env_overrides.txt into
the test's environment before the bot read its config; imm_launcher_env read the
bot's config history. A test could pass or fail on what the box held that hour.
Undoing it after the import does not work: most loaders keep what they hold when
their file goes missing, one load fills several globals (load_pvd_markets rebinds
FORCE_EVENTS), the env is already in os.environ, and a hand-kept list of them drifts
as loaders are added (the info-risk gate's own reset, 12/03, was such a list). So
the sandbox comes up FIRST: every test module calls install() before its first KL
import (test_imm_test_sandbox checks the order in all of them), incentive_mm then
takes STATUS_DIR from IMM_STATUS_DIR -- the sandbox's -- and each import-time load
reads the sandbox. And install() raises at its first call when a KL module was
imported before it (_early_kl_modules), naming them, rather than let a test run on
live data."""
import importlib.abc
import os
import sys
import tempfile

KL = os.path.dirname(os.path.abspath(__file__))
_KL_DIRS = {os.path.normcase(KL), os.path.normcase(r"C:\Users\jackd\Documents\KL")}
LIVE_RUNLOGS = os.path.normcase(os.path.abspath(os.path.join(KL, "run-logs")))
_LIVE_DEFAULT = os.path.normcase(r"C:\Users\jackd\Documents\KL\run-logs")
_state = {"tmp": None, "rewritten": {}}
# The live run-logs folder: beside this file, and the trading box's own path
# (incentive_mm's STATUS_DIR default is that absolute path, so a scratch copy of the
# repo still points there). A TUPLE, fixed here: install() rewrites str globals, and
# this module never sweeps itself.
_ROOTS = tuple(sorted({LIVE_RUNLOGS, _LIVE_DEFAULT}))


def _live_roots():
    return _ROOTS


def is_live(path) -> bool:
    """Is `path` inside a live run-logs folder?"""
    if not isinstance(path, str) or not path:
        return False
    p = os.path.normcase(os.path.abspath(path))
    return any(p == r or p.startswith(r + os.sep) for r in _live_roots())


def refuse_live(path) -> str:
    """Raise unless `path` is outside the live run-logs; returns it unchanged."""
    if is_live(path):
        raise RuntimeError(f"test sandbox: refusing to touch a LIVE path: {path} "
                           f"(run tests as `python -m unittest <module>`; see imm_test_sandbox.py)")
    return path


# THE WRITE GUARD (2026-12-03, review R-261201-01; Jack: "Also fix the review", to "Go
# ahead with the sandbox sweep and the fair-writer fix here?"). The sweep rewrites the
# paths a module keeps in its globals. A path a function builds when it runs, a write a
# module makes while it is being imported (before its sweep), and a module no sweep
# reached still went to the live folder. So install() also adds a Python audit hook: in
# a test process, an open for writing, a delete, a rename (os.replace too) or an rmtree
# whose path is inside a live run-logs folder raises PermissionError before the OS sees
# it. Reads pass. An audit hook cannot be removed, so it lasts the process;
# IMM_TEST_SANDBOX_GUARD=0 leaves it out. `refused()` lists what it stopped.
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
_PATH_EVENTS = {"os.remove": (0,), "os.rmdir": (0,), "os.truncate": (0,),
                "shutil.rmtree": (0,), "os.rename": (0, 1)}
_refused: list = []

# NO EMAIL FROM A TEST (2026-12-03; Jack: "Do this task here", to "Stop KL tests from
# sending real alert email"). On 12/02 14:38Z TestPostVoteDeadBooks.test_wave_breaker_
# holds_the_side_across_the_series emailed Jack a real "IMM wave_breaker alert": the box
# has ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD in its user env, and the per-module stub
# (imm.ALERT_RECIPIENTS = [] in a setUpModule) did not cover that run. Every sender in
# KL -- the bots' alerters, the send_*.py reports, sms_alert's gateway texts -- goes
# through smtplib to smtp.gmail.com, so the same hook refuses an SMTP connection, and
# any socket to a mail port, before a byte leaves the box. The bots' senders catch the
# error and log "alert ... failed", so the test runs on; a test's own fake SMTP class
# (the usual mock.patch of smtplib.SMTP_SSL) never reaches smtplib and is untouched.
# The credentials are NOT blanked: 18 modules fall back to HKCU\Environment when the
# env value is empty, and an empty password turns the bot's alerter log-only, so the
# tests would no longer run the code the box runs. A child process a test starts is
# outside this hook (no test's child sends today: test_incentive_mm's three only import
# the bot and print).
# AND NO INBOX READ (2026-12-06). The daily review's section 6c (imm_review.imap_fetch)
# reads Jack's inbox over IMAP with the same credentials, and collect runs in tests: the
# hook refuses an IMAP connection (imaplib.open) and any socket to an IMAP port too, so
# no test reads his mail. test_imm_review's Base also replaces the fetch.
_MAIL_EVENTS = ("smtplib.connect", "smtplib.send", "imaplib.open")
_MAIL_PORTS = frozenset({25, 465, 587, 2525, 143, 993})


def _as_path(p):
    if p is None or isinstance(p, int):
        return None
    try:
        return os.fsdecode(os.fspath(p))
    except TypeError:
        return None


def _mail_target(event, args) -> str:
    if event in ("smtplib.connect", "imaplib.open") and len(args) >= 3:
        return f"{args[1]}:{args[2]}"
    if event == "smtplib.send" and args:
        return f"{getattr(args[0], '_host', '') or 'smtp'} (send)"
    if event == "socket.connect" and len(args) >= 2 and isinstance(args[1], tuple) and len(args[1]) >= 2:
        return f"{args[1][0]}:{args[1][1]}"
    return event


def _guard(event, args):
    if event in _MAIL_EVENTS or (
            event == "socket.connect" and len(args) >= 2 and isinstance(args[1], tuple)
            and len(args[1]) >= 2 and args[1][1] in _MAIL_PORTS):
        target = _mail_target(event, args)
        _refused.append((event, target))
        raise PermissionError(13, f"test sandbox: refused {event} to {target}: no test sends "
                                  f"or reads email (see imm_test_sandbox.py)")
    if event == "open":
        if len(args) < 3:
            return
        mode, flags = args[1], args[2]
        if not ((isinstance(flags, int) and flags & _WRITE_FLAGS)
                or (isinstance(mode, str) and any(c in mode for c in "wax+"))):
            return
        idx = (0,)
    else:
        idx = _PATH_EVENTS.get(event)
        if not idx:
            return
    for i in idx:
        p = _as_path(args[i]) if i < len(args) else None
        if p and is_live(p):
            _refused.append((event, p))
            raise PermissionError(13, f"test sandbox: refused {event} of a LIVE run-logs path "
                                      f"(see imm_test_sandbox.py)", p)


def installed() -> bool:
    """Has install() run in this process? (imm_launcher_env reads it: a test never
    takes the live launcher's env, 2026-12-07.)"""
    return _state["tmp"] is not None


def refused() -> list:
    """(event, path) for every live write, delete or rename the guard stopped, and
    (event, host:port) for every email it stopped."""
    return list(_refused)


def _install_guard() -> bool:
    if _state.get("guard"):
        return True
    if os.environ.get("IMM_TEST_SANDBOX_GUARD", "1").strip() == "0":
        return False
    sys.addaudithook(_guard)
    _state["guard"] = True
    return True


def _mapped(path: str, tmp: str) -> str:
    p = os.path.abspath(path)
    pn = os.path.normcase(p)
    for r in _live_roots():
        if pn == r or pn.startswith(r + os.sep):
            return os.path.join(tmp, p[len(r):].lstrip("\\/")) if pn != r else tmp
    return path


def _rewrite(owner, name: str, value, tmp: str) -> None:
    new = _mapped(value, tmp)
    if new != value:
        setattr(owner, name, new)
        _state["rewritten"][f"{getattr(owner, '__name__', owner)}.{name}"] = new
        # the sandbox has the live folder's shape: a folder there is a folder here,
        # and a file's folder exists, so a test writing it finds its directory. Never
        # a folder in a FILE's place: a switch file (HALT, UNWIND_ONLY_WAVES) reads
        # "on" by its mere existence
        try:
            os.makedirs(new if os.path.isdir(value) else os.path.dirname(new), exist_ok=True)
        except OSError:
            pass


def _live_abs(value) -> bool:
    """A sweep rewrites ABSOLUTE live paths only. A relative "run-logs/..." string is a
    repo-relative pattern -- kl_sync_automerge's git path prefix ALLOW_PREFIX and its
    OFF_FILE, joined to a box folder -- which an absolute sandbox path would break (12/01:
    9 of its tests, once the indirect importers installed the sandbox)."""
    return isinstance(value, str) and os.path.isabs(value) and is_live(value)


def _sweep(mod, tmp: str) -> None:
    for name, value in list(vars(mod).items()):
        if _live_abs(value):
            _rewrite(mod, name, value, tmp)
        elif isinstance(value, type) and getattr(value, "__module__", None) == mod.__name__:
            for cname, cval in list(vars(value).items()):
                if _live_abs(cval):
                    _rewrite(value, cname, cval, tmp)


def _is_kl_file(f) -> bool:
    return bool(f) and os.path.normcase(os.path.dirname(os.path.abspath(f))) in _KL_DIRS


class _SweepLoader(importlib.abc.Loader):
    """A KL module's own loader, then the sweep, once the module has run."""

    def __init__(self, inner):
        self._inner = inner

    def create_module(self, spec):
        return self._inner.create_module(spec)

    def exec_module(self, module):
        self._inner.exec_module(module)
        if _state["tmp"] is not None:
            _sweep(module, _state["tmp"])

    def __getattr__(self, name):            # get_source, get_code, ... as the inner loader
        return getattr(self._inner, name)


class _SweepFinder(importlib.abc.MetaPathFinder):
    """First on sys.meta_path after install(): finds a module with the finders after it,
    and wraps a KL module's loader so its paths are swept as soon as it has run."""

    def find_spec(self, name, path=None, target=None):
        for finder in sys.meta_path:
            if finder is self or not hasattr(finder, "find_spec"):
                continue
            spec = finder.find_spec(name, path, target)
            if spec is None:
                continue
            if _is_kl_file(spec.origin) and hasattr(spec.loader, "exec_module") \
                    and not isinstance(spec.loader, _SweepLoader):
                spec.loader = _SweepLoader(spec.loader)
            return spec
        return None


def _early_kl_modules(modules=None) -> list:
    """The KL modules imported before the sandbox came up -- their import-time code ran
    against the live run-logs -- by name, sorted: never this module, __main__ (the
    script running) or a test module (its own first lines install the sandbox)."""
    found = []
    for name, m in list((sys.modules if modules is None else modules).items()):
        f = getattr(m, "__file__", None) or ""
        if name in (__name__, "__main__") or not _is_kl_file(f) \
                or os.path.basename(f).startswith("test_"):
            continue
        found.append(name)
    return sorted(found)


def install(imm=None) -> str:
    """Point every live run-logs path of incentive_mm (and of the KL modules already
    imported, and of every KL module imported after this) at one temporary folder for
    this process, and IMM_STATUS_DIR at its incentive-mm folder; and refuse, from here
    on, every write, delete or rename of a live run-logs path (the write guard above).
    A test module calls it before its first KL import; the first call raises when KL
    code was imported before it (its import-time loads read the live run-logs).
    Idempotent; returns the folder."""
    _install_guard()
    tmp = _state["tmp"]
    if tmp is None:
        early = _early_kl_modules()
        if early:
            raise RuntimeError(
                "test sandbox: imported before the sandbox came up, so their import-time "
                f"loads read the LIVE run-logs: {', '.join(early)}. Call "
                "imm_test_sandbox.install() before the first KL import (see imm_test_sandbox.py)")
        tmp = tempfile.mkdtemp(prefix="imm_sandbox_")
        _state["tmp"] = tmp
    if not any(isinstance(f, _SweepFinder) for f in sys.meta_path):
        sys.meta_path.insert(0, _SweepFinder())
    env = os.environ.get("IMM_STATUS_DIR")
    if not env or is_live(env):
        os.environ["IMM_STATUS_DIR"] = _mapped(os.path.join(_LIVE_DEFAULT, "incentive-mm"), tmp)
        try:
            os.makedirs(os.environ["IMM_STATUS_DIR"], exist_ok=True)
        except OSError:
            pass
    imm = imm or sys.modules.get("incentive_mm")
    mods = [imm] if imm is not None else []
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None) or ""
        if m is not imm and m is not sys.modules.get(__name__) and _is_kl_file(f):
            mods.append(m)
    for m in mods:
        _sweep(m, tmp)
    if imm is not None and is_live(getattr(imm, "STATUS_DIR", "")):
        raise RuntimeError(f"test sandbox: incentive_mm.STATUS_DIR still live: {imm.STATUS_DIR}")
    return tmp


def live_paths(mod) -> list:
    """The str globals and class attributes of `mod` that point into a live run-logs."""
    out = []
    for name, value in vars(mod).items():
        if isinstance(value, str) and is_live(value):
            out.append(name)
        elif isinstance(value, type) and getattr(value, "__module__", None) == mod.__name__:
            out += [f"{name}.{c}" for c, v in vars(value).items() if isinstance(v, str) and is_live(v)]
    return out
