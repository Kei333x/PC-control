@echo off
setlocal
title Crash Analyzer
rem Avvia crash_analyzer.ps1 (nella stessa cartella) con i permessi di amministratore e il menu interattivo.
rem Per una copia da dare ad altri, in un solo file, usa: python build_standalone.py  (crea dist\CrashAnalyzer.bat)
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
