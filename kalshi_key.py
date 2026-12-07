#!/usr/bin/env python3
"""WHICH KEY ID GOES WITH A KALSHI KEY, AND HOW IT SIGNS (Jack 2026-12-07:
"rotate Kalshi API key ... make sure clean handover with no lost quoting time
/ breakage on reporting").

A key file may name its own API key id on a line before the PEM block:

    Kalshi-Key-Id: 01234567-89ab-cdef-0123-456789abcdef
    <the PEM block, its BEGIN line next>

PEM loaders skip text outside the block, so every bot loads such a file as it
always has. The shared client (KalshiClientsBaseV2ApiKey_FIXED.ExchangeClient)
then asks key_id_for(private_key, key_id): when one of the places a bot finds
its key holds THIS key (the same public key) and names an id, that id is the
one sent, whatever id the caller passed. The id travels with the key: one file
swap on the box, or one GitHub secret, moves every bot to a new key, and no
process can pair a new key with an old id -- whatever environment it started
under. A key no source names keeps the caller's id, exactly as before.

The places looked at, each only if it exists: KALSHI_PRIVATE_KEY (PEM text or
its base64) and KALSHI_PRIVATE_KEY_B64; the files at KALSHI_PRIVATE_KEY_PATH,
IMM_KALSHI_PRIVATE_KEY_PATH and IMM_B_KALSHI_PRIVATE_KEY_PATH (the process
environment, then HKCU\\Environment); Lisa_Kalshi.txt and
kalshi_private_key.pem in the working directory and beside this module (the
GitHub workflows write their secret there); the box's Downloads copy. Files
are read only while they name an id, and cached by (mtime, size).

Kalshi keys are RSA (RSA-PSS, SHA-256, salt = digest length) or Ed25519 (the
message signed as it is): sign() signs with either. Never logs key material.
"""

import base64
import os
import re
import sys
import threading
from typing import Dict, Iterator, List, Optional, Tuple

ID_LINE = re.compile(
    rb"^[ \t]*Kalshi-Key-Id:[ \t]*([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-"
    rb"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})[ \t]*\r?$", re.M)
PATH_VARS = ("KALSHI_PRIVATE_KEY_PATH", "IMM_KALSHI_PRIVATE_KEY_PATH",
             "IMM_B_KALSHI_PRIVATE_KEY_PATH")
TEXT_VARS = ("KALSHI_PRIVATE_KEY", "KALSHI_PRIVATE_KEY_B64")
FILE_NAMES = ("Lisa_Kalshi.txt", "kalshi_private_key.pem")
LOCAL_KEY_DEFAULT = "C:/Users/jackd/Downloads/Lisa_Kalshi.txt"
MAX_KEY_FILE_BYTES = 64 * 1024
HERE = os.path.dirname(os.path.abspath(__file__))

_lock = threading.Lock()
_file_cache: Dict[str, Tuple[Tuple[float, int], Optional[bytes]]] = {}
_pub_cache: Dict[bytes, Optional[bytes]] = {}


def named_id(blob: Optional[bytes]) -> Optional[str]:
    """The key id a key blob names on a "Kalshi-Key-Id:" line before its PEM
    block (lower case), else None."""
    if not blob:
        return None
    head = blob.split(b"-----BEGIN", 1)[0]
    m = ID_LINE.search(head)
    return m.group(1).decode("ascii").lower() if m else None


def _is_key(obj) -> bool:
    """A real private key object of a type Kalshi takes (never a test double)."""
    try:
        from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
    except Exception:  # noqa: BLE001
        return False
    return isinstance(obj, (rsa.RSAPrivateKey, ed25519.Ed25519PrivateKey))


def public_der(private_key) -> Optional[bytes]:
    """The key's public half (SubjectPublicKeyInfo DER), else None."""
    if not _is_key(private_key):
        return None
    try:
        from cryptography.hazmat.primitives import serialization
        return private_key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    except Exception:  # noqa: BLE001
        return None


def _blob_public_der(blob: bytes) -> Optional[bytes]:
    """The public half of the key in a PEM blob (cached by content), else None."""
    with _lock:
        if blob in _pub_cache:
            return _pub_cache[blob]
    pub = None
    try:
        from cryptography.hazmat.primitives import serialization
        pub = public_der(serialization.load_pem_private_key(blob, password=None))
    except Exception:  # noqa: BLE001
        pub = None
    with _lock:
        if len(_pub_cache) > 32:
            _pub_cache.clear()
        _pub_cache[blob] = pub
    return pub


def _user_env(name: str) -> Optional[str]:
    """HKCU\\Environment\\<name> (expanded), else None; never raises."""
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


def _text_blob(value: str) -> Optional[bytes]:
    """A key held in an env var: PEM text as it is, else its base64."""
    v = (value or "").strip()
    if not v:
        return None
    if "PRIVATE KEY" in v:
        return v.encode("utf-8")
    try:
        return base64.b64decode(v)
    except Exception:  # noqa: BLE001
        return None


def _file_blob(path: str) -> Optional[bytes]:
    """A key file's bytes when it names an id (cached by mtime + size), else None."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    stamp = (st.st_mtime, st.st_size)
    with _lock:
        hit = _file_cache.get(path)
        if hit is not None and hit[0] == stamp:
            return hit[1]
    blob = None
    if 0 < st.st_size <= MAX_KEY_FILE_BYTES:
        try:
            with open(path, "rb") as fh:
                data = fh.read(MAX_KEY_FILE_BYTES + 1)
            blob = data if named_id(data) else None
        except OSError:
            blob = None
    with _lock:
        _file_cache[path] = (stamp, blob)
    return blob


def candidate_paths(environ=None, read_user_env=None) -> List[str]:
    """Every key file a bot here may load from, in order, each once."""
    env = os.environ if environ is None else environ
    read_user = _user_env if read_user_env is None else read_user_env
    out: List[str] = []
    for name in PATH_VARS:
        for v in (env.get(name), read_user(name)):
            if v and v.strip():
                out.append(v.strip())
    for d in (os.getcwd(), HERE):
        for fn in FILE_NAMES:
            out.append(os.path.join(d, fn))
    out.append(LOCAL_KEY_DEFAULT)
    seen, uniq = set(), []
    for p in out:
        k = os.path.normcase(os.path.abspath(p))
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def _named_blobs(environ=None, read_user_env=None) -> Iterator[bytes]:
    env = os.environ if environ is None else environ
    for name in TEXT_VARS:
        blob = _text_blob(env.get(name) or "")
        if blob and named_id(blob):
            yield blob
    for p in candidate_paths(env, read_user_env):
        blob = _file_blob(p)
        if blob:
            yield blob


def key_id_for(private_key, key_id: str, environ=None, read_user_env=None) -> str:
    """The id to send with `private_key`: the id a key source names for this
    same key, else `key_id` (the caller's) -- see the module docstring. Never
    raises."""
    try:
        pub = public_der(private_key)
        if pub is None:
            return key_id
        for blob in _named_blobs(environ, read_user_env):
            if _blob_public_der(blob) == pub:
                return named_id(blob) or key_id
    except Exception:  # noqa: BLE001
        return key_id
    return key_id


def key_type(private_key) -> str:
    """"ed25519", "rsa" or "other" (for logs: never the key itself)."""
    try:
        from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
        if isinstance(private_key, ed25519.Ed25519PrivateKey):
            return "ed25519"
        if isinstance(private_key, rsa.RSAPrivateKey):
            return "rsa"
    except Exception:  # noqa: BLE001
        pass
    return "other"


def sign(private_key, text: str) -> str:
    """Kalshi's request signature over `text`, base64: Ed25519 signs the
    message as it is, RSA signs RSA-PSS SHA-256 with a digest-length salt."""
    message = text.encode("utf-8")
    if key_type(private_key) == "ed25519":
        return base64.b64encode(private_key.sign(message)).decode("utf-8")
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    sig = private_key.sign(message,
                           padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                                       salt_length=padding.PSS.DIGEST_LENGTH),
                           hashes.SHA256())
    return base64.b64encode(sig).decode("utf-8")
