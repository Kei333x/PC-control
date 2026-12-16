"""PC-control: local server that exposes the running processes to a web dashboard.

Start:  python monitor.py   ->  opens http://127.0.0.1:8765
Runs locally only (127.0.0.1): no data leaves the PC.
Dependencies: see requirements.txt. Documentation: README.md, CHANGELOG.md, ROADMAP.md.
"""
import ctypes
import hashlib
import hmac
import json
import os
import secrets
import socket
import struct
import sys
import threading
import time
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
from winsafe import confirm, is_admin, open_as_user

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
    """Reads description, company, product and version from the executable's resources."""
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


# ---------------------------------------------------------------- services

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


# ---------------------------------------------------------------- process collection

_procs = {}     # pid -> psutil.Process (needed to measure CPU between two readings)
_io_prev = {}   # pid -> (t, read_bytes, write_bytes)
_cmdlines = {}  # pid -> command line (does not change during the process lifetime)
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
        category = "System" if not exe else "Other"
    warning = None
    if key in MUST_BE_SYSTEM32 and path and "/windows/system32/" not in path and "/windows/syswow64/" not in path:
        warning = ("This name belongs to a system process, but the executable is NOT in "
                   "C:\\Windows\\System32: this is typical malware behavior. Run an antivirus scan.")
    return known, category, warning


def location_hint(exe):
    path = (exe or "").lower().replace("\\", "/")
    if not path:
        return "Path not accessible (protected or system process; run as administrator to see it)."
    if "/windows/system32/" in path or "/windows/syswow64/" in path:
        return "Windows component (system folder)."
    if "/windowsapps/" in path:
        return "App installed from the Microsoft Store."
    if "/program files" in path:
        return "Program installed for all users."
    if "/appdata/local/temp/" in path:
        return "Running from the temporary folder: typical of installers, but keep an eye on it if it stays running."
    if "/appdata/" in path:
        return "Program installed for your user only (AppData folder)."
    if "/windows/" in path:
        return "Windows component."
    return "Custom location."


START_TYPES = {"automatic": "automatic (starts with Windows)", "manual": "manual (starts when needed)",
               "disabled": "disabled"}


def build_context(row, parent_name):
    """Gathers concrete facts about the process and, if there is no hand-written description, composes one."""
    facts = []  # (level, text) with level in ok / info / warn / bad
    exe = row.get("exe") or ""
    exe_l = exe.lower()

    if row["role"]:
        facts.append(("info", row["role"]))
    if row["windows"]:
        titles = ", ".join(f"“{t}”" for t in row["windows"][:3])
        facts.append(("info", f"Open window: {titles}" + (" and others" if len(row["windows"]) > 3 else "")))
    elif row["category"] != "System":
        facts.append(("info", "Runs in the background: it has no visible windows."))
    if parent_name:
        facts.append(("info", f"Started by {parent_name} (PID {row['ppid']})."))

    auto = _ctx.autostart.get(exe_l)
    if auto:
        facts.append(("info", f"Starts automatically with Windows — {auto}."))
    for s in row["services"]:
        if s.get("start"):
            facts.append(("info", f"Service “{s['display']}”, startup type: {START_TYPES.get(s['start'], s['start'])}."))
            break

    sig = _ctx.signatures.get(exe) if exe else None
    if exe and sig is None:
        _ctx.request_signature(exe)
    if sig:
        st = sig["status"]
        if st == "Valid":
            facts.append(("ok", f"Digitally signed by {sig['signer'] or 'a verified publisher'}: its origin is verified."))
        elif st == "NotSigned":
            risky = "/appdata/" in exe_l.replace("\\", "/") or "/temp/" in exe_l.replace("\\", "/")
            facts.append(("warn" if risky else "info",
                          "Not digitally signed: there is no way to verify who made it."
                          + (" It is in your user folder: make sure you installed it yourself." if risky else "")))
        elif st in ("HashMismatch", "NotTrusted"):
            facts.append(("bad", "Digital signature NOT valid: the file may have been tampered with. Check it with your antivirus."))

    if row["gpu"] >= 1 and row["gpu_engine"]:
        facts.append(("info", f"Using the GPU for: {ENGINE_NAMES.get(row['gpu_engine'], row['gpu_engine'])}."))

    summary = ""
    if not row["explain"]:
        parts = []
        desc, prod, comp = row["file_desc"], row["product"], row["company"]
        if desc or prod:
            s = f"“{desc or prod}”"
            if prod and desc and prod.lower() != desc.lower():
                s += f", part of {prod}"
            if comp and comp.lower() not in ("unknown", desc.lower()):
                s += f", made by {comp}"
            parts.append(s + ".")
        hint = context.name_hint(row["name"])
        if hint and not row["role"]:
            parts.append(hint)
        if row["services"]:
            s = row["services"][0]
            parts.append(f"Hosts the Windows service “{s['display']}”"
                         + (f": {s['description']}" if s.get("description") else "."))
        if not parts and not exe:
            parts.append("Windows does not allow reading the details of this process without administrator rights.")
        if not parts:
            parts.append("The file has no description. Look at its path and at the process that started it to work out which program it belongs to.")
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
                proc.cpu_percent(None)  # first reading: initializes the counter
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
        row["closable"] = known[2] if known else ("yes" if category in ("App", "Development", "Other") else "caution")
        row["warning"] = warning
        row["location"] = location_hint(row.get("exe"))
        with _services_lock:
            row["services"] = _services.get(pid, [])
        if pid == 0:  # "System Idle Process" measures idle CPU, not usage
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
            time.sleep(1)  # during the benchmark the monitor must not weigh on the measurement
            continue
        try:
            snap = collect()
            with _snap_lock:
                _snapshot.update(snap)
        except Exception as e:
            print("Collection error:", e, file=sys.stderr)
        time.sleep(2)


def details(pid):
    """Expensive information, computed only when you open the details of a process."""
    d = {"pid": pid}
    try:
        p = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return {"error": "The process has ended."}
    def safe(fn, default=None):
        try:
            return fn()
        except Exception:
            return default
    d["cmdline"] = " ".join(safe(p.cmdline, []) or [])
    d["cwd"] = safe(p.cwd, "")
    d["priority"] = {32: "Normal", 64: "Low", 16384: "Below normal",
                     32768: "Above normal", 128: "High", 256: "Realtime"}.get(safe(p.nice, 0), str(safe(p.nice, "")))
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


def kill(pid, name, started):
    """Ends the process only if it is still the one shown on the page: Windows reuses the PIDs of ended processes."""
    if pid in (0, 4, os.getpid()):
        return {"ok": False, "message": "This process cannot be ended."}
    try:
        p = psutil.Process(pid)
        if p.name() != name or not abs(p.create_time() - started) <= 0.01:  # written so that NaN is refused
            return {"ok": False, "message": "This PID now belongs to another process: nothing was ended."}
        known = classify(name, "")[0]
        if known and known[2] == "no":
            return {"ok": False, "message": f"{name} is critical for Windows: the monitor does not end it."}
        p.terminate()
        p.wait(3)
        return {"ok": True, "message": f"{name} (PID {pid}) ended."}
    except psutil.TimeoutExpired:
        return {"ok": True, "message": "Request sent, the process is shutting down."}
    except psutil.AccessDenied:
        return {"ok": False, "message": "Access denied: the monitor needs to run as administrator."}
    except psutil.NoSuchProcess:
        return {"ok": False, "message": "The process no longer exists."}
    except Exception as e:
        return {"ok": False, "message": str(e)}


# ---------------------------------------------------------------- HTTP server

_net_lock = threading.Lock()  # only one network test at a time


# Session key, new at every start: the page receives it and sends it back with every request, so other sites and programs
# that do not read the page cannot use the API. READ_KEY is a weaker key for what the browser loads by address (icons and
# report files): it ends up in the history and opens nothing else.
TOKEN = secrets.token_urlsafe(32)
READ_KEY = hmac.new(TOKEN.encode(), b"read", hashlib.sha256).hexdigest()
MAX_BODY = 1_000_000
_open_keys = {}  # single-use key -> expiry
_open_keys_lock = threading.Lock()


with open(os.path.join(HERE, "index.html"), encoding="utf-8") as _f:
    PAGE = _f.read()  # read once: a page modified while the monitor runs must not receive the key

# Programs that forward connections coming from containers and virtual machines
_FORWARDERS = {"com.docker.backend.exe", "vpnkit.exe", "wslrelay.exe", "wslhost.exe", "svchost.exe", "system"}


def _same_user(client):
    """True if the connection comes from a program of this user: other users of the PC can reach 127.0.0.1 too."""
    try:
        for c in psutil.net_connections("tcp"):
            if c.pid and c.laddr and c.raddr and tuple(c.laddr) == client[:2] and c.raddr.port == PORT:
                p = psutil.Process(c.pid)
                return p.username() == psutil.Process().username() and p.name().lower() not in _FORWARDERS
    except (psutil.Error, OSError):
        pass
    return False


def dashboard_url():
    """Single-use address that opens the dashboard with the session key. The plain address also works, but only for programs
    of the same user and only if the server is not elevated: otherwise any program could ask for the key."""
    key = secrets.token_urlsafe(32)
    with _open_keys_lock:
        _open_keys[key] = time.time() + 60
    return f"http://{HOST}:{PORT}/open/{key}"


def open_dashboard():
    open_as_user(dashboard_url())


def _use_open_key(key):
    with _open_keys_lock:
        return _open_keys.pop(key, 0) > time.time()


class _Declined(Exception):
    pass


def _approve(what):
    """With an elevated monitor no UAC prompt appears: each change is confirmed in a dialog that shows what will really happen.
    The session key alone, which a program could read from the browser, is therefore not enough to use administrator rights."""
    if is_admin() and not confirm(f"The dashboard asks to use administrator rights for:\n\n{what[:1500]}\n\nContinue?"):
        raise _Declined


class _BadRequest(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows it would let a second program listen on the same port

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    timeout = 30  # seconds without data before an idle connection is closed

    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        super().end_headers()

    def _send(self, code, body, ctype="application/json; charset=utf-8", csp="default-src 'none'; frame-ancestors 'none'"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", csp)
        self.end_headers()
        self.wfile.write(data)

    def _page(self, with_key):
        nonce = secrets.token_urlsafe(16)
        page = PAGE.replace("<script>", f'<script nonce="{nonce}">', 1)
        if with_key:
            page = page.replace('<meta name="session-key" content="">', f'<meta name="session-key" content="{TOKEN} {READ_KEY}">', 1)
        self._send(200, page, "text/html; charset=utf-8",
                   f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
                   "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")

    def _allowed(self, url):
        """Host (against DNS rebinding), Origin (other sites) and session key."""
        hosts = (f"{HOST}:{PORT}", f"localhost:{PORT}")
        if self.headers.get("Host", "").lower() not in hosts:
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin.lower() not in [f"http://{h}" for h in hosts]:
            return False
        if self.command == "GET" and not url.path.startswith("/api/"):
            return True  # the page itself; the key is added only when it is due
        if self.command == "GET" and url.path in ("/api/icon", "/api/health/file"):
            given, expected = parse_qs(url.query).get("k", [""])[0], READ_KEY
        else:
            given, expected = self.headers.get("X-Session-Key", ""), TOKEN
        return hmac.compare_digest(given.encode("utf-8", "replace"), expected.encode())

    def _handle(self, method):
        try:
            url = urlparse(self.path)
            if not self._allowed(url):
                self._discard_body()
                return self._send(403, json.dumps({"ok": False, "message": "Request not allowed."}))
            method(url)
        except _Declined:
            msg = "Nothing was changed: not confirmed in the Windows dialog."
            self._send(200, json.dumps({"ok": False, "message": msg, "msg": msg}))
        except _BadRequest as e:
            self._send(e.code, json.dumps({"ok": False, "message": str(e), "msg": str(e)}))
        except (ConnectionError, TimeoutError):
            pass  # the browser closed the page
        except Exception as e:
            print("Request error:", self.path.split("?")[0], repr(e), file=sys.stderr)
            try:
                self._send(500, json.dumps({"ok": False, "message": "Internal error.", "msg": "Internal error."}))
            except OSError:
                pass

    def do_GET(self):
        self._handle(self._get)

    def do_POST(self):
        self._handle(self._post)

    def _number(self, url, name, default):
        try:
            return int(parse_qs(url.query).get(name, [default])[0])
        except ValueError:
            raise _BadRequest(400, "Invalid parameters.")

    def _get(self, url):
        if url.path in ("/", "/index.html"):
            self._page(with_key=not is_admin() and _same_user(self.client_address))
        elif url.path.startswith("/open/"):
            self._page(with_key=_use_open_key(url.path[len("/open/"):]))
        elif url.path == "/api/processes":
            with _snap_lock:
                snapshot = json.dumps(_snapshot)
            self._send(200, snapshot)
        elif url.path == "/api/icon":
            path = parse_qs(url.query).get("path", [""])[0]
            if path not in _exe_paths:  # only executables of running processes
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
            self._send(200, json.dumps(details(self._number(url, "pid", 0))))
        elif url.path == "/api/network":
            pings = max(5, min(60, self._number(url, "pings", 20)))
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
            # The report has its own scripts and text from the event log: isolated, it cannot act on the dashboard
            self._send(200, data, ctype, "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox; default-src 'none'; "
                                         "script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'none'")
        elif url.path == "/api/health/history":
            days = max(7, min(180, self._number(url, "days", 90)))
            try:
                h = health.sentinel.history(days)
            except Exception as e:
                return self._send(200, json.dumps({"error": str(e) or type(e).__name__}))
            try:
                entries = journal.entries()
            except journal.JournalError:
                entries = []
            h["markers"] = [{"ts": e["ts"], "title": e["title"], "kind": e["kind"]} for e in entries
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
            try:
                self._send(200, json.dumps({"entries": journal.entries(), "problems": journal.problems()}))
            except journal.JournalError as e:
                self._send(200, json.dumps({"entries": [], "error": str(e)}))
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

    def _discard_body(self):
        """Closing a connection with unread data makes Windows drop the answer too."""
        length = self.headers.get("Content-Length") or "0"
        if length.isascii() and length.isdigit() and len(length) < 9 and int(length) <= MAX_BODY:
            self.rfile.read(int(length))

    def _body(self):
        length = self.headers.get("Content-Length") or "0"
        if not (length.isascii() and length.isdigit()):
            raise _BadRequest(400, "Invalid request.")
        if len(length) > 9 or int(length) > MAX_BODY:
            raise _BadRequest(413, "Request too large.")
        if int(length) == 0:
            return {}
        try:
            body = json.loads(self.rfile.read(int(length)).decode("utf-8"))
        except (ValueError, RecursionError):
            raise _BadRequest(400, "Invalid request.")
        if not isinstance(body, dict):
            raise _BadRequest(400, "Invalid request.")
        return body

    def _list(self, body, key):
        value = body.get(key, [])
        if not isinstance(value, list):
            raise _BadRequest(400, "Invalid parameters.")
        return value

    def _post(self, url):
        q = parse_qs(url.query)
        if url.path == "/api/audit/refresh":
            audit.auditor.refresh_async()
            return self._send(200, json.dumps({"ok": True}))
        if url.path == "/api/actions/run":
            # The page only says which proposals to apply: settings and values are the ones decided by the server
            uids = [str(u) for u in self._list(self._body(), "uids")]
            items = audit.auditor.resolve(uids)
            if not items or None in items:
                return self._send(200, json.dumps({"results": [{"id": "", "ok": False, "msg": "Nothing was changed: the check-up has changed in the meantime. Refresh it and try again."}]}))
            _approve("\n".join(actions.describe(i["id"], i["params"]) for i in items))
            res = actions.run(items)
            audit.auditor.refresh_async()
            return self._send(200, json.dumps({"results": res}))
        if url.path == "/api/journal/undo":
            _approve("Undo. " + actions.describe_undo(q.get("id", [""])[0]))
            res = actions.undo(q.get("id", [""])[0])
            audit.auditor.refresh_async()
            return self._send(200, json.dumps(res))
        if url.path == "/api/journal/note":
            text = str(self._body().get("text", "")).strip()[:500]
            if not text:
                return self._send(400, json.dumps({"ok": False, "msg": "Empty note."}))
            entry = journal.add("note", text)
            return self._send(200, json.dumps({"ok": bool(entry), "entry": entry, "msg": "" if entry else "Note not saved: the Journal cannot be read or written."}))
        if url.path == "/api/journal/delete":
            try:
                return self._send(200, json.dumps({"ok": journal.delete(q.get("id", [""])[0])}))
            except journal.JournalError as e:
                return self._send(200, json.dumps({"ok": False, "msg": str(e)}))
        if url.path == "/api/open":
            return self._send(200, json.dumps({"ok": actions.open_target(str(self._body().get("uri", "")))}))
        if url.path == "/api/cleanup/scan":
            cleanup.cleaner.scan_async()
            return self._send(200, json.dumps({"ok": True}))
        if url.path == "/api/cleanup/run":
            ids = [str(i) for i in self._list(self._body(), "ids")]
            _approve("Cleanup:\n" + "\n".join(t["title"] for t in cleanup.TARGETS if t["id"] in ids))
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
            paths = [str(p) for p in self._list(b, "paths") if isinstance(p, str)]
            _approve(f"Delete {len(paths)} items:\n" + "\n".join(paths))
            return self._send(200, json.dumps(bigfiles.scanner.delete(paths, permanent=b.get("permanent") is True)))
        if url.path == "/api/gamemode/settings":
            return self._send(200, json.dumps({"ok": True, "settings": gamemode.save_settings(self._body())}))
        if url.path == "/api/gamemode/on":
            _approve("Game mode, closes:\n" + "\n".join(gamemode.settings()["apps"]))
            return self._send(200, json.dumps(gamemode.activate()))
        if url.path == "/api/gamemode/off":
            return self._send(200, json.dumps(gamemode.deactivate()))
        if url.path == "/api/bench/run":
            return self._send(200, json.dumps(bench.bench.start(str(self._body().get("label", ""))[:80])))
        if url.path == "/api/bench/delete":
            try:
                bench.bench.delete(q.get("id", [""])[0])
            except journal.JournalError as e:
                return self._send(200, json.dumps({"ok": False, "msg": str(e)}))
            return self._send(200, json.dumps({"ok": True}))
        if url.path == "/api/settings/autostart":
            try:
                return self._send(200, json.dumps({"ok": True, "autostart": tray.set_autostart(bool(self._body().get("enable")))}))
            except journal.JournalError as e:
                return self._send(200, json.dumps({"ok": False, "autostart": tray.autostart_enabled(), "msg": f"Nothing was changed. {e}"}))
        if url.path == "/api/kill":
            b = self._body()
            if type(b.get("pid")) is not int or not isinstance(b.get("name"), str) or type(b.get("started")) not in (int, float):
                raise _BadRequest(400, "Invalid parameters.")
            _approve(f"End process {b['name'][:200]} (PID {b['pid']})")
            self._send(200, json.dumps(kill(b["pid"], b["name"], b["started"])))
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
                return self._send(400, json.dumps({"ok": False, "message": "Invalid parameters."}))
            _approve(f"Crash Analyzer, {mode} analysis" + (" with WinDbg installation" if windbg == "install" else ""))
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
    try:
        server = Server((HOST, PORT), Handler)
    except OSError:
        # Already running: just open the browser. If that monitor is elevated, the page explains how to open it
        if "--no-browser" not in sys.argv:
            open_as_user(f"http://{HOST}:{PORT}")
        return
    threading.Thread(target=refresh_services_forever, daemon=True).start()
    threading.Thread(target=collect_forever, daemon=True).start()
    health.start_background()
    # Heavier checks prepared ahead of time, after startup, so the tabs open immediately
    threading.Timer(15, audit.auditor.refresh_async).start()
    threading.Timer(30, cleanup.cleaner.scan_async).start()
    print(f"PC-control running at http://{HOST}:{PORT}  (Ctrl+C to quit)")
    if "--no-browser" not in sys.argv:
        threading.Timer(1.0, open_dashboard).start()
    icon = tray.Tray(open_dashboard, health.sentinel, lambda: os._exit(0)) if "--tray" in sys.argv else None
    if icon and icon.available():
        # The icon must run on the main thread; the server moves to a secondary thread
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
