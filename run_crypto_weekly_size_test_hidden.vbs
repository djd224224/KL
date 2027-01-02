' Runs crypto_weekly_size_test.py --check (the weekly small coins' size test:
' its P&L, its $100 stop, its readout; Task Scheduler "KL
' crypto-weekly-size-test", every 15 minutes) with NO visible console window.
' Output goes to run-logs\crypto-updown\weekly_size_test_task.log. Waits, so the
' task's time limit applies, and hands on the exit code.
Dim sh, repo, py
Set sh = CreateObject("WScript.Shell")
repo = "C:\Users\jackd\Documents\KL"
py = "C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe"
sh.CurrentDirectory = repo
WScript.Quit sh.Run("cmd.exe /c ""set PYTHONPATH=C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages&& set PYTHONIOENCODING=utf-8&& """ & py & """ """ & repo & "\crypto_weekly_size_test.py"" --check >> """ & repo & "\run-logs\crypto-updown\weekly_size_test_task.log"" 2>&1""", 0, True)
