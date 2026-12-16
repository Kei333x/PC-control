import re

import pytest

import actions
import audit
import runner

GUID = "381b4222-f694-41f0-9685-ff5bb260df2e"
DOH = r"HKLM:\SYSTEM\CurrentControlSet\Services\Dnscache\InterfaceSpecificParameters\{%s}\DohInterfaceSettings\Doh\1.1.1.1" % GUID
TELEMETRY = {"path": r"HKLM:\SOFTWARE\Policies\Microsoft\Windows\DataCollection", "name": "AllowTelemetry", "type": "DWord"}
NIC = {"name": "Ethernet 2", "pnp": r"PCI\VEN_8086&DEV_15F3\1", "classKey": "0001"}


@pytest.mark.parametrize("aid, params", [
    ("power.plan", {}), ("defender.rt", {}), ("smb1.off", {}),
    ("power.restore", {"scheme": GUID, "overlay": None}),
    ("power.settings", {"items": [{"sub": "SUB_SLEEP", "set": "STANDBYIDLE", "ac": 0, "dc": None}]}),
    ("reg.set", {"items": [{**TELEMETRY, "value": 1}]}),
    ("reg.restore", {"items": [{**TELEMETRY, "exists": False, "value": None}]}),
    ("reg.restore", {"items": [{"path": DOH, "name": "DohFlags", "type": "QWord", "exists": True, "value": 1}]}),
    ("startup.restore", {"items": [{"scope": "HKCU", "name": "App (beta).lnk", "folder": True, "hex": "030000"}]}),
    ("svc.start", {"name": "SysMain", "start": "auto"}),
    ("nic.power", {**NIC, "keywords": ["*EEE", "EnableGreenEthernet"]}),
    ("nic.restore", {**NIC, "before": {"kw": {"*EEE": "1"}, "allowOff": True, "pnpCap": {"exists": False, "value": None}}}),
    ("dns.doh", {"guid": "{%s}" % GUID, "servers": ["1.1.1.1", "2606:4700:4700::1111"]}),
    ("fw.on", {"profiles": ["Public"]}), ("wsl.config", {"memory": 8}), ("wsl.restore", {"content": None}),
])
def test_allowed_legitimate_action_passes(aid, params):
    assert actions.allowed(aid, params)


@pytest.mark.parametrize("aid, params", [
    ("reg.set", {"items": [{"path": r"HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "name": "x", "type": "String", "value": "evil.exe"}]}),
    ("reg.set", {"items": [{**TELEMETRY, "type": "String", "value": "x"}]}),
    ("reg.restore", {"items": [{"path": DOH + r"\..\..\x", "name": "DohFlags", "type": "QWord", "exists": True, "value": 1}]}),
    ("reg.restore", {"items": [{"path": DOH, "name": "ImagePath", "type": "QWord", "exists": True, "value": 1}]}),
    ("reg.restore", {"items": []}), ("reg.set", {}),
    ("power.restore", {"scheme": "/import"}), ("power.settings", {"items": [{"sub": "SUB_SLEEP", "set": "OTHER", "ac": 0}]}),
    ("startup.toggle", {"scope": "HKCU", "name": "*"}), ("startup.restore", {"items": [{"scope": "HKCU", "name": "a[b]", "hex": None}]}),
    ("startup.toggle", {"scope": "HKCR", "name": "x"}),
    ("svc.start", {"name": "WinDefend", "start": "disabled"}), ("svc.start", {"name": "SysMain' or '1'='1", "start": "auto"}),
    ("nic.power", {**NIC, "name": "*", "keywords": []}), ("nic.power", {**NIC, "classKey": r"0001\..\x", "keywords": []}),
    ("dns.doh", {"guid": GUID + r"\x", "servers": ["1.1.1.1"]}), ("dns.doh", {"guid": GUID, "servers": [r"1.1.1.1\x"]}),
    ("fw.restore", {"profiles": ["*"]}), ("wsl.config", {"memory": "8\nkernel=x"}), ("unknown", {}), ("reg.set", None),
])
def test_allowed_anything_else_is_refused(aid, params):
    assert not actions.allowed(aid, params)


def test_every_setting_proposed_by_the_checkup_is_allowed():
    with open(audit.__file__, encoding="utf-8") as f:
        source = f.read()
    pairs = re.findall(r'"path": r"(HK[^"]+)", "name": "([^"]+)"', source) + re.findall(r'r"(HKCU:[^"]+)", "([^"]+)", \d', source)
    assert len(pairs) == 15
    assert {(p.lower(), n.lower()) for p, n in pairs} == actions.REG_ALLOWED


def test_undo_of_a_tampered_journal_runs_nothing(journal, monkeypatch):
    monkeypatch.setattr(runner, "run", lambda *a, **k: pytest.fail("PowerShell started"))
    bad = {"action": "svc.start", "params": {"name": "WinDefend", "start": "disabled"}}
    entry = journal.add("action", "x", undo=bad)
    assert actions.undo(entry["id"])["ok"] is False


@pytest.fixture
def auditor(monkeypatch):
    a = audit.Auditor()
    raw = {"startup": [{"scope": "HKCU", "name": "App", "command": "app.exe", "enabled": True, "exeExists": True}],
           "security": {"firewall": [{"name": "Public", "on": False}]}}
    monkeypatch.setattr(audit.runner, "run", lambda *a, **k: {"data": raw})
    a.refresh()
    return a


def test_resolve_returns_only_proposed_actions(auditor):
    st = auditor.state()
    uids = [x["uid"] for i in st["items"] for x in i["actions"]] + [s["uid"] for s in st["startup"]]
    resolved = auditor.resolve(uids)
    assert {"id": "startup.toggle", "params": {"scope": "HKCU", "name": "App", "folder": False, "enable": False}} in resolved
    assert all(actions.allowed(r["id"], r["params"]) for r in resolved)
    assert auditor.resolve(["reg.set", ""]) == [None, None]


@pytest.mark.parametrize("uri", ["https://example.com", "ms-settings:x&calc", "ms-settings:../x", "cmd.exe", r"C:\x.exe", "windowsdefender://x/../y", "file:///c:/x", ""])
def test_open_target_refuses_everything_else(monkeypatch, uri):
    monkeypatch.setattr(actions, "open_as_user", lambda u: pytest.fail("opened"))
    monkeypatch.setattr(actions.os, "startfile", lambda u: pytest.fail("opened"), raising=False)
    assert actions.open_target(uri) is False


def test_open_target_accepts_every_link_of_the_checkup(monkeypatch):
    opened = []
    monkeypatch.setattr(actions, "open_as_user", opened.append)
    monkeypatch.setattr(actions.os, "startfile", opened.append, raising=False)
    with open(audit.__file__, encoding="utf-8") as f:
        uris = [u for u in re.findall(r'"uri": "([^"]+)"', f.read()) if not u.startswith("https://")]
    assert uris and all(actions.open_target(u) for u in uris)
    assert all(u.startswith(("ms-settings:", "windowsdefender:", "C:\\")) for u in opened)
