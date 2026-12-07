' The weekly clock-shift test sweep with NO console window. It runs as task
' "KL clock-sweep", Sundays 22:00 ET (register_clock_sweep.ps1).
' It runs `python -m clock_sweep.sweep run` from the repo and WAITS for it, so the
' task stays Running while the sweep lives. IgnoreNew keeps it single, and so does
' the sweep's own lock.
' Its output is appended to KL\run-logs\clock-sweep\sweep-task.log.
' The exit code is passed through:
'   0 = complete;
'   2 = another sweep holds the lock;
'   3 = stopped or failed (the report says why).
' Added 2026-12-06. Registered only on Jack's yes.
Dim sh
Set sh = CreateObject("WScript.Shell")
WScript.Quit sh.Run("cmd.exe /c ""set PYTHONPATH=C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages&& cd /d C:\Users\jackd\Documents\KL&& C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe -m clock_sweep.sweep run >> C:\Users\jackd\Documents\KL\run-logs\clock-sweep\sweep-task.log 2>&1""", 0, True)
