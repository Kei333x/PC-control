"""File più grandi sul disco (scheda Pulizia): ricerca su richiesta dei file sopra una soglia su tutti i dischi fissi,
divisi per categoria, più il gruppo «rimasti senza uso» (temporanei vecchi, download interrotti, cartelle residue
di installazioni e aggiornamenti, dump vecchi) che si può eliminare dalla dashboard.

Regole:
- la ricerca è in sola lettura e parte solo su richiesta (una scansione completa dei dischi costa);
- si elimina solo ciò che sta nel gruppo «rimasti senza uso» dell'ultima ricerca, scelto e confermato dall'utente,
  nel cestino quando possibile; i file di tutte le altre categorie si mostrano soltanto (Esplora file);
- prima di eliminare un file si verifica che nessun programma lo tenga aperto; ogni eliminazione va nel diario.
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

GB = 2 ** 30
DEFAULT_MIN = GB          # soglia predefinita
MIN_THRESHOLD = 100 * 2 ** 20
TOP_N = 150               # file conservati per categoria (i più grandi)
MAX_ORPHANS = 300
TEMP_AGE = 3 * 86400      # temporanei: più vecchi di tre giorni
PARTIAL_AGE = 86400       # download interrotti: più vecchi di un giorno
TMP_AGE = 7 * 86400       # .tmp generici: più vecchi di una settimana
DUMP_AGE = 30 * 86400     # dump di crash: più vecchi di un mese

WINDIR = os.environ.get("SystemRoot", r"C:\Windows")
PROGRAMDATA = os.environ.get("ProgramData", r"C:\ProgramData")
LOCAL = os.environ.get("LOCALAPPDATA", "")
TEMP = os.environ.get("TEMP", "")

FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
# Cartelle saltate: cestino e snapshot (gestiti altrove), WinSxS (collegamenti fisici, decine di migliaia di file
# piccoli), node_modules (centinaia di migliaia di file piccoli, mai sopra la soglia)
SKIP_DIRS = {"$recycle.bin", "system volume information", "winsxs", "node_modules"}

# ------------------------------------------------------------------ categorie

CATEGORIES = [
    ("video", "Video e audio", "File personali: il monitor li mostra soltanto. Se non servono più, cancellali a mano o spostali su un altro disco."),
    ("games", "Giochi", "Gestiti dai launcher (Steam, Epic, GOG, Xbox, Riot…): per liberare spazio disinstalla il gioco dal launcher, non cancellare i file."),
    ("vm", "Immagini disco e macchine virtuali", "ISO e dischi virtuali di VM, WSL e Docker. I dischi di WSL e Docker non si cancellano: si compattano (vedi «Docker: compatta il disco virtuale»)."),
    ("archives", "Archivi e installer", "ZIP, 7z, RAR e programmi di installazione: una volta installato o estratto il contenuto, di solito non servono più. Decidi tu."),
    ("dev", "Sviluppo e modelli IA", "Modelli (safetensors, gguf…), archivi git, database, cache di pacchetti: cancellarli può rompere un progetto; in genere si riscaricano o si rigenerano."),
    ("apps", "Programmi installati", "File dei programmi in Program Files e simili: si rimuovono da Impostazioni → App, non cancellando i file."),
    ("backup", "Backup", "Backup di sistema, immagini di ripristino, backup del telefono: prima di cancellarne uno accertati di averne un altro più recente."),
    ("dumps", "Dump e log", "Dump di crash e registri: servono solo per analizzare un problema già avvenuto."),
    ("system", "File di sistema", "Gestiti da Windows: non vanno cancellati a mano. La nota spiega come si riducono."),
    ("other", "Altro", "File che il monitor non sa classificare: controllali in Esplora file."),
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

# File di sistema con una spiegazione dedicata (nome in minuscolo)
SYSTEM_FILES = {
    "pagefile.sys": "File di paging (memoria virtuale di Windows): non si cancella. La dimensione si regola in Sistema → Impostazioni avanzate → Prestazioni; la scheda Ottimizzazione controlla che esista.",
    "hiberfil.sys": "File di ibernazione, usato anche dall'avvio rapido. Si rimuove disattivando l'ibernazione da un prompt amministratore con «powercfg /h off» (reversibile con «powercfg /h on»); sparisce anche l'avvio rapido.",
    "swapfile.sys": "File di scambio per le app di Microsoft Store: si gestisce insieme al file di paging, non si cancella a mano.",
    "memory.dmp": "Dump completo dell'ultima schermata blu: lo analizza Crash Analyzer. Si cancella dalla voce «Dump delle schermate blu» qui sopra.",
}

# Cartelle residue di installazioni e aggiornamenti: nome nella radice di ogni disco fisso (oppure percorso completo),
# titolo, spiegazione, eliminabile. Vengono misurate per intero e mostrate come un'unica voce.
LEFTOVER_DIRS = [
    ("Windows.old", "Installazione precedente di Windows", "Resta dopo un aggiornamento di versione per poter tornare indietro; Windows la cancella da sola dopo 10 giorni. Se il PC funziona bene si può eliminare.", True, ""),
    ("$WINDOWS.~BT", "File di lavoro di un aggiornamento di Windows ($WINDOWS.~BT)", "Cartella di lavoro dell'installazione di una nuova versione: se nessun aggiornamento è in corso è un residuo.", True, ""),
    ("$Windows.~WS", "File di installazione di Windows ($Windows.~WS)", "Residuo dello strumento di aggiornamento o di creazione dei supporti di Windows.", True, ""),
    ("ESD", "Immagine di installazione di Windows (ESD)", "Immagine scaricata per un aggiornamento di versione: dopo l'installazione non serve più.", True, ""),
    ("NVIDIA", "Pacchetti dei driver NVIDIA estratti", "L'installer dei driver estrae qui i file e non li cancella: dopo l'installazione non servono.", True, ""),
    ("AMD", "Pacchetti dei driver AMD estratti", "L'installer dei driver estrae qui i file e non li cancella: dopo l'installazione non servono.", True, ""),
    ("Intel", "Pacchetti dei driver Intel estratti", "Di solito sono gli installer estratti dei driver, ma alcune utility Intel ci tengono i propri file: controlla il contenuto prima di eliminarla.", True, "da controllare"),
    (os.path.join(PROGRAMDATA, "Package Cache"), "Package Cache (ProgramData)", "Usata da Visual Studio, .NET e altri installer per riparare o disinstallare i programmi: cancellarla rompe le disinstallazioni. Si mostra soltanto.", False, "non eliminare"),
]

# Percorsi già coperti dalle voci della pulizia guidata: i file lì dentro rimandano alla voce, non vanno tra i «rimasti senza uso»
_COVERED = [(p.lower().rstrip("\\") + "\\", t["id"], t["title"]) for t in cleanup.TARGETS if t["clean"] != "open" for p in t["paths"] if p]

# ------------------------------------------------------------------ API di Windows

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.GetVolumeNameForVolumeMountPointW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
_INVALID_HANDLE = wintypes.HANDLE(-1).value


def probe(path):
    """Prova ad aprire il file in esclusiva con il diritto di eliminarlo. Restituisce (in_uso, negato):
    in_uso True se un programma lo tiene aperto, False se è libero, None se non si può verificare;
    negato True se mancano i permessi (serve l'amministratore)."""
    h = _k32.CreateFileW(path, 0x00010000, 0, None, 3, 0x80, None)  # DELETE, nessuna condivisione, OPEN_EXISTING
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
    """Sposta un file o una cartella nel cestino (senza finestre). Se è troppo grande per il cestino Windows lo elimina
    definitivamente: la funzione restituisce (ok, nel_cestino)."""
    before = cleanup._recycle_size() or 0
    op = _SHFILEOPSTRUCTW()
    op.wFunc = 3  # FO_DELETE
    op.pFrom = path + "\0"  # elenco terminato da doppio NUL (ctypes aggiunge il secondo)
    op.fFlags = 0x40 | 0x4 | 0x10 | 0x200 | 0x400  # FOF_ALLOWUNDO | FOF_SILENT | FOF_NOCONFIRMATION | FOF_NOCONFIRMMKDIR | FOF_NOERRORUI
    r = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    ok = r == 0 and not op.fAnyOperationsAborted and not os.path.lexists(path)
    after = cleanup._recycle_size() or 0
    return ok, ok and after > before


def bin_limit(root):
    """Dimensione massima del cestino del disco (byte), 0 se il cestino è disattivato, None se sconosciuta."""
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


# ------------------------------------------------------------------ classificazione

def classify(path, name, size, mtime, now):
    """Restituisce (categoria, nota, id voce pulizia, motivo orfano). Il motivo è vuoto se il file non è un residuo."""
    low = path.lower()
    lname = name.lower()
    ext = os.path.splitext(lname)[1]
    age = now - mtime
    days = int(age // 86400)
    covered = next(((cid, title) for p, cid, title in _COVERED if low.startswith(p)), None)
    if lname in SYSTEM_FILES:
        return ("dumps" if lname == "memory.dmp" else "system"), SYSTEM_FILES[lname], (covered[0] if covered else ""), ""
    # residui: temporanei vecchi, download interrotti, .tmp e dump vecchi
    if _TEMP.search(low):
        if age > TEMP_AGE:
            note = f"Lo elimina anche la voce «{covered[1]}»." if covered else ""
            return "dumps" if ext in DUMP_EXT else "other", note, (covered[0] if covered else ""), f"File temporaneo di {days} giorni fa."
    elif ext in PARTIAL_EXT:
        if age > PARTIAL_AGE:
            return "archives", "", "", f"Download interrotto {days} giorni fa: il browser o il programma lo riprenderebbe solo da capo."
    elif ext == ".tmp":
        if age > TMP_AGE:
            return "other", "", "", f"File .tmp di {days} giorni fa, che nessun programma ha più toccato."
    elif ext in DUMP_EXT and not covered and age > DUMP_AGE:
        return "dumps", "", "", f"Dump di crash di {days} giorni fa: utile solo per analizzare quel crash."
    # categorie
    note = ""
    if covered:
        note = f"Lo gestisce la voce «{covered[1]}» qui sopra."
    if ext in EXT["vm"]:
        if lname == "ext4.vhdx":
            note = "Disco virtuale di una distribuzione WSL: si compatta (Optimize-VHD o diskpart) dopo aver liberato spazio dentro Linux, non si cancella."
        elif lname == "docker_data.vhdx":
            note = "Disco virtuale di Docker Desktop: usa «Docker: compatta il disco virtuale» qui sopra."
        return "vm", note, (covered[0] if covered else ""), ""
    cid = covered[0] if covered else ""
    if _LOGS.search(low) or ext in EXT["dumps"]:
        if "\\program files" in low or _APPS.search(low):
            note = note or "Registro di un programma installato: di solito si può svuotare dalle impostazioni del programma, oppure cancellare a programma chiuso."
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
        if cat == "archives" and low.startswith(WINDIR.lower() + "\\"):  # non raggiunto per i dump/log, già classificati sopra
            cat = "system"
            if "\\installer\\" in low:
                note = "Cache di Windows Installer: serve a riparare e disinstallare i programmi, non si cancella a mano."
        return cat, note, cid, ""
    if low.startswith(WINDIR.lower() + "\\") or "\\programdata\\microsoft\\" in low or "\\$winreagent\\" in low or "\\recovery\\" in low:
        return "system", note, cid, ""
    return "other", note, cid, ""


# ------------------------------------------------------------------ scansione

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
        self.orphans = []     # voci eliminabili (file o cartelle)
        self.known = {}       # percorso in minuscolo -> voce (tutte le categorie + orfani): convalida delle richieste
        self.progress = {"files": 0, "dirs": 0, "dir": "", "started": 0, "found": 0}
        self.error = ""

    # ---------------------------------------------------------- stato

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
                return {"ok": False, "msg": "Una ricerca o un'eliminazione è già in corso."}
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

    # ---------------------------------------------------------- scansione

    def _scan(self):
        try:
            self._scan_inner()
        except Exception as e:  # errore imprevisto: la ricerca non deve restare «in corso» per sempre
            with self.lock:
                self.error = str(e)
                self.scanning = False

    def _scan_inner(self):
        t0 = time.time()
        now = t0
        threshold = self.threshold
        drives = fixed_drives()
        heaps = {cid: [] for cid, _, _ in CATEGORIES}
        totals = {cid: [0, 0] for cid, _, _ in CATEGORIES}  # conteggio, byte
        orphans = []
        leftovers = {}  # percorso in minuscolo -> voce cartella residua
        # solo sul disco di sistema: su un altro disco una cartella «Intel» o «ESD» può essere dell'utente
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
                                st = e.stat(follow_symlinks=False)  # su Windows: dati già letti con l'elenco, nessuna chiamata in più
                                is_dir = e.is_dir(follow_symlinks=False)
                            except OSError:
                                continue
                            attrs = st.st_file_attributes
                            if is_dir:
                                if attrs & FILE_ATTRIBUTE_REPARSE_POINT:  # junction, collegamento simbolico, OneDrive: mai seguiti
                                    continue
                                # dentro una cartella residua (es. Windows.old) si misura tutto, WinSxS compresa
                                if ctx is None and e.name.lower() in SKIP_DIRS:
                                    continue
                                stack.append((e.path, ctx if ctx is not None else leftovers.get(e.path.lower())))
                                continue
                            files += 1
                            if attrs & (FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS):
                                continue  # solo nel cloud: non occupa spazio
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
        # cartelle residue sopra la soglia, poi verifica «in uso» e permessi dei residui
        orph = [o for _, _, o in orphans] + [v for v in leftovers.values() if v["size"] >= threshold]
        limits = {}
        me = re.escape(os.path.basename(os.path.expanduser("~")).lower())
        protected = re.compile(r"^[a-z]:\\windows\\|^[a-z]:\\users\\(?!%s\\)" % me)  # cartella di Windows o di un altro utente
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

    # ---------------------------------------------------------- azioni

    def reveal(self, path):
        """Mostra il file in Esplora file (solo percorsi dell'ultima ricerca)."""
        with self.lock:
            item = self.known.get(str(path).lower())
        if not item or not os.path.lexists(item["path"]):
            return False
        subprocess.Popen(f'explorer.exe /select,"{item["path"]}"', creationflags=cleanup.CREATE_NO_WINDOW)
        return True

    def _delete_local(self, o, permanent):
        path = o["path"]
        if not os.path.lexists(path):
            return True, "non esisteva più"
        if not o["is_dir"] and in_use(path):
            return False, "il file è in uso da un programma: chiudilo e riprova"
        if not permanent and o.get("bin_ok"):
            ok, in_bin = recycle(path)
            if ok:
                return True, "spostato nel cestino" if in_bin else "eliminato definitivamente (il cestino non l'ha accettato: troppo grande o disattivato su quel disco)"
            # mai ripiegare da soli sull'eliminazione definitiva: l'utente aveva scelto il cestino
            return False, "non è stato possibile spostarlo nel cestino: riprova scegliendo «Elimina definitivamente»"
        try:
            if o["is_dir"]:
                shutil.rmtree(path)
            else:
                os.remove(path)
            return True, "eliminato definitivamente"
        except OSError as e:
            return False, str(e.strerror or e)

    def delete(self, paths, permanent=False):
        """Elimina le voci scelte, solo se stanno tra i «rimasti senza uso» dell'ultima ricerca."""
        with self.lock:
            if self.busy or self.scanning:
                return {"ok": False, "msg": "Una ricerca o un'eliminazione è già in corso."}
            wanted = {str(p).lower() for p in paths}
            chosen = [o for o in self.orphans if o["path"].lower() in wanted and o.get("deletable")]
            if not chosen:
                return {"ok": False, "msg": "Nessuna voce eliminabile tra quelle scelte: rifai la ricerca."}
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
                        v = res.get(f"p{i}", "nessun risultato")
                        results[o["path"]] = (v == "ok", "eliminato definitivamente" if v == "ok" else v)
                except runner.RunError as e:
                    msg = "Autorizzazione negata: servono i permessi di amministratore." if str(e) == "cancelled" else str(e)
                    for o in elevated:
                        results[o["path"]] = (False, msg)
            out, freed_total = [], 0
            for o in chosen:
                ok, msg = results[o["path"]]
                after = cleanup._size(o["path"]) if os.path.lexists(o["path"]) else 0
                freed = max(0, o["size"] - (after or 0))
                freed_total += freed
                journal.add("cleanup", f"Pulizia: {o['name']}", f"Liberati {freed / 2**20:.0f} MB · {msg} · {o['path']}",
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


# Eliminazione con i permessi di amministratore: le cartelle protette (Windows.old e simili) prima passano di
# proprietà agli amministratori (takeown accetta la lettera della risposta nella lingua di Windows: Y o S).
_ADMIN_DELETE_PS = r"""
function Take($p) {
  & takeown.exe /F $p /R /A /D Y 2>&1 | Out-Null
  if ($LASTEXITCODE -ne 0) { & takeown.exe /F $p /R /A /D S 2>&1 | Out-Null }
  & icacls.exe $p /grant '*S-1-5-32-544:(OI)(CI)F' /T /C /Q 2>&1 | Out-Null
}
$i = 0
foreach ($p in @($In.paths)) {
  $k = "p$i"; $i++
  try {
    if (-not (Test-Path -LiteralPath $p)) { $Results[$k] = 'ok'; continue }
    if ((Get-Item -LiteralPath $p -Force).PSIsContainer) {
      Remove-Item -LiteralPath $p -Recurse -Force -ErrorAction SilentlyContinue
      if (Test-Path -LiteralPath $p) { Take $p; Remove-Item -LiteralPath $p -Recurse -Force -ErrorAction SilentlyContinue }
      if (Test-Path -LiteralPath $p) { cmd.exe /c rd /s /q "$p" 2>&1 | Out-Null }
    } else { Remove-Item -LiteralPath $p -Force -ErrorAction Stop }
    $Results[$k] = if (Test-Path -LiteralPath $p) { 'alcuni file non si sono potuti eliminare (in uso o protetti)' } else { 'ok' }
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
        print(f"  {p['files']:>9,} file  {p['dirs']:>8,} cartelle  {time.time() - p['started']:5.0f} s  {p['dir'][:70]}", end="\r")
    st = scanner.state()
    print(f"\n{st['progress']['elapsed']:.1f} s · dischi {', '.join(st['drives'])} · {st['progress']['files']:,} file esaminati · "
          f"sopra {thr / GB:g} GB: {st['total'] / GB:.1f} GB")
    print(f"\nRimasti senza uso: {len(st['orphans'])}")
    for o in st["orphans"]:
        print(f"  {o['size'] / GB:6.2f} GB  {'[cartella] ' if o['is_dir'] else ''}{o['path']}  {'UAC' if o['admin'] else ''}{'in uso' if o['in_use'] else ''}{'  ' + o['warn'] if o['warn'] else ''}")
        print(f"            {o['reason']}")
    for c in st["categories"]:
        if not c["count"]:
            continue
        print(f"\n{c['title']}: {c['count']} file · {c['total'] / GB:.1f} GB")
        for it in c["items"][:8]:
            print(f"  {it['size'] / GB:6.2f} GB  {it['path']}" + (f"  → {it['note']}" if it["note"] else ""))
