import time

import pytest

import context
import health


def event(ts, provider="nvlddmkm", eid=153):
    return {"p": provider, "i": eid, "l": 2, "t": ts, "m": "message", "bc": ""}


@pytest.fixture
def answers(monkeypatch):
    """Replaces PowerShell: each call returns (or raises) the next answer."""
    queue = []

    def fake(_script, stdin=None, timeout=None):
        a = queue.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(context, "_powershell", fake)
    monkeypatch.setattr(health.psutil, "boot_time", lambda: time.time() - 3600)
    return queue


def test_refresh_no_events_is_ok(answers):
    answers.append({"error": "", "events": []})
    s = health.Sentinel()
    s.refresh()
    assert s.summary()["ok"] is True and s.summary()["week"] == 0


@pytest.mark.parametrize("answer", [None, [], {"error": "The RPC server is unavailable", "events": []}, TimeoutError()])
def test_refresh_failed_read_is_an_error(answers, answer):
    answers.append(answer)
    s = health.Sentinel()
    s.refresh()
    assert s.summary()["ok"] is False and s.summary()["error"]


def test_refresh_failed_read_keeps_last_good_counts(answers):
    answers += [{"error": "", "events": [event(time.time())]}, None]
    s = health.Sentinel()
    s.refresh()
    s.refresh()
    assert s.full()["ok"] is False and s.full()["cats"]["gpu"]["week"] == 1


def test_refresh_after_failed_read_notifies_only_new_events(answers):
    old, new = event(time.time() - 60), event(time.time())
    answers += [{"error": "", "events": [old]}, None, {"error": "", "events": [old]}, {"error": "", "events": [new, old]}]
    s, notified = health.Sentinel(), []
    s.listeners.append(notified.append)
    for _ in range(4):
        s.refresh()
    assert [len(n) for n in notified] == [1]


def test_history_failed_read_raises_and_is_not_cached(answers):
    answers += [None, {"error": "", "events": [event(time.time())]}]
    s = health.Sentinel()
    with pytest.raises(RuntimeError):
        s.history(7)
    assert sum(s.history(7)["series"]["gpu"]) == 1


# The PowerShell code runs for real, with Get-WinEvent replaced: no event log is read.
def _with_fake_get_winevent(monkeypatch, body):
    fake = "function Get-WinEvent { [CmdletBinding()]param($FilterHashtable, $LogName, $MaxEvents) " + body + " }\n"
    monkeypatch.setattr(health, "_PS_EVENTS", fake + health._PS_EVENTS)


_NONE = "Write-Error 'none' -ErrorId 'NoMatchingEventsFound,Microsoft.PowerShell.Commands.GetWinEventCommand'"


@pytest.mark.parametrize("body", [
    "Write-Error 'The RPC server is unavailable'",
    "throw 'The RPC server is unavailable'",
    # without permission the filtered query says "no events": only the plain read reveals the error
    "if ($LogName) { throw 'Unauthorized operation' } else { " + _NONE + " }",
])
def test_query_events_powershell_failure_raises(monkeypatch, body):
    _with_fake_get_winevent(monkeypatch, body)
    with pytest.raises(RuntimeError, match="unavailable|Unauthorized"):
        health._query_events()


def test_query_events_powershell_no_events_returns_empty(monkeypatch):
    _with_fake_get_winevent(monkeypatch, "if ($LogName) { 'one' } else { " + _NONE + " }")
    assert health._query_events() == []


def test_query_events_powershell_single_event_with_missing_provider(monkeypatch):
    _with_fake_get_winevent(monkeypatch, """
      Write-Error 'no provider' -ErrorId 'NoMatchingProvidersFound,Microsoft.PowerShell.Commands.GetWinEventCommand'
      [pscustomobject]@{ ProviderName = 'nvlddmkm'; Id = 153; Level = 2; TimeCreated = [datetime]'2026-01-02'; Message = 'reset' }""")
    assert [(e["provider"], e["id"], e["msg"]) for e in health._query_events()] == [("nvlddmkm", 153, "reset")]
