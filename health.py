"""System health: the Sentinel for critical events, and launching Crash Analyzer from the dashboard.

- Sentinel (no administrator rights needed): every minute it reads the event log for graphics driver
  resets, WHEA hardware errors, unexpected shutdowns and blue screens, counting them since the last
  boot and over the last 7 days.
- Analysis: starts crash_analyzer.ps1 with administrator rights (Windows UAC prompt), follows its
  progress through a status file and makes the reports in crash_reports\\ available.
"""
import ctypes
import json
import os
import re
import secrets
import subprocess
import threading
import time
from ctypes import wintypes
from datetime import datetime

import psutil

from winsafe import CREATE_NO_WINDOW, EXPLORER, POWERSHELL, is_admin, open_folder, is_link, ps_quote, verified_script

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "crash_analyzer.ps1")
with open(SCRIPT, "rb") as _f:
    SCRIPT_BYTES = _f.read()  # read once: a copy modified while the monitor runs does not match and is not started
REPORTS = os.path.join(HERE, "crash_reports")

# ---------------------------------------------------------------- Sentinel

# Watched categories: event log providers, IDs (None = all) and maximum level (1 critical, 2 error, 3 warning)
WATCH = {
    "gpu": {"label": "Graphics driver resets", "providers": ["nvlddmkm", "amdkmdag", "amdwddmg", "igfx", "igfxn", "Display"],
            "ids": None, "level": 3},
    "whea": {"label": "Hardware errors (WHEA)", "providers": ["Microsoft-Windows-WHEA-Logger"], "ids": None, "level": 3},
    "crash": {"label": "Unexpected shutdowns", "providers": ["Microsoft-Windows-Kernel-Power"], "ids": [41], "level": 3},
    "bsod": {"label": "Blue screens", "providers": ["Microsoft-Windows-WER-SystemErrorReporting"], "ids": [1001], "level": 3},
}


# Get-WinEvent instead of wevtutil: with redirected output, wevtutil mangles accented characters in messages.
_PS_EVENTS = r"""
$prov = @(__PROV__)
$ev = @(); $err = ''; $failures = @()
try { $ev = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; ProviderName = $prov; StartTime = (Get-Date).AddDays(-__DAYS__) } -MaxEvents __MAX__ -ErrorAction SilentlyContinue -ErrorVariable failures) } catch { $err = "$_" }
# Normal outcomes: no events, or graphics drivers not installed on this PC
$bad = @($failures | Where-Object { $_ -is [System.Management.Automation.ErrorRecord] -and $_.FullyQualifiedErrorId -notmatch '^(NoMatchingEventsFound|NoMatchingProvidersFound|LogsAndProvidersDontOverlap),' })
if (-not $err -and $bad.Count) { $err = "$($bad[0])" }
# Without read permission a filtered query also answers "no events": a plain read tells the two cases apart
if (-not $err -and -not $ev.Count) {
  try { $null = Get-WinEvent -LogName System -MaxEvents 1 -ErrorAction Stop } catch { if ($_.FullyQualifiedErrorId -notmatch '^NoMatchingEventsFound,') { $err = "$_" } }
}
$list = @($ev | ForEach-Object {
  $bc = ''
  if ($_.Id -eq 41) { try { $x = [xml]$_.ToXml(); $bc = ($x.Event.EventData.Data | Where-Object Name -eq 'BugcheckCode').'#text' } catch {} }
  [pscustomobject]@{ p = $_.ProviderName; i = $_.Id; l = [int]$_.Level; t = [DateTimeOffset]::new($_.TimeCreated).ToUnixTimeSeconds(); m = (($_.Message -replace '\s+', ' ') + '').Trim(); bc = "$bc" }
})
[pscustomobject]@{ error = $err; events = $list } | ConvertTo-Json -Compress -Depth 3
"""


def _query_events(days=7, max_events=2000):
    """Events of the watched providers. Raises if the log cannot be read: an empty list means there are none."""
    from context import _powershell  # same encoding and PSModulePath handling used for digital signatures
    providers = sorted({p for w in WATCH.values() for p in w["providers"]})
    script = _PS_EVENTS.replace("__PROV__", ", ".join(f"'{p}'" for p in providers)).replace("__DAYS__", str(int(days))).replace("__MAX__", str(int(max_events)))
    res = _powershell(script, timeout=180)
    if not isinstance(res, dict):
        raise RuntimeError("no answer from PowerShell")
    if res["error"]:
        raise RuntimeError(res["error"])
    return [{"provider": e["p"], "id": e["i"], "level": e["l"], "ts": e["t"], "msg": (e.get("m") or "")[:400],
             "data": {"BugcheckCode": e.get("bc") or ""}} for e in res["events"]]


def _category(ev):
    for key, w in WATCH.items():
        if ev["provider"] in w["providers"] and (w["ids"] is None or ev["id"] in w["ids"]) and 0 < ev["level"] <= w["level"]:
            if key == "gpu" and ev["provider"] == "Display" and ev["id"] != 4101:
                return None
            if key == "crash" and ev["data"].get("BugcheckCode", "0") not in ("0", ""):
                return "bsod"  # shutdown caused by a blue screen: counted in the BSOD category
            return key
    return None


class Sentinel:
    """Counts critical events since the last startup and over the last 7 days, refreshing every minute."""

    def __init__(self, interval=60):
        self.interval = interval
        self.lock = threading.Lock()
        self.state = {"ok": False, "updated": 0, "boot": psutil.boot_time(), "cats": {}, "recent": [], "error": ""}
        self.hist = {"days": 0, "updated": 0, "series": {}, "dates": []}
        self.listeners = []  # functions called with the list of new critical events (notifications)
        self._seen = None

    def refresh(self):
        boot = psutil.boot_time()
        try:
            events = _query_events()
        except Exception as e:  # event log unreadable: the last good counts stay, marked as not up to date
            with self.lock:
                self.state = {**self.state, "ok": False, "error": str(e) or type(e).__name__}
            return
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
            self.state = {"ok": True, "updated": time.time(), "boot": boot, "cats": cats, "recent": recent, "error": ""}
        # notifications: critical events that appeared since the previous read (not on the first read)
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
        """Critical events per day over the last `days` days (recalculated at most every 15 minutes)."""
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
            return {"ok": s["ok"], "error": s["error"], "updated": s["updated"], "since_boot": sum(c["boot"] for c in s["cats"].values()),
                    "week": sum(c["week"] for c in s["cats"].values()),
                    "cats": {k: c["boot"] for k, c in s["cats"].items()}}

    def full(self):
        with self.lock:
            return json.loads(json.dumps(self.state))


# ---------------------------------------------------------------- launch with administrator rights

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


def _quote(a):
    return '"' + a.replace('"', '\\"') + '"' if (" " in a or not a) else a


class ElevatedProcess:
    """Process launched through the UAC prompt; if the monitor is already running as administrator, it starts directly."""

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
        sei.nShow = 0  # hidden window: progress is shown in the dashboard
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


# ---------------------------------------------------------------- analysis and reports

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")  # plain folder name: no dots, so no ".."
FILES = {"REPORT.html": "text/html; charset=utf-8", "REPORT.txt": "text/plain; charset=utf-8"}


def _report_dir(rid):
    """Path of a report from its id (folder name), only inside crash_reports."""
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
        self.job = None  # state of the running analysis, or of the last one run in this session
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
            subprocess.Popen([EXPLORER, f"/select,{z}"])
        else:
            open_folder(d)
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
                return {"ok": False, "message": "An analysis is already running."}
            os.makedirs(REPORTS, exist_ok=True)
            if is_link(REPORTS):  # the analysis writes with administrator rights: never through a link
                return {"ok": False, "message": "The crash_reports folder is a link: replace it with a normal folder."}
            # random suffix: nobody can prepare a file or a link with this name in advance
            rid = f"{os.environ.get('COMPUTERNAME', 'PC')}-{datetime.now():%Y%m%d-%H%M%S}-{mode}-{secrets.token_hex(8)}"
            out = os.path.join(REPORTS, rid)
            status_file = os.path.join(REPORTS, f".status-{rid}.json")
            self.job = {"id": rid, "state": "starting", "mode": mode, "lang": lang, "days": days,
                        "started": time.time(), "step": 0, "total": 13 if mode == "full" else 8,
                        "text": "Waiting for Windows permission (UAC)…", "status_file": status_file, "message": ""}
        args = verified_script(SCRIPT, SCRIPT_BYTES, f"-Mode {ps_quote(mode)} -Lang {ps_quote(lang)} -Days {int(days)} -OutDir {ps_quote(out)}"
                               f" -Json -StatusFile {ps_quote(status_file)} -WinDbg {ps_quote(windbg)} -NoOpen")
        threading.Thread(target=self._run, args=(args,), daemon=True).start()
        return {"ok": True, "id": rid}

    def _run(self, args):
        try:
            proc = ElevatedProcess(POWERSHELL, args)
        except PermissionError as e:
            with self.lock:
                self.job.update(state="cancelled" if str(e) == "cancelled" else "error",
                                message="Permission denied: the analysis requires administrator rights."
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
                job.update(state="cancelled", message="Analysis stopped.")
            elif code == 87:
                job.update(state="error", message="crash_analyzer.ps1 has changed since the monitor was started: restart the monitor.")
            elif st.get("state") == "done" and _report_dir(job["id"]):
                job.update(state="done", step=job["total"], text=st.get("text", ""), message="")
            else:
                job.update(state="error", message=st.get("text") or f"The analysis ended with exit code {code}.")
            job["finished"] = time.time()
            try:
                os.remove(job["status_file"])
            except OSError:
                pass

    def cancel(self):
        with self.lock:
            if not self.proc or not self.job or self.job.get("state") != "running":
                return {"ok": False, "message": "No analysis is running."}
            self.job["state"] = "cancelling"
            self.proc.terminate()
        return {"ok": True, "message": "Stopping…"}


sentinel = Sentinel()
analyzer = Analyzer()


def start_background():
    threading.Thread(target=sentinel.loop, daemon=True).start()


if __name__ == "__main__":
    sentinel.refresh()
    print(json.dumps(sentinel.full(), indent=2, ensure_ascii=False)[:3000])
