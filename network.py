"""Rete: velocità in tempo reale, test di stabilità della connessione e confronto dei server DNS.

Tutto passa dalle API di Windows (IcmpSendEcho, GetBestRoute, GetNetworkParams) e da semplici
query UDP: non servono permessi di amministratore. Il traffico generato da un test completo è di
circa 10-15 KB in tutto, quindi si può usare anche su connessioni lente o a consumo.

Avvio da solo (stampa il rapporto in console):  python network.py
"""
import ctypes
import random
import socket
import statistics
import struct
import sys
import time
from ctypes import wintypes

import psutil

# ---------------------------------------------------------------- API di Windows

_iphlp = ctypes.WinDLL("iphlpapi")
_iphlp.IcmpCreateFile.restype = wintypes.HANDLE
_iphlp.IcmpCloseHandle.argtypes = [wintypes.HANDLE]
_iphlp.IcmpSendEcho.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.WORD,
                                ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
_iphlp.IcmpSendEcho.restype = wintypes.DWORD
_iphlp.GetBestRoute.argtypes = [wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
_iphlp.GetNetworkParams.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG)]


class _IpOptionInformation(ctypes.Structure):
    _fields_ = [("Ttl", ctypes.c_ubyte), ("Tos", ctypes.c_ubyte), ("Flags", ctypes.c_ubyte),
                ("OptionsSize", ctypes.c_ubyte), ("OptionsData", ctypes.c_void_p)]


class _IcmpEchoReply(ctypes.Structure):
    _fields_ = [("Address", wintypes.ULONG), ("Status", wintypes.ULONG), ("RoundTripTime", wintypes.ULONG),
                ("DataSize", wintypes.USHORT), ("Reserved", wintypes.USHORT), ("Data", ctypes.c_void_p),
                ("Options", _IpOptionInformation)]


class _IpAddrString(ctypes.Structure):
    pass


_IpAddrString._fields_ = [("Next", ctypes.POINTER(_IpAddrString)), ("IpAddress", ctypes.c_char * 16),
                          ("IpMask", ctypes.c_char * 16), ("Context", wintypes.DWORD)]


class _FixedInfo(ctypes.Structure):
    _fields_ = [("HostName", ctypes.c_char * 132), ("DomainName", ctypes.c_char * 132),
                ("CurrentDnsServer", ctypes.POINTER(_IpAddrString)), ("DnsServerList", _IpAddrString),
                ("NodeType", wintypes.UINT), ("ScopeId", ctypes.c_char * 260), ("EnableRouting", wintypes.UINT),
                ("EnableProxy", wintypes.UINT), ("EnableDns", wintypes.UINT)]


def _ip_to_dword(ip):
    return struct.unpack("=I", socket.inet_aton(ip))[0]


def ping(ip, timeout_ms=1500, size=32, handle=None):
    """Un singolo ping ICMP. Restituisce il tempo in ms (float) oppure None se non risponde."""
    h = handle or _iphlp.IcmpCreateFile()
    if not h or h == ctypes.c_void_p(-1).value:
        return None
    try:
        data = bytes(range(size))
        buf = ctypes.create_string_buffer(ctypes.sizeof(_IcmpEchoReply) + size + 8)
        t = time.perf_counter()
        n = _iphlp.IcmpSendEcho(h, _ip_to_dword(ip), data, size, None, buf, len(buf), timeout_ms)
        dt = (time.perf_counter() - t) * 1000
        if n and _IcmpEchoReply.from_buffer(buf).Status == 0:
            return round(dt, 1)
        return None
    finally:
        if handle is None:
            _iphlp.IcmpCloseHandle(h)


def gateway():
    """Indirizzo del router (primo salto verso internet)."""
    row = (wintypes.DWORD * 14)()  # MIB_IPFORWARDROW: il NextHop è il quarto campo
    try:
        if _iphlp.GetBestRoute(_ip_to_dword("8.8.8.8"), 0, row) == 0 and row[3]:
            return socket.inet_ntoa(struct.pack("=I", row[3]))
    except Exception:
        pass
    return None


def system_dns():
    """Server DNS configurati in Windows, nell'ordine in cui vengono usati."""
    size = wintypes.ULONG(0)
    _iphlp.GetNetworkParams(None, ctypes.byref(size))
    if not size.value:
        return []
    buf = ctypes.create_string_buffer(size.value)
    if _iphlp.GetNetworkParams(buf, ctypes.byref(size)) != 0:
        return []
    info = _FixedInfo.from_buffer(buf)
    out, node = [], info.DnsServerList
    while True:
        ip = node.IpAddress.decode(errors="ignore").strip("\x00")
        if ip and ip != "0.0.0.0":
            out.append(ip)
        if not node.Next:
            break
        node = node.Next.contents
    return out


# ---------------------------------------------------------------- velocità in tempo reale

_prev = None  # (tempo, {nic: counters})


def main_interface():
    """La scheda di rete attiva che ha trasferito più dati (esclude loopback e schede virtuali spente)."""
    stats = psutil.net_if_stats()
    counters = psutil.net_io_counters(pernic=True)
    best, best_bytes = None, -1
    for name, st in stats.items():
        if not st.isup or "loopback" in name.lower():
            continue
        c = counters.get(name)
        if c and c.bytes_recv + c.bytes_sent > best_bytes:
            best, best_bytes = name, c.bytes_recv + c.bytes_sent
    return best


def live_rates():
    """Velocità attuale di download/upload (byte/s) della scheda principale. Da chiamare a intervalli regolari."""
    global _prev
    now = time.time()
    counters = psutil.net_io_counters(pernic=True)
    nic = main_interface()
    out = {"iface": nic or "", "speed": 0, "rx": 0.0, "tx": 0.0, "up": bool(nic)}
    if nic:
        st = psutil.net_if_stats().get(nic)
        out["speed"] = st.speed if st else 0  # Mbit/s del collegamento
        c = counters.get(nic)
        if c and _prev and nic in _prev[1] and now > _prev[0]:
            p, dt = _prev[1][nic], now - _prev[0]
            out["rx"] = max(0.0, (c.bytes_recv - p.bytes_recv) / dt)
            out["tx"] = max(0.0, (c.bytes_sent - p.bytes_sent) / dt)
    _prev = (now, counters)
    return out


# ---------------------------------------------------------------- test di stabilità

PING_TARGETS = [("Cloudflare", "1.1.1.1"), ("Google", "8.8.8.8")]


def _series_stats(values, total):
    ok = [v for v in values if v is not None]
    if not ok:
        return {"sent": total, "lost": total, "min": None, "avg": None, "max": None, "jitter": None}
    avg = statistics.fmean(ok)
    jitter = statistics.fmean(abs(a - b) for a, b in zip(ok, ok[1:])) if len(ok) > 1 else 0.0
    return {"sent": total, "lost": total - len(ok), "min": round(min(ok), 1), "avg": round(avg, 1),
            "max": round(max(ok), 1), "jitter": round(jitter, 1)}


def stability_test(pings=20, interval=0.2):
    """Ping intervallati al router e a due server pubblici. Circa 60 pacchetti da 60 byte: ~4 KB."""
    targets = []
    gw = gateway()
    if gw:
        targets.append(("Router di casa", gw))
    targets += PING_TARGETS
    h = _iphlp.IcmpCreateFile()
    results = {ip: [] for _, ip in targets}
    try:
        for _ in range(pings):
            for _, ip in targets:
                results[ip].append(ping(ip, handle=h))
            time.sleep(interval)
    finally:
        _iphlp.IcmpCloseHandle(h)
    return [{"label": label, "ip": ip, **_series_stats(results[ip], pings)} for label, ip in targets]


def adapter_info():
    nic = main_interface()
    if not nic:
        return {}
    st = psutil.net_if_stats().get(nic)
    c = psutil.net_io_counters(pernic=True).get(nic)
    duplex = {2: "full", 1: "half"}.get(int(getattr(st, "duplex", 0) or 0), "")
    return {"iface": nic, "speed": st.speed if st else 0, "duplex": duplex,
            "errin": c.errin if c else 0, "errout": c.errout if c else 0,
            "dropin": c.dropin if c else 0, "dropout": c.dropout if c else 0,
            "rx_total": c.bytes_recv if c else 0, "tx_total": c.bytes_sent if c else 0}


# ---------------------------------------------------------------- confronto DNS

PUBLIC_DNS = [("Cloudflare", "1.1.1.1"), ("Google", "8.8.8.8"), ("Quad9", "9.9.9.9"),
              ("OpenDNS", "208.67.222.222"), ("AdGuard DNS", "94.140.14.14")]
DNS_NAMES_BY_IP = {**{ip: label for label, ip in PUBLIC_DNS}, "1.0.0.1": "Cloudflare", "8.8.4.4": "Google",
                   "149.112.112.112": "Quad9", "208.67.220.220": "OpenDNS", "94.140.15.15": "AdGuard DNS"}
DNS_NAMES = ["wikipedia.org", "github.com", "microsoft.com", "repubblica.it",
             "steampowered.com", "discord.com", "amazon.it", "twitch.tv"]


def dns_query(server, name, timeout=2.0):
    """Una query DNS 'A' in UDP verso un server preciso. Restituisce il tempo in ms oppure None."""
    qid = random.randrange(65536)
    qname = b"".join(bytes([len(part)]) + part.encode() for part in name.split(".")) + b"\x00"
    pkt = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0) + qname + struct.pack(">HH", 1, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        t = time.perf_counter()
        s.sendto(pkt, (server, 53))
        data, _ = s.recvfrom(1024)
        dt = (time.perf_counter() - t) * 1000
        if len(data) < 12 or struct.unpack(">H", data[:2])[0] != qid:
            return None
        rcode = data[3] & 0x0F
        answers = struct.unpack(">H", data[6:8])[0]
        return round(dt, 1) if rcode == 0 and answers > 0 else None
    except (socket.timeout, OSError):
        return None
    finally:
        s.close()


def dns_test():
    """Interroga i DNS di sistema e i principali DNS pubblici sugli stessi nomi. Circa 50 query: ~6 KB."""
    current = [ip for ip in system_dns() if ":" not in ip]
    servers = [("DNS attuale" + (f" ({DNS_NAMES_BY_IP[ip]})" if ip in DNS_NAMES_BY_IP else ""), ip) for ip in current]
    servers += [(label, ip) for label, ip in PUBLIC_DNS if ip not in current]
    out = []
    for label, ip in servers:
        times, failures = [], 0
        for name in DNS_NAMES:
            t = dns_query(ip, name)
            if t is None:
                failures += 1
                if failures >= 2 and not times:  # non raggiungibile: inutile insistere
                    break
            else:
                times.append(t)
        out.append({"label": label, "ip": ip, "current": ip in current, "ok": len(times), "failed": failures,
                    "avg": round(statistics.fmean(times), 1) if times else None,
                    "median": round(statistics.median(times), 1) if times else None,
                    "max": round(max(times), 1) if times else None})
    reachable = [r for r in out if r["avg"] is not None and r["failed"] <= 1]
    reachable.sort(key=lambda r: r["avg"])
    for rank, r in enumerate(reachable, 1):
        r["rank"] = rank
    return out, current


# ---------------------------------------------------------------- rapporto completo

def _stability_verdict(rows):
    internet = [r for r in rows if r["label"] != "Router di casa" and r["avg"] is not None]
    home = next((r for r in rows if r["label"] == "Router di casa"), None)
    if not internet:
        return "bad", "Nessun server internet risponde: la connessione sembra assente."
    lost = sum(r["lost"] for r in internet)
    sent = sum(r["sent"] for r in internet)
    jitter = max(r["jitter"] for r in internet)
    avg = min(r["avg"] for r in internet)
    loss_pct = lost / sent * 100 if sent else 0
    if home and home["avg"] is not None and (home["lost"] or home["jitter"] > 5):
        return "warn", (f"Il problema è dentro casa: già verso il router si perdono pacchetti o la latenza oscilla "
                        f"(jitter {home['jitter']} ms). Controlla il cavo, oppure il Wi-Fi se lo stai usando.")
    if loss_pct == 0 and jitter < 5:
        return "ok", f"Connessione stabile: nessun pacchetto perso, latenza {avg} ms praticamente costante (jitter {jitter} ms)."
    if loss_pct <= 2 and jitter < 15:
        return "warn", (f"Connessione buona ma con qualche oscillazione: {lost} pacchetti persi su {sent}, jitter {jitter} ms. "
                        "Normale sotto carico (download, streaming in corso); se succede a rete scarica, segnalalo all'operatore.")
    return "bad", (f"Connessione instabile: {loss_pct:.0f}% di pacchetti persi e jitter {jitter} ms. "
                   "Nei giochi si traduce in scatti e disconnessioni. Prova prima a cambiare cavo o porta del router.")


def _dns_verdict(rows, current):
    ranked = sorted((r for r in rows if r.get("rank")), key=lambda r: r["rank"])
    if not ranked:
        return "bad", "Nessun server DNS ha risposto: senza DNS i siti non si aprono per nome."
    best = ranked[0]
    cur = next((r for r in ranked if r["current"]), None)
    if cur is None:
        cur_row = next((r for r in rows if r["current"]), None)
        if cur_row and cur_row["avg"] is None:
            return "bad", (f"Il DNS attuale ({cur_row['ip']}) non risponde alle query dirette. Se usi un filtro come AdGuard "
                           f"o Pi-hole è normale; altrimenti conviene passare a {best['label']} ({best['ip']}).")
        return "info", f"Il più veloce da qui è {best['label']} ({best['ip']}), {best['avg']} ms in media."
    if cur["ip"] == best["ip"] or cur["avg"] - best["avg"] <= 5:
        return "ok", (f"Il DNS attuale ({cur['ip']}) va già bene: {cur['avg']} ms in media, "
                      f"{'il più veloce' if cur['ip'] == best['ip'] else f'a soli {cur['avg'] - best['avg']:.0f} ms dal migliore'}. "
                      "Cambiarlo non porterebbe differenze percepibili.")
    return "info", (f"{best['label']} ({best['ip']}) risponde in {best['avg']} ms contro i {cur['avg']} ms del DNS attuale. "
                    f"Il guadagno di {cur['avg'] - best['avg']:.0f} ms vale solo alla prima apertura di ogni sito: "
                    "percepibile se superiore a 30-40 ms, altrimenti trascurabile.")


def run_test(pings=20):
    t0 = time.time()
    stability = stability_test(pings)
    dns_rows, current = dns_test()
    lvl_s, txt_s = _stability_verdict(stability)
    lvl_d, txt_d = _dns_verdict(dns_rows, current)
    return {
        "time": t0, "duration": round(time.time() - t0, 1),
        "adapter": adapter_info(),
        "stability": stability, "stability_verdict": [lvl_s, txt_s],
        "dns": dns_rows, "dns_current": current, "dns_verdict": [lvl_d, txt_d],
        "traffic_kb": round((pings * len(stability) * 60 + sum(r["ok"] + r["failed"] for r in dns_rows) * 120) / 1024, 1),
        "notes": [
            "Il jitter è quanto varia la latenza tra un pacchetto e l'altro: sotto 5 ms è ottimo, sopra 15-20 ms si sente nei giochi e nelle chiamate.",
            "Le query DNS sono in chiaro (UDP 53): i tempi con DNS cifrato (DoH/DoT) sono di solito 3-10 ms più alti.",
            "I tempi DNS dipendono anche da cosa il server ha già in cache: ripeti il test per confermare le differenze.",
            "Se AdGuard, Pi-hole o una VPN intercettano il DNS, i risultati riflettono quel passaggio in più.",
        ],
    }


def _fmt(v, unit=" ms"):
    return "–" if v is None else f"{v}{unit}"


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # la console di Windows usa cp1252 per default
    except Exception:
        pass
    print("Test di rete in corso (circa 10 secondi, traffico minimo)…\n")
    r = run_test(int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 20)
    a = r["adapter"]
    if a:
        print(f"Scheda: {a['iface']} · {a['speed']} Mbit/s · errori rx/tx {a['errin']}/{a['errout']} · scartati {a['dropin']}/{a['dropout']}\n")
    print("STABILITÀ")
    print(f"  {'Destinazione':<16}{'IP':<17}{'Persi':>7}{'Min':>9}{'Media':>9}{'Max':>9}{'Jitter':>9}")
    for s in r["stability"]:
        print(f"  {s['label']:<16}{s['ip']:<17}{str(s['lost'])+'/'+str(s['sent']):>7}{_fmt(s['min']):>9}{_fmt(s['avg']):>9}{_fmt(s['max']):>9}{_fmt(s['jitter']):>9}")
    print(f"  → {r['stability_verdict'][1]}\n")
    print("DNS (dal più veloce)")
    print(f"  {'#':<3}{'Server':<26}{'IP':<17}{'Media':>9}{'Mediana':>9}{'Max':>9}{'Falliti':>9}")
    for d in sorted(r["dns"], key=lambda x: (x.get("rank") is None, x.get("rank") or 0)):
        print(f"  {str(d.get('rank') or '–'):<3}{d['label']:<26}{d['ip']:<17}{_fmt(d['avg']):>9}{_fmt(d['median']):>9}{_fmt(d['max']):>9}{d['failed']:>9}")
    print(f"  → {r['dns_verdict'][1]}\n")
    print(f"Durata {r['duration']} s · traffico generato circa {r['traffic_kb']} KB")
    for n in r["notes"]:
        print(f"  · {n}")


if __name__ == "__main__":
    main()
