' THE FOOT TRAFFIC LONGSHOT TRIAL's daily email with NO console flash (task
' "KL imm ca-trial-report", 08:45 local, 2026-12-11 to 2026-12-17). send_cheap_report.py
' --trial: yesterday's modelled rewards vs fills on the trial's markets, the running total
' since it started, KEEP / WATCH / STOP, and the $300 trial stop. Added 2026-12-10 (Jack:
' "1-2c only", to "Build it at up to 5c, $50 a market, with the $300 trial stop?").
' Remove: Unregister-ScheduledTask -TaskName 'KL imm ca-trial-report' -Confirm:$false
Dim sh
Set sh = CreateObject("WScript.Shell")
sh.Run "cmd.exe /c ""set PYTHONPATH=C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages&& """"C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe"""" """"C:\Users\jackd\Documents\KL\send_cheap_report.py"""" --trial >> """"C:\Users\jackd\Documents\KL\run-logs\incentive-mm\ca-trial-report-task.log"""" 2>&1""", 0, True
