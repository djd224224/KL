' THE MIRROR's hidden launcher (2026-12-05, MIRROR_RUNBOOK.md): the same
' wrapper as run_incentive_mm_hidden.vbs -- no console window to close by
' accident, and it WAITS on the launcher, so task 'KL incentive_mm b' stays
' Running exactly as long as the launcher lives -- for
' run_incentive_mm.ps1 -Probe -Instance b: the same code and launcher env as
' the primary, on the second Kalshi account. restart_imm.ps1 and
' watchdog_imm_guard.ps1 tell this chain from A's by this file's name,
' "-Instance b" and "--instance b".
' Usage: wscript.exe //B run_incentive_mm_b_hidden.vbs
Dim sh, cmd
Set sh = CreateObject("WScript.Shell")
cmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File " & _
      """C:\Users\jackd\Documents\KL\run_incentive_mm.ps1"" -Probe -Instance b"
WScript.Quit sh.Run(cmd, 0, True)
