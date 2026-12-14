"""Runs PowerShell scripts, normally or with administrator rights (a single UAC prompt per group).

The script receives the $Results variable (ordered dictionary) and the $In variable (parameters passed from Python);
whatever it puts in $Results comes back to Python as a dictionary. Each block can handle its own errors.
"""
import json
import os
import subprocess
import tempfile
import uuid

from health import ElevatedProcess, is_admin

CREATE_NO_WINDOW = 0x08000000
POWERSHELL = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), r"System32\WindowsPowerShell\v1.0\powershell.exe")

_WRAPPER = """$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($env:PSModulePath) {{ $env:PSModulePath = (($env:PSModulePath -split ';') | Where-Object {{ $_ -and $_ -notmatch '\\\\PowerShell\\\\7|\\\\Documents\\\\PowerShell\\\\' }}) -join ';' }}
$Results = [ordered]@{{}}
$In = Get-Content -LiteralPath '{inp}' -Raw -Encoding UTF8 | ConvertFrom-Json
try {{
{body}
}} catch {{
  $Results['__error'] = "$_"
}}
$Results | ConvertTo-Json -Depth 6 -Compress | Out-File -LiteralPath '{out}' -Encoding utf8
"""


class RunError(Exception):
    pass


def run(body, params=None, admin=False, timeout=900):
    """Runs `body` (PowerShell code) and returns $Results as a dictionary.
    With admin=True the UAC prompt appears (unless the monitor is already running as administrator).
    Raises RunError("cancelled") if the user declines the prompt."""
    tmp = tempfile.gettempdir()
    tag = uuid.uuid4().hex[:10]
    script = os.path.join(tmp, f"mp-run-{tag}.ps1")
    inp = os.path.join(tmp, f"mp-run-{tag}-in.json")
    out = os.path.join(tmp, f"mp-run-{tag}-out.json")
    with open(inp, "w", encoding="utf-8") as f:
        json.dump(params or {}, f, ensure_ascii=False)
    with open(script, "w", encoding="utf-8-sig") as f:
        f.write(_WRAPPER.format(inp=inp.replace("'", "''"), out=out.replace("'", "''"), body=body))
    args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", script]
    try:
        if admin and not is_admin():
            try:
                proc = ElevatedProcess(POWERSHELL, args)
            except PermissionError as e:
                raise RunError("cancelled" if str(e) == "cancelled" else str(e))
            proc.wait()
        else:
            env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
            subprocess.run([POWERSHELL] + args, env=env, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
        try:
            with open(out, encoding="utf-8-sig") as f:
                txt = f.read().strip()
            res = json.loads(txt) if txt else {}
        except (OSError, ValueError):
            raise RunError("The script produced no results.")
        if isinstance(res, dict) and res.get("__error"):
            raise RunError(res["__error"])
        return res
    finally:
        for p in (script, inp, out):
            try:
                os.remove(p)
            except OSError:
                pass
