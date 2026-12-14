"""Journal of changes: every change made by the monitor (or noted by hand) with date, before/after and undo.

Data lives in data\\journal.json. Entries with "undo" can be undone from the dashboard; manual notes
record changes made outside the program (e.g. "reseated the graphics card") and also appear
as markers in the Sentinel history.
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
    """kind: action | cleanup | gamemode | bench | settings | note. undo: {"action": id, "params": {...}} or None."""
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
    """Manual notes only: real changes stay in the journal."""
    with _lock:
        data = _load()
        keep = [e for e in data if not (e["id"] == eid and e["kind"] == "note")]
        if len(keep) == len(data):
            return False
        _save(keep)
        return True


def remove_where(pred):
    """Removes the entries for which pred(entry) is true (used when a benchmark is deleted)."""
    with _lock:
        data = _load()
        keep = [e for e in data if not pred(e)]
        if len(keep) != len(data):
            _save(keep)
        return len(data) - len(keep)
