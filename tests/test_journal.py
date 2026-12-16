import builtins
import json
import os
import threading

import pytest


def on_disk(journal):
    with open(journal.FILE, encoding="utf-8") as f:
        return json.load(f)


def seed(journal, n=5):
    for i in range(n):
        journal.add("note", f"note {i}")


def fail_reads(journal, monkeypatch, times):
    """The first `times` reads of the journal fail as if another program had it locked."""
    real_open, left = builtins.open, [times]

    def fake_open(path, mode="r", *args, **kwargs):
        if path == journal.FILE and "r" in mode and left[0] > 0:
            left[0] -= 1
            raise PermissionError("locked")
        return real_open(path, mode, *args, **kwargs)
    monkeypatch.setattr(builtins, "open", fake_open)


def test_add_missing_file_creates_journal(journal):
    journal.add("note", "first")
    assert [e["title"] for e in on_disk(journal)] == ["first"]


def test_add_after_brief_lock_keeps_all_entries(journal, monkeypatch):
    seed(journal)
    fail_reads(journal, monkeypatch, 1)
    journal.add("note", "new")
    assert len(on_disk(journal)) == 6


def test_add_unreadable_file_does_not_overwrite_and_reports(journal, monkeypatch):
    seed(journal)
    with monkeypatch.context() as m:
        fail_reads(journal, m, 10**6)
        assert journal.add("note", "new") is None
    assert len(on_disk(journal)) == 5
    assert journal.problems()


def test_entries_unreadable_file_raises(journal, monkeypatch):
    seed(journal)
    fail_reads(journal, monkeypatch, 10**6)
    with pytest.raises(journal.JournalError):
        journal.entries()


@pytest.mark.parametrize("content", ['[{"id": "ab', "", '{"not": "a list"}'])
def test_add_corrupt_file_keeps_a_copy_and_reports(journal, tmp_path, content):
    (tmp_path / "journal.json").write_text(content, encoding="utf-8")
    journal.add("note", "new")
    copies = list(tmp_path.glob("journal.corrupt-*.json"))
    assert [c.read_text(encoding="utf-8") for c in copies] == [content]
    assert [e["title"] for e in on_disk(journal)] == ["new"]
    assert copies[0].name in journal.problems()[0]


def test_save_interrupted_keeps_previous_entries(journal, monkeypatch):
    seed(journal)

    def interrupted(_data, f, **_kwargs):
        f.write('[{"id": "ab')
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(journal.json, "dump", interrupted)
        with pytest.raises(KeyboardInterrupt):
            journal.add("note", "new")
    assert len(on_disk(journal)) == 5


def test_save_is_flushed_to_disk_before_replacing(journal, monkeypatch):
    calls = []
    fsync, replace = os.fsync, os.replace
    monkeypatch.setattr(journal.os, "fsync", lambda fd: (calls.append("fsync"), fsync(fd)))
    monkeypatch.setattr(journal.os, "replace", lambda a, b: (calls.append("replace"), replace(a, b)))
    journal.add("note", "new")
    assert calls == ["fsync", "replace"]


def test_save_locked_destination_leaves_no_temporary_file(journal, tmp_path, monkeypatch):
    seed(journal)

    def locked(_a, _b):
        raise PermissionError("locked")
    with monkeypatch.context() as m:
        m.setattr(journal.os, "replace", locked)
        assert journal.add("note", "new") is None
    assert len(on_disk(journal)) == 5
    assert [p.name for p in tmp_path.iterdir()] == ["journal.json"]


def test_add_concurrent_writes_keep_every_entry(journal):
    threads = [threading.Thread(target=journal.add, args=("note", str(i))) for i in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(on_disk(journal)) == 20


@pytest.fixture
def actions(journal, monkeypatch):
    import actions as module
    applied = []

    def fake_batch(batch):
        applied.extend(a for a, _ in batch)
        return [{"ok": True, "msg": ""} for _ in batch]
    monkeypatch.setattr(module, "PS", {"fake.change": ""})
    monkeypatch.setattr(module, "_run_ps_batch", fake_batch)
    monkeypatch.setattr(module, "allowed", lambda aid, params: True)
    monkeypatch.setattr(module, "describe", lambda aid, params: aid)
    monkeypatch.setattr(module, "_undo_spec", lambda aid, params, res: {"action": aid, "params": {}})
    module.applied = applied
    return module


def test_run_unreadable_journal_changes_nothing(actions, journal, monkeypatch):
    seed(journal)
    fail_reads(journal, monkeypatch, 10**6)
    res = actions.run([{"id": "fake.change"}])
    assert actions.applied == []
    assert res[0]["ok"] is False and "Journal" in res[0]["msg"]


def test_run_entry_not_saved_is_reported(actions, journal, monkeypatch):
    monkeypatch.setattr(journal, "add", lambda *a, **k: None)
    res = actions.run([{"id": "fake.change"}])
    assert res[0]["ok"] is True and res[0]["journal"] is None and "Journal" in res[0]["msg"]


def test_undo_unreadable_journal_returns_error(actions, journal, monkeypatch):
    seed(journal)
    fail_reads(journal, monkeypatch, 10**6)
    assert actions.undo("x")["ok"] is False


def test_run_journal_not_writable_changes_nothing(actions, journal, monkeypatch):
    seed(journal)

    def locked(_a, _b):
        raise PermissionError("read-only")
    monkeypatch.setattr(journal.os, "replace", locked)
    res = actions.run([{"id": "fake.change"}])
    assert actions.applied == []
    assert res[0]["ok"] is False


def test_run_entry_not_saved_reports_the_previous_value(actions, journal, monkeypatch):
    monkeypatch.setattr(actions, "_run_ps_batch", lambda batch: [{"ok": True, "msg": "", "before": {"value": 42}}])
    monkeypatch.setattr(journal, "add", lambda *a, **k: None)
    assert "42" in actions.run([{"id": "fake.change"}])[0]["msg"]


def test_add_text_impossible_to_encode_is_reported(journal):
    seed(journal)
    assert journal.add("cleanup", "file \ud800") is None  # Windows allows file names like this
    assert len(on_disk(journal)) == 5
    json.dumps(journal.problems()).encode("utf-8")


def test_autostart_unreadable_journal_changes_nothing(journal, monkeypatch):
    import tray
    seed(journal)
    fail_reads(journal, monkeypatch, 10**6)

    def forbidden(*_args):
        raise AssertionError("registry touched")
    monkeypatch.setattr(tray.winreg, "OpenKey", forbidden)
    with pytest.raises(journal.JournalError):
        tray.set_autostart(True)
