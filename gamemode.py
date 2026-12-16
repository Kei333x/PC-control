"""Game mode: with one click it closes the chosen apps, stops Docker and WSL and frees RAM and CPU; when you are done it reopens everything.

Apps are closed with a normal request (like the X button); only when the "force" option is on are the ones
that do not respond within a few seconds terminated. The state lives in data\\gamemode.json, so
reopening works even after the monitor restarts.
"""
import json
import os
import re
import subprocess
import threading
import time

import psutil

import journal
from winsafe import CREATE_NO_WINDOW, as_user, start_app, system_exe

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
STATE = os.path.join(DATA, "gamemode.json")
SETTINGS = os.path.join(DATA, "settings.json")

# Programs that must never be suggested or closed
PROTECTED = {"explorer.exe", "dwm.exe", "csrss.exe", "winlogon.exe", "services.exe", "lsass.exe", "svchost.exe", "system",
             "python.exe", "pythonw.exe", "nvcontainer.exe", "nvdisplay.container.exe", "audiodg.exe", "msmpeng.exe",
             "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "textinputhost.exe", "ctfmon.exe",
             "sihost.exe", "taskhostw.exe", "runtimebroker.exe", "applicationframehost.exe", "fontdrvhost.exe", "conhost.exe",
             "openrgb.exe", "steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe", "riotclientservices.exe", "vgc.exe",
             "battle.net.exe", "galaxyclient.exe", "eadesktop.exe", "ubisoftconnect.exe", "discord.exe"}
_APP = re.compile(r"[^\\/:*?\"<>|\x00-\x1f]{1,200}\.exe", re.I)
DEFAULTS = {"apps": [], "wsl": True, "docker": True, "force": False}


def _read(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(path, data):
    with as_user():
        os.makedirs(DATA, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)


def _valid(s):
    """Program names only (taskkill accepts wildcards) and never the protected ones, also if the file was edited by hand."""
    apps = s.get("apps") if isinstance(s.get("apps"), list) else []
    return {"apps": sorted({a for a in apps if isinstance(a, str) and _APP.fullmatch(a) and a.lower() not in PROTECTED})[:100],
            **{k: s[k] if isinstance(s.get(k), bool) else DEFAULTS[k] for k in ("wsl", "docker", "force")}}


def settings():
    s = _read(SETTINGS, {})
    s = s.get("gamemode") if isinstance(s, dict) else None
    return _valid({**DEFAULTS, **(s if isinstance(s, dict) else {})})


def save_settings(new):
    all_s = _read(SETTINGS, {})
    if not isinstance(all_s, dict):
        all_s = {}
    cur = settings()
    cur.update({k: new[k] for k in ("apps", "wsl", "docker", "force") if k in new})
    cur = _valid(cur)
    all_s["gamemode"] = cur
    _write(SETTINGS, all_s)
    return cur


def state():
    return _read(STATE, {"active": False})


def candidates(processes):
    """Running programs that can be closed, grouped by name, heaviest first."""
    groups = {}
    for p in processes:
        name = p.get("name") or ""
        if not name or name.lower() in PROTECTED or p.get("category") not in ("App", "Development", "Other") or p.get("closable") == "no":
            continue
        g = groups.setdefault(name.lower(), {"name": name, "mem": 0, "cpu": 0.0, "count": 0, "desc": p.get("file_desc") or p.get("product") or ""})
        g["mem"] += p.get("mem") or 0
        g["cpu"] += p.get("cpu") or 0
        g["count"] += 1
    out = [g for g in groups.values() if g["mem"] > 50 * 2**20]
    return sorted(out, key=lambda g: -g["mem"])[:40]


def _procs(name):
    n = name.lower()
    return [p for p in psutil.process_iter(["name", "exe", "ppid"]) if (p.info["name"] or "").lower() == n]


def _main_exe(procs):
    names = {p.pid: (p.info["name"] or "").lower() for p in procs}
    for p in procs:  # the main process is the one whose parent does not have the same name
        if names.get(p.info["ppid"]) != (p.info["name"] or "").lower() and p.info["exe"]:
            return p.info["exe"]
    return next((p.info["exe"] for p in procs if p.info["exe"]), None)


def _close(name, force):
    procs = _procs(name)
    if not procs:
        return None, "not running"
    exe = _main_exe(procs)
    subprocess.run([system_exe("taskkill.exe"), "/IM", name], capture_output=True, creationflags=CREATE_NO_WINDOW)
    for _ in range(16):
        time.sleep(0.5)
        if not _procs(name):
            return exe, "closed"
    if force:
        subprocess.run([system_exe("taskkill.exe"), "/F", "/T", "/IM", name], capture_output=True, creationflags=CREATE_NO_WINDOW)
        time.sleep(1)
        return exe, "closed (forced)" if not _procs(name) else "will not close"
    return exe, "did not respond to the close request"


def _wsl_running():
    try:
        r = subprocess.run([system_exe("wsl.exe"), "--list", "--running", "--quiet"], capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
        return bool(r.stdout.decode("utf-16-le", errors="ignore").strip("\x00\r\n﻿ "))
    except Exception:
        return False


_lock = threading.Lock()


def activate():
    with _lock:
        if state().get("active"):
            return {"ok": False, "msg": "Game mode is already on."}
        s = settings()
        mem_before = psutil.virtual_memory().available
        closed, report = [], []
        for name in s["apps"]:
            exe, res = _close(name, s["force"])
            report.append(f"{name}: {res}")
            if exe and res.startswith("closed"):
                closed.append({"name": name, "exe": exe})
        docker_exe = None
        if s["docker"]:
            dp = _procs("Docker Desktop.exe")
            if dp:
                docker_exe = _main_exe(dp)
                _close("Docker Desktop.exe", True)
                report.append("Docker Desktop: closed")
        wsl = False
        if s["wsl"] and _wsl_running():
            subprocess.run([system_exe("wsl.exe"), "--shutdown"], capture_output=True, timeout=60, creationflags=CREATE_NO_WINDOW)
            wsl = True
            report.append("WSL: shut down")
        time.sleep(2)
        freed = max(0, psutil.virtual_memory().available - mem_before)
        st = {"active": True, "ts": time.time(), "closed": closed, "docker": docker_exe, "wsl": wsl, "freed": freed, "report": report}
        _write(STATE, st)
        journal.add("gamemode", "Game mode enabled", f"RAM freed {freed / 2**30:.1f} GB · " + "; ".join(report))
        return {"ok": True, "msg": f"RAM freed: {freed / 2**30:.1f} GB", "report": report, "freed": freed}


def _reopenable(exe, name):
    """The list of closed apps is a file: start only a local .exe with the same name as the app that was closed."""
    return (isinstance(exe, str) and isinstance(name, str) and re.match(r"[A-Za-z]:\\", exe) is not None
            and _APP.fullmatch(name) is not None and os.path.basename(exe).lower() == name.lower() and os.path.isfile(exe))


def deactivate():
    with _lock:
        st = state()
        if not st.get("active"):
            return {"ok": False, "msg": "Game mode is not on."}
        reopened = []
        for c in st.get("closed", []):
            if _reopenable(c.get("exe"), c.get("name")) and not _procs(c["name"]):
                try:
                    start_app(c["exe"])
                    reopened.append(c["name"])
                except OSError:
                    pass
        if _reopenable(st.get("docker"), "Docker Desktop.exe"):
            start_app(st["docker"])
            reopened.append("Docker Desktop")
        _write(STATE, {"active": False, "last": st.get("ts")})
        journal.add("gamemode", "Game mode disabled", "Reopened: " + (", ".join(reopened) or "none"))
        return {"ok": True, "msg": "Reopened: " + (", ".join(reopened) or "no programs"), "reopened": reopened}
