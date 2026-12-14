"""Crea dist\\CrashAnalyzer.bat: Crash Analyzer in un solo file, da copiare su qualsiasi PC Windows,
e dist\\CrashAnalyzer-Quick-EN.bat: stesso codice, senza menu (analisi rapida, report in inglese).

Il .bat contiene in coda il codice di crash_analyzer.ps1; all'avvio chiede i permessi di amministratore,
estrae lo script in %TEMP%, lo esegue e lo cancella. Non serve Python sul PC di destinazione.

Uso:  python build_standalone.py
"""
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(HERE, "dist")
MARK = "##PS-START##"

HEADER = r"""@echo off
setlocal
title ::TITLE::
set "CRASHBAT=%~f0"

net session >nul 2>&1
if errorlevel 1 (
  echo Servono i permessi di amministratore: accetta la richiesta di Windows...
  echo Administrator rights are required: please accept the Windows prompt...
  powershell -NoProfile -Command "Start-Process -FilePath $env:CRASHBAT -Verb RunAs"
  exit /b
)
::PRESET::
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=[IO.File]::ReadAllText($env:CRASHBAT,[Text.Encoding]::UTF8); $i=$s.IndexOf('#'+'#PS-START#'+'#'); $f=Join-Path $env:TEMP ('CrashAnalyzer-'+$PID+'.ps1'); [IO.File]::WriteAllText($f,$s.Substring($i),(New-Object Text.UTF8Encoding $true)); try { & $f } finally { Remove-Item $f -Force -ErrorAction SilentlyContinue }"
echo.
pause
exit /b

"""

README = """CRASH ANALYZER - ISTRUZIONI / INSTRUCTIONS
==========================================

ITALIANO
1. Copia CrashAnalyzer.bat sul Desktop (non avviarlo da dentro uno zip).
2. Doppio clic su CrashAnalyzer.bat.
   - Se compare "Windows ha protetto il PC": "Ulteriori informazioni" > "Esegui comunque".
   - Accetta la richiesta di amministratore (serve per leggere registri e dump).
3. Scegli:
     1 = analisi rapida (2-5 minuti)
     2 = analisi completa (15-40 minuti): in più analizza le schermate blu con WinDbg
         (propone di installarlo se manca), controlla disco e file di sistema, esegue un
         test di base della RAM e del disco. Non usare il PC nel frattempo.
     L = cambia lingua (italiano / English)
4. Alla fine il report si apre nel browser e si apre la cartella con
       Crash-Report-NOMEPC-DATA.zip
   sul Desktop: invia quello zip (o il contenuto di REPORT.txt).
   Attenzione: il report contiene dati del PC (nome del computer e dell'utente, hardware,
   programmi, registro eventi, minidump). Invialo solo a chi ti fidi, non pubblicarlo.

Versione veloce: CrashAnalyzer-Quick-EN.bat parte subito, senza menu, con l'analisi rapida
e il report in inglese (stesso contenuto di 1 = analisi rapida, WinDbg non viene proposto).

Lo script NON modifica niente: legge registri ed eventi, chkdsk lavora in sola lettura,
sfc verifica soltanto. L'unica cosa che può installare (solo se rispondi S) è WinDbg,
il debugger gratuito di Microsoft.

Cosa controlla: spegnimenti imprevisti (Kernel-Power 41) classificati in schermata blu,
spegnimento improvviso senza errori (tipico di alimentatore/surriscaldamento), tasto di
accensione tenuto premuto, crash in sospensione; schermate blu con spiegazione; dump e
analisi WinDbg; errori hardware WHEA decodificati per dispositivo (es. la porta PCIe della
scheda video); collegamento PCIe delle schede video (linee e generazione); RAM oltre la
specifica della piattaforma (XMP/EXPO); microcode delle CPU Intel di 13a/14a generazione;
errori di disco/controller, NTFS, driver video, limitazioni della CPU; SMART dei dischi;
driver di terze parti (antivirus, anti-cheat, overclock, RGB) e conflitti tra programmi RGB;
build Insider, riavvii in sospeso, usura della batteria dei portatili.

ENGLISH
1. Copy CrashAnalyzer.bat to your Desktop (do not run it from inside a zip).
2. Double-click CrashAnalyzer.bat.
   - If "Windows protected your PC" appears: click "More info" > "Run anyway".
   - Accept the administrator prompt (needed to read the logs and crash dumps).
3. Choose:
     1 = quick analysis (2-5 minutes)
     2 = full analysis (15-40 minutes): additionally analyzes blue screens with WinDbg
         (offers to install it if missing), checks the disk and system files, and runs a
         basic RAM test and disk test. Don't use the PC meanwhile.
     L = switch language (italiano / English)
4. At the end the report opens in your browser, and a folder opens showing
       Crash-Report-PCNAME-DATE.zip
   on your Desktop: send that zip (or the contents of REPORT.txt).
   Note: the report contains data about the PC (computer and user name, hardware, software,
   event log, minidumps). Send it only to people you trust; do not post it publicly.

Fast version: CrashAnalyzer-Quick-EN.bat starts right away with no menu, runs the quick
analysis and writes the report in English (same content as 1 = quick analysis; WinDbg is
not offered).

The script does NOT change anything: it reads logs and events, chkdsk runs read-only,
sfc only verifies. The only thing it may install (only if you answer Y) is WinDbg,
Microsoft's free debugger.

Command line (optional): CrashAnalyzer.bat does not take arguments; to automate, run
crash_analyzer.ps1 directly with -Mode quick|full -Lang it|en -Days N -OutDir path -Json.

Licenza / License: MIT - https://github.com/Kei333x/PC-control
"""


def main():
    with open(os.path.join(HERE, "crash_analyzer.ps1"), encoding="utf-8-sig") as f:
        ps = f.read().replace("\r\n", "\n")
    with open(os.path.join(HERE, "LICENSE"), encoding="utf-8") as f:
        notice = "PC-control - https://github.com/Kei333x/PC-control\n\n" + f.read().strip() + "\n\n"
    os.makedirs(DIST, exist_ok=True)
    # Le variabili si impostano dopo l'elevazione: il processo elevato non eredita l'ambiente di quello che lo avvia.
    variants = [
        ("CrashAnalyzer.bat", "Crash Analyzer", ""),
        ("CrashAnalyzer-Quick-EN.bat", "Crash Analyzer - quick report (English)",
         'set "CRASH_MODE=quick"\nset "CRASH_LANG=en"\nset "CRASH_WINDBG=skip"\n'),
    ]
    for name, title, preset in variants:
        out = os.path.join(DIST, name)
        header = HEADER.replace("::TITLE::", title).replace("::PRESET::\n", preset)
        # Senza BOM: cmd.exe non riconoscerebbe "@echo off" sulla prima riga. Il testo dopo "exit /b" non viene mai letto da cmd,
        # quindi la licenza sta lì: accompagna il file anche quando viene copiato da solo.
        with open(out, "w", encoding="utf-8", newline="\r\n") as f:
            f.write(header + notice + MARK + "\n" + ps)
        print(f"Creato {out} ({os.path.getsize(out) // 1024} KB)")
    with open(os.path.join(DIST, "README.txt"), "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(README)
    print("Creato dist\\README.txt")


if __name__ == "__main__":
    main()
