"""Journal of changes: every change made by the monitor (or noted by hand) with date, before/after and undo.

Data lives in data\\journal.json. Entries with "undo" can be undone from the dashboard; manual notes
record changes made outside the program (e.g. "reseated the graphics card") and also appear
as markers in the Sentinel history.

If the file cannot be read it is never overwritten; if it is damaged it is set aside as
journal.corrupt-<date>.json and a new journal is started.
"""
import glob
import json
import os
import threading
import time
import uuid

from winsafe import as_user

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
FILE = os.path.join(DATA, "journal.json")
_lock = threading.Lock()
_RETRIES, _RETRY_DELAY = 5, 0.1
_write_error = ""


class JournalError(Exception):
    """The journal cannot be read or written right now."""


def _retry(fn):
    """Antivirus, backup and indexing programs can hold the file for a moment: try again before giving up."""
    for attempt in range(_RETRIES):
        try:
            with as_user():
                return fn()
        except PermissionError:
            if attempt == _RETRIES - 1:
                raise
            time.sleep(_RETRY_DELAY)


def _read():
    with open(FILE, encoding="utf-8-sig") as f:
        return f.read()


def _load():
    try:
        data = json.loads(_retry(_read))
        if isinstance(data, list):
            return data
    except FileNotFoundError:
        return []
    except OSError as e:
        raise JournalError(f"Journal not readable: {e}") from e
    except ValueError:
        pass
    copy = os.path.join(DATA, f"journal.corrupt-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}.json")
    try:
        _retry(lambda: os.rename(FILE, copy))
    except OSError as e:
        raise JournalError(f"Journal damaged and impossible to set aside: {e}") from e
    return []


def _save(entries):
    tmp = f"{FILE}.{os.getpid()}.tmp"
    try:
        with as_user():
            os.makedirs(DATA, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(entries, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            _retry(lambda: os.replace(tmp, FILE))
    except (OSError, TypeError, ValueError) as e:  # ValueError: file names with characters that UTF-8 cannot encode
        raise JournalError(f"Journal not writable: {e}") from e
    finally:
        try:
            with as_user():
                os.remove(tmp)
        except OSError:
            pass


def check():
    """Raises JournalError if the journal cannot be read and written: to be called before changing the system."""
    with _lock:
        _save(_load())


def problems():
    """Messages for the dashboard: damaged copies set aside and the last entry that could not be saved."""
    out = [f"The journal was damaged and a new one was started. The old file is kept in data\\{os.path.basename(p)} (move it elsewhere to hide this message)."
           for p in sorted(glob.glob(os.path.join(glob.escape(DATA), "journal.corrupt-*.json")))]
    return out + ([_write_error] if _write_error else [])


def entries():
    with _lock:
        return sorted(_load(), key=lambda e: e["ts"], reverse=True)


def add(kind, title, detail="", before=None, after=None, undo=None, ok=True, message=""):
    """kind: action | cleanup | gamemode | bench | settings | note. undo: {"action": id, "params": {...}} or None.
    Returns the entry, or None if it could not be saved: the change has already been made, so the caller must go on."""
    global _write_error
    e = {"id": uuid.uuid4().hex[:12], "ts": time.time(), "kind": kind, "title": title, "detail": detail,
         "before": before, "after": after, "undo": undo if ok else None, "undone": None, "ok": ok, "message": message}
    with _lock:
        try:
            data = _load()
            data.append(e)
            _save(data)
        except JournalError as err:
            _write_error = f"Entry not saved: \"{title}\" ({err})"
            return None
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
