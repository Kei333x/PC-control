"""Guided cleanup: size of the most common caches and temporary files, with a button to empty them.

Rule: only what recreates itself is deleted (caches, temp files, old dumps, error reports).
Personal files (for example Downloads) are only shown. Every cleanup goes into the Journal with the space freed.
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
from winsafe import CREATE_NO_WINDOW, WINDIR, as_user, is_admin, is_link, open_folder

PS_REMOVE_TREE = r"""
# Deletes by handle: each object is opened without following links, its real position is checked and that very object is
# deleted. Replacing a folder with a link in the meantime therefore has no effect. Links are removed, never their targets.
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;
public static class SafeTree {
  [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern SafeFileHandle CreateFileW(string path, uint access, uint share, IntPtr security, uint disposition, uint flags, IntPtr template);
  [DllImport("kernel32.dll", SetLastError = true)] static extern bool GetFileInformationByHandleEx(SafeFileHandle h, int cls, IntPtr buffer, uint size);
  [DllImport("kernel32.dll", SetLastError = true)] static extern bool SetFileInformationByHandle(SafeFileHandle h, int cls, byte[] buffer, uint size);
  [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern uint GetFinalPathNameByHandleW(SafeFileHandle h, StringBuilder path, uint size, uint flags);
  [DllImport("ntdll.dll")] static extern int RtlAdjustPrivilege(int privilege, bool enable, bool thread, out bool previous);
  const int Size = 65536;
  static SafeFileHandle Open(string path, uint access) { return CreateFileW(path, access, 7, IntPtr.Zero, 3, 0x02200000, IntPtr.Zero); } // BACKUP_SEMANTICS | OPEN_REPARSE_POINT
  static bool IsAt(SafeFileHandle h, string path) {
    StringBuilder real = new StringBuilder(33000);
    uint n = GetFinalPathNameByHandleW(h, real, 33000, 0);
    return n > 0 && n < 33000 && string.Equals(real.ToString(), path, StringComparison.OrdinalIgnoreCase);
  }
  static List<string> Names(string path) {
    List<string> names = new List<string>();
    IntPtr buffer = Marshal.AllocHGlobal(Size);
    try {
      using (SafeFileHandle h = Open(path, 0x100001)) {
        if (h.IsInvalid || !IsAt(h, path)) return names;
        for (int cls = 15; GetFileInformationByHandleEx(h, cls, buffer, Size); cls = 14) { // FileFullDirectoryRestartInfo, then FileFullDirectoryInfo
          for (int at = 0; ; ) {
            string name = Marshal.PtrToStringUni(new IntPtr(buffer.ToInt64() + at + 68), Marshal.ReadInt32(buffer, at + 60) / 2);
            if (name != "." && name != "..") names.Add(name);
            int next = Marshal.ReadInt32(buffer, at);
            if (next == 0) break;
            at += next;
          }
        }
      }
    } finally { Marshal.FreeHGlobal(buffer); }
    return names;
  }
  static bool Delete(string path) {
    using (SafeFileHandle h = Open(path, 0x110080)) { // DELETE | SYNCHRONIZE | FILE_READ_ATTRIBUTES
      if (h.IsInvalid || !IsAt(h, path)) return false;
      int attributes;
      if (!Attributes(h, out attributes)) return false;
      if ((attributes & 0x410) == 0x10) foreach (string name in Names(path)) Delete(path + "\\" + name);
      if (!IsAt(h, path)) return false;
      return SetFileInformationByHandle(h, 21, BitConverter.GetBytes(0x13), 4) || SetFileInformationByHandle(h, 4, new byte[] { 1 }, 1);
    }
  }
  static bool Attributes(SafeFileHandle h, out int attributes) {
    IntPtr buffer = Marshal.AllocHGlobal(8);
    try { bool ok = GetFileInformationByHandleEx(h, 9, buffer, 8); attributes = ok ? Marshal.ReadInt32(buffer) : 0; return ok; }
    finally { Marshal.FreeHGlobal(buffer); }
  }
  static string Long(string path) { return path.StartsWith(@"\\") ? path : @"\\?\" + path; }
  public static bool Remove(string path) { return Delete(Long(path)); }
  // True if the path is a link or goes through one
  public static bool IsLink(string path) {
    using (SafeFileHandle h = Open(Long(path), 0x80)) {
      int attributes;
      return !h.IsInvalid && (!IsAt(h, Long(path)) || (Attributes(h, out attributes) && (attributes & 0x400) != 0));
    }
  }
  // Administrators can then delete protected files without changing their owner and permissions
  public static void UsePrivileges() { bool b; RtlAdjustPrivilege(17, true, false, out b); RtlAdjustPrivilege(18, true, false, out b); }
}
'@
function Test-Link($p) { [SafeTree]::IsLink($p) }
function Remove-Tree($p) { [void][SafeTree]::Remove($p) }
"""
LOCAL = os.environ.get("LOCALAPPDATA", "")
ROAMING = os.environ.get("APPDATA", "")
PROGRAMDATA = os.environ.get("ProgramData", r"C:\ProgramData")
HOME = os.path.expanduser("~")


def _which(name):
    return shutil.which(name)


def _uv_caches():
    """The uv cache in use (UV_CACHE_DIR, if set) plus the default folder, which is left orphaned when the cache is moved."""
    out = []
    for d in (os.environ.get("UV_CACHE_DIR", ""), os.path.join(LOCAL, r"uv\cache")):
        if d and os.path.normcase(os.path.abspath(d)) not in [os.path.normcase(os.path.abspath(o)) for o in out]:
            out.append(d)
    return out


# Each entry: id, group, title, folders (for the size), cleanup method, programs to close first,
# administrator, recommended, note. Entries whose folder does not exist are not shown.
TARGETS = [
    {"id": "temp", "group": "Windows", "title": "User temporary files", "paths": [os.environ.get("TEMP", "")],
     "clean": "files", "age": 86400, "note": "Only files older than one day: those in use by open programs are left alone.", "rec": True},
    {"id": "wintemp", "group": "Windows", "title": "Windows temporary files", "paths": [os.path.join(WINDIR, "Temp")],
     "clean": "ps", "admin": True, "ps": "Get-ChildItem -LiteralPath \"$env:SystemRoot\\Temp\" -Force | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-1) } | ForEach-Object { Remove-Tree $_.FullName }",
     "note": "Only files older than one day.", "rec": True},
    {"id": "crashdumps", "group": "Windows", "title": "Program crash dumps", "paths": [os.path.join(LOCAL, "CrashDumps")],
     "clean": "files", "age": 0, "note": "Only developers need them, to understand a crash that already happened.", "rec": True},
    {"id": "wer", "group": "Windows", "title": "Windows error reports", "paths": [os.path.join(PROGRAMDATA, r"Microsoft\Windows\WER\ReportArchive"), os.path.join(PROGRAMDATA, r"Microsoft\Windows\WER\ReportQueue")],
     "clean": "ps", "admin": True, "ps": "foreach ($d in \"$env:ProgramData\\Microsoft\\Windows\\WER\\ReportArchive\", \"$env:ProgramData\\Microsoft\\Windows\\WER\\ReportQueue\") { if ((Test-Path -LiteralPath $d) -and -not (Test-Link $d)) { Get-ChildItem -LiteralPath $d -Force -ErrorAction SilentlyContinue | ForEach-Object { Remove-Tree $_.FullName } } }",
     "note": "Reports already sent to Microsoft or queued to be sent.", "rec": True},
    {"id": "minidump", "group": "Windows", "title": "Blue screen dumps", "paths": [os.path.join(WINDIR, "Minidump"), os.path.join(WINDIR, "MEMORY.DMP")],
     "clean": "ps", "admin": True, "ps": "Get-ChildItem -LiteralPath \"$env:SystemRoot\\Minidump\" -Filter *.dmp -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue; Remove-Item -LiteralPath \"$env:SystemRoot\\MEMORY.DMP\" -Force -ErrorAction SilentlyContinue",
     "note": "Crash Analyzer uses them to work out which driver causes the blue screens: delete them only after running an analysis.", "rec": False},
    {"id": "wudownload", "group": "Windows", "title": "Windows Update downloads already installed", "paths": [os.path.join(WINDIR, r"SoftwareDistribution\Download")],
     "clean": "ps", "admin": True, "ps": "Stop-Service wuauserv, bits -Force -ErrorAction SilentlyContinue; Get-ChildItem -LiteralPath \"$env:SystemRoot\\SoftwareDistribution\\Download\" -Force | ForEach-Object { Remove-Tree $_.FullName }; Start-Service wuauserv, bits -ErrorAction SilentlyContinue",
     "note": "Windows downloads them again if needed. Do not do this while an update is in progress.", "rec": False},
    {"id": "dism", "group": "Windows", "title": "Superseded Windows components (DISM)", "paths": [], "sizeless": True,
     "clean": "ps", "admin": True, "ps": "Dism.exe /Online /Cleanup-Image /StartComponentCleanup /Quiet | Out-Null",
     "note": "Removes the old versions of components that updates have replaced. Safe, but it can take 5-15 minutes; afterwards the updates already installed can no longer be uninstalled.", "rec": False},
    {"id": "recycle", "group": "Windows", "title": "Recycle Bin", "paths": [], "recycle": True, "clean": "recycle",
     "note": "Emptying the Recycle Bin permanently deletes the files.", "rec": False},
    {"id": "npm", "group": "Development", "title": "npm cache", "paths": [os.path.join(LOCAL, "npm-cache")], "clean": "cmd", "cmd": ["npm", "cache", "clean", "--force"],
     "tool": "npm", "note": "It fills up again the next time you install packages.", "rec": True},
    {"id": "pip", "group": "Development", "title": "pip cache", "paths": [os.path.join(LOCAL, r"pip\cache")], "clean": "cmd", "cmd": [sys.executable, "-m", "pip", "cache", "purge"],
     "note": "It fills up again the next time you install packages.", "rec": True},
    {"id": "uv", "group": "Development", "title": "uv cache", "paths": _uv_caches(), "clean": "cmd", "cmd": ["uv", "cache", "clean"], "tool": "uv",
     "env_path": "UV_CACHE_DIR", "env": {"UV_LOCK_TIMEOUT": "15"},
     "busy_hint": "The cache is in use by a program started with uv or uvx: close it and try again.",
     "note": "Does not touch the Python versions installed with uv. Includes the old default folder if the cache was moved.", "rec": True},
    {"id": "yarn", "group": "Development", "title": "Yarn cache", "paths": [os.path.join(LOCAL, r"Yarn\Cache")], "clean": "cmd", "cmd": ["yarn", "cache", "clean"], "tool": "yarn", "rec": True},
    {"id": "pnpm", "group": "Development", "title": "Unused pnpm packages", "paths": [os.path.join(LOCAL, r"pnpm\store")], "clean": "cmd", "cmd": ["pnpm", "store", "prune"], "tool": "pnpm", "rec": True},
    {"id": "nuget", "group": "Development", "title": "NuGet cache (.NET)", "paths": [os.path.join(HOME, r".nuget\packages"), os.path.join(LOCAL, r"NuGet\v3-cache")], "clean": "cmd", "cmd": ["dotnet", "nuget", "locals", "all", "--clear"], "tool": "dotnet",
     "note": ".NET projects download the packages again on the next build.", "rec": False},
    {"id": "docker", "group": "Development", "title": "Docker: unused images and build cache", "paths": [os.path.join(LOCAL, r"Docker\wsl\disk\docker_data.vhdx")], "clean": "docker", "tool": "docker", "nototal": True,
     "note": "Removes the images not used by any container, and the build cache. Volumes (project databases) are kept. Docker Desktop must be running.", "rec": False},
    {"id": "dockervhd", "group": "Development", "title": "Docker: compact the virtual disk", "paths": [os.path.join(LOCAL, r"Docker\wsl\disk\docker_data.vhdx")], "clean": "vhd", "admin": True, "nototal": True,
     "note": "After you remove images and cache, the file on disk does not shrink by itself: compacting gives the space back. Closes Docker Desktop and WSL.", "rec": False},
    {"id": "nvshader", "group": "Graphics and apps", "title": "NVIDIA shader cache", "paths": [os.path.join(LOCAL, r"NVIDIA\DXCache"), os.path.join(LOCAL, r"NVIDIA\GLCache")], "clean": "files", "age": 0,
     "note": "Games rebuild it: the first few minutes may stutter. Only useful if a game has graphics problems after a driver update.", "rec": False},
    {"id": "amdshader", "group": "Graphics and apps", "title": "AMD shader cache", "paths": [os.path.join(LOCAL, r"AMD\DxCache"), os.path.join(LOCAL, r"AMD\DxcCache"), os.path.join(LOCAL, r"AMD\GLCache"), os.path.join(LOCAL, r"AMD\VkCache")], "clean": "files", "age": 0,
     "note": "As with NVIDIA: games rebuild it.", "rec": False},
    {"id": "d3dshader", "group": "Graphics and apps", "title": "DirectX shader cache", "paths": [os.path.join(LOCAL, "D3DSCache")], "clean": "files", "age": 0, "note": "It rebuilds itself.", "rec": False},
    {"id": "spotify", "group": "Graphics and apps", "title": "Spotify cache", "paths": [os.path.join(LOCAL, r"Spotify\Data")], "clean": "files", "age": 0, "close": ["Spotify.exe"],
     "note": "Songs downloaded for offline listening have to be downloaded again.", "rec": False},
    {"id": "discord", "group": "Graphics and apps", "title": "Discord cache", "paths": [os.path.join(ROAMING, r"discord\Cache"), os.path.join(ROAMING, r"discord\Code Cache"), os.path.join(ROAMING, r"discord\GPUCache")], "clean": "files", "age": 0, "close": ["Discord.exe"], "rec": True},
    {"id": "downloads", "group": "Review only", "title": "Downloads folder", "paths": [os.path.join(HOME, "Downloads")], "clean": "open",
     "note": "It contains your own files: the monitor does not empty it. Open it and delete by hand what you do not need.", "rec": False},
]


NOT_ELEVATED = ("cmd", "docker")  # cleanups not done with administrator rights, see _clean_one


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
        # os.walk follows junctions (before Python 3.12): the pnpm store contains some pointing to projects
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
            admin = is_admin()
            for t in TARGETS:
                if t["id"] not in sizes:
                    continue
                blocked = admin and t["clean"] in NOT_ELEVATED
                out.append({"id": t["id"], "group": t["group"], "title": t["title"], "size": sizes[t["id"]], "admin": bool(t.get("admin")),
                            "note": "Not available while the monitor runs as administrator." if blocked else t.get("note", ""),
                            "recommended": t.get("rec", False) and not blocked, "close": t.get("close", []),
                            "open": t["clean"] == "open", "paths": [p for p in t["paths"] if p], "nototal": bool(t.get("nototal"))})
            return {"items": out, "updated": self.updated, "scanning": self.scanning, "busy": self.busy,
                    "total": sum(i["size"] or 0 for i in out if not i["open"] and not i["nototal"])}

    # ------------------------------------------------------------ cleanup

    def _clean_one(self, t):
        kind = t["clean"]
        if kind in NOT_ELEVATED and is_admin():
            raise RuntimeError("not available while the monitor runs as administrator: this tool is in a folder that any program "
                               "can change. Start the monitor normally and try again")
        if kind == "files":
            with as_user():
                cutoff = time.time() - t.get("age", 0)
                for p in t["paths"]:
                    if not p or not os.path.isdir(p) or is_link(p):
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
                            pass  # file in use: it stays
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
                    out = (r.stderr or r.stdout or f"exit code {r.returncode}").strip()
                    errors.append(t["busy_hint"] if t.get("busy_hint") and "lock" in out.lower() else out[:300])
            if errors:
                raise RuntimeError(" · ".join(dict.fromkeys(errors)))
            return ""
        if kind == "docker":
            docker = _which("docker")
            info = subprocess.run([docker, "info"], capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW)
            if info.returncode != 0:
                return "Docker is not running: start Docker Desktop and try again."
            for args in (["image", "prune", "-a", "-f"], ["builder", "prune", "-a", "-f"]):
                subprocess.run([docker] + args, capture_output=True, timeout=1800, creationflags=CREATE_NO_WINDOW)
            return "To reclaim the disk space, use “Docker: compact the virtual disk” afterwards."
        if kind == "recycle":
            ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x1 | 0x2 | 0x4)  # no confirmation, no progress, no sound
            return ""
        if kind in ("ps", "vhd"):
            raise RuntimeError("must be run as a group")
        return ""

    def clean(self, ids):
        chosen = [t for t in TARGETS if t["id"] in ids and t["clean"] != "open"]
        busy = [n for t in chosen for n in _running(t.get("close", []))]
        if busy:
            return {"ok": False, "msg": "Close first: " + ", ".join(sorted(set(busy)))}
        with self.lock:
            if self.busy:
                return {"ok": False, "msg": "A cleanup is already running."}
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
                body = [PS_REMOVE_TREE]
                for i, t in enumerate(ps_items):
                    code = t["ps"] if t["clean"] == "ps" else _VHD_PS
                    body.append(f"try {{ {code}; $Results['t{i}'] = 'ok' }} catch {{ $Results['t{i}'] = \"$_\" }}")
                try:
                    res = runner.run("\n".join(body), {"vhd": os.path.join(LOCAL, r"Docker\wsl\disk\docker_data.vhdx")},
                                     admin=any(t.get("admin") for t in ps_items), timeout=3600)
                    for i, t in enumerate(ps_items):
                        v = res.get(f"t{i}", "no result")
                        results[t["id"]] = (v == "ok", "" if v == "ok" else v)
                except runner.RunError as e:
                    msg = "Permission denied: administrator rights are required." if str(e) == "cancelled" else str(e)
                    for t in ps_items:
                        results[t["id"]] = (False, msg)
            self.scan()
            out, freed_total = [], 0
            for t in chosen:
                ok, msg = results.get(t["id"], (False, "?"))
                freed = max(0, before[t["id"]] - (self.sizes.get(t["id"]) or 0))
                freed_total += freed
                journal.add("cleanup", f"Cleanup: {t['title']}", f"Freed {freed / 2**20:.0f} MB" + (f" · {msg}" if msg else ""),
                            before=before[t["id"]], after=self.sizes.get(t["id"]), ok=ok, message=msg)
                out.append({"id": t["id"], "title": t["title"], "ok": ok, "msg": msg, "freed": freed})
            return {"ok": all(o["ok"] for o in out), "results": out, "freed": freed_total}
        finally:
            with self.lock:
                self.busy = None

    def open_folder(self, tid):
        t = next((t for t in TARGETS if t["id"] == tid), None)
        if t and t["paths"] and os.path.isdir(t["paths"][0]):
            open_folder(t["paths"][0])
            return True
        return False


# Compacting the Docker virtual disk: closes Docker Desktop and WSL, then Optimize-VHD (Hyper-V) or diskpart
_VHD_PS = r"""
Get-Process 'Docker Desktop', 'com.docker.backend', 'com.docker.build' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep 3; wsl.exe --shutdown; Start-Sleep 5
$v = $In.vhd
if (Get-Command Optimize-VHD -ErrorAction SilentlyContinue) { Optimize-VHD -Path $v -Mode Full }
else { "select vdisk file=`"$v`"`nattach vdisk readonly`ncompact vdisk`ndetach vdisk" | diskpart.exe | Out-Null }
"""

cleaner = Cleaner()

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    t = time.time()
    cleaner.scan()
    st = cleaner.state()
    print(f"{time.time() - t:.1f} s · total {st['total'] / 2**30:.1f} GB")
    for i in st["items"]:
        print(f"  {i['group']:20} {i['title']:48} {('%.2f GB' % (i['size'] / 2**30)) if i['size'] is not None else '—':>10}  {'admin' if i['admin'] else ''}")
