' MEMORY GUARD with NO console window (Task Scheduler "KL memguard", every minute;
' register_memguard.ps1). memguard.py keeps a big Python job that a Claude Code session
' started from starving the bots when free RAM runs low (Jack 2026-12-08: "Yes, build it").
' Watch mode first: it measures and records what it would do, and acts on nothing.
' Every run: run-logs\memguard\samples_<UTC day>.jsonl (+ actions.jsonl, state.json).
' Console: run-logs\memguard\memguard-last.txt (this run's, overwritten); tracebacks
' append to run-logs\memguard\memguard-task.log (empty while healthy).
' Waits, so the task's time limit applies, and passes the exit code on to Last Run Result:
' 0 done, 3 the process read failed, 4 a crash it couldn't record.
' Off switch: create run-logs\memguard\OFF.
' Remove: Unregister-ScheduledTask -TaskName 'KL memguard' -Confirm:$false
Dim sh, fso
Set fso = CreateObject("Scripting.FileSystemObject")
On Error Resume Next
If Not fso.FolderExists("C:\Users\jackd\Documents\KL\run-logs\memguard") Then fso.CreateFolder "C:\Users\jackd\Documents\KL\run-logs\memguard"
On Error GoTo 0
Set sh = CreateObject("WScript.Shell")
WScript.Quit sh.Run("cmd.exe /c ""set PYTHONIOENCODING=utf-8&& set PYTHONPATH=C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages&& cd /d C:\Users\jackd\Documents\KL&& C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe memguard.py run > run-logs\memguard\memguard-last.txt 2>> run-logs\memguard\memguard-task.log""", 0, True)
