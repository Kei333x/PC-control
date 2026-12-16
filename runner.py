"""Runs PowerShell scripts, normally or with administrator rights (a single UAC prompt per group).

The script receives the $Results variable (ordered dictionary) and the $In variable (parameters passed from Python);
whatever it puts in $Results comes back to Python as a dictionary. Each block can handle its own errors.
"""
import base64
import json
import os
import secrets
import subprocess
import tempfile

from health import ElevatedProcess, is_admin
from winsafe import CREATE_NO_WINDOW, POWERSHELL, PS_SAFE_ENV, PS_WORK_CLOSE, PS_WORK_OPEN, ps_quote, verified_script

_WRAPPER = """{safe_env}$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Results = [ordered]@{{}}
$In = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{params}')) | ConvertFrom-Json
try {{
{work_open}
{body}
}} catch {{
  $Results['__error'] = "$_"
}} finally {{
  {work_close}
}}
$bytes = [Text.Encoding]::UTF8.GetBytes(($Results | ConvertTo-Json -Depth 6 -Compress))
# CreateNew: with administrator rights, a file somebody else put there must not be overwritten
$stream = [IO.File]::Open({out}, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
try {{ $stream.Write($bytes, 0, $bytes.Length) }} finally {{ $stream.Dispose() }}
"""


class RunError(Exception):
    pass


def run(body, params=None, admin=False, timeout=900):
    """Runs `body` (PowerShell code) and returns $Results as a dictionary.
    With admin=True the UAC prompt appears (unless the monitor is already running as administrator).
    Raises RunError("cancelled") if the user declines the prompt."""
    tmp = tempfile.gettempdir()
    script = os.path.join(tmp, f"mp-run-{secrets.token_hex(16)}.ps1")
    out = os.path.join(tmp, f"mp-run-{secrets.token_hex(16)}-out.json")  # another name: the script's one must not reveal it
    # Parameters travel inside the script as Base64 data: one fingerprint covers the code and the values
    data = base64.b64encode(json.dumps(params or {}).encode("utf-8")).decode("ascii")
    text = _WRAPPER.format(safe_env=PS_SAFE_ENV, params=data, out=ps_quote(out), body=body,
                           work_open=PS_WORK_OPEN, work_close=PS_WORK_CLOSE)
    try:
        with open(script, "x", encoding="utf-8", newline="") as f:
            f.write(text)
        args = verified_script(script, text.encode("utf-8"))
        if admin and not is_admin():
            try:
                proc = ElevatedProcess(POWERSHELL, args)
            except PermissionError as e:
                raise RunError("cancelled" if str(e) == "cancelled" else str(e))
            proc.wait()
        else:
            env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
            try:
                subprocess.run([POWERSHELL] + args, env=env, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
            except subprocess.TimeoutExpired:
                raise RunError("The script took too long and was stopped.")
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
        for p in (script, out):
            try:
                os.remove(p)
            except OSError:
                pass
