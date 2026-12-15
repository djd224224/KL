' THE LONGSHOT TRIAL's lister with NO console flash (task "KL ls-trial", every 15 min
' until 2027-01-01 01:00 local). ca_ft_trial.py --trial ls --write rewrites
' run-logs\incentive-mm\longshot_trial.json: one 1-2c rung on the longshot side of each
' KXTRUMPADMINLEAVE / KXHEADLINE market the bot sits out (mid outside 5-90c), at most $50 a
' market, decided markets skipped (a result, a close within 7 days, out of the band since
' 24 h ago, a 5c move in 24 h); the bot hot-loads it and stops its rungs at its own $300.
' From 2027-01-01 05:00Z the list is empty. Added 2026-12-14 (Jack: "Yes, build it", to
' "Should I build a second longshot trial on the departures and headliner series (1-2c,
' $50 a market, its own $300 stop, skipping markets already decided)?").
' Remove: Unregister-ScheduledTask -TaskName 'KL ls-trial' -Confirm:$false
Dim sh
Set sh = CreateObject("WScript.Shell")
sh.Run "cmd.exe /c ""set PYTHONPATH=C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages&& """"C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe"""" """"C:\Users\jackd\Documents\KL\ca_ft_trial.py"""" --trial ls --write >> """"C:\Users\jackd\Documents\KL\run-logs\ls-trial\lister-task.log"""" 2>&1""", 0, True
