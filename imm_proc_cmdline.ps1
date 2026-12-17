# THE COMMAND LINE WMI CAN'T READ (Jack 2026-12-17: "Build it").
#
# Since 12/15 22:52Z the bot's task runs S4U in session 0. At its live start the bot grants its
# own user query, read and terminate rights on its chain (imm_proc_access.py, live 12/16 20:51Z).
# Measured from a normal (Medium) shell right after: query-limited, terminate and synchronize
# open; query-information, vm-read and read-control are denied. That split is Windows' no-read-up
# rule, so the bot runs above this shell's integrity level and no permission entry can lift it.
# WMI (Win32_Process.CommandLine) reads the command line out of the process's memory (vm-read),
# so it still reads EMPTY. Every tool that finds the bot by its command line through WMI stayed
# blind: restart_imm.ps1 (and imm_planned_reboot.ps1 through it), watchdog_imm_guard.ps1 and
# imm_health_alert.py.
#
# Windows 8.1+ hands the command line to a query-limited handle too
# (NtQueryInformationProcess, ProcessCommandLineInformation = 60), which is how psutil read the
# bot's from the same shell on 12/16. Add-QueryLimitedCommandLines fills that in for a chain
# process (python, cmd, powershell, pwsh, wscript) whose WMI command line reads empty; every
# other row passes through untouched. A process that still can't be read (one started before
# its bot python granted access, or an S4U chain with IMM_CHAIN_ACCESS=0) stays empty, and the
# callers keep treating an empty python as "can't see", never as "no bot".
#
# Off: IMM_CMDLINE_FALLBACK=0 in the environment the tool runs in (the rows come back as WMI
# read them). Dot-sourced by restart_imm.ps1, watchdog_imm_guard.ps1 and imm_health_alert.py's
# probe; test_imm_proc_cmdline.py reproduces the blind case on a real process. A caller's
# PowerShell must allow scripts: Windows PowerShell 5.1 on this box has no policy set (so
# Restricted) and refuses the dot-source, leaving every row as WMI read it -- the tasks pass
# -ExecutionPolicy Bypass, and so does imm_health_alert.py's _ps since this change.

function Get-QueryLimitedCommandLine([int]$ProcessId) {
    # The command line of $ProcessId read through a query-limited handle; $null when it can't be
    # read (gone, no access, or the reader would not compile). Never throws.
    if ($ProcessId -le 0) { return $null }
    if (-not ('KlQueryLimitedCmdline' -as [type])) {
        try {
            Add-Type -ErrorAction Stop -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class KlQueryLimitedCmdline {
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool CloseHandle(IntPtr handle);
    [DllImport("ntdll.dll")]
    static extern int NtQueryInformationProcess(IntPtr handle, int infoClass, IntPtr info,
                                                int length, out int returned);
    public static string Read(int pid) {
        IntPtr h = OpenProcess(0x1000, false, pid);          // PROCESS_QUERY_LIMITED_INFORMATION
        if (h == IntPtr.Zero) return null;
        try {
            int need;
            NtQueryInformationProcess(h, 60, IntPtr.Zero, 0, out need);  // its size first
            if (need <= 0 || need > 1048576) return null;
            IntPtr buf = Marshal.AllocHGlobal(need);
            try {
                if (NtQueryInformationProcess(h, 60, buf, need, out need) != 0) return null;
                int bytes = Marshal.ReadInt16(buf) & 0xFFFF;             // UNICODE_STRING.Length
                IntPtr text = Marshal.ReadIntPtr(buf, IntPtr.Size);       // .Buffer
                if (bytes == 0 || text == IntPtr.Zero) return null;
                return Marshal.PtrToStringUni(text, bytes / 2);
            } finally { Marshal.FreeHGlobal(buf); }
        } finally { CloseHandle(h); }
    }
}
"@
        } catch { return $null }
    }
    try { return [KlQueryLimitedCmdline]::Read($ProcessId) } catch { return $null }
}

function Add-QueryLimitedCommandLines($Rows) {
    # $Rows as WMI read them, with each chain process's empty command line filled in from a
    # query-limited read (a copy of that row; the others are the rows themselves).
    if ($env:IMM_CMDLINE_FALLBACK -eq '0') { return @($Rows) }
    @(foreach ($r in @($Rows)) {
        if ($null -eq $r -or [string]$r.CommandLine -or
                [string]$r.Name -notmatch '^(python[\w.]*|cmd\.exe|powershell\.exe|pwsh\.exe|wscript\.exe)$') {
            $r
            continue
        }
        $cl = Get-QueryLimitedCommandLine ([int]$r.ProcessId)
        if (-not $cl) { $r; continue }
        $copy = [ordered]@{}
        foreach ($p in $r.PSObject.Properties) {
            if ($p.MemberType -in @('Property', 'NoteProperty')) { $copy[$p.Name] = $p.Value }
        }
        $copy['CommandLine'] = $cl
        [pscustomobject]$copy
    })
}
