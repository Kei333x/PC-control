@echo off
set "PCCONTROL=%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command "Start-Process pythonw -ArgumentList ('\"' + $env:PCCONTROL + 'monitor.py\" --tray') -WorkingDirectory $env:PCCONTROL -Verb RunAs"
