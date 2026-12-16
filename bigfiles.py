"""Largest files on disk (Cleanup tab): on-demand search for files above a threshold on all fixed drives,
split by category, plus the "left unused" group (old temp files, interrupted downloads, leftover folders
from installations and updates, old dumps) that can be deleted from the dashboard.

Rules:
- the search is read-only and only runs on request (a full disk scan is expensive);
- only what is in the "left unused" group of the last search is deleted, chosen and confirmed by the user,
  to the Recycle Bin when possible; files in all the other categories are only shown (File Explorer);
- before deleting a file, the code checks that no program has it open; every deletion goes into the Journal.
"""
import ctypes
import heapq
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import winreg
from ctypes import wintypes

import psutil

import cleanup
import journal
import runner
from winsafe import EXPLORER, WINDIR, is_admin

GB = 2 ** 30
DEFAULT_MIN = GB          # default threshold
MIN_THRESHOLD = 100 * 2 ** 20
TOP_N = 150               # files kept per category (the largest)
MAX_ORPHANS = 300
TEMP_AGE = 3 * 86400      # temp files: older than three days
PARTIAL_AGE = 86400       # interrupted downloads: older than one day
TMP_AGE = 7 * 86400       # generic .tmp files: older than one week
DUMP_AGE = 30 * 86400     # crash dumps: older than one month

PROGRAMDATA = os.environ.get("ProgramData", r"C:\ProgramData")
LOCAL = os.environ.get("LOCALAPPDATA", "")
TEMP = os.environ.get("TEMP", "")

FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
# Skipped folders: Recycle Bin and snapshots (handled elsewhere), WinSxS (hard links, tens of thousands of small
# files), node_modules (hundreds of thousands of small files, never above the threshold)
SKIP_DIRS = {"$recycle.bin", "system volume information", "winsxs", "node_modules"}

# ------------------------------------------------------------------ categories

CATEGORIES = [
    ("video", "Video and audio", "Personal files: the monitor only shows them. If you no longer need them, delete them by hand or move them to another drive."),
    ("games", "Games", "Managed by game launchers (Steam, Epic, GOG, Xbox, Riot…): to free up space, uninstall the game from the launcher instead of deleting the files."),
    ("vm", "Disk images and virtual machines", "ISO files and virtual disks of VMs, WSL and Docker. WSL and Docker disks are not deleted: they are compacted (see “Docker: compact the virtual disk”)."),
    ("archives", "Archives and installers", "ZIP, 7z, RAR and setup programs: once the program is installed or the contents extracted, you usually no longer need them. It is up to you."),
    ("dev", "Development and AI models", "Models (safetensors, gguf…), git repositories, databases, package caches: deleting them can break a project; they can usually be downloaded or regenerated."),
    ("apps", "Installed programs", "Program files in Program Files and similar folders: remove them from Settings → Apps, not by deleting the files."),
    ("backup", "Backups", "System backups, recovery images, phone backups: before deleting one, make sure you have a more recent one."),
    ("dumps", "Dumps and logs", "Crash dumps and log files: only useful to analyze a problem that already happened."),
    ("system", "System files", "Managed by Windows: do not delete them by hand. The note explains how to reduce them."),
    ("other", "Other", "Files the monitor cannot classify: check them in File Explorer."),
]
CAT_TITLE = {c[0]: c[1] for c in CATEGORIES}

EXT = {
    "video": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts", ".m2ts", ".mts", ".mpg", ".mpeg", ".vob", ".3gp",
              ".flac", ".wav", ".mp3", ".m4a", ".aiff", ".ogg", ".opus", ".ape", ".dsf"},
    "vm": {".iso", ".img", ".vhd", ".vhdx", ".avhdx", ".vmdk", ".vdi", ".qcow2", ".ova", ".hdd", ".vmem", ".vmsn", ".vmss"},
    "archives": {".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".cab", ".msi", ".msix", ".msixbundle", ".appx", ".appxbundle", ".exe", ".dmg", ".pkg"},
    "dev": {".safetensors", ".gguf", ".ckpt", ".pt", ".pth", ".onnx", ".h5", ".npy", ".npz", ".parquet", ".pack", ".db", ".sqlite", ".sqlite3",
            ".mdf", ".ldf", ".ndf", ".ibd", ".whl", ".nupkg", ".bin"},
    "backup": {".bak", ".bkf", ".wim", ".esd", ".swm", ".tib", ".tibx", ".vbk", ".vib", ".vbm", ".mrimg", ".mrbak", ".gho", ".ghs", ".pbd", ".ab", ".qbb", ".old"},
    "dumps": {".dmp", ".hdmp", ".mdmp", ".etl", ".log", ".evtx", ".trace", ".nettrace", ".diagsession"},
    "games": {".pak", ".ucas", ".utoc", ".vpk", ".bsa", ".ba2", ".forge", ".big", ".wad", ".pck", ".rpf", ".cas", ".toc"},
}
EXT2CAT = {e: c for c, exts in EXT.items() for e in exts}
PARTIAL_EXT = {".crdownload", ".part", ".partial", ".download", ".opdownload", ".!ut", ".!qb", ".bc!", ".dctmp", ".aria2"}
DUMP_EXT = {".dmp", ".hdmp", ".mdmp"}

_GAMES = re.compile(r"\\steamapps\\|\\steamlibrary\\|\\epic games\\|\\gog galaxy\\games\\|\\gog games\\|\\xboxgames\\|\\riot games\\|\\battle\.net\\|"
                    r"\\ubisoft game launcher\\games\\|\\ea games\\|\\origin games\\|\\rockstar games\\|\\games\\")
_APPS = re.compile(r"^[a-z]:\\program files( \(x86\))?\\|\\appdata\\local\\programs\\|\\windowsapps\\|\\appdata\\local\\[^\\]+\\app-\d")
_BACKUP = re.compile(r"\\mobilesync\\backup\\|\\smart switch\\|\\hisuite\\|\\file history\\|\\windowsimagebackup\\|\\backups?\\")
_DEV = re.compile(r"\\\.git\\|\\\.cache\\|\\huggingface\\|\\\.ollama\\|\\ollama\\models\\|\\\.conda\\|\\anaconda3\\|\\miniconda3\\|\\\.venv\\|\\venv\\|"
                  r"\\site-packages\\|\\\.nuget\\|\\\.cargo\\|\\\.rustup\\|\\\.gradle\\|\\\.m2\\|\\docker\\|\\postgresql\\|\\mysql\\|\\mongodb\\|"
                  r"\\\.lmstudio\\|\\lm studio\\|\\models\\|\\comfyui\\|\\stable-diffusion|\\jetbrains\\|\\\.android\\")
_TEMP = re.compile(r"\\users\\[^\\]+\\appdata\\local\\temp\\|\\windows\\temp\\|^[a-z]:\\te?mp\\")
_LOGS = re.compile(r"\\logs?\\|\\crashdumps\\|\\minidump\\")

# System files with a dedicated explanation (lowercase name)
SYSTEM_FILES = {
    "pagefile.sys": "Paging file (Windows virtual memory): do not delete it. Its size is set in System → Advanced system settings → Performance; the PC check-up verifies that it exists.",
    "hiberfil.sys": "Hibernation file, also used by Fast Startup. To remove it, turn hibernation off from an administrator prompt with “powercfg /h off” (reversible with “powercfg /h on”); Fast Startup goes away too.",
    "swapfile.sys": "Swap file for Microsoft Store apps: it is managed together with the paging file, so do not delete it by hand.",
    "memory.dmp": "Full dump of the last blue screen: Crash Analyzer analyzes it. Delete it from the “Blue screen dumps” item above.",
}

# Leftover folders from installations and updates: name in the root of each fixed drive (or full path),
# title, explanation, deletable. They are measured in full and shown as a single item.
LEFTOVER_DIRS = [
    ("Windows.old", "Previous Windows installation", "Kept after a version upgrade so you can go back; Windows deletes it by itself after 10 days. If the PC works well, you can delete it.", True, ""),
    ("$WINDOWS.~BT", "Windows update working files ($WINDOWS.~BT)", "Working folder for installing a new version: if no update is in progress, it is a leftover.", True, ""),
    ("$Windows.~WS", "Windows setup files ($Windows.~WS)", "Leftover from the Windows upgrade or media creation tool.", True, ""),
    ("ESD", "Windows installation image (ESD)", "Image downloaded for a version upgrade: after the installation it is no longer needed.", True, ""),
    ("NVIDIA", "Extracted NVIDIA driver packages", "The driver installer extracts its files here and does not delete them: after the installation they are not needed.", True, ""),
    ("AMD", "Extracted AMD driver packages", "The driver installer extracts its files here and does not delete them: after the installation they are not needed.", True, ""),
    ("Intel", "Extracted Intel driver packages", "Usually these are extracted driver installers, but some Intel utilities keep their own files here: check the contents before deleting it.", True, "check first"),
    (os.path.join(PROGRAMDATA, "Package Cache"), "Package Cache (ProgramData)", "Used by Visual Studio, .NET and other installers to repair or uninstall programs: deleting it breaks uninstalls. It is only shown.", False, "do not delete"),
]

# Paths already covered by Guided cleanup items: the files in them point to that item and do not belong in the "left unused" group
_COVERED = [(p.lower().rstrip("\\") + "\\", t["id"], t["title"]) for t in cleanup.TARGETS if t["clean"] != "open" for p in t["paths"] if p]

# ------------------------------------------------------------------ Windows API

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.GetVolumeNameForVolumeMountPointW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
_INVALID_HANDLE = wintypes.HANDLE(-1).value


def probe(path):
    """Tries to open the file exclusively with the right to delete it. Returns (in_use, denied):
    in_use is True if a program has it open, False if it is free, None if it cannot be checked;
    denied is True if permissions are missing (administrator needed)."""
    h = _k32.CreateFileW(path, 0x00010000, 0, None, 3, 0x80, None)  # DELETE, no sharing, OPEN_EXISTING
    if h == _INVALID_HANDLE:
        err = ctypes.get_last_error()
        return (True if err in (32, 33) else None), err == 5  # ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION, ERROR_ACCESS_DENIED
    _k32.CloseHandle(h)
    return False, False


def in_use(path):
    return probe(path)[0]


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", wintypes.LPCWSTR)]


def recycle(path):
    """Moves a file or folder to the Recycle Bin (no dialogs). If it is too large for the Windows Recycle Bin, it is deleted
    permanently: the function returns (ok, in_recycle_bin)."""
    before = cleanup._recycle_size() or 0
    op = _SHFILEOPSTRUCTW()
    op.wFunc = 3  # FO_DELETE
    op.pFrom = path + "\0"  # list terminated by a double NUL (ctypes adds the second one)
    op.fFlags = 0x40 | 0x4 | 0x10 | 0x200 | 0x400  # FOF_ALLOWUNDO | FOF_SILENT | FOF_NOCONFIRMATION | FOF_NOCONFIRMMKDIR | FOF_NOERRORUI
    r = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    ok = r == 0 and not op.fAnyOperationsAborted and not os.path.lexists(path)
    after = cleanup._recycle_size() or 0
    return ok, ok and after > before


def bin_limit(root):
    """Maximum Recycle Bin size for the drive (bytes), 0 if the Recycle Bin is turned off, None if unknown."""
    try:
        buf = ctypes.create_unicode_buffer(64)
        if not _k32.GetVolumeNameForVolumeMountPointW(root, buf, 64):
            return None
        m = re.search(r"\{[0-9a-f-]+\}", buf.value, re.I)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume" + "\\" + m.group(0)) as k:
            try:
                if winreg.QueryValueEx(k, "NukeOnDelete")[0]:
                    return 0
            except OSError:
                pass
            return int(winreg.QueryValueEx(k, "MaxCapacity")[0]) * 2 ** 20
    except (OSError, AttributeError):
        return None


def fixed_drives():
    out = []
    for p in psutil.disk_partitions(all=False):
        o = p.opts.split(",")
        if "fixed" in o and "cdrom" not in o and "removable" not in o and "remote" not in o and p.fstype:
            out.append(p.mountpoint)
    return out


# ------------------------------------------------------------------ classification

def classify(path, name, size, mtime, now):
    """Returns (category, note, cleanup item id, leftover reason). The reason is empty if the file is not a leftover."""
    low = path.lower()
    lname = name.lower()
    ext = os.path.splitext(lname)[1]
    age = now - mtime
    days = int(age // 86400)
    covered = next(((cid, title) for p, cid, title in _COVERED if low.startswith(p)), None)
    if lname in SYSTEM_FILES:
        return ("dumps" if lname == "memory.dmp" else "system"), SYSTEM_FILES[lname], (covered[0] if covered else ""), ""
    # leftovers: old temp files, interrupted downloads, .tmp files and old dumps
    if _TEMP.search(low):
        if age > TEMP_AGE:
            note = f"The “{covered[1]}” item also deletes it." if covered else ""
            return "dumps" if ext in DUMP_EXT else "other", note, (covered[0] if covered else ""), f"Temporary file from {days} days ago."
    elif ext in PARTIAL_EXT:
        if age > PARTIAL_AGE:
            return "archives", "", "", f"Interrupted download from {days} days ago: the browser or program would only resume it from the start."
    elif ext == ".tmp":
        if age > TMP_AGE:
            return "other", "", "", f".tmp file from {days} days ago that no program has touched since."
    elif ext in DUMP_EXT and not covered and age > DUMP_AGE:
        return "dumps", "", "", f"Crash dump from {days} days ago: only useful to analyze that crash."
    # categories
    note = ""
    if covered:
        note = f"Handled by the “{covered[1]}” item above."
    if ext in EXT["vm"]:
        if lname == "ext4.vhdx":
            note = "Virtual disk of a WSL distribution: compact it (Optimize-VHD or diskpart) after freeing space inside Linux; do not delete it."
        elif lname == "docker_data.vhdx":
            note = "Docker Desktop virtual disk: use “Docker: compact the virtual disk” above."
        return "vm", note, (covered[0] if covered else ""), ""
    cid = covered[0] if covered else ""
    if _LOGS.search(low) or ext in EXT["dumps"]:
        if "\\program files" in low or _APPS.search(low):
            note = note or "Log of an installed program: you can usually clear it from the program's settings, or delete it while the program is closed."
        return "dumps", note, cid, ""
    if _GAMES.search(low):
        return "games", note, cid, ""
    if _APPS.search(low):
        return "apps", note, cid, ""
    if _BACKUP.search(low):
        return "backup", note, cid, ""
    if _DEV.search(low):
        return "dev", note, cid, ""
    if ext in EXT2CAT:
        cat = EXT2CAT[ext]
        if cat == "archives" and low.startswith(WINDIR.lower() + "\\"):  # not reached for dumps/logs, already classified above
            cat = "system"
            if "\\installer\\" in low:
                note = "Windows Installer cache: used to repair and uninstall programs; do not delete it by hand."
        return cat, note, cid, ""
    if low.startswith(WINDIR.lower() + "\\") or "\\programdata\\microsoft\\" in low or "\\$winreagent\\" in low or "\\recovery\\" in low:
        return "system", note, cid, ""
    return "other", note, cid, ""


# ------------------------------------------------------------------ scanning

class _Cancelled(Exception):
    pass


class BigFiles:
    def __init__(self):
        self.lock = threading.Lock()
        self.scanning = False
        self.cancel_ev = threading.Event()
        self.busy = False
        self.updated = 0
        self.partial = False
        self.threshold = DEFAULT_MIN
        self.duration = 0
        self.drives = []
        self.cats = {}        # id -> {"count", "total", "items": [...]}
        self.orphans = []     # deletable items (files or folders)
        self.known = {}       # lowercase path -> item (all categories + leftovers): used to validate requests
        self.progress = {"files": 0, "dirs": 0, "dir": "", "started": 0, "found": 0}
        self.error = ""

    # ---------------------------------------------------------- state

    def state(self):
        with self.lock:
            p = dict(self.progress)
            p["elapsed"] = (time.time() - p["started"]) if self.scanning and p["started"] else self.duration
            cats = [{"id": cid, "title": title, "note": note, "count": self.cats[cid]["count"], "total": self.cats[cid]["total"],
                     "items": self.cats[cid]["items"]} for cid, title, note in CATEGORIES if cid in self.cats]
            cats.sort(key=lambda c: -c["total"])
            return {"scanning": self.scanning, "busy": self.busy, "updated": self.updated, "partial": self.partial, "threshold": self.threshold,
                    "drives": self.drives, "progress": p, "error": self.error, "categories": cats, "orphans": list(self.orphans),
                    "total": sum(c["total"] for c in cats) + sum(o["size"] for o in self.orphans)}

    def scan_async(self, threshold=DEFAULT_MIN):
        with self.lock:
            if self.scanning or self.busy:
                return {"ok": False, "msg": "A search or a deletion is already running."}
            self.scanning = True
            self.cancel_ev.clear()
            self.threshold = max(MIN_THRESHOLD, int(threshold))
            self.error = ""
            self.progress = {"files": 0, "dirs": 0, "dir": "", "started": time.time(), "found": 0}
        threading.Thread(target=self._scan, daemon=True).start()
        return {"ok": True}

    def cancel(self):
        with self.lock:
            if not self.scanning:
                return False
            self.cancel_ev.set()
            return True

    # ---------------------------------------------------------- scanning

    def _scan(self):
        try:
            self._scan_inner()
        except Exception as e:  # unexpected error: the search must not stay "running" forever
            with self.lock:
                self.error = str(e)
                self.scanning = False

    def _scan_inner(self):
        t0 = time.time()
        now = t0
        threshold = self.threshold
        drives = fixed_drives()
        heaps = {cid: [] for cid, _, _ in CATEGORIES}
        totals = {cid: [0, 0] for cid, _, _ in CATEGORIES}  # count, bytes
        orphans = []
        leftovers = {}  # lowercase path -> leftover folder item
        # only on the system drive: on another drive an "Intel" or "ESD" folder may belong to the user
        sysdrive = os.environ.get("SystemDrive", "C:") + "\\"
        if any(d.lower() == sysdrive.lower() for d in drives):
            for name, title, note, deletable, warn in LEFTOVER_DIRS:
                path = name if os.path.isabs(name) else os.path.join(sysdrive, name)
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                if os.path.isdir(path) and not (st.st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT):
                    mtime = st.st_mtime
                    leftovers[path.lower()] = {"path": path, "name": title, "size": 0, "mtime": mtime, "is_dir": True, "reason": note, "note": "",
                                               "deletable": deletable, "admin": True, "in_use": None, "bin_ok": False, "warn": warn, "cat": "", "cleanup": ""}
        counter = 0
        files = dirs = 0
        try:
            for d in drives:
                stack = [(d, None)]
                while stack:
                    cur, ctx = stack.pop()
                    if self.cancel_ev.is_set():
                        raise _Cancelled
                    dirs += 1
                    if dirs % 64 == 0:
                        self.progress["dir"], self.progress["files"], self.progress["dirs"] = cur, files, dirs
                    try:
                        it = os.scandir(cur)
                    except OSError:
                        continue
                    with it:
                        while True:
                            try:
                                e = next(it)
                            except StopIteration:
                                break
                            except OSError:
                                continue
                            try:
                                st = e.stat(follow_symlinks=False)  # on Windows: data already read with the listing, no extra call
                                is_dir = e.is_dir(follow_symlinks=False)
                            except OSError:
                                continue
                            attrs = st.st_file_attributes
                            if is_dir:
                                if attrs & FILE_ATTRIBUTE_REPARSE_POINT:  # junction, symbolic link, OneDrive: never followed
                                    continue
                                # inside a leftover folder (for example Windows.old) everything is measured, WinSxS included
                                if ctx is None and e.name.lower() in SKIP_DIRS:
                                    continue
                                stack.append((e.path, ctx if ctx is not None else leftovers.get(e.path.lower())))
                                continue
                            files += 1
                            if attrs & (FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS):
                                continue  # cloud only: takes no space
                            size = st.st_size
                            if ctx is not None:
                                ctx["size"] += size
                                continue
                            if size < threshold:
                                continue
                            cat, note, cid, reason = classify(e.path, e.name, size, st.st_mtime, now)
                            counter += 1
                            item = {"path": e.path, "name": e.name, "size": size, "mtime": st.st_mtime, "is_dir": False, "note": note, "cleanup": cid, "cat": cat}
                            if reason:
                                item.update({"reason": reason, "deletable": True, "warn": ""})
                                heapq.heappush(orphans, (size, counter, item))
                                if len(orphans) > MAX_ORPHANS:
                                    heapq.heappop(orphans)
                            else:
                                totals[cat][0] += 1
                                totals[cat][1] += size
                                heapq.heappush(heaps[cat], (size, counter, item))
                                if len(heaps[cat]) > TOP_N:
                                    heapq.heappop(heaps[cat])
                            self.progress["found"] = counter
            partial = False
        except _Cancelled:
            partial = True
        # leftover folders above the threshold, then check "in use" and permissions for the leftovers
        orph = [o for _, _, o in orphans] + [v for v in leftovers.values() if v["size"] >= threshold]
        limits = {}
        me = re.escape(os.path.basename(os.path.expanduser("~")).lower())
        protected = re.compile(r"^[a-z]:\\windows\\|^[a-z]:\\users\\(?!%s\\)" % me)  # Windows folder or another user's folder
        for o in orph:
            if o["is_dir"]:
                continue
            o["in_use"], denied = probe(o["path"])
            o["admin"] = denied or bool(protected.match(o["path"].lower()))
            root = os.path.splitdrive(o["path"])[0] + "\\"
            if root not in limits:
                limits[root] = bin_limit(root)
            lim = limits[root]
            o["bin_ok"] = not o["admin"] and (lim is None or o["size"] <= lim)
        orph.sort(key=lambda o: -o["size"])
        cats = {}
        known = {}
        for cid in heaps:
            items = sorted((it for _, _, it in heaps[cid]), key=lambda i: -i["size"])
            cats[cid] = {"count": totals[cid][0], "total": totals[cid][1], "items": items}
            for it in items:
                known[it["path"].lower()] = it
        for o in orph:
            known[o["path"].lower()] = o
        with self.lock:
            self.cats, self.orphans, self.known = cats, orph, known
            self.drives = drives
            self.partial = partial
            self.duration = time.time() - t0
            self.updated = time.time()
            self.progress.update({"files": files, "dirs": dirs, "dir": "", "found": counter})
            self.scanning = False

    # ---------------------------------------------------------- actions

    def reveal(self, path):
        """Shows the file in File Explorer (only paths from the last search)."""
        with self.lock:
            item = self.known.get(str(path).lower())
        if not item or not os.path.lexists(item["path"]):
            return False
        subprocess.Popen(f'"{EXPLORER}" /select,"{item["path"]}"', creationflags=cleanup.CREATE_NO_WINDOW)
        return True

    def _delete_local(self, o, permanent):
        path = o["path"]
        if not os.path.lexists(path):
            return True, "no longer existed"
        if is_admin():
            return False, "not available while the monitor runs as administrator: start it normally and try again"
        if not o["is_dir"] and in_use(path):
            return False, "the file is in use by a program: close it and try again"
        if not permanent and o.get("bin_ok"):
            ok, in_bin = recycle(path)
            if ok:
                return True, "moved to the Recycle Bin" if in_bin else "deleted permanently (the Recycle Bin did not accept it: too large or turned off on that drive)"
            # never fall back to permanent deletion on our own: the user chose the Recycle Bin
            return False, "could not move it to the Recycle Bin: try again and choose “Delete permanently”"
        try:
            if o["is_dir"]:
                shutil.rmtree(path)
            else:
                os.remove(path)
            return True, "deleted permanently"
        except OSError as e:
            return False, str(e.strerror or e)

    def delete(self, paths, permanent=False):
        """Deletes the chosen items, only if they are among the "left unused" items of the last search."""
        with self.lock:
            if self.busy or self.scanning:
                return {"ok": False, "msg": "A search or a deletion is already running."}
            wanted = {str(p).lower() for p in paths}
            chosen = [o for o in self.orphans if o["path"].lower() in wanted and o.get("deletable")]
            if not chosen:
                return {"ok": False, "msg": "None of the chosen items can be deleted: run the search again."}
            self.busy = True
        try:
            results = {}
            local = [o for o in chosen if not o["admin"]]
            elevated = [o for o in chosen if o["admin"]]
            for o in local:
                results[o["path"]] = self._delete_local(o, permanent)
            if elevated:
                try:
                    res = runner.run(_ADMIN_DELETE_PS, {"paths": [o["path"] for o in elevated]}, admin=True, timeout=3600)
                    for i, o in enumerate(elevated):
                        v = res.get(f"p{i}", "no result")
                        results[o["path"]] = (v == "ok", "deleted permanently" if v == "ok" else v)
                except runner.RunError as e:
                    msg = "Permission denied: administrator rights are required." if str(e) == "cancelled" else str(e)
                    for o in elevated:
                        results[o["path"]] = (False, msg)
            out, freed_total = [], 0
            for o in chosen:
                ok, msg = results[o["path"]]
                after = cleanup._size(o["path"]) if os.path.lexists(o["path"]) else 0
                freed = max(0, o["size"] - (after or 0))
                freed_total += freed
                journal.add("cleanup", f"Cleanup: {o['name']}", f"Freed {freed / 2**20:.0f} MB · {msg} · {o['path']}",
                            before=o["size"], after=after, ok=ok, message=msg)
                out.append({"path": o["path"], "name": o["name"], "ok": ok, "msg": msg, "freed": freed})
            with self.lock:
                gone = {o["path"].lower() for o in chosen if not os.path.lexists(o["path"])}
                self.orphans = [o for o in self.orphans if o["path"].lower() not in gone]
                for o in chosen:
                    if o["path"].lower() in gone:
                        self.known.pop(o["path"].lower(), None)
                    elif not o["is_dir"]:
                        o["in_use"] = in_use(o["path"])
            return {"ok": all(r["ok"] for r in out), "results": out, "freed": freed_total}
        finally:
            with self.lock:
                self.busy = False


# Deletion with administrator rights: protected folders (Windows.old and similar) first change owner to
# the administrators (takeown accepts the answer letter in the Windows language: Y or S).
_ADMIN_DELETE_PS = cleanup.PS_REMOVE_TREE + r"""
function Take($p) {
  $ErrorActionPreference = 'Continue'  # warnings on single files must not stop the rest
  & takeown.exe /F $p /R /SKIPSL /A /D Y 2>&1 | Out-Null
  if ($LASTEXITCODE -ne 0) { & takeown.exe /F $p /R /SKIPSL /A /D S 2>&1 | Out-Null }
  & icacls.exe $p /grant '*S-1-5-32-544:(OI)(CI)F' /T /L /C /Q 2>&1 | Out-Null
}
$i = 0
foreach ($p in @($In.paths)) {
  $k = "p$i"; $i++
  try {
    if (-not (Test-Path -LiteralPath $p)) { $Results[$k] = 'ok'; continue }
    if ((Test-Link $p) -or (Test-LinkAbove $p)) { throw 'not deleted: the path goes through a link' }
    if ((Get-Item -LiteralPath $p -Force).PSIsContainer) {
      Remove-Tree $p  # also removes the links inside, so that taking ownership cannot follow them
      if (Test-Path -LiteralPath $p) { Take $p; Remove-Tree $p }
    } else { Remove-Item -LiteralPath $p -Force -ErrorAction Stop }
    $Results[$k] = if (Test-Path -LiteralPath $p) { 'some files could not be deleted (in use or protected)' } else { 'ok' }
  } catch { $Results[$k] = "$_" }
}
"""

scanner = BigFiles()

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    thr = int(float(sys.argv[1]) * GB) if len(sys.argv) > 1 else DEFAULT_MIN
    scanner.scan_async(thr)
    while scanner.scanning:
        time.sleep(2)
        p = scanner.progress
        print(f"  {p['files']:>9,} files  {p['dirs']:>8,} folders  {time.time() - p['started']:5.0f} s  {p['dir'][:70]}", end="\r")
    st = scanner.state()
    print(f"\n{st['progress']['elapsed']:.1f} s · drives {', '.join(st['drives'])} · {st['progress']['files']:,} files examined · "
          f"above {thr / GB:g} GB: {st['total'] / GB:.1f} GB")
    print(f"\nLeft unused: {len(st['orphans'])}")
    for o in st["orphans"]:
        print(f"  {o['size'] / GB:6.2f} GB  {'[folder] ' if o['is_dir'] else ''}{o['path']}  {'UAC' if o['admin'] else ''}{'in use' if o['in_use'] else ''}{'  ' + o['warn'] if o['warn'] else ''}")
        print(f"            {o['reason']}")
    for c in st["categories"]:
        if not c["count"]:
            continue
        print(f"\n{c['title']}: {c['count']} files · {c['total'] / GB:.1f} GB")
        for it in c["items"][:8]:
            print(f"  {it['size'] / GB:6.2f} GB  {it['path']}" + (f"  → {it['note']}" if it["note"] else ""))
