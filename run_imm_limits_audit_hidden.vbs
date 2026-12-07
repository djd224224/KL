' IMM LIMITS AUDIT with NO console window (Task Scheduler "KL imm limits-audit", every 5 min;
' register_imm_limits_audit.ps1). imm_limits_audit.py is an independent, read-only check of
' the IMM's resting orders and positions against the limits its config files set. Added
' 2026-12-06 (Jack: "Yes, go live"). Email only, no texts: a breach seen on 2 runs >= 120 s
' apart, once; 6 failed runs in a row, once.
' Every run: run-logs\incentive-mm\limits_audit\audit_<UTC day>.jsonl + state.json.
' Console: run-logs\incentive-mm\limits-audit-last.txt (this run's, overwritten);
' tracebacks append to run-logs\incentive-mm\limits-audit-task.log (empty while healthy).
' Waits, so the task's time limit applies, and passes the exit code on to Last Run Result:
' 0 clean, 1 a confirmed breach open, 3 a failed or truncated run, 4 a crash it couldn't record.
' Remove: Unregister-ScheduledTask -TaskName 'KL imm limits-audit' -Confirm:$false
Dim sh
Set sh = CreateObject("WScript.Shell")
WScript.Quit sh.Run("cmd.exe /c ""set PYTHONIOENCODING=utf-8&& set PYTHONPATH=C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages&& cd /d C:\Users\jackd\Documents\KL&& C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe imm_limits_audit.py run --alert > run-logs\incentive-mm\limits-audit-last.txt 2>> run-logs\incentive-mm\limits-audit-task.log""", 0, True)
