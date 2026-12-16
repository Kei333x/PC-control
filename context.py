"""Context information to understand what a process does even when it is not in the knowledge base."""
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

from winsafe import CREATE_NO_WINDOW, POWERSHELL, PS_SAFE_ENV

# ---------------------------------------------------------------- open windows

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
    """pid -> list of titles of the visible top-level windows."""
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


# ---------------------------------------------------------------- startup

def _exe_from_command(cmd):
    cmd = os.path.expandvars(cmd.strip())
    if cmd.startswith('"'):
        return cmd[1:].split('"', 1)[0]
    m = re.match(r"(.+?\.exe)", cmd, re.I)
    return m.group(1) if m else cmd.split(" ")[0]


def _run_keys():
    out = {}
    keys = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", "Registry (Run, current user only)"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run", "Registry (Run, all users)"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run", "Registry (Run 32-bit, all users)"),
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
                        out[_exe_from_command(val).lower()] = f"{label}, entry \"{name}\""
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
    script = "[Console]::InputEncoding = [Console]::OutputEncoding = [Text.Encoding]::UTF8\n" + PS_SAFE_ENV + script
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    # Without PSModulePath: if inherited from PowerShell 7 it prevents Windows PowerShell from loading its modules
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    r = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-EncodedCommand", enc], env=env,
                       input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, creationflags=CREATE_NO_WINDOW)
    return json.loads(r.stdout) if r.stdout.strip() else None


class Context:
    def __init__(self):
        self.autostart = {}      # lowercase exe -> description of the source
        self.gpus = []           # [{name, ram}]
        self.signatures = {}     # path -> {"status", "signer"}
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
                        auto[s["target"].lower()] = f"Startup folder, shortcut \"{s['name']}\""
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
                    self.signatures[p] = {"status": "Unknown", "signer": ""}


# ---------------------------------------------------------------- role of subprocesses

_UTILITY = {
    "network": "network service: handles all of the app's Internet connections",
    "storage": "storage service: reads and writes cache, cookies and local data",
    "audio": "audio service: plays and records sound",
    "video_capture": "video capture service: handles the webcam",
    "data_decoder": "data decoder: safely parses downloaded images, JSON and other data",
    "cdm": "DRM module: decrypts protected content (Netflix, Spotify, etc.)",
    "media_foundation": "media service: decodes protected audio/video",
    "on_device_model": "the browser's local AI model",
    "printing": "printing service",
    "unzipper": "file decompression service",
    "proxy_resolver": "resolves proxy settings",
    "shell": "service that interacts with Windows (icons, files, dialog boxes)",
    "speech": "speech synthesis/recognition service",
}


def process_role(cmdline):
    """Interprets the command line of multi-process programs (Chrome, Edge, Electron, Firefox...)."""
    if not cmdline:
        return ""
    c = cmdline.lower()
    m = re.search(r"--type=([\w-]+)", c)
    if m:
        t = m.group(1)
        if t == "renderer":
            if "--extension-process" in c:
                return "Extension process: runs an add-on installed in the browser/app."
            return "Renderer process: draws and runs the content of a tab or window (HTML, JavaScript)."
        if t == "gpu-process":
            return "GPU process: handles graphics acceleration through the graphics card."
        if t == "utility":
            sub = re.search(r"--utility-sub-type=([\w.]+)", c)
            sub = sub.group(1) if sub else ""
            for key, desc in _UTILITY.items():
                if key in sub:
                    return f"Utility process: {desc}."
            return "Utility process: performs an isolated task on behalf of the main app."
        if t == "crashpad-handler":
            return "Crash handler: waits idle and collects a report if the app crashes."
        if t in ("broker", "zygote"):
            return "Support process for the security sandbox."
        return f"Subprocess of type \"{t}\" of the main app."
    if "-contentproc" in c:
        for key, desc in (("tab", "Firefox tab process."), ("gpu", "Firefox GPU process."),
                          ("socket", "Firefox network process."), ("rdd", "Firefox media decoding process."),
                          ("utility", "Firefox utility process.")):
            if f" {key} " in f" {c} ":
                return desc
        return "Firefox subprocess."
    if re.search(r"(^|\s)-k\s+\w+", c) and "svchost" in c:
        return ""
    if "--no-startup-window" in c or "--silent" in c or "/background" in c or "--background" in c:
        return "Started in background mode (no window)."
    return ""


# ---------------------------------------------------------------- hints from the name

NAME_HINTS = [
    (r"crashpad|crashhandler|crash_?report|bugsplat|werfault", "Crash handler: collects a report when the program crashes. It uses almost no resources and only matters when errors occur."),
    (r"update|updater|upd(svc|ate)?\.exe$", "Update service: periodically checks whether new versions of the program exist and installs them."),
    (r"tray|systray|notifier|notification", "Notification area icon (next to the clock): shows alerts and gives quick access to the program."),
    (r"helper", "Helper process: performs secondary tasks on behalf of the main program."),
    (r"(service|svc|server|daemon|agent)\b|svc\.exe$|service\.exe$", "Background service: works without a window to provide functions to the program (sync, device control, licensing...)."),
    (r"host\.exe$", "\"Host\" process: loads and runs components (plugins, extensions, integrations) on behalf of another program."),
    (r"launcher", "Launcher: opens the main application and often manages its updates and accounts."),
    (r"overlay", "Overlay: draws elements on top of games or other apps (FPS, notifications, chat)."),
    (r"native-?host|nativemessaging", "Bridge between a browser extension and a program installed on the PC (Native Messaging)."),
    (r"installer|setup|uninst", "Installer or uninstaller program."),
]


def name_hint(name):
    n = (name or "").lower()
    for pattern, text in NAME_HINTS:
        if re.search(pattern, n):
            return text
    return ""
