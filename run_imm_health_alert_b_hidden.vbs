' The MIRROR's liveness alerter (2026-12-05, MIRROR_RUNBOOK.md), every 5 min
' like A's (run_imm_health_alert_hidden.vbs), read-only the same way:
' IMM_INSTANCE=b points imm_health_alert.py at the mirror -- its status dir,
' task 'KL incentive_mm b', its python, its own account's shard cash -- and
' every subject starts "[mirror b]". Task 'KL imm health-alert b'
' (register_imm_b.ps1).
Dim sh
Set sh = CreateObject("WScript.Shell")
sh.Run "cmd.exe /c ""set PYTHONPATH=C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages&& set IMM_INSTANCE=b&& """"C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe"""" """"C:\Users\jackd\Documents\KL\imm_health_alert.py"""" >> """"C:\Users\jackd\Documents\KL\run-logs\incentive-mm-b\health-alert.log"""" 2>&1""", 0, True
