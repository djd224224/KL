' THE FOOT TRAFFIC LONGSHOT TRIAL's lister with NO console flash (task "KL ca-ft-trial",
' every 15 min until 2027-02-01 01:00 local). ca_ft_trial.py --write rewrites
' run-logs\incentive-mm\ca_cheap_trial.json: one 1-2c rung on the longshot side of each Carbon
' Arc foot traffic market the bot sits out (mid outside 5-90c), at most $100 a market
' ($50 to 12/23), to 7 days before its month ends; the bot hot-loads it. From 2027-02-01 05:00Z the list is empty
' (Jack 2026-12-23 ran it on to 1/31 ET; it first ran to 12/16, then to 12/31).
' Added 2026-12-10 (Jack: "1-2c only", to "Build it at up to 5c, $50 a market, with the $300
' trial stop?").
' Remove: Unregister-ScheduledTask -TaskName 'KL ca-ft-trial' -Confirm:$false
Dim sh
Set sh = CreateObject("WScript.Shell")
sh.Run "cmd.exe /c ""set PYTHONPATH=C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages&& """"C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe"""" """"C:\Users\jackd\Documents\KL\ca_ft_trial.py"""" --write >> """"C:\Users\jackd\Documents\KL\run-logs\ca-ft-trial\lister-task.log"""" 2>&1""", 0, True
