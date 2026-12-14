"""Diario degli interventi: ogni modifica fatta dal monitor (o annotata a mano) con data, prima/dopo e annullamento.

I dati stanno in data\\journal.json. Le voci con "undo" possono essere annullate dalla dashboard; le note manuali
servono a segnare interventi fatti fuori dal programma (es. "reinserita la scheda video") e compaiono anche
come segnaposto nello storico della sentinella.
"""
import json
import os
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
FILE = os.path.join(DATA, "journal.json")
_lock = threading.Lock()


def _load():
    try:
        with open(FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def _save(entries):
    os.makedirs(DATA, exist_ok=True)
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(entries, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FILE)


def entries():
    with _lock:
        return sorted(_load(), key=lambda e: e["ts"], reverse=True)


def add(kind, title, detail="", before=None, after=None, undo=None, ok=True, message=""):
    """kind: action | cleanup | gamemode | bench | settings | note. undo: {"action": id, "params": {...}} oppure None."""
    e = {"id": uuid.uuid4().hex[:12], "ts": time.time(), "kind": kind, "title": title, "detail": detail,
         "before": before, "after": after, "undo": undo if ok else None, "undone": None, "ok": ok, "message": message}
    with _lock:
        data = _load()
        data.append(e)
        _save(data)
    return e


def get(eid):
    with _lock:
        return next((e for e in _load() if e["id"] == eid), None)


def mark_undone(eid, message=""):
    with _lock:
        data = _load()
        for e in data:
            if e["id"] == eid:
                e["undone"] = time.time()
                e["undo_message"] = message
        _save(data)


def delete(eid):
    """Solo per le note manuali: le modifiche reali restano nel diario."""
    with _lock:
        data = _load()
        keep = [e for e in data if not (e["id"] == eid and e["kind"] == "note")]
        if len(keep) == len(data):
            return False
        _save(keep)
        return True


def remove_where(pred):
    """Rimuove le voci per cui pred(voce) è vero (usato quando si elimina un benchmark)."""
    with _lock:
        data = _load()
        keep = [e for e in data if not pred(e)]
        if len(keep) != len(data):
            _save(keep)
        return len(data) - len(keep)
