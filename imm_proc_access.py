"""imm_proc_access.py -- THE BOT'S CHAIN STAYS READABLE AND STOPPABLE BY ITS OWN USER (2026-12-16).

WHY. Since 12/15 22:52Z 'KL incentive_mm' runs S4U ("run whether user is logged on or not",
register_imm_boot_trigger.ps1, so the box recovers from a reboot with nobody logged on). The
whole launcher chain -- the task's wscript, the launcher powershell, its cmd shim, the bot
python -- now starts in session 0 under an S4U logon, and processes of that logon grant
nothing to the same user's desktop logon. MEASURED 12/16 from a normal PowerShell on the box:
the chain's names, pids, parents and creation dates still list (Win32_Process), but every
command line reads empty, Get-Process cannot read a start time, and no handle opens. Every
script that finds the bot by its command line went blind at once:
  - restart_imm.ps1 logged "no incentive_mm process found - nothing to kill" and exited 0, so
    kl_ship's landing of e9341b8 (12/16 13:52:54Z) read OK while the bot ran the old code;
  - its -Task mode would stop the task without the handoff, sweep a chain it can't see and
    start a fresh task beside whatever survived;
  - imm_health_alert read every probe as "restarting ... python coming back" (183 probes,
    12/15 22:50Z - 12/16 14:20Z, against "alive" before);
  - memguard lost the bot's RAM line (its samples' imm = null since the switch);
  - the 15-minute watchdog's guard against starting the task beside a live chain can't see it.

THE FIX. At a live start the bot adds one entry to the access list of its own process and of
each process of its launcher chain above it (cmd, powershell, wscript; it stops at the first
parent of any other kind, the Task Scheduler's svchost): its own user may read and stop them --
query (limited and full), read memory (the command line), terminate, synchronize, read the
access list. Every process started at the desktop already gives its user all of that and more;
no other account gets anything. The bot owns these processes, so it may change their access
lists. The scripts then see and stop the chain exactly as they did before 12/15, unchanged.

WHAT IS NOT MEASURED YET. A process's integrity level can still refuse a read or a stop that the
access list allows. A Limited task's token should be medium, like the desktop's, but nothing on
the box has measured it: the first live start after this lands is the check (from a normal
PowerShell, a command line that reads again). test_imm_proc_access measures the access-list half
on a real process.

IMM_CHAIN_ACCESS=0 turns it off. Never raises: a failed grant is logged and the bot runs on.
"""
import ctypes
import os
import sys
from typing import Callable, List, Optional, Tuple

ENABLE = os.environ.get("IMM_CHAIN_ACCESS", "1") != "0"

# read and stop, nothing else: PROCESS_QUERY_LIMITED_INFORMATION 0x1000, PROCESS_QUERY_INFORMATION
# 0x0400, PROCESS_VM_READ 0x0010 (the command line), PROCESS_TERMINATE 0x0001, SYNCHRONIZE
# 0x00100000, READ_CONTROL 0x00020000
ACCESS = 0x1000 | 0x0400 | 0x0010 | 0x0001 | 0x00100000 | 0x00020000
# the launcher chain above the bot python (restart_imm.ps1's Get-ImmChain ranks)
CHAIN_NAMES = ("cmd.exe", "powershell.exe", "pwsh.exe", "wscript.exe")
CHAIN_MAX = 6

READ_CONTROL, WRITE_DAC = 0x00020000, 0x00040000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SE_KERNEL_OBJECT, DACL_SECURITY_INFORMATION = 6, 4
GRANT_ACCESS, SET_ACCESS, NO_INHERITANCE = 1, 2, 0
TRUSTEE_IS_SID, TRUSTEE_IS_USER, NO_MULTIPLE_TRUSTEE = 0, 1, 0
TOKEN_QUERY, TOKEN_USER_CLASS = 0x0008, 1
ACCESS_ALLOWED_ACE_TYPE, ACL_SIZE_INFORMATION_CLASS = 0, 2

Row = Tuple[int, str, Optional[str]]          # (pid, name, error or None)


class _TRUSTEE_W(ctypes.Structure):
    _fields_ = [("pMultipleTrustee", ctypes.c_void_p),
                ("MultipleTrusteeOperation", ctypes.c_int),
                ("TrusteeForm", ctypes.c_int),
                ("TrusteeType", ctypes.c_int),
                ("ptstrName", ctypes.c_void_p)]


class _EXPLICIT_ACCESS_W(ctypes.Structure):
    _fields_ = [("grfAccessPermissions", ctypes.c_ulong),
                ("grfAccessMode", ctypes.c_int),
                ("grfInheritance", ctypes.c_ulong),
                ("Trustee", _TRUSTEE_W)]


class _ACL_SIZE_INFORMATION(ctypes.Structure):
    _fields_ = [("AceCount", ctypes.c_ulong),
                ("AclBytesInUse", ctypes.c_ulong),
                ("AclBytesFree", ctypes.c_ulong)]


_api = None


def _win():
    """kernel32 + advapi32 with their signatures (64-bit handles), once."""
    global _api
    if _api is None:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        a = ctypes.WinDLL("advapi32", use_last_error=True)
        vp, ul, ui = ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int
        k.OpenProcess.argtypes, k.OpenProcess.restype = [ul, ui, ul], vp
        k.CloseHandle.argtypes, k.CloseHandle.restype = [vp], ui
        k.GetCurrentProcess.argtypes, k.GetCurrentProcess.restype = [], vp
        k.LocalFree.argtypes, k.LocalFree.restype = [vp], vp
        a.OpenProcessToken.argtypes, a.OpenProcessToken.restype = [vp, ul, ctypes.POINTER(vp)], ui
        a.GetTokenInformation.argtypes = [vp, ui, vp, ul, ctypes.POINTER(ul)]
        a.GetTokenInformation.restype = ui
        a.GetSecurityInfo.argtypes = [vp, ui, ul, ctypes.POINTER(vp), ctypes.POINTER(vp),
                                      ctypes.POINTER(vp), ctypes.POINTER(vp), ctypes.POINTER(vp)]
        a.GetSecurityInfo.restype = ul
        a.SetSecurityInfo.argtypes = [vp, ui, ul, vp, vp, vp, vp]
        a.SetSecurityInfo.restype = ul
        a.SetEntriesInAclW.argtypes = [ul, ctypes.POINTER(_EXPLICIT_ACCESS_W), vp, ctypes.POINTER(vp)]
        a.SetEntriesInAclW.restype = ul
        a.GetAclInformation.argtypes = [vp, vp, ul, ui]
        a.GetAclInformation.restype = ui
        a.GetAce.argtypes, a.GetAce.restype = [vp, ul, ctypes.POINTER(vp)], ui
        a.EqualSid.argtypes, a.EqualSid.restype = [vp, vp], ui
        a.ConvertStringSidToSidW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(vp)]
        a.ConvertStringSidToSidW.restype = ui
        _api = (k, a)
    return _api


def user_sid():
    """(buffer, SID pointer) of this process's own user; the buffer keeps the SID alive."""
    k, a = _win()
    tok = ctypes.c_void_p()
    if not a.OpenProcessToken(k.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(tok)):
        raise OSError(f"OpenProcessToken: error {ctypes.get_last_error()}")
    try:
        need = ctypes.c_ulong(0)
        a.GetTokenInformation(tok, TOKEN_USER_CLASS, None, 0, ctypes.byref(need))
        buf = ctypes.create_string_buffer(need.value)
        if not a.GetTokenInformation(tok, TOKEN_USER_CLASS, buf, need, ctypes.byref(need)):
            raise OSError(f"GetTokenInformation: error {ctypes.get_last_error()}")
        # TOKEN_USER = SID_AND_ATTRIBUTES {PSID Sid; DWORD Attributes}: the SID sits in buf
        return buf, ctypes.c_void_p.from_buffer(buf).value
    finally:
        k.CloseHandle(tok)


def _set_dacl_entry(pid: int, sid_ptr, access: int, mode: int, keep_old: bool) -> Optional[str]:
    """Merge (GRANT_ACCESS on the old list) or replace (SET_ACCESS, keep_old False) the access
    list of process `pid` with one entry for the SID at `sid_ptr`. None = done, else why not."""
    k, a = _win()
    h = k.OpenProcess(READ_CONTROL | WRITE_DAC, 0, int(pid))
    if not h:
        return f"OpenProcess: error {ctypes.get_last_error()}"
    sd, new = ctypes.c_void_p(), ctypes.c_void_p()
    try:
        old = ctypes.c_void_p()
        if keep_old:
            rc = a.GetSecurityInfo(h, SE_KERNEL_OBJECT, DACL_SECURITY_INFORMATION, None, None,
                                   ctypes.byref(old), None, ctypes.byref(sd))
            if rc:
                return f"GetSecurityInfo: error {rc}"
        ea = _EXPLICIT_ACCESS_W()
        ea.grfAccessPermissions, ea.grfAccessMode, ea.grfInheritance = access, mode, NO_INHERITANCE
        ea.Trustee.MultipleTrusteeOperation = NO_MULTIPLE_TRUSTEE
        ea.Trustee.TrusteeForm, ea.Trustee.TrusteeType = TRUSTEE_IS_SID, TRUSTEE_IS_USER
        ea.Trustee.ptstrName = sid_ptr
        rc = a.SetEntriesInAclW(1, ctypes.byref(ea), old if keep_old else None, ctypes.byref(new))
        if rc:
            return f"SetEntriesInAcl: error {rc}"
        rc = a.SetSecurityInfo(h, SE_KERNEL_OBJECT, DACL_SECURITY_INFORMATION, None, None, new, None)
        if rc:
            return f"SetSecurityInfo: error {rc}"
        return None
    finally:
        if new.value:
            k.LocalFree(new)
        if sd.value:
            k.LocalFree(sd)
        k.CloseHandle(h)


def grant(pid: int, access: int = ACCESS) -> Optional[str]:
    """Add `access` for this process's own user to the access list of process `pid`, keeping
    every entry already there. None = done, else why not. Never raises."""
    if sys.platform != "win32":
        return "not Windows"
    try:
        buf, sid = user_sid()
        return _set_dacl_entry(pid, sid, access, GRANT_ACCESS, keep_old=True)
    except Exception as e:  # noqa: BLE001 -- the bot's start must never fail on this
        return f"{type(e).__name__}: {str(e)[:120]}"


def allowed_mask(pid: int) -> Optional[int]:
    """The rights process `pid`'s access list allows this process's own user (the OR of its
    allow entries for that SID); None when the list can't be read."""
    if sys.platform != "win32":
        return None
    try:
        k, a = _win()
        buf, sid = user_sid()
        h = k.OpenProcess(READ_CONTROL, 0, int(pid))
        if not h:
            return None
        dacl, sd = ctypes.c_void_p(), ctypes.c_void_p()
        try:
            if a.GetSecurityInfo(h, SE_KERNEL_OBJECT, DACL_SECURITY_INFORMATION, None, None,
                                 ctypes.byref(dacl), None, ctypes.byref(sd)):
                return None
            info = _ACL_SIZE_INFORMATION()
            if not dacl.value or not a.GetAclInformation(dacl, ctypes.byref(info), ctypes.sizeof(info),
                                                         ACL_SIZE_INFORMATION_CLASS):
                return None
            mask = 0
            for i in range(info.AceCount):
                ace = ctypes.c_void_p()
                if not a.GetAce(dacl, i, ctypes.byref(ace)):
                    continue
                # ACCESS_ALLOWED_ACE: header (type, flags, size) 4 bytes, mask 4, then the SID
                if ctypes.c_ubyte.from_address(ace.value).value != ACCESS_ALLOWED_ACE_TYPE:
                    continue
                if a.EqualSid(ace.value + 8, sid):
                    mask |= ctypes.c_ulong.from_address(ace.value + 4).value
            return mask
        finally:
            if sd.value:
                k.LocalFree(sd)
            k.CloseHandle(h)
    except Exception:  # noqa: BLE001
        return None


def chain(proc=None) -> List[Tuple[int, str]]:
    """[(pid, name)]: this process (or psutil-like `proc`), then each parent while it is a
    process of the launcher chain (CHAIN_NAMES), at most CHAIN_MAX in all."""
    if proc is None:
        import psutil
        proc = psutil.Process(os.getpid())

    def name(p) -> str:
        try:
            return str(p.name())
        except Exception:  # noqa: BLE001
            return "?"
    out = [(int(proc.pid), name(proc))]
    cur = proc
    while len(out) < CHAIN_MAX:
        try:
            par = cur.parent()
        except Exception:  # noqa: BLE001
            break
        if par is None or name(par).lower() not in CHAIN_NAMES:
            break
        out.append((int(par.pid), name(par)))
        cur = par
    return out


def open_chain(proc=None, *, chain_fn: Optional[Callable] = None,
               grant_fn: Optional[Callable[[int], Optional[str]]] = None) -> List[Row]:
    """Grant this process's own user read + stop on every process of the bot's chain.
    [(pid, name, error or None)]; [] when off, not on Windows, or the chain can't be read.
    Never raises."""
    if not ENABLE or (grant_fn is None and sys.platform != "win32"):
        return []
    try:
        procs = (chain_fn or chain)(proc)
    except Exception as e:  # noqa: BLE001 -- psutil missing, or this process unreadable
        return [(os.getpid(), "python", f"the chain could not be read: {type(e).__name__}: {e}")]
    g = grant_fn or grant
    return [(pid, nm, g(pid)) for pid, nm in procs]


def summary(rows: List[Row]) -> str:
    """The bot's log line for open_chain's rows."""
    if not rows:
        return ("chain access: off (IMM_CHAIN_ACCESS=0)" if not ENABLE
                else "chain access: nothing to do here")
    ok = [f"{nm} {pid}" for pid, nm, err in rows if err is None]
    bad = [f"{nm} {pid} ({err})" for pid, nm, err in rows if err is not None]
    line = ""
    if ok:
        line = "chain access: its own user may read and stop " + ", ".join(ok)
    if bad:
        line = (line + "; " if line else "") + "! not granted: " + ", ".join(bad)
    return line
