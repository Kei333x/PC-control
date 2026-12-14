@echo off
setlocal
title Crash Analyzer
rem Runs crash_analyzer.ps1 (in the same folder) with administrator rights and the interactive menu.
rem For a single-file copy to give to other people, use: python build_standalone.py  (creates dist\CrashAnalyzer.bat)
set "CRASHBAT=%~f0"
set "CRASHPS=%~dp0crash_analyzer.ps1"

net session >nul 2>&1
if errorlevel 1 (
  echo Servono i permessi di amministratore: accetta la richiesta di Windows...
  echo Administrator rights are required: please accept the Windows prompt...
  powershell -NoProfile -Command "Start-Process -FilePath $env:CRASHBAT -Verb RunAs"
  exit /b
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%CRASHPS%" %*
echo.
pause
