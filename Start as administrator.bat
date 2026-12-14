@echo off
powershell -NoProfile -Command "Start-Process pythonw -ArgumentList 'monitor.py --tray' -WorkingDirectory '%~dp0' -Verb RunAs"
