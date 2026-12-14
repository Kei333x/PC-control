"""Modalità gioco: con un clic chiude le app scelte, ferma Docker e WSL e libera RAM e CPU; al ritorno riapre tutto.

Le app vengono chiuse con una richiesta normale (come il pulsante X); solo se l'opzione "forza" è attiva quelle
che non rispondono entro qualche secondo vengono terminate. Lo stato sta in data\\gamemode.json, così la
riapertura funziona anche dopo un riavvio del monitor.
"""
import json
import os
import subprocess
import threading
import time

import psutil

import journal

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
STATE = os.path.join(DATA, "gamemode.json")
SETTINGS = os.path.join(DATA, "settings.json")
CREATE_NO_WINDOW = 0x08000000
DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP

# Programmi che non vanno mai proposti né chiusi
PROTECTED = {"explorer.exe", "dwm.exe", "csrss.exe", "winlogon.exe", "services.exe", "lsass.exe", "svchost.exe", "system",
             "python.exe", "pythonw.exe", "nvcontainer.exe", "nvdisplay.container.exe", "audiodg.exe", "msmpeng.exe",
             "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "textinputhost.exe", "ctfmon.exe",
             "sihost.exe", "taskhostw.exe", "runtimebroker.exe", "applicationframehost.exe", "fontdrvhost.exe", "conhost.exe",
             "openrgb.exe", "steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe", "riotclientservices.exe", "vgc.exe",
             "battle.net.exe", "galaxyclient.exe", "eadesktop.exe", "ubisoftconnect.exe", "discord.exe"}
DEFAULTS = {"apps": [], "wsl": True, "docker": True, "force": False}


def _read(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(path, data):
    os.makedirs(DATA, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def settings():
    s = _read(SETTINGS, {}).get("gamemode") or {}
    return {**DEFAULTS, **s}


def save_settings(new):
    all_s = _read(SETTINGS, {})
    cur = settings()
    cur.update({k: new[k] for k in ("apps", "wsl", "docker", "force") if k in new})
    cur["apps"] = sorted({a for a in cur["apps"] if a and a.lower() not in PROTECTED})
    all_s["gamemode"] = cur
    _write(SETTINGS, all_s)
    return cur


def state():
    return _read(STATE, {"active": False})


def candidates(processes):
    """Programmi in esecuzione che si possono chiudere, raggruppati per nome, dal più pesante."""
    groups = {}
    for p in processes:
        name = p.get("name") or ""
        if not name or name.lower() in PROTECTED or p.get("category") not in ("App", "Sviluppo", "Altro") or p.get("closable") == "no":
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
    for p in procs:  # il processo principale è quello il cui padre non ha lo stesso nome
        if names.get(p.info["ppid"]) != (p.info["name"] or "").lower() and p.info["exe"]:
            return p.info["exe"]
    return next((p.info["exe"] for p in procs if p.info["exe"]), None)


def _close(name, force):
    procs = _procs(name)
    if not procs:
        return None, "non in esecuzione"
    exe = _main_exe(procs)
    subprocess.run(["taskkill", "/IM", name], capture_output=True, creationflags=CREATE_NO_WINDOW)
    for _ in range(16):
        time.sleep(0.5)
        if not _procs(name):
            return exe, "chiuso"
    if force:
        subprocess.run(["taskkill", "/F", "/T", "/IM", name], capture_output=True, creationflags=CREATE_NO_WINDOW)
        time.sleep(1)
        return exe, "chiuso (forzato)" if not _procs(name) else "non si chiude"
    return exe, "non ha risposto alla richiesta di chiusura"


def _wsl_running():
    try:
        r = subprocess.run(["wsl.exe", "--list", "--running", "--quiet"], capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
        return bool(r.stdout.decode("utf-16-le", errors="ignore").strip("\x00\r\n﻿ "))
    except Exception:
        return False


_lock = threading.Lock()


def activate():
    with _lock:
        if state().get("active"):
            return {"ok": False, "msg": "La modalità gioco è già attiva."}
        s = settings()
        mem_before = psutil.virtual_memory().available
        closed, report = [], []
        for name in s["apps"]:
            exe, res = _close(name, s["force"])
            report.append(f"{name}: {res}")
            if exe and res.startswith("chiuso"):
                closed.append({"name": name, "exe": exe})
        docker_exe = None
        if s["docker"]:
            dp = _procs("Docker Desktop.exe")
            if dp:
                docker_exe = _main_exe(dp)
                _close("Docker Desktop.exe", True)
                report.append("Docker Desktop: chiuso")
        wsl = False
        if s["wsl"] and _wsl_running():
            subprocess.run(["wsl.exe", "--shutdown"], capture_output=True, timeout=60, creationflags=CREATE_NO_WINDOW)
            wsl = True
            report.append("WSL: spento")
        time.sleep(2)
        freed = max(0, psutil.virtual_memory().available - mem_before)
        st = {"active": True, "ts": time.time(), "closed": closed, "docker": docker_exe, "wsl": wsl, "freed": freed, "report": report}
        _write(STATE, st)
        journal.add("gamemode", "Modalità gioco attivata", f"RAM liberata {freed / 2**30:.1f} GB · " + "; ".join(report))
        return {"ok": True, "msg": f"RAM liberata: {freed / 2**30:.1f} GB", "report": report, "freed": freed}


def deactivate():
    with _lock:
        st = state()
        if not st.get("active"):
            return {"ok": False, "msg": "La modalità gioco non è attiva."}
        reopened = []
        for c in st.get("closed", []):
            if c.get("exe") and os.path.isfile(c["exe"]) and not _procs(c["name"]):
                try:
                    subprocess.Popen([c["exe"]], creationflags=DETACHED, close_fds=True, cwd=os.path.dirname(c["exe"]))
                    reopened.append(c["name"])
                except OSError:
                    pass
        if st.get("docker") and os.path.isfile(st["docker"]):
            subprocess.Popen([st["docker"]], creationflags=DETACHED, close_fds=True)
            reopened.append("Docker Desktop")
        _write(STATE, {"active": False, "last": st.get("ts")})
        journal.add("gamemode", "Modalità gioco disattivata", "Riaperti: " + (", ".join(reopened) or "nessuno"))
        return {"ok": True, "msg": "Riaperti: " + (", ".join(reopened) or "nessun programma"), "reopened": reopened}
