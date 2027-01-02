' POLYMARKET CODE WATCH with NO console window (Task Scheduler "KL polymarket code-watch", every
' 2 min; register_polymarket_code_watch.ps1). polymarket_code_watch.py keeps a copy of the code the
' Polymarket bot quotes on and puts it back when new code stops the quoting (Jack 2027-01-02: "Yes";
' its own notes say when it does not).
' Console: run-logs\polymarket-imm\fair-test\code-watch-last.txt (this run's, overwritten); tracebacks
' append to run-logs\polymarket-imm\fair-test\code-watch-task.log (empty while healthy). What it did:
' run-logs\polymarket-imm\fair-test\code-watch.log.
' Waits, so the task's time limit applies, and passes the exit code on to Last Run Result:
' 0 nothing to do, 1 the running code could not be copied (or a crash), 4 the old code is back and
' quotes, 6 the bot is NOT quoting.
' Remove: Unregister-ScheduledTask -TaskName 'KL polymarket code-watch' -Confirm:$false
Dim sh
Set sh = CreateObject("WScript.Shell")
WScript.Quit sh.Run("cmd.exe /c ""set PYTHONIOENCODING=utf-8&& set PYTHONPATH=C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages&& cd /d C:\Users\jackd\Documents\KL&& C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe polymarket_code_watch.py tick > run-logs\polymarket-imm\fair-test\code-watch-last.txt 2>> run-logs\polymarket-imm\fair-test\code-watch-task.log""", 0, True)
