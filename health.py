"""Salute del sistema: sentinella degli eventi critici e lancio di Crash Analyzer dalla dashboard.

- Sentinella (senza permessi di amministratore): ogni minuto legge dal registro di sistema i reset del
  driver video, gli errori hardware WHEA, gli spegnimenti improvvisi e le schermate blu, contandoli
  dall'ultimo avvio e negli ultimi 7 giorni.
- Analisi: avvia crash_analyzer.ps1 con i permessi di amministratore (richiesta UAC di Windows),
  ne segue l'avanzamento tramite un file di stato e rende disponibili i report in crash_reports\\.
"""
import ctypes
import json
import os
import re
import subprocess
import threading
import time
from ctypes import wintypes
from datetime import datetime

import psutil

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "crash_analyzer.ps1")
REPORTS = os.path.join(HERE, "crash_reports")
CREATE_NO_WINDOW = 0x08000000

# ---------------------------------------------------------------- sentinella

# Categorie sorvegliate: provider del registro di sistema, ID (None = tutti) e livello massimo (1 critico, 2 errore, 3 avviso)
WATCH = {
    "gpu": {"label": "Reset del driver video", "providers": ["nvlddmkm", "amdkmdag", "amdwddmg", "igfx", "igfxn", "Display"],
            "ids": None, "level": 3},
    "whea": {"label": "Errori hardware (WHEA)", "providers": ["Microsoft-Windows-WHEA-Logger"], "ids": None, "level": 3},
    "crash": {"label": "Spegnimenti improvvisi", "providers": ["Microsoft-Windows-Kernel-Power"], "ids": [41], "level": 3},
    "bsod": {"label": "Schermate blu", "providers": ["Microsoft-Windows-WER-SystemErrorReporting"], "ids": [1001], "level": 3},
}


# Get-WinEvent invece di wevtutil: wevtutil, con l'output rediretto, rovina le lettere accentate dei messaggi.
_PS_EVENTS = r"""
$prov = @(__PROV__)
$ev = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = $prov; StartTime = (Get-Date).AddDays(-__DAYS__) } -MaxEvents __MAX__ -ErrorAction SilentlyContinue)
@($ev | ForEach-Object {
  $bc = ''
  if ($_.Id -eq 41) { try { $x = [xml]$_.ToXml(); $bc = ($x.Event.EventData.Data | Where-Object Name -eq 'BugcheckCode').'#text' } catch {} }
  [pscustomobject]@{ p = $_.ProviderName; i = $_.Id; l = [int]$_.Level; t = [DateTimeOffset]::new($_.TimeCreated).ToUnixTimeSeconds(); m = (($_.Message -replace '\s+', ' ') + '').Trim(); bc = "$bc" }
}) | ConvertTo-Json -Compress -Depth 2
"""


def _query_events(days=7, max_events=2000):
    from context import _powershell  # stessa gestione di codifica e PSModulePath usata per le firme digitali
    providers = sorted({p for w in WATCH.values() for p in w["providers"]})
    script = _PS_EVENTS.replace("__PROV__", ", ".join(f"'{p}'" for p in providers)).replace("__DAYS__", str(int(days))).replace("__MAX__", str(int(max_events)))
    res = _powershell(script, timeout=180)
    if res is None:
        return []
    if isinstance(res, dict):
        res = [res]
    return [{"provider": e["p"], "id": e["i"], "level": e["l"], "ts": e["t"], "msg": (e.get("m") or "")[:400],
             "data": {"BugcheckCode": e.get("bc") or ""}} for e in res]


def _category(ev):
    for key, w in WATCH.items():
        if ev["provider"] in w["providers"] and (w["ids"] is None or ev["id"] in w["ids"]) and 0 < ev["level"] <= w["level"]:
            if key == "gpu" and ev["provider"] == "Display" and ev["id"] != 4101:
                return None
            if key == "crash" and ev["data"].get("BugcheckCode", "0") not in ("0", ""):
                return "bsod"  # spegnimento dovuto a una schermata blu: lo conta la categoria BSOD
            return key
    return None


class Sentinel:
    """Conta gli eventi critici dall'ultimo avvio e negli ultimi 7 giorni, aggiornando ogni minuto."""

    def __init__(self, interval=60):
        self.interval = interval
        self.lock = threading.Lock()
        self.state = {"ok": False, "updated": 0, "boot": psutil.boot_time(), "cats": {}, "recent": [], "error": ""}
        self.hist = {"days": 0, "updated": 0, "series": {}, "dates": []}
        self.listeners = []  # funzioni chiamate con l'elenco dei nuovi eventi critici (notifiche)
        self._seen = None

    def refresh(self):
        boot = psutil.boot_time()
        try:
            events = _query_events()
            err = ""
        except Exception as e:  # registro non leggibile: la dashboard lo mostra senza bloccarsi
            events, err = [], str(e)
        cats = {k: {"label": w["label"], "boot": 0, "week": 0, "last": 0} for k, w in WATCH.items()}
        recent = []
        for ev in events:
            c = _category(ev)
            if not c:
                continue
            cats[c]["week"] += 1
            if ev["ts"] >= boot:
                cats[c]["boot"] += 1
            cats[c]["last"] = max(cats[c]["last"], ev["ts"])
            if len(recent) < 30:
                recent.append({"cat": c, "label": WATCH[c]["label"], "ts": ev["ts"], "provider": ev["provider"],
                               "id": ev["id"], "msg": ev["msg"], "since_boot": ev["ts"] >= boot})
        with self.lock:
            self.state = {"ok": not err, "updated": time.time(), "boot": boot, "cats": cats, "recent": recent, "error": err}
        # notifiche: eventi critici comparsi dopo la lettura precedente (non alla prima lettura)
        keys = {(r["ts"], r["provider"], r["id"]) for r in recent if r["since_boot"]}
        if self._seen is not None:
            new = [r for r in recent if r["since_boot"] and (r["ts"], r["provider"], r["id"]) not in self._seen]
            if new:
                for fn in list(self.listeners):
                    try:
                        fn(new)
                    except Exception:
                        pass
        self._seen = keys

    def history(self, days=90, max_age=900):
        """Eventi critici per giorno negli ultimi `days` giorni (ricalcolato al massimo ogni 15 minuti)."""
        with self.lock:
            if self.hist["days"] >= days and time.time() - self.hist["updated"] < max_age:
                return json.loads(json.dumps(self.hist))
        events = _query_events(days, 50000)
        today = datetime.now().date()
        dates = [(today.fromordinal(today.toordinal() - i)).isoformat() for i in range(days - 1, -1, -1)]
        series = {k: [0] * days for k in WATCH}
        for ev in events:
            c = _category(ev)
            if not c:
                continue
            d = datetime.fromtimestamp(ev["ts"]).date().isoformat()
            if d in dates:
                series[c][dates.index(d)] += 1
        h = {"days": days, "updated": time.time(), "dates": dates, "series": series,
             "labels": {k: w["label"] for k, w in WATCH.items()}}
        with self.lock:
            self.hist = h
        return json.loads(json.dumps(h))

    def loop(self):
        while True:
            self.refresh()
            time.sleep(self.interval)

    def summary(self):
        with self.lock:
            s = self.state
            return {"ok": s["ok"], "updated": s["updated"], "since_boot": sum(c["boot"] for c in s["cats"].values()),
                    "week": sum(c["week"] for c in s["cats"].values()),
                    "cats": {k: c["boot"] for k, c in s["cats"].items()}}

    def full(self):
        with self.lock:
            return json.loads(json.dumps(self.state))


# ---------------------------------------------------------------- avvio con i permessi di amministratore

class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
SEE_MASK_NOCLOSEPROCESS = 0x40
ERROR_CANCELLED = 1223


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _quote(a):
    return '"' + a.replace('"', '\\"') + '"' if (" " in a or not a) else a


class ElevatedProcess:
    """Processo avviato con la richiesta UAC; se il monitor è già amministratore, avvio diretto."""

    def __init__(self, exe, args):
        self.handle = None
        self.popen = None
        if is_admin():
            self.popen = subprocess.Popen([exe] + args, creationflags=CREATE_NO_WINDOW)
            return
        sei = SHELLEXECUTEINFOW()
        sei.cbSize = ctypes.sizeof(sei)
        sei.fMask = SEE_MASK_NOCLOSEPROCESS
        sei.lpVerb = "runas"
        sei.lpFile = exe
        sei.lpParameters = " ".join(_quote(a) for a in args)
        sei.nShow = 0  # finestra nascosta: l'avanzamento si vede nella dashboard
        if not _shell32.ShellExecuteExW(ctypes.byref(sei)):
            err = ctypes.get_last_error()
            raise PermissionError("cancelled" if err == ERROR_CANCELLED else f"ShellExecuteEx error {err}")
        self.handle = sei.hProcess

    def wait(self):
        if self.popen:
            return self.popen.wait()
        _kernel32.WaitForSingleObject(self.handle, 0xFFFFFFFF)
        code = wintypes.DWORD()
        _kernel32.GetExitCodeProcess(self.handle, ctypes.byref(code))
        _kernel32.CloseHandle(self.handle)
        self.handle = None
        return code.value

    def terminate(self):
        if self.popen:
            self.popen.terminate()
        elif self.handle:
            _kernel32.TerminateProcess(self.handle, 1)


# ---------------------------------------------------------------- analisi e report

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")  # nome di cartella semplice: niente punti, quindi niente ".."
FILES = {"REPORT.html": "text/html; charset=utf-8", "REPORT.txt": "text/plain; charset=utf-8"}


def _report_dir(rid):
    """Percorso di un report a partire dal suo id (nome della cartella), solo dentro crash_reports."""
    if not rid or not _ID_RE.match(rid):
        return None
    p = os.path.join(REPORTS, rid)
    return p if os.path.isfile(os.path.join(p, "report.json")) else None


def _load_json(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


class Analyzer:
    def __init__(self):
        self.lock = threading.Lock()
        self.job = None  # stato dell'analisi in corso o dell'ultima eseguita in questa sessione
        self.proc = None

    def list_reports(self):
        out = []
        if os.path.isdir(REPORTS):
            for name in os.listdir(REPORTS):
                p = os.path.join(REPORTS, name, "report.json")
                if os.path.isfile(p):
                    try:
                        j = _load_json(p)
                        out.append({"id": name, "generated": j.get("generated", ""), "mode": j.get("mode", ""),
                                    "lang": j.get("lang", ""), "days": j.get("days", 0), "main": j.get("main", ""),
                                    "findings": len(j.get("findings", [])),
                                    "high": sum(1 for f in j.get("findings", []) if f.get("sev") == "HIGH"),
                                    "zip": bool(j.get("paths", {}).get("zip")) and os.path.isfile(j["paths"]["zip"])})
                    except Exception:
                        continue
        out.sort(key=lambda r: r["generated"], reverse=True)
        return out

    def report(self, rid):
        d = _report_dir(rid)
        if not d:
            return None
        j = _load_json(os.path.join(d, "report.json"))
        j["id"] = rid
        return j

    def file(self, rid, name):
        d = _report_dir(rid)
        if not d or name not in FILES:
            return None, None
        p = os.path.join(d, name)
        if not os.path.isfile(p):
            return None, None
        with open(p, "rb") as f:
            return f.read(), FILES[name]

    def open_folder(self, rid):
        d = _report_dir(rid)
        if not d:
            return False
        z = d + ".zip"
        if os.path.isfile(z):
            subprocess.Popen(["explorer.exe", f"/select,{z}"])
        else:
            os.startfile(d)
        return True

    def status(self):
        with self.lock:
            job = dict(self.job) if self.job else None
        if job and job.get("state") == "running":
            try:
                st = _load_json(job["status_file"])
                job.update({k: st[k] for k in ("step", "total", "text") if k in st})
            except Exception:
                pass
        return job

    def start(self, mode, lang, days, windbg):
        with self.lock:
            if self.job and self.job.get("state") in ("starting", "running"):
                return {"ok": False, "message": "Un'analisi è già in corso."}
            os.makedirs(REPORTS, exist_ok=True)
            rid = f"{os.environ.get('COMPUTERNAME', 'PC')}-{datetime.now():%Y%m%d-%H%M%S}-{mode}"
            out = os.path.join(REPORTS, rid)
            status_file = os.path.join(REPORTS, f".status-{rid}.json")
            self.job = {"id": rid, "state": "starting", "mode": mode, "lang": lang, "days": days,
                        "started": time.time(), "step": 0, "total": 13 if mode == "full" else 8,
                        "text": "In attesa dell'autorizzazione di Windows (UAC)…", "status_file": status_file, "message": ""}
        args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", SCRIPT,
                "-Mode", mode, "-Lang", lang, "-Days", str(days), "-OutDir", out, "-Json",
                "-StatusFile", status_file, "-WinDbg", windbg, "-NoOpen"]
        threading.Thread(target=self._run, args=(args,), daemon=True).start()
        return {"ok": True, "id": rid}

    def _run(self, args):
        try:
            proc = ElevatedProcess(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                                r"System32\WindowsPowerShell\v1.0\powershell.exe"), args)
        except PermissionError as e:
            with self.lock:
                self.job.update(state="cancelled" if str(e) == "cancelled" else "error",
                                message="Autorizzazione negata: l'analisi richiede i permessi di amministratore."
                                if str(e) == "cancelled" else str(e))
            return
        with self.lock:
            self.proc = proc
            self.job["state"] = "running"
        code = proc.wait()
        with self.lock:
            self.proc = None
            job = self.job
            try:
                st = _load_json(job["status_file"])
            except Exception:
                st = {}
            if job.get("state") == "cancelling":
                job.update(state="cancelled", message="Analisi interrotta.")
            elif st.get("state") == "done" and _report_dir(job["id"]):
                job.update(state="done", step=job["total"], text=st.get("text", ""), message="")
            else:
                job.update(state="error", message=st.get("text") or f"L'analisi è terminata con codice {code}.")
            job["finished"] = time.time()
            try:
                os.remove(job["status_file"])
            except OSError:
                pass

    def cancel(self):
        with self.lock:
            if not self.proc or not self.job or self.job.get("state") != "running":
                return {"ok": False, "message": "Nessuna analisi in corso."}
            self.job["state"] = "cancelling"
            self.proc.terminate()
        return {"ok": True, "message": "Interruzione in corso…"}


sentinel = Sentinel()
analyzer = Analyzer()


def start_background():
    threading.Thread(target=sentinel.loop, daemon=True).start()


if __name__ == "__main__":
    sentinel.refresh()
    print(json.dumps(sentinel.full(), indent=2, ensure_ascii=False)[:3000])
