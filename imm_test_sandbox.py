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
live box keeps them."""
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


def _sweep(mod, tmp: str) -> None:
    for name, value in list(vars(mod).items()):
        if isinstance(value, str) and is_live(value):
            _rewrite(mod, name, value, tmp)
        elif isinstance(value, type) and getattr(value, "__module__", None) == mod.__name__:
            for cname, cval in list(vars(value).items()):
                if isinstance(cval, str) and is_live(cval):
                    _rewrite(value, cname, cval, tmp)


def install(imm=None) -> str:
    """Point every live run-logs path of incentive_mm (and of the KL modules already
    imported) at one temporary folder for this process. Idempotent; returns the folder."""
    tmp = _state["tmp"]
    if tmp is None:
        tmp = tempfile.mkdtemp(prefix="imm_sandbox_")
        _state["tmp"] = tmp
    imm = imm or sys.modules.get("incentive_mm")
    mods = [imm] if imm is not None else []
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None) or ""
        if m is not imm and m is not sys.modules.get(__name__) and f \
                and os.path.normcase(os.path.dirname(os.path.abspath(f))) in _KL_DIRS:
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
