import http.client
import json
import os
import socket
import subprocess
import sys
import threading

import psutil
import pytest

import monitor


@pytest.fixture
def server(monkeypatch):
    srv = monitor.Server((monitor.HOST, 0), monitor.Handler)
    monkeypatch.setattr(monitor, "PORT", srv.server_address[1])
    monkeypatch.setattr(monitor, "is_admin", lambda: False)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def call(method, path, body=None, host=None, key=monitor.TOKEN, **headers):
    c = http.client.HTTPConnection(monitor.HOST, monitor.PORT, timeout=10)
    headers = {k.replace("_", "-"): v for k, v in headers.items()}
    headers["Host"] = host or f"127.0.0.1:{monitor.PORT}"
    if key:
        headers["X-Session-Key"] = key
    c.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, r.headers, data


@pytest.mark.parametrize("path", ["/", "/api/processes", "/api/journal", "/api/icon?path=x"])
def test_get_foreign_host_is_refused(server, path):
    assert call("GET", path, host=f"evil.example:{monitor.PORT}")[0] == 403


@pytest.mark.parametrize("path", ["/api/processes", "/api/details?pid=0", "/api/journal", "/api/audit", "/api/network", "/api/icon?path=x",
                                  "/api/health/file?id=x&name=REPORT.txt"])
def test_get_without_key_is_refused(server, path):
    assert call("GET", path, key=None)[0] == 403


def test_read_key_does_not_open_the_api(server):
    assert call("GET", "/api/processes", key=monitor.READ_KEY)[0] == 403
    assert call("GET", f"/api/processes?k={monitor.READ_KEY}", key=None)[0] == 403
    assert call("GET", f"/api/icon?path=x&k={monitor.READ_KEY}", key=None)[0] == 404


@pytest.mark.parametrize("path", ["/api/actions/run", "/api/kill", "/api/open", "/api/cleanup/run"])
def test_post_without_key_or_from_another_site_is_refused(server, path):
    assert call("POST", path, {}, key=None)[0] == 403
    assert call("POST", path, {}, key="wrong")[0] == 403
    assert call("POST", path, {}, Origin="https://evil.example")[0] == 403
    assert call("POST", path, {}, Origin="null")[0] == 403


@pytest.mark.parametrize("name", ["127.0.0.1", "localhost"])
def test_dashboard_requests_are_served(server, name):
    host = f"{name}:{monitor.PORT}"
    assert call("GET", "/api/processes", host=host)[0] == 200
    assert call("POST", "/api/open", {"uri": "x"}, host=host, Origin=f"http://{host}")[0] == 200


def test_page_has_key_and_protective_headers(server):
    status, headers, page = call("GET", "/", key=None)
    assert status == 200 and monitor.TOKEN.encode() in page
    csp = headers["Content-Security-Policy"]
    nonce = csp.split("'nonce-")[1].split("'")[0]
    assert f'<script nonce="{nonce}">'.encode() in page and page.count(b"<script") == 1
    assert "frame-ancestors 'none'" in csp and headers["X-Frame-Options"] == "DENY" and headers["X-Content-Type-Options"] == "nosniff"


def test_elevated_page_gives_the_key_only_to_a_single_use_address(server, monkeypatch):
    monkeypatch.setattr(monitor, "is_admin", lambda: True)
    assert monitor.TOKEN.encode() not in call("GET", "/", key=None)[2]
    path = monitor.dashboard_url().split(str(monitor.PORT))[1]
    assert monitor.TOKEN.encode() in call("GET", path, key=None)[2]
    assert monitor.TOKEN.encode() not in call("GET", path, key=None)[2]
    assert monitor.TOKEN.encode() not in call("GET", "/open/guess", key=None)[2]


def test_expired_open_address_gives_no_key(server, monkeypatch):
    monkeypatch.setattr(monitor, "is_admin", lambda: True)
    path = monitor.dashboard_url().split(str(monitor.PORT))[1]
    now = monitor.time.time()
    monkeypatch.setattr(monitor.time, "time", lambda: now + 61)
    assert monitor.TOKEN.encode() not in call("GET", path, key=None)[2]


def test_report_is_sandboxed(server, monkeypatch):
    monkeypatch.setattr(monitor.health.analyzer, "file", lambda rid, name: (b"<html>", "text/html"))
    status, headers, _ = call("GET", f"/api/health/file?id=x&name=REPORT.html&k={monitor.READ_KEY}", key=None)
    assert status == 200 and headers["Content-Security-Policy"].startswith("sandbox allow-scripts allow-popups")
    assert "allow-same-origin" not in headers["Content-Security-Policy"]


@pytest.mark.parametrize("length, expected", [("-1", 400), ("abc", 400), ("+5", 400), ("1000001", 413), ("9" * 5000, 413)])
def test_body_length_is_checked(server, length, expected):
    with socket.create_connection((monitor.HOST, monitor.PORT), timeout=10) as s:
        s.sendall(f"POST /api/open HTTP/1.1\r\nHost: 127.0.0.1:{monitor.PORT}\r\nX-Session-Key: {monitor.TOKEN}\r\nContent-Length: {length}\r\n\r\n".encode())
        assert int(s.recv(1000).split()[1]) == expected


@pytest.mark.parametrize("path, body", [("/api/open", [1]), ("/api/open", "x"), ("/api/actions/run", {"uids": 5}), ("/api/cleanup/run", {"ids": "temp"}),
                                        ("/api/kill", {}), ("/api/kill", {"pid": "5", "name": "x", "started": 1}), ("/api/kill", {"pid": True, "name": "x", "started": 1})])
def test_malformed_body_is_refused(server, path, body):
    assert call("POST", path, body)[0] == 400


def test_invalid_number_is_refused(server):
    assert call("GET", "/api/details?pid=abc")[0] == 400


def test_unexpected_error_hides_details(server, monkeypatch):
    def broken(_pid):
        raise RuntimeError("private detail")
    monkeypatch.setattr(monitor, "details", broken)
    status, _, data = call("GET", "/api/details?pid=5")
    assert status == 500 and b"private" not in data


@pytest.mark.parametrize("item", [
    {"id": "reg.set", "params": {"items": [{"path": r"HKCU:\Software\X", "name": "y", "type": "DWord", "value": 1}]}},
    {"id": "defender.rt.off", "params": {}}])
def test_actions_decided_by_the_client_are_refused(server, monkeypatch, item):
    monkeypatch.setattr(monitor.actions, "run", lambda items: pytest.fail("action executed"))
    for body in ({"items": [item]}, {"uids": [item]}, {"uids": [item["id"]]}, {"uids": []}):
        status, _, data = call("POST", "/api/actions/run", body)
        assert status == 200 and json.loads(data)["results"][0]["ok"] is False


def test_second_server_on_the_same_port_fails(server):
    with pytest.raises(OSError):
        monitor.Server((monitor.HOST, monitor.PORT), monitor.Handler)
    with socket.socket() as s:  # nor can another program share the port
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        with pytest.raises(OSError):
            s.bind((monitor.HOST, monitor.PORT))


@pytest.fixture
def child():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    yield psutil.Process(p.pid)
    p.kill()
    p.wait()


def test_kill_checks_that_the_process_is_the_same(child):
    assert monitor.kill(child.pid, "other.exe", child.create_time())["ok"] is False
    assert monitor.kill(child.pid, child.name(), child.create_time() - 5)["ok"] is False
    assert child.is_running()
    assert monitor.kill(child.pid, child.name(), child.create_time())["ok"] is True
    assert not child.is_running()


def test_kill_refuses_critical_processes_and_the_monitor(child, monkeypatch):
    monkeypatch.setattr(monitor, "classify", lambda name, exe: (("System", "", "no"), "System", None))
    assert "critical" in monitor.kill(child.pid, child.name(), child.create_time())["message"]
    assert child.is_running()
    assert monitor.kill(os.getpid(), "python.exe", 0)["ok"] is False
    assert monitor.KNOWN["csrss.exe"][2] == "no"


def test_page_gives_no_key_to_other_users(server, monkeypatch):
    monkeypatch.setattr(monitor, "_same_user", lambda client: False)
    assert monitor.TOKEN.encode() not in call("GET", "/", key=None)[2]


def test_same_user_recognizes_the_owner_of_the_connection(server, monkeypatch):
    with socket.create_connection((monitor.HOST, monitor.PORT)) as s:
        assert monitor._same_user(s.getsockname()) is True
        monkeypatch.setattr(monitor, "_FORWARDERS", {psutil.Process().name().lower()})
        assert monitor._same_user(s.getsockname()) is False
    assert monitor._same_user(("127.0.0.1", 1)) is False


@pytest.mark.parametrize("path, body", [("/api/kill", {"pid": 99999999, "name": "x", "started": 1}), ("/api/journal/undo?id=x", {}), ("/api/cleanup/run", {"ids": ["temp"]}),
                                        ("/api/bigfiles/delete", {"paths": ["x"]}), ("/api/gamemode/on", {}), ("/api/health/run", {})])
def test_elevated_monitor_changes_nothing_without_confirmation(server, monkeypatch, path, body):
    asked = []
    monkeypatch.setattr(monitor, "is_admin", lambda: True)
    monkeypatch.setattr(monitor, "confirm", lambda text: asked.append(text))
    for owner, name in ((monitor, "kill"), (monitor.actions, "undo"), (monitor.cleanup.cleaner, "clean"), (monitor.bigfiles.scanner, "delete"),
                        (monitor.gamemode, "activate"), (monitor.health.analyzer, "start")):
        monkeypatch.setattr(owner, name, lambda *a, **k: pytest.fail("executed"))
    status, _, data = call("POST", path, body)
    assert status == 200 and json.loads(data)["ok"] is False and len(asked) == 1


def test_kill_refuses_nan(child):
    assert monitor.kill(child.pid, child.name(), float("nan"))["ok"] is False
    assert child.is_running()


def test_port_can_be_reused_right_after_a_restart(monkeypatch):
    first = monitor.Server((monitor.HOST, 0), monitor.Handler)
    port = first.server_address[1]
    monkeypatch.setattr(monitor, "PORT", port)
    threading.Thread(target=first.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    for _ in range(20):  # the server closes first: its connections stay in TIME_WAIT
        assert call("GET", "/api/settings", key=None)[0] == 403
    first.shutdown()
    first.server_close()
    monitor.Server((monitor.HOST, port), monitor.Handler).server_close()
