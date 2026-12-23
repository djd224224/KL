' Runs run_kxhigh_rain_size_readout.ps1 (the weather bot's six-week rain-day
' sizing readout, Task Scheduler "KL kxhigh-rain-size-readout", 2027-01-13)
' with NO visible console window. Passes its arguments on (-NoEmail for a
' test), waits, so the task's execution time limit still applies, and hands
' the exit code to Task Scheduler's Last Run Result.
Dim sh, i, a
Set sh = CreateObject("WScript.Shell")
a = ""
For i = 0 To WScript.Arguments.Count - 1
    a = a & " " & WScript.Arguments(i)
Next
WScript.Quit sh.Run("powershell.exe -NoProfile -ExecutionPolicy Bypass -File ""C:\Users\jackd\Documents\KL\run_kxhigh_rain_size_readout.ps1""" & a, 0, True)
