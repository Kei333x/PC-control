"""Informazioni di contesto per capire cosa fa un processo anche quando non è nella base di conoscenza."""
import base64
import ctypes
import json
import os
import re
import subprocess
import threading
import time
import winreg
from ctypes import wintypes

CREATE_NO_WINDOW = 0x08000000

# ---------------------------------------------------------------- finestre aperte

_user32 = ctypes.WinDLL("user32")
_EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.EnumWindows.argtypes = [_EnumProc, wintypes.LPARAM]
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
_user32.GetWindow.restype = wintypes.HWND
GW_OWNER = 4


def window_titles():
    """pid -> elenco dei titoli delle finestre principali visibili."""
    result = {}

    def cb(hwnd, _):
        if _user32.IsWindowVisible(hwnd) and not _user32.GetWindow(hwnd, GW_OWNER):
            n = _user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                _user32.GetWindowTextW(hwnd, buf, n + 1)
                pid = wintypes.DWORD()
                _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                t = buf.value.strip()
                if t and t not in ("Program Manager",):
                    result.setdefault(pid.value, []).append(t)
        return True

    _user32.EnumWindows(_EnumProc(cb), 0)
    return result


# ---------------------------------------------------------------- avvio automatico

def _exe_from_command(cmd):
    cmd = os.path.expandvars(cmd.strip())
    if cmd.startswith('"'):
        return cmd[1:].split('"', 1)[0]
    m = re.match(r"(.+?\.exe)", cmd, re.I)
    return m.group(1) if m else cmd.split(" ")[0]


def _run_keys():
    out = {}
    keys = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", "Registro (Run, solo il tuo utente)"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run", "Registro (Run, tutti gli utenti)"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run", "Registro (Run 32 bit, tutti gli utenti)"),
    ]
    for root, path, label in keys:
        try:
            with winreg.OpenKey(root, path) as k:
                i = 0
                while True:
                    try:
                        name, val, _ = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    i += 1
                    if isinstance(val, str) and val:
                        out[_exe_from_command(val).lower()] = f"{label}, voce \"{name}\""
        except OSError:
            pass
    return out


_PS_STARTUP = r"""
$sh = New-Object -ComObject WScript.Shell
$dirs = @([Environment]::GetFolderPath('Startup'), [Environment]::GetFolderPath('CommonStartup'))
$r = foreach ($d in $dirs) { Get-ChildItem -LiteralPath $d -Filter *.lnk -ErrorAction SilentlyContinue | ForEach-Object {
  [pscustomobject]@{ name = $_.BaseName; target = $sh.CreateShortcut($_.FullName).TargetPath } } }
$g = Get-CimInstance Win32_VideoController | ForEach-Object { [pscustomobject]@{ name = $_.Name; ram = $_.AdapterRAM } }
[pscustomobject]@{ startup = @($r); gpus = @($g) } | ConvertTo-Json -Compress -Depth 3
"""


def _powershell(script, stdin=None, timeout=120):
    script = "[Console]::InputEncoding = [Console]::OutputEncoding = [Text.Encoding]::UTF8\n" + script
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    # Senza PSModulePath: se ereditato da PowerShell 7 impedisce a Windows PowerShell di caricare i moduli
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc], env=env,
                       input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, creationflags=CREATE_NO_WINDOW)
    return json.loads(r.stdout) if r.stdout.strip() else None


class Context:
    def __init__(self):
        self.autostart = {}      # exe minuscolo -> descrizione della fonte
        self.gpus = []           # [{name, ram}]
        self.signatures = {}     # percorso -> {"status", "signer"}
        self._pending = set()
        self._lock = threading.Lock()
        threading.Thread(target=self._startup_info, daemon=True).start()
        threading.Thread(target=self._signature_worker, daemon=True).start()

    def _startup_info(self):
        while True:
            auto = _run_keys()
            try:
                data = _powershell(_PS_STARTUP) or {}
                for s in data.get("startup") or []:
                    if s.get("target"):
                        auto[s["target"].lower()] = f"Cartella Esecuzione automatica, collegamento \"{s['name']}\""
                gpus = [g for g in (data.get("gpus") or []) if g.get("name")]
                if gpus:
                    self.gpus = gpus
            except Exception:
                pass
            self.autostart = auto
            time.sleep(120)

    def request_signature(self, path):
        if path and path not in self.signatures:
            with self._lock:
                self._pending.add(path)

    def _signature_worker(self):
        script = (r"$p = [Console]::In.ReadToEnd() | ConvertFrom-Json; @($p | ForEach-Object { "
                  r"$s = Get-AuthenticodeSignature -LiteralPath $_ -ErrorAction SilentlyContinue; "
                  r"[pscustomobject]@{ path = $_; status = [string]$s.Status; signer = [string]$s.SignerCertificate.Subject } }) "
                  r"| ConvertTo-Json -Compress")
        while True:
            time.sleep(2)
            with self._lock:
                batch = list(self._pending)[:60]
                self._pending.difference_update(batch)
            if not batch:
                continue
            try:
                res = _powershell(script, stdin=json.dumps(batch), timeout=180) or []
                if isinstance(res, dict):
                    res = [res]
                for r in res:
                    m = re.search(r"CN=(\"[^\"]+\"|[^,]+)", r.get("signer") or "")
                    self.signatures[r["path"]] = {"status": r.get("status", ""),
                                                  "signer": m.group(1).strip('"') if m else ""}
            except Exception:
                for p in batch:
                    self.signatures[p] = {"status": "Sconosciuto", "signer": ""}


# ---------------------------------------------------------------- ruolo dei sottoprocessi

_UTILITY = {
    "network": "servizio di rete: gestisce tutte le connessioni Internet dell'app",
    "storage": "servizio di archiviazione: legge e scrive cache, cookie e dati locali",
    "audio": "servizio audio: riproduce e registra suoni",
    "video_capture": "servizio di acquisizione video: gestisce la webcam",
    "data_decoder": "decodificatore dati: interpreta in modo sicuro immagini, JSON e altri dati scaricati",
    "cdm": "modulo DRM: decodifica contenuti protetti (Netflix, Spotify, ecc.)",
    "media_foundation": "servizio multimediale: decodifica audio/video protetti",
    "on_device_model": "modello AI locale del browser",
    "printing": "servizio di stampa",
    "unzipper": "servizio di decompressione file",
    "proxy_resolver": "risolve le impostazioni del proxy",
    "shell": "servizio che interagisce con Windows (icone, file, finestre di dialogo)",
    "speech": "servizio di sintesi/riconoscimento vocale",
}


def process_role(cmdline):
    """Interpreta la riga di comando dei programmi multiprocesso (Chrome, Edge, Electron, Firefox...)."""
    if not cmdline:
        return ""
    c = cmdline.lower()
    m = re.search(r"--type=([\w-]+)", c)
    if m:
        t = m.group(1)
        if t == "renderer":
            if "--extension-process" in c:
                return "Processo di un'estensione: esegue un componente aggiuntivo installato nel browser/app."
            return "Processo di rendering: disegna e fa girare il contenuto di una scheda o di una finestra (HTML, JavaScript)."
        if t == "gpu-process":
            return "Processo GPU: gestisce l'accelerazione grafica tramite la scheda video."
        if t == "utility":
            sub = re.search(r"--utility-sub-type=([\w.]+)", c)
            sub = sub.group(1) if sub else ""
            for key, desc in _UTILITY.items():
                if key in sub:
                    return f"Processo di utilità — {desc}."
            return "Processo di utilità: svolge un compito isolato per conto dell'app principale."
        if t == "crashpad-handler":
            return "Gestore dei crash: resta in attesa e raccoglie un rapporto se l'app si blocca."
        if t in ("broker", "zygote"):
            return "Processo di supporto della sandbox di sicurezza."
        return f"Sottoprocesso di tipo \"{t}\" dell'app principale."
    if "-contentproc" in c:
        for key, desc in (("tab", "Processo di una scheda di Firefox."), ("gpu", "Processo GPU di Firefox."),
                          ("socket", "Processo di rete di Firefox."), ("rdd", "Processo di decodifica media di Firefox."),
                          ("utility", "Processo di utilità di Firefox.")):
            if f" {key} " in f" {c} ":
                return desc
        return "Sottoprocesso di Firefox."
    if re.search(r"(^|\s)-k\s+\w+", c) and "svchost" in c:
        return ""
    if "--no-startup-window" in c or "--silent" in c or "/background" in c or "--background" in c:
        return "Avviato in modalità background (senza finestra)."
    return ""


# ---------------------------------------------------------------- indizi dal nome

NAME_HINTS = [
    (r"crashpad|crashhandler|crash_?report|bugsplat|werfault", "Gestore dei crash: raccoglie un rapporto quando il programma si blocca. Consuma pochissimo e serve solo in caso di errori."),
    (r"update|updater|upd(svc|ate)?\.exe$", "Servizio di aggiornamento: controlla periodicamente se esistono nuove versioni del programma e le installa."),
    (r"tray|systray|notifier|notification", "Icona nell'area di notifica (vicino all'orologio): mostra avvisi e dà accesso rapido al programma."),
    (r"helper", "Processo di supporto: svolge compiti secondari per conto del programma principale."),
    (r"(service|svc|server|daemon|agent)\b|svc\.exe$|service\.exe$", "Servizio in background: lavora senza finestra per offrire funzioni al programma (sincronizzazione, controllo dispositivi, licenze...)."),
    (r"host\.exe$", "Processo \"host\": carica ed esegue componenti (plugin, estensioni, integrazioni) per conto di un altro programma."),
    (r"launcher", "Programma di avvio: apre l'applicazione principale e spesso ne gestisce aggiornamenti e account."),
    (r"overlay", "Overlay: disegna elementi sopra giochi o altre app (FPS, notifiche, chat)."),
    (r"native-?host|nativemessaging", "Ponte tra un'estensione del browser e un programma installato sul PC (Native Messaging)."),
    (r"installer|setup|uninst", "Programma di installazione o disinstallazione."),
]


def name_hint(name):
    n = (name or "").lower()
    for pattern, text in NAME_HINTS:
        if re.search(pattern, n):
            return text
    return ""
