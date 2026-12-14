"""Benchmark rapido per il confronto prima/dopo: CPU (un core e tutti i core), memoria, disco di sistema e rete.

Dura circa 30-40 secondi. I risultati stanno in data\\benchmarks.json e si possono confrontare tra loro.
Le misure variano di qualche punto percentuale da una prova all'altra: differenze sotto il 5% non sono significative.
"""
import ctypes
import hashlib
import json
import os
import statistics
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes

import psutil

import journal
import network

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "data", "benchmarks.json")

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_k32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_k32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_k32.SetFilePointerEx.argtypes = [wintypes.HANDLE, ctypes.c_longlong, ctypes.POINTER(ctypes.c_longlong), wintypes.DWORD]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.VirtualAlloc.restype = ctypes.c_void_p
_k32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
_k32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD]
INVALID = ctypes.c_void_p(-1).value
NO_BUFFERING, WRITE_THROUGH, SEQUENTIAL, RANDOM = 0x20000000, 0x80000000, 0x08000000, 0x10000000


def _hash_for(seconds, buf):
    n, end = 0, time.perf_counter() + seconds
    while time.perf_counter() < end:
        hashlib.sha256(buf).digest()  # hashlib rilascia il GIL: i thread lavorano davvero in parallelo
        n += len(buf)
    return n


def cpu_test(seconds=2.5, tries=2):
    """Migliore di più prove: riduce l'effetto di altri programmi che occupano la CPU in quel momento."""
    buf = os.urandom(8 * 2**20)
    single = max(_hash_for(seconds, buf) for _ in range(tries)) / seconds / 2**20
    threads = psutil.cpu_count() or 4
    best = 0
    with ThreadPoolExecutor(threads) as ex:
        for _ in range(tries):
            best = max(best, sum(ex.map(lambda _: _hash_for(seconds, buf), range(threads))))
    return {"single": round(single), "multi": round(best / seconds / 2**20), "threads": threads}


def mem_test(size_mb=512, rounds=6):
    src = bytearray(os.urandom(2**20)) * size_mb
    best = 0
    for _ in range(rounds):
        t = time.perf_counter()
        dst = bytes(src)  # copia di 512 MB: lettura + scrittura
        dt = time.perf_counter() - t
        best = max(best, size_mb / dt / 1024)
        del dst
    return {"copy_gbs": round(best, 1)}


def disk_test(size_mb=1024, chunk_mb=4, random_seconds=3):
    folder = os.path.join(os.environ.get("SystemDrive", "C:") + "\\", "")
    free = psutil.disk_usage(folder).free
    if free < (size_mb * 2**20) * 5:
        return {"error": "spazio libero insufficiente"}
    path = os.path.join(tempfile.gettempdir(), f"mp-bench-{uuid.uuid4().hex[:8]}.bin")
    chunk = chunk_mb * 2**20
    buf = _k32.VirtualAlloc(None, chunk, 0x3000, 0x04)
    ctypes.memmove(buf, os.urandom(chunk), chunk)
    out = {}
    try:
        h = _k32.CreateFileW(path, 0xC0000000, 0, None, 2, NO_BUFFERING | WRITE_THROUGH | SEQUENTIAL, None)
        if h == INVALID:
            return {"error": f"errore {ctypes.get_last_error()}"}
        w = wintypes.DWORD()
        t = time.perf_counter()
        for _ in range(size_mb // chunk_mb):
            _k32.WriteFile(h, buf, chunk, ctypes.byref(w), None)
        out["seq_write"] = round(size_mb / (time.perf_counter() - t))
        _k32.CloseHandle(h)
        best = 0
        for _ in range(2):
            h = _k32.CreateFileW(path, 0x80000000, 0, None, 3, NO_BUFFERING | SEQUENTIAL, None)
            t = time.perf_counter()
            for _ in range(size_mb // chunk_mb):
                _k32.ReadFile(h, buf, chunk, ctypes.byref(w), None)
            best = max(best, size_mb / (time.perf_counter() - t))
            _k32.CloseHandle(h)
        out["seq_read"] = round(best)
        # Letture casuali da 4 KB, una alla volta (QD1): misura la latenza, che è ciò che si sente aprendo programmi
        import random
        h = _k32.CreateFileW(path, 0x80000000, 0, None, 3, NO_BUFFERING | RANDOM, None)
        blocks = size_mb * 256
        lat = []
        end = time.perf_counter() + random_seconds
        while time.perf_counter() < end:
            _k32.SetFilePointerEx(h, random.randrange(blocks) * 4096, None, 0)
            t = time.perf_counter()
            _k32.ReadFile(h, buf, 4096, ctypes.byref(w), None)
            lat.append(time.perf_counter() - t)
        _k32.CloseHandle(h)
        out["rand4k_iops"] = round(len(lat) / sum(lat)) if lat else 0
        out["rand4k_us"] = round(statistics.median(lat) * 1e6) if lat else 0
    finally:
        _k32.VirtualFree(buf, 0, 0x8000)
        try:
            os.remove(path)
        except OSError:
            pass
    return out


def net_test():
    rows = network.stability_test(pings=10, interval=0.1)
    inet = [r for r in rows if r["label"] != "Router di casa" and r["avg"] is not None]
    dns = [ip for ip in network.system_dns() if ":" not in ip]
    dtimes = []
    if dns:
        for n in network.DNS_NAMES[:5]:
            network.dns_query(dns[0], n)  # scalda la cache del server DNS
            t = network.dns_query(dns[0], n)
            if t is not None:
                dtimes.append(t)
    return {"latency": min((r["avg"] for r in inet), default=None), "jitter": max((r["jitter"] for r in inet), default=None),
            "lost": sum(r["lost"] for r in inet), "dns": round(statistics.median(dtimes), 1) if dtimes else None}


# ---------------------------------------------------------------- esecuzione e archivio

METRICS = [  # chiave, etichetta, unità, più alto è meglio
    ("cpu.single", "CPU, un core", "MB/s", True), ("cpu.multi", "CPU, tutti i core", "MB/s", True),
    ("mem.copy_gbs", "Memoria (copia)", "GB/s", True),
    ("disk.seq_read", "Disco, lettura sequenziale", "MB/s", True), ("disk.seq_write", "Disco, scrittura sequenziale", "MB/s", True),
    ("disk.rand4k_iops", "Disco, letture casuali 4K", "IOPS", True), ("disk.rand4k_us", "Disco, latenza 4K", "µs", False),
    ("net.latency", "Rete, latenza internet", "ms", False), ("net.jitter", "Rete, jitter", "ms", False), ("net.dns", "DNS, risposta", "ms", False),
]


def _load():
    try:
        with open(FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


class Bench:
    def __init__(self):
        self.lock = threading.Lock()
        self.status = None

    def start(self, label):
        with self.lock:
            if self.status and self.status.get("state") == "running":
                return {"ok": False, "msg": "Un benchmark è già in corso."}
            self.status = {"state": "running", "step": "CPU", "started": time.time()}
        threading.Thread(target=self._run, args=(label,), daemon=True).start()
        return {"ok": True}

    def _step(self, s):
        with self.lock:
            self.status["step"] = s

    def _run(self, label):
        res = {"id": uuid.uuid4().hex[:10], "ts": time.time(), "label": label or time.strftime("%d/%m/%Y %H:%M"),
               "load_cpu": psutil.cpu_percent(1.0)}
        try:
            res["cpu"] = cpu_test()
            self._step("memoria")
            res["mem"] = mem_test()
            self._step("disco")
            res["disk"] = disk_test()
            self._step("rete")
            res["net"] = net_test()
            res["duration"] = round(time.time() - res["ts"])
            data = _load()
            data.append(res)
            os.makedirs(os.path.dirname(FILE), exist_ok=True)
            with open(FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            journal.add("bench", f"Benchmark: {res['label']}", f"CPU {res['cpu']['single']}/{res['cpu']['multi']} MB/s · disco {res['disk'].get('seq_read', '?')} MB/s",
                        after={"bench_id": res["id"]})
            with self.lock:
                self.status = {"state": "done", "id": res["id"]}
        except Exception as e:
            with self.lock:
                self.status = {"state": "error", "msg": str(e)}

    def results(self):
        return sorted(_load(), key=lambda r: r["ts"], reverse=True)

    def delete(self, rid):
        journal.remove_where(lambda e: e["kind"] == "bench" and (e.get("after") or {}).get("bench_id") == rid)
        data = [r for r in _load() if r["id"] != rid]
        with open(FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)


bench = Bench()

if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    for name, fn in (("cpu", cpu_test), ("mem", mem_test), ("disk", disk_test), ("net", net_test)):
        t = time.time()
        print(name, fn(), f"({time.time() - t:.1f} s)")
