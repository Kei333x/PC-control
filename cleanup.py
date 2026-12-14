"""Pulizia guidata: dimensione delle cache e dei file temporanei più comuni e pulsante per svuotarli.

Regola: si cancella solo ciò che si ricrea da solo (cache, temporanei, dump vecchi, rapporti di errore).
I file personali (es. Download) vengono solo mostrati. Ogni pulizia finisce nel diario con lo spazio liberato.
"""
import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes

import psutil

import journal
import runner

CREATE_NO_WINDOW = 0x08000000
LOCAL = os.environ.get("LOCALAPPDATA", "")
ROAMING = os.environ.get("APPDATA", "")
WINDIR = os.environ.get("SystemRoot", r"C:\Windows")
PROGRAMDATA = os.environ.get("ProgramData", r"C:\ProgramData")
HOME = os.path.expanduser("~")


def _which(name):
    return shutil.which(name)


def _uv_caches():
    """Cache di uv in uso (UV_CACHE_DIR, se impostata) più la cartella predefinita, che resta orfana quando la cache viene spostata."""
    out = []
    for d in (os.environ.get("UV_CACHE_DIR", ""), os.path.join(LOCAL, r"uv\cache")):
        if d and os.path.normcase(os.path.abspath(d)) not in [os.path.normcase(os.path.abspath(o)) for o in out]:
            out.append(d)
    return out


# Ogni voce: id, gruppo, titolo, cartelle (per la dimensione), metodo di pulizia, programmi da chiudere prima,
# amministratore, consigliata, nota. Le voci la cui cartella non esiste non vengono mostrate.
TARGETS = [
    {"id": "temp", "group": "Windows", "title": "File temporanei dell'utente", "paths": [os.environ.get("TEMP", "")],
     "clean": "files", "age": 86400, "note": "Solo i file più vecchi di un giorno: quelli in uso dai programmi aperti restano.", "rec": True},
    {"id": "wintemp", "group": "Windows", "title": "File temporanei di Windows", "paths": [os.path.join(WINDIR, "Temp")],
     "clean": "ps", "admin": True, "ps": "Get-ChildItem -LiteralPath \"$env:SystemRoot\\Temp\" -Force | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-1) } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue",
     "note": "Solo i file più vecchi di un giorno.", "rec": True},
    {"id": "crashdumps", "group": "Windows", "title": "Dump dei programmi andati in crash", "paths": [os.path.join(LOCAL, "CrashDumps")],
     "clean": "files", "age": 0, "note": "Servono solo agli sviluppatori per capire un crash già avvenuto.", "rec": True},
    {"id": "wer", "group": "Windows", "title": "Rapporti di errore di Windows", "paths": [os.path.join(PROGRAMDATA, r"Microsoft\Windows\WER\ReportArchive"), os.path.join(PROGRAMDATA, r"Microsoft\Windows\WER\ReportQueue")],
     "clean": "ps", "admin": True, "ps": "foreach ($d in \"$env:ProgramData\\Microsoft\\Windows\\WER\\ReportArchive\", \"$env:ProgramData\\Microsoft\\Windows\\WER\\ReportQueue\") { Get-ChildItem -LiteralPath $d -Force -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue }",
     "note": "Rapporti già inviati o in coda per Microsoft.", "rec": True},
    {"id": "minidump", "group": "Windows", "title": "Dump delle schermate blu", "paths": [os.path.join(WINDIR, "Minidump"), os.path.join(WINDIR, "MEMORY.DMP")],
     "clean": "ps", "admin": True, "ps": "Get-ChildItem -LiteralPath \"$env:SystemRoot\\Minidump\" -Filter *.dmp -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue; Remove-Item -LiteralPath \"$env:SystemRoot\\MEMORY.DMP\" -Force -ErrorAction SilentlyContinue",
     "note": "Crash Analyzer li usa per capire quale driver causa le schermate blu: cancellali solo dopo aver fatto un'analisi.", "rec": False},
    {"id": "wudownload", "group": "Windows", "title": "Download di Windows Update già installati", "paths": [os.path.join(WINDIR, r"SoftwareDistribution\Download")],
     "clean": "ps", "admin": True, "ps": "Stop-Service wuauserv, bits -Force -ErrorAction SilentlyContinue; Get-ChildItem -LiteralPath \"$env:SystemRoot\\SoftwareDistribution\\Download\" -Force | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue; Start-Service wuauserv, bits -ErrorAction SilentlyContinue",
     "note": "Windows li riscarica se servono. Non farlo mentre è in corso un aggiornamento.", "rec": False},
    {"id": "dism", "group": "Windows", "title": "Componenti di Windows sostituiti (DISM)", "paths": [], "sizeless": True,
     "clean": "ps", "admin": True, "ps": "Dism.exe /Online /Cleanup-Image /StartComponentCleanup /Quiet | Out-Null",
     "note": "Rimuove le vecchie versioni dei componenti sostituite dagli aggiornamenti. Sicuro, ma può richiedere 5-15 minuti; dopo non si possono disinstallare gli aggiornamenti già installati.", "rec": False},
    {"id": "recycle", "group": "Windows", "title": "Cestino", "paths": [], "recycle": True, "clean": "recycle",
     "note": "Svuotare il cestino cancella definitivamente i file.", "rec": False},
    {"id": "npm", "group": "Sviluppo", "title": "Cache di npm", "paths": [os.path.join(LOCAL, "npm-cache")], "clean": "cmd", "cmd": ["npm", "cache", "clean", "--force"],
     "tool": "npm", "note": "Si riempie di nuovo alla prossima installazione di pacchetti.", "rec": True},
    {"id": "pip", "group": "Sviluppo", "title": "Cache di pip", "paths": [os.path.join(LOCAL, r"pip\cache")], "clean": "cmd", "cmd": [sys.executable, "-m", "pip", "cache", "purge"],
     "note": "Si riempie di nuovo alla prossima installazione di pacchetti.", "rec": True},
    {"id": "uv", "group": "Sviluppo", "title": "Cache di uv", "paths": _uv_caches(), "clean": "cmd", "cmd": ["uv", "cache", "clean"], "tool": "uv",
     "env_path": "UV_CACHE_DIR", "env": {"UV_LOCK_TIMEOUT": "15"},
     "busy_hint": "La cache è in uso da un programma avviato con uv o uvx: chiudilo e riprova.",
     "note": "Non tocca le versioni di Python installate con uv. Comprende la vecchia cartella predefinita, se la cache è stata spostata.", "rec": True},
    {"id": "yarn", "group": "Sviluppo", "title": "Cache di Yarn", "paths": [os.path.join(LOCAL, r"Yarn\Cache")], "clean": "cmd", "cmd": ["yarn", "cache", "clean"], "tool": "yarn", "rec": True},
    {"id": "pnpm", "group": "Sviluppo", "title": "Pacchetti inutilizzati di pnpm", "paths": [os.path.join(LOCAL, r"pnpm\store")], "clean": "cmd", "cmd": ["pnpm", "store", "prune"], "tool": "pnpm", "rec": True},
    {"id": "nuget", "group": "Sviluppo", "title": "Cache di NuGet (.NET)", "paths": [os.path.join(HOME, r".nuget\packages"), os.path.join(LOCAL, r"NuGet\v3-cache")], "clean": "cmd", "cmd": ["dotnet", "nuget", "locals", "all", "--clear"], "tool": "dotnet",
     "note": "I progetti .NET riscaricano i pacchetti al prossimo build.", "rec": False},
    {"id": "docker", "group": "Sviluppo", "title": "Docker: immagini e cache di build inutilizzate", "paths": [os.path.join(LOCAL, r"Docker\wsl\disk\docker_data.vhdx")], "clean": "docker", "tool": "docker", "nototal": True,
     "note": "Rimuove le immagini non usate da nessun container e la cache di build. I volumi (database dei progetti) restano. Serve Docker Desktop avviato.", "rec": False},
    {"id": "dockervhd", "group": "Sviluppo", "title": "Docker: compatta il disco virtuale", "paths": [os.path.join(LOCAL, r"Docker\wsl\disk\docker_data.vhdx")], "clean": "vhd", "admin": True, "nototal": True,
     "note": "Dopo aver tolto immagini e cache il file su disco non si riduce da solo: la compattazione restituisce lo spazio. Chiude Docker Desktop e WSL.", "rec": False},
    {"id": "nvshader", "group": "Grafica e app", "title": "Cache degli shader NVIDIA", "paths": [os.path.join(LOCAL, r"NVIDIA\DXCache"), os.path.join(LOCAL, r"NVIDIA\GLCache")], "clean": "files", "age": 0,
     "note": "I giochi la ricostruiscono: i primi minuti possono avere qualche scatto. Utile solo se un gioco ha problemi grafici dopo un aggiornamento dei driver.", "rec": False},
    {"id": "amdshader", "group": "Grafica e app", "title": "Cache degli shader AMD", "paths": [os.path.join(LOCAL, r"AMD\DxCache"), os.path.join(LOCAL, r"AMD\DxcCache"), os.path.join(LOCAL, r"AMD\GLCache"), os.path.join(LOCAL, r"AMD\VkCache")], "clean": "files", "age": 0,
     "note": "Come per NVIDIA: i giochi la ricostruiscono.", "rec": False},
    {"id": "d3dshader", "group": "Grafica e app", "title": "Cache degli shader DirectX", "paths": [os.path.join(LOCAL, "D3DSCache")], "clean": "files", "age": 0, "note": "Si ricostruisce da sola.", "rec": False},
    {"id": "spotify", "group": "Grafica e app", "title": "Cache di Spotify", "paths": [os.path.join(LOCAL, r"Spotify\Data")], "clean": "files", "age": 0, "close": ["Spotify.exe"],
     "note": "I brani scaricati per l'ascolto offline vanno riscaricati.", "rec": False},
    {"id": "discord", "group": "Grafica e app", "title": "Cache di Discord", "paths": [os.path.join(ROAMING, r"discord\Cache"), os.path.join(ROAMING, r"discord\Code Cache"), os.path.join(ROAMING, r"discord\GPUCache")], "clean": "files", "age": 0, "close": ["Discord.exe"], "rec": True},
    {"id": "downloads", "group": "Solo da controllare", "title": "Cartella Download", "paths": [os.path.join(HOME, "Downloads")], "clean": "open",
     "note": "Contiene file tuoi: il monitor non la svuota. Aprila e cancella a mano quello che non serve.", "rec": False},
]


def _is_link(path):
    try:
        return bool(os.lstat(path).st_file_attributes & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except OSError:
        return True


def _size(path, max_files=400000):
    if not path or not os.path.exists(path):
        return None
    if os.path.isfile(path):
        try:
            return os.path.getsize(path)
        except OSError:
            return 0
    total, n = 0, 0
    for root, dirs, files in os.walk(path, onerror=lambda e: None):
        # os.walk segue le junction (prima di Python 3.12): l'archivio di pnpm ne contiene verso i progetti
        dirs[:] = [d for d in dirs if not _is_link(os.path.join(root, d))]
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
            n += 1
            if n > max_files:
                return total
    return total


class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]


def _recycle_size():
    info = _SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(info)
    if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0:
        return info.i64Size
    return None


def _running(names):
    low = {n.lower() for n in names}
    return sorted({p.info["name"] for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() in low})


class Cleaner:
    def __init__(self):
        self.lock = threading.Lock()
        self.sizes = {}
        self.updated = 0
        self.scanning = False
        self.busy = None

    def _visible(self, t):
        if t.get("tool") and not _which(t["tool"]):
            return False
        if t.get("recycle") or t.get("sizeless"):
            return True
        return any(p and os.path.exists(p) for p in t["paths"])

    def scan(self):
        with self.lock:
            if self.scanning:
                return
            self.scanning = True
        sizes = {}
        try:
            for t in TARGETS:
                if not self._visible(t):
                    continue
                if t.get("recycle"):
                    sizes[t["id"]] = _recycle_size()
                elif t.get("sizeless"):
                    sizes[t["id"]] = None
                else:
                    vals = [_size(p) for p in t["paths"]]
                    sizes[t["id"]] = sum(v for v in vals if v) if any(v is not None for v in vals) else None
            with self.lock:
                self.sizes, self.updated = sizes, time.time()
        finally:
            with self.lock:
                self.scanning = False

    def scan_async(self):
        threading.Thread(target=self.scan, daemon=True).start()

    def state(self):
        with self.lock:
            sizes = dict(self.sizes)
            out = []
            for t in TARGETS:
                if t["id"] not in sizes:
                    continue
                out.append({"id": t["id"], "group": t["group"], "title": t["title"], "size": sizes[t["id"]], "admin": bool(t.get("admin")),
                            "note": t.get("note", ""), "recommended": t.get("rec", False), "close": t.get("close", []),
                            "open": t["clean"] == "open", "paths": [p for p in t["paths"] if p], "nototal": bool(t.get("nototal"))})
            return {"items": out, "updated": self.updated, "scanning": self.scanning, "busy": self.busy,
                    "total": sum(i["size"] or 0 for i in out if not i["open"] and not i["nototal"])}

    # ------------------------------------------------------------ pulizia

    def _clean_one(self, t):
        kind = t["clean"]
        if kind == "files":
            cutoff = time.time() - t.get("age", 0)
            for p in t["paths"]:
                if not p or not os.path.isdir(p):
                    continue
                for entry in os.scandir(p):
                    try:
                        if t.get("age") and entry.stat(follow_symlinks=False).st_mtime > cutoff:
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            shutil.rmtree(entry.path, ignore_errors=True)
                        else:
                            os.remove(entry.path)
                    except OSError:
                        pass  # file in uso: resta
            return ""
        if kind == "cmd":
            cmd = list(t["cmd"])
            exe = _which(cmd[0]) or cmd[0]
            runs = [{t["env_path"]: p} for p in t["paths"] if os.path.isdir(p)] if t.get("env_path") else [{}]
            errors = []
            for extra in runs:
                r = subprocess.run([exe] + cmd[1:], capture_output=True, text=True, timeout=600, creationflags=CREATE_NO_WINDOW,
                                   shell=exe.lower().endswith((".cmd", ".bat")), env={**os.environ, **t.get("env", {}), **extra})
                if r.returncode != 0:
                    out = (r.stderr or r.stdout or f"codice {r.returncode}").strip()
                    errors.append(t["busy_hint"] if t.get("busy_hint") and "lock" in out.lower() else out[:300])
            if errors:
                raise RuntimeError(" · ".join(dict.fromkeys(errors)))
            return ""
        if kind == "docker":
            docker = _which("docker")
            info = subprocess.run([docker, "info"], capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW)
            if info.returncode != 0:
                return "Docker non è in esecuzione: avvia Docker Desktop e riprova."
            for args in (["image", "prune", "-a", "-f"], ["builder", "prune", "-a", "-f"]):
                subprocess.run([docker] + args, capture_output=True, timeout=1800, creationflags=CREATE_NO_WINDOW)
            return "Per recuperare lo spazio su disco usa poi «Docker: compatta il disco virtuale»."
        if kind == "recycle":
            ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x1 | 0x2 | 0x4)  # senza conferma, avanzamento, suono
            return ""
        if kind in ("ps", "vhd"):
            raise RuntimeError("da eseguire in gruppo")
        return ""

    def clean(self, ids):
        chosen = [t for t in TARGETS if t["id"] in ids and t["clean"] != "open"]
        busy = [n for t in chosen for n in _running(t.get("close", []))]
        if busy:
            return {"ok": False, "msg": "Chiudi prima: " + ", ".join(sorted(set(busy)))}
        with self.lock:
            if self.busy:
                return {"ok": False, "msg": "Una pulizia è già in corso."}
            self.busy = [t["id"] for t in chosen]
        try:
            before = {t["id"]: self.sizes.get(t["id"]) or 0 for t in chosen}
            results = {}
            ps_items = [t for t in chosen if t["clean"] in ("ps", "vhd")]
            for t in chosen:
                if t in ps_items:
                    continue
                try:
                    results[t["id"]] = (True, self._clean_one(t))
                except Exception as e:
                    results[t["id"]] = (False, str(e))
            if ps_items:
                body = []
                for i, t in enumerate(ps_items):
                    code = t["ps"] if t["clean"] == "ps" else _VHD_PS
                    body.append(f"try {{ {code}; $Results['t{i}'] = 'ok' }} catch {{ $Results['t{i}'] = \"$_\" }}")
                try:
                    res = runner.run("\n".join(body), {"vhd": os.path.join(LOCAL, r"Docker\wsl\disk\docker_data.vhdx")},
                                     admin=any(t.get("admin") for t in ps_items), timeout=3600)
                    for i, t in enumerate(ps_items):
                        v = res.get(f"t{i}", "nessun risultato")
                        results[t["id"]] = (v == "ok", "" if v == "ok" else v)
                except runner.RunError as e:
                    msg = "Autorizzazione negata: servono i permessi di amministratore." if str(e) == "cancelled" else str(e)
                    for t in ps_items:
                        results[t["id"]] = (False, msg)
            self.scan()
            out, freed_total = [], 0
            for t in chosen:
                ok, msg = results.get(t["id"], (False, "?"))
                freed = max(0, before[t["id"]] - (self.sizes.get(t["id"]) or 0))
                freed_total += freed
                journal.add("cleanup", f"Pulizia: {t['title']}", f"Liberati {freed / 2**20:.0f} MB" + (f" · {msg}" if msg else ""),
                            before=before[t["id"]], after=self.sizes.get(t["id"]), ok=ok, message=msg)
                out.append({"id": t["id"], "title": t["title"], "ok": ok, "msg": msg, "freed": freed})
            return {"ok": all(o["ok"] for o in out), "results": out, "freed": freed_total}
        finally:
            with self.lock:
                self.busy = None

    def open_folder(self, tid):
        t = next((t for t in TARGETS if t["id"] == tid), None)
        if t and t["paths"] and os.path.isdir(t["paths"][0]):
            os.startfile(t["paths"][0])
            return True
        return False


# Compattazione del disco virtuale di Docker: chiude Docker Desktop e WSL, poi Optimize-VHD (Hyper-V) o diskpart
_VHD_PS = r"""
Get-Process 'Docker Desktop', 'com.docker.backend', 'com.docker.build' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep 3; wsl.exe --shutdown; Start-Sleep 5
$v = $In.vhd
if (Get-Command Optimize-VHD -ErrorAction SilentlyContinue) { Optimize-VHD -Path $v -Mode Full }
else { $s = Join-Path $env:TEMP 'mp-compact.txt'; "select vdisk file=`"$v`"`nattach vdisk readonly`ncompact vdisk`ndetach vdisk" | Set-Content $s -Encoding ASCII; diskpart /s $s | Out-Null; Remove-Item $s -Force }
"""

cleaner = Cleaner()

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    t = time.time()
    cleaner.scan()
    st = cleaner.state()
    print(f"{time.time() - t:.1f} s · totale {st['total'] / 2**30:.1f} GB")
    for i in st["items"]:
        print(f"  {i['group']:20} {i['title']:48} {('%.2f GB' % (i['size'] / 2**30)) if i['size'] is not None else '—':>10}  {'admin' if i['admin'] else ''}")
