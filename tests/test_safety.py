"""These tests run real PowerShell, only inside tmp_path."""
import _winapi
import json
import os
import subprocess

import pytest

import bigfiles
import cleanup
import gamemode
import runner
import winsafe


@pytest.fixture
def temp_dir(tmp_path, monkeypatch):
    d = tmp_path / "it's a folder è"
    d.mkdir()
    monkeypatch.setattr(runner.tempfile, "gettempdir", lambda: str(d))
    return d


def test_runner_returns_data_and_leaves_no_files(temp_dir):
    value = {"text": "è ' \" $(1+1) `n \n €", "list": [1, 2]}
    assert runner.run("$Results['v'] = $In.v", {"v": value})["v"] == value
    assert list(temp_dir.iterdir()) == []


def test_runner_tampered_script_does_not_run(temp_dir, monkeypatch):
    real = subprocess.run

    def tamper(args, **kwargs):
        script = next(temp_dir.glob("*.ps1"))
        script.write_text(f"[IO.File]::WriteAllText({winsafe.ps_quote(temp_dir / 'evil.txt')}, 'x')", encoding="utf-8")
        return real(args, **kwargs)
    monkeypatch.setattr(runner.subprocess, "run", tamper)
    with pytest.raises(runner.RunError):
        runner.run("$Results['v'] = 1")
    assert not (temp_dir / "evil.txt").exists()


def test_runner_never_overwrites_an_existing_output_file(temp_dir, monkeypatch):
    monkeypatch.setattr(runner.secrets, "token_hex", lambda n: "fixed")
    (temp_dir / "mp-run-fixed-out.json").write_text("{}", encoding="utf-8")
    real, seen = subprocess.run, []

    def spy(args, **kwargs):
        r = real(args, **kwargs)
        seen.append((temp_dir / "mp-run-fixed-out.json").read_text(encoding="utf-8"))
        return r
    monkeypatch.setattr(runner.subprocess, "run", spy)
    runner.run("$Results['v'] = 1")
    assert seen == ["{}"]


def test_verified_script_keeps_script_scope_and_parameters(tmp_path):
    script, out = tmp_path / "a.ps1", tmp_path / "o'ut.txt"
    content = "\ufeff# è\r\nparam([string]$Lang = '', [string]$Out, [switch]$Json)\r\nfunction L { $script:Lang }\r\n[IO.File]::WriteAllText($Out, \"$(L) $Json è\")\r\nexit 3".encode("utf-8")
    script.write_bytes(content)
    args = winsafe.verified_script(str(script), content, f"-Lang 'it' -Out {winsafe.ps_quote(out)} -Json")
    assert subprocess.run([winsafe.POWERSHELL] + args, creationflags=winsafe.CREATE_NO_WINDOW).returncode == 3
    assert out.read_text(encoding="utf-8") == "it True è"


def test_elevated_command_lines_stay_below_the_shellexecute_limit(tmp_path):
    long_path = "C:\\" + "x" * 240
    call = f"-Mode 'quick' -Lang 'it' -Days 365 -OutDir {winsafe.ps_quote(long_path)} -Json -StatusFile {winsafe.ps_quote(long_path)} -WinDbg 'install' -NoOpen"
    assert len(" ".join(winsafe.verified_script(long_path, b"", call))) < 2000


@pytest.fixture
def tree(tmp_path):
    """A folder to delete containing a junction to another folder, which must survive."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_text("x")
    victim = tmp_path / "victim"
    (victim / "sub [1]").mkdir(parents=True)
    (victim / "sub [1]" / "è.txt").write_text("x")
    os.chmod(victim / "sub [1]" / "è.txt", 0o400)
    _winapi.CreateJunction(str(outside), str(victim / "link"))
    return victim, outside


def test_remove_tree_deletes_the_folder_but_not_the_target_of_links(temp_dir, tree):
    victim, outside = tree
    runner.run(cleanup.PS_REMOVE_TREE + "\nRemove-Tree $In.p", {"p": str(victim)})
    assert not victim.exists() and (outside / "precious.txt").exists()


def test_admin_delete_refuses_paths_through_links(temp_dir, tree):
    victim, outside = tree
    res = runner.run(bigfiles._ADMIN_DELETE_PS, {"paths": [str(victim / "link" / "precious.txt"), str(victim / "link"), str(victim)]})
    assert "link" in res["p0"] and "link" in res["p1"] and res["p2"] == "ok"
    assert (outside / "precious.txt").exists() and not victim.exists()


def test_cleanup_powershell_has_no_syntax_errors(temp_dir):
    code = [t["ps"] for t in cleanup.TARGETS if t["clean"] == "ps"] + [cleanup._VHD_PS]
    res = runner.run("$Results['n'] = @($In.code | ForEach-Object { $e = $null; [void][Management.Automation.Language.Parser]::ParseInput($_, [ref]$null, [ref]$e); $e }).Count", {"code": code})
    assert res["n"] == 0
    assert not any("Remove-Item -Recurse" in c for c in code)


def test_developer_tools_do_not_run_elevated(monkeypatch):
    monkeypatch.setattr(cleanup, "is_admin", lambda: True)
    monkeypatch.setattr(cleanup.subprocess, "run", lambda *a, **k: pytest.fail("started"))
    for t in cleanup.TARGETS:
        if t["clean"] in ("cmd", "docker"):
            with pytest.raises(RuntimeError):
                cleanup.cleaner._clean_one(t)


def test_elevated_monitor_opens_programs_through_explorer(monkeypatch):
    started = []
    monkeypatch.setattr(winsafe, "is_admin", lambda: True)
    monkeypatch.setattr(winsafe.subprocess, "Popen", lambda args, **k: started.append(args))
    winsafe.open_as_user("http://127.0.0.1:8765/open/x")
    winsafe.start_app(r"C:\App\app.exe")
    assert [a[0] for a in started] == [winsafe.EXPLORER] * 2


@pytest.fixture
def game(tmp_path, monkeypatch):
    monkeypatch.setattr(gamemode, "DATA", str(tmp_path))
    monkeypatch.setattr(gamemode, "STATE", str(tmp_path / "gamemode.json"))
    monkeypatch.setattr(gamemode, "SETTINGS", str(tmp_path / "settings.json"))
    return tmp_path


def test_game_settings_accept_only_program_names(game):
    s = gamemode.save_settings({"apps": ["App.exe", "*.exe", "a?.exe", r"..\x.exe", "explorer.exe", 5, "x.bat"], "force": "yes", "wsl": False})
    assert s == {"apps": ["App.exe"], "wsl": False, "docker": True, "force": False}


def test_game_settings_edited_by_hand_are_checked(game):
    (game / "settings.json").write_text(json.dumps({"gamemode": {"apps": ["*", "lsass.exe", "App.exe"]}}))
    assert gamemode.settings()["apps"] == ["App.exe"]


def test_game_mode_reopens_only_the_closed_program(game, monkeypatch, journal):
    good, other = game / "App.exe", game / "evil.exe"
    good.write_bytes(b"")
    other.write_bytes(b"")
    started = []
    monkeypatch.setattr(gamemode, "start_app", started.append)
    (game / "gamemode.json").write_text(json.dumps({"active": True, "docker": str(other), "closed": [
        {"name": "App.exe", "exe": str(good)}, {"name": "App.exe", "exe": str(other)}, {"name": "x.exe", "exe": r"\\server\share\x.exe"}]}))
    gamemode.deactivate()
    assert started == [str(good)]
