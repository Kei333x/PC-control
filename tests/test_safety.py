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


@pytest.mark.parametrize("run", [lambda code: runner.run("$Results['v'] = & {" + code + "}")["v"], lambda code: __import__("context")._powershell(code + " | ConvertTo-Json -Compress")])
def test_powershell_loads_commands_only_from_system_folders(temp_dir, run):
    modules, path, module = run("@($env:PSModulePath, $env:Path, (Get-Command Get-WinEvent).Module.ModuleBase)")
    for p in modules.split(";") + path.split(";") + [module]:
        assert p.lower().startswith(winsafe.WINDIR.lower())


def test_safe_environment_comes_before_any_command():
    assert runner._WRAPPER.startswith("{safe_env}")
    code = open(os.path.join(os.path.dirname(runner.__file__), "crash_analyzer.ps1"), encoding="utf-8-sig").read()
    before = code[code.index("\n)"):code.index("$env:PSModulePath =")]
    assert not any("-" in line.split("#")[0] for line in before.splitlines()), "a command runs before the module path is restricted"


@pytest.mark.parametrize("quote", "'‘’‚‛")
def test_ps_quote_closes_no_string(temp_dir, quote):
    text = f"a{quote}; throw 'x' #"
    assert runner.run(f"$Results['v'] = {winsafe.ps_quote(text)}")["v"] == text


def test_undo_that_lowers_security_asks_first(temp_dir, monkeypatch):
    import actions
    monkeypatch.setattr(actions, "needs_admin", lambda aid, params: False)
    monkeypatch.setattr(actions, "_PRELUDE", actions._PRELUDE + """
      function Confirm-Risk($what) { throw "asked: $what" }
      function RegSet { throw 'changed without asking' }
      function Set-NetFirewallProfile { throw 'changed without asking' }
      function Set-MpPreference { throw 'changed without asking' }
      function Enable-WindowsOptionalFeature { throw 'changed without asking' }""")
    policies = r"HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"
    batch = [("reg.restore", {"items": [{"path": policies, "name": "EnableLUA", "type": "DWord", "exists": e, "value": v}]}) for e, v in ((True, 0), (False, None), (True, 2))]
    batch += [("reg.restore", {"items": [{"path": r"HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server", "name": "fDenyTSConnections", "type": "DWord", "exists": True, "value": 0}]}),
              ("fw.restore", {"profiles": ["Public"]}), ("defender.rt.off", {}), ("smb1.on", {})]
    assert all(actions.allowed(a, p) for a, p in batch)
    assert all(r["msg"].startswith("asked: ") for r in actions._run_ps_batch(batch))


def test_cleanup_does_not_follow_a_folder_replaced_by_a_link(tree, monkeypatch):
    victim, outside = tree
    monkeypatch.setattr(cleanup, "is_admin", lambda: False)
    cleanup.cleaner._clean_one({"clean": "files", "paths": [str(victim / "link")]})
    assert (outside / "precious.txt").exists()


def test_delete_does_not_follow_a_link_that_appears_midway(temp_dir, tree):
    """Same situation as a folder replaced with a link after it was listed: the path of a child now leads elsewhere."""
    victim, outside = tree
    delete = "[SafeTree].GetMethod('Delete', [Reflection.BindingFlags]'NonPublic, Static').Invoke($null, @([string]$In.p))"
    res = runner.run(cleanup.PS_REMOVE_TREE + f"\n$Results['v'] = {delete}", {"p": "\\\\?\\" + str(victim / "link" / "precious.txt")})
    assert res["v"] is False and (outside / "precious.txt").exists()


def test_remove_tree_handles_large_folders_long_paths_and_hard_links(temp_dir, tmp_path):
    victim, kept = tmp_path / "big", tmp_path / "kept.txt"
    victim.mkdir()
    for i in range(1500):
        (victim / f"file with a rather long name to fill more than one buffer {i}.txt").touch()
    deep = "\\\\?\\" + os.path.join(str(victim), *["d" * 100] * 4)
    os.makedirs(deep)
    open(os.path.join(deep, "x"), "w").close()
    kept.write_text("x")
    os.link(kept, victim / "hard.txt")
    os.chmod(kept, 0o400)
    runner.run(cleanup.PS_REMOVE_TREE + "\nRemove-Tree $In.p", {"p": str(victim)})
    assert not victim.exists() and kept.read_text() == "x" and not os.access(kept, os.W_OK)
    os.chmod(kept, 0o600)


def _has_thread_identity():
    import ctypes
    from ctypes import wintypes
    advapi, kernel = ctypes.WinDLL("advapi32"), ctypes.WinDLL("kernel32")
    kernel.GetCurrentThread.restype = wintypes.HANDLE
    advapi.OpenThreadToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, ctypes.POINTER(wintypes.HANDLE)]
    token = wintypes.HANDLE()
    found = bool(advapi.OpenThreadToken(kernel.GetCurrentThread(), 8, True, ctypes.byref(token)))
    if found:
        kernel.CloseHandle(token)
    return found


@pytest.fixture
def elevated(monkeypatch):
    monkeypatch.setattr(winsafe, "is_admin", lambda: True)
    try:
        winsafe._kernel32.CloseHandle(winsafe._shell_token())
    except PermissionError:
        pytest.skip("File Explorer is not running")


def test_as_user_changes_identity_only_inside_the_block(elevated):
    with winsafe.as_user():
        with winsafe.as_user():
            pass
        assert _has_thread_identity()
    assert not _has_thread_identity()
    with pytest.raises(ValueError):
        with winsafe.as_user():
            raise ValueError
    assert not _has_thread_identity()


def test_elevated_monitor_writes_user_files_with_the_user_identity(elevated, journal, game, monkeypatch):
    import actions
    import bench
    monkeypatch.setattr(bench, "FILE", str(game / "bench.json"))
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(game))
    real, seen = open, []

    def spy(path, mode="r", *a, **k):
        if "w" in mode:
            seen.append((os.path.basename(str(path)), _has_thread_identity()))
        return real(path, mode, *a, **k)
    monkeypatch.setattr("builtins.open", spy)
    journal.add("note", "x")
    gamemode._write(gamemode.SETTINGS, {})
    bench._write([])
    actions.PY["wsl.config"]({})
    assert len(seen) == 4 and all(identity for _, identity in seen)


def test_without_explorer_an_elevated_monitor_writes_nothing(monkeypatch, journal):
    monkeypatch.setattr(winsafe, "is_admin", lambda: True)
    monkeypatch.setattr(winsafe._user32, "GetShellWindow", lambda: None)
    with pytest.raises(journal.JournalError):
        journal.check()
    assert not os.path.exists(journal.FILE)


def test_debugger_gets_a_protected_profile():
    code = open(os.path.join(os.path.dirname(runner.__file__), "crash_analyzer.ps1"), encoding="utf-8-sig").read()
    assert 0 < code.index("$env:LOCALAPPDATA = $env:TEMP") < code.index("Start-Process -FilePath $cdb")


def test_crash_analyzer_keeps_bom_and_crlf():
    data = open(os.path.join(os.path.dirname(runner.__file__), "crash_analyzer.ps1"), "rb").read()
    assert data.startswith(b"\xef\xbb\xbf") and data.count(b"\n") == data.count(b"\r\n")
