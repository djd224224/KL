#!/usr/bin/env python3
"""Which Kalshi account the incentive MM signs as -- the bot and every IMM
report (2026-10-02, Jack: "switch my IMM bot to a different kalshi account").

The fleet (crypto, weather, gas, rain bots) shares ONE key: KALSHI_API_KEY_ID,
set nowhere, so every bot falls back to FLEET_KEY_ID_DEFAULT, plus the PEM at
KALSHI_PRIVATE_KEY / KALSHI_PRIVATE_KEY_PATH / Lisa_Kalshi.txt. Changing
either moves the whole fleet. To move only the IMM, set BOTH

    IMM_KALSHI_API_KEY_ID        the other account's API key id
    IMM_KALSHI_PRIVATE_KEY_PATH  that key's private key (PEM) file

as user environment variables. Each is read from the process environment
first, then straight from HKCU\\Environment: a Task Scheduler session, or a
shell opened before the change, may not carry a new user variable, and a
stale environment must never mean a silent fall back to the fleet account.

    neither set   the fleet key, exactly as before
    both set      the IMM's own account
    one set       misconfigured: load_imm_key raises, so nothing signs at
                  all -- never a half-and-half pair, never the fleet key

incentive_mm.py and kalshi_reads.py resolve this once, at import; every IMM
report reaches Kalshi through one of the two. Read-only, no network.

THE MIRROR (Jack 2026-12-05, imm_sibling.py): instance "b" is the IMM on a
second account beside this one. resolve(instance="b") reads

    IMM_B_KALSHI_API_KEY_ID        the mirror account's API key id
    IMM_B_KALSHI_PRIVATE_KEY_PATH  that key's private key (PEM) file

the same way (process env, then HKCU), with NO fallback: neither set, one
set, or a key id that is the primary's or the fleet's is an error, and
load_imm_key raises. The mirror never signs as anything but its own key.
"""

import os
import sys
from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, Optional

FLEET_KEY_ID_DEFAULT = "c3204983-77fc-491b-99f7-136600698178"
KEY_ID_VAR = "IMM_KALSHI_API_KEY_ID"
KEY_PATH_VAR = "IMM_KALSHI_PRIVATE_KEY_PATH"
PRIMARY = "a"


def instance_vars(instance: str):
    """(key id var, key path var) of an instance: the primary's are the
    IMM_KALSHI_* pair, instance "b"'s IMM_B_KALSHI_*."""
    if instance == PRIMARY:
        return KEY_ID_VAR, KEY_PATH_VAR
    x = instance.upper()
    return f"IMM_{x}_KALSHI_API_KEY_ID", f"IMM_{x}_KALSHI_PRIVATE_KEY_PATH"


@dataclass(frozen=True)
class Account:
    key_id: str
    key_path: Optional[str]          # None = the fleet key, found the fleet's way
    source: str                      # for the startup log line
    error: Optional[str] = None      # set = half-configured; load_imm_key raises

    @property
    def is_imm(self) -> bool:
        """True when the IMM override is set at all, even half-set: the
        caller must then load through load_imm_key and never fall back."""
        return self.key_path is not None or self.error is not None


def fleet_key_id(environ: Optional[Mapping[str, str]] = None) -> str:
    """The key id every fleet bot signs with."""
    env = os.environ if environ is None else environ
    return env.get("KALSHI_API_KEY_ID", FLEET_KEY_ID_DEFAULT)


def user_env(name: str) -> Optional[str]:
    """HKCU\\Environment\\<name> as a new process would see it (REG_EXPAND_SZ
    expanded); None off Windows, when unset, or on any registry error."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, kind = winreg.QueryValueEx(key, name)
        if not isinstance(value, str):
            return None
        if kind == winreg.REG_EXPAND_SZ:
            value = winreg.ExpandEnvironmentStrings(value)
        return value
    except OSError:
        return None


def resolve(environ: Optional[Mapping[str, str]] = None,
            read_user_env: Optional[Callable[[str], Optional[str]]] = None,
            instance: str = PRIMARY) -> Account:
    """The account the IMM signs as (see the module docstring); `instance`
    "b" is the mirror's, which never falls back."""
    env = os.environ if environ is None else environ
    read_user = user_env if read_user_env is None else read_user_env
    if instance != PRIMARY:
        return _resolve_mirror(env, read_user, instance)
    found: Dict[str, str] = {}
    origins: List[str] = []
    for name in (KEY_ID_VAR, KEY_PATH_VAR):
        value, origin = (env.get(name) or "").strip(), "env"
        if not value:
            value, origin = (read_user(name) or "").strip(), "HKCU"
        if value:
            found[name] = value
            origins.append(origin)
    if not found:
        return Account(fleet_key_id(env), None, "fleet key")
    if len(found) == 1:
        have = next(iter(found))
        missing = KEY_PATH_VAR if have == KEY_ID_VAR else KEY_ID_VAR
        return Account(found.get(KEY_ID_VAR, ""), None, "IMM key, half-set",
                       error=f"{have} is set but {missing} is not -- set both "
                             f"or neither")
    return Account(found[KEY_ID_VAR], found[KEY_PATH_VAR],
                   "IMM key from " + "+".join(sorted(set(origins))))


def _resolve_mirror(env: Mapping[str, str], read_user: Callable[[str], Optional[str]],
                    instance: str) -> Account:
    """A mirror instance's account: both of its vars, or an error."""
    id_var, path_var = instance_vars(instance)
    found: Dict[str, str] = {}
    origins: List[str] = []
    for name in (id_var, path_var):
        value, origin = (env.get(name) or "").strip(), "env"
        if not value:
            value, origin = (read_user(name) or "").strip(), "HKCU"
        if value:
            found[name] = value
            origins.append(origin)
    label = f"instance {instance} key"
    if len(found) < 2:
        missing = [n for n in (id_var, path_var) if n not in found]
        return Account(found.get(id_var, ""), None, f"{label}, unset",
                       error=f"instance {instance} needs both {id_var} and {path_var}; "
                             f"{' and '.join(missing)} not set -- it never signs as "
                             f"another account's key")
    key_id = found[id_var]
    primary = resolve(env, read_user)
    if key_id in (primary.key_id, fleet_key_id(env)):
        return Account(key_id, None, f"{label}, the primary's",
                       error=f"{id_var} is the primary's or the fleet's key id "
                             f"({key_id[:8]}...): the mirror needs its own account")
    return Account(key_id, found[path_var],
                   f"{label} from " + "+".join(sorted(set(origins))))


def load_imm_key(account: Account):
    """The IMM account's private key. Raises on a half-set account, a missing
    file or an unreadable key; the caller must not fall back to the fleet."""
    if account.error:
        raise RuntimeError(f"IMM Kalshi account misconfigured: {account.error}")
    if not account.key_path:
        raise RuntimeError("IMM Kalshi account not configured: "
                           f"{KEY_ID_VAR} / {KEY_PATH_VAR} are unset")
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives import serialization
    with open(account.key_path, "rb") as f:
        return serialization.load_pem_private_key(f.read(), password=None,
                                                  backend=default_backend())
