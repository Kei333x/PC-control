"""Monitor Processi: server locale che espone i processi attivi a una dashboard web.

Avvio:  python monitor.py   ->  apre http://127.0.0.1:8765
Funziona solo in locale (127.0.0.1): nessun dato esce dal PC.
Dipendenze: vedi requirements.txt. Documentazione: README.md, CHANGELOG.md, ROADMAP.md.
"""
import ctypes
import json
import os
import struct
import sys
import threading
import time
import webbrowser
from ctypes import wintypes
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import psutil

import actions
import audit
import bench
import bigfiles
import cleanup
import context
import gamemode
import health
import icons
import journal
import network
import tray
from gpu import GpuMonitor, ENGINE_NAMES
from knowledge import KNOWN, CATEGORY_BY_PATH, MUST_BE_SYSTEM32

__version__ = "2.1.0"
HOST, PORT = "127.0.0.1", 8765
HERE = os.path.dirname(os.path.abspath(__file__))
NCPU = psutil.cpu_count() or 1

# ---------------------------------------------------------------- info file

_ver = ctypes.WinDLL("version")
_ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
_ver.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
_ver.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT)]
_file_info_cache = {}


def file_info(path):
    """Legge descrizione, azienda, prodotto e versione dalle risorse dell'eseguibile."""
    if not path:
        return {}
    if path in _file_info_cache:
        return _file_info_cache[path]
    info = {}
    try:
        size = _ver.GetFileVersionInfoSizeW(path, None)
        if size:
            buf = ctypes.create_string_buffer(size)
            if _ver.GetFileVersionInfoW(path, 0, size, buf):
                p, n = ctypes.c_void_p(), wintypes.UINT()
                langs = []
                if _ver.VerQueryValueW(buf, r"\VarFileInfo\Translation", ctypes.byref(p), ctypes.byref(n)) and n.value >= 4:
                    raw = ctypes.string_at(p.value, n.value)
                    langs = [struct.unpack_from("<HH", raw, i) for i in range(0, n.value - 3, 4)]
                langs += [(0x0409, 0x04B0), (0x0409, 0x04E4), (0x0410, 0x04B0)]
                for key, out in (("FileDescription", "description"), ("CompanyName", "company"),
                                 ("ProductName", "product"), ("FileVersion", "version")):
                    for lang, cp in langs:
                        q = rf"\StringFileInfo\{lang:04x}{cp:04x}\{key}"
                        if _ver.VerQueryValueW(buf, q, ctypes.byref(p), ctypes.byref(n)) and n.value > 0:
                            val = ctypes.wstring_at(p.value, n.value).split("\x00")[0].strip()
                            if val:
                                info[out] = val
                                break
    except Exception:
        pass
    _file_info_cache[path] = info
    return info


# ---------------------------------------------------------------- servizi

_services = {}  # pid -> [ {name, display, description} ]
_services_lock = threading.Lock()


def refresh_services_forever():
    while True:
        result = {}
        try:
            for s in psutil.win_service_iter():
                try:
                    pid = s.pid()
                    if not pid:
                        continue
                    try:
                        desc = s.description()
                    except Exception:
                        desc = ""
                    try:
                        start = s.start_type()
                    except Exception:
                        start = ""
                    result.setdefault(pid, []).append(
                        {"name": s.name(), "display": s.display_name(), "description": desc, "start": start})
                except Exception:
                    continue
        except Exception:
            pass
        with _services_lock:
            _services.clear()
            _services.update(result)
        time.sleep(30)


# ---------------------------------------------------------------- raccolta processi

_procs = {}     # pid -> psutil.Process (serve per misurare la CPU tra due letture)
_io_prev = {}   # pid -> (t, read_bytes, write_bytes)
_cmdlines = {}  # pid -> riga di comando (non cambia durante la vita del processo)
_gpu = GpuMonitor()
_ctx = context.Context()
_icon_cache = {}
_exe_paths = set()
_snapshot = {"processes": [], "system": {}, "time": 0}
_snap_lock = threading.Lock()


def classify(name, exe):
    key = name.lower()
    known = KNOWN.get(key)
    path = (exe or "").lower().replace("\\", "/")
    category = known[0] if known else None
    if not category:
        for frag, cat in CATEGORY_BY_PATH:
            if frag in path:
                category = cat
                break
    if not category:
        category = "Sistema" if not exe else "Altro"
    warning = None
    if key in MUST_BE_SYSTEM32 and path and "/windows/system32/" not in path and "/windows/syswow64/" not in path:
        warning = ("Questo nome appartiene a un processo di sistema ma l'eseguibile NON è in "
                   "C:\\Windows\\System32: è un comportamento tipico dei malware. Fai una scansione antivirus.")
    return known, category, warning


def location_hint(exe):
    path = (exe or "").lower().replace("\\", "/")
    if not path:
        return "Percorso non accessibile (processo protetto o di sistema; avvia come amministratore per vederlo)."
    if "/windows/system32/" in path or "/windows/syswow64/" in path:
        return "Componente di Windows (cartella di sistema)."
    if "/windowsapps/" in path:
        return "App installata dal Microsoft Store."
    if "/program files" in path:
        return "Programma installato per tutti gli utenti."
    if "/appdata/local/temp/" in path:
        return "Eseguito dalla cartella temporanea: tipico di installer, ma da tenere d'occhio se resta attivo."
    if "/appdata/" in path:
        return "Programma installato solo per il tuo utente (cartella AppData)."
    if "/windows/" in path:
        return "Componente di Windows."
    return "Posizione personalizzata."


START_TYPES = {"automatic": "automatico all'accensione", "manual": "manuale (parte quando serve)",
               "disabled": "disabilitato"}


def build_context(row, parent_name):
    """Ricava fatti concreti sul processo e, se manca una descrizione scritta a mano, ne compone una."""
    facts = []  # (livello, testo) con livello in ok / info / warn / bad
    exe = row.get("exe") or ""
    exe_l = exe.lower()

    if row["role"]:
        facts.append(("info", row["role"]))
    if row["windows"]:
        titles = ", ".join(f"«{t}»" for t in row["windows"][:3])
        facts.append(("info", f"Finestra aperta: {titles}" + (" e altre" if len(row["windows"]) > 3 else "")))
    elif row["category"] != "Sistema":
        facts.append(("info", "Lavora in background: non ha finestre visibili."))
    if parent_name:
        facts.append(("info", f"Avviato da {parent_name} (PID {row['ppid']})."))

    auto = _ctx.autostart.get(exe_l)
    if auto:
        facts.append(("info", f"Si avvia automaticamente all'accensione — {auto}."))
    for s in row["services"]:
        if s.get("start"):
            facts.append(("info", f"Servizio «{s['display']}» con avvio {START_TYPES.get(s['start'], s['start'])}."))
            break

    sig = _ctx.signatures.get(exe) if exe else None
    if exe and sig is None:
        _ctx.request_signature(exe)
    if sig:
        st = sig["status"]
        if st == "Valid":
            facts.append(("ok", f"Firmato digitalmente da {sig['signer'] or 'un editore verificato'}: l'origine è verificata."))
        elif st == "NotSigned":
            risky = "/appdata/" in exe_l.replace("\\", "/") or "/temp/" in exe_l.replace("\\", "/")
            facts.append(("warn" if risky else "info",
                          "Non firmato digitalmente: non si può verificare chi l'ha prodotto."
                          + (" Si trova nella cartella utente: assicurati di averlo installato tu." if risky else "")))
        elif st in ("HashMismatch", "NotTrusted"):
            facts.append(("bad", "Firma digitale NON valida: il file potrebbe essere stato modificato. Controllalo con l'antivirus."))

    if row["gpu"] >= 1 and row["gpu_engine"]:
        facts.append(("info", f"Sta usando la GPU per: {ENGINE_NAMES.get(row['gpu_engine'], row['gpu_engine'])}."))

    summary = ""
    if not row["explain"]:
        parts = []
        desc, prod, comp = row["file_desc"], row["product"], row["company"]
        if desc or prod:
            s = f"«{desc or prod}»"
            if prod and desc and prod.lower() != desc.lower():
                s += f", parte di {prod}"
            if comp and comp.lower() not in ("unknown", desc.lower()):
                s += f", prodotto da {comp}"
            parts.append(s + ".")
        hint = context.name_hint(row["name"])
        if hint and not row["role"]:
            parts.append(hint)
        if row["services"]:
            s = row["services"][0]
            parts.append(f"Ospita il servizio di Windows «{s['display']}»"
                         + (f": {s['description']}" if s.get("description") else "."))
        if not parts and not exe:
            parts.append("Windows non permette di leggere i dettagli di questo processo senza i permessi di amministratore.")
        if not parts:
            parts.append("Il file non contiene una descrizione. Guarda il percorso e il processo che l'ha avviato per capire a quale programma appartiene.")
        summary = " ".join(parts)
    return facts, summary


def collect():
    now = time.time()
    seen = set()
    out = []
    gpu_by_pid, gpu_total = _gpu.sample()
    try:
        windows = context.window_titles()
    except Exception:
        windows = {}
    for p in psutil.process_iter():
        pid = p.pid
        seen.add(pid)
        proc = _procs.get(pid)
        if proc is None:
            proc = p
            _procs[pid] = proc
            try:
                proc.cpu_percent(None)  # prima lettura: inizializza il contatore
            except Exception:
                pass
        row = {"pid": pid, "name": "?", "exe": "", "cpu": 0.0, "mem": 0, "private": 0, "threads": 0,
               "handles": 0, "ppid": 0, "user": "", "started": 0, "io_read": 0, "io_write": 0}
        try:
            with proc.oneshot():
                row["name"] = proc.name()
                try:
                    row["exe"] = proc.exe()
                except Exception:
                    row["exe"] = ""
                try:
                    row["cpu"] = round(proc.cpu_percent(None) / NCPU, 1)
                except Exception:
                    row["cpu"] = 0.0
                try:
                    mi = proc.memory_info()
                    row["mem"] = mi.rss
                    row["private"] = getattr(mi, "private", 0)
                except Exception:
                    row["mem"] = row["private"] = 0
                try:
                    row["threads"] = proc.num_threads()
                except Exception:
                    row["threads"] = 0
                try:
                    row["handles"] = proc.num_handles()
                except Exception:
                    row["handles"] = 0
                try:
                    row["ppid"] = proc.ppid()
                except Exception:
                    row["ppid"] = 0
                try:
                    row["user"] = (proc.username() or "").split("\\")[-1]
                except Exception:
                    row["user"] = ""
                try:
                    row["started"] = proc.create_time()
                except Exception:
                    row["started"] = 0
                try:
                    io = proc.io_counters()
                    prev = _io_prev.get(pid)
                    if prev and now > prev[0]:
                        dt = now - prev[0]
                        row["io_read"] = max(0, (io.read_bytes - prev[1]) / dt)
                        row["io_write"] = max(0, (io.write_bytes - prev[2]) / dt)
                    else:
                        row["io_read"] = row["io_write"] = 0
                    _io_prev[pid] = (now, io.read_bytes, io.write_bytes)
                except Exception:
                    row["io_read"] = row["io_write"] = 0
                if pid not in _cmdlines:
                    try:
                        _cmdlines[pid] = " ".join(proc.cmdline())
                    except Exception:
                        _cmdlines[pid] = ""
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            continue
        except psutil.AccessDenied:
            row.setdefault("name", "?")
        known, category, warning = classify(row.get("name", ""), row.get("exe"))
        fi = file_info(row.get("exe"))
        row["category"] = category
        row["file_desc"] = fi.get("description", "")
        row["company"] = fi.get("company", "")
        row["product"] = fi.get("product", "")
        row["version"] = fi.get("version", "")
        row["explain"] = known[1] if known else ""
        row["closable"] = known[2] if known else ("sì" if category in ("App", "Sviluppo", "Altro") else "sconsigliato")
        row["warning"] = warning
        row["location"] = location_hint(row.get("exe"))
        with _services_lock:
            row["services"] = _services.get(pid, [])
        if pid == 0:  # "System Idle Process" misura la CPU libera, non un consumo
            row["cpu"] = 0.0
        g = gpu_by_pid.get(pid, {})
        row["gpu"] = g.get("gpu", 0.0)
        row["gpu_engine"] = g.get("engine", "")
        row["gpu_dedicated"] = g.get("dedicated", 0)
        row["gpu_shared"] = g.get("shared", 0)
        row["windows"] = windows.get(pid, [])
        row["role"] = context.process_role(_cmdlines.get(pid, ""))
        out.append(row)

    names = {r["pid"]: r.get("name", "?") for r in out}
    for row in out:
        parent = names.get(row.get("ppid")) if row.get("ppid") and row.get("ppid") != row["pid"] else None
        row["parent_name"] = parent or ""
        row["facts"], row["summary"] = build_context(row, parent)

    _exe_paths.clear()
    _exe_paths.update(r["exe"] for r in out if r.get("exe"))
    for pid in list(_procs):
        if pid not in seen:
            _procs.pop(pid, None)
            _io_prev.pop(pid, None)
            _cmdlines.pop(pid, None)

    vm = psutil.virtual_memory()
    du = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
    system = {
        "cpu": psutil.cpu_percent(None),
        "cpu_count": NCPU,
        "mem_total": vm.total,
        "mem_used": vm.total - vm.available,
        "mem_percent": vm.percent,
        "disk_total": du.total,
        "disk_used": du.used,
        "boot": psutil.boot_time(),
        "count": len(out),
        "version": __version__,
        "gpu": gpu_total["gpu"],
        "gpu_engines": gpu_total["engines"],
        "gpu_mem": sum(r["gpu_dedicated"] for r in out),
        "gpu_names": [g["name"] for g in _ctx.gpus if "virtual" not in g["name"].lower()],
        "gpu_available": _gpu.ok,
        "net": network.live_rates(),
        "health": health.sentinel.summary(),
        "admin": bool(ctypes.windll.shell32.IsUserAnAdmin()),
    }
    return {"processes": out, "system": system, "time": now}


def collect_forever():
    psutil.cpu_percent(None)
    while True:
        if (bench.bench.status or {}).get("state") == "running":
            time.sleep(1)  # durante il benchmark il monitor non deve pesare sulla misura
            continue
        try:
            snap = collect()
            with _snap_lock:
                _snapshot.update(snap)
        except Exception as e:
            print("Errore raccolta:", e, file=sys.stderr)
        time.sleep(2)


def details(pid):
    """Informazioni pesanti calcolate solo quando apri il dettaglio di un processo."""
    d = {"pid": pid}
    try:
        p = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return {"error": "Il processo è terminato."}
    def safe(fn, default=None):
        try:
            return fn()
        except Exception:
            return default
    d["cmdline"] = " ".join(safe(p.cmdline, []) or [])
    d["cwd"] = safe(p.cwd, "")
    d["priority"] = {32: "Normale", 64: "Bassa", 16384: "Inferiore al normale",
                     32768: "Superiore al normale", 128: "Alta", 256: "Tempo reale"}.get(safe(p.nice, 0), str(safe(p.nice, "")))
    parent = safe(p.parent)
    d["parent"] = {"pid": parent.pid, "name": safe(parent.name, "?")} if parent else None
    d["children"] = [{"pid": c.pid, "name": safe(c.name, "?")} for c in safe(p.children, []) or [] if c.pid != pid][:50]
    conns = [] if pid == 0 else (safe(lambda: p.net_connections(kind="inet"), []) or [])
    d["connections"] = [{
        "local": f"{c.laddr.ip}:{c.laddr.port}" if c.laddr else "",
        "remote": f"{c.raddr.ip}:{c.raddr.port}" if c.raddr else "",
        "status": c.status,
    } for c in conns][:100]
    d["connection_count"] = len(conns)
    ct = safe(p.cpu_times)
    d["cpu_time"] = round(ct.user + ct.system, 1) if ct else 0
    return d


def kill(pid):
    try:
        p = psutil.Process(pid)
        name = p.name()
        p.terminate()
        p.wait(3)
        return {"ok": True, "message": f"{name} (PID {pid}) terminato."}
    except psutil.TimeoutExpired:
        return {"ok": True, "message": "Richiesta inviata, il processo sta terminando."}
    except psutil.AccessDenied:
        return {"ok": False, "message": "Accesso negato: serve avviare il monitor come amministratore."}
    except psutil.NoSuchProcess:
        return {"ok": False, "message": "Il processo non esiste più."}
    except Exception as e:
        return {"ok": False, "message": str(e)}


# ---------------------------------------------------------------- server HTTP

_net_lock = threading.Lock()  # un solo test di rete alla volta


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
        elif url.path == "/api/processes":
            with _snap_lock:
                self._send(200, json.dumps(_snapshot))
        elif url.path == "/api/icon":
            path = parse_qs(url.query).get("path", [""])[0]
            if path not in _exe_paths:  # solo eseguibili di processi attivi
                return self._send(404, b"", "image/png")
            if path not in _icon_cache:
                try:
                    _icon_cache[path] = icons.extract_png(path)
                except Exception:
                    _icon_cache[path] = None
            png = _icon_cache[path]
            if png:
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.send_header("Cache-Control", "max-age=3600")
                self.end_headers()
                self.wfile.write(png)
            else:
                self._send(404, b"", "image/png")
        elif url.path == "/api/details":
            pid = int(parse_qs(url.query).get("pid", ["0"])[0])
            self._send(200, json.dumps(details(pid)))
        elif url.path == "/api/network":
            pings = max(5, min(60, int(parse_qs(url.query).get("pings", ["20"])[0])))
            with _net_lock:
                self._send(200, json.dumps(network.run_test(pings)))
        elif url.path == "/api/health":
            self._send(200, json.dumps({"sentinel": health.sentinel.full(), "job": health.analyzer.status(),
                                        "reports": health.analyzer.list_reports(), "admin": health.is_admin()}))
        elif url.path == "/api/health/report":
            rep = health.analyzer.report(parse_qs(url.query).get("id", [""])[0])
            self._send(200 if rep else 404, json.dumps(rep or {}))
        elif url.path == "/api/health/file":
            q = parse_qs(url.query)
            data, ctype = health.analyzer.file(q.get("id", [""])[0], q.get("name", [""])[0])
            if data is None:
                return self._send(404, b"", "text/plain")
            self._send(200, data, ctype)
        elif url.path == "/api/health/history":
            days = max(7, min(180, int(parse_qs(url.query).get("days", ["90"])[0])))
            h = health.sentinel.history(days)
            h["markers"] = [{"ts": e["ts"], "title": e["title"], "kind": e["kind"]} for e in journal.entries()
                            if e["kind"] in ("action", "note", "settings") and e.get("ok", True) and e["ts"] >= time.time() - days * 86400]
            self._send(200, json.dumps(h))
        elif url.path == "/api/audit":
            st = audit.auditor.state()
            if not st["updated"] and not st["running"]:
                audit.auditor.refresh_async()
                st["running"] = True
            self._send(200, json.dumps(st))
        elif url.path == "/api/cleanup":
            st = cleanup.cleaner.state()
            if not st["updated"] and not st["scanning"]:
                cleanup.cleaner.scan_async()
                st["scanning"] = True
            self._send(200, json.dumps(st))
        elif url.path == "/api/bigfiles":
            self._send(200, json.dumps(bigfiles.scanner.state()))
        elif url.path == "/api/journal":
            self._send(200, json.dumps({"entries": journal.entries()}))
        elif url.path == "/api/gamemode":
            with _snap_lock:
                procs = list(_snapshot.get("processes", []))
            self._send(200, json.dumps({"settings": gamemode.settings(), "state": gamemode.state(), "candidates": gamemode.candidates(procs)}))
        elif url.path == "/api/bench":
            self._send(200, json.dumps({"status": bench.bench.status, "results": bench.bench.results(),
                                        "metrics": [{"key": k, "label": l, "unit": u, "higher": h} for k, l, u, h in bench.METRICS]}))
        elif url.path == "/api/settings":
            self._send(200, json.dumps({"autostart": tray.autostart_enabled(), "tray": _tray_running, "command": tray.autostart_command(),
                                        "admin": health.is_admin()}))
        else:
            self._send(404, "{}")

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(min(n, 1_000_000)).decode("utf-8"))
        except ValueError:
            return {}

    def do_POST(self):
        url = urlparse(self.path)
        # Protezione: accetta solo richieste dalla dashboard stessa (Origin) e indirizzate a questo server (Host,
        # contro il DNS rebinding). Le azioni modificano il sistema: nessun altro sito deve poterle chiamare.
        origin = self.headers.get("Origin", "")
        if (origin and origin != f"http://{HOST}:{PORT}") or self.headers.get("Host", "") not in (f"{HOST}:{PORT}", f"localhost:{PORT}"):
            return self._send(403, json.dumps({"ok": False, "message": "Origine non consentita"}))
        q = parse_qs(url.query)
        if url.path == "/api/audit/refresh":
            audit.auditor.refresh_async()
            return self._send(200, json.dumps({"ok": True}))
        if url.path == "/api/actions/run":
            items = [i for i in self._body().get("items", []) if isinstance(i, dict) and isinstance(i.get("params", {}), dict)]
            res = actions.run(items)
            audit.auditor.refresh_async()
            return self._send(200, json.dumps({"results": res}))
        if url.path == "/api/journal/undo":
            res = actions.undo(q.get("id", [""])[0])
            audit.auditor.refresh_async()
            return self._send(200, json.dumps(res))
        if url.path == "/api/journal/note":
            text = str(self._body().get("text", "")).strip()[:500]
            if not text:
                return self._send(400, json.dumps({"ok": False, "msg": "Nota vuota."}))
            return self._send(200, json.dumps({"ok": True, "entry": journal.add("note", text)}))
        if url.path == "/api/journal/delete":
            return self._send(200, json.dumps({"ok": journal.delete(q.get("id", [""])[0])}))
        if url.path == "/api/open":
            return self._send(200, json.dumps({"ok": actions.open_target(str(self._body().get("uri", "")))}))
        if url.path == "/api/cleanup/scan":
            cleanup.cleaner.scan_async()
            return self._send(200, json.dumps({"ok": True}))
        if url.path == "/api/cleanup/run":
            ids = [str(i) for i in self._body().get("ids", [])]
            return self._send(200, json.dumps(cleanup.cleaner.clean(ids)))
        if url.path == "/api/cleanup/open":
            return self._send(200, json.dumps({"ok": cleanup.cleaner.open_folder(q.get("id", [""])[0])}))
        if url.path == "/api/bigfiles/scan":
            try:
                threshold = int(self._body().get("min", bigfiles.DEFAULT_MIN))
            except (TypeError, ValueError):
                threshold = bigfiles.DEFAULT_MIN
            return self._send(200, json.dumps(bigfiles.scanner.scan_async(threshold)))
        if url.path == "/api/bigfiles/cancel":
            return self._send(200, json.dumps({"ok": bigfiles.scanner.cancel()}))
        if url.path == "/api/bigfiles/reveal":
            return self._send(200, json.dumps({"ok": bigfiles.scanner.reveal(str(self._body().get("path", "")))}))
        if url.path == "/api/bigfiles/delete":
            b = self._body()
            paths = [str(p) for p in b.get("paths", []) if isinstance(p, str)]
            return self._send(200, json.dumps(bigfiles.scanner.delete(paths, permanent=bool(b.get("permanent")))))
        if url.path == "/api/gamemode/settings":
            return self._send(200, json.dumps({"ok": True, "settings": gamemode.save_settings(self._body())}))
        if url.path == "/api/gamemode/on":
            return self._send(200, json.dumps(gamemode.activate()))
        if url.path == "/api/gamemode/off":
            return self._send(200, json.dumps(gamemode.deactivate()))
        if url.path == "/api/bench/run":
            return self._send(200, json.dumps(bench.bench.start(str(self._body().get("label", ""))[:80])))
        if url.path == "/api/bench/delete":
            bench.bench.delete(q.get("id", [""])[0])
            return self._send(200, json.dumps({"ok": True}))
        if url.path == "/api/settings/autostart":
            return self._send(200, json.dumps({"ok": True, "autostart": tray.set_autostart(bool(self._body().get("enable")))}))
        if url.path == "/api/kill":
            pid = int(parse_qs(url.query).get("pid", ["0"])[0])
            if pid in (0, 4, os.getpid()):
                return self._send(400, json.dumps({"ok": False, "message": "Processo non terminabile."}))
            self._send(200, json.dumps(kill(pid)))
        elif url.path == "/api/health/run":
            q = parse_qs(url.query)
            mode = q.get("mode", ["quick"])[0]
            lang = q.get("lang", ["en"])[0]
            windbg = q.get("windbg", ["skip"])[0]
            try:
                days = max(1, min(365, int(q.get("days", ["90"])[0])))
            except ValueError:
                days = 90
            if mode not in ("quick", "full") or lang not in ("it", "en") or windbg not in ("install", "skip"):
                return self._send(400, json.dumps({"ok": False, "message": "Parametri non validi."}))
            self._send(200, json.dumps(health.analyzer.start(mode, lang, days, windbg)))
        elif url.path == "/api/health/cancel":
            self._send(200, json.dumps(health.analyzer.cancel()))
        elif url.path == "/api/health/open":
            ok = health.analyzer.open_folder(parse_qs(url.query).get("id", [""])[0])
            self._send(200, json.dumps({"ok": ok}))
        else:
            self._send(404, "{}")


_tray_running = False


def main():
    global _tray_running
    threading.Thread(target=refresh_services_forever, daemon=True).start()
    threading.Thread(target=collect_forever, daemon=True).start()
    health.start_background()
    # Controlli più pesanti preparati in anticipo, dopo l'avvio, così le schede si aprono subito
    threading.Timer(15, audit.auditor.refresh_async).start()
    threading.Timer(30, cleanup.cleaner.scan_async).start()
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError:
        # Già in esecuzione: apri solo il browser
        if "--no-browser" not in sys.argv:
            webbrowser.open(f"http://{HOST}:{PORT}")
        return
    print(f"Monitor Processi attivo su http://{HOST}:{PORT}  (Ctrl+C per chiudere)")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(f"http://{HOST}:{PORT}")).start()
    icon = tray.Tray(f"http://{HOST}:{PORT}", health.sentinel, lambda: os._exit(0)) if "--tray" in sys.argv else None
    if icon and icon.available():
        # L'icona deve girare nel thread principale; il server passa in un thread secondario
        threading.Thread(target=server.serve_forever, daemon=True).start()
        _tray_running = True
        icon.run()
        return
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
