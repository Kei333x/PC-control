"""Uso della GPU per processo tramite i contatori di prestazioni di Windows (gli stessi di Gestione attività)."""
import ctypes
import re
from ctypes import wintypes

_pdh = ctypes.WinDLL("pdh")
PDH_FMT_DOUBLE = 0x00000200
PDH_FMT_NOCAP100 = 0x00008000
PDH_MORE_DATA = 0x800007D2


class _FmtValue(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class _Item(ctypes.Structure):
    _fields_ = [("szName", wintypes.LPWSTR), ("FmtValue", _FmtValue)]


_pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
_pdh.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
_pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
_pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]
_pdh.PdhGetFormattedCounterArrayW.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                              ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
for f in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData", "PdhCloseQuery", "PdhGetFormattedCounterArrayW"):
    getattr(_pdh, f).restype = wintypes.DWORD

_PID_RE = re.compile(r"pid_(\d+)_")
_ENG_RE = re.compile(r"engtype_(.+)$")
_LUID_RE = re.compile(r"luid_(0x[0-9A-Fa-f]+_0x[0-9A-Fa-f]+)")


class GpuMonitor:
    COUNTERS = {
        "util": r"\GPU Engine(*)\Utilization Percentage",
        "dedicated": r"\GPU Process Memory(*)\Dedicated Usage",
        "shared": r"\GPU Process Memory(*)\Shared Usage",
    }

    def __init__(self):
        self.ok = False
        self.query = None
        self.counters = {}
        self.samples = 0
        self._open()

    def _open(self):
        if self.query:
            _pdh.PdhCloseQuery(self.query)
        self.query, self.counters = ctypes.c_void_p(), {}
        if _pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.query)) != 0:
            return
        for key, path in self.COUNTERS.items():
            h = ctypes.c_void_p()
            if _pdh.PdhAddEnglishCounterW(self.query, path, 0, ctypes.byref(h)) == 0:
                self.counters[key] = h
        self.ok = "util" in self.counters
        _pdh.PdhCollectQueryData(self.query)

    def _array(self, h):
        size, count = wintypes.DWORD(0), wintypes.DWORD(0)
        r = _pdh.PdhGetFormattedCounterArrayW(h, PDH_FMT_DOUBLE | PDH_FMT_NOCAP100, ctypes.byref(size), ctypes.byref(count), None)
        if r != PDH_MORE_DATA or not size.value:
            return []
        buf = ctypes.create_string_buffer(size.value)
        if _pdh.PdhGetFormattedCounterArrayW(h, PDH_FMT_DOUBLE | PDH_FMT_NOCAP100, ctypes.byref(size), ctypes.byref(count), buf) != 0:
            return []
        items = ctypes.cast(buf, ctypes.POINTER(_Item))
        return [(items[i].szName, items[i].FmtValue.doubleValue) for i in range(count.value)
                if items[i].FmtValue.CStatus in (0, 1)]

    def sample(self):
        """Ritorna (per_pid, totale). per_pid: {pid: {"gpu": %, "engine": tipo, "dedicated": B, "shared": B}}"""
        if not self.ok:
            return {}, {"gpu": 0, "engines": {}}
        # I contatori con * includono nuovi processi solo se la query viene ricreata: lo facciamo ogni ~30 s
        self.samples += 1
        if self.samples % 15 == 0:
            self._open()
        if _pdh.PdhCollectQueryData(self.query) != 0:
            return {}, {"gpu": 0, "engines": {}}

        per_eng = {}   # pid -> {engtype: somma}
        totals = {}    # (luid+engine instance) -> somma, per il totale della GPU
        for name, val in self._array(self.counters["util"]):
            m, e = _PID_RE.search(name), _ENG_RE.search(name)
            if not m or not e:
                continue
            pid, eng = int(m.group(1)), e.group(1)
            per_eng.setdefault(pid, {}).setdefault(eng, 0.0)
            per_eng[pid][eng] += val
            lu = _LUID_RE.search(name)
            k = ((lu.group(1) if lu else ""), eng)
            totals[k] = totals.get(k, 0.0) + val

        out = {}
        for pid, engs in per_eng.items():
            eng, val = max(engs.items(), key=lambda kv: kv[1])
            out[pid] = {"gpu": round(min(val, 100.0), 1), "engine": eng if val >= 0.1 else "", "dedicated": 0, "shared": 0}
        for key in ("dedicated", "shared"):
            if key not in self.counters:
                continue
            for name, val in self._array(self.counters[key]):
                m = _PID_RE.search(name)
                if m:
                    pid = int(m.group(1))
                    out.setdefault(pid, {"gpu": 0.0, "engine": "", "dedicated": 0, "shared": 0})[key] += int(val)
        total_engines = {}
        for (_, eng), v in totals.items():
            total_engines[eng] = max(total_engines.get(eng, 0.0), round(min(v, 100.0), 1))
        total = max(total_engines.values()) if total_engines else 0.0
        return out, {"gpu": total, "engines": total_engines}


ENGINE_NAMES = {
    "3D": "3D (grafica, giochi, interfaccia, browser)",
    "VideoDecode": "Decodifica video (riproduzione video)",
    "VideoEncode": "Codifica video (registrazione, streaming, videochiamate)",
    "Copy": "Copia (trasferimento dati in memoria video)",
    "Compute_0": "Calcolo (AI, elaborazione)",
    "Compute_1": "Calcolo (AI, elaborazione)",
    "Compute": "Calcolo (AI, elaborazione)",
    "Cuda": "CUDA (calcolo NVIDIA)",
    "VideoProcessing": "Elaborazione video",
}
