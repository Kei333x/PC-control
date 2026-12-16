import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def journal(tmp_path, monkeypatch):
    import journal as module
    monkeypatch.setattr(module, "DATA", str(tmp_path))
    monkeypatch.setattr(module, "FILE", str(tmp_path / "journal.json"))
    monkeypatch.setattr(module, "_RETRY_DELAY", 0, raising=False)
    monkeypatch.setattr(module, "_write_error", "", raising=False)
    return module
